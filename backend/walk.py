"""The walk: one borrow request carried through all six units.

Every number is derived from the chosen student, the chosen book and the live database, so two different
choices give two different sets of results. Where the library data has no real figure (weekly return rate,
book prices, budget), the value is a stated assumption and is sent to the page as one.
"""

from __future__ import annotations

import os
from itertools import combinations, islice
from typing import Any, Callable, Dict, List

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session

from backend.database import Book, Student, get_db
from backend.engines import (
    ai_search_recommender,
    unit1_logic,
    unit2_combinatorics,
    unit3_relations,
    unit4_recurrence,
    unit5_graphs,
    unit6_optimization,
)
from backend.services.circulation import issue_facts
from backend.services.operations import generate_qr_svg

# Where a scanned QR code leads. Set PUBLIC_URL to point it somewhere else.
PUBLIC_URL = os.getenv("PUBLIC_URL", "https://neonjava.github.io/Vidyora/")
DESK_NODE = "D"
# Library wing (as stored on a book) -> room on the Unit 5 floor graph
WING_NODE = {"Wing A": "A", "Wing B": "B", "Wing C": "C", "Wing D": "E", "Wing E": "F"}

WEEKLY_RETURN_RATE = 0.5  # a 14 day loan: about half of the copies out come back each week
PRICE_THIS, PRICE_OTHER, BUDGET = 600.0, 450.0, 6000.0
WEEKS = 8
OPEN_LOAN = {"ACTIVE", "OVERDUE"}


def _logic(db: Session, student: Student, book: Book) -> Dict[str, Any]:
    facts = issue_facts(db, student, book)
    result = unit1_logic.evaluate_rules(facts["p"], facts["q"], facts["r"], facts["s"], "ISSUE")
    reasons: List[str] = []
    if facts["already_has_book"]:
        reasons.append("the student already holds a copy")
    if not student.is_eligible:
        reasons.append("the library card is blocked")
    if facts["active_count"] >= student.borrow_limit:
        reasons.append(f"the borrow limit is reached ({facts['active_count']} of {student.borrow_limit})")
    if facts["r"]:
        reasons.append(f"there is an overdue book or unpaid fine (₹{student.fine_balance:.0f})")
    if not facts["q"]:
        reasons.append("no copy is on the shelf")
    if facts["s"]:
        reasons.append("someone is ahead in the queue")
    already_queued = facts["own_reservation"] is not None
    if result["decisions"]["can_issue"]:
        verdict = "ISSUE"
    elif result["decisions"]["can_reserve"] and not facts["already_has_book"]:
        verdict = "QUEUED" if already_queued else "RESERVE"
    else:
        verdict = "REFUSE"
    return {**result, "verdict": verdict, "reasons": reasons}


def _counting(student: Student, book: Dict[str, Any], snap: Dict[str, Any]) -> Dict[str, Any]:
    held = {br["book_id"] for br in snap["borrowings"] if br["student_id"] == student.id and br["status"] in OPEN_LOAN}
    open_titles = [b for b in snap["books"] if b["available_copies"] > 0 and b["id"] not in held]
    slots = max(0, student.borrow_limit - len(held))
    n = min(30, max(1, len(open_titles)))
    r = min(slots, n)

    per_category: Dict[str, int] = {}
    for b in open_titles:
        per_category[b["category_code"]] = per_category.get(b["category_code"], 0) + 1

    waits = [s["overdue_days"] for s in snap["students"] if s["overdue_days"] > 0]
    result = unit2_combinatorics.compute_counting(
        n_books=n,
        r_select=r,
        dept_counts=list(per_category.values()) or [1],
        n_bins=3,
        r_copies=book["total_copies"],
        binomial_n=min(12, max(1, book["total_copies"])),
        binomial_a=0.8,
        binomial_b=0.2,
        induction_n=min(15, n),
        induction_formula="subset_sum",
        overdue_days_sample=waits,
    )
    result["slots_left"] = slots
    result["open_titles"] = len(open_titles)
    result["categories_open"] = per_category
    result["sample_bundles"] = [
        [b["id"] for b in bundle] for bundle in islice(combinations(open_titles, r), 6)
    ] if r else []
    return result


def _relations(student: Student, book: Dict[str, Any], snap: Dict[str, Any], mode: str) -> Dict[str, Any]:
    wanting = {br["student_id"] for br in snap["borrowings"] if br["book_id"] == book["id"] and br["status"] in OPEN_LOAN}
    wanting |= {rs["student_id"] for rs in snap["reservations"] if rs["book_id"] == book["id"] and rs["status"] == "WAITING"}
    wanting.add(student.id)
    result = unit3_relations.analyze_relations_and_functions(
        students=snap["students"],
        books=snap["books"],
        categories=snap["categories"],
        borrowings=snap["borrowings"],
        relation_mode=mode,
        pigeon_students=len(wanting),
        pigeon_resources=max(1, book["total_copies"]),
        custom_student_id=student.id,
    )
    categories = {c["code"]: c for c in snap["categories"]}
    chain: List[str] = []
    code = book["category_code"]
    while code in categories and code not in chain:
        chain.insert(0, code)
        code = categories[code]["parent_code"]
    category = categories.get(book["category_code"], {})
    result["this_request"] = {
        "student_chain": [student.usn, student.card_id, student.department],
        "book_chain": [book["isbn"], book["category_code"], category.get("section", book["section"])],
        "category_chain": chain,
        "already_borrowed_pair": any(
            br["student_id"] == student.id and br["book_id"] == book["id"] for br in snap["borrowings"]
        ),
    }
    return result


def _recurrence(book: Dict[str, Any], snap: Dict[str, Any]) -> Dict[str, Any]:
    total, shelf = book["total_copies"], book["available_copies"]
    take_up = book["demand_score"] / 200.0
    c = round(1.0 - take_up - WEEKLY_RETURN_RATE, 4)
    d = round(WEEKLY_RETURN_RATE * total, 4)
    waiting = sum(1 for rs in snap["reservations"] if rs["book_id"] == book["id"] and rs["status"] == "WAITING")
    a0 = float(waiting + 1)
    a1 = float(waiting + (total - shelf) + 1)
    c2 = round(book["demand_score"] / 500.0, 4)
    return {
        "shelf": unit4_recurrence.solve_first_order(shelf, c, d, WEEKS),
        "settles_at": round(d / (1.0 - c), 2),
        "interest": unit4_recurrence.solve_second_order(0.6, c2, a0, a1, WEEKS),
        # (r - 1/2)^2 = 0: interest that fades after a new edition, the repeated root case
        "fading": unit4_recurrence.solve_second_order(1.0, -0.25, a0, a1, WEEKS),
        "search": unit4_recurrence.analyze_search_recurrence(max(2, sum(b["total_copies"] for b in snap["books"]))),
        "assumptions": {"weekly_return_rate": WEEKLY_RETURN_RATE, "weekly_take_up": take_up, "total_copies": total},
    }


def _graphs(book: Dict[str, Any], snap: Dict[str, Any]) -> Dict[str, Any]:
    target = WING_NODE.get(book["section"][:6], "A")
    result = unit5_graphs.analyze_graph_suite(
        source=DESK_NODE,
        target=target,
        huffman_message=book["isbn"],
        borrowings=snap["borrowings"],
        students=snap["students"],
        books=snap["books"],
    )
    result["wing"] = book["section"]
    return result


def _optimization(book: Dict[str, Any], snap: Dict[str, Any]) -> Dict[str, Any]:
    others = [b for b in snap["books"] if b["id"] != book["id"]]
    same = [b for b in others if b["category_code"] == book["category_code"]]
    partner = max(same or others or [book], key=lambda b: b["demand_score"])

    def shortfall(b: Dict[str, Any]) -> float:
        out = b["total_copies"] - b["available_copies"]
        waiting = sum(1 for rs in snap["reservations"] if rs["book_id"] == b["id"] and rs["status"] == "WAITING")
        return round(out + waiting + b["demand_score"] / 50.0, 2)

    a = round(1 + book["demand_score"] / 100.0, 2)
    b = round(1 + partner["demand_score"] / 100.0, 2)
    c = 0.8
    # Step sizes are chosen around the stability limit 2 / (largest eigenvalue) of this book's Hessian
    spread = ((2 * a - 2 * b) ** 2 + 4 * c * c) ** 0.5
    limit = 2.0 / ((2 * a + 2 * b + spread) / 2.0)
    rates = [round(limit * k, 4) for k in (0.08, 0.45, 0.85, 1.04)]

    result = unit6_optimization.run_optimization_suite(
        a=a, b=b, c=c,
        x0=shortfall(book), y0=shortfall(partner),
        eval_x=0.0, eval_y=0.0,
        learning_rates=rates,
        iterations=40,
        budget=BUDGET, price_x=PRICE_THIS, price_y=PRICE_OTHER,
        alpha=round(book["demand_score"] / 100.0, 2),
        beta=round(partner["demand_score"] / 100.0, 2),
        books=snap["books"],
    )
    result["partner"] = {"id": partner["id"], "title": partner["title"]}
    result["coefficients"] = {"a": a, "b": b, "c": c, "x0": shortfall(book), "y0": shortfall(partner)}
    result["assumptions"] = {"price_this": PRICE_THIS, "price_partner": PRICE_OTHER, "budget": BUDGET}
    return result


def build_router(snapshot: Callable[[Session], Dict[str, Any]]) -> APIRouter:
    router = APIRouter(tags=["Walk"])

    @router.get("/api/walk/{student_id}/{book_id}")
    def walk(
        student_id: int,
        book_id: int,
        relation: str = Query(default="same_department", pattern="^(same_department|same_semester|senior_or_equal|borrow_limit_leq)$"),
        db: Session = Depends(get_db),
    ) -> Dict[str, Any]:
        student = db.query(Student).filter(Student.id == student_id).first()
        book = db.query(Book).filter(Book.id == book_id).first()
        if not student or not book:
            raise HTTPException(status_code=404, detail="Student or Book not found")
        snap = snapshot(db)
        book_row = next(b for b in snap["books"] if b["id"] == book_id)
        picks = ai_search_recommender.hybrid_recommendations(
            student_id=student_id,
            students=snap["students"],
            books=snap["books"],
            borrowings=snap["borrowings"],
            reservations=snap["reservations"],
            categories=snap["categories"],
            top_k=3,
        )
        return {
            "student_id": student_id,
            "book_id": book_id,
            "logic": _logic(db, student, book),
            "counting": _counting(student, book_row, snap),
            "relations": _relations(student, book_row, snap, relation),
            "recurrence": _recurrence(book_row, snap),
            "graphs": _graphs(book_row, snap),
            "optimization": _optimization(book_row, snap),
            "next_reads": picks["recommendations"],
        }

    @router.get("/api/walk/{student_id}/{book_id}/qr")
    def walk_qr(student_id: int, book_id: int) -> Response:
        return Response(generate_qr_svg(f"{PUBLIC_URL}#walk/{student_id}/{book_id}"), media_type="image/svg+xml")

    @router.get("/api/kit/{kind}/{ident}/qr")
    def kit_qr(kind: str, ident: str) -> Response:
        """QR for the printed demo kit: a student card, a book tag or a room sign."""
        rooms = {node["id"] for node in unit5_graphs.DEFAULT_NODES}
        valid = (kind in {"card", "tag"} and ident.isdigit()) or (kind == "room" and ident in rooms)
        if not valid:
            raise HTTPException(status_code=404, detail="Unknown card, tag or room")
        return Response(generate_qr_svg(f"{PUBLIC_URL}#{kind}/{ident}"), media_type="image/svg+xml")

    return router
