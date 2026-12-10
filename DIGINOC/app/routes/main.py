"""Public routes: landing page, 5 dedicated login portals, logout, and QR verification."""

from __future__ import annotations

from flask import Blueprint, flash, g, redirect, render_template, request, url_for

from app.auth import (
    ROLE_PORTALS,
    SLUG_TO_ROLE,
    authenticate_portal_user,
    login_user_session,
    logout_user_session,
)
from app.db import get_db

main_bp = Blueprint("main", __name__)


@main_bp.route("/")
def index():
    """Institutional portal selector landing page."""
    return render_template("index.html", portals=ROLE_PORTALS)


@main_bp.route("/login/<portal>", methods=["GET", "POST"])
def login_portal(portal: str):
    """Dedicated login page for Student and Faculty portals (Library/Office integrated into Faculty)."""
    portal_slug = portal.lower()
    if portal_slug in ("library", "office"):
        flash("Library and Office clearances are integrated into the Faculty Portal.", "info")
        return redirect(url_for("main.login_portal", portal="faculty"))
    if portal_slug not in SLUG_TO_ROLE:
        return redirect(url_for("main.index"))

    expected_role = SLUG_TO_ROLE[portal_slug]
    portal_meta = ROLE_PORTALS[expected_role]

    allowed_roles = ("FACULTY", "LIBRARY", "OFFICE") if portal_slug == "faculty" else (expected_role,)
    if g.user and g.user["role"] in allowed_roles:
        return redirect(url_for(ROLE_PORTALS[g.user["role"]]["dashboard_endpoint"]))

    error = None
    login_id_val = ""
    if request.method == "POST":
        login_id_val = request.form.get("login_id", "").strip()
        password = request.form.get("password", "")
        user, err = authenticate_portal_user(login_id_val, password, portal_slug)
        if err:
            error = err
        else:
            login_user_session(user)
            flash(f"Welcome back, {user['name']}.", "success")
            return redirect(url_for(ROLE_PORTALS[user["role"]]["dashboard_endpoint"]))

    return render_template(
        "login.html",
        portal_slug=portal_slug,
        expected_role=expected_role,
        portal_meta=portal_meta,
        error=error,
        login_id_val=login_id_val,
    )


@main_bp.route("/logout", methods=["GET", "POST"])
def logout():
    """Log out the current user and return to landing page."""
    logout_user_session()
    flash("You have been logged out securely.", "info")
    return redirect(url_for("main.index"))


@main_bp.route("/verify")
@main_bp.route("/verify/<certificate_number>")
def verify_certificate(certificate_number: str | None = None):
    """Public QR and Certificate ID verification page."""
    cert_num = (certificate_number or request.args.get("cert", "")).strip()
    token = request.args.get("token", "").strip()
    result = None
    status = "idle"

    if cert_num:
        db = get_db()
        row = db.execute(
            """SELECT c.*, a.overall_status, a.faculty_status, a.library_status, a.office_status,
                      a.academic_year, a.semester, sp.usn, u.name AS student_name,
                      d.name AS department_name, d.code AS department_code
               FROM certificates c
               JOIN no_due_applications a ON a.id = c.application_id
               JOIN student_profiles sp ON sp.id = c.student_id
               JOIN users u ON u.id = sp.user_id
               JOIN departments d ON d.id = sp.department_id
               WHERE LOWER(c.certificate_number) = LOWER(?)""",
            (cert_num,),
        ).fetchone()

        if row is None or not row["is_valid"] or row["overall_status"] != "APPROVED":
            status = "invalid"
        elif token and row["verification_token"] != token:
            status = "tampered"
        else:
            status = "valid"
            result = dict(row)

    return render_template(
        "verify.html",
        cert_num=cert_num,
        token=token,
        status=status,
        result=result,
    )
