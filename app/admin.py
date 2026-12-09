import csv
import io
import re
import secrets
from collections import defaultdict
from datetime import timedelta

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from pymongo.errors import DuplicateKeyError

from .analytics import build_analytics
from .auth import bootstrap_admin, require_lecturer, verify_password
from .db import get_db
from .templating import templates
from .utils import aware, base_url, csv_safe, fmt_dt, oid, qr_svg, session_status, utcnow

router = APIRouter(prefix="/admin")

DURATIONS = [15, 30, 60, 90, 120, 180]


def _course_or_404(db, lecturer, course_id: str) -> dict:
    course = db.courses.find_one({"_id": oid(course_id), "lecturerId": oid(lecturer["id"])})
    if not course:
        raise HTTPException(status_code=404, detail="Course not found")
    return course


def _session_or_404(db, lecturer, session_id: str):
    session = db.sessions.find_one({"_id": oid(session_id)})
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    course = _course_or_404(db, lecturer, str(session["courseId"]))
    return session, course


def _attendance_counts(db, session_ids: list) -> dict:
    if not session_ids:
        return {}
    rows = db.attendance.aggregate(
        [{"$match": {"sessionId": {"$in": session_ids}}}, {"$group": {"_id": "$sessionId", "n": {"$sum": 1}}}]
    )
    return {r["_id"]: r["n"] for r in rows}


def _attendance_rows(db, session_id) -> list[dict]:
    records = list(db.attendance.find({"sessionId": session_id}).sort("scannedAt", -1))
    students = {
        s["_id"]: s for s in db.students.find({"_id": {"$in": [r["studentId"] for r in records]}})
    }
    rows = []
    for r in records:
        s = students.get(r["studentId"], {})
        registered = s.get("name", "")
        rows.append(
            {
                "id": str(r["_id"]),
                "name": registered or r.get("enteredName", ""),
                "regNumber": s.get("regNumber", ""),
                "enteredName": r.get("enteredName", ""),
                "mismatch": bool(registered) and registered.lower() != r.get("enteredName", "").lower(),
                "time": fmt_dt(r["scannedAt"]),
            }
        )
    return rows


# ---------- auth ----------


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    if request.session.get("lecturer_id"):
        return RedirectResponse("/admin", status_code=303)
    return templates.TemplateResponse(request, "admin/login.html", {"error": None})


@router.post("/login", response_class=HTMLResponse)
def login(request: Request, email: str = Form(""), password: str = Form("")):
    db = get_db()
    bootstrap_admin(db)
    lecturer = db.lecturers.find_one({"email": email.strip().lower()})
    if not lecturer or not verify_password(password, lecturer["passwordHash"]):
        return templates.TemplateResponse(
            request, "admin/login.html", {"error": "Invalid email or password."}, status_code=401
        )
    request.session.clear()
    request.session["lecturer_id"] = str(lecturer["_id"])
    request.session["lecturer_name"] = lecturer["name"]
    request.session["lecturer_email"] = lecturer["email"]
    return RedirectResponse("/admin", status_code=303)


@router.post("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/admin/login", status_code=303)


# ---------- analytics ----------


@router.get("/analytics", response_class=HTMLResponse)
def analytics_page(
    request: Request,
    course: str = "",
    digits: int = 3,
    lecturer=Depends(require_lecturer),
):
    db = get_db()
    digits = min(max(digits, 1), 8)
    course_oid = None
    if course:
        course_oid = _course_or_404(db, lecturer, course)["_id"]
    data = build_analytics(db, oid(lecturer["id"]), course_oid, digits)
    return templates.TemplateResponse(
        request,
        "admin/analytics.html",
        {"data": data, "selected_course": course, "digits": digits},
    )


# ---------- dashboard & courses ----------


@router.get("", response_class=HTMLResponse)
def dashboard(request: Request, lecturer=Depends(require_lecturer), error: str | None = None):
    db = get_db()
    courses = list(db.courses.find({"lecturerId": oid(lecturer["id"])}).sort("code", 1))
    course_ids = [c["_id"] for c in courses]
    sessions = list(db.sessions.find({"courseId": {"$in": course_ids}}))
    counts = _attendance_counts(db, [s["_id"] for s in sessions])

    stats = defaultdict(lambda: {"sessions": 0, "records": 0, "open": None})
    for s in sessions:
        st = stats[s["courseId"]]
        st["sessions"] += 1
        st["records"] += counts.get(s["_id"], 0)
        if session_status(s) == "open":
            st["open"] = s["_id"]
    for c in courses:
        c["stats"] = stats[c["_id"]]

    return templates.TemplateResponse(
        request,
        "admin/dashboard.html",
        {
            "courses": courses,
            "total_sessions": len(sessions),
            "total_records": sum(counts.values()),
            "error": error,
            "form": {},
        },
    )


@router.post("/courses", response_class=HTMLResponse)
def create_course(
    request: Request,
    code: str = Form(""),
    title: str = Form(""),
    lecturer=Depends(require_lecturer),
):
    db = get_db()
    code_n = re.sub(r"\s+", " ", code).strip().upper()
    title_n = re.sub(r"\s+", " ", title).strip()
    error = None
    if not 2 <= len(code_n) <= 20 or not 2 <= len(title_n) <= 120:
        error = "Enter a course code (2-20 chars) and a title (2-120 chars)."
    else:
        try:
            db.courses.insert_one(
                {
                    "code": code_n,
                    "title": title_n,
                    "lecturerId": oid(lecturer["id"]),
                    "createdAt": utcnow(),
                }
            )
            return RedirectResponse("/admin", status_code=303)
        except DuplicateKeyError:
            error = f"A course with code {code_n} already exists."
    # re-render with error
    courses = list(db.courses.find({"lecturerId": oid(lecturer["id"])}).sort("code", 1))
    for c in courses:
        c["stats"] = {"sessions": 0, "records": 0, "open": None}
    return templates.TemplateResponse(
        request,
        "admin/dashboard.html",
        {"courses": courses, "total_sessions": 0, "total_records": 0, "error": error,
         "form": {"code": code, "title": title}},
        status_code=400,
    )


@router.get("/courses/{course_id}", response_class=HTMLResponse)
def course_page(request: Request, course_id: str, lecturer=Depends(require_lecturer)):
    db = get_db()
    course = _course_or_404(db, lecturer, course_id)
    sessions = list(db.sessions.find({"courseId": course["_id"]}).sort("startsAt", -1))
    session_ids = [s["_id"] for s in sessions]
    counts = _attendance_counts(db, session_ids)
    for s in sessions:
        s["status"] = session_status(s)
        s["count"] = counts.get(s["_id"], 0)

    per_student = list(
        db.attendance.aggregate(
            [
                {"$match": {"sessionId": {"$in": session_ids}}},
                {"$group": {"_id": "$studentId", "attended": {"$sum": 1}}},
            ]
        )
    )
    students = {
        s["_id"]: s for s in db.students.find({"_id": {"$in": [p["_id"] for p in per_student]}})
    }
    total = len(sessions)
    summary = sorted(
        (
            {
                "name": students[p["_id"]]["name"],
                "regNumber": students[p["_id"]]["regNumber"],
                "attended": p["attended"],
                "percent": round(100 * p["attended"] / total) if total else 0,
            }
            for p in per_student
            if p["_id"] in students
        ),
        key=lambda r: r["regNumber"],
    )
    return templates.TemplateResponse(
        request,
        "admin/course.html",
        {"course": course, "sessions": sessions, "summary": summary, "durations": DURATIONS},
    )


@router.post("/courses/{course_id}/sessions")
def start_session(
    course_id: str,
    duration: int = Form(60),
    label: str = Form(""),
    lecturer=Depends(require_lecturer),
):
    db = get_db()
    course = _course_or_404(db, lecturer, course_id)
    duration = duration if duration in DURATIONS else 60
    now = utcnow()
    result = db.sessions.insert_one(
        {
            "courseId": course["_id"],
            "token": secrets.token_urlsafe(16),
            "label": re.sub(r"\s+", " ", label).strip()[:80],
            "startsAt": now,
            "expiresAt": now + timedelta(minutes=duration),
            "closedAt": None,
        }
    )
    return RedirectResponse(f"/admin/sessions/{result.inserted_id}", status_code=303)


@router.get("/courses/{course_id}/export.csv")
def export_course(course_id: str, lecturer=Depends(require_lecturer)):
    db = get_db()
    course = _course_or_404(db, lecturer, course_id)
    sessions = {s["_id"]: s for s in db.sessions.find({"courseId": course["_id"]})}
    records = list(db.attendance.find({"sessionId": {"$in": list(sessions)}}).sort("scannedAt", 1))
    students = {
        s["_id"]: s for s in db.students.find({"_id": {"$in": list({r["studentId"] for r in records})}})
    }
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Course", "Session start", "Session label", "Reg number", "Name", "Scanned at"])
    for r in records:
        s = students.get(r["studentId"], {})
        sess = sessions[r["sessionId"]]
        w.writerow(
            [
                course["code"],
                fmt_dt(sess["startsAt"]),
                csv_safe(sess.get("label", "")),
                csv_safe(s.get("regNumber", "")),
                csv_safe(s.get("name", "")),
                fmt_dt(r["scannedAt"]),
            ]
        )
    return _csv_response(buf, f"{course['code']}-attendance.csv")


# ---------- sessions ----------


def _csv_response(buf: io.StringIO, filename: str) -> Response:
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", filename)
    return Response(
        buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{safe}"'},
    )


@router.get("/sessions/{session_id}", response_class=HTMLResponse)
def session_page(request: Request, session_id: str, lecturer=Depends(require_lecturer)):
    db = get_db()
    session, course = _session_or_404(db, lecturer, session_id)
    scan_url = f"{base_url(request)}/s/{session['token']}"
    return templates.TemplateResponse(
        request,
        "admin/session.html",
        {
            "course": course,
            "session": session,
            "status": session_status(session),
            "scan_url": scan_url,
            "qr": qr_svg(scan_url),
            "rows": _attendance_rows(db, session["_id"]),
        },
    )


@router.get("/sessions/{session_id}/attendance.json")
def session_attendance(session_id: str, lecturer=Depends(require_lecturer)):
    db = get_db()
    session, _ = _session_or_404(db, lecturer, session_id)
    return JSONResponse(
        {"status": session_status(session), "rows": _attendance_rows(db, session["_id"])}
    )


@router.post("/sessions/{session_id}/close")
def close_session(session_id: str, lecturer=Depends(require_lecturer)):
    db = get_db()
    session, _ = _session_or_404(db, lecturer, session_id)
    db.sessions.update_one(
        {"_id": session["_id"], "closedAt": None}, {"$set": {"closedAt": utcnow()}}
    )
    return RedirectResponse(f"/admin/sessions/{session_id}", status_code=303)


@router.post("/sessions/{session_id}/extend")
def extend_session(session_id: str, minutes: int = Form(15), lecturer=Depends(require_lecturer)):
    db = get_db()
    session, _ = _session_or_404(db, lecturer, session_id)
    minutes = min(max(minutes, 1), 240)
    base = max(utcnow(), aware(session["expiresAt"]))
    db.sessions.update_one(
        {"_id": session["_id"]},
        {"$set": {"expiresAt": base + timedelta(minutes=minutes), "closedAt": None}},
    )
    return RedirectResponse(f"/admin/sessions/{session_id}", status_code=303)


@router.get("/sessions/{session_id}/export.csv")
def export_session(session_id: str, lecturer=Depends(require_lecturer)):
    db = get_db()
    session, course = _session_or_404(db, lecturer, session_id)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Course", "Session start", "Reg number", "Name", "Scanned at"])
    for r in reversed(_attendance_rows(db, session["_id"])):
        w.writerow(
            [course["code"], fmt_dt(session["startsAt"]), csv_safe(r["regNumber"]), csv_safe(r["name"]), r["time"]]
        )
    return _csv_response(buf, f"{course['code']}-{session['startsAt']:%Y%m%d-%H%M}.csv")


@router.post("/attendance/{attendance_id}/delete")
def delete_attendance(attendance_id: str, lecturer=Depends(require_lecturer)):
    db = get_db()
    record = db.attendance.find_one({"_id": oid(attendance_id)})
    if not record:
        raise HTTPException(status_code=404, detail="Record not found")
    _session_or_404(db, lecturer, str(record["sessionId"]))  # ownership check
    db.attendance.delete_one({"_id": record["_id"]})
    return JSONResponse({"ok": True})
