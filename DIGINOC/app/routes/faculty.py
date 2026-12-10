"""Faculty portal routes: assigned students, departmental dues, approve/reject, history."""

from __future__ import annotations

from flask import Blueprint, flash, g, redirect, render_template, request, url_for

from app.auth import role_required
from app.db import get_db, utc_now_iso
from app.subjects import subjects_for_faculty
from app.workflow import WorkflowError, create_notification, process_department_decision

faculty_bp = Blueprint("faculty", __name__, url_prefix="/dashboard/faculty")


def _get_faculty_profile(user_id: int) -> dict | None:
    db = get_db()
    row = db.execute(
        """SELECT fp.*, d.code AS dept_code, d.name AS dept_name
           FROM faculty_profiles fp
           JOIN departments d ON d.id = fp.department_id
           WHERE fp.user_id = ?""",
        (user_id,),
    ).fetchone()
    return dict(row) if row else None


@faculty_bp.route("/")
@role_required("FACULTY")
def dashboard():
    db = get_db()
    fac = _get_faculty_profile(g.user["id"])
    search = request.args.get("q", "").strip()
    status_filter = request.args.get("status", "ALL").upper()

    query = """
        SELECT sp.id AS student_id, sp.usn, sp.semester, sp.academic_year,
               u.name AS student_name, u.email, d.code AS dept_code,
               a.id AS application_id, a.overall_status, a.current_stage,
               a.faculty_status, a.library_status, a.office_status, a.submitted_at,
               (SELECT COUNT(*) FROM departmental_dues dd WHERE dd.student_id = sp.id AND dd.is_cleared = 0) AS pending_dept_dues
        FROM student_profiles sp
        JOIN users u ON u.id = sp.user_id
        JOIN departments d ON d.id = sp.department_id
        LEFT JOIN no_due_applications a ON a.student_id = sp.id
        JOIN student_faculty_assignments sfa
          ON sfa.student_id = sp.id AND sfa.faculty_profile_id = ?
        WHERE u.is_active = 1
    """
    params: list = [fac["id"]]

    if search:
        query += " AND (LOWER(sp.usn) LIKE LOWER(?) OR LOWER(u.name) LIKE LOWER(?))"
        like = f"%{search}%"
        params.extend([like, like])

    if status_filter in ("PENDING", "APPROVED", "REJECTED"):
        query += " AND a.faculty_status = ?"
        params.append(status_filter)

    query += " ORDER BY CASE WHEN a.current_stage = 'FACULTY' AND a.overall_status = 'PENDING' THEN 0 ELSE 1 END, u.name COLLATE NOCASE ASC"
    students = [dict(r) for r in db.execute(query, params).fetchall()]

    review_rows = db.execute(
        """SELECT sr.id, sr.application_id, sr.subject_code, sr.subject_name,
                  sr.status, sr.remarks, sr.reviewed_at, sp.id AS student_id
           FROM application_subject_reviews sr
           JOIN no_due_applications a ON a.id = sr.application_id
           JOIN student_profiles sp ON sp.id = a.student_id
           WHERE sr.faculty_profile_id = ?
           ORDER BY a.submitted_at DESC, sr.subject_name COLLATE NOCASE""",
        (fac["id"],),
    ).fetchall()
    subject_reviews_by_student: dict[int, list[dict]] = {}
    for row in review_rows:
        subject_reviews_by_student.setdefault(int(row["student_id"]), []).append(dict(row))

    # Attach dues for every student assigned to this faculty member.
    dues_rows = db.execute(
        """SELECT dd.* FROM departmental_dues dd
           JOIN student_profiles sp ON sp.id = dd.student_id
           JOIN student_faculty_assignments sfa
             ON sfa.student_id = sp.id AND sfa.faculty_profile_id = ?
           ORDER BY dd.id DESC""",
        (fac["id"],),
    ).fetchall()
    dues_by_student: dict[int, list[dict]] = {}
    for r in dues_rows:
        dues_by_student.setdefault(int(r["student_id"]), []).append(dict(r))

    notifications = [
        dict(n)
        for n in db.execute(
            "SELECT * FROM notifications WHERE user_id = ? ORDER BY id DESC LIMIT 15",
            (g.user["id"],),
        ).fetchall()
    ]

    return render_template(
        "faculty/dashboard.html",
        active_tab="overview",
        faculty=fac,
        faculty_subjects=subjects_for_faculty(g.user["name"]),
        students=students,
        subject_reviews_by_student=subject_reviews_by_student,
        dues_by_student=dues_by_student,
        notifications=notifications,
        search=search,
        status_filter=status_filter,
    )


@faculty_bp.route("/dues/add", methods=["POST"])
@role_required("FACULTY")
def add_departmental_due():
    db = get_db()
    fac = _get_faculty_profile(g.user["id"])
    student_id = request.form.get("student_id", type=int)
    title = request.form.get("title", "").strip()
    amount = request.form.get("amount", type=float) or 0.0
    remarks = request.form.get("remarks", "").strip()

    if not student_id or not title:
        flash("Student and due title are required.", "error")
        return redirect(url_for("faculty.dashboard"))

    stu = db.execute(
        """SELECT sp.id, sp.user_id
           FROM student_profiles sp
           JOIN student_faculty_assignments sfa ON sfa.student_id = sp.id
           WHERE sp.id = ? AND sfa.faculty_profile_id = ?""",
        (student_id, fac["id"]),
    ).fetchone()
    if stu is None:
        flash("Student is not assigned to your faculty account.", "error")
        return redirect(url_for("faculty.dashboard"))

    now = utc_now_iso()
    db.execute(
        "INSERT INTO departmental_dues (student_id, title, amount, is_cleared, remarks, updated_by_id, updated_at) VALUES (?, ?, ?, 0, ?, ?, ?)",
        (student_id, title, max(0.0, amount), remarks, g.user["id"], now),
    )
    create_notification(
        db,
        int(stu["user_id"]),
        "Departmental Due Recorded",
        f"Faculty recorded a departmental due: {title}.",
        "FACULTY",
        now,
    )
    db.commit()
    flash("Departmental due added.", "info")
    return redirect(url_for("faculty.dashboard"))


@faculty_bp.route("/dues/<int:due_id>/clear", methods=["POST"])
@role_required("FACULTY")
def clear_departmental_due(due_id: int):
    db = get_db()
    fac = _get_faculty_profile(g.user["id"])
    due = db.execute(
        """SELECT dd.id, sp.user_id, dd.title
           FROM departmental_dues dd
           JOIN student_profiles sp ON sp.id = dd.student_id
           JOIN student_faculty_assignments sfa ON sfa.student_id = sp.id
           WHERE dd.id = ? AND sfa.faculty_profile_id = ?""",
        (due_id, fac["id"]),
    ).fetchone()
    if due is None:
        flash("Departmental due record not found.", "error")
        return redirect(url_for("faculty.dashboard"))

    now = utc_now_iso()
    db.execute(
        "UPDATE departmental_dues SET is_cleared = 1, remarks = 'Cleared by faculty', updated_by_id = ?, updated_at = ? WHERE id = ?",
        (g.user["id"], now, due_id),
    )
    db.commit()
    flash(f"Marked '{due['title']}' as cleared.", "success")
    return redirect(url_for("faculty.dashboard"))


@faculty_bp.route("/applications/<int:app_id>/decision", methods=["POST"])
@role_required("FACULTY")
def decide_application(app_id: int):
    decision = request.form.get("decision", "")
    remarks = request.form.get("remarks", "")
    subject_review_id = request.values.get("subject_review_id", type=int)
    try:
        process_department_decision(
            app_id,
            g.user,
            decision,
            remarks,
            stage="FACULTY",
            subject_review_id=subject_review_id,
        )
        flash(f"Application {decision.lower()} successfully.", "success")
    except WorkflowError as exc:
        flash(exc.message, "error")
    return redirect(url_for("faculty.dashboard"))


@faculty_bp.route("/history")
@role_required("FACULTY")
def history():
    db = get_db()
    fac = _get_faculty_profile(g.user["id"])
    rows = [
        dict(r)
        for r in db.execute(
            """SELECT h.*, a.overall_status, a.faculty_status, sp.usn, u.name AS student_name,
                      actor.name AS actor_name
               FROM approval_history h
               JOIN no_due_applications a ON a.id = h.application_id
               JOIN student_profiles sp ON sp.id = a.student_id
               JOIN student_faculty_assignments sfa ON sfa.student_id = sp.id
               JOIN users u ON u.id = sp.user_id
               JOIN users actor ON actor.id = h.actor_user_id
               WHERE sfa.faculty_profile_id = ?
               ORDER BY h.id DESC""",
            (fac["id"],),
        ).fetchall()
    ]
    return render_template("faculty/history.html", active_tab="history", faculty=fac, history=rows)
