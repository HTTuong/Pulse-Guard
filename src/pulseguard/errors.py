"""Errors as Problem Details (RFC 9457) with a stable `code` (docs/api.md, Errors)."""

import logging
from collections.abc import Mapping
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import InterfaceError, OperationalError
from starlette.exceptions import HTTPException as StarletteHTTPException

PROBLEM_JSON = "application/problem+json"

# Seconds a client is told to wait when the database cannot be reached (lesson 26/01, F-18).
DATABASE_RETRY_AFTER = 5

log = logging.getLogger("pulseguard.errors")

# Database constraint name -> (status, code, title). A race that slips past a check in code
# still ends here, so it becomes a 409 with the right code and never a 500 (docs/database.md).
CONSTRAINT_CODES: dict[str, tuple[int, str, str]] = {
    "session_one_open_per_patient_uq": (
        409, "PATIENT_HAS_OPEN_SESSION", "Patient already has an open session"),
    "bed_stay_no_overlap_per_bed": (409, "BED_OCCUPIED", "Bed is occupied"),
    # Two moves of one session that both got past the session lock; should never happen (d257).
    "bed_stay_no_overlap_per_session": (
        409, "SESSION_CHANGED", "Session was changed by another request"),
    "patient_mrn_key": (409, "MRN_TAKEN", "Record number is already used"),
    "device_serial_key": (409, "SERIAL_TAKEN", "Serial number is already registered"),
    "app_user_email_key": (409, "EMAIL_TAKEN", "Email is already used"),
    "assignment_no_overlap_per_device": (
        409, "DEVICE_NOT_AVAILABLE", "Device is assigned to another session"),
}  # fmt: skip


class ApiError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        title: str,
        detail: str | None = None,
        errors: list[dict[str, str]] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(title)
        self.status = status
        self.code = code
        self.title = title
        self.detail = detail
        self.errors = errors
        self.headers = headers


def not_found(what: str) -> ApiError:
    return ApiError(404, "NOT_FOUND", "Not found", f"No {what} with this id")


def forbidden(detail: str) -> ApiError:
    return ApiError(403, "FORBIDDEN", "Forbidden", detail)


def problem(error: ApiError, headers: Mapping[str, str] | None = None) -> JSONResponse:
    body: dict[str, Any] = {
        "type": f"/problems/{error.code.lower().replace('_', '-')}",
        "title": error.title,
        "status": error.status,
        "code": error.code,
    }
    if error.detail:
        body["detail"] = error.detail
    if error.errors:
        body["errors"] = error.errors
    return JSONResponse(
        body, status_code=error.status, media_type=PROBLEM_JSON, headers=dict(headers or {})
    )


def field_name(location: tuple[Any, ...]) -> str:
    parts = [str(p) for p in location if p not in ("body", "path", "query")]
    return ".".join(parts) or "body"


def install(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    def handle_api_error(_: Request, error: ApiError) -> JSONResponse:
        return problem(error, error.headers)

    @app.exception_handler(RequestValidationError)
    def handle_validation(_: Request, error: RequestValidationError) -> JSONResponse:
        errors = [
            {"field": field_name(tuple(e["loc"])), "message": str(e["msg"])} for e in error.errors()
        ]
        return problem(ApiError(400, "VALIDATION_FAILED", "Invalid request", errors=errors))

    @app.exception_handler(StarletteHTTPException)
    def handle_http(_: Request, error: StarletteHTTPException) -> JSONResponse:
        codes = {401: "UNAUTHENTICATED", 404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}
        code = codes.get(error.status_code, f"HTTP_{error.status_code}")
        # Keep the headers the framework chose: `Allow` on 405 is required by RFC 9110.
        return problem(ApiError(error.status_code, code, str(error.detail)), error.headers)

    @app.exception_handler(OperationalError)
    @app.exception_handler(InterfaceError)
    def handle_database_unavailable(_: Request, error: Exception) -> JSONResponse:
        # The database refused, dropped or timed out a connection. That is not a bug in the
        # request or in the code, and the same request will work when the database is back:
        # 503 and Retry-After say so, where 500 would make a client (or a person on call) think
        # the backend is broken. The cause goes to the log, never into the body.
        log.warning("database unavailable: %s", type(error).__name__)
        return problem(
            ApiError(503, "DATABASE_UNAVAILABLE", "The database is not reachable"),
            {"Retry-After": str(DATABASE_RETRY_AFTER)},
        )

    @app.exception_handler(Exception)
    def handle_unexpected(_: Request, __: Exception) -> JSONResponse:
        # Never a stack trace or SQL in the body (docs/api.md); the server log has the details.
        return problem(ApiError(500, "INTERNAL", "Internal error"))
