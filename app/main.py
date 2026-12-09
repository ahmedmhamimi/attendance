import os

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from . import admin, public
from .auth import NotAuthenticated
from .templating import templates

secret = os.environ.get("SECRET_KEY")
if not secret:
    if os.environ.get("VERCEL"):
        raise RuntimeError("SECRET_KEY environment variable is required")
    secret = "dev-only-insecure-secret"

app = FastAPI(title="Attendance", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(
    SessionMiddleware,
    secret_key=secret,
    max_age=60 * 60 * 8,
    same_site="lax",
    https_only=bool(os.environ.get("VERCEL")),
)

app.include_router(public.router)
app.include_router(admin.router)


@app.exception_handler(NotAuthenticated)
async def not_authenticated(request: Request, exc: NotAuthenticated):
    return RedirectResponse("/admin/login", status_code=303)


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    return templates.TemplateResponse(
        request,
        "error.html",
        {"status": exc.status_code, "message": "Page not found" if exc.status_code == 404 else "Something went wrong"},
        status_code=exc.status_code,
    )


@app.get("/healthz", include_in_schema=False)
def healthz():
    return {"ok": True}
