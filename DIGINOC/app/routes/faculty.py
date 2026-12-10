"""Faculty portal routes: assigned students, work completion, approve/reject, history."""

from __future__ import annotations

from flask import Blueprint, flash, g, redirect, render_template, request, url_for

from app.auth import role_required
from app.db import get_db, utc_now_iso
from app.subjects import subjects_for_faculty
from app.workflow import WorkflowError, process_department_decision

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
               a.faculty_status, a.library_status, a.office_status, a.submitted_at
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
        review = dict(row)
        if review["remarks"] == "Grandfathered from existing faculty approval.":
            review["remarks"] = ""
        subject_reviews_by_student.setdefault(int(row["student_id"]), []).append(review)

    completion_rows = db.execute(
        """SELECT fwc.student_id, fwc.assignment_completed, fwc.attendance_completed,
                  fwc.faculty_feedback_completed, fwc.ia_marks_completed
           FROM faculty_work_completions fwc
           JOIN student_faculty_assignments sfa
             ON sfa.student_id = fwc.student_id
            AND sfa.faculty_profile_id = fwc.faculty_profile_id
           WHERE fwc.faculty_profile_id = ?""",
        (fac["id"],),
    ).fetchall()
    work_completions_by_student = {
        int(row["student_id"]): dict(row)
        for row in completion_rows
    }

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
        work_completions_by_student=work_completions_by_student,
        notifications=notifications,
        search=search,
        status_filter=status_filter,
    )


@faculty_bp.route("/students/<int:student_id>/work-completion", methods=["POST"])
@role_required("FACULTY")
def update_work_completion(student_id: int):
    db = get_db()
    fac = _get_faculty_profile(g.user["id"])
    assignment = db.execute(
        """SELECT 1 FROM student_faculty_assignments
           WHERE student_id = ? AND faculty_profile_id = ?""",
        (student_id, fac["id"]),
    ).fetchone()
    if assignment is None:
        flash("Student is not assigned to your faculty account.", "error")
        return redirect(url_for("faculty.dashboard"))

    fields = (
        "assignment_completed",
        "attendance_completed",
        "faculty_feedback_completed",
        "ia_marks_completed",
    )
    submitted_values = []
    for field in fields:
        values = request.form.getlist(field)
        if len(values) > 1 or any(value != "1" for value in values):
            flash("Invalid work completion checklist.", "error")
            return redirect(url_for("faculty.dashboard"))
        submitted_values.append(int(bool(values)))

    now = utc_now_iso()
    db.execute(
        """INSERT INTO faculty_work_completions
           (student_id, faculty_profile_id, assignment_completed, attendance_completed,
            faculty_feedback_completed, ia_marks_completed, updated_by_user_id, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(student_id, faculty_profile_id) DO UPDATE SET
               assignment_completed = excluded.assignment_completed,
               attendance_completed = excluded.attendance_completed,
               faculty_feedback_completed = excluded.faculty_feedback_completed,
               ia_marks_completed = excluded.ia_marks_completed,
               updated_by_user_id = excluded.updated_by_user_id,
               updated_at = excluded.updated_at""",
        (student_id, fac["id"], *submitted_values, g.user["id"], now),
    )
    db.commit()
    flash("Work completion checklist saved.", "success")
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
