"""Full circulation service: copy-aware issue/return, renewals, fines, hold expiration & audit log."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from backend.config import get_settings
from backend.database import AuditLog, Book, BookCopy, Borrowing, Reservation, Student, User
from backend.engines import unit1_logic

settings = get_settings()


def _ensure_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def sync_book_copy_counts(db: Session, book: Book) -> None:
    """Keep Book.total_copies and Book.available_copies synchronized with physical BookCopy rows."""
    copies = db.query(BookCopy).filter(BookCopy.book_id == book.id).all()
    if copies:
        book.total_copies = sum(1 for c in copies if c.status != "Lost")
        book.available_copies = sum(1 for c in copies if c.status == "Available")


def record_audit(
    db: Session,
    actor: Optional[User],
    action: str,
    entity_type: str,
    entity_id: str,
    details: str,
) -> None:
    """Persist an immutable audit log entry in the current DB session."""
    db.add(
        AuditLog(
            actor_username=actor.username if actor else "system",
            actor_role=actor.role if actor else "LIBRARIAN",
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id),
            details=details,
        )
    )


def issue_facts(db: Session, student: Student, book: Book, target_copy: Optional[BookCopy] = None) -> Dict[str, Any]:
    """The four propositions (P, Q, R, S) behind every issue decision, read from the live database."""
    has_copies_table = db.query(BookCopy).filter(BookCopy.book_id == book.id).count() > 0
    if target_copy is None and has_copies_table:
        target_copy = (
            db.query(BookCopy)
            .filter(BookCopy.book_id == book.id, BookCopy.status == "Available")
            .order_by(BookCopy.id.asc())
            .first()
        )
    active_count = (
        db.query(Borrowing)
        .filter(Borrowing.student_id == student.id, Borrowing.status.in_(["ACTIVE", "OVERDUE"]))
        .count()
    )
    already_has_book = (
        db.query(Borrowing)
        .filter(
            Borrowing.student_id == student.id,
            Borrowing.book_id == book.id,
            Borrowing.status.in_(["ACTIVE", "OVERDUE"]),
        )
        .first()
        is not None
    )
    waiting_others = (
        db.query(Reservation)
        .filter(
            Reservation.book_id == book.id,
            Reservation.status == "WAITING",
            Reservation.student_id != student.id,
        )
        .order_by(Reservation.priority_rank)
        .all()
    )
    own_res = (
        db.query(Reservation)
        .filter(
            Reservation.book_id == book.id,
            Reservation.student_id == student.id,
            Reservation.status == "WAITING",
        )
        .first()
    )

    p_val = student.is_eligible and (active_count < student.borrow_limit) and (not already_has_book)
    q_val = (target_copy is not None) if has_copies_table else (book.available_copies > 0)
    r_val = student.has_overdue or (student.fine_balance > 0)
    s_val = len(waiting_others) > 0 and (own_res is None or waiting_others[0].priority_rank < own_res.priority_rank)

    return {
        "p": p_val,
        "q": q_val,
        "r": r_val,
        "s": s_val,
        "active_count": active_count,
        "already_has_book": already_has_book,
        "own_reservation": own_res,
    }


def issue_book_service(
    db: Session,
    student_id: int,
    book_id: int,
    actor: Optional[User] = None,
    copy_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Issue a specific or available BookCopy enforcing Unit 1 logic & waitlist priority."""
    student = db.query(Student).filter(Student.id == student_id).first()
    book = db.query(Book).filter(Book.id == book_id).first()
    if not student or not book:
        raise HTTPException(status_code=404, detail="Student or Book not found")

    target_copy: Optional[BookCopy] = None
    if copy_id is not None:
        target_copy = db.query(BookCopy).filter(BookCopy.id == copy_id, BookCopy.book_id == book.id).first()
        if not target_copy:
            raise HTTPException(status_code=404, detail="Physical BookCopy not found for this book")
        if target_copy.status != "Available":
            raise HTTPException(status_code=400, detail=f"Copy {target_copy.accession_number} status is '{target_copy.status}', not Available")
    else:
        target_copy = (
            db.query(BookCopy)
            .filter(BookCopy.book_id == book.id, BookCopy.status == "Available")
            .order_by(BookCopy.id.asc())
            .first()
        )

    facts = issue_facts(db, student, book, target_copy)
    active_count, already_has_book, own_res = facts["active_count"], facts["already_has_book"], facts["own_reservation"]
    p_val, q_val, r_val, s_val = facts["p"], facts["q"], facts["r"], facts["s"]
    has_copies_table = db.query(BookCopy).filter(BookCopy.book_id == book.id).count() > 0

    logic_result = unit1_logic.evaluate_rules(p=p_val, q=q_val, r=r_val, s=s_val, action="ISSUE")

    issued = False
    issued_copy_acc = None
    if logic_result["decisions"]["can_issue"]:
        now = datetime.now(timezone.utc)
        if target_copy:
            target_copy.status = "Issued"
            issued_copy_acc = target_copy.accession_number
        loan = Borrowing(
            student_id=student.id,
            book_id=book.id,
            copy_id=target_copy.id if target_copy else None,
            issued_at=now,
            due_at=now + timedelta(days=settings.loan_days),
            status="ACTIVE",
            renewals_count=0,
            max_renewals=settings.max_renewals,
        )
        db.add(loan)
        if has_copies_table:
            sync_book_copy_counts(db, book)
        else:
            book.available_copies -= 1
        if own_res is not None:
            own_res.status = "FULFILLED"
        db.flush()
        copy_note = f" [Copy {issued_copy_acc}]" if issued_copy_acc else ""
        record_audit(
            db,
            actor,
            "ISSUE_BOOK",
            "borrowing",
            str(loan.id),
            f"Issued '{book.title}'{copy_note} to {student.usn} (due {loan.due_at.date()}).",
        )
        db.commit()
        issued = True
        message = f"Issued '{book.title}'{copy_note} to {student.name} ({student.usn}) via Unit 1 Modus Ponens."
    else:
        reasons = []
        if already_has_book:
            reasons.append("student already holds an active copy")
        if not student.is_eligible:
            reasons.append("student card is marked ineligible")
        if active_count >= student.borrow_limit:
            reasons.append(f"borrow limit reached ({active_count}/{student.borrow_limit})")
        if r_val:
            reasons.append(f"overdue/fine active ({student.overdue_days}d, ₹{student.fine_balance:.0f})")
        if not q_val:
            reasons.append("0 copies available")
        if s_val:
            reasons.append("another student is ahead in reservation queue")
        record_audit(
            db,
            actor,
            "ISSUE_DENIED",
            "book",
            str(book.id),
            f"Denied '{book.title}' for {student.usn}: {'; '.join(reasons)}.",
        )
        db.commit()
        message = "Issue denied by Unit 1 Logic Engine: " + "; ".join(reasons) + "."

    return {
        "success": issued,
        "message": message,
        "copy_accession": issued_copy_acc,
        "logic_evaluation": logic_result,
        "context": {
            "p_val": p_val,
            "q_val": q_val,
            "r_val": r_val,
            "s_val": s_val,
            "active_count": active_count,
            "student_usn": student.usn,
            "book_title": book.title,
            "avail": book.available_copies,
        },
    }


def return_book_service(db: Session, borrowing_id: int, actor: Optional[User] = None) -> Dict[str, Any]:
    """Process book return, restore physical BookCopy status, assess overdue fines, and notify waiter."""
    borrowing = db.query(Borrowing).filter(Borrowing.id == borrowing_id).first()
    if not borrowing:
        raise HTTPException(status_code=404, detail="Borrowing record not found")
    if borrowing.status == "RETURNED":
        raise HTTPException(status_code=400, detail="Book already returned")

    student = db.query(Student).filter(Student.id == borrowing.student_id).first()
    book = db.query(Book).filter(Book.id == borrowing.book_id).first()

    now = datetime.now(timezone.utc)
    due_utc = _ensure_utc(borrowing.due_at)
    overdue_days = max(0, (now - due_utc).days)
    assessed_fine = float(overdue_days * settings.fine_per_day_inr) if overdue_days > 0 else float(borrowing.fine_amount or 0.0)

    borrowing.status = "RETURNED"
    borrowing.returned_at = now
    borrowing.fine_amount = assessed_fine

    copy_acc = None
    if borrowing.copy_id:
        copy = db.query(BookCopy).filter(BookCopy.id == borrowing.copy_id).first()
        if copy:
            if copy.status != "Lost":
                copy.status = "Available"
            copy_acc = copy.accession_number
    if book:
        if db.query(BookCopy).filter(BookCopy.book_id == book.id).count() > 0:
            sync_book_copy_counts(db, book)
        else:
            book.available_copies = min(book.total_copies, book.available_copies + 1)

    db.flush()

    remaining_overdue = (
        db.query(Borrowing)
        .filter(Borrowing.student_id == borrowing.student_id, Borrowing.status == "OVERDUE")
        .count()
    )
    if student:
        if assessed_fine > 0 and not borrowing.fine_paid and student.fine_balance < assessed_fine:
            student.fine_balance = float(assessed_fine)
        if remaining_overdue == 0:
            student.has_overdue = False
            student.overdue_days = 0

    next_res = (
        db.query(Reservation)
        .filter(Reservation.book_id == borrowing.book_id, Reservation.status == "WAITING")
        .order_by(Reservation.priority_rank)
        .first()
    )
    res_note = ""
    if next_res:
        waiter = db.query(Student).filter(Student.id == next_res.student_id).first()
        if waiter:
            res_note = f" Waitlist Rank #1 ({waiter.name}) can now be issued this copy."

    copy_note = f" [Copy {copy_acc}]" if copy_acc else ""
    fine_note = f" Assessed overdue fine: ₹{assessed_fine:.0f}." if assessed_fine > 0 else ""
    record_audit(
        db,
        actor,
        "RETURN_BOOK",
        "borrowing",
        str(borrowing.id),
        f"Returned '{book.title if book else borrowing.book_id}'{copy_note} for {student.usn if student else borrowing.student_id}.{fine_note}",
    )
    db.commit()

    logic_result = unit1_logic.evaluate_rules(p=True, q=True, r=False, s=bool(next_res), action="RETURN")
    return {
        "success": True,
        "message": f"Returned '{book.title if book else 'Book'}'{copy_note}.{fine_note}{res_note}",
        "copy_accession": copy_acc,
        "assessed_fine_inr": assessed_fine,
        "remaining_overdue": remaining_overdue,
        "logic_evaluation": logic_result,
    }


def renew_book_service(db: Session, borrowing_id: int, actor: Optional[User] = None) -> Dict[str, Any]:
    """Renew an active loan (+7 days) if within renewal limit, not overdue, and no waitlist exists."""
    borrowing = db.query(Borrowing).filter(Borrowing.id == borrowing_id).first()
    if not borrowing:
        raise HTTPException(status_code=404, detail="Borrowing record not found")
    if borrowing.status != "ACTIVE":
        return {"success": False, "message": f"Cannot renew: borrowing status is {borrowing.status}."}

    student = db.query(Student).filter(Student.id == borrowing.student_id).first()
    book = db.query(Book).filter(Book.id == borrowing.book_id).first()
    if not student or not book:
        raise HTTPException(status_code=404, detail="Student or Book not found")

    if not student.is_eligible or student.has_overdue or student.fine_balance > 0:
        return {"success": False, "message": "Renewal denied: student has overdue loans, unpaid fines, or blocked card."}

    if borrowing.renewals_count >= borrowing.max_renewals:
        return {
            "success": False,
            "message": f"Renewal denied: maximum renewals reached ({borrowing.renewals_count}/{borrowing.max_renewals}).",
        }

    waiting_other = (
        db.query(Reservation)
        .filter(
            Reservation.book_id == borrowing.book_id,
            Reservation.status == "WAITING",
            Reservation.student_id != borrowing.student_id,
        )
        .first()
    )
    if waiting_other:
        return {"success": False, "message": "Renewal denied: another student is waiting in the reservation queue."}

    due_utc = _ensure_utc(borrowing.due_at)
    borrowing.due_at = due_utc + timedelta(days=settings.renewal_days)
    borrowing.renewals_count += 1
    record_audit(
        db,
        actor,
        "RENEW_BOOK",
        "borrowing",
        str(borrowing.id),
        f"Renewed '{book.title}' for {student.usn} (renewal {borrowing.renewals_count}/{borrowing.max_renewals}, new due {borrowing.due_at.date()}).",
    )
    db.commit()
    return {
        "success": True,
        "message": f"Renewed '{book.title}' until {borrowing.due_at.date()} ({borrowing.renewals_count}/{borrowing.max_renewals}).",
        "new_due_at": borrowing.due_at.isoformat(),
        "renewals_count": borrowing.renewals_count,
    }


def pay_fine_service(
    db: Session,
    student_id: int,
    amount: Optional[float] = None,
    actor: Optional[User] = None,
) -> Dict[str, Any]:
    """Record fine payment for a student and clear fine locks when balance reaches 0."""
    student = db.query(Student).filter(Student.id == student_id).first()
    if not student:
        raise HTTPException(status_code=404, detail="Student not found")

    outstanding = float(student.fine_balance or 0.0)
    if outstanding <= 0:
        return {"success": True, "message": f"{student.name} has no outstanding fines.", "remaining_fine_inr": 0.0}

    paid = outstanding if amount is None else min(outstanding, float(amount))
    student.fine_balance = round(max(0.0, outstanding - paid), 2)
    if student.fine_balance == 0.0:
        loans = db.query(Borrowing).filter(Borrowing.student_id == student.id, Borrowing.fine_amount > 0).all()
        for ln in loans:
            ln.fine_paid = True

    record_audit(
        db,
        actor,
        "PAY_FINE",
        "student",
        str(student.id),
        f"Collected ₹{paid:.2f} fine from {student.usn}; remaining ₹{student.fine_balance:.2f}.",
    )
    db.commit()
    return {
        "success": True,
        "message": f"Paid ₹{paid:.2f} for {student.name}. Remaining balance: ₹{student.fine_balance:.2f}.",
        "paid_inr": paid,
        "remaining_fine_inr": student.fine_balance,
    }


def sweep_overdues_service(db: Session, actor: Optional[User] = None) -> Dict[str, Any]:
    """Scan active borrowings past due_at, flag OVERDUE, compute fines, and sync student flags."""
    now = datetime.now(timezone.utc)
    active_loans = db.query(Borrowing).filter(Borrowing.status.in_(["ACTIVE", "OVERDUE"])).all()
    newly_flagged = 0
    total_overdue = 0

    student_overdue_days: Dict[int, int] = {}
    student_fines: Dict[int, float] = {}

    for br in active_loans:
        due_utc = _ensure_utc(br.due_at)
        if now > due_utc:
            days = max(1, (now - due_utc).days)
            if br.status != "OVERDUE":
                br.status = "OVERDUE"
                newly_flagged += 1
            fine = float(days * settings.fine_per_day_inr)
            br.fine_amount = fine
            total_overdue += 1
            student_overdue_days[br.student_id] = max(student_overdue_days.get(br.student_id, 0), days)
            if not br.fine_paid:
                student_fines[br.student_id] = student_fines.get(br.student_id, 0.0) + fine

    for sid, max_days in student_overdue_days.items():
        st = db.query(Student).filter(Student.id == sid).first()
        if st:
            st.has_overdue = True
            st.overdue_days = max_days
            st.fine_balance = max(float(st.fine_balance or 0.0), float(student_fines.get(sid, 0.0)))

    record_audit(
        db,
        actor,
        "OVERDUE_SWEEP",
        "system",
        "borrowings",
        f"Overdue sweep completed: {total_overdue} overdue loans ({newly_flagged} newly flagged).",
    )
    db.commit()
    return {
        "success": True,
        "newly_flagged": newly_flagged,
        "total_overdue": total_overdue,
        "affected_students": len(student_overdue_days),
    }


def expire_stale_holds_service(db: Session, actor: Optional[User] = None) -> Dict[str, Any]:
    """Expire WAITING reservations past hold_expires_at (default 48h) so unclaimed holds release cleanly."""
    now = datetime.now(timezone.utc)
    waiting = db.query(Reservation).filter(Reservation.status == "WAITING").all()
    expired_count = 0
    for res in waiting:
        cutoff = _ensure_utc(res.hold_expires_at) if res.hold_expires_at else (_ensure_utc(res.reserved_at) + timedelta(hours=settings.hold_expiry_hours))
        if now > cutoff:
            res.status = "EXPIRED"
            expired_count += 1
    if expired_count > 0:
        record_audit(
            db,
            actor,
            "EXPIRE_HOLDS",
            "reservations",
            "waitlist",
            f"Auto-expired {expired_count} unclaimed reservation(s) past {settings.hold_expiry_hours}h hold window.",
        )
        db.commit()
    return {"success": True, "holds_expired": expired_count, "hold_expiry_hours": settings.hold_expiry_hours}
