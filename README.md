# University QR Attendance

FastAPI + MongoDB Atlas + Bootstrap 5, deployable on Vercel.

**How it works**

1. A lecturer logs in at `/admin/login`, creates a course, and starts a session (15 min – 3 h).
2. The session page shows a QR code that points to `/s/<token>`.
3. Students scan it, enter their name and registration number (the course is fixed by the QR code) and are marked present. Duplicate scans are ignored.
4. `/admin/analytics` shows colourful charts: check-in trend, hour/weekday patterns, punctuality, per-course and per-session counts, breakdowns by two chosen digits of the registration number (default digits 3-4) and by its letter code, plus top attendees and at-risk students.
5. The lecturer watches attendance arrive live, can remove records, close/extend the session, view per-student attendance rates, and export CSV.

## Collections

`lecturers`, `courses`, `sessions`, `students`, `attendance` (unique index on `sessionId + studentId`).

## Configuration

Copy `.env.example` and set these environment variables (in Vercel: Project → Settings → Environment Variables):

| Variable | Purpose |
| --- | --- |
| `MONGODB_URI` | Atlas connection string |
| `MONGODB_DB` | Database name (default `attendance`) |
| `SECRET_KEY` | Signs login cookies (required on Vercel) |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD`, `ADMIN_NAME` | First lecturer account, created on the first login attempt when no lecturer exists |
| `BASE_URL` | Optional; public URL embedded in QR codes (auto-detected otherwise) |
| `TIMEZONE` | Optional; display timezone, e.g. `Africa/Cairo` (default `UTC`) |

In MongoDB Atlas, allow network access from Vercel (Network Access → add `0.0.0.0/0`, since Vercel uses dynamic IPs).

## Run locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env   # fill in values, then: export $(grep -v '^#' .env | xargs)
uvicorn app.main:app --reload
```

## Deploy on Vercel

Import the repo in Vercel. The FastAPI app is detected at `app/main.py`; add the environment variables above and deploy.

## Tests

```bash
pytest
```
