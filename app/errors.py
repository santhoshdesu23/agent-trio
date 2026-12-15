"""Centralized error handling for HTML and JSON API routes."""

from __future__ import annotations

from typing import Any

from flask import Flask, jsonify, render_template, request
from flask_wtf.csrf import CSRFError
from pymongo.errors import ConnectionFailure, PyMongoError, ServerSelectionTimeoutError
from werkzeug.exceptions import HTTPException


def wants_json_response() -> bool:
    """Return True when the client expects a JSON error payload."""
    if request.path.startswith("/api/"):
        return True
    best = request.accept_mimetypes.best_match(["application/json", "text/html"])
    return (
        best == "application/json"
        and request.accept_mimetypes[best] > request.accept_mimetypes["text/html"]
    )


def json_error(
    code: str,
    message: str,
    status_code: int,
    details: Any = None,
    headers: dict[str, str] | None = None,
):
    """Build a standardized JSON error envelope without leaking internals."""
    body: dict[str, Any] = {
        "error": {
            "code": code,
            "message": message,
        }
    }
    if details is not None:
        body["error"]["details"] = details
    response = jsonify(body)
    response.status_code = status_code
    if headers:
        for key, value in headers.items():
            response.headers[key] = value
    return response


def register_error_handlers(app: Flask) -> None:
    """Register global HTTP, CSRF, database, and fallback error handlers."""

    @app.errorhandler(CSRFError)
    def handle_csrf_error(exc: CSRFError):
        app.logger.warning("CSRF validation failed on %s", request.path)
        if wants_json_response():
            return json_error(
                "CSRF_INVALID",
                "Security token missing or expired. Please refresh and try again.",
                400,
            )
        return (
            render_template(
                "errors/403.html",
                error_title="Security Verification Failed",
                error_message="Your form session expired or could not be verified. Please go back, refresh, and try again.",
            ),
            400,
        )

    @app.errorhandler(403)
    def handle_forbidden(exc: HTTPException):
        if wants_json_response():
            return json_error(
                "FORBIDDEN",
                "You do not have permission to perform this action.",
                403,
            )
        return render_template("errors/403.html"), 403

    @app.errorhandler(404)
    def handle_not_found(exc: HTTPException):
        if wants_json_response():
            return json_error("NOT_FOUND", "The requested resource was not found.", 404)
        return render_template("errors/404.html"), 404

    @app.errorhandler(429)
    def handle_rate_limit(exc: HTTPException):
        if wants_json_response():
            return json_error(
                "RATE_LIMITED",
                "Too many attempts. Please wait a few minutes and try again.",
                429,
            )
        return (
            render_template(
                "errors/403.html",
                error_title="Too Many Attempts",
                error_message="Too many requests were received. Please wait a few minutes and try again.",
            ),
            429,
        )

    @app.errorhandler(HTTPException)
    def handle_http_exception(exc: HTTPException):
        status_code = exc.code or 500
        if wants_json_response():
            return json_error(
                exc.name.upper().replace(" ", "_"),
                exc.description or "Request could not be processed.",
                status_code,
            )
        if status_code >= 500:
            return render_template("errors/500.html"), status_code
        if status_code == 403:
            return render_template("errors/403.html"), 403
        if status_code == 404:
            return render_template("errors/404.html"), 404
        return (
            render_template(
                "errors/404.html",
                error_title=exc.name,
                error_message=exc.description,
            ),
            status_code,
        )

    @app.errorhandler(ConnectionFailure)
    @app.errorhandler(ServerSelectionTimeoutError)
    def handle_db_operational_error(exc: PyMongoError):
        app.logger.error("Database operational error occurred", exc_info=exc)
        if wants_json_response():
            return json_error(
                "SERVICE_UNAVAILABLE",
                "Database service is temporarily unavailable. Please try again shortly.",
                503,
            )
        return render_template("errors/500.html"), 503

    @app.errorhandler(PyMongoError)
    def handle_pymongo_error(exc: PyMongoError):
        app.logger.error("Database persistence error occurred", exc_info=exc)
        if wants_json_response():
            return json_error(
                "DATABASE_ERROR",
                "A data persistence error occurred. No partial changes were saved.",
                500,
            )
        return render_template("errors/500.html"), 500

    @app.errorhandler(Exception)
    def handle_unexpected_error(exc: Exception):
        app.logger.exception("Unhandled application error", exc_info=exc)
        if wants_json_response():
            return json_error(
                "INTERNAL_ERROR",
                "An unexpected server error occurred.",
                500,
            )
        return render_template("errors/500.html"), 500
