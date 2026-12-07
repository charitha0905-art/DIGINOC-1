"""Office / Accounts portal routes: fee ledger, receipt verification, clearance queue."""

from __future__ import annotations

from flask import Blueprint, flash, g, redirect, render_template, request, url_for

from app.auth import role_required
from app.db import get_db, utc_now_iso
from app.workflow import (
    WorkflowError,
    create_notification,
    get_student_clearance_blockers,
    process_department_decision,
)

office_bp = Blueprint("office", __name__, url_prefix="/dashboard/office")


@office_bp.route("/")
@role_required("FACULTY", "OFFICE")
def dashboard():
    db = get_db()
    usn_query = request.args.get("usn", "").strip()

    queue_rows = [
        dict(r)
        for r in db.execute(
            """SELECT a.*, sp.usn, sp.semester, u.name AS student_name, d.code AS dept_code
               FROM no_due_applications a
               JOIN student_profiles sp ON sp.id = a.student_id
               JOIN users u ON u.id = sp.user_id
               JOIN departments d ON d.id = sp.department_id
               WHERE a.faculty_status = 'APPROVED' AND a.library_status = 'APPROVED'
               ORDER BY CASE WHEN a.current_stage = 'OFFICE' AND a.overall_status = 'PENDING' THEN 0 ELSE 1 END, a.updated_at DESC"""
        ).fetchall()
    ]
    for item in queue_rows:
        blockers = get_student_clearance_blockers(db, int(item["student_id"]))
        item["office_clear"] = blockers["office_clear"]
        item["outstanding_amount"] = blockers["fee_total_outstanding"]

    selected_student = None
    student_fees = []
    student_blockers = None
    if usn_query:
        stu = db.execute(
            """SELECT sp.*, u.name AS student_name, u.email, d.code AS dept_code, d.name AS dept_name,
                      a.id AS application_id, a.current_stage, a.overall_status, a.office_status
               FROM student_profiles sp
               JOIN users u ON u.id = sp.user_id
               JOIN departments d ON d.id = sp.department_id
               LEFT JOIN no_due_applications a ON a.student_id = sp.id
               WHERE LOWER(sp.usn) LIKE LOWER(?) OR LOWER(u.name) LIKE LOWER(?)
               LIMIT 1""",
            (f"%{usn_query}%", f"%{usn_query}%"),
        ).fetchone()
        if stu:
            selected_student = dict(stu)
            student_fees = [
                dict(f)
                for f in db.execute(
                    "SELECT * FROM fee_records WHERE student_id = ? ORDER BY id ASC",
                    (stu["id"],),
                ).fetchall()
            ]
            student_blockers = get_student_clearance_blockers(db, int(stu["id"]))

    pending_receipts = [
        dict(r)
        for r in db.execute(
            """SELECT fr.*, sp.usn, u.name AS student_name
               FROM fee_records fr
               JOIN student_profiles sp ON sp.id = fr.student_id
               JOIN users u ON u.id = sp.user_id
               WHERE fr.status IN ('RECEIPT_UPLOADED', 'UNPAID')
               ORDER BY CASE WHEN fr.status = 'RECEIPT_UPLOADED' THEN 0 ELSE 1 END, fr.updated_at DESC"""
        ).fetchall()
    ]

    notifications = [
        dict(n)
        for n in db.execute(
            "SELECT * FROM notifications WHERE user_id = ? ORDER BY id DESC LIMIT 15",
            (g.user["id"],),
        ).fetchall()
    ]

    return render_template(
        "office/dashboard.html",
        active_tab="office",
        usn_query=usn_query,
        queue=queue_rows,
        selected_student=selected_student,
        student_fees=student_fees,
        student_blockers=student_blockers,
        pending_receipts=pending_receipts,
        notifications=notifications,
    )


@office_bp.route("/fees/add", methods=["POST"])
@role_required("FACULTY", "OFFICE")
def add_fee():
    usn = request.form.get("usn", "").strip()
    fee_type = request.form.get("fee_type", "OTHER").upper()
    title = request.form.get("title", "").strip()
    amount = request.form.get("total_amount", type=float)

    if fee_type not in ("TUITION", "EXAM", "OTHER") or not usn or not title or not amount or amount <= 0:
        flash("Provide valid USN, fee type, title, and positive amount.", "error")
        return redirect(url_for("office.dashboard", usn=usn))

    db = get_db()
    stu = db.execute("SELECT id, user_id, usn FROM student_profiles WHERE LOWER(usn) = LOWER(?)", (usn,)).fetchone()
    if stu is None:
        flash(f"No student found with USN '{usn}'.", "error")
        return redirect(url_for("office.dashboard", usn=usn))

    now = utc_now_iso()
    db.execute(
        """INSERT INTO fee_records (student_id, fee_type, title, total_amount, paid_amount, is_mandatory, status, remarks, updated_at)
           VALUES (?, ?, ?, ?, 0.0, 1, 'UNPAID', 'Added by Office/Accounts', ?)""",
        (stu["id"], fee_type, title, round(amount, 2), now),
    )
    create_notification(
        db,
        int(stu["user_id"]),
        "Pending Office Fee Added",
        f"New fee item '{title}' (Rs. {amount:.2f}) has been posted to your account.",
        "OFFICE",
        now,
    )
    db.commit()
    flash(f"Fee item '{title}' added for {stu['usn']}.", "success")
    return redirect(url_for("office.dashboard", usn=stu["usn"]))


@office_bp.route("/fees/<int:fee_id>/verify", methods=["POST"])
@role_required("FACULTY", "OFFICE")
def verify_fee(fee_id: int):
    action = request.form.get("action", "PAID").upper()
    remarks = request.form.get("remarks", "").strip()
    db = get_db()
    fee = db.execute(
        """SELECT fr.*, sp.usn, sp.user_id
           FROM fee_records fr
           JOIN student_profiles sp ON sp.id = fr.student_id
           WHERE fr.id = ?""",
        (fee_id,),
    ).fetchone()
    if fee is None:
        flash("Fee record not found.", "error")
        return redirect(url_for("office.dashboard"))

    now = utc_now_iso()
    if action == "PAID":
        db.execute(
            """UPDATE fee_records
               SET status = 'PAID', paid_amount = total_amount,
                   remarks = ?, verified_by_id = ?, verified_at = ?, updated_at = ?
               WHERE id = ?""",
            (remarks or f"Verified by {g.user['name']}", g.user["id"], now, now, fee_id),
        )
        create_notification(
            db,
            int(fee["user_id"]),
            "Fee Payment Verified",
            f"Your payment for '{fee['title']}' (Rs. {float(fee['total_amount']):.2f}) has been verified and marked PAID.",
            "OFFICE",
            now,
        )
        flash(f"Marked '{fee['title']}' as PAID.", "success")
    else:
        db.execute(
            """UPDATE fee_records
               SET status = 'UNPAID', paid_amount = 0.0,
                   remarks = ?, verified_by_id = ?, verified_at = NULL, updated_at = ?
               WHERE id = ?""",
            (remarks or "Receipt rejected / payment unpaid. Please upload valid proof.", g.user["id"], now, fee_id),
        )
        create_notification(
            db,
            int(fee["user_id"]),
            "Pending Fee Verification Issue",
            f"Payment for '{fee['title']}' remains UNPAID. {remarks or 'Please upload a valid receipt.'}",
            "OFFICE",
            now,
        )
        flash(f"Marked '{fee['title']}' as UNPAID.", "info")

    db.commit()
    return redirect(url_for("office.dashboard", usn=fee["usn"]))


@office_bp.route("/applications/<int:app_id>/decision", methods=["POST"])
@role_required("FACULTY", "OFFICE")
def decide_application(app_id: int):
    decision = request.form.get("decision", "")
    remarks = request.form.get("remarks", "")
    usn_back = request.form.get("usn", "").strip()
    try:
        res = process_department_decision(app_id, g.user, decision, remarks, stage="OFFICE")
        if res.get("certificate_number"):
            flash(f"Office clearance approved! Certificate {res['certificate_number']} generated automatically.", "success")
        else:
            flash(f"Office clearance {decision.lower()} successfully.", "success")
    except WorkflowError as exc:
        flash(exc.message, "error")
    return redirect(url_for("office.dashboard", usn=usn_back) if usn_back else url_for("office.dashboard"))
