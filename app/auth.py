import hashlib
import hmac
import os
import secrets
from datetime import datetime, timezone

from fastapi import Request


class NotAuthenticated(Exception):
    pass


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, salt_hex, digest_hex = stored.split("$")
        if scheme != "scrypt":
            return False
        digest = hashlib.scrypt(
            password.encode(), salt=bytes.fromhex(salt_hex), n=2**14, r=8, p=1
        )
        return hmac.compare_digest(digest.hex(), digest_hex)
    except Exception:
        return False


def bootstrap_admin(db) -> None:
    """Create the first lecturer from env vars if no lecturer exists yet."""
    email = os.environ.get("ADMIN_EMAIL", "").strip().lower()
    password = os.environ.get("ADMIN_PASSWORD", "")
    if not email or not password or db.lecturers.count_documents({}, limit=1):
        return
    db.lecturers.update_one(
        {"email": email},
        {
            "$setOnInsert": {
                "name": os.environ.get("ADMIN_NAME", "Administrator"),
                "email": email,
                "passwordHash": hash_password(password),
                "createdAt": datetime.now(timezone.utc),
            }
        },
        upsert=True,
    )


def require_lecturer(request: Request) -> dict:
    lecturer_id = request.session.get("lecturer_id")
    if not lecturer_id:
        raise NotAuthenticated()
    return {
        "id": lecturer_id,
        "name": request.session.get("lecturer_name", ""),
        "email": request.session.get("lecturer_email", ""),
    }
