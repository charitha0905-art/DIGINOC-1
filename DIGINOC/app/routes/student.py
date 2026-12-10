"""Student portal routes: personal dashboard, apply/resubmit, fees, library, hall ticket."""

from __future__ import annotations

import os
import secrets

from flask import Blueprint, current_app, flash, g, redirect, render_template, request, url_for
from werkzeug.utils import secure_filename

from app.auth import role_required
from app.db import get_db, utc_now_iso
from app.subjects import SUBJECT_FACULTY_ALLOCATIONS
from app.workflow import (
    WorkflowError,
    compute_hall_ticket_status,
    get_student_clearance_blockers,
    notify_role,
    resubmit_application,
    submit_application,
)

student_bp = Blueprint("student", __name__, url_prefix="/dashboard/student")

ALLOWED_RECEIPT_EXTENSIONS = {"pdf", "png", "jpg", "jpeg"}


def _get_student_context(user_id: int) -> dict:
    db = get_db()
    student = db.execute(
        """SELECT sp.*, u.name AS student_name, u.email, u.phone, u.login_id,
                  d.code AS dept_code, d.name AS dept_name
           FROM student_profiles sp
           JOIN users u ON u.id = sp.user_id
           JOIN departments d ON d.id = sp.department_id
           WHERE sp.user_id = ?""",
        (user_id,),
    ).fetchone()

    application = db.execute(
        "SELECT * FROM no_due_applications WHERE student_id = ?",
        (student["id"],),
    ).fetchone()

    certificate = None
    history = []
    subject_reviews = []
    if application:
        certificate = db.execute(
            "SELECT * FROM certificates WHERE application_id = ?",
            (application["id"],),
        ).fetchone()
        subject_reviews = db.execute(
            """SELECT sr.subject_code, sr.subject_name, sr.status, sr.remarks,
                      sr.reviewed_at, u.name AS faculty_name
               FROM application_subject_reviews sr
               JOIN faculty_profiles fp ON fp.id = sr.faculty_profile_id
               JOIN users u ON u.id = fp.user_id
               WHERE sr.application_id = ?
               ORDER BY sr.id""",
            (application["id"],),
        ).fetchall()
        history = db.execute(
            """SELECT h.*, u.name AS actor_name, u.role AS actor_role
               FROM approval_history h
               JOIN users u ON u.id = h.actor_user_id
               WHERE h.application_id = ?
               ORDER BY h.id DESC""",
            (application["id"],),
        ).fetchall()

    dept_dues = db.execute(
        "SELECT * FROM departmental_dues WHERE student_id = ? ORDER BY id DESC",
        (student["id"],),
    ).fetchall()
    library_records = db.execute(
        "SELECT * FROM library_records WHERE student_id = ? ORDER BY id DESC",
        (student["id"],),
    ).fetchall()
    fee_records = db.execute(
        "SELECT * FROM fee_records WHERE student_id = ? ORDER BY id ASC",
        (student["id"],),
    ).fetchall()
    notifications = db.execute(
        "SELECT * FROM notifications WHERE user_id = ? ORDER BY id DESC LIMIT 20",
        (user_id,),
    ).fetchall()

    blockers = get_student_clearance_blockers(db, int(student["id"]))
    hall_ticket = compute_hall_ticket_status(application, certificate)

    # Calculate progress percentage (0, 33, 66, 100)
    progress_pct = 0
    if application:
        completed_subjects = sum(1 for review in subject_reviews if review["status"] == "APPROVED")
        completed_clearances = sum(
            1
            for status in (application["library_status"], application["office_status"])
            if status == "APPROVED"
        )
        total_steps = len(subject_reviews) + 2
        progress_pct = int(round(((completed_subjects + completed_clearances) / total_steps) * 100))

    # Extract latest remarks per stage if rejected
    stage_remarks = {}
    for item in history:
        if item["action"] == "REJECTED" and item["stage"] not in stage_remarks:
            stage_remarks[item["stage"]] = item["remarks"]

    return {
        "student": dict(student),
        "application": dict(application) if application else None,
        "certificate": dict(certificate) if certificate else None,
        "subject_reviews": [dict(review) for review in subject_reviews],
        "history": [dict(h) for h in history],
        "dept_dues": [dict(d) for d in dept_dues],
        "library_records": [dict(l) for l in library_records],
        "fee_records": [dict(f) for f in fee_records],
        "notifications": [dict(n) for n in notifications],
        "blockers": blockers,
        "hall_ticket": hall_ticket,
        "progress_pct": progress_pct,
        "stage_remarks": stage_remarks,
    }


@student_bp.route("/")
@role_required("STUDENT")
def dashboard():
    ctx = _get_student_context(g.user["id"])
    db = get_db()
    ctx["faculty_work_checklists"] = [
        dict(row)
        for row in db.execute(
            """SELECT u.name AS faculty_name,
                      COALESCE(fwc.assignment_completed, 0) AS assignment_completed,
                      COALESCE(fwc.attendance_completed, 0) AS attendance_completed,
                      COALESCE(fwc.faculty_feedback_completed, 0) AS faculty_feedback_completed,
                      COALESCE(fwc.ia_marks_completed, 0) AS ia_marks_completed
               FROM student_faculty_assignments sfa
               JOIN faculty_profiles fp ON fp.id = sfa.faculty_profile_id
               JOIN users u ON u.id = fp.user_id
               LEFT JOIN faculty_work_completions fwc
                 ON fwc.student_id = sfa.student_id
                AND fwc.faculty_profile_id = sfa.faculty_profile_id
               WHERE sfa.student_id = ?
               ORDER BY u.name COLLATE NOCASE""",
            (ctx["student"]["id"],),
        ).fetchall()
    ]
    return render_template(
        "student/dashboard.html",
        active_tab="overview",
        subject_allocations=SUBJECT_FACULTY_ALLOCATIONS,
        **ctx,
    )


@student_bp.route("/apply", methods=["POST"])
@role_required("STUDENT")
def apply_no_due():
    try:
        submit_application(g.user["id"])
        flash("No Due Certificate request sent to all active faculty for review.", "success")
    except WorkflowError as exc:
        flash(exc.message, "error")
    return redirect(url_for("student.dashboard"))


@student_bp.route("/resubmit", methods=["POST"])
@role_required("STUDENT")
def resubmit_no_due():
    try:
        resubmit_application(g.user["id"])
        flash("Your No Due application has been resubmitted for verification.", "success")
    except WorkflowError as exc:
        flash(exc.message, "error")
    return redirect(url_for("student.dashboard"))


@student_bp.route("/fees")
@role_required("STUDENT")
def fees():
    ctx = _get_student_context(g.user["id"])
    return render_template("student/fees.html", active_tab="fees", **ctx)


@student_bp.route("/fees/upload", methods=["POST"])
@role_required("STUDENT")
def upload_fee_receipt():
    fee_id = request.form.get("fee_id", type=int)
    file = request.files.get("receipt")
    if not fee_id or not file or not file.filename:
        flash("Please select a fee record and a valid receipt file (PDF, PNG, JPG).", "error")
        return redirect(url_for("student.fees"))

    ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    if ext not in ALLOWED_RECEIPT_EXTENSIONS:
        flash("Invalid file format. Allowed formats: PDF, PNG, JPG, JPEG.", "error")
        return redirect(url_for("student.fees"))

    db = get_db()
    fee = db.execute(
        """SELECT fr.*, sp.user_id, sp.usn, u.name AS student_name
           FROM fee_records fr
           JOIN student_profiles sp ON sp.id = fr.student_id
           JOIN users u ON u.id = sp.user_id
           WHERE fr.id = ? AND sp.user_id = ?""",
        (fee_id, g.user["id"]),
    ).fetchone()
    if fee is None:
        flash("Fee record not found.", "error")
        return redirect(url_for("student.fees"))

    safe_name = secure_filename(f"{fee['usn']}_fee_{fee_id}_{secrets.token_hex(4)}.{ext}")
    dest_path = os.path.join(current_app.config["UPLOAD_FOLDER"], safe_name)
    file.save(dest_path)

    now = utc_now_iso()
    db.execute(
        """UPDATE fee_records
           SET status = 'RECEIPT_UPLOADED', receipt_path = ?, remarks = 'Receipt uploaded by student; awaiting Office verification.', updated_at = ?
           WHERE id = ?""",
        (safe_name, now, fee_id),
    )
    notify_role(
        db,
        "OFFICE",
        "Fee Receipt Uploaded",
        f"{fee['student_name']} ({fee['usn']}) uploaded a payment receipt for {fee['title']}.",
        "OFFICE",
        now,
    )
    db.commit()
    flash("Payment receipt uploaded successfully. Office staff will verify it shortly.", "success")
    return redirect(url_for("student.fees"))


@student_bp.route("/library")
@role_required("STUDENT")
def library_status():
    ctx = _get_student_context(g.user["id"])
    return render_template("student/library.html", active_tab="library", **ctx)


@student_bp.route("/hall-ticket")
@role_required("STUDENT")
def hall_ticket():
    ctx = _get_student_context(g.user["id"])
    return render_template("student/hall_ticket.html", active_tab="hall_ticket", **ctx)


@student_bp.route("/history")
@role_required("STUDENT")
def history():
    ctx = _get_student_context(g.user["id"])
    return render_template("student/history.html", active_tab="history", **ctx)
