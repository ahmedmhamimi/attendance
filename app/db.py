import os

from pymongo import ASCENDING, MongoClient

_db = None
_indexes_ready = False


def set_db(db):
    """Inject a database (used by tests)."""
    global _db, _indexes_ready
    _db = db
    _indexes_ready = False


def get_db():
    global _db, _indexes_ready
    if _db is None:
        uri = os.environ.get("MONGODB_URI")
        if not uri:
            raise RuntimeError("MONGODB_URI is not set")
        client = MongoClient(
            uri,
            tz_aware=True,
            serverSelectionTimeoutMS=8000,
            appname="attendance",
        )
        _db = client[os.environ.get("MONGODB_DB", "attendance")]
    if not _indexes_ready:
        _db.lecturers.create_index("email", unique=True)
        _db.courses.create_index("code", unique=True)
        _db.courses.create_index("lecturerId")
        _db.sessions.create_index("token", unique=True)
        _db.sessions.create_index([("courseId", ASCENDING), ("startsAt", -1)])
        _db.students.create_index("regNumber", unique=True)
        _db.attendance.create_index(
            [("sessionId", ASCENDING), ("studentId", ASCENDING)], unique=True
        )
        _db.attendance.create_index("studentId")
        _indexes_ready = True
    return _db
