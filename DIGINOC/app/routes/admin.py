"""Admin portal routes: KPIs, user/department management, applications monitor, reports."""

from __future__ import annotations

import csv
import io

from flask import Blueprint, Response, flash, g, redirect, render_template, request, url_for

from app.auth import hash_password, role_required
from app.db import get_db, transaction, utc_now_iso
from app.workflow import compute_hall_ticket_status

admin_bp = Blueprint("admin", __name__, url_prefix="/dashboard/admin")


def _compute_kpis(db) -> dict[str, int]:
    total_students = db.execute("SELECT COUNT(*) AS c FROM student_profiles").fetchone()["c"]
    total_apps = db.execute("SELECT COUNT(*) AS c FROM no_due_applications").fetchone()["c"]
    approved_apps = db.execute("SELECT COUNT(*) AS c FROM no_due_applications WHERE overall_status = 'APPROVED'").fetchone()["c"]
    pending_apps = db.execute("SELECT COUNT(*) AS c FROM no_due_applications WHERE overall_status = 'PENDING'").fetchone()["c"]
    rejected_apps = db.execute("SELECT COUNT(*) AS c FROM no_due_applications WHERE overall_status = 'REJECTED'").fetchone()["c"]
    eligible_students = db.execute(
        """SELECT COUNT(*) AS c FROM certificates c
           JOIN no_due_applications a ON a.id = c.application_id
           WHERE c.is_valid = 1 AND a.overall_status = 'APPROVED'"""
    ).fetchone()["c"]
    pending_library_students = db.execute(
        """SELECT COUNT(DISTINCT student_id) AS c FROM library_records
           WHERE returned_at IS NULL OR (fine_amount > 0 AND fine_paid = 0)"""
    ).fetchone()["c"]
    pending_office_students = db.execute(
        """SELECT COUNT(DISTINCT student_id) AS c FROM fee_records
           WHERE is_mandatory = 1 AND (status != 'PAID' OR paid_amount < total_amount)"""
    ).fetchone()["c"]

    return {
        "total_students": int(total_students),
        "total_applications": int(total_apps),
        "approved_applications": int(approved_apps),
        "pending_applications": int(pending_apps),
        "rejected_applications": int(rejected_apps),
        "eligible_hall_tickets": int(eligible_students),
        "pending_library_dues": int(pending_library_students),
        "pending_office_fees": int(pending_office_students),
    }


@admin_bp.route("/")
@role_required("ADMIN")
def dashboard():
    db = get_db()
    kpis = _compute_kpis(db)
    search = request.args.get("q", "").strip()
    status_filter = request.args.get("status", "ALL").upper()
    dept_filter = request.args.get("dept", "ALL").upper()

    sql = """
        SELECT sp.id AS student_id, sp.usn, sp.semester, sp.academic_year,
               u.name AS student_name, u.is_active, d.code AS dept_code, d.name AS dept_name,
               fu.name AS faculty_name,
               a.id AS application_id, a.overall_status, a.current_stage,
               a.faculty_status, a.library_status, a.office_status, a.submitted_at, a.completed_at,
               c.id AS certificate_id, c.certificate_number, c.is_valid
        FROM student_profiles sp
        JOIN users u ON u.id = sp.user_id
        JOIN departments d ON d.id = sp.department_id
        LEFT JOIN faculty_profiles fp ON fp.id = sp.assigned_faculty_id
        LEFT JOIN users fu ON fu.id = fp.user_id
        LEFT JOIN no_due_applications a ON a.student_id = sp.id
        LEFT JOIN certificates c ON c.application_id = a.id
        WHERE 1=1
    """
    params: list = []
    if search:
        sql += " AND (LOWER(sp.usn) LIKE LOWER(?) OR LOWER(u.name) LIKE LOWER(?))"
        params.extend([f"%{search}%", f"%{search}%"])
    if status_filter in ("PENDING", "APPROVED", "REJECTED"):
        sql += " AND a.overall_status = ?"
        params.append(status_filter)
    elif status_filter == "NOT_APPLIED":
        sql += " AND a.id IS NULL"
    if dept_filter != "ALL":
        sql += " AND d.code = ?"
        params.append(dept_filter)

    sql += " ORDER BY u.name COLLATE NOCASE ASC"
    rows = []
    for r in db.execute(sql, params).fetchall():
        item = dict(r)
        app_sub = {"overall_status": r["overall_status"]} if r["application_id"] else None
        cert_sub = {"is_valid": r["is_valid"]} if r["certificate_id"] else None
        item["hall_ticket"] = compute_hall_ticket_status(app_sub, cert_sub)
        rows.append(item)

    departments = [dict(d) for d in db.execute("SELECT * FROM departments ORDER BY code").fetchall()]
    return render_template(
        "admin/dashboard.html",
        active_tab="overview",
        kpis=kpis,
        rows=rows,
        departments=departments,
        search=search,
        status_filter=status_filter,
        dept_filter=dept_filter,
    )


@admin_bp.route("/users")
@role_required("ADMIN")
def users():
    db = get_db()
    role_filter = request.args.get("role", "ALL").upper()
    search = request.args.get("q", "").strip()

    sql = """
        SELECT u.*, d.code AS dept_code, d.id AS dept_id,
               sp.usn, sp.semester, sp.academic_year, sp.assigned_faculty_id,
               fp.faculty_id AS fac_code, fp.designation
        FROM users u
        LEFT JOIN student_profiles sp ON sp.user_id = u.id
        LEFT JOIN faculty_profiles fp ON fp.user_id = u.id
        LEFT JOIN departments d ON d.id = COALESCE(sp.department_id, fp.department_id)
        WHERE 1=1
    """
    params: list = []
    if role_filter in ("STUDENT", "FACULTY", "LIBRARY", "OFFICE", "ADMIN"):
        sql += " AND u.role = ?"
        params.append(role_filter)
    if search:
        sql += " AND (LOWER(u.login_id) LIKE LOWER(?) OR LOWER(u.name) LIKE LOWER(?) OR LOWER(u.email) LIKE LOWER(?))"
        like = f"%{search}%"
        params.extend([like, like, like])
    sql += " ORDER BY u.role ASC, u.name COLLATE NOCASE ASC"

    user_rows = [dict(r) for r in db.execute(sql, params).fetchall()]
    departments = [dict(d) for d in db.execute("SELECT * FROM departments ORDER BY code").fetchall()]
    faculty_list = [
        dict(f)
        for f in db.execute(
            """SELECT fp.id, fp.faculty_id, u.name, d.code AS dept_code
               FROM faculty_profiles fp
               JOIN users u ON u.id = fp.user_id
               JOIN departments d ON d.id = fp.department_id
               WHERE u.is_active = 1
               ORDER BY d.code, u.name"""
        ).fetchall()
    ]
    return render_template(
        "admin/users.html",
        active_tab="users",
        users=user_rows,
        departments=departments,
        faculty_list=faculty_list,
        role_filter=role_filter,
        search=search,
    )


@admin_bp.route("/users/create", methods=["POST"])
@role_required("ADMIN")
def create_user():
    db = get_db()
    role = request.form.get("role", "").upper().strip()
    login_id = request.form.get("login_id", "").strip()
    name = request.form.get("name", "").strip()
    email = request.form.get("email", "").strip()
    phone = request.form.get("phone", "").strip()
    password = request.form.get("password", "").strip()

    if role not in ("STUDENT", "FACULTY", "LIBRARY", "OFFICE", "ADMIN") or not login_id or not name or not email or not password:
        flash("Role, Login ID, Name, Email, and Password are required.", "error")
        return redirect(url_for("admin.users"))

    exists = db.execute("SELECT id FROM users WHERE LOWER(login_id) = LOWER(?)", (login_id,)).fetchone()
    if exists:
        flash(f"An account with ID '{login_id}' already exists.", "error")
        return redirect(url_for("admin.users"))

    now = utc_now_iso()
    try:
        with transaction(db):
            uid = int(
                db.execute(
                    """INSERT INTO users (login_id, password_hash, role, name, email, phone, is_active, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)""",
                    (login_id, hash_password(password), role, name, email, phone, now, now),
                ).lastrowid
            )
            if role == "STUDENT":
                dept_id = request.form.get("department_id", type=int)
                semester = request.form.get("semester", type=int) or 5
                acad_year = request.form.get("academic_year", "2025-2026").strip() or "2025-2026"
                assigned_fac_id = request.form.get("assigned_faculty_id", type=int)
                if not dept_id:
                    raise ValueError("Department is required for student accounts.")
                stu_id = int(
                    db.execute(
                        """INSERT INTO student_profiles (user_id, usn, department_id, semester, academic_year, assigned_faculty_id)
                           VALUES (?, ?, ?, ?, ?, ?)""",
                        (uid, login_id.upper(), dept_id, semester, acad_year, assigned_fac_id),
                    ).lastrowid
                )
                # Create default mandatory Tuition and Exam fee records for newly created student
                db.execute(
                    """INSERT INTO fee_records (student_id, fee_type, title, total_amount, paid_amount, is_mandatory, status, remarks, updated_at)
                       VALUES (?, 'TUITION', ?, 45000.0, 0.0, 1, 'UNPAID', 'Initial semester tuition fee', ?),
                              (?, 'EXAM', ?, 2500.0, 0.0, 1, 'UNPAID', 'Initial semester exam fee', ?)""",
                    (stu_id, f"Semester {semester} Tuition Fee", now, stu_id, f"Semester {semester} Examination Fee", now),
                )
            elif role == "FACULTY":
                dept_id = request.form.get("department_id", type=int)
                designation = request.form.get("designation", "Assistant Professor").strip() or "Assistant Professor"
                if not dept_id:
                    raise ValueError("Department is required for faculty accounts.")
                db.execute(
                    """INSERT INTO faculty_profiles (user_id, faculty_id, department_id, designation)
                       VALUES (?, ?, ?, ?)""",
                    (uid, login_id.upper(), dept_id, designation),
                )
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(url_for("admin.users"))

    flash(f"{role.title()} account '{login_id}' created successfully.", "success")
    return redirect(url_for("admin.users"))


@admin_bp.route("/users/<int:user_id>/update", methods=["POST"])
@role_required("ADMIN")
def update_user(user_id: int):
    db = get_db()
    user = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if user is None:
        flash("User not found.", "error")
        return redirect(url_for("admin.users"))

    name = request.form.get("name", user["name"]).strip()
    email = request.form.get("email", user["email"]).strip()
    phone = request.form.get("phone", user["phone"]).strip()
    new_pwd = request.form.get("password", "").strip()
    now = utc_now_iso()

    with transaction(db):
        if new_pwd:
            db.execute(
                "UPDATE users SET name = ?, email = ?, phone = ?, password_hash = ?, updated_at = ? WHERE id = ?",
                (name, email, phone, hash_password(new_pwd), now, user_id),
            )
        else:
            db.execute(
                "UPDATE users SET name = ?, email = ?, phone = ?, updated_at = ? WHERE id = ?",
                (name, email, phone, now, user_id),
            )

        if user["role"] == "STUDENT":
            dept_id = request.form.get("department_id", type=int)
            semester = request.form.get("semester", type=int)
            assigned_fac_id = request.form.get("assigned_faculty_id", type=int)
            db.execute(
                """UPDATE student_profiles
                   SET department_id = COALESCE(?, department_id),
                       semester = COALESCE(?, semester),
                       assigned_faculty_id = ?
                   WHERE user_id = ?""",
                (dept_id, semester, assigned_fac_id, user_id),
            )
        elif user["role"] == "FACULTY":
            dept_id = request.form.get("department_id", type=int)
            designation = request.form.get("designation", "").strip()
            db.execute(
                """UPDATE faculty_profiles
                   SET department_id = COALESCE(?, department_id),
                       designation = CASE WHEN ? != '' THEN ? ELSE designation END
                   WHERE user_id = ?""",
                (dept_id, designation, designation, user_id),
            )

    flash(f"Updated account '{user['login_id']}'.", "success")
    return redirect(url_for("admin.users"))


@admin_bp.route("/users/<int:user_id>/toggle", methods=["POST"])
@role_required("ADMIN")
def toggle_user(user_id: int):
    if user_id == g.user["id"]:
        flash("You cannot deactivate your own active Admin session.", "error")
        return redirect(url_for("admin.users"))

    db = get_db()
    user = db.execute("SELECT id, login_id, is_active FROM users WHERE id = ?", (user_id,)).fetchone()
    if user is None:
        flash("User not found.", "error")
        return redirect(url_for("admin.users"))

    next_state = 0 if user["is_active"] else 1
    db.execute("UPDATE users SET is_active = ?, updated_at = ? WHERE id = ?", (next_state, utc_now_iso(), user_id))
    db.commit()
    flash(f"Account '{user['login_id']}' {'activated' if next_state else 'deactivated'}.", "info")
    return redirect(url_for("admin.users"))


@admin_bp.route("/departments")
@role_required("ADMIN")
def departments():
    db = get_db()
    dept_rows = [
        dict(d)
        for d in db.execute(
            """SELECT d.*,
                      (SELECT COUNT(*) FROM student_profiles sp WHERE sp.department_id = d.id) AS student_count,
                      (SELECT COUNT(*) FROM faculty_profiles fp WHERE fp.department_id = d.id) AS faculty_count
               FROM departments d
               ORDER BY d.code"""
        ).fetchall()
    ]
    faculty_list = [
        dict(f)
        for f in db.execute(
            """SELECT fp.id, fp.faculty_id, fp.designation, fp.department_id, u.name, d.code AS dept_code
               FROM faculty_profiles fp
               JOIN users u ON u.id = fp.user_id
               JOIN departments d ON d.id = fp.department_id
               ORDER BY d.code, u.name"""
        ).fetchall()
    ]
    student_list = [
        dict(s)
        for s in db.execute(
            """SELECT sp.id, sp.usn, sp.semester, sp.assigned_faculty_id, u.name, d.code AS dept_code,
                      fu.name AS faculty_name
               FROM student_profiles sp
               JOIN users u ON u.id = sp.user_id
               JOIN departments d ON d.id = sp.department_id
               LEFT JOIN faculty_profiles fp ON fp.id = sp.assigned_faculty_id
               LEFT JOIN users fu ON fu.id = fp.user_id
               ORDER BY sp.usn"""
        ).fetchall()
    ]
    return render_template(
        "admin/departments.html",
        active_tab="departments",
        departments=dept_rows,
        faculty_list=faculty_list,
        student_list=student_list,
    )


@admin_bp.route("/departments/create", methods=["POST"])
@role_required("ADMIN")
def create_department():
    code = request.form.get("code", "").strip().upper()
    name = request.form.get("name", "").strip()
    if not code or not name:
        flash("Department code and name are required.", "error")
        return redirect(url_for("admin.departments"))

    db = get_db()
    exists = db.execute("SELECT id FROM departments WHERE code = ? OR LOWER(name) = LOWER(?)", (code, name)).fetchone()
    if exists:
        flash("Department code or name already exists.", "error")
        return redirect(url_for("admin.departments"))

    db.execute("INSERT INTO departments (code, name, created_at) VALUES (?, ?, ?)", (code, name, utc_now_iso()))
    db.commit()
    flash(f"Department {code} - {name} created.", "success")
    return redirect(url_for("admin.departments"))


@admin_bp.route("/departments/assign-student", methods=["POST"])
@role_required("ADMIN")
def assign_student_faculty():
    student_id = request.form.get("student_id", type=int)
    faculty_id = request.form.get("faculty_id", type=int)
    if not student_id or not faculty_id:
        flash("Both student and faculty must be selected.", "error")
        return redirect(url_for("admin.departments"))

    db = get_db()
    db.execute("UPDATE student_profiles SET assigned_faculty_id = ? WHERE id = ?", (faculty_id, student_id))
    db.commit()
    flash("Faculty mentor assigned successfully.", "success")
    return redirect(url_for("admin.departments"))


@admin_bp.route("/reports")
@role_required("ADMIN")
def reports():
    db = get_db()
    kpis = _compute_kpis(db)
    elig_filter = request.args.get("elig", "ALL").upper()

    all_students = []
    for r in db.execute(
        """SELECT sp.id AS student_id, sp.usn, sp.semester, u.name AS student_name, d.code AS dept_code,
                  a.id AS application_id, a.overall_status, a.faculty_status, a.library_status, a.office_status,
                  c.certificate_number, c.is_valid
           FROM student_profiles sp
           JOIN users u ON u.id = sp.user_id
           JOIN departments d ON d.id = sp.department_id
           LEFT JOIN no_due_applications a ON a.student_id = sp.id
           LEFT JOIN certificates c ON c.application_id = a.id
           ORDER BY sp.usn"""
    ).fetchall():
        item = dict(r)
        app_sub = {"overall_status": r["overall_status"]} if r["application_id"] else None
        cert_sub = {"is_valid": r["is_valid"]} if r["certificate_number"] else None
        item["hall_ticket"] = compute_hall_ticket_status(app_sub, cert_sub)
        if elig_filter == "ELIGIBLE" and item["hall_ticket"]["eligible"] != "true":
            continue
        if elig_filter == "NOT_ELIGIBLE" and item["hall_ticket"]["eligible"] == "true":
            continue
        all_students.append(item)

    pending_library = [
        dict(r)
        for r in db.execute(
            """SELECT lr.*, sp.usn, u.name AS student_name
               FROM library_records lr
               JOIN student_profiles sp ON sp.id = lr.student_id
               JOIN users u ON u.id = sp.user_id
               WHERE lr.returned_at IS NULL OR (lr.fine_amount > 0 AND lr.fine_paid = 0)
               ORDER BY sp.usn"""
        ).fetchall()
    ]

    pending_office = [
        dict(r)
        for r in db.execute(
            """SELECT fr.*, sp.usn, u.name AS student_name
               FROM fee_records fr
               JOIN student_profiles sp ON sp.id = fr.student_id
               JOIN users u ON u.id = sp.user_id
               WHERE fr.is_mandatory = 1 AND (fr.status != 'PAID' OR fr.paid_amount < fr.total_amount)
               ORDER BY sp.usn"""
        ).fetchall()
    ]

    audit_logs = [
        dict(r)
        for r in db.execute(
            """SELECT h.*, sp.usn, su.name AS student_name, au.name AS actor_name, au.role AS actor_role
               FROM approval_history h
               JOIN no_due_applications a ON a.id = h.application_id
               JOIN student_profiles sp ON sp.id = a.student_id
               JOIN users su ON su.id = sp.user_id
               JOIN users au ON au.id = h.actor_user_id
               ORDER BY h.id DESC
               LIMIT 50"""
        ).fetchall()
    ]

    return render_template(
        "admin/reports.html",
        active_tab="reports",
        kpis=kpis,
        elig_filter=elig_filter,
        students=all_students,
        pending_library=pending_library,
        pending_office=pending_office,
        audit_logs=audit_logs,
    )


@admin_bp.route("/reports/export")
@role_required("ADMIN")
def export_report():
    report_type = request.args.get("type", "eligibility").lower()
    db = get_db()
    output = io.StringIO()
    writer = csv.writer(output)

    if report_type == "library":
        writer.writerow(["USN", "Student Name", "Book Title", "Book Code", "Due Date", "Status", "Fine Amount", "Fine Paid"])
        rows = db.execute(
            """SELECT sp.usn, u.name, lr.book_title, lr.book_code, lr.due_date, lr.status, lr.fine_amount, lr.fine_paid
               FROM library_records lr
               JOIN student_profiles sp ON sp.id = lr.student_id
               JOIN users u ON u.id = sp.user_id
               WHERE lr.returned_at IS NULL OR (lr.fine_amount > 0 AND lr.fine_paid = 0)"""
        ).fetchall()
        for r in rows:
            writer.writerow([r["usn"], r["name"], r["book_title"], r["book_code"], r["due_date"], r["status"], r["fine_amount"], "Yes" if r["fine_paid"] else "No"])
        filename = "pending_library_dues_report.csv"
    elif report_type == "office":
        writer.writerow(["USN", "Student Name", "Fee Type", "Title", "Total Amount", "Paid Amount", "Status"])
        rows = db.execute(
            """SELECT sp.usn, u.name, fr.fee_type, fr.title, fr.total_amount, fr.paid_amount, fr.status
               FROM fee_records fr
               JOIN student_profiles sp ON sp.id = fr.student_id
               JOIN users u ON u.id = sp.user_id
               WHERE fr.is_mandatory = 1 AND (fr.status != 'PAID' OR fr.paid_amount < fr.total_amount)"""
        ).fetchall()
        for r in rows:
            writer.writerow([r["usn"], r["name"], r["fee_type"], r["title"], r["total_amount"], r["paid_amount"], r["status"]])
        filename = "pending_office_fees_report.csv"
    else:
        writer.writerow(["USN", "Student Name", "Department", "Semester", "Faculty", "Library", "Office", "Overall", "Certificate ID", "Hall Ticket Status"])
        rows = db.execute(
            """SELECT sp.usn, u.name, d.code AS dept_code, sp.semester,
                      a.id AS app_id, a.faculty_status, a.library_status, a.office_status, a.overall_status,
                      c.certificate_number, c.is_valid
               FROM student_profiles sp
               JOIN users u ON u.id = sp.user_id
               JOIN departments d ON d.id = sp.department_id
               LEFT JOIN no_due_applications a ON a.student_id = sp.id
               LEFT JOIN certificates c ON c.application_id = a.id
               ORDER BY sp.usn"""
        ).fetchall()
        for r in rows:
            app_sub = {"overall_status": r["overall_status"]} if r["app_id"] else None
            cert_sub = {"is_valid": r["is_valid"]} if r["certificate_number"] else None
            ht = compute_hall_ticket_status(app_sub, cert_sub)
            writer.writerow([
                r["usn"],
                r["name"],
                r["dept_code"],
                r["semester"],
                r["faculty_status"] or "NOT_APPLIED",
                r["library_status"] or "NOT_APPLIED",
                r["office_status"] or "NOT_APPLIED",
                r["overall_status"] or "NOT_APPLIED",
                r["certificate_number"] or "-",
                ht["status"],
            ])
        filename = "hall_ticket_eligibility_report.csv"

    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )
