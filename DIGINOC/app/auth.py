"""Authentication, session loading, and role-based access control helpers."""

from __future__ import annotations

from functools import wraps
from typing import Any, Callable

from flask import abort, g, jsonify, redirect, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from app.db import get_db

ROLE_PORTALS: dict[str, dict[str, str]] = {
    "STUDENT": {
        "label": "Student Portal",
        "id_label": "USN / Student ID",
        "id_placeholder": "e.g., 1KG24CS001",
        "dashboard_endpoint": "student.dashboard",
        "login_endpoint": "main.login_portal",
    },
    "FACULTY": {
        "label": "Faculty, Library & Office Portal",
        "id_label": "Faculty / Library / Office ID",
        "id_placeholder": "e.g., FAC-CSE-01, LIB-01, or OFF-01",
        "dashboard_endpoint": "faculty.dashboard",
        "login_endpoint": "main.login_portal",
    },
    "LIBRARY": {
        "label": "Library Department Portal",
        "id_label": "Library Staff ID",
        "id_placeholder": "e.g., LIB-01",
        "dashboard_endpoint": "library.dashboard",
        "login_endpoint": "main.login_portal",
    },
    "OFFICE": {
        "label": "Office / Accounts Portal",
        "id_label": "Office Staff ID",
        "id_placeholder": "e.g., OFF-01",
        "dashboard_endpoint": "office.dashboard",
        "login_endpoint": "main.login_portal",
    },
    "ADMIN": {
        "label": "Admin Portal",
        "id_label": "Admin ID / Email",
        "id_placeholder": "e.g., ADMIN-01",
        "dashboard_endpoint": "admin.dashboard",
        "login_endpoint": "main.login_portal",
    },
}

SLUG_TO_ROLE: dict[str, str] = {
    "student": "STUDENT",
    "faculty": "FACULTY",
    "library": "LIBRARY",
    "office": "OFFICE",
    "admin": "ADMIN",
}

ROLE_TO_SLUG: dict[str, str] = {v: k for k, v in SLUG_TO_ROLE.items()}


def hash_password(password: str) -> str:
    """Hash a plaintext password using Werkzeug's PBKDF2/scrypt hashing."""
    return generate_password_hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    """Verify a plaintext password against a stored password hash."""
    return check_password_hash(password_hash, password)


def authenticate_user(login_id: str, password: str, expected_role: str) -> tuple[dict[str, Any] | None, str | None]:
    """Validate credentials, account active state, and portal role match."""
    from app.migrations import decrypt_user_data

    cleaned_id = login_id.strip()
    if not cleaned_id or not password:
        return None, "Please enter both your ID and password."

    db = get_db()
    user = db.execute(
        "SELECT * FROM users WHERE LOWER(login_id) = LOWER(?)",
        (cleaned_id,),
    ).fetchone()

    if user is None or not verify_password(user["password_hash"], password):
        return None, "Invalid credentials. Please check your ID and password."

    if not user["is_active"]:
        return None, "Your account has been deactivated. Contact the college administrator."

    if user["role"] != expected_role:
        portal_name = ROLE_PORTALS[expected_role]["label"]
        return None, f"Access denied: this account does not belong to the {portal_name}."

    # Decrypt sensitive fields before returning
    decrypted_user = decrypt_user_data(dict(user))
    return decrypted_user, None


def authenticate_portal_user(
    login_id: str,
    password: str,
    portal_slug: str,
) -> tuple[dict[str, Any] | None, str | None]:
    """Authenticate staff roles through the unified faculty, library, and office portal."""
    expected_role = SLUG_TO_ROLE[portal_slug]
    if portal_slug == "faculty":
        row = get_db().execute(
            "SELECT role FROM users WHERE LOWER(login_id) = LOWER(?)",
            (login_id.strip(),),
        ).fetchone()
        if row and row["role"] in ("FACULTY", "LIBRARY", "OFFICE"):
            expected_role = row["role"]
    return authenticate_user(login_id, password, expected_role)


def login_user_session(user: dict[str, Any]) -> None:
    """Store authenticated user metadata in the signed HTTP-only session cookie."""
    session.clear()
    session["user_id"] = user["id"]
    session["role"] = user["role"]
    session["login_id"] = user["login_id"]
    session.permanent = True


def logout_user_session() -> None:
    """Clear the current user session."""
    session.clear()


def load_current_user() -> None:
    """Load the active authenticated user onto Flask's `g.user` before each request."""
    from app.migrations import decrypt_user_data

    g.user = None
    g.unread_notifications = 0
    user_id = session.get("user_id")
    if not user_id:
        return

    db = get_db()
    row = db.execute(
        "SELECT id, login_id, role, name, email_encrypted, phone_encrypted, is_active FROM users WHERE id = ?",
        (user_id,),
    ).fetchone()
    if row is None or not row["is_active"]:
        session.clear()
        return

    decrypted_user = decrypt_user_data(dict(row))
    g.user = {
        "id": decrypted_user["id"],
        "login_id": decrypted_user["login_id"],
        "role": decrypted_user["role"],
        "name": decrypted_user["name"],
        "email": decrypted_user.get("email"),
        "phone": decrypted_user.get("phone"),
        "is_active": decrypted_user["is_active"],
    }
    count_row = db.execute(
        "SELECT COUNT(*) AS cnt FROM notifications WHERE user_id = ? AND is_read = 0",
        (row["id"],),
    ).fetchone()
    g.unread_notifications = int(count_row["cnt"]) if count_row else 0


def _is_api_request() -> bool:
    return request.path.startswith("/api/") or request.accept_mimetypes.best == "application/json"


def role_required(*allowed_roles: str) -> Callable:
    """Restrict access to authenticated users holding one of `allowed_roles`."""

    def decorator(view_func: Callable) -> Callable:
        @wraps(view_func)
        def wrapped(*args: Any, **kwargs: Any) -> Any:
            user = getattr(g, "user", None)
            if user is None:
                if _is_api_request():
                    return jsonify({"error": "Authentication required."}), 401
                target_slug = ROLE_TO_SLUG.get(allowed_roles[0], "student") if allowed_roles else "student"
                return redirect(url_for("main.login_portal", portal=target_slug))

            if allowed_roles and user["role"] not in allowed_roles:
                if _is_api_request():
                    return jsonify({"error": "Forbidden: insufficient role permissions."}), 403
                abort(403)

            return view_func(*args, **kwargs)

        return wrapped

    return decorator
