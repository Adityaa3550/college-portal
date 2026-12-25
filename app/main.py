import logging
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.routing import iter_route_contexts
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import DataError
from starlette.exceptions import HTTPException
from starlette.middleware.gzip import GZipMiddleware

from .config import get_settings
from .routers import admin, admin_events, admin_imports, admin_registrations, auth, site, viewer
from .db import SessionLocal
from .security import csrf_protect, current_user, route_access
from .services import images
from .web import page

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data: https://res.cloudinary.com; "
                               "object-src 'none'; base-uri 'none'; form-action 'self'; "
                               "frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}
ERRORS = {403: "You can't open this page", 404: "We couldn't find that page",
          413: "That file is too large",
          422: "Something in that request wasn't right", 500: "Something went wrong"}


def undeclared_routes(app: FastAPI) -> list[str]:
    """Paths without exactly one access rule. Only the file folders are exempt."""
    found = [c for c in iter_route_contexts(app.routes) if c.path not in ("/static", "/media")]
    return [c.path for c in found if len(route_access(c)) != 1] or ([] if found else ["(none found)"])


def create_app() -> FastAPI:
    production = get_settings().production
    # The automatic API docs are off: they would list every admin address.
    app = FastAPI(title=get_settings().portal_name, docs_url=None, redoc_url=None, openapi_url=None,
                  max_body_size=11 * 1024 * 1024, dependencies=[Depends(csrf_protect)])
    app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
    if not (get_settings().cloudinary_url or get_settings().photos_in_database):
        images.MEDIA.mkdir(parents=True, exist_ok=True)
        app.mount("/media", StaticFiles(directory=images.MEDIA), name="media")
    for module in (site, viewer, auth, admin, admin_events, admin_registrations, admin_imports):
        app.include_router(module.router)
    app.add_middleware(GZipMiddleware, minimum_size=1000)

    @app.middleware("http")
    async def add_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.update(HEADERS)
        if production:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        if request.url.path.startswith(("/static/", "/media/")):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable" \
                if request.query_params.get("v") or request.url.path.startswith("/media/") else "public, max-age=3600"
        elif request.url.path.startswith("/photo/") and response.status_code == 200:
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"  # a new photo gets a new address
        else:
            response.headers["Cache-Control"] = "no-store"
        return response

    def error(request: Request, status: int, detail: str = ""):
        if "text/html" not in request.headers.get("accept", ""):
            return JSONResponse({"error": detail or ERRORS.get(status, "Error")}, status)
        if status != 500 and not hasattr(request.state, "user"):
            with SessionLocal() as db:  # so the menu still shows who is signed in
                current_user(request, db)
        return page(request, "errors/error.html", status=status, code=status,
                    title=ERRORS.get(status, "That didn't work"), detail=detail)

    @app.exception_handler(HTTPException)
    def http_error(request: Request, exc: HTTPException):
        if exc.status_code == 303:
            return RedirectResponse(exc.headers["Location"], 303)
        return error(request, exc.status_code, "" if exc.status_code == 404 else str(exc.detail))

    @app.exception_handler(DataError)  # a value the database can't hold, such as a huge number
    @app.exception_handler(RequestValidationError)
    def bad_input(request: Request, exc: RequestValidationError):
        return error(request, 422)

    @app.exception_handler(Exception)
    def crashed(request: Request, exc: Exception):
        response = error(request, 500)  # the details go to the server log only
        response.headers.update(HEADERS)
        return response

    # Refuse to start if anyone adds a page without saying who may open it.
    if missing := undeclared_routes(app):
        raise RuntimeError(f"Routes without exactly one access rule: {missing}")
    return app


app = create_app()
