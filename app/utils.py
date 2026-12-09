import io
import os
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import qrcode
from bson import ObjectId
from bson.errors import InvalidId
from fastapi import HTTPException, Request
from qrcode.image.svg import SvgPathImage


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def aware(dt: datetime | None) -> datetime | None:
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def oid(value: str) -> ObjectId:
    try:
        return ObjectId(value)
    except (InvalidId, TypeError):
        raise HTTPException(status_code=404, detail="Not found")


def session_status(s: dict, now: datetime | None = None) -> str:
    now = now or utcnow()
    if s.get("closedAt"):
        return "closed"
    if now >= aware(s["expiresAt"]):
        return "expired"
    return "open"


def local_tz() -> ZoneInfo:
    try:
        return ZoneInfo(os.environ.get("TIMEZONE", "UTC"))
    except Exception:
        return ZoneInfo("UTC")


def fmt_dt(dt: datetime | None) -> str:
    if not dt:
        return ""
    return aware(dt).astimezone(local_tz()).strftime("%d %b %Y, %H:%M")


def base_url(request: Request) -> str:
    configured = os.environ.get("BASE_URL")
    if configured:
        return configured.rstrip("/")
    proto = request.headers.get("x-forwarded-proto", request.url.scheme).split(",")[0].strip()
    host = (
        request.headers.get("x-forwarded-host")
        or request.headers.get("host")
        or request.url.netloc
    )
    return f"{proto}://{host.split(',')[0].strip()}"


def qr_svg(data: str) -> str:
    img = qrcode.make(data, image_factory=SvgPathImage, box_size=10, border=2)
    buf = io.BytesIO()
    img.save(buf)
    svg = buf.getvalue().decode()
    return re.sub(r"^<\?xml[^>]*\?>\s*", "", svg)


def csv_safe(value) -> str:
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text
