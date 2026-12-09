import re

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from .db import get_db
from .templating import templates
from .utils import session_status, utcnow

router = APIRouter()

REG_RE = re.compile(r"^[A-Z0-9][A-Z0-9/_\-. ]{2,29}$")


def _load(token: str):
    db = get_db()
    session = db.sessions.find_one({"token": token})
    if not session:
        return db, None, None
    course = db.courses.find_one({"_id": session["courseId"]})
    return db, session, course


@router.get("/", response_class=HTMLResponse)
def home(request: Request):
    return templates.TemplateResponse(request, "index.html")


@router.get("/s/{token}", response_class=HTMLResponse)
def scan_form(request: Request, token: str):
    _, session, course = _load(token)
    if not session or not course:
        return templates.TemplateResponse(request, "scan_closed.html", {"reason": "invalid"}, status_code=404)
    status = session_status(session)
    if status != "open":
        return templates.TemplateResponse(
            request, "scan_closed.html", {"reason": status, "course": course}, status_code=410
        )
    return templates.TemplateResponse(
        request, "scan.html", {"course": course, "session": session, "form": {}, "error": None}
    )


@router.post("/s/{token}", response_class=HTMLResponse)
def scan_submit(
    request: Request,
    token: str,
    name: str = Form(""),
    reg_number: str = Form(""),
):
    db, session, course = _load(token)
    if not session or not course:
        return templates.TemplateResponse(request, "scan_closed.html", {"reason": "invalid"}, status_code=404)
    status = session_status(session)
    if status != "open":
        return templates.TemplateResponse(
            request, "scan_closed.html", {"reason": status, "course": course}, status_code=410
        )

    name = re.sub(r"\s+", " ", name).strip()
    reg = re.sub(r"\s+", " ", reg_number).strip().upper()
    form = {"name": name, "reg_number": reg_number.strip()}

    error = None
    if not 2 <= len(name) <= 80:
        error = "Please enter your full name (2-80 characters)."
    elif not REG_RE.match(reg):
        error = "Please enter a valid registration number (3-30 letters, digits, / - _ .)."
    if error:
        return templates.TemplateResponse(
            request,
            "scan.html",
            {"course": course, "session": session, "form": form, "error": error},
            status_code=400,
        )

    now = utcnow()
    student = db.students.find_one_and_update(
        {"regNumber": reg},
        {"$setOnInsert": {"regNumber": reg, "name": name, "createdAt": now}},
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )
    try:
        db.attendance.insert_one(
            {
                "sessionId": session["_id"],
                "studentId": student["_id"],
                "enteredName": name,
                "scannedAt": now,
            }
        )
        duplicate = False
    except DuplicateKeyError:
        duplicate = True

    return templates.TemplateResponse(
        request,
        "scan_done.html",
        {
            "course": course,
            "student": student,
            "duplicate": duplicate,
            "time": now,
        },
    )
