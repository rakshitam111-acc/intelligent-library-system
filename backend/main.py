"""FastAPI Application & Backend Execution Inspector for the Intelligent Library Management System."""

from __future__ import annotations

import time
import uuid
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Deque, Dict, List

from fastapi import Depends, FastAPI, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from sqlalchemy import inspect, text
from sqlalchemy.orm import Session

from backend.auth import (
    REVOKED_TOKENS,
    authenticate_user,
    create_access_token,
    create_refresh_token,
    decode_access_token,
    get_current_user,
    get_optional_user,
    limiter,
    require_roles,
    revoke_token_entry,
    serialize_user,
)
from backend.config import get_settings
from backend.database import (
    ApiExecutionLog,
    AuditLog,
    Book,
    BookCopy,
    Borrowing,
    Category,
    EmailNotification,
    PaymentTransaction,
    Reservation,
    SessionLocal,
    Student,
    User,
    create_book_copies_for_book,
    engine,
    get_db,
    hash_password,
    init_db,
)
from backend.engines import (
    ai_search_recommender,
    analytics,
    unit1_logic,
    unit2_combinatorics,
    unit3_relations,
    unit4_recurrence,
    unit5_graphs,
    unit6_optimization,
)
from backend.services.circulation import (
    issue_book_service,
    pay_fine_service,
    record_audit,
    renew_book_service,
    return_book_service,
    sweep_overdues_service,
    sync_book_copy_counts,
)
from backend.services.metadata import fetch_isbn_metadata
from backend.services.operations import (
    dispatch_email_reminders,
    generate_qr_svg,
    import_books_from_csv,
    process_qr_scan,
)
from backend.walk import build_router as build_walk_router
from backend.services.payments import (
    build_receipt_pdf,
    create_payment_order_service,
    process_payment_webhook_service,
    report_lost_copy_service,
)
from backend.services.scheduler import (
    get_scheduler_status,
    run_nightly_maintenance_job,
    start_scheduler,
    stop_scheduler,
)
from backend.services.spaces_acquisitions import (
    book_seat_service,
    cancel_seat_booking_service,
    create_acquisition_request_service,
    list_acquisitions_overview,
    list_spaces_overview,
    update_acquisition_service,
)
from backend.schemas import (
    AcquisitionCreateRequest,
    AcquisitionUpdateRequest,
    AdminRoleUpdateRequest,
    AdminUserCreateRequest,
    BookCopyCreateRequest,
    BookCopyUpdateRequest,
    BookCreateRequest,
    CombinatoricsRequest,
    CsvImportRequest,
    EresourceAttachRequest,
    FinePayRequest,
    GraphRequest,
    LibraryActionRequest,
    LogicEvalRequest,
    LoginRequest,
    LostReportRequest,
    OptimizationRequest,
    PaymentOrderCreateRequest,
    PaymentWebhookRequest,
    RecurrenceRequest,
    RefreshTokenRequest,
    RegisterRequest,
    RelationsRequest,
    RenewActionRequest,
    ReturnActionRequest,
    ScanActionRequest,
    SeatBookingRequest,
    StudentCreateRequest,
)

settings = get_settings()
FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
ERESOURCE_DIR = FRONTEND_DIR / "assets" / "eresources"
TRACE_BUFFER: Deque[Dict[str, Any]] = deque(maxlen=40)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    start_scheduler()
    try:
        yield
    finally:
        stop_scheduler()


app = FastAPI(
    title="Intelligent Library Management System (UE25CS2301)",
    description=(
        "Enterprise AI Library Management System with FastAPI, PostgreSQL/SQLite + Alembic, "
        "Copy-Level Asset Tracking, Midnight APScheduler Jobs, Open Library/Google Books ISBN Metadata & E-Resources, "
        "Payment Webhooks & PDF Receipts, Refresh Tokens + SlowAPI Rate Limiting + Public OPAC, "
        "Reading Room Booking, Acquisitions/Budgets, and Discrete Mathematics Insights Lab (Units 1–6)."
    ),
    version=settings.app_version,
    lifespan=lifespan,
)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)


def _record_trace(
    method: str,
    path: str,
    module: str,
    handler: str,
    start_ts: float,
    stages: List[Dict[str, str]],
    sql_ops: List[str],
    request_payload: Any,
    status_code: int = 200,
    db: Session | None = None,
) -> Dict[str, Any]:
    latency_ms = max(1, int(round((time.perf_counter() - start_ts) * 1000)))
    trace_id = uuid.uuid4().hex[:10]
    now = datetime.now(timezone.utc)
    trace = {
        "trace_id": trace_id,
        "timestamp": now.isoformat(),
        "method": method,
        "path": path,
        "module": module,
        "handler": handler,
        "status_code": status_code,
        "latency_ms": latency_ms,
        "pipeline_stages": stages,
        "sql_operations": sql_ops,
        "request_payload": request_payload,
    }
    TRACE_BUFFER.appendleft(trace)

    # Persist lightweight audit entry in SQLite without disturbing caller's transaction
    try:
        log_db = SessionLocal()
        log_db.add(
            ApiExecutionLog(
                timestamp=now,
                method=method,
                path=path,
                module=module,
                status_code=status_code,
                latency_ms=latency_ms,
                pipeline_summary=" → ".join(s["stage"] for s in stages),
            )
        )
        log_db.commit()
        log_db.close()
    except Exception:
        pass
    return trace


def _serialize_overview(db: Session) -> Dict[str, Any]:
    students = db.query(Student).order_by(Student.id).all()
    categories = db.query(Category).order_by(Category.access_tier, Category.id).all()
    books = db.query(Book).order_by(Book.id).all()
    copies = db.query(BookCopy).order_by(BookCopy.book_id, BookCopy.id).all()
    borrowings = db.query(Borrowing).order_by(Borrowing.id.desc()).all()
    reservations = db.query(Reservation).order_by(Reservation.book_id, Reservation.priority_rank).all()

    student_lookup = {s.id: s for s in students}
    book_lookup = {b.id: b for b in books}
    copy_lookup = {c.id: c for c in copies}

    active_counts: Dict[int, int] = {}
    for br in borrowings:
        if br.status in {"ACTIVE", "OVERDUE"}:
            active_counts[br.student_id] = active_counts.get(br.student_id, 0) + 1

    student_list = [
        {
            "id": s.id,
            "usn": s.usn,
            "card_id": s.card_id,
            "name": s.name,
            "email": s.email,
            "department": s.department,
            "semester": s.semester,
            "is_eligible": s.is_eligible,
            "has_overdue": s.has_overdue,
            "overdue_days": s.overdue_days,
            "borrow_limit": s.borrow_limit,
            "fine_balance": round(float(s.fine_balance or 0.0), 2),
            "active_borrowed": active_counts.get(s.id, 0),
        }
        for s in students
    ]

    book_list = [
        {
            "id": b.id,
            "isbn": b.isbn,
            "title": b.title,
            "author": b.author,
            "category_code": b.category_code,
            "section": b.section,
            "total_copies": b.total_copies,
            "available_copies": b.available_copies,
            "demand_score": b.demand_score,
            "priority_level": b.priority_level,
            "publisher": b.publisher,
            "cover_url": b.cover_url,
            "summary": b.summary,
            "eresource_url": b.eresource_url,
            "eresource_format": b.eresource_format,
            "replacement_cost": round(float(b.replacement_cost or 550.0), 2),
        }
        for b in books
    ]

    copy_list = [
        {
            "id": cp.id,
            "book_id": cp.book_id,
            "book_title": book_lookup[cp.book_id].title if cp.book_id in book_lookup else "",
            "book_isbn": book_lookup[cp.book_id].isbn if cp.book_id in book_lookup else "",
            "accession_number": cp.accession_number,
            "barcode_id": cp.barcode_id,
            "shelf_location": cp.shelf_location,
            "condition": cp.condition,
            "status": cp.status,
        }
        for cp in copies
    ]

    category_list = [
        {
            "id": c.id,
            "code": c.code,
            "name": c.name,
            "parent_code": c.parent_code,
            "access_tier": c.access_tier,
            "section": c.section,
        }
        for c in categories
    ]

    borrowing_list = [
        {
            "id": br.id,
            "student_id": br.student_id,
            "student_name": student_lookup[br.student_id].name if br.student_id in student_lookup else "",
            "student_usn": student_lookup[br.student_id].usn if br.student_id in student_lookup else "",
            "book_id": br.book_id,
            "book_title": book_lookup[br.book_id].title if br.book_id in book_lookup else "",
            "copy_id": br.copy_id,
            "copy_accession": copy_lookup[br.copy_id].accession_number if br.copy_id in copy_lookup else None,
            "issued_at": br.issued_at.isoformat(),
            "due_at": br.due_at.isoformat(),
            "returned_at": br.returned_at.isoformat() if br.returned_at else None,
            "status": br.status,
            "renewals_count": br.renewals_count,
            "max_renewals": br.max_renewals,
            "fine_amount": round(float(br.fine_amount or 0.0), 2),
            "fine_paid": br.fine_paid,
        }
        for br in borrowings
    ]

    reservation_list = [
        {
            "id": rs.id,
            "student_id": rs.student_id,
            "student_name": student_lookup[rs.student_id].name if rs.student_id in student_lookup else "",
            "student_usn": student_lookup[rs.student_id].usn if rs.student_id in student_lookup else "",
            "book_id": rs.book_id,
            "book_title": book_lookup[rs.book_id].title if rs.book_id in book_lookup else "",
            "reserved_at": rs.reserved_at.isoformat(),
            "hold_expires_at": rs.hold_expires_at.isoformat() if rs.hold_expires_at else None,
            "priority_rank": rs.priority_rank,
            "status": rs.status,
        }
        for rs in reservations
    ]

    return {
        "kpis": {
            "total_students": len(student_list),
            "total_titles": len(book_list),
            "total_copies": sum(b.total_copies for b in books),
            "available_copies": sum(b.available_copies for b in books),
            "active_borrowings": sum(1 for br in borrowings if br.status in {"ACTIVE", "OVERDUE"}),
            "overdue_borrowings": sum(1 for br in borrowings if br.status == "OVERDUE"),
            "waiting_reservations": sum(1 for rs in reservations if rs.status == "WAITING"),
        },
        "students": student_list,
        "categories": category_list,
        "books": book_list,
        "copies": copy_list,
        "borrowings": borrowing_list,
        "reservations": reservation_list,
    }


@app.get("/health", tags=["System"])
def health_check(db: Session = Depends(get_db)) -> Dict[str, Any]:
    db.execute(text("SELECT 1"))
    return {
        "status": "healthy",
        "version": settings.app_version,
        "database_dialect": engine.dialect.name,
    }


@app.post("/api/auth/login", tags=["Auth"])
@limiter.limit("30/minute")
def login(request: Request, response: Response, req: LoginRequest, db: Session = Depends(get_db)) -> Dict[str, Any]:
    user = authenticate_user(db, req.username, req.password)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid username or password")
    token = create_access_token(user)
    refresh = create_refresh_token(user)
    response.set_cookie(
        key="refresh_token",
        value=refresh,
        httponly=True,
        samesite="lax",
        max_age=settings.refresh_token_expire_days * 86400,
    )
    return {"token": token, "refresh_token": refresh, "token_type": "bearer", "user": serialize_user(user)}


@app.post("/api/auth/register", tags=["Auth"])
@limiter.limit("20/minute")
def register_student(request: Request, response: Response, req: RegisterRequest, db: Session = Depends(get_db)) -> Dict[str, Any]:
    uname = req.username.strip().upper()
    email = req.email.strip().lower()
    if db.query(User).filter((User.username.ilike(uname)) | (User.email.ilike(email))).first():
        raise HTTPException(status_code=400, detail="Username or email already registered")

    next_num = db.query(Student).count() + 101
    card_id = f"LIB-{next_num}"
    while db.query(Student).filter(Student.card_id == card_id).first():
        next_num += 1
        card_id = f"LIB-{next_num}"

    stu = Student(
        usn=uname,
        card_id=card_id,
        name=req.full_name.strip(),
        email=email,
        department=req.department.strip(),
        semester=req.semester,
        is_eligible=True,
        has_overdue=False,
        overdue_days=0,
        borrow_limit=4,
        fine_balance=0.0,
    )
    db.add(stu)
    db.flush()

    user = User(
        username=uname,
        email=email,
        full_name=req.full_name.strip(),
        hashed_password=hash_password(req.password),
        role="STUDENT",
        is_active=True,
        student_id=stu.id,
    )
    db.add(user)
    db.add(
        AuditLog(
            actor_username=uname,
            actor_role="STUDENT",
            action="USER_REGISTER",
            entity_type="user",
            entity_id=uname,
            details=f"Self-registered student account {uname} ({card_id}).",
        )
    )
    db.commit()
    db.refresh(user)
    token = create_access_token(user)
    refresh = create_refresh_token(user)
    response.set_cookie(
        key="refresh_token",
        value=refresh,
        httponly=True,
        samesite="lax",
        max_age=settings.refresh_token_expire_days * 86400,
    )
    return {"token": token, "refresh_token": refresh, "token_type": "bearer", "user": serialize_user(user)}


@app.post("/api/auth/refresh", tags=["Auth"])
def refresh_access_token(
    request: Request,
    req: RefreshTokenRequest | None = None,
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    raw_refresh = (req.refresh_token if req else None) or request.cookies.get("refresh_token")
    if not raw_refresh:
        raise HTTPException(status_code=401, detail="Missing refresh token")
    payload = decode_access_token(raw_refresh, expected_type="refresh", db=db)
    user = db.query(User).filter(User.username == payload.get("sub")).first()
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="User inactive or not found")
    new_access = create_access_token(user)
    return {"token": new_access, "token_type": "bearer", "user": serialize_user(user)}


@app.post("/api/auth/logout", tags=["Auth"])
def logout(request: Request, response: Response, db: Session = Depends(get_db)) -> Dict[str, Any]:
    auth = request.headers.get("Authorization", "")
    token = auth.replace("Bearer ", "").strip()
    if token:
        revoke_token_entry(db, token, "ACCESS")
    cookie_refresh = request.cookies.get("refresh_token")
    if cookie_refresh:
        revoke_token_entry(db, cookie_refresh, "REFRESH")
    response.delete_cookie("refresh_token")
    return {"success": True}


@app.get("/api/auth/me", tags=["Auth"])
def get_me(current_user: User = Depends(get_current_user)) -> Dict[str, Any]:
    return {"user": serialize_user(current_user)}


@app.get("/api/admin/users", tags=["Admin"])
def list_users(
    _admin: User = Depends(require_roles("ADMIN")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    users = db.query(User).order_by(User.id).all()
    return {"users": [serialize_user(u) for u in users]}


@app.post("/api/admin/users", tags=["Admin"])
def admin_create_user(
    req: AdminUserCreateRequest,
    admin: User = Depends(require_roles("ADMIN")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    uname = req.username.strip()
    email = req.email.strip().lower()
    if db.query(User).filter((User.username.ilike(uname)) | (User.email.ilike(email))).first():
        raise HTTPException(status_code=400, detail="Username or email already exists")

    student_id = None
    if req.role == "STUDENT":
        stu = Student(
            usn=uname.upper(),
            card_id=f"LIB-{db.query(Student).count() + 101}",
            name=req.full_name.strip(),
            email=email,
            department="CSE",
            semester=3,
        )
        db.add(stu)
        db.flush()
        student_id = stu.id
        uname = uname.upper()

    user = User(
        username=uname,
        email=email,
        full_name=req.full_name.strip(),
        hashed_password=hash_password(req.password),
        role=req.role,
        is_active=True,
        student_id=student_id,
    )
    db.add(user)
    db.add(
        AuditLog(
            actor_username=admin.username,
            actor_role=admin.role,
            action="ADMIN_CREATE_USER",
            entity_type="user",
            entity_id=uname,
            details=f"Created user {uname} with role {req.role}.",
        )
    )
    db.commit()
    db.refresh(user)
    return {"success": True, "user": serialize_user(user)}


@app.patch("/api/admin/users/{user_id}/role", tags=["Admin"])
def admin_update_role(
    user_id: int,
    req: AdminRoleUpdateRequest,
    admin: User = Depends(require_roles("ADMIN")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    old_role = target.role
    target.role = req.role
    db.add(
        AuditLog(
            actor_username=admin.username,
            actor_role=admin.role,
            action="ADMIN_UPDATE_ROLE",
            entity_type="user",
            entity_id=str(user_id),
            details=f"Changed {target.username} role {old_role} -> {req.role}.",
        )
    )
    db.commit()
    db.refresh(target)
    return {"success": True, "user": serialize_user(target)}


@app.patch("/api/admin/users/{user_id}/toggle-active", tags=["Admin"])
def admin_toggle_user_active(
    user_id: int,
    admin: User = Depends(require_roles("ADMIN")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    if target.id == admin.id:
        raise HTTPException(status_code=400, detail="Cannot deactivate your own admin account")
    target.is_active = not target.is_active
    db.add(
        AuditLog(
            actor_username=admin.username,
            actor_role=admin.role,
            action="ADMIN_TOGGLE_USER",
            entity_type="user",
            entity_id=str(user_id),
            details=f"Set {target.username} is_active={target.is_active}.",
        )
    )
    db.commit()
    db.refresh(target)
    return {"success": True, "user": serialize_user(target)}


@app.get("/api/library/overview")
def get_library_overview(db: Session = Depends(get_db)) -> Dict[str, Any]:
    t0 = time.perf_counter()
    data = _serialize_overview(db)
    trace = _record_trace(
        method="GET",
        path="/api/library/overview",
        module="Core Library State",
        handler="backend.main.get_library_overview",
        start_ts=t0,
        stages=[
            {"stage": "1. FastAPI Router", "detail": "Matched GET /api/library/overview"},
            {"stage": "2. SQLite ORM Queries", "detail": "Loaded students, books, categories, borrowings, reservations"},
            {"stage": "3. Aggregation", "detail": "Computed live KPIs & active borrow counts per student"},
            {"stage": "4. JSON Serialization", "detail": "Serialized 5 relational tables into JSON payload"},
        ],
        sql_ops=[
            "SELECT * FROM students ORDER BY id;",
            "SELECT * FROM categories ORDER BY access_tier, id;",
            "SELECT * FROM books ORDER BY id;",
            "SELECT * FROM borrowings ORDER BY id DESC;",
            "SELECT * FROM reservations ORDER BY book_id, priority_rank;",
        ],
        request_payload={},
    )
    data["_backend_trace"] = trace
    return data


@app.post("/api/library/issue", tags=["Circulation"])
def issue_book(
    req: LibraryActionRequest,
    current_user: User | None = Depends(get_optional_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    if current_user and current_user.role == "STUDENT" and current_user.student_id != req.student_id:
        raise HTTPException(status_code=403, detail="Students can only borrow books for their own account")
    res = issue_book_service(db, req.student_id, req.book_id, actor=current_user, copy_id=req.copy_id)
    overview = _serialize_overview(db)
    ctx = res["context"]
    trace = _record_trace(
        method="POST",
        path="/api/library/issue",
        module="Library Operations + Unit 1 Logic",
        handler="backend.services.circulation.issue_book_service",
        start_ts=t0,
        stages=[
            {"stage": "1. Validation", "detail": f"student_id={req.student_id}, book_id={req.book_id}"},
            {"stage": "2. State Fetch", "detail": f"Loaded {ctx['student_usn']} & '{ctx['book_title']}' (avail={ctx['avail']})"},
            {"stage": "3. Unit 1 Logic Engine", "detail": f"P={ctx['p_val']}, Q={ctx['q_val']}, R={ctx['r_val']}, S={ctx['s_val']}"},
            {"stage": "4. ACID + Audit", "detail": "Issued loan + recorded AuditLog" if res["success"] else "Denied + recorded AuditLog"},
        ],
        sql_ops=["SELECT students, books, borrowings, reservations;", "INSERT INTO audit_logs ...;"],
        request_payload=req.model_dump(),
    )
    return {
        "success": res["success"],
        "message": res["message"],
        "logic_evaluation": res["logic_evaluation"],
        "overview": overview,
        "_backend_trace": trace,
    }


@app.post("/api/library/return", tags=["Circulation"])
def return_book(
    req: ReturnActionRequest,
    current_user: User | None = Depends(get_optional_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    res = return_book_service(db, req.borrowing_id, actor=current_user)
    overview = _serialize_overview(db)
    trace = _record_trace(
        method="POST",
        path="/api/library/return",
        module="Library Operations + Unit 1 Logic",
        handler="backend.services.circulation.return_book_service",
        start_ts=t0,
        stages=[
            {"stage": "1. Return Mutation", "detail": f"borrowing_id={req.borrowing_id} -> RETURNED"},
            {"stage": "2. Fine & Overdue Check", "detail": f"assessed_fine=₹{res['assessed_fine_inr']}"},
            {"stage": "3. Audit & Commit", "detail": "Updated inventory and recorded AuditLog"},
        ],
        sql_ops=[f"UPDATE borrowings SET status='RETURNED' WHERE id={req.borrowing_id};", "INSERT INTO audit_logs ...;"],
        request_payload=req.model_dump(),
    )
    return {
        "success": res["success"],
        "message": res["message"],
        "assessed_fine_inr": res["assessed_fine_inr"],
        "logic_evaluation": res["logic_evaluation"],
        "overview": overview,
        "_backend_trace": trace,
    }


@app.post("/api/library/renew", tags=["Circulation"])
def renew_book(
    req: RenewActionRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    loan = db.query(Borrowing).filter(Borrowing.id == req.borrowing_id).first()
    if loan and current_user.role == "STUDENT" and current_user.student_id != loan.student_id:
        raise HTTPException(status_code=403, detail="Students can only renew their own loans")
    res = renew_book_service(db, req.borrowing_id, actor=current_user)
    overview = _serialize_overview(db)
    trace = _record_trace(
        method="POST",
        path="/api/library/renew",
        module="Circulation Renewals",
        handler="backend.services.circulation.renew_book_service",
        start_ts=t0,
        stages=[{"stage": "1. Renewal Check & Update", "detail": res["message"]}],
        sql_ops=[f"UPDATE borrowings SET due_at=..., renewals_count=renewals_count+1 WHERE id={req.borrowing_id};"],
        request_payload=req.model_dump(),
    )
    return {**res, "overview": overview, "_backend_trace": trace}


@app.post("/api/library/fines/pay", tags=["Circulation"])
def pay_fine(
    req: FinePayRequest,
    current_user: User = Depends(require_roles("ADMIN", "LIBRARIAN")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    res = pay_fine_service(db, req.student_id, req.amount, actor=current_user)
    overview = _serialize_overview(db)
    trace = _record_trace(
        method="POST",
        path="/api/library/fines/pay",
        module="Fines & Settlement",
        handler="backend.services.circulation.pay_fine_service",
        start_ts=t0,
        stages=[{"stage": "1. Fine Settlement", "detail": res["message"]}],
        sql_ops=[f"UPDATE students SET fine_balance=... WHERE id={req.student_id};"],
        request_payload=req.model_dump(),
    )
    return {**res, "overview": overview, "_backend_trace": trace}


@app.post("/api/library/overdue/sweep", tags=["Circulation"])
def sweep_overdues(
    current_user: User = Depends(require_roles("ADMIN", "LIBRARIAN")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    res = sweep_overdues_service(db, actor=current_user)
    overview = _serialize_overview(db)
    trace = _record_trace(
        method="POST",
        path="/api/library/overdue/sweep",
        module="Overdue Engine",
        handler="backend.services.circulation.sweep_overdues_service",
        start_ts=t0,
        stages=[{"stage": "1. Overdue Sweep", "detail": f"Flagged {res['newly_flagged']}, total {res['total_overdue']}"}],
        sql_ops=["UPDATE borrowings SET status='OVERDUE', fine_amount=...;"],
        request_payload={},
    )
    return {**res, "overview": overview, "_backend_trace": trace}


@app.get("/api/audit-logs", tags=["Audit"])
def get_audit_logs(
    limit: int = Query(default=40, ge=1, le=200),
    _staff: User = Depends(require_roles("ADMIN", "LIBRARIAN")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    rows = db.query(AuditLog).order_by(AuditLog.id.desc()).limit(limit).all()
    return {
        "audit_logs": [
            {
                "id": r.id,
                "actor_username": r.actor_username,
                "actor_role": r.actor_role,
                "action": r.action,
                "entity_type": r.entity_type,
                "entity_id": r.entity_id,
                "details": r.details,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]
    }


@app.post("/api/library/reserve")
def reserve_book(req: LibraryActionRequest, db: Session = Depends(get_db)) -> Dict[str, Any]:
    t0 = time.perf_counter()
    student = db.query(Student).filter(Student.id == req.student_id).first()
    book = db.query(Book).filter(Book.id == req.book_id).first()
    if not student or not book:
        raise HTTPException(status_code=404, detail="Student or Book not found")

    existing = (
        db.query(Reservation)
        .filter(
            Reservation.student_id == student.id,
            Reservation.book_id == book.id,
            Reservation.status == "WAITING",
        )
        .first()
    )
    active_count = (
        db.query(Borrowing)
        .filter(Borrowing.student_id == student.id, Borrowing.status.in_(["ACTIVE", "OVERDUE"]))
        .count()
    )
    waiting_count = (
        db.query(Reservation)
        .filter(Reservation.book_id == book.id, Reservation.status == "WAITING")
        .count()
    )

    p_val = student.is_eligible and (active_count < student.borrow_limit) and (existing is None)
    q_val = book.available_copies > 0
    r_val = student.has_overdue
    s_val = waiting_count > 0

    logic_result = unit1_logic.evaluate_rules(p=p_val, q=q_val, r=r_val, s=s_val, action="RESERVE")
    reserved = False
    if logic_result["decisions"]["can_reserve"]:
        new_rank = waiting_count + 1
        now = datetime.now(timezone.utc)
        db.add(
            Reservation(
                student_id=student.id,
                book_id=book.id,
                reserved_at=now,
                hold_expires_at=now + timedelta(hours=settings.hold_expiry_hours),
                priority_rank=new_rank,
                status="WAITING",
            )
        )
        db.commit()
        reserved = True
        msg = f"Reserved '{book.title}' for {student.name} at Queue Rank #{new_rank}."
    else:
        msg = (
            "Reservation denied: student already in queue."
            if existing
            else f"Reservation not approved: {logic_result['decisions']['final_decision']}."
        )

    overview = _serialize_overview(db)
    trace = _record_trace(
        method="POST",
        path="/api/library/reserve",
        module="Library Operations + Unit 1 Logic",
        handler="backend.main.reserve_book",
        start_ts=t0,
        stages=[
            {"stage": "1. Pydantic Validation", "detail": f"student_id={req.student_id}, book_id={req.book_id}"},
            {"stage": "2. Queue & Eligibility Query", "detail": f"existing={bool(existing)}, queue_len={waiting_count}"},
            {"stage": "3. Unit 1 Reserve Rule", "detail": f"(P ∧ ¬R) ∧ (¬Q ∨ S) => {logic_result['decisions']['can_reserve']}"},
            {"stage": "4. SQLite Transaction", "detail": "Inserted Reservation row" if reserved else "No mutation"},
        ],
        sql_ops=[
            f"SELECT * FROM reservations WHERE book_id={book.id} AND status='WAITING';",
            *(
                [f"INSERT INTO reservations (student_id, book_id, priority_rank) VALUES ({student.id}, {book.id}, {waiting_count + 1});"]
                if reserved
                else []
            ),
        ],
        request_payload=req.model_dump(),
    )
    return {
        "success": reserved,
        "message": msg,
        "logic_evaluation": logic_result,
        "overview": overview,
        "_backend_trace": trace,
    }


@app.get("/api/library/student-dashboard/{student_id}")
def get_student_dashboard(student_id: int, db: Session = Depends(get_db)) -> Dict[str, Any]:
    t0 = time.perf_counter()
    overview = _serialize_overview(db)
    student = next((s for s in overview["students"] if s["id"] == student_id), None)
    if not student:
        raise HTTPException(status_code=404, detail="Student not found")

    my_borrowings = [b for b in overview["borrowings"] if b["student_id"] == student_id]
    my_reservations = [r for r in overview["reservations"] if r["student_id"] == student_id]
    active_book_ids = {b["book_id"] for b in my_borrowings if b["status"] in {"ACTIVE", "OVERDUE"}}
    waiting_book_ids = {r["book_id"] for r in my_reservations if r["status"] == "WAITING"}

    books_enriched = [
        {
            **bk,
            "already_borrowed": bk["id"] in active_book_ids,
            "already_reserved": bk["id"] in waiting_book_ids,
        }
        for bk in overview["books"]
    ]
    fine_inr = max(float(student.get("fine_balance", 0.0)), float(int(student["overdue_days"]) * 10))
    p_val = bool(student["is_eligible"]) and (student["active_borrowed"] < student["borrow_limit"])
    r_val = bool(student["has_overdue"]) or (fine_inr > 0)
    hybrid_rec = ai_search_recommender.hybrid_recommendations(
        student_id=student_id,
        students=overview["students"],
        books=overview["books"],
        borrowings=overview["borrowings"],
        reservations=overview["reservations"],
        categories=overview["categories"],
        top_k=5,
    )
    recs = hybrid_rec["recommendations"]
    my_notifs = (
        db.query(EmailNotification)
        .filter(EmailNotification.recipient_email == (student.get("email") or ""))
        .order_by(EmailNotification.id.desc())
        .limit(10)
        .all()
    )

    trace = _record_trace(
        method="GET",
        path=f"/api/library/student-dashboard/{student_id}",
        module="Student Portal + Unit 1 & 6",
        handler="backend.main.get_student_dashboard",
        start_ts=t0,
        stages=[
            {"stage": "1. Student Scope Filter", "detail": f"Filtered borrowings & reservations for {student['usn']}"},
            {"stage": "2. Fine & Eligibility", "detail": f"Computed fine=₹{fine_inr}, P={p_val}, R={r_val}"},
            {"stage": "3. AI Recommendations", "detail": f"Ranked {len(recs)} catalog books via Unit 6 utility model"},
        ],
        sql_ops=[
            f"SELECT * FROM students WHERE id = {student_id};",
            f"SELECT * FROM borrowings WHERE student_id = {student_id};",
            f"SELECT * FROM reservations WHERE student_id = {student_id};",
        ],
        request_payload={"student_id": student_id},
    )
    return {
        "student": {**student, "fine_amount_inr": fine_inr},
        "kpis": {
            "active_loans": student["active_borrowed"],
            "borrow_limit": student["borrow_limit"],
            "waiting_reservations": sum(1 for r in my_reservations if r["status"] == "WAITING"),
            "pending_fine_inr": fine_inr,
            "is_eligible": student["is_eligible"] and not student["has_overdue"],
        },
        "my_borrowings": my_borrowings,
        "my_reservations": my_reservations,
        "books": books_enriched,
        "recommended_books": recs[:5],
        "my_notifications": [
            {
                "id": n.id,
                "subject": n.subject,
                "body": n.body,
                "notification_type": n.notification_type,
                "status": n.status,
                "created_at": n.created_at.isoformat(),
            }
            for n in my_notifs
        ],
        "eligibility_summary": {
            "P_eligible_under_limit": p_val,
            "R_has_overdue": r_val,
            "can_borrow_available": p_val and not r_val,
        },
        "_backend_trace": trace,
    }


@app.post("/api/library/reservations/{reservation_id}/cancel")
def cancel_reservation(reservation_id: int, db: Session = Depends(get_db)) -> Dict[str, Any]:
    t0 = time.perf_counter()
    res = db.query(Reservation).filter(Reservation.id == reservation_id).first()
    if not res:
        raise HTTPException(status_code=404, detail="Reservation not found")
    if res.status != "WAITING":
        raise HTTPException(status_code=400, detail="Only waiting reservations can be cancelled")

    book_id = res.book_id
    res.status = "CANCELLED"
    db.flush()

    remaining = (
        db.query(Reservation)
        .filter(Reservation.book_id == book_id, Reservation.status == "WAITING")
        .order_by(Reservation.priority_rank)
        .all()
    )
    for idx, item in enumerate(remaining, start=1):
        item.priority_rank = idx
    db.commit()

    overview = _serialize_overview(db)
    trace = _record_trace(
        method="POST",
        path=f"/api/library/reservations/{reservation_id}/cancel",
        module="Core Library State",
        handler="backend.main.cancel_reservation",
        start_ts=t0,
        stages=[
            {"stage": "1. Cancel Reservation", "detail": f"Marked reservation #{reservation_id} CANCELLED"},
            {"stage": "2. Re-rank Waitlist", "detail": f"Updated {len(remaining)} remaining queue ranks"},
        ],
        sql_ops=[f"UPDATE reservations SET status='CANCELLED' WHERE id={reservation_id};"],
        request_payload={"reservation_id": reservation_id},
    )
    return {"success": True, "message": "Reservation cancelled and waitlist updated.", "overview": overview, "_backend_trace": trace}


@app.post("/api/library/students")
def create_student(req: StudentCreateRequest, db: Session = Depends(get_db)) -> Dict[str, Any]:
    t0 = time.perf_counter()
    existing = (
        db.query(Student)
        .filter((Student.usn == req.usn.strip().upper()) | (Student.card_id == req.card_id.strip().upper()))
        .first()
    )
    if existing:
        raise HTTPException(status_code=400, detail="Student USN or Card ID already exists")

    stu = Student(
        usn=req.usn.strip().upper(),
        card_id=req.card_id.strip().upper(),
        name=req.name.strip(),
        department=req.department.strip(),
        semester=req.semester,
        is_eligible=True,
        has_overdue=False,
        overdue_days=0,
        borrow_limit=req.borrow_limit,
    )
    db.add(stu)
    db.commit()
    db.refresh(stu)

    overview = _serialize_overview(db)
    trace = _record_trace(
        method="POST",
        path="/api/library/students",
        module="Core Library State",
        handler="backend.main.create_student",
        start_ts=t0,
        stages=[
            {"stage": "1. Pydantic Validation", "detail": f"Validated USN={stu.usn}, Card={stu.card_id}"},
            {"stage": "2. SQLite Insert", "detail": f"Inserted student '{stu.name}' into students table"},
        ],
        sql_ops=[f"INSERT INTO students (usn, card_id, name, department) VALUES ('{stu.usn}', '{stu.card_id}', '{stu.name}', '{stu.department}');"],
        request_payload=req.model_dump(),
    )
    return {"success": True, "message": f"Registered student {stu.name} ({stu.usn}).", "overview": overview, "_backend_trace": trace}


@app.post("/api/library/books")
def create_book(req: BookCreateRequest, db: Session = Depends(get_db)) -> Dict[str, Any]:
    t0 = time.perf_counter()
    cat = db.query(Category).filter(Category.code == req.category_code.strip().upper()).first()
    if not cat:
        raise HTTPException(status_code=400, detail="Invalid category_code")
    if db.query(Book).filter(Book.isbn == req.isbn.strip()).first():
        raise HTTPException(status_code=400, detail="Book ISBN already exists")

    bk = Book(
        isbn=req.isbn.strip(),
        title=req.title.strip(),
        author=req.author.strip(),
        category_code=cat.code,
        section=cat.section,
        total_copies=req.total_copies,
        available_copies=req.total_copies,
        demand_score=req.demand_score,
        priority_level=req.priority_level.strip(),
        publisher=req.publisher.strip() if req.publisher else None,
        cover_url=req.cover_url.strip() if req.cover_url else None,
        summary=req.summary.strip() if req.summary else None,
        eresource_url=req.eresource_url.strip() if req.eresource_url else None,
        eresource_format=req.eresource_format,
        replacement_cost=req.replacement_cost,
    )
    db.add(bk)
    db.flush()
    create_book_copies_for_book(db, bk, bk.total_copies, issued_count=0)
    db.commit()
    db.refresh(bk)

    overview = _serialize_overview(db)
    trace = _record_trace(
        method="POST",
        path="/api/library/books",
        module="Core Library State",
        handler="backend.main.create_book",
        start_ts=t0,
        stages=[
            {"stage": "1. Pydantic & FK Check", "detail": f"Verified category {cat.code} & unique ISBN {bk.isbn}"},
            {"stage": "2. SQLite Insert", "detail": f"Added '{bk.title}' ({bk.total_copies} copies) to {cat.section}"},
        ],
        sql_ops=[f"INSERT INTO books (isbn, title, author, category_code, total_copies) VALUES ('{bk.isbn}', '{bk.title}', '{bk.author}', '{bk.category_code}', {bk.total_copies});"],
        request_payload=req.model_dump(),
    )
    return {"success": True, "message": f"Added book '{bk.title}' to catalog.", "overview": overview, "_backend_trace": trace}


@app.post("/api/library/students/{student_id}/toggle-eligibility")
def toggle_student_eligibility(student_id: int, db: Session = Depends(get_db)) -> Dict[str, Any]:
    t0 = time.perf_counter()
    student = db.query(Student).filter(Student.id == student_id).first()
    if not student:
        raise HTTPException(status_code=404, detail="Student not found")
    student.is_eligible = not student.is_eligible
    db.commit()
    overview = _serialize_overview(db)
    trace = _record_trace(
        method="POST",
        path=f"/api/library/students/{student_id}/toggle-eligibility",
        module="Core Library State",
        handler="backend.main.toggle_student_eligibility",
        start_ts=t0,
        stages=[{"stage": "1. Eligibility Toggle", "detail": f"{student.usn} is_eligible -> {student.is_eligible}"}],
        sql_ops=[f"UPDATE students SET is_eligible = {student.is_eligible} WHERE id = {student_id};"],
        request_payload={"student_id": student_id},
    )
    return {
        "success": True,
        "message": f"{student.name} ({student.usn}) is now {'Eligible' if student.is_eligible else 'Blocked'}.",
        "overview": overview,
        "_backend_trace": trace,
    }


@app.get("/api/library/books/{book_id}/qr", tags=["Operations"])
def get_book_qr(book_id: int, db: Session = Depends(get_db)) -> Response:
    book = db.query(Book).filter(Book.id == book_id).first()
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")
    svg = generate_qr_svg(f"LIB-BOOK:{book.id}:{book.isbn}")
    return Response(content=svg, media_type="image/svg+xml")


@app.get("/api/library/students/{student_id}/qr", tags=["Operations"])
def get_student_qr(student_id: int, db: Session = Depends(get_db)) -> Response:
    student = db.query(Student).filter(Student.id == student_id).first()
    if not student:
        raise HTTPException(status_code=404, detail="Student not found")
    svg = generate_qr_svg(f"LIB-STU:{student.id}:{student.usn}")
    return Response(content=svg, media_type="image/svg+xml")


@app.post("/api/library/scan", tags=["Operations"])
def scan_qr_barcode(
    req: ScanActionRequest,
    current_user: User = Depends(require_roles("ADMIN", "LIBRARIAN")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    res = process_qr_scan(db, req.code, req.student_code, actor=current_user)
    overview = _serialize_overview(db)
    trace = _record_trace(
        method="POST",
        path="/api/library/scan",
        module="QR/Barcode Scanner",
        handler="backend.services.operations.process_qr_scan",
        start_ts=t0,
        stages=[{"stage": "1. QR Check-In/Out", "detail": f"{res['operation']}: {res['message']}"}],
        sql_ops=["SELECT books, students, borrowings;", "INSERT/UPDATE borrowings;"],
        request_payload=req.model_dump(),
    )
    return {**res, "overview": overview, "_backend_trace": trace}


@app.post("/api/library/books/import-csv", tags=["Operations"])
def import_books_csv_text(
    req: CsvImportRequest,
    current_user: User = Depends(require_roles("ADMIN", "LIBRARIAN")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    res = import_books_from_csv(db, req.csv_text, actor=current_user)
    overview = _serialize_overview(db)
    trace = _record_trace(
        method="POST",
        path="/api/library/books/import-csv",
        module="Bulk CSV Import",
        handler="backend.services.operations.import_books_from_csv",
        start_ts=t0,
        stages=[{"stage": "1. CSV Parse & Insert", "detail": f"Imported {res['imported_count']}, skipped {res['skipped_count']}"}],
        sql_ops=["INSERT INTO books ...;"],
        request_payload={"rows_preview": req.csv_text[:120]},
    )
    return {**res, "overview": overview, "_backend_trace": trace}


@app.post("/api/library/books/import-csv-file", tags=["Operations"])
async def import_books_csv_file(
    file: UploadFile = File(...),
    current_user: User = Depends(require_roles("ADMIN", "LIBRARIAN")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    raw_bytes = await file.read()
    csv_text = raw_bytes.decode("utf-8-sig", errors="replace")
    res = import_books_from_csv(db, csv_text, actor=current_user)
    overview = _serialize_overview(db)
    return {**res, "overview": overview}


@app.post("/api/notifications/send-reminders", tags=["Operations"])
def send_email_reminders(
    current_user: User = Depends(require_roles("ADMIN", "LIBRARIAN")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    res = dispatch_email_reminders(db, actor=current_user)
    trace = _record_trace(
        method="POST",
        path="/api/notifications/send-reminders",
        module="Email Reminders",
        handler="backend.services.operations.dispatch_email_reminders",
        start_ts=t0,
        stages=[{"stage": "1. Reminder Dispatch", "detail": f"Dispatched {res['sent_count']} reminder(s)"}],
        sql_ops=["INSERT INTO email_notifications ...;"],
        request_payload={},
    )
    return {**res, "_backend_trace": trace}


@app.get("/api/notifications", tags=["Operations"])
def list_notifications(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    q = db.query(EmailNotification).order_by(EmailNotification.id.desc())
    if current_user.role == "STUDENT":
        q = q.filter(EmailNotification.recipient_email == current_user.email)
    rows = q.limit(50).all()
    return {
        "notifications": [
            {
                "id": r.id,
                "recipient_email": r.recipient_email,
                "recipient_name": r.recipient_name,
                "subject": r.subject,
                "body": r.body,
                "notification_type": r.notification_type,
                "status": r.status,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]
    }


@app.post("/api/library/reset", tags=["Admin"])
def reset_library_data(db: Session = Depends(get_db)) -> Dict[str, Any]:
    t0 = time.perf_counter()
    init_db(force_reseed=True)
    overview = _serialize_overview(db)
    trace = _record_trace(
        method="POST",
        path="/api/library/reset",
        module="Core Library State",
        handler="backend.main.reset_library_data",
        start_ts=t0,
        stages=[
            {"stage": "1. Truncate Tables", "detail": "Cleared borrowings, reservations, books, categories, students"},
            {"stage": "2. Seed Dataset", "detail": "Re-inserted 6 students, 7 categories, 8 books, 7 borrowings, 2 reservations"},
        ],
        sql_ops=["DELETE FROM reservations, borrowings, books, categories, students;", "INSERT INTO ... (seed data);"],
        request_payload={},
    )
    return {"success": True, "message": "Library dataset reset to clean initial state.", "overview": overview, "_backend_trace": trace}


@app.get("/api/ai/search", tags=["AI & Search"])
@limiter.limit("60/minute")
def ai_semantic_search(
    request: Request,
    q: str = Query(..., min_length=1, max_length=150),
    top_k: int = Query(default=8, ge=1, le=20),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    overview = _serialize_overview(db)
    res = ai_search_recommender.semantic_fuzzy_search(
        query=q,
        books=overview["books"],
        categories=overview["categories"],
        top_k=top_k,
    )
    res["_backend_trace"] = _record_trace(
        method="GET",
        path="/api/ai/search",
        module="AI Semantic & Fuzzy Search",
        handler="backend.engines.ai_search_recommender.semantic_fuzzy_search",
        start_ts=t0,
        stages=[{"stage": "1. TF-IDF + Fuzzy Match", "detail": f"q='{q}' -> {res['count']} match(es)"}],
        sql_ops=["SELECT * FROM books, categories;"],
        request_payload={"q": q, "top_k": top_k},
    )
    return res


@app.get("/api/ai/recommendations", tags=["AI & Search"])
def get_ai_recommendations(
    student_id: int | None = Query(default=None, ge=1),
    top_k: int = Query(default=6, ge=1, le=20),
    current_user: User | None = Depends(get_optional_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    target_sid = student_id or (current_user.student_id if current_user else None)
    overview = _serialize_overview(db)
    res = ai_search_recommender.hybrid_recommendations(
        student_id=target_sid,
        students=overview["students"],
        books=overview["books"],
        borrowings=overview["borrowings"],
        reservations=overview["reservations"],
        categories=overview["categories"],
        top_k=top_k,
    )
    res["_backend_trace"] = _record_trace(
        method="GET",
        path="/api/ai/recommendations",
        module="Hybrid AI Recommender",
        handler="backend.engines.ai_search_recommender.hybrid_recommendations",
        start_ts=t0,
        stages=[{"stage": "1. Content + Collaborative Blend", "detail": f"student_id={target_sid} ({res['strategy']})"}],
        sql_ops=["SELECT * FROM students, books, borrowings, reservations;"],
        request_payload={"student_id": target_sid, "top_k": top_k},
    )
    return res


@app.get("/api/analytics/overview", tags=["Analytics"])
def get_analytics_overview(
    periods: int = Query(default=8, ge=2, le=20),
    _staff: User = Depends(require_roles("ADMIN", "LIBRARIAN")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    overview = _serialize_overview(db)
    res = analytics.compute_analytics_overview(
        students=overview["students"],
        books=overview["books"],
        borrowings=overview["borrowings"],
        reservations=overview["reservations"],
        forecast_periods=periods,
    )
    res["_backend_trace"] = _record_trace(
        method="GET",
        path="/api/analytics/overview",
        module="Analytics & Demand Forecasting",
        handler="backend.engines.analytics.compute_analytics_overview",
        start_ts=t0,
        stages=[
            {"stage": "1. Aggregations", "detail": f"Ranked {len(overview['books'])} titles & checked overdue trends"},
            {"stage": "2. Inventory Alerts", "detail": f"Detected {res['summary']['total_alerts']} stock alert(s)"},
            {"stage": "3. Recurrence Forecast", "detail": f"Projected {periods} periods using Unit 4 solver"},
        ],
        sql_ops=["SELECT * FROM students, books, borrowings, reservations;"],
        request_payload={"periods": periods},
    )
    return res


@app.post("/api/units/1-logic")
def run_unit1_logic(req: LogicEvalRequest) -> Dict[str, Any]:
    t0 = time.perf_counter()
    res = unit1_logic.evaluate_rules(req.P, req.Q, req.R, req.S, req.action)
    res["_backend_trace"] = _record_trace(
        method="POST",
        path="/api/units/1-logic",
        module="Unit 1: Propositional Logic",
        handler="backend.engines.unit1_logic.evaluate_rules",
        start_ts=t0,
        stages=[
            {"stage": "1. Pydantic Validation", "detail": f"P={req.P}, Q={req.Q}, R={req.R}, S={req.S}, action={req.action}"},
            {"stage": "2. Logic Simplification", "detail": "Applied De Morgan's & Double Negation Laws"},
            {"stage": "3. Inference Engine", "detail": "Executed Modus Ponens / Modus Tollens proof trace"},
            {"stage": "4. Truth Table Generator", "detail": "Evaluated all 2^4 = 16 boolean combinations & verified tautology"},
        ],
        sql_ops=["Pure stateless computation (no SQL write)"],
        request_payload=req.model_dump(),
    )
    return res


@app.post("/api/units/2-combinatorics")
def run_unit2_combinatorics(req: CombinatoricsRequest) -> Dict[str, Any]:
    t0 = time.perf_counter()
    res = unit2_combinatorics.compute_counting(
        n_books=req.n_books,
        r_select=req.r_select,
        dept_counts=req.dept_counts,
        n_bins=req.n_bins,
        r_copies=req.r_copies,
        binomial_n=req.binomial_n,
        binomial_a=req.binomial_a,
        binomial_b=req.binomial_b,
        induction_n=req.induction_n,
        induction_formula=req.induction_formula,
        overdue_days_sample=req.overdue_days_sample,
    )
    res["_backend_trace"] = _record_trace(
        method="POST",
        path="/api/units/2-combinatorics",
        module="Unit 2: Counting & Induction",
        handler="backend.engines.unit2_combinatorics.compute_counting",
        start_ts=t0,
        stages=[
            {"stage": "1. Counting Rules", "detail": f"Computed Sum/Product rules, P({req.n_books},{req.r_select}), C({req.n_books},{req.r_select})"},
            {"stage": "2. Stars & Bars + Binomial", "detail": f"Computed C(n+r-1,r) & (a+b)^{req.binomial_n} terms"},
            {"stage": "3. Induction & WOP", "detail": f"Verified induction formula '{req.induction_formula}' up to n={req.induction_n} & WOP least element"},
        ],
        sql_ops=["Pure combinatorial computation"],
        request_payload=req.model_dump(),
    )
    return res


@app.post("/api/units/3-relations")
def run_unit3_relations(req: RelationsRequest, db: Session = Depends(get_db)) -> Dict[str, Any]:
    t0 = time.perf_counter()
    overview = _serialize_overview(db)
    res = unit3_relations.analyze_relations_and_functions(
        students=overview["students"],
        books=overview["books"],
        categories=overview["categories"],
        borrowings=overview["borrowings"],
        relation_mode=req.relation_mode,
        pigeon_students=req.pigeon_students,
        pigeon_resources=req.pigeon_resources,
        custom_student_id=req.custom_student_id,
    )
    res["_backend_trace"] = _record_trace(
        method="POST",
        path="/api/units/3-relations",
        module="Unit 3: Relations & Functions",
        handler="backend.engines.unit3_relations.analyze_relations_and_functions",
        start_ts=t0,
        stages=[
            {"stage": "1. SQLite Snapshot", "detail": f"Fetched {len(overview['students'])} students, {len(overview['books'])} books, {len(overview['categories'])} categories"},
            {"stage": "2. Function & Pigeon-hole", "detail": "Checked bijectivity of USN↔CardID, g∘f composition & ⌈N/M⌉ collisions"},
            {"stage": "3. Zero-One Matrix & Properties", "detail": f"Built {len(overview['students'])}×{len(overview['students'])} matrix for '{req.relation_mode}' & computed M²"},
            {"stage": "4. Poset Transitive Reduction", "detail": "Computed Floyd-Warshall closure & minimal Hasse covering edges"},
        ],
        sql_ops=[
            "SELECT * FROM students;",
            "SELECT * FROM books;",
            "SELECT * FROM categories;",
            "SELECT * FROM borrowings;",
        ],
        request_payload=req.model_dump(),
    )
    return res


@app.post("/api/units/4-recurrence")
def run_unit4_recurrence(req: RecurrenceRequest) -> Dict[str, Any]:
    t0 = time.perf_counter()
    res = unit4_recurrence.compute_recurrence_suite(
        first_a0=req.first_a0,
        first_c=req.first_c,
        first_d=req.first_d,
        second_c1=req.second_c1,
        second_c2=req.second_c2,
        second_a0=req.second_a0,
        second_a1=req.second_a1,
        periods=req.periods,
        catalog_size=req.catalog_size,
    )
    res["_backend_trace"] = _record_trace(
        method="POST",
        path="/api/units/4-recurrence",
        module="Unit 4: Recurrence Relations",
        handler="backend.engines.unit4_recurrence.compute_recurrence_suite",
        start_ts=t0,
        stages=[
            {"stage": "1. 1st-Order Solver", "detail": f"Solved a_n={req.first_c}a_{{n-1}}+{req.first_d} via iteration & closed form"},
            {"stage": "2. Characteristic Equation", "detail": f"Solved r²-({req.second_c1})r-({req.second_c2})=0 ({res['second_order_demand']['root_type']})"},
            {"stage": "3. Search Complexity", "detail": f"Simulated T(n)=T(⌊n/2⌋)+1 for catalog_size={req.catalog_size}"},
        ],
        sql_ops=["Pure recurrence computation"],
        request_payload=req.model_dump(),
    )
    return res


@app.post("/api/units/5-graphs")
def run_unit5_graphs(req: GraphRequest, db: Session = Depends(get_db)) -> Dict[str, Any]:
    t0 = time.perf_counter()
    overview = _serialize_overview(db)
    res = unit5_graphs.analyze_graph_suite(
        source=req.source,
        target=req.target,
        subgraph_cluster=req.subgraph_cluster,
        huffman_message=req.huffman_message,
        borrowings=overview["borrowings"],
        students=overview["students"],
        books=overview["books"],
    )
    res["_backend_trace"] = _record_trace(
        method="POST",
        path="/api/units/5-graphs",
        module="Unit 5: Graph Theory & Coding",
        handler="backend.engines.unit5_graphs.analyze_graph_suite",
        start_ts=t0,
        stages=[
            {"stage": "1. BFS & Shortest Paths", "detail": f"Computed shortest path {req.source}→{req.target} & 8×8 distance matrix"},
            {"stage": "2. Tarjan's DFS", "detail": "Extracted biconnected blocks, cut-points, bridges, Block Graph & Cut-Point Graph"},
            {"stage": "3. Isomorphism & Huffman", "detail": f"Checked P4 self-complementarity & built Huffman tree for '{req.huffman_message}'"},
        ],
        sql_ops=["SELECT * FROM students, books, borrowings (context snapshot)"],
        request_payload=req.model_dump(),
    )
    return res


@app.post("/api/units/6-optimization")
def run_unit6_optimization(req: OptimizationRequest, db: Session = Depends(get_db)) -> Dict[str, Any]:
    t0 = time.perf_counter()
    overview = _serialize_overview(db)
    res = unit6_optimization.run_optimization_suite(
        a=req.a,
        b=req.b,
        c=req.c,
        x0=req.x0,
        y0=req.y0,
        eval_x=req.eval_x,
        eval_y=req.eval_y,
        learning_rates=req.learning_rates,
        iterations=req.iterations,
        budget=req.budget,
        price_x=req.price_x,
        price_y=req.price_y,
        alpha=req.alpha,
        beta=req.beta,
        books=overview["books"],
    )
    res["_backend_trace"] = _record_trace(
        method="POST",
        path="/api/units/6-optimization",
        module="Unit 6: AI & Optimization",
        handler="backend.engines.unit6_optimization.run_optimization_suite",
        start_ts=t0,
        stages=[
            {"stage": "1. Partial Derivatives & Hessian", "detail": f"Computed ∇L({req.eval_x},{req.eval_y}), det(H), & eigenvalues -> {res['hessian_and_convexity']['classification']}"},
            {"stage": "2. Lagrange Multipliers", "detail": f"Solved constrained U(x,y) s.t. {req.price_x}x+{req.price_y}y={req.budget} -> λ*={res['lagrange_multipliers']['lambda_shadow_price']}"},
            {"stage": "3. Gradient Descent Sweep", "detail": f"Simulated {len(req.learning_rates)} learning rates over {req.iterations} iterations"},
        ],
        sql_ops=["Pure multivariable optimization computation"],
        request_payload=req.model_dump(),
    )
    return res


@app.get("/api/backend/architecture")
def get_backend_architecture(db: Session = Depends(get_db)) -> Dict[str, Any]:
    t0 = time.perf_counter()
    inspector = inspect(engine)
    tables_info = []
    for tbl in inspector.get_table_names():
        cols = [{"name": col["name"], "type": str(col["type"])} for col in inspector.get_columns(tbl)]
        cnt = db.execute(text(f"SELECT COUNT(*) FROM {tbl}")).scalar() or 0
        tables_info.append({"table": tbl, "row_count": cnt, "columns": cols})

    routes_info = [
        {"method": list(r.methods - {"HEAD", "OPTIONS"})[0], "path": r.path, "name": r.name}
        for r in app.routes
        if hasattr(r, "methods") and r.path.startswith("/api/")
    ]

    data = {
        "framework": "FastAPI 0.115 + Uvicorn ASGI + SQLAlchemy 2.0 + SQLite",
        "request_lifecycle": [
            {"step": 1, "layer": "Browser Client (Fetch API)", "role": "Sends JSON HTTP request from interactive UI widgets"},
            {"step": 2, "layer": "Uvicorn ASGI + FastAPI Router", "role": "Routes HTTP method/path & injects SQLAlchemy Session dependency"},
            {"step": 3, "layer": "Pydantic v2 Schema Validator", "role": "Enforces types, bounds & invariants; rejects invalid input with 422"},
            {"step": 4, "layer": "Mathematical Engine Layer (Units 1–6)", "role": "Executes deterministic logic, combinatorics, matrices, recurrences, Tarjan/Huffman graphs & gradient/Hessian optimization"},
            {"step": 5, "layer": "SQLite ACID Persistence + Audit Log", "role": "Commits relational mutations (students, books, borrowings, reservations) & logs execution trace"},
            {"step": 6, "layer": "JSON + _backend_trace Response", "role": "Returns domain results + internal execution trace for live inspection"},
        ],
        "engines": [
            {"unit": "Unit 1", "file": "backend/engines/unit1_logic.py", "capabilities": "Propositional rules, De Morgan simplification, Modus Ponens/Tollens, 16-row truth table"},
            {"unit": "Unit 2", "file": "backend/engines/unit2_combinatorics.py", "capabilities": "Sum/Product rules, P(n,r), C(n,r), Stars & Bars, Binomial, Induction, Well Ordering Principle"},
            {"unit": "Unit 3", "file": "backend/engines/unit3_relations.py", "capabilities": "Cartesian products, Bijections/Composition/Inverse, Pigeon-hole, 0-1 matrices, Hasse diagram, Partitions"},
            {"unit": "Unit 4", "file": "backend/engines/unit4_recurrence.py", "capabilities": "1st-order & 2nd-order recurrences, Characteristic eq (distinct/repeated/complex), Binary search T(n)"},
            {"unit": "Unit 5", "file": "backend/engines/unit5_graphs.py", "capabilities": "BFS paths, Handshaking lemma, Digraphs, Self-complementarity, Tarjan Blocks/Cut-points/Bridges, Huffman codes"},
            {"unit": "Unit 6", "file": "backend/engines/unit6_optimization.py", "capabilities": "Gradients, Hessian eigenvalues & convexity, Lagrange multipliers, Multi-learning-rate Gradient Descent"},
        ],
        "database_tables": tables_info,
        "api_routes": sorted(routes_info, key=lambda x: x["path"]),
        "recent_traces": list(TRACE_BUFFER),
    }
    data["_backend_trace"] = _record_trace(
        method="GET",
        path="/api/backend/architecture",
        module="Backend Inspector",
        handler="backend.main.get_backend_architecture",
        start_ts=t0,
        stages=[
            {"stage": "1. SQLite Schema Introspection", "detail": f"Inspected {len(tables_info)} SQLite tables & live row counts"},
            {"stage": "2. FastAPI Route Reflection", "detail": f"Enumerated {len(routes_info)} REST API endpoints"},
            {"stage": "3. Trace Buffer Read", "detail": f"Attached {len(TRACE_BUFFER)} recent live execution traces"},
        ],
        sql_ops=["PRAGMA table_info(...);", "SELECT COUNT(*) FROM ...;"],
        request_payload={},
    )
    return data


@app.get("/api/backend/logs")
def get_backend_logs(db: Session = Depends(get_db)) -> Dict[str, Any]:
    rows = db.query(ApiExecutionLog).order_by(ApiExecutionLog.id.desc()).limit(30).all()
    return {
        "persisted_logs": [
            {
                "id": r.id,
                "timestamp": r.timestamp.isoformat(),
                "method": r.method,
                "path": r.path,
                "module": r.module,
                "status_code": r.status_code,
                "latency_ms": r.latency_ms,
                "pipeline_summary": r.pipeline_summary,
            }
            for r in rows
        ],
        "recent_traces": list(TRACE_BUFFER),
    }



app.include_router(build_walk_router(_serialize_overview))


# =========================================================================
# ENTERPRISE FEATURES: PUBLIC OPAC, BOOK COPIES, METADATA, SCHEDULER,
# PAYMENTS + PDF RECEIPTS, STUDY SPACES & ACQUISITIONS
# =========================================================================


@app.get("/api/opac/catalog", tags=["Public OPAC"])
@limiter.limit("60/minute")
def public_opac_catalog(
    request: Request,
    q: str = Query(default="", max_length=120),
    category_code: str = Query(default="", max_length=20),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Unauthenticated guest catalog view with live physical copy counts & digital links."""
    overview = _serialize_overview(db)
    books = overview["books"]
    clean_q = q.strip().lower()
    if category_code.strip():
        books = [b for b in books if b["category_code"].upper() == category_code.strip().upper()]
    if clean_q:
        books = [
            b
            for b in books
            if clean_q in b["title"].lower()
            or clean_q in b["author"].lower()
            or clean_q in b["isbn"].lower()
            or clean_q in b["category_code"].lower()
        ]
    return {
        "total_matches": len(books),
        "categories": overview["categories"],
        "books": books,
    }


@app.get("/api/library/books/isbn-lookup/{isbn}", tags=["Metadata & E-Resources"])
def isbn_auto_fetch(
    isbn: str,
    _staff: User = Depends(require_roles("ADMIN", "LIBRARIAN")),
) -> Dict[str, Any]:
    """Auto-populate book metadata using Open Library & Google Books APIs."""
    return fetch_isbn_metadata(isbn)


@app.get("/api/library/eresources", tags=["Metadata & E-Resources"])
def list_digital_eresources(db: Session = Depends(get_db)) -> Dict[str, Any]:
    """List books with attached PDFs, EPUBs, or external digital syllabus/repository links."""
    rows = db.query(Book).filter(Book.eresource_url.isnot(None)).order_by(Book.id).all()
    return {
        "count": len(rows),
        "eresources": [
            {
                "book_id": b.id,
                "isbn": b.isbn,
                "title": b.title,
                "author": b.author,
                "category_code": b.category_code,
                "eresource_url": b.eresource_url,
                "eresource_format": b.eresource_format or "LINK",
                "summary": b.summary,
            }
            for b in rows
        ],
    }


@app.post("/api/library/books/{book_id}/eresource", tags=["Metadata & E-Resources"])
def attach_eresource_link(
    book_id: int,
    req: EresourceAttachRequest,
    current_user: User = Depends(require_roles("ADMIN", "LIBRARIAN")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    book = db.query(Book).filter(Book.id == book_id).first()
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")
    book.eresource_url = req.eresource_url.strip()
    book.eresource_format = req.eresource_format
    record_audit(db, current_user, "ATTACH_ERESOURCE", "book", str(book.id), f"Linked {req.eresource_format} e-resource to '{book.title}'.")
    db.commit()
    return {"success": True, "message": f"Attached {req.eresource_format} e-resource to '{book.title}'.", "overview": _serialize_overview(db)}


@app.post("/api/library/books/{book_id}/eresource-upload", tags=["Metadata & E-Resources"])
async def upload_eresource_file(
    book_id: int,
    file: UploadFile = File(...),
    current_user: User = Depends(require_roles("ADMIN", "LIBRARIAN")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    book = db.query(Book).filter(Book.id == book_id).first()
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")
    ERESOURCE_DIR.mkdir(parents=True, exist_ok=True)
    safe_name = f"book_{book.id}_{Path(file.filename or 'resource.pdf').name.replace(' ', '_')}"
    ext = Path(safe_name).suffix.lower()
    fmt = "EPUB" if ext == ".epub" else "PDF"
    target = ERESOURCE_DIR / safe_name
    content = await file.read()
    target.write_bytes(content)
    book.eresource_url = f"/static/assets/eresources/{safe_name}"
    book.eresource_format = fmt
    record_audit(db, current_user, "UPLOAD_ERESOURCE", "book", str(book.id), f"Uploaded digital {fmt} '{safe_name}' for '{book.title}'.")
    db.commit()
    return {
        "success": True,
        "message": f"Uploaded digital {fmt} for '{book.title}'.",
        "eresource_url": book.eresource_url,
        "overview": _serialize_overview(db),
    }


@app.get("/api/library/copies", tags=["Copy Tracking"])
def list_all_copies(
    book_id: int | None = Query(default=None, ge=1),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    q = db.query(BookCopy).order_by(BookCopy.book_id, BookCopy.id)
    if book_id is not None:
        q = q.filter(BookCopy.book_id == book_id)
    copies = q.all()
    book_map = {b.id: b for b in db.query(Book).all()}
    return {
        "copies": [
            {
                "id": cp.id,
                "book_id": cp.book_id,
                "book_title": book_map[cp.book_id].title if cp.book_id in book_map else "",
                "book_isbn": book_map[cp.book_id].isbn if cp.book_id in book_map else "",
                "accession_number": cp.accession_number,
                "barcode_id": cp.barcode_id,
                "shelf_location": cp.shelf_location,
                "condition": cp.condition,
                "status": cp.status,
            }
            for cp in copies
        ]
    }


@app.get("/api/library/books/{book_id}/copies", tags=["Copy Tracking"])
def list_book_copies(book_id: int, db: Session = Depends(get_db)) -> Dict[str, Any]:
    book = db.query(Book).filter(Book.id == book_id).first()
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")
    copies = db.query(BookCopy).filter(BookCopy.book_id == book_id).order_by(BookCopy.id).all()
    return {
        "book_id": book.id,
        "title": book.title,
        "copies": [
            {
                "id": cp.id,
                "accession_number": cp.accession_number,
                "barcode_id": cp.barcode_id,
                "shelf_location": cp.shelf_location,
                "condition": cp.condition,
                "status": cp.status,
            }
            for cp in copies
        ],
    }


@app.post("/api/library/books/{book_id}/copies", tags=["Copy Tracking"])
def add_physical_copy(
    book_id: int,
    req: BookCopyCreateRequest,
    current_user: User = Depends(require_roles("ADMIN", "LIBRARIAN")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    book = db.query(Book).filter(Book.id == book_id).first()
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")
    seq = db.query(BookCopy).filter(BookCopy.book_id == book.id).count() + 1
    clean_isbn = "".join(ch for ch in book.isbn if ch.isalnum())[-10:] or str(book.id)
    acc = (req.accession_number or f"ACC-{book.id:03d}-{seq:02d}").strip()
    bc = (req.barcode_id or f"BC-{clean_isbn}-{seq:02d}").strip()
    while db.query(BookCopy).filter((BookCopy.accession_number == acc) | (BookCopy.barcode_id == bc)).first():
        seq += 1
        acc = f"ACC-{book.id:03d}-{seq:02d}"
        bc = f"BC-{clean_isbn}-{seq:02d}"
    cp = BookCopy(
        book_id=book.id,
        accession_number=acc,
        barcode_id=bc,
        shelf_location=(req.shelf_location or f"{book.section} · Rack 1").strip(),
        condition=req.condition,
        status=req.status,
    )
    db.add(cp)
    db.flush()
    sync_book_copy_counts(db, book)
    record_audit(db, current_user, "ADD_BOOK_COPY", "book_copy", str(cp.id), f"Added copy {acc} ({bc}) for '{book.title}'.")
    db.commit()
    return {"success": True, "copy_id": cp.id, "accession_number": cp.accession_number, "overview": _serialize_overview(db)}


@app.patch("/api/library/copies/{copy_id}", tags=["Copy Tracking"])
def update_physical_copy(
    copy_id: int,
    req: BookCopyUpdateRequest,
    current_user: User = Depends(require_roles("ADMIN", "LIBRARIAN")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    cp = db.query(BookCopy).filter(BookCopy.id == copy_id).first()
    if not cp:
        raise HTTPException(status_code=404, detail="BookCopy not found")
    if req.shelf_location is not None:
        cp.shelf_location = req.shelf_location.strip()
    if req.condition is not None:
        cp.condition = req.condition
    if req.status is not None:
        cp.status = req.status
    book = db.query(Book).filter(Book.id == cp.book_id).first()
    if book:
        sync_book_copy_counts(db, book)
    record_audit(db, current_user, "UPDATE_BOOK_COPY", "book_copy", str(cp.id), f"Updated {cp.accession_number}: status={cp.status}, condition={cp.condition}.")
    db.commit()
    return {"success": True, "message": f"Updated {cp.accession_number} ({cp.status}, {cp.condition}).", "overview": _serialize_overview(db)}


@app.get("/api/library/copies/{copy_id}/qr", tags=["Copy Tracking"])
def get_copy_qr(copy_id: int, db: Session = Depends(get_db)) -> Response:
    cp = db.query(BookCopy).filter(BookCopy.id == copy_id).first()
    if not cp:
        raise HTTPException(status_code=404, detail="BookCopy not found")
    isbn = cp.book.isbn if cp.book else ""
    svg = generate_qr_svg(f"LIB-COPY:{cp.id}:{cp.accession_number}:{isbn}")
    return Response(content=svg, media_type="image/svg+xml")


@app.post("/api/library/copies/{copy_id}/report-lost", tags=["Financials & Payments"])
def report_lost_copy(
    copy_id: int,
    req: LostReportRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    res = report_lost_copy_service(
        db,
        copy_id=copy_id,
        borrowing_id=req.borrowing_id if req else None,
        notes=req.notes if req else None,
        actor=current_user,
    )
    return {**res, "overview": _serialize_overview(db)}


@app.get("/api/scheduler/status", tags=["Scheduler"])
def scheduler_status(
    _staff: User = Depends(require_roles("ADMIN", "LIBRARIAN")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    return get_scheduler_status(db)


@app.post("/api/scheduler/run-now", tags=["Scheduler"])
def scheduler_run_now(
    current_user: User = Depends(require_roles("ADMIN", "LIBRARIAN")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    res = run_nightly_maintenance_job(db=db, trigger_type="MANUAL", actor=current_user)
    return {**res, "scheduler": get_scheduler_status(db), "overview": _serialize_overview(db)}


@app.post("/api/payments/create-order", tags=["Financials & Payments"])
def create_payment_order(
    req: PaymentOrderCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    if current_user.role == "STUDENT" and current_user.student_id != req.student_id:
        raise HTTPException(status_code=403, detail="Students can only pay for their own account")
    return create_payment_order_service(
        db,
        student_id=req.student_id,
        amount=req.amount,
        payment_type=req.payment_type,
        provider=req.provider,
        borrowing_id=req.borrowing_id,
        copy_id=req.copy_id,
        actor=current_user,
    )


@app.post("/api/payments/webhook", tags=["Financials & Payments"])
def payment_webhook(
    req: PaymentWebhookRequest,
    x_webhook_signature: str = Header(default=""),
    current_user: User | None = Depends(get_optional_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    return process_payment_webhook_service(
        db,
        gateway_order_id=req.gateway_order_id,
        gateway_payment_id=req.gateway_payment_id,
        status_val=req.status,
        signature=x_webhook_signature,
        actor=current_user,
    )


@app.get("/api/payments/history", tags=["Financials & Payments"])
def payment_history(
    student_id: int | None = Query(default=None, ge=1),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    q = db.query(PaymentTransaction).order_by(PaymentTransaction.id.desc())
    if current_user.role == "STUDENT":
        q = q.filter(PaymentTransaction.student_id == current_user.student_id)
    elif student_id is not None:
        q = q.filter(PaymentTransaction.student_id == student_id)
    txs = q.limit(50).all()
    stu_map = {s.id: s for s in db.query(Student).all()}
    return {
        "transactions": [
            {
                "id": tx.id,
                "student_id": tx.student_id,
                "student_usn": stu_map[tx.student_id].usn if tx.student_id in stu_map else "",
                "payment_type": tx.payment_type,
                "amount_inr": round(tx.amount_inr, 2),
                "provider": tx.provider,
                "gateway_order_id": tx.gateway_order_id,
                "gateway_payment_id": tx.gateway_payment_id,
                "status": tx.status,
                "receipt_number": tx.receipt_number,
                "receipt_pdf_url": f"/api/payments/receipt/{tx.receipt_number}/pdf",
                "created_at": tx.created_at.isoformat() if tx.created_at else None,
            }
            for tx in txs
        ]
    }


@app.get("/api/payments/receipt/{receipt_number}/pdf", tags=["Financials & Payments"])
def download_payment_receipt_pdf(receipt_number: str, db: Session = Depends(get_db)) -> Response:
    tx = db.query(PaymentTransaction).filter(PaymentTransaction.receipt_number == receipt_number).first()
    if not tx:
        raise HTTPException(status_code=404, detail="Receipt not found")
    student = db.query(Student).filter(Student.id == tx.student_id).first()
    pdf_bytes = build_receipt_pdf(tx, student)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{tx.receipt_number}.pdf"'},
    )


@app.get("/api/spaces/seats", tags=["Reading Room & Acquisitions"])
def get_study_spaces(
    booking_date: str | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    sid = current_user.student_id if current_user.role == "STUDENT" else None
    return list_spaces_overview(db, booking_date=booking_date, student_id=sid)


@app.post("/api/spaces/book", tags=["Reading Room & Acquisitions"])
def book_study_seat(
    req: SeatBookingRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    target_sid = current_user.student_id if current_user.role == "STUDENT" else req.student_id
    if not target_sid:
        raise HTTPException(status_code=400, detail="student_id is required when booking from staff desk")
    res = book_seat_service(db, seat_id=req.seat_id, student_id=target_sid, booking_date=req.booking_date, slot=req.slot, actor=current_user)
    return {**res, "spaces": list_spaces_overview(db, booking_date=req.booking_date, student_id=current_user.student_id if current_user.role == "STUDENT" else None)}


@app.post("/api/spaces/bookings/{booking_id}/cancel", tags=["Reading Room & Acquisitions"])
def cancel_study_seat_booking(
    booking_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    res = cancel_seat_booking_service(db, booking_id=booking_id, current_user=current_user)
    return {**res, "spaces": list_spaces_overview(db, student_id=current_user.student_id if current_user.role == "STUDENT" else None)}


@app.get("/api/acquisitions", tags=["Reading Room & Acquisitions"])
def get_acquisitions(
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    return list_acquisitions_overview(db)


@app.post("/api/acquisitions/request", tags=["Reading Room & Acquisitions"])
def request_acquisition(
    req: AcquisitionCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    res = create_acquisition_request_service(
        db,
        requester=current_user,
        title=req.title,
        author=req.author,
        department=req.department,
        estimated_cost_inr=req.estimated_cost_inr,
        isbn=req.isbn,
        notes=req.notes,
    )
    return {**res, "acquisitions": list_acquisitions_overview(db)}


@app.patch("/api/acquisitions/{request_id}", tags=["Reading Room & Acquisitions"])
def update_acquisition(
    request_id: int,
    req: AcquisitionUpdateRequest,
    current_user: User = Depends(require_roles("ADMIN", "LIBRARIAN")),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    res = update_acquisition_service(
        db,
        request_id=request_id,
        status_val=req.status,
        vendor_name=req.vendor_name,
        po_number=req.po_number,
        estimated_cost_inr=req.estimated_cost_inr,
        actor=current_user,
    )
    return {**res, "acquisitions": list_acquisitions_overview(db)}


# Serve Frontend Static Assets with no-cache in dev/demo so browser always gets fresh UI
if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


@app.middleware("http")
async def _no_stale_static_cache(request: Request, call_next):
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store, max-age=0"
    return response


@app.get("/")
def serve_index():
    index_path = FRONTEND_DIR / "index.html"
    if not index_path.exists():
        return JSONResponse({"error": "Frontend index.html not found"}, status_code=404)
    return FileResponse(str(index_path), headers={"Cache-Control": "no-store, max-age=0"})
