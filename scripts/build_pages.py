"""Export Vidyora as a static, read-only site for GitHub Pages.

    python scripts/build_pages.py <output folder>

GitHub Pages cannot run Python, so every answer the walk can ask for is computed here by the real backend,
from the sample data in a throwaway database, and saved as JSON.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from itertools import product
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RELATIONS = ["same_department", "same_semester", "senior_or_equal", "borrow_limit_leq"]


def main(out: Path) -> None:
    scratch = tempfile.mkdtemp()
    os.environ["DATABASE_URL"] = f"sqlite:///{scratch}/pages.db"  # never touch the local library.db
    sys.path.insert(0, str(ROOT))

    from fastapi.testclient import TestClient

    from backend.main import app

    for folder in ("static", "data/walk", "data/qr"):
        (out / folder).mkdir(parents=True, exist_ok=True)

    def save(name: str, data: object) -> None:
        (out / name).write_text(json.dumps(data, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")

    with TestClient(app) as client:
        def get(url: str) -> dict:
            res = client.get(url)
            res.raise_for_status()
            return res.json()

        overview = get("/api/library/overview")
        overview.pop("_backend_trace", None)
        for student in overview["students"]:
            student.pop("email", None)
        save("data/overview.json", overview)

        logic = {}
        for values in product([False, True], repeat=4):
            res = client.post("/api/units/1-logic", json={**dict(zip("PQRS", values)), "action": "ISSUE"}).json()
            res.pop("_backend_trace", None)
            logic["".join(str(int(v)) for v in values)] = res
        save("data/logic.json", logic)

        for student, book in product([s["id"] for s in overview["students"]], [b["id"] for b in overview["books"]]):
            base = f"/api/walk/{student}/{book}"
            walk = get(base)
            walk["relations_by_mode"] = {mode: get(f"{base}?relation={mode}")["relations"] for mode in RELATIONS}
            del walk["relations"]
            save(f"data/walk/{student}-{book}.json", walk)
            (out / f"data/qr/{student}-{book}.svg").write_text(client.get(f"{base}/qr").text, encoding="utf-8")

        rooms = get("/api/walk/1/1")["graphs"]["undirected_network"]["nodes"]
        kit = [("card", s["id"]) for s in overview["students"]] + [("tag", b["id"]) for b in overview["books"]]
        for kind, ident in kit + [("room", node["id"]) for node in rooms]:
            (out / f"data/qr/{kind}-{ident}.svg").write_text(client.get(f"/api/kit/{kind}/{ident}/qr").text, encoding="utf-8")

    for source in (ROOT / "frontend").iterdir():
        if source.name != "index.html":
            shutil.copy(source, out / "static" / source.name)
    page = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    page = page.replace('"/static/', '"static/').replace(
        '<script src="static/core.js">', '<script>window.VIDYORA_HOSTED = true;</script>\n<script src="static/core.js">'
    )
    (out / "index.html").write_text(page, encoding="utf-8")
    (out / ".nojekyll").touch()
    shutil.rmtree(scratch)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    main(Path(sys.argv[1]).resolve())
