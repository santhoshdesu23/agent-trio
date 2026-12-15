"""Authentication, registration, and profile management business logic (MongoDB)."""

from __future__ import annotations

from datetime import datetime, timezone

from pymongo.errors import DuplicateKeyError

from app.db.mongo import get_mongo_db
from app.models.user import User
from app.schemas.auth import (
    LoginInput,
    PasswordChangeInput,
    ProfileUpdateInput,
    RegisterInput,
)
from app.security.passwords import (
    hash_password,
    verify_password,
    verify_timing_safe_dummy,
)


class AuthError(Exception):
    """Base authentication domain error."""


class DuplicateEmailError(AuthError):
    """Raised when registering an email address that already exists."""


class InvalidCredentialsError(AuthError):
    """Raised when login or current password verification fails."""


def register_user(payload: RegisterInput) -> User:
    """Create a new user with an Argon2id hashed password."""
    db = get_mongo_db()
    normalized_email = payload.email.lower()
    existing = db["users"].find_one({"email_lower": normalized_email})
    if existing is not None:
        raise DuplicateEmailError(
            "Unable to complete registration. An account with this email may already exist."
        )

    user = User(
        email=normalized_email,
        full_name=payload.full_name,
        timezone=payload.timezone,
        password_hash=hash_password(payload.password),
        is_active=True,
    )

    try:
        db["users"].insert_one(user.to_doc())
    except DuplicateKeyError as exc:
        raise DuplicateEmailError(
            "Unable to complete registration. An account with this email may already exist."
        ) from exc

    return user


def authenticate_user(payload: LoginInput) -> User:
    """Authenticate a user without leaking account existence or timing differences."""
    db = get_mongo_db()
    normalized_email = payload.email.lower()
    doc = db["users"].find_one({"email_lower": normalized_email})

    if doc is None:
        verify_timing_safe_dummy(payload.password)
        raise InvalidCredentialsError("Invalid email or password.")

    user = User.from_doc(doc)
    if not verify_password(user.password_hash, payload.password) or not user.is_active:
        raise InvalidCredentialsError("Invalid email or password.")

    return user


def update_user_profile(user: User, payload: ProfileUpdateInput) -> User:
    """Update authenticated user's non-credential profile fields."""
    now = datetime.now(timezone.utc)
    user.full_name = payload.full_name
    user.timezone = payload.timezone
    user.updated_at = now
    get_mongo_db()["users"].update_one(
        {"id": str(user.id)},
        {"$set": {"full_name": user.full_name, "timezone": user.timezone, "updated_at": now}},
    )
    return user


def change_user_password(user: User, payload: PasswordChangeInput) -> None:
    """Verify current password and update password hash atomically."""
    if not verify_password(user.password_hash, payload.current_password):
        raise InvalidCredentialsError("Current password is incorrect.")

    now = datetime.now(timezone.utc)
    new_hash = hash_password(payload.new_password)
    user.password_hash = new_hash
    user.updated_at = now
    get_mongo_db()["users"].update_one(
        {"id": str(user.id)},
        {"$set": {"password_hash": new_hash, "updated_at": now}},
    )
