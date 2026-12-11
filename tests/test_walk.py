"""The walk must work for every student and book, and agree with what the issue desk then does."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.database import init_db
from backend.main import app


@pytest.fixture(autouse=True)
def reset_db():
    init_db(force_reseed=True)
    yield
    init_db(force_reseed=True)


def test_walk_every_pair_and_results_differ():
    with TestClient(app) as client:
        seen = set()
        for student_id in range(1, 7):
            for book_id in range(1, 9):
                res = client.get(f"/api/walk/{student_id}/{book_id}")
                assert res.status_code == 200, res.text
                data = res.json()
                assert data["logic"]["verdict"] in {"ISSUE", "RESERVE", "QUEUED", "REFUSE"}
                assert data["recurrence"]["shelf"]["max_numerical_error"] < 1e-6
                assert data["recurrence"]["interest"]["max_numerical_error"] < 1e-6
                assert data["recurrence"]["fading"]["root_type"] == "REPEATED_REAL_ROOT"
                assert data["graphs"]["path_and_distances"]["shortest_path"][0] == "D"
                runs = data["optimization"]["gradient_descent_experiments"]
                assert runs[1]["status"] == "CONVERGED"
                assert runs[3]["status"] in {"DIVERGING", "DIVERGED"}
                seen.add((data["counting"]["slots_left"], data["logic"]["verdict"], data["optimization"]["coefficients"]["x0"]))
        assert len(seen) > 8


def test_walk_verdict_matches_issue_desk():
    with TestClient(app) as client:
        for student_id in range(1, 7):
            for book_id in range(1, 9):
                init_db(force_reseed=True)
                verdict = client.get(f"/api/walk/{student_id}/{book_id}").json()["logic"]["verdict"]
                issued = client.post("/api/library/issue", json={"student_id": student_id, "book_id": book_id}).json()
                assert issued["success"] is (verdict == "ISSUE")


def test_walk_qr_is_an_svg():
    with TestClient(app) as client:
        res = client.get("/api/walk/2/5/qr")
        assert res.status_code == 200
        assert res.headers["content-type"].startswith("image/svg+xml")
        assert "<path" in res.text


def test_kit_qr_codes():
    with TestClient(app) as client:
        for path in ("card/1", "tag/8", "room/H"):
            res = client.get(f"/api/kit/{path}/qr")
            assert res.status_code == 200 and "<path" in res.text
        for path in ("room/Z", "card/abc", "other/1"):
            assert client.get(f"/api/kit/{path}/qr").status_code == 404


def test_walk_unknown_ids_and_bad_relation():
    with TestClient(app) as client:
        assert client.get("/api/walk/999/1").status_code == 404
        assert client.get("/api/walk/1/999").status_code == 404
        assert client.get("/api/walk/1/1?relation=nope").status_code == 422
        assert client.get("/api/walk/1/1?relation=borrow_limit_leq").status_code == 200
