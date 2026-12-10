"""Core No Due workflow engine, clearance guards, eligibility rules, and notifications."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any

from app.certificate_tokens import _student_verification_token
from app.db import get_db, transaction, utc_now_iso
from app.subjects import SUBJECT_FACULTY_ALLOCATIONS

DAILY_LIBRARY_FINE = 5.0


class WorkflowError(Exception):
    """Domain validation error raised when a workflow rule or guard is violated."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def create_notification(
    db: sqlite3.Connection,
    user_id: int,
    title: str,
    message: str,
    category: str,
    created_at: str | None = None,
) -> None:
    """Insert a notification for a specific user."""
    ts = created_at or utc_now_iso()
    db.execute(
        "INSERT INTO notifications (user_id, title, message, category, is_read, created_at) VALUES (?, ?, ?, ?, 0, ?)",
        (user_id, title, message, category, ts),
    )


def notify_role(
    db: sqlite3.Connection,
    role: str,
    title: str,
    message: str,
    category: str,
    created_at: str | None = None,
) -> None:
    """Broadcast a notification to all active users holding `role`."""
    rows = db.execute("SELECT id FROM users WHERE role = ? AND is_active = 1", (role,)).fetchall()
    for row in rows:
        create_notification(db, int(row["id"]), title, message, category, created_at)


def _assigned_faculty_user_ids(db: sqlite3.Connection, student_id: int) -> list[int]:
    rows = db.execute(
        """SELECT DISTINCT fp.user_id
           FROM student_faculty_assignments sfa
           JOIN faculty_profiles fp ON fp.id = sfa.faculty_profile_id
           JOIN users u ON u.id = fp.user_id
           WHERE sfa.student_id = ? AND u.is_active = 1
           ORDER BY u.name COLLATE NOCASE""",
        (student_id,),
    ).fetchall()
    return [int(row["user_id"]) for row in rows]


def _create_application_subject_reviews(
    db: sqlite3.Connection,
    application_id: int,
    student_id: int,
    created_at: str,
) -> None:
    rows = db.execute(
        """SELECT fp.id, u.name
           FROM student_faculty_assignments sfa
           JOIN faculty_profiles fp ON fp.id = sfa.faculty_profile_id
           JOIN users u ON u.id = fp.user_id
           WHERE sfa.student_id = ? AND u.is_active = 1""",
        (student_id,),
    ).fetchall()
    profiles_by_name: dict[str, list[int]] = {}
    for row in rows:
        profiles_by_name.setdefault(row["name"], []).append(int(row["id"]))

    for subject_code, subject_name, faculty_names in SUBJECT_FACULTY_ALLOCATIONS:
        for faculty_name in faculty_names.split(" & "):
            faculty_profile_ids = profiles_by_name.get(faculty_name, [])
            if len(faculty_profile_ids) != 1:
                raise WorkflowError(
                    f"Cannot route {subject_name}: exactly one active assigned profile is required for {faculty_name}.",
                    400,
                )
            db.execute(
                """INSERT INTO application_subject_reviews
                   (application_id, subject_code, subject_name, faculty_profile_id, created_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (application_id, subject_code, subject_name, faculty_profile_ids[0], created_at),
            )


def compute_hall_ticket_status(application: dict[str, Any] | sqlite3.Row | None, certificate: dict[str, Any] | sqlite3.Row | None) -> dict[str, str]:
    """Compute authoritative Hall Ticket eligibility banner and badge variant."""
    if application and certificate and application["overall_status"] == "APPROVED" and certificate["is_valid"]:
        return {
            "status": "ELIGIBLE FOR HALL TICKET",
            "variant": "approved",
            "eligible": "true",
            "reason": "All departmental, library, and office dues are cleared and Digital No Due Certificate is issued.",
        }
    if application and application["overall_status"] == "REJECTED":
        return {
            "status": "NOT ELIGIBLE – DUES NOT CLEARED",
            "variant": "rejected",
            "eligible": "false",
            "reason": "One or more departments rejected your No Due application. Clear dues and resubmit.",
        }
    return {
        "status": "NOT ELIGIBLE – APPROVAL PENDING",
        "variant": "pending",
        "eligible": "false",
        "reason": "No Due Certificate approval from Faculty, Library, and Office is required before Hall Ticket issuance.",
    }


def get_student_clearance_blockers(db: sqlite3.Connection, student_id: int) -> dict[str, Any]:
    """Inspect departmental, library, and office dues blocking clearance for a student."""
    dept_pending = db.execute(
        "SELECT * FROM departmental_dues WHERE student_id = ? AND is_cleared = 0",
        (student_id,),
    ).fetchall()

    lib_unreturned = db.execute(
        "SELECT * FROM library_records WHERE student_id = ? AND returned_at IS NULL",
        (student_id,),
    ).fetchall()

    lib_unpaid_fines = db.execute(
        "SELECT * FROM library_records WHERE student_id = ? AND fine_amount > 0 AND fine_paid = 0",
        (student_id,),
    ).fetchall()

    fee_unpaid = db.execute(
        """SELECT * FROM fee_records
           WHERE student_id = ? AND is_mandatory = 1
             AND (status != 'PAID' OR paid_amount < total_amount)""",
        (student_id,),
    ).fetchall()

    total_library_fine = sum(float(r["fine_amount"]) for r in lib_unpaid_fines)
    total_fee_outstanding = sum(max(0.0, float(r["total_amount"]) - float(r["paid_amount"])) for r in fee_unpaid)

    return {
        "departmental_pending": [dict(r) for r in dept_pending],
        "library_unreturned": [dict(r) for r in lib_unreturned],
        "library_unpaid_fines": [dict(r) for r in lib_unpaid_fines],
        "library_total_fine": round(total_library_fine, 2),
        "library_clear": len(lib_unreturned) == 0 and len(lib_unpaid_fines) == 0,
        "fee_unpaid": [dict(r) for r in fee_unpaid],
        "fee_total_outstanding": round(total_fee_outstanding, 2),
        "office_clear": len(fee_unpaid) == 0,
        "faculty_clear": len(dept_pending) == 0,
    }


def calculate_overdue_fine(due_date_str: str, return_date_str: str | None = None, daily_rate: float = DAILY_LIBRARY_FINE) -> float:
    """Calculate overdue fine from YYYY-MM-DD due date up to return date (or today)."""
    due = datetime.strptime(due_date_str[:10], "%Y-%m-%d").date()
    ref = (
        datetime.strptime(return_date_str[:10], "%Y-%m-%d").date()
        if return_date_str
        else datetime.now(timezone.utc).date()
    )
    overdue_days = (ref - due).days
    return round(max(0, overdue_days) * daily_rate, 2)


def submit_application(student_user_id: int) -> int:
    """Submit a new No Due application for the logged-in student."""
    db = get_db()
    student = db.execute(
        """SELECT sp.*, u.name AS student_name
           FROM student_profiles sp
           JOIN users u ON u.id = sp.user_id
           WHERE sp.user_id = ?""",
        (student_user_id,),
    ).fetchone()
    if student is None:
        raise WorkflowError("Student profile not found.", 404)

    existing = db.execute(
        "SELECT id FROM no_due_applications WHERE student_id = ?",
        (student["id"],),
    ).fetchone()
    if existing is not None:
        raise WorkflowError("You have already submitted a No Due application.", 400)

    faculty_user_ids = _assigned_faculty_user_ids(db, int(student["id"]))
    if not faculty_user_ids:
        raise WorkflowError("No active faculty are assigned to review your request. Contact Admin.", 400)

    now = utc_now_iso()
    with transaction(db):
        cur = db.execute(
            """INSERT INTO no_due_applications
               (student_id, academic_year, semester, overall_status, current_stage,
                faculty_status, library_status, office_status, submitted_at, updated_at)
               VALUES (?, ?, ?, 'PENDING', 'FACULTY', 'PENDING', 'PENDING', 'PENDING', ?, ?)""",
            (student["id"], student["academic_year"], student["semester"], now, now),
        )
        app_id = int(cur.lastrowid)
        _create_application_subject_reviews(db, app_id, int(student["id"]), now)
        db.execute(
            """INSERT INTO approval_history (application_id, stage, action, actor_user_id, remarks, created_at)
               VALUES (?, 'STUDENT', 'SUBMITTED', ?, 'Student submitted No Due Certificate request.', ?)""",
            (app_id, student_user_id, now),
        )
        create_notification(
            db,
            student_user_id,
            "No Due Request Submitted",
            f"Your No Due application for Semester {student['semester']} ({student['academic_year']}) has been sent to all assigned faculty.",
            "SUBMISSION",
            now,
        )
        for faculty_user_id in faculty_user_ids:
            create_notification(
                db,
                faculty_user_id,
                "New No Due Request",
                f"{student['student_name']} ({student['usn']}) submitted a No Due Certificate request for faculty review.",
                "SUBMISSION",
                now,
            )
    return app_id


def resubmit_application(student_user_id: int) -> int:
    """Resubmit a previously rejected No Due application after dues are addressed."""
    db = get_db()
    student = db.execute(
        """SELECT sp.*, u.name AS student_name
           FROM student_profiles sp
           JOIN users u ON u.id = sp.user_id
           WHERE sp.user_id = ?""",
        (student_user_id,),
    ).fetchone()
    if student is None:
        raise WorkflowError("Student profile not found.", 404)

    app_row = db.execute(
        "SELECT * FROM no_due_applications WHERE student_id = ?",
        (student["id"],),
    ).fetchone()
    if app_row is None:
        raise WorkflowError("No existing application found to resubmit.", 404)
    if app_row["overall_status"] != "REJECTED":
        raise WorkflowError("Only rejected applications can be resubmitted.", 400)

    faculty_status = "PENDING" if app_row["faculty_status"] == "REJECTED" else app_row["faculty_status"]
    library_status = "PENDING" if app_row["library_status"] == "REJECTED" else app_row["library_status"]
    office_status = "PENDING" if app_row["office_status"] == "REJECTED" else app_row["office_status"]

    if faculty_status != "APPROVED":
        next_stage = "FACULTY"
    elif library_status != "APPROVED":
        next_stage = "LIBRARY"
    else:
        next_stage = "OFFICE"

    faculty_user_ids = (
        _assigned_faculty_user_ids(db, int(student["id"]))
        if next_stage == "FACULTY"
        else []
    )
    if next_stage == "FACULTY" and not faculty_user_ids:
        raise WorkflowError("No active faculty are assigned to review your request. Contact Admin.", 400)

    now = utc_now_iso()
    with transaction(db):
        db.execute(
            """UPDATE no_due_applications
               SET overall_status = 'PENDING',
                   current_stage = ?,
                   faculty_status = ?,
                   library_status = ?,
                   office_status = ?,
                   resubmitted_at = ?,
                   updated_at = ?
               WHERE id = ?""",
            (next_stage, faculty_status, library_status, office_status, now, now, app_row["id"]),
        )
        if next_stage == "FACULTY":
            db.execute(
                """UPDATE application_subject_reviews
                   SET status = 'PENDING', remarks = '', reviewed_by_user_id = NULL, reviewed_at = NULL
                   WHERE application_id = ? AND status = 'REJECTED'""",
                (app_row["id"],),
            )
        db.execute(
            """INSERT INTO approval_history (application_id, stage, action, actor_user_id, remarks, created_at)
               VALUES (?, 'STUDENT', 'RESUBMITTED', ?, ?, ?)""",
            (app_row["id"], student_user_id, f"Application resubmitted to {next_stage} stage.", now),
        )
        create_notification(
            db,
            student_user_id,
            "No Due Request Resubmitted",
            f"Your application has been resubmitted and routed to the {next_stage.title()} stage.",
            "SUBMISSION",
            now,
        )
        if next_stage == "FACULTY":
            for faculty_user_id in faculty_user_ids:
                create_notification(
                    db,
                    faculty_user_id,
                    "Resubmitted No Due Request",
                    f"{student['student_name']} ({student['usn']}) resubmitted their No Due application for faculty review.",
                    "FACULTY",
                    now,
                )
        elif next_stage == "LIBRARY":
            notify_role(
                db,
                "LIBRARY",
                "Resubmitted Library Clearance Request",
                f"{student['student_name']} ({student['usn']}) resubmitted for Library clearance.",
                "LIBRARY",
                now,
            )
        elif next_stage == "OFFICE":
            notify_role(
                db,
                "OFFICE",
                "Resubmitted Office Clearance Request",
                f"{student['student_name']} ({student['usn']}) resubmitted for Office fee clearance.",
                "OFFICE",
                now,
            )
    return int(app_row["id"])


def _process_subject_review_decision(
    application_id: int,
    subject_review_id: int,
    actor_user: dict[str, Any],
    decision: str,
    remarks: str,
) -> dict[str, Any]:
    decision = decision.upper().strip()
    remarks = remarks.strip()
    if decision not in ("APPROVED", "REJECTED"):
        raise WorkflowError("Invalid decision. Must be APPROVED or REJECTED.", 400)
    if decision == "REJECTED" and not remarks:
        raise WorkflowError("Remarks are mandatory when rejecting a subject.", 400)
    if actor_user["role"] != "FACULTY":
        raise WorkflowError("Only faculty can approve subject reviews.", 403)

    db = get_db()
    now = utc_now_iso()
    with transaction(db):
        app_row = db.execute(
            """SELECT a.*, sp.usn, sp.user_id AS student_user_id, u.name AS student_name
               FROM no_due_applications a
               JOIN student_profiles sp ON sp.id = a.student_id
               JOIN users u ON u.id = sp.user_id
               WHERE a.id = ?""",
            (application_id,),
        ).fetchone()
        if app_row is None:
            raise WorkflowError("No Due application not found.", 404)
        if app_row["overall_status"] == "APPROVED" or app_row["current_stage"] == "COMPLETED":
            raise WorkflowError("This application is already completed and certified.", 400)
        if app_row["overall_status"] == "REJECTED":
            raise WorkflowError("This application is currently rejected. Student must resubmit before review.", 400)
        if app_row["current_stage"] != "FACULTY":
            raise WorkflowError("Application is not currently at the Faculty verification stage.", 400)

        review = db.execute(
            """SELECT sr.*
               FROM application_subject_reviews sr
               JOIN faculty_profiles fp ON fp.id = sr.faculty_profile_id
               WHERE sr.id = ? AND sr.application_id = ? AND fp.user_id = ?""",
            (subject_review_id, application_id, actor_user["id"]),
        ).fetchone()
        if review is None:
            raise WorkflowError("Forbidden: this subject is not assigned to your faculty account.", 403)
        if review["status"] != "PENDING":
            raise WorkflowError("This subject has already been reviewed.", 400)

        if decision == "APPROVED":
            work_completion = db.execute(
                """SELECT assignment_completed, attendance_completed,
                          faculty_feedback_completed, ia_marks_completed
                   FROM faculty_work_completions
                   WHERE student_id = ? AND faculty_profile_id = ?""",
                (app_row["student_id"], review["faculty_profile_id"]),
            ).fetchone()
            if work_completion is None or not all(
                work_completion[field]
                for field in (
                    "assignment_completed",
                    "attendance_completed",
                    "faculty_feedback_completed",
                    "ia_marks_completed",
                )
            ):
                raise WorkflowError(
                    "Complete Assignment, Attendance, Faculty Feedback, and IA Marks before approving.",
                    400,
                )

        review_remarks = remarks or "Subject requirements verified."
        db.execute(
            """UPDATE application_subject_reviews
               SET status = ?, remarks = ?, reviewed_by_user_id = ?, reviewed_at = ?
               WHERE id = ?""",
            (decision, review_remarks, actor_user["id"], now, subject_review_id),
        )
        history_remarks = f"{review['subject_code']} - {review['subject_name']}: {review_remarks}"
        db.execute(
            """INSERT INTO approval_history (application_id, stage, action, actor_user_id, remarks, created_at)
               VALUES (?, 'FACULTY', ?, ?, ?, ?)""",
            (application_id, decision, actor_user["id"], history_remarks, now),
        )

        student_user_id = int(app_row["student_user_id"])
        if decision == "REJECTED":
            db.execute(
                """UPDATE no_due_applications
                   SET overall_status = 'REJECTED', faculty_status = 'REJECTED',
                       current_stage = 'FACULTY', updated_at = ?
                   WHERE id = ?""",
                (now, application_id),
            )
            create_notification(
                db,
                student_user_id,
                "Subject Approval Rejected",
                f"{review['subject_name']} was rejected by {actor_user['name']}. Remarks: {review_remarks}",
                "FACULTY",
                now,
            )
            create_notification(
                db,
                student_user_id,
                "Hall Ticket Eligibility Updated",
                "Status updated: NOT ELIGIBLE - SUBJECT APPROVALS PENDING.",
                "HALL_TICKET",
                now,
            )
            return {
                "application_id": application_id,
                "decision": decision,
                "subject_review_id": subject_review_id,
                "faculty_status": "REJECTED",
                "current_stage": "FACULTY",
                "remaining_subject_reviews": None,
                "certificate_number": None,
            }

        remaining = int(
            db.execute(
                """SELECT COUNT(*) FROM application_subject_reviews
                   WHERE application_id = ? AND status != 'APPROVED'""",
                (application_id,),
            ).fetchone()[0]
        )
        if remaining == 0:
            db.execute(
                """UPDATE no_due_applications
                   SET faculty_status = 'APPROVED', current_stage = 'LIBRARY', updated_at = ?
                   WHERE id = ?""",
                (now, application_id),
            )
            create_notification(
                db,
                student_user_id,
                "All Subject Approvals Complete",
                "Every assigned faculty member has approved their subject. Your request is now with the Library.",
                "FACULTY",
                now,
            )
            notify_role(
                db,
                "LIBRARY",
                "New Library Clearance Request",
                f"{app_row['student_name']} ({app_row['usn']}) completed all subject approvals and awaits Library clearance.",
                "LIBRARY",
                now,
            )
            current_stage = "LIBRARY"
            faculty_status = "APPROVED"
        else:
            create_notification(
                db,
                student_user_id,
                "Subject Approval Complete",
                f"{review['subject_name']} was approved by {actor_user['name']}. {remaining} subject approval(s) remain.",
                "FACULTY",
                now,
            )
            current_stage = "FACULTY"
            faculty_status = "PENDING"

    return {
        "application_id": application_id,
        "decision": decision,
        "subject_review_id": subject_review_id,
        "faculty_status": faculty_status,
        "current_stage": current_stage,
        "remaining_subject_reviews": remaining,
        "certificate_number": None,
    }


def process_department_decision(
    application_id: int,
    actor_user: dict[str, Any],
    decision: str,
    remarks: str = "",
    stage: str | None = None,
    subject_review_id: int | None = None,
) -> dict[str, Any]:
    """Approve or reject a No Due application stage with strict role, sequence, and clearance guards."""
    decision = decision.upper().strip()
    remarks = remarks.strip()
    if decision not in ("APPROVED", "REJECTED"):
        raise WorkflowError("Invalid decision. Must be APPROVED or REJECTED.", 400)
    if decision == "REJECTED" and not remarks:
        raise WorkflowError("Remarks are mandatory when rejecting a No Due application.", 400)

    actor_role = actor_user["role"]
    if actor_role not in ("FACULTY", "LIBRARY", "OFFICE"):
        raise WorkflowError("Only authorized department staff or faculty can process approvals.", 403)

    # Faculty portal integrates Faculty, Library, and Office clearances
    target_stage = (stage or actor_role).upper().strip()
    if target_stage not in ("FACULTY", "LIBRARY", "OFFICE"):
        raise WorkflowError("Invalid clearance stage specified.", 400)
    if actor_role != "FACULTY" and target_stage != actor_role:
        raise WorkflowError("Forbidden: insufficient role permissions for this stage.", 403)
    if target_stage == "FACULTY":
        if subject_review_id is None:
            raise WorkflowError("Choose one of your assigned subject approvals.", 400)
        return _process_subject_review_decision(
            application_id,
            subject_review_id,
            actor_user,
            decision,
            remarks,
        )

    db = get_db()
    app_row = db.execute(
        """SELECT a.*, sp.usn, sp.user_id AS student_user_id,
                  sp.department_id, u.name AS student_name, d.code AS dept_code
           FROM no_due_applications a
           JOIN student_profiles sp ON sp.id = a.student_id
           JOIN users u ON u.id = sp.user_id
           JOIN departments d ON d.id = sp.department_id
           WHERE a.id = ?""",
        (application_id,),
    ).fetchone()
    if app_row is None:
        raise WorkflowError("No Due application not found.", 404)

    if app_row["overall_status"] == "APPROVED" or app_row["current_stage"] == "COMPLETED":
        raise WorkflowError("This application is already completed and certified.", 400)
    if app_row["overall_status"] == "REJECTED":
        raise WorkflowError("This application is currently rejected. Student must resubmit before review.", 400)

    # Enforce strict sequential stage & authority rules
    if target_stage == "FACULTY":
        assignment = db.execute(
            """SELECT 1
               FROM student_faculty_assignments sfa
               JOIN faculty_profiles fp ON fp.id = sfa.faculty_profile_id
               WHERE fp.user_id = ? AND sfa.student_id = ?""",
            (actor_user["id"], app_row["student_id"]),
        ).fetchone()
        if assignment is None:
            raise WorkflowError("Forbidden: you are not assigned to review this student.", 403)
        if app_row["current_stage"] != "FACULTY":
            raise WorkflowError("Application is not currently at the Faculty verification stage.", 400)
    elif target_stage == "LIBRARY":
        if app_row["faculty_status"] != "APPROVED" or app_row["current_stage"] != "LIBRARY":
            raise WorkflowError("Library review is available only after Faculty approval.", 400)
    elif target_stage == "OFFICE":
        if app_row["faculty_status"] != "APPROVED" or app_row["library_status"] != "APPROVED" or app_row["current_stage"] != "OFFICE":
            raise WorkflowError("Office review is available only after Faculty and Library approvals.", 400)

    blockers = get_student_clearance_blockers(db, int(app_row["student_id"]))

    # Strict clearance guards on APPROVED
    if decision == "APPROVED":
        if target_stage == "LIBRARY" and not blockers["library_clear"]:
            raise WorkflowError(
                "Cannot approve Library clearance: student has unreturned books or unpaid library fines.",
                400,
            )
        if target_stage == "OFFICE" and not blockers["office_clear"]:
            raise WorkflowError(
                "Cannot approve Office clearance: student has unpaid mandatory college/exam fees.",
                400,
            )

    now = utc_now_iso()
    certificate_number: str | None = None

    with transaction(db):
        # Re-read inside transaction to prevent concurrent races
        locked_app = db.execute("SELECT * FROM no_due_applications WHERE id = ?", (application_id,)).fetchone()
        if locked_app["current_stage"] != target_stage:
            raise WorkflowError("Application stage changed concurrently. Please refresh.", 409)

        faculty_status = locked_app["faculty_status"]
        library_status = locked_app["library_status"]
        office_status = locked_app["office_status"]
        overall_status = locked_app["overall_status"]
        current_stage = locked_app["current_stage"]
        completed_at = locked_app["completed_at"]

        if decision == "REJECTED":
            overall_status = "REJECTED"
            if target_stage == "FACULTY":
                faculty_status = "REJECTED"
            elif target_stage == "LIBRARY":
                library_status = "REJECTED"
            elif target_stage == "OFFICE":
                office_status = "REJECTED"
        else:
            if target_stage == "FACULTY":
                faculty_status = "APPROVED"
                current_stage = "LIBRARY"
            elif target_stage == "LIBRARY":
                library_status = "APPROVED"
                current_stage = "OFFICE"
            elif target_stage == "OFFICE":
                office_status = "APPROVED"

        db.execute(
            """UPDATE no_due_applications
               SET overall_status = ?, current_stage = ?,
                   faculty_status = ?, library_status = ?, office_status = ?,
                   completed_at = ?, updated_at = ?
               WHERE id = ?""",
            (overall_status, current_stage, faculty_status, library_status, office_status, completed_at, now, application_id),
        )

        db.execute(
            """INSERT INTO approval_history (application_id, stage, action, actor_user_id, remarks, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                application_id,
                target_stage,
                decision,
                actor_user["id"],
                remarks or f"{target_stage.title()} clearance approved.",
                now,
            ),
        )

        student_uid = int(app_row["student_user_id"])
        if decision == "REJECTED":
            cat = target_stage
            title_map = {
                "FACULTY": "Faculty Rejected No Due Request",
                "LIBRARY": "Library Clearance Rejected – Pending Dues",
                "OFFICE": "Office Clearance Rejected – Pending Fees",
            }
            create_notification(
                db,
                student_uid,
                title_map[target_stage],
                f"Rejected by {actor_user['name']}. Remarks: {remarks}",
                cat,
                now,
            )
            create_notification(
                db,
                student_uid,
                "Hall Ticket Eligibility Updated",
                "Status updated: NOT ELIGIBLE – DUES NOT CLEARED.",
                "HALL_TICKET",
                now,
            )
        else:
            if target_stage == "FACULTY":
                create_notification(
                    db,
                    student_uid,
                    "Faculty Approved No Due Request",
                    f"Approved by {actor_user['name']}. Forwarded to Library Clearance.",
                    "FACULTY",
                    now,
                )
                notify_role(
                    db,
                    "LIBRARY",
                    "New Library Clearance Request",
                    f"{app_row['student_name']} ({app_row['usn']}) passed Faculty review and awaits Library clearance.",
                    "LIBRARY",
                    now,
                )
            elif target_stage == "LIBRARY":
                create_notification(
                    db,
                    student_uid,
                    "Library Clearance Approved",
                    f"Library clearance approved by {actor_user['name']}. Forwarded to Office/Accounts Clearance.",
                    "LIBRARY",
                    now,
                )
                notify_role(
                    db,
                    "OFFICE",
                    "New Office Clearance Request",
                    f"{app_row['student_name']} ({app_row['usn']}) passed Library review and awaits Office fee clearance.",
                    "OFFICE",
                    now,
                )
            elif target_stage == "OFFICE":
                create_notification(
                    db,
                    student_uid,
                    "Office Fee Clearance Approved",
                    f"All institutional fees verified and cleared by {actor_user['name']}.",
                    "OFFICE",
                    now,
                )

        # Automatic final completion check: ONLY when all three departments are APPROVED
        if faculty_status == "APPROVED" and library_status == "APPROVED" and office_status == "APPROVED":
            year_part = datetime.now(timezone.utc).strftime("%Y")
            seq = int(app_row["id"])
            certificate_number = f"NDC-{year_part}-{app_row['dept_code']}-{seq:05d}"
            token = _student_verification_token(
                app_row["student_name"],
                app_row["usn"],
                year_part,
                app_row["id"],
            )

            db.execute(
                """UPDATE no_due_applications
                   SET overall_status = 'APPROVED', current_stage = 'COMPLETED', completed_at = ?, updated_at = ?
                   WHERE id = ?""",
                (now, now, application_id),
            )
            db.execute(
                """INSERT INTO certificates (certificate_number, application_id, student_id, verification_token, issued_at, is_valid)
                   VALUES (?, ?, ?, ?, ?, 1)""",
                (certificate_number, application_id, app_row["student_id"], token, now),
            )
            db.execute(
                """INSERT INTO approval_history (application_id, stage, action, actor_user_id, remarks, created_at)
                   VALUES (?, 'SYSTEM', 'CERTIFICATE_GENERATED', ?, ?, ?)""",
                (
                    application_id,
                    actor_user["id"],
                    f"Digital No Due Certificate {certificate_number} automatically issued.",
                    now,
                ),
            )
            create_notification(
                db,
                student_uid,
                "Final No Due Certificate Generated",
                f"Congratulations! Your Digital No Due Certificate ({certificate_number}) has been issued and is ready for PDF download.",
                "CERTIFICATE",
                now,
            )
            create_notification(
                db,
                student_uid,
                "Hall Ticket Eligibility Updated",
                "Status updated: ELIGIBLE FOR HALL TICKET.",
                "HALL_TICKET",
                now,
            )

    return {
        "application_id": application_id,
        "decision": decision,
        "certificate_number": certificate_number,
    }
