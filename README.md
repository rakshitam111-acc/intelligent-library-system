# Vidyora, an Intelligent Library (UE25CS2301)

Pick a student and a book, then follow that one request through the library. Six stations answer one question
each, using one course unit.

**Live demo (read-only, sample data):** https://neonjava.github.io/Vidyora/

Press **Show me around** for a short guided tour.

| Station | Unit | Question it answers |
| :--- | :--- | :--- |
| At the gate | 1 Logic | Can this student take this book? |
| At the shelf | 2 Counting | How many sets of books could they still take? |
| In the card catalogue | 3 Relations and functions | How are students, cards and books connected? |
| In the almanac | 4 Recurrence | How many copies will be on the shelf in coming weeks? |
| On the floor | 5 Graph theory | What is the shortest way to the book? |
| At the purchase desk | 6 Optimisation | How many more copies should we buy? |

The app also has:

- **Counter:** add students and books, issue, return, renew, pay fines, search, and manage accounts.
- **QR kit:** print student cards, book tags and room signs, then scan them with a phone.

Weekly return rate, book prices and budget are assumed values, not real data.

## System architecture

```mermaid
flowchart TD
  UI["Browser: the walk, Counter, QR kit"] --> API["FastAPI (backend/main.py)"]
  API --> WALK["The walk (backend/walk.py)"]
  API --> SERV["Services: loans, fines, QR, CSV, reminders"]
  API --> SMART["Search, recommendations, analytics"]
  WALK --> ENG["Six maths engines, one per unit"]
  WALK --> SERV
  SERV -->|issue rule| ENG
  API --> DB[("SQLite, or PostgreSQL")]
```

The front end is plain HTML, CSS and JavaScript. The walk and the issue desk use the same logic rule, so they
give the same decision.

## Run it

```bash
pip install -r requirements.txt
alembic upgrade head
python run.py
```

Open http://127.0.0.1:8000. API docs are at http://127.0.0.1:8000/docs.

To run it without installing anything:

[![Open in GitHub Codespaces](https://github.com/codespaces/badge.svg)](https://codespaces.new/neonjava/Vidyora?ref=vidyora-ui)

Press **Create codespace**, then open port 8000 from the **Ports** tab. Keep the port private.

## Demo accounts

| Role | Username | Password |
| :--- | :--- | :--- |
| Admin | `admin` | `admin123` |
| Librarian | `librarian` | `lib123` |
| Student (eligible) | `4GM24CS001` | `student123` |
| Student (overdue) | `4GM24AI008` | `student123` |

## Tests

```bash
pytest --cov=backend --cov-fail-under=80
```

## Update the live demo

Run `python scripts/build_pages.py <folder>` and publish that folder on the `gh-pages` branch.
