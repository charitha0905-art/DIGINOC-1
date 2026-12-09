"""JSON APIs, protected receipt downloads, certificate PDF export, and QR verification."""

from __future__ import annotations

import os

from flask import Blueprint, Response, abort, current_app, g, jsonify, request, send_from_directory, url_for

from app.auth import SLUG_TO_ROLE, authenticate_portal_user, login_user_session, logout_user_session, role_required
from app.db import get_db
from app.pdf_generator import generate_certificate_pdf
from app.workflow import WorkflowError, process_department_decision, resubmit_application, submit_application

api_bp = Blueprint("api", __name__, url_prefix="/api")


@api_bp.route("/health")
def health():
    return jsonify({"status": "ok"})


@api_bp.route("/auth/login", methods=["POST"])
def api_login():
    data = request.get_json(silent=True) or {}
    portal = str(data.get("portal", "student")).lower()
    if portal not in SLUG_TO_ROLE:
        return jsonify({"error": "Invalid portal."}), 400
    user, err = authenticate_portal_user(
        str(data.get("login_id", "")),
        str(data.get("password", "")),
        portal,
    )
    if err:
        return jsonify({"error": err}), 401
    login_user_session(user)
    return jsonify({"user": {"id": user["id"], "login_id": user["login_id"], "role": user["role"], "name": user["name"]}})


@api_bp.route("/auth/logout", methods=["POST"])
def api_logout():
    logout_user_session()
    return jsonify({"ok": True})


@api_bp.route("/auth/me")
def api_me():
    if not g.user:
        return jsonify({"error": "Not authenticated."}), 401
    return jsonify({"user": g.user})


@api_bp.route("/notifications")
@role_required()
def get_notifications():
    db = get_db()
    rows = [
        dict(r)
        for r in db.execute(
            "SELECT * FROM notifications WHERE user_id = ? ORDER BY id DESC LIMIT 25",
            (g.user["id"],),
        ).fetchall()
    ]
    return jsonify({"notifications": rows, "unread_count": g.unread_notifications})


@api_bp.route("/notifications/<int:notif_id>/read", methods=["POST"])
@role_required()
def mark_notification_read(notif_id: int):
    db = get_db()
    db.execute("UPDATE notifications SET is_read = 1 WHERE id = ? AND user_id = ?", (notif_id, g.user["id"]))
    db.commit()
    return jsonify({"ok": True})


@api_bp.route("/notifications/read-all", methods=["POST"])
@role_required()
def mark_all_notifications_read():
    db = get_db()
    db.execute("UPDATE notifications SET is_read = 1 WHERE user_id = ?", (g.user["id"],))
    db.commit()
    return jsonify({"ok": True})


@api_bp.route("/applications/apply", methods=["POST"])
@role_required("STUDENT")
def api_apply():
    try:
        app_id = submit_application(g.user["id"])
        return jsonify({"application_id": app_id, "status": "PENDING"}), 201
    except WorkflowError as exc:
        return jsonify({"error": exc.message}), exc.status_code


@api_bp.route("/applications/resubmit", methods=["POST"])
@role_required("STUDENT")
def api_resubmit():
    try:
        app_id = resubmit_application(g.user["id"])
        return jsonify({"application_id": app_id, "status": "PENDING"}), 200
    except WorkflowError as exc:
        return jsonify({"error": exc.message}), exc.status_code


@api_bp.route("/applications/<int:app_id>/decision", methods=["POST"])
@role_required("FACULTY", "LIBRARY", "OFFICE")
def api_decide(app_id: int):
    data = request.get_json(silent=True) or {}
    raw_subject_review_id = data.get("subject_review_id")
    try:
        subject_review_id = int(raw_subject_review_id) if raw_subject_review_id is not None else None
    except (TypeError, ValueError):
        return jsonify({"error": "subject_review_id must be a positive integer."}), 400
    if subject_review_id is not None and subject_review_id < 1:
        return jsonify({"error": "subject_review_id must be a positive integer."}), 400
    try:
        result = process_department_decision(
            app_id,
            g.user,
            str(data.get("decision", "")),
            str(data.get("remarks", "")),
            stage=data.get("stage"),
            subject_review_id=subject_review_id,
        )
        return jsonify(result), 200
    except WorkflowError as exc:
        return jsonify({"error": exc.message}), exc.status_code


@api_bp.route("/receipts/<int:fee_id>")
@role_required("STUDENT", "FACULTY", "OFFICE", "ADMIN")
def download_receipt(fee_id: int):
    """Serve uploaded fee receipt only to the owning student, Office staff, or Admin."""
    db = get_db()
    fee = db.execute(
        """SELECT fr.receipt_path, sp.user_id AS student_user_id
           FROM fee_records fr
           JOIN student_profiles sp ON sp.id = fr.student_id
           WHERE fr.id = ?""",
        (fee_id,),
    ).fetchone()
    if fee is None or not fee["receipt_path"]:
        abort(404)

    if g.user["role"] == "STUDENT" and int(fee["student_user_id"]) != int(g.user["id"]):
        abort(403)

    upload_dir = current_app.config["UPLOAD_FOLDER"]
    file_path = os.path.join(upload_dir, fee["receipt_path"])
    if not os.path.isfile(file_path):
        abort(404)
    return send_from_directory(upload_dir, fee["receipt_path"])


@api_bp.route("/certificates/<int:cert_id>/pdf")
@role_required("STUDENT", "ADMIN")
def download_certificate_pdf(cert_id: int):
    """Generate and stream the official Digital No Due Certificate PDF."""
    db = get_db()
    cert = db.execute(
        """SELECT c.*, a.overall_status, a.faculty_status, a.library_status, a.office_status,
                  a.academic_year, a.semester, sp.usn, sp.user_id AS student_user_id,
                  u.name AS student_name, d.name AS department_name, d.code AS department_code
           FROM certificates c
           JOIN no_due_applications a ON a.id = c.application_id
           JOIN student_profiles sp ON sp.id = c.student_id
           JOIN users u ON u.id = sp.user_id
           JOIN departments d ON d.id = sp.department_id
           WHERE c.id = ?""",
        (cert_id,),
    ).fetchone()

    if cert is None:
        abort(404)
    if g.user["role"] == "STUDENT" and int(cert["student_user_id"]) != int(g.user["id"]):
        abort(403)
    if (
        not cert["is_valid"]
        or cert["overall_status"] != "APPROVED"
        or cert["faculty_status"] != "APPROVED"
        or cert["library_status"] != "APPROVED"
        or cert["office_status"] != "APPROVED"
    ):
        return jsonify({"error": "Certificate cannot be generated until all departments approve."}), 403

    # Fetch approver identities and dates from approval history
    approvals = db.execute(
        """SELECT h.stage, h.created_at, u.name AS actor_name
           FROM approval_history h
           JOIN users u ON u.id = h.actor_user_id
           WHERE h.application_id = ? AND h.action = 'APPROVED'
           ORDER BY h.id DESC""",
        (cert["application_id"],),
    ).fetchall()
    approver_map: dict[str, dict[str, str]] = {}
    for row in approvals:
        if row["stage"] not in approver_map:
            approver_map[row["stage"]] = {
                "name": row["actor_name"],
                "date": row["created_at"][:10],
            }

    cert_data = dict(cert)
    cert_data["faculty_approver"] = approver_map.get("FACULTY", {}).get("name", "Department Faculty")
    cert_data["faculty_date"] = approver_map.get("FACULTY", {}).get("date", cert["issued_at"][:10])
    cert_data["library_approver"] = approver_map.get("LIBRARY", {}).get("name", "Library Dept.")
    cert_data["library_date"] = approver_map.get("LIBRARY", {}).get("date", cert["issued_at"][:10])
    cert_data["office_approver"] = approver_map.get("OFFICE", {}).get("name", "Accounts Office")
    cert_data["office_date"] = approver_map.get("OFFICE", {}).get("date", cert["issued_at"][:10])

    verify_url = url_for(
        "main.verify_certificate",
        certificate_number=cert["certificate_number"],
        token=cert["verification_token"],
        _external=True,
    )
    pdf_bytes = generate_certificate_pdf(cert_data, verify_url)

    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={
            "Content-Disposition": f"attachment; filename=NoDueCertificate_{cert['usn']}.pdf"
        },
    )


@api_bp.route("/certificates/verify")
def verify_certificate_api():
    cert_num = request.args.get("cert", "").strip()
    token = request.args.get("token", "").strip()
    if not cert_num:
        return jsonify({"valid": False, "error": "Certificate number is required."}), 400

    db = get_db()
    row = db.execute(
        """SELECT c.certificate_number, c.verification_token, c.issued_at, c.is_valid,
                  a.overall_status, sp.usn, u.name AS student_name,
                  d.code AS department_code, d.name AS department_name, a.semester, a.academic_year
           FROM certificates c
           JOIN no_due_applications a ON a.id = c.application_id
           JOIN student_profiles sp ON sp.id = c.student_id
           JOIN users u ON u.id = sp.user_id
           JOIN departments d ON d.id = sp.department_id
           WHERE LOWER(c.certificate_number) = LOWER(?)""",
        (cert_num,),
    ).fetchone()
    if row is None or not row["is_valid"] or row["overall_status"] != "APPROVED":
        return jsonify({"valid": False, "error": "Certificate not found or invalid."}), 404
    if token and row["verification_token"] != token:
        return jsonify({"valid": False, "error": "Verification token mismatch."}), 400

    data = dict(row)
    data.pop("verification_token", None)
    return jsonify({"valid": True, "certificate": data})
