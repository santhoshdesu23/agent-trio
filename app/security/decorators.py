"""Session loading and route protection decorators (MongoDB)."""

from __future__ import annotations

import uuid
from functools import wraps
from urllib.parse import urljoin, urlparse

from flask import flash, g, redirect, request, session, url_for

from app.db.mongo import get_mongo_db
from app.errors import json_error, wants_json_response
from app.models.user import User


def is_safe_redirect_url(target: str | None) -> bool:
    """Allow only relative same-origin redirect targets to prevent open redirects."""
    if not target:
        return False
    ref_url = urlparse(request.host_url)
    test_url = urlparse(urljoin(request.host_url, target))
    return (
        test_url.scheme in ("http", "https")
        and ref_url.netloc == test_url.netloc
        and target.startswith("/")
        and not target.startswith("//")
    )


def load_current_user() -> User | None:
    """Resolve authenticated User strictly from the server-signed session."""
    if hasattr(g, "_current_user_loaded"):
        return g.current_user

    g._current_user_loaded = True
    g.current_user = None

    raw_user_id = session.get("user_id")
    if not raw_user_id:
        return None

    try:
        user_uuid = uuid.UUID(str(raw_user_id))
    except ValueError:
        session.clear()
        return None

    doc = get_mongo_db()["users"].find_one({"id": str(user_uuid)})
    if doc is None:
        session.clear()
        return None

    user = User.from_doc(doc)
    if not user.is_active:
        session.clear()
        return None

    g.current_user = user
    return user


def login_required(view):
    """Enforce authenticated session on HTML and API endpoints."""

    @wraps(view)
    def wrapped(*args, **kwargs):
        user = load_current_user()
        if user is None:
            if wants_json_response():
                return json_error(
                    "UNAUTHORIZED",
                    "Authentication is required to access this resource.",
                    401,
                )
            flash("Please sign in to continue.", "warning")
            return redirect(url_for("web.login", next=request.path))
        return view(*args, **kwargs)

    return wrapped


def anonymous_only(view):
    """Redirect already-authenticated users away from login/register pages."""

    @wraps(view)
    def wrapped(*args, **kwargs):
        if load_current_user() is not None:
            return redirect(url_for("web.dashboard"))
        return view(*args, **kwargs)

    return wrapped
