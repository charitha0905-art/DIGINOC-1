"""Library Department portal routes: USN lookup, books/fines management, clearance queue."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from flask import Blueprint, flash, g, redirect, render_template, request, url_for

from app.auth import role_required
from app.db import get_db, utc_now_iso
from app.workflow import (
    DAILY_LIBRARY_FINE,
    WorkflowError,
    calculate_overdue_fine,
    create_notification,
    get_student_clearance_blockers,
    process_department_decision,
)

library_bp = Blueprint("library", __name__, url_prefix="/dashboard/library")


@library_bp.route("/")
@role_required("FACULTY", "LIBRARY")
def dashboard():
    db = get_db()
    usn_query = request.args.get("usn", "").strip()

    # Clearance queue: applications at Library stage or previously reviewed by Library
    queue_rows = [
        dict(r)
        for r in db.execute(
            """SELECT a.*, sp.usn, sp.semester, u.name AS student_name, d.code AS dept_code
               FROM no_due_applications a
               JOIN student_profiles sp ON sp.id = a.student_id
               JOIN users u ON u.id = sp.user_id
               JOIN departments d ON d.id = sp.department_id
               WHERE a.faculty_status = 'APPROVED'
               ORDER BY CASE WHEN a.current_stage = 'LIBRARY' AND a.overall_status = 'PENDING' THEN 0 ELSE 1 END, a.updated_at DESC"""
        ).fetchall()
    ]
    for item in queue_rows:
        blockers = get_student_clearance_blockers(db, int(item["student_id"]))
        item["library_clear"] = blockers["library_clear"]
        item["unreturned_count"] = len(blockers["library_unreturned"])
        item["unpaid_fine_total"] = blockers["library_total_fine"]

    selected_student = None
    student_books = []
    student_blockers = None
    if usn_query:
        stu = db.execute(
            """SELECT sp.*, u.name AS student_name, u.email, d.code AS dept_code, d.name AS dept_name,
                      a.id AS application_id, a.current_stage, a.overall_status, a.library_status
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
            student_books = [
                dict(b)
                for b in db.execute(
                    "SELECT * FROM library_records WHERE student_id = ? ORDER BY id DESC",
                    (stu["id"],),
                ).fetchall()
            ]
            student_blockers = get_student_clearance_blockers(db, int(stu["id"]))

    all_records = [
        dict(r)
        for r in db.execute(
            """SELECT lr.*, sp.usn, u.name AS student_name
               FROM library_records lr
               JOIN student_profiles sp ON sp.id = lr.student_id
               JOIN users u ON u.id = sp.user_id
               ORDER BY CASE WHEN lr.returned_at IS NULL THEN 0 ELSE 1 END, lr.id DESC
               LIMIT 40"""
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
        "library/dashboard.html",
        active_tab="library",
        usn_query=usn_query,
        queue=queue_rows,
        selected_student=selected_student,
        student_books=student_books,
        student_blockers=student_blockers,
        all_records=all_records,
        notifications=notifications,
        daily_fine=DAILY_LIBRARY_FINE,
    )


@library_bp.route("/books/issue", methods=["POST"])
@role_required("FACULTY", "LIBRARY")
def issue_book():
    usn = request.form.get("usn", "").strip()
    book_title = request.form.get("book_title", "").strip()
    book_code = request.form.get("book_code", "").strip()
    isbn = request.form.get("isbn", "").strip()
    days_allowed = request.form.get("days", type=int) or 14

    if not usn or not book_title or not book_code:
        flash("USN, Book Title, and Book Code are required.", "error")
        return redirect(url_for("library.dashboard", usn=usn))

    db = get_db()
    stu = db.execute("SELECT id, user_id, usn FROM student_profiles WHERE LOWER(usn) = LOWER(?)", (usn,)).fetchone()
    if stu is None:
        flash(f"No student found with USN '{usn}'.", "error")
        return redirect(url_for("library.dashboard", usn=usn))

    today = datetime.now(timezone.utc).date()
    due_date = (today + timedelta(days=max(1, days_allowed))).strftime("%Y-%m-%d")
    db.execute(
        """INSERT INTO library_records
           (student_id, book_title, book_code, isbn, borrowed_at, due_date, returned_at, fine_amount, fine_paid, status)
           VALUES (?, ?, ?, ?, ?, ?, NULL, 0.0, 0, 'BORROWED')""",
        (stu["id"], book_title, book_code, isbn, today.strftime("%Y-%m-%d"), due_date),
    )
    create_notification(
        db,
        int(stu["user_id"]),
        "Library Book Issued",
        f"Issued '{book_title}' ({book_code}). Return due by {due_date}.",
        "LIBRARY",
    )
    db.commit()
    flash(f"Book '{book_title}' issued to {stu['usn']}.", "success")
    return redirect(url_for("library.dashboard", usn=stu["usn"]))


@library_bp.route("/books/<int:record_id>/return", methods=["POST"])
@role_required("FACULTY", "LIBRARY")
def return_book(record_id: int):
    db = get_db()
    rec = db.execute(
        """SELECT lr.*, sp.usn, sp.user_id
           FROM library_records lr
           JOIN student_profiles sp ON sp.id = lr.student_id
           WHERE lr.id = ?""",
        (record_id,),
    ).fetchone()
    if rec is None:
        flash("Library record not found.", "error")
        return redirect(url_for("library.dashboard"))

    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    computed_fine = max(float(rec["fine_amount"]), calculate_overdue_fine(rec["due_date"], today_str))
    fine_paid = 1 if computed_fine == 0 else int(rec["fine_paid"])

    db.execute(
        """UPDATE library_records
           SET returned_at = ?, fine_amount = ?, fine_paid = ?, status = 'RETURNED'
           WHERE id = ?""",
        (today_str, computed_fine, fine_paid, record_id),
    )
    if computed_fine > 0 and not fine_paid:
        create_notification(
            db,
            int(rec["user_id"]),
            "Pending Library Fine",
            f"Book '{rec['book_title']}' returned with an overdue fine of Rs. {computed_fine:.2f}. Pay fine for Library clearance.",
            "LIBRARY",
        )
    db.commit()
    flash(f"Book '{rec['book_title']}' marked returned. Fine: Rs. {computed_fine:.2f}.", "success")
    return redirect(url_for("library.dashboard", usn=rec["usn"]))


@library_bp.route("/books/<int:record_id>/pay-fine", methods=["POST"])
@role_required("FACULTY", "LIBRARY")
def pay_fine(record_id: int):
    db = get_db()
    rec = db.execute(
        """SELECT lr.*, sp.usn, sp.user_id
           FROM library_records lr
           JOIN student_profiles sp ON sp.id = lr.student_id
           WHERE lr.id = ?""",
        (record_id,),
    ).fetchone()
    if rec is None:
        flash("Library record not found.", "error")
        return redirect(url_for("library.dashboard"))

    db.execute("UPDATE library_records SET fine_paid = 1 WHERE id = ?", (record_id,))
    create_notification(
        db,
        int(rec["user_id"]),
        "Library Fine Cleared",
        f"Fine of Rs. {float(rec['fine_amount']):.2f} for '{rec['book_title']}' marked as paid.",
        "LIBRARY",
    )
    db.commit()
    flash("Library fine marked as paid.", "success")
    return redirect(url_for("library.dashboard", usn=rec["usn"]))


@library_bp.route("/applications/<int:app_id>/decision", methods=["POST"])
@role_required("FACULTY", "LIBRARY")
def decide_application(app_id: int):
    decision = request.form.get("decision", "")
    remarks = request.form.get("remarks", "")
    usn_back = request.form.get("usn", "").strip()
    try:
        process_department_decision(app_id, g.user, decision, remarks, stage="LIBRARY")
        flash(f"Library clearance {decision.lower()} successfully.", "success")
    except WorkflowError as exc:
        flash(exc.message, "error")
    return redirect(url_for("library.dashboard", usn=usn_back) if usn_back else url_for("library.dashboard"))
