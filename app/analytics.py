import re
from collections import Counter, defaultdict
from datetime import timedelta

from .utils import aware, local_tz, utcnow

WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
PUNCTUALITY_BUCKETS = [(5, "0-5 min"), (10, "5-10 min"), (20, "10-20 min"), (30, "20-30 min"), (60, "30-60 min")]


def parse_reg(reg: str, digit_start: int = 3) -> dict:
    """Pull analysable parts out of a registration number.

    * digit_pair: two digits of the number starting at `digit_start` (1-based),
      e.g. start=3 on 2023/CS/045 -> "23" (the "second two digits").
    * letter_code: the longest run of letters, usually the programme / department.
    """
    digits = re.sub(r"\D", "", reg)
    start = max(digit_start - 1, 0)
    pair = digits[start : start + 2]
    letters = re.findall(r"[A-Z]+", reg.upper())
    return {
        "digit_pair": pair if len(pair) == 2 else None,
        "letter_code": max(letters, key=len) if letters else None,
    }


def _sorted_counter(counter: Counter, limit: int | None = None):
    items = sorted(counter.items(), key=lambda kv: (-kv[1], str(kv[0])))
    if limit:
        items = items[:limit]
    return [k for k, _ in items], [v for _, v in items]


def build_analytics(db, lecturer_oid, course_oid=None, digit_start: int = 3) -> dict:
    tz = local_tz()
    all_courses = list(db.courses.find({"lecturerId": lecturer_oid}).sort("code", 1))
    courses = [c for c in all_courses if course_oid is None or c["_id"] == course_oid]
    course_by_id = {c["_id"]: c for c in courses}

    sessions = list(db.sessions.find({"courseId": {"$in": list(course_by_id)}}))
    session_by_id = {s["_id"]: s for s in sessions}
    records = list(db.attendance.find({"sessionId": {"$in": list(session_by_id)}}))
    student_ids = list({r["studentId"] for r in records})
    students = {s["_id"]: s for s in db.students.find({"_id": {"$in": student_ids}})}

    sessions_per_course = Counter(s["courseId"] for s in sessions)
    records_per_session = Counter(r["sessionId"] for r in records)
    records_per_course = Counter(session_by_id[r["sessionId"]]["courseId"] for r in records)

    # ---- time based ----
    by_day, by_hour, by_weekday, punctuality = Counter(), Counter(), Counter(), Counter()
    for r in records:
        local = aware(r["scannedAt"]).astimezone(tz)
        by_day[local.date()] += 1
        by_hour[local.hour] += 1
        by_weekday[local.weekday()] += 1
        start = aware(session_by_id[r["sessionId"]]["startsAt"])
        minutes = (aware(r["scannedAt"]) - start).total_seconds() / 60
        label = next((name for limit, name in PUNCTUALITY_BUCKETS if minutes < limit), "60+ min")
        punctuality[label] += 1

    today = utcnow().astimezone(tz).date()
    days = [today - timedelta(days=i) for i in range(29, -1, -1)]
    trend = {"labels": [d.strftime("%d %b") for d in days], "values": [by_day.get(d, 0) for d in days]}
    hours = {"labels": [f"{h:02d}:00" for h in range(24)], "values": [by_hour.get(h, 0) for h in range(24)]}
    weekdays = {"labels": WEEKDAYS, "values": [by_weekday.get(i, 0) for i in range(7)]}
    bucket_order = [n for _, n in PUNCTUALITY_BUCKETS] + ["60+ min"]
    punct = {"labels": bucket_order, "values": [punctuality.get(b, 0) for b in bucket_order]}

    # ---- registration number insights ----
    students_by_pair, records_by_pair = Counter(), Counter()
    students_by_code, records_by_code = Counter(), Counter()
    attended = Counter(r["studentId"] for r in records)
    for sid, s in students.items():
        parsed = parse_reg(s["regNumber"], digit_start)
        pair, code = parsed["digit_pair"] or "n/a", parsed["letter_code"] or "n/a"
        students_by_pair[pair] += 1
        records_by_pair[pair] += attended[sid]
        students_by_code[code] += 1
        records_by_code[code] += attended[sid]
    pair_labels = sorted(students_by_pair)
    cohort = {
        "labels": pair_labels,
        "students": [students_by_pair[p] for p in pair_labels],
        "records": [records_by_pair[p] for p in pair_labels],
    }
    code_labels, code_values = _sorted_counter(students_by_code, 10)
    program = {"labels": code_labels, "values": code_values}

    # ---- courses & sessions ----
    per_course = {
        "labels": [c["code"] for c in courses],
        "records": [records_per_course.get(c["_id"], 0) for c in courses],
        "sessions": [sessions_per_course.get(c["_id"], 0) for c in courses],
        "avg": [
            round(records_per_course.get(c["_id"], 0) / sessions_per_course[c["_id"]], 1)
            if sessions_per_course.get(c["_id"])
            else 0
            for c in courses
        ],
    }
    recent = sorted(sessions, key=lambda s: aware(s["startsAt"]))[-12:]
    per_session = {
        "labels": [
            f"{course_by_id[s['courseId']]['code']} · {aware(s['startsAt']).astimezone(tz):%d %b %H:%M}"
            for s in recent
        ],
        "values": [records_per_session.get(s["_id"], 0) for s in recent],
    }

    # ---- students: leaderboard & at risk ----
    attended_by_course = defaultdict(lambda: defaultdict(int))
    for r in records:
        attended_by_course[r["studentId"]][session_by_id[r["sessionId"]]["courseId"]] += 1
    rows = []
    for sid, s in students.items():
        possible = sum(sessions_per_course[c] for c in attended_by_course[sid])
        count = attended[sid]
        rows.append(
            {
                "name": s["name"],
                "regNumber": s["regNumber"],
                "attended": count,
                "possible": possible,
                "percent": round(100 * count / possible) if possible else 0,
            }
        )
    top = sorted(rows, key=lambda r: (-r["attended"], r["regNumber"]))[:5]
    at_risk = sorted((r for r in rows if r["percent"] < 50), key=lambda r: (r["percent"], r["regNumber"]))[:8]

    mismatches = 0
    for r in records:
        st = students.get(r["studentId"])
        if st and st["name"].lower() != r.get("enteredName", st["name"]).lower():
            mismatches += 1

    total_sessions = len(sessions)
    total_records = len(records)
    possible_total = sum(r["possible"] for r in rows)
    peak_hour = max(range(24), key=lambda h: by_hour.get(h, 0)) if records else None
    peak_day = max(range(7), key=lambda d: by_weekday.get(d, 0)) if records else None

    return {
        "has_data": bool(records),
        "kpis": {
            "students": len(students),
            "sessions": total_sessions,
            "records": total_records,
            "avg_per_session": round(total_records / total_sessions, 1) if total_sessions else 0,
            "rate": round(100 * total_records / possible_total) if possible_total else 0,
            "peak_hour": f"{peak_hour:02d}:00" if peak_hour is not None else "—",
            "peak_day": WEEKDAYS[peak_day] if peak_day is not None else "—",
            "mismatches": mismatches,
        },
        "charts": {
            "trend": trend,
            "hours": hours,
            "weekdays": weekdays,
            "punctuality": punct,
            "cohort": cohort,
            "program": program,
            "per_course": per_course,
            "per_session": per_session,
        },
        "top": top,
        "at_risk": at_risk,
        "courses": all_courses,
    }
