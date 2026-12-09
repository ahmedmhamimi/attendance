import os
import re

import mongomock
import pytest
from fastapi.testclient import TestClient

os.environ["ADMIN_EMAIL"] = "admin@uni.edu"
os.environ["ADMIN_PASSWORD"] = "s3cret-pass"
os.environ["SECRET_KEY"] = "test-secret"

from app import db as dbmod  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture()
def client():
    dbmod.set_db(mongomock.MongoClient(tz_aware=True)["attendance_test"])
    with TestClient(app, base_url="https://testserver") as c:
        yield c


def login(c):
    r = c.post("/admin/login", data={"email": "admin@uni.edu", "password": "s3cret-pass"}, follow_redirects=False)
    assert r.status_code == 303


def make_session(c):
    login(c)
    assert c.post("/admin/courses", data={"code": "cs101", "title": "Intro"}, follow_redirects=False).status_code == 303
    cid = re.search(r"/admin/courses/(\w+)", c.get("/admin").text).group(1)
    r = c.post(f"/admin/courses/{cid}/sessions", data={"duration": 60, "label": "wk1"}, follow_redirects=False)
    sid = r.headers["location"].rsplit("/", 1)[1]
    page = c.get(f"/admin/sessions/{sid}").text
    token = re.search(r"/s/([\w-]+)", page).group(1)
    return cid, sid, token


def test_admin_requires_login(client):
    r = client.get("/admin", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/admin/login"


def test_bad_login(client):
    r = client.post("/admin/login", data={"email": "admin@uni.edu", "password": "nope"})
    assert r.status_code == 401


def test_full_flow(client):
    cid, sid, token = make_session(client)
    page = client.get(f"/admin/sessions/{sid}").text
    assert "<svg" in page and f"https://testserver/s/{token}" in page

    public = TestClient(app, base_url="https://testserver")
    assert "CS101" in public.get(f"/s/{token}").text

    r = public.post(f"/s/{token}", data={"name": "Ada  Lovelace", "reg_number": " fa21/bcs/001 "})
    assert r.status_code == 200 and "Attendance recorded" in r.text and "FA21/BCS/001" in r.text

    r = public.post(f"/s/{token}", data={"name": "Ada Lovelace", "reg_number": "FA21/BCS/001"})
    assert "Already recorded" in r.text

    data = client.get(f"/admin/sessions/{sid}/attendance.json").json()
    assert data["status"] == "open" and len(data["rows"]) == 1
    assert data["rows"][0]["regNumber"] == "FA21/BCS/001"

    assert "FA21/BCS/001" in client.get(f"/admin/courses/{cid}").text
    csv_text = client.get(f"/admin/sessions/{sid}/export.csv").text
    assert "Ada Lovelace" in csv_text
    assert "FA21/BCS/001" in client.get(f"/admin/courses/{cid}/export.csv").text


def test_validation(client):
    _, _, token = make_session(client)
    public = TestClient(app, base_url="https://testserver")
    assert public.post(f"/s/{token}", data={"name": "A", "reg_number": "FA21/001"}).status_code == 400
    assert public.post(f"/s/{token}", data={"name": "Ada", "reg_number": "<script>"}).status_code == 400
    assert public.get("/s/doesnotexist").status_code == 404


def test_closed_session_rejects(client):
    _, sid, token = make_session(client)
    client.post(f"/admin/sessions/{sid}/close")
    public = TestClient(app, base_url="https://testserver")
    assert public.get(f"/s/{token}").status_code == 410
    assert public.post(f"/s/{token}", data={"name": "Ada", "reg_number": "FA21/001"}).status_code == 410
    client.post(f"/admin/sessions/{sid}/extend", data={"minutes": 15})
    assert public.get(f"/s/{token}").status_code == 200


def test_delete_and_duplicate_course(client):
    cid, sid, token = make_session(client)
    public = TestClient(app, base_url="https://testserver")
    public.post(f"/s/{token}", data={"name": "Ada", "reg_number": "FA21/001"})
    rid = client.get(f"/admin/sessions/{sid}/attendance.json").json()["rows"][0]["id"]
    assert client.post(f"/admin/attendance/{rid}/delete").json()["ok"]
    assert client.get(f"/admin/sessions/{sid}/attendance.json").json()["rows"] == []
    r = client.post("/admin/courses", data={"code": "CS101", "title": "Dup"})
    assert r.status_code == 400 and "already exists" in r.text


def test_other_lecturer_cannot_see(client):
    cid, sid, _ = make_session(client)
    from app.auth import hash_password
    dbmod.get_db().lecturers.insert_one({"name": "B", "email": "b@uni.edu", "passwordHash": hash_password("pw12345678")})
    other = TestClient(app, base_url="https://testserver")
    other.post("/admin/login", data={"email": "b@uni.edu", "password": "pw12345678"})
    assert other.get(f"/admin/sessions/{sid}").status_code == 404
    assert other.get(f"/admin/courses/{cid}").status_code == 404


def test_parse_reg():
    from app.analytics import parse_reg
    assert parse_reg("2023/CS/045", 3) == {"digit_pair": "23", "letter_code": "CS"}
    assert parse_reg("FA21/BCS/001", 3)["letter_code"] == "BCS"
    assert parse_reg("AB1", 3)["digit_pair"] is None


def test_analytics_page(client):
    cid, sid, token = make_session(client)
    r = client.get("/admin/analytics")
    assert r.status_code == 200 and "No attendance data yet" in r.text

    public = TestClient(app, base_url="https://testserver")
    for name, reg in [("Ada", "2023/CS/001"), ("Bob", "2023/CS/002"), ("Cy", "2024/EE/003")]:
        assert public.post(f"/s/{token}", data={"name": name, "reg_number": reg}).status_code == 200

    r = client.get("/admin/analytics")
    assert r.status_code == 200 and "chart-data" in r.text
    r = client.get(f"/admin/analytics?course={cid}&digits=3")
    assert r.status_code == 200

    from app.analytics import build_analytics
    from bson import ObjectId
    lid = dbmod.get_db().lecturers.find_one()["_id"]
    data = build_analytics(dbmod.get_db(), lid, None, 3)
    assert data["kpis"]["students"] == 3 and data["kpis"]["records"] == 3
    assert data["charts"]["cohort"]["labels"] == ["23", "24"]
    assert dict(zip(data["charts"]["program"]["labels"], data["charts"]["program"]["values"])) == {"CS": 2, "EE": 1}
    assert sum(data["charts"]["punctuality"]["values"]) == 3
    assert client.get("/admin/analytics?course=nope").status_code == 404


def test_analytics_requires_login(client):
    assert client.get("/admin/analytics", follow_redirects=False).status_code == 303
