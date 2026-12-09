"""Database seed script with realistic college demo accounts and workflows."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.auth import hash_password
from app.certificate_tokens import _student_verification_token
from app.db import get_db, transaction, utc_now_iso
from app.encryption import encrypt_field

FACULTY_SPECS = (
    ("FAC-CSE-01", "Faculty@123", "Mrs. Vyshnavi V J", None, None, "CSE", "Faculty"),
    ("FAC-CSE-02", "Faculty@123", "Mrs. Sushmitha Suresh", None, None, "CSE", "Faculty"),
    ("FAC-CSE-03", "Faculty@123", "Mrs. Mamatha R", None, None, "CSE", "Faculty"),
    ("FAC-CSE-04", "Faculty@123", "Mrs. Archana N", None, None, "CSE", "Faculty"),
    ("FAC-CSE-05", "Faculty@123", "Mrs. Dakshayini G R", None, None, "CSE", "Faculty"),
    ("FAC-CSE-06", "Faculty@123", "Mrs. Nita Meshram", None, None, "CSE", "Faculty"),
    ("FAC-CSE-07", "Faculty@123", "Mrs. Meena G", None, None, "CSE", "Faculty"),
    ("FAC-CSE-08", "Faculty@123", "Ms. S Yasaswini", None, None, "CSE", "Faculty"),
    ("FAC-CSE-09", "Faculty@123", "Mrs. Bindu K P", None, None, "CSE", "Faculty"),
    ("FAC-CSE-10", "Faculty@123", "Mrs. Kavitha K S", None, None, "CSE", "Faculty"),
    ("FAC-CSE-11", "Faculty@123", "Mr. Hanumanth Reddy (Pygenicare)", None, None, "CSE", "Faculty"),
)

LEGACY_FACULTY_IDS = (
    "FAC-CSE-01",
    "FAC-CSE-02",
    "FAC-CSE-03",
    "FAC-CSE-04",
    "FAC-ECE-01",
    "FAC-ECE-02",
)


def _days_ago(days: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")


def _days_ahead(days: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%d")


def _sync_faculty_accounts(db, now: str) -> None:
    department = db.execute("SELECT id FROM departments WHERE code = 'CSE'").fetchone()
    if department is None:
        department_id = int(
            db.execute(
                "INSERT INTO departments (code, name, created_at) VALUES ('CSE', 'Computer Science & Engineering', ?)",
                (now,),
            ).lastrowid
        )
    else:
        department_id = int(department["id"])

    desired_names = {spec[0]: spec[2] for spec in FACULTY_SPECS}
    for login_id in LEGACY_FACULTY_IDS:
        user = db.execute(
            "SELECT id, name FROM users WHERE login_id = ? AND role = 'FACULTY'",
            (login_id,),
        ).fetchone()
        if user is None or user["name"] == desired_names.get(login_id):
            continue

        archived_id = f"ARCHIVED-{login_id}"
        profile = db.execute(
            "SELECT id FROM faculty_profiles WHERE user_id = ?",
            (user["id"],),
        ).fetchone()
        if profile is not None:
            db.execute(
                "DELETE FROM student_faculty_assignments WHERE faculty_profile_id = ?",
                (profile["id"],),
            )
            db.execute(
                "UPDATE faculty_profiles SET faculty_id = ? WHERE id = ?",
                (archived_id, profile["id"]),
            )
        db.execute(
            "UPDATE users SET login_id = ?, is_active = 0, updated_at = ? WHERE id = ?",
            (archived_id, now, user["id"]),
        )

    for faculty_id, password, name, _email, _phone, _department_code, _designation in FACULTY_SPECS:
        user = db.execute(
            "SELECT id, role FROM users WHERE login_id = ?",
            (faculty_id,),
        ).fetchone()
        if user is None:
            user_id = int(
                db.execute(
                    """INSERT INTO users
                       (login_id, password_hash, role, name, is_active, created_at, updated_at)
                       VALUES (?, ?, 'FACULTY', ?, 1, ?, ?)""",
                    (faculty_id, hash_password(password), name, now, now),
                ).lastrowid
            )
        else:
            if user["role"] != "FACULTY":
                raise ValueError(f"Login ID '{faculty_id}' is already used by a non-faculty account.")
            user_id = int(user["id"])

        profile = db.execute(
            "SELECT faculty_id FROM faculty_profiles WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        if profile is None:
            db.execute(
                """INSERT INTO faculty_profiles (user_id, faculty_id, department_id, designation)
                   VALUES (?, ?, ?, 'Faculty')""",
                (user_id, faculty_id, department_id),
            )
        elif profile["faculty_id"] != faculty_id:
            raise ValueError(f"Faculty profile for '{faculty_id}' has a conflicting faculty ID.")


def _refresh_certificate_verification_tokens(db) -> None:
    certificates = db.execute(
        """SELECT c.id, c.certificate_number, u.name AS student_name, sp.usn
           FROM certificates c
           JOIN student_profiles sp ON sp.id = c.student_id
           JOIN users u ON u.id = sp.user_id"""
    ).fetchall()
    for certificate in certificates:
        year = certificate["certificate_number"][4:8] if len(certificate["certificate_number"]) >= 8 else "2026"
        token = _student_verification_token(
            certificate["student_name"],
            certificate["usn"],
            year,
            int(certificate["id"]),
        )
        db.execute(
            "UPDATE certificates SET verification_token = ? WHERE id = ?",
            (token, certificate["id"]),
        )


def seed_database(force: bool = False) -> bool:
    """Populate initial demo data if the database is empty. Returns True if seeded."""
    db = get_db()
    existing = db.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()
    if existing and existing["cnt"] > 0 and not force:
        with transaction(db):
            _sync_faculty_accounts(db, utc_now_iso())
            _refresh_certificate_verification_tokens(db)
        return False

    now = utc_now_iso()

    # Clear in reverse dependency order when force=True
    if force:
        for tbl in (
            "notifications",
            "certificates",
            "approval_history",
            "no_due_applications",
            "fee_records",
            "library_records",
            "departmental_dues",
            "student_profiles",
            "faculty_profiles",
            "departments",
            "users",
        ):
            db.execute(f"DELETE FROM {tbl};")

    # 1. Departments
    departments = [
        ("CSE", "Computer Science & Engineering"),
        ("ECE", "Electronics & Communication Engineering"),
        ("ME", "Mechanical Engineering"),
    ]
    dept_ids: dict[str, int] = {}
    for code, name in departments:
        cur = db.execute(
            "INSERT INTO departments (code, name, created_at) VALUES (?, ?, ?)",
            (code, name, now),
        )
        dept_ids[code] = int(cur.lastrowid)

    # 2. Core Staff & Admin Accounts
    admin_cur = db.execute(
        """INSERT INTO users (login_id, password_hash, role, name, email_encrypted, phone_encrypted, is_active, created_at, updated_at)
           VALUES (?, ?, 'ADMIN', ?, ?, ?, 1, ?, ?)""",
        ("ADMIN-01", hash_password("Admin@123"), "Dr. K. Venkata Rao", encrypt_field("admin@kssem.edu.in"), encrypt_field("9845000001"), now, now),
    )
    admin_uid = int(admin_cur.lastrowid)

    lib_cur = db.execute(
        """INSERT INTO users (login_id, password_hash, role, name, email_encrypted, phone_encrypted, is_active, created_at, updated_at)
           VALUES (?, ?, 'LIBRARY', ?, ?, ?, 1, ?, ?)""",
        ("LIB-01", hash_password("Lib@123"), "Ananya Deshmukh", encrypt_field("library@kssem.edu.in"), encrypt_field("9845000002"), now, now),
    )
    lib_uid = int(lib_cur.lastrowid)

    off_cur = db.execute(
        """INSERT INTO users (login_id, password_hash, role, name, email_encrypted, phone_encrypted, is_active, created_at, updated_at)
           VALUES (?, ?, 'OFFICE', ?, ?, ?, 1, ?, ?)""",
        ("OFF-01", hash_password("Office@123"), "Suresh Nair", encrypt_field("accounts@kssem.edu.in"), encrypt_field("9845000003"), now, now),
    )
    off_uid = int(off_cur.lastrowid)

    # 3. Faculty Accounts
    faculty_specs = FACULTY_SPECS
    faculty_user_ids: dict[str, int] = {}
    for fid, pwd, name, email, phone, dept_code, desig in faculty_specs:
        u_cur = db.execute(
            """INSERT INTO users (login_id, password_hash, role, name, email_encrypted, phone_encrypted, is_active, created_at, updated_at)
               VALUES (?, ?, 'FACULTY', ?, ?, ?, 1, ?, ?)""",
            (
                fid,
                hash_password(pwd),
                name,
                encrypt_field(email) if email else None,
                encrypt_field(phone) if phone else None,
                now,
                now,
            ),
        )
        uid = int(u_cur.lastrowid)
        db.execute(
            """INSERT INTO faculty_profiles (user_id, faculty_id, department_id, designation)
               VALUES (?, ?, ?, ?)""",
            (uid, fid, dept_ids[dept_code], desig),
        )
        faculty_user_ids[fid] = uid

    # 4. Students covering every realistic workflow state
    students = [
        # Student 1: Fully Approved + Certificate Issued + Eligible for Hall Ticket
        ("1KG24CS001", "Student@123", "CHARITHA A N", "charithaan@kssem.edu.in", "9900110001", "CSE", 5, "2025-2026"),
        # Student 2: Faculty Approved, currently at Library stage (has overdue book + fine)
        ("1KG24CS002", "Student@123", "JAHNAVI N V", "jahnavinv@kssem.edu.in", "9900110002", "CSE", 5, "2025-2026"),
        # Student 3: Faculty & Library Approved, currently at Office stage (has unpaid exam fee + uploaded receipt)
        ("1KG24CS003", "Student@123", "Bhargav M Thota", "bhargav.thota.cs003@kssem.edu.in", "9900110003", "CSE", 5, "2025-2026"),
        # Student 4: Fresh student, no application yet (ready to click "Apply for No Due Certificate")
        ("1KG24EC001", "Student@123", "Aditha D Shetty", "aditha.shetty.ec001@kssem.edu.in", "9900110004", "ECE", 5, "2025-2026"),
        # Student 5: Rejected by Faculty (ready for correction & resubmission)
        ("1KG24EC002", "Student@123", "Charucharita M P", "charucharita.mp.ec002@kssem.edu.in", "9900110005", "ECE", 5, "2025-2026"),
        ("1KG24CS004", "Student@123", "Gowthami S", "gowthami.s.cs004@kssem.edu.in", "9900110006", "CSE", 5, "2025-2026"),
        ("1KG24CS005", "Student@123", "Harsha Y M", "harsha.ym.cs005@kssem.edu.in", "9900110007", "CSE", 5, "2025-2026"),
        ("1KG24CS006", "Student@123", "H Mohamed Zaid", "h.mohamed.zaid.cs006@kssem.edu.in", "9900110008", "CSE", 5, "2025-2026"),
        ("1KG24CS007", "Student@123", "Anusha H N", "anusha.hn.cs007@kssem.edu.in", "9900110009", "CSE", 5, "2025-2026"),
        ("1KG24CS008", "Student@123", "Jayashree L", "jayashree.l.cs008@kssem.edu.in", "9900110010", "CSE", 5, "2025-2026"),
        ("1KG24CS009", "Student@123", "Jeevan R", "jeevan.r.cs009@kssem.edu.in", "9900110011", "CSE", 5, "2025-2026"),
        ("1KG24CS010", "Student@123", "Likhith Gowda R", "likhith.gowda.cs010@kssem.edu.in", "9900110012", "CSE", 5, "2025-2026"),
        ("1KG24CS011", "Student@123", "Lochana R Natekar", "lochana.natekar.cs011@kssem.edu.in", "9900110013", "CSE", 5, "2025-2026"),
        ("1KG24CS012", "Student@123", "M Bharath", "m.bharath.cs012@kssem.edu.in", "9900110014", "CSE", 5, "2025-2026"),
        ("1KG24CS013", "Student@123", "M R Dheemanth", "m.r.dheemanth.cs013@kssem.edu.in", "9900110015", "CSE", 5, "2025-2026"),
        ("1KG24CS014", "Student@123", "M Sumukh Bhat", "m.sumukh.bhat.cs014@kssem.edu.in", "9900110016", "CSE", 5, "2025-2026"),
        ("1KG24CS015", "Student@123", "Madesh M", "madesh.m.cs015@kssem.edu.in", "9900110017", "CSE", 5, "2025-2026"),
        ("1KG24CS016", "Student@123", "Meghana S", "meghana.s.cs016@kssem.edu.in", "9900110018", "CSE", 5, "2025-2026"),
    ]

    stu_profile_ids: dict[str, int] = {}
    stu_user_ids: dict[str, int] = {}
    for usn, pwd, name, email, phone, dept_code, sem, acad_yr in students:
        u_cur = db.execute(
            """INSERT INTO users (login_id, password_hash, role, name, email_encrypted, phone_encrypted, is_active, created_at, updated_at)
               VALUES (?, ?, 'STUDENT', ?, ?, ?, 1, ?, ?)""",
            (usn, hash_password(pwd), name, encrypt_field(email), encrypt_field(phone), now, now),
        )
        uid = int(u_cur.lastrowid)
        s_cur = db.execute(
            """INSERT INTO student_profiles (user_id, usn, department_id, semester, academic_year)
               VALUES (?, ?, ?, ?, ?)""",
            (uid, usn, dept_ids[dept_code], sem, acad_yr),
        )
        stu_profile_ids[usn] = int(s_cur.lastrowid)
        stu_user_ids[usn] = uid

    # 5. Departmental Dues
    # Charitha (cleared)
    db.execute(
        "INSERT INTO departmental_dues (student_id, title, amount, is_cleared, remarks, updated_by_id, updated_at) VALUES (?, ?, 0, 1, ?, ?, ?)",
        (stu_profile_ids["1KG24CS001"], "DBMS & Cloud Lab Record", "Verified and cleared", faculty_user_ids["FAC-CSE-01"], now),
    )
    # Charucharita (uncleared lab due causing Faculty rejection)
    db.execute(
        "INSERT INTO departmental_dues (student_id, title, amount, is_cleared, remarks, updated_by_id, updated_at) VALUES (?, ?, 250.0, 0, ?, ?, ?)",
        (stu_profile_ids["1KG24EC002"], "VLSI Lab Oscilloscope Probe Replacement", "Pending lab verification", faculty_user_ids["FAC-CSE-05"], now),
    )

    # 6. Library Records
    # Charitha: returned all books, no fines
    db.execute(
        """INSERT INTO library_records (student_id, book_title, book_code, isbn, borrowed_at, due_date, returned_at, fine_amount, fine_paid, status)
           VALUES (?, 'Clean Architecture', 'LIB-CS-104', '978-0134494166', ?, ?, ?, 0.0, 1, 'RETURNED')""",
        (stu_profile_ids["1KG24CS001"], _days_ago(40), _days_ago(26), _days_ago(28)),
    )
    # Jahnavi: 1 overdue book with unpaid fine + 1 borrowed book
    db.execute(
        """INSERT INTO library_records (student_id, book_title, book_code, isbn, borrowed_at, due_date, returned_at, fine_amount, fine_paid, status)
           VALUES (?, 'Designing Data-Intensive Applications', 'LIB-CS-209', '978-1449373320', ?, ?, NULL, 75.0, 0, 'OVERDUE')""",
        (stu_profile_ids["1KG24CS002"], _days_ago(30), _days_ago(15)),
    )
    # Bhargav: returned with fine paid
    db.execute(
        """INSERT INTO library_records (student_id, book_title, book_code, isbn, borrowed_at, due_date, returned_at, fine_amount, fine_paid, status)
           VALUES (?, 'Operating System Concepts', 'LIB-CS-301', '978-1119800361', ?, ?, ?, 20.0, 1, 'RETURNED')""",
        (stu_profile_ids["1KG24CS003"], _days_ago(25), _days_ago(10), _days_ago(6)),
    )
    # Aditha: all clear
    db.execute(
        """INSERT INTO library_records (student_id, book_title, book_code, isbn, borrowed_at, due_date, returned_at, fine_amount, fine_paid, status)
           VALUES (?, 'Signals and Systems', 'LIB-EC-112', '978-0138147570', ?, ?, ?, 0.0, 1, 'RETURNED')""",
        (stu_profile_ids["1KG24EC001"], _days_ago(20), _days_ago(6), _days_ago(8)),
    )
    # Charucharita: 1 active borrowed book (not yet due)
    db.execute(
        """INSERT INTO library_records (student_id, book_title, book_code, isbn, borrowed_at, due_date, returned_at, fine_amount, fine_paid, status)
           VALUES (?, 'Digital Integrated Circuits', 'LIB-EC-205', '978-0130909961', ?, ?, NULL, 0.0, 0, 'BORROWED')""",
        (stu_profile_ids["1KG24EC002"], _days_ago(5), _days_ahead(9)),
    )

    # 7. Fee Records (Tuition, Exam, Other)
    fee_seeds = [
        # Charitha: all paid
        ("1KG24CS001", "TUITION", "Semester 5 Tuition Fee", 45000.0, 45000.0, 1, "PAID", None, "Verified online NEFT", off_uid, now),
        ("1KG24CS001", "EXAM", "Semester 5 Examination Fee", 2500.0, 2500.0, 1, "PAID", None, "Receipt verified", off_uid, now),
        ("1KG24CS001", "OTHER", "Student Activity & Lab Fee", 1500.0, 1500.0, 1, "PAID", None, "Paid at counter", off_uid, now),
        # Jahnavi: all paid
        ("1KG24CS002", "TUITION", "Semester 5 Tuition Fee", 45000.0, 45000.0, 1, "PAID", None, "Verified", off_uid, now),
        ("1KG24CS002", "EXAM", "Semester 5 Examination Fee", 2500.0, 2500.0, 1, "PAID", None, "Verified", off_uid, now),
        ("1KG24CS002", "OTHER", "Placement Training Fee", 1500.0, 1500.0, 1, "PAID", None, "Verified", off_uid, now),
        # Bhargav: Tuition paid, Exam unpaid, Other unpaid
        ("1KG24CS003", "TUITION", "Semester 5 Tuition Fee", 45000.0, 45000.0, 1, "PAID", None, "Verified", off_uid, now),
        ("1KG24CS003", "EXAM", "Semester 5 Examination Fee", 2500.0, 0.0, 1, "UNPAID", None, "Pending payment", None, None),
        ("1KG24CS003", "OTHER", "University Sports & Library Fund", 1000.0, 0.0, 1, "UNPAID", None, "Pending payment", None, None),
        # Aditha: all paid (ready to apply cleanly!)
        ("1KG24EC001", "TUITION", "Semester 5 Tuition Fee", 45000.0, 45000.0, 1, "PAID", None, "Verified", off_uid, now),
        ("1KG24EC001", "EXAM", "Semester 5 Examination Fee", 2500.0, 2500.0, 1, "PAID", None, "Verified", off_uid, now),
        ("1KG24EC001", "OTHER", "Department Workshop Fee", 1200.0, 1200.0, 1, "PAID", None, "Verified", off_uid, now),
        # Charucharita: Tuition paid, Exam unpaid
        ("1KG24EC002", "TUITION", "Semester 5 Tuition Fee", 45000.0, 45000.0, 1, "PAID", None, "Verified", off_uid, now),
        ("1KG24EC002", "EXAM", "Semester 5 Examination Fee", 2500.0, 0.0, 1, "UNPAID", None, "Pending payment", None, None),
    ]
    for usn, ftype, title, total, paid, mandatory, status, rpath, rem, vby, vat in fee_seeds:
        db.execute(
            """INSERT INTO fee_records
               (student_id, fee_type, title, total_amount, paid_amount, is_mandatory, status, receipt_path, remarks, verified_by_id, verified_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (stu_profile_ids[usn], ftype, title, total, paid, mandatory, status, rpath, rem, vby, vat, now),
        )

    # 8. Applications, History, Certificates, and Notifications
    # Application 1: Charitha (Completed + Certificate)
    app1 = int(
        db.execute(
            """INSERT INTO no_due_applications
               (student_id, academic_year, semester, overall_status, current_stage, faculty_status, library_status, office_status, submitted_at, completed_at, updated_at)
               VALUES (?, '2025-2026', 5, 'APPROVED', 'COMPLETED', 'APPROVED', 'APPROVED', 'APPROVED', ?, ?, ?)""",
            (stu_profile_ids["1KG24CS001"], now, now, now),
        ).lastrowid
    )
    for stage, action, actor, rem in [
        ("STUDENT", "SUBMITTED", stu_user_ids["1KG24CS001"], "No Due application submitted."),
        ("FACULTY", "APPROVED", faculty_user_ids["FAC-CSE-01"], "All CSE lab and project work cleared."),
        ("LIBRARY", "APPROVED", lib_uid, "All library books returned with zero dues."),
        ("OFFICE", "APPROVED", off_uid, "All tuition, exam, and institutional fees verified."),
        ("SYSTEM", "CERTIFICATE_GENERATED", admin_uid, "Digital No Due Certificate NDC-2026-CSE-00001 issued."),
    ]:
        db.execute(
            "INSERT INTO approval_history (application_id, stage, action, actor_user_id, remarks, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (app1, stage, action, actor, rem, now),
        )
    db.execute(
        """INSERT INTO certificates (certificate_number, application_id, student_id, verification_token, issued_at, is_valid)
           VALUES ('NDC-2026-CSE-00001', ?, ?, ?, ?, 1)""",
        (
            app1,
            stu_profile_ids["1KG24CS001"],
            _student_verification_token("CHARITHA A N", "1KG24CS001", "2026", 1),
            now,
        ),
    )
    for title, msg, cat in [
        ("Final No Due Certificate Generated", "Your Digital No Due Certificate (NDC-2026-CSE-00001) is ready for download.", "CERTIFICATE"),
        ("Hall Ticket Eligibility Updated", "Status updated: ELIGIBLE FOR HALL TICKET.", "HALL_TICKET"),
    ]:
        db.execute(
            "INSERT INTO notifications (user_id, title, message, category, is_read, created_at) VALUES (?, ?, ?, ?, 0, ?)",
            (stu_user_ids["1KG24CS001"], title, msg, cat, now),
        )

    # Application 2: Jahnavi (At Library stage)
    app2 = int(
        db.execute(
            """INSERT INTO no_due_applications
               (student_id, academic_year, semester, overall_status, current_stage, faculty_status, library_status, office_status, submitted_at, updated_at)
               VALUES (?, '2025-2026', 5, 'PENDING', 'LIBRARY', 'APPROVED', 'PENDING', 'PENDING', ?, ?)""",
            (stu_profile_ids["1KG24CS002"], now, now),
        ).lastrowid
    )
    for stage, action, actor, rem in [
        ("STUDENT", "SUBMITTED", stu_user_ids["1KG24CS002"], "No Due application submitted."),
        ("FACULTY", "APPROVED", faculty_user_ids["FAC-CSE-01"], "Departmental academics verified."),
    ]:
        db.execute(
            "INSERT INTO approval_history (application_id, stage, action, actor_user_id, remarks, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (app2, stage, action, actor, rem, now),
        )
    db.execute(
        "INSERT INTO notifications (user_id, title, message, category, is_read, created_at) VALUES (?, ?, ?, 'LIBRARY', 0, ?)",
        (stu_user_ids["1KG24CS002"], "Pending Library Dues", "Overdue book 'Designing Data-Intensive Applications' and Rs. 75 fine must be cleared.", now),
    )
    db.execute(
        "INSERT INTO notifications (user_id, title, message, category, is_read, created_at) VALUES (?, ?, ?, 'FACULTY', 0, ?)",
        (faculty_user_ids["FAC-CSE-01"], "Library Clearance Pending", "JAHNAVI N V (1KG24CS002) passed Faculty review and awaits Library clearance.", now),
    )

    # Application 3: Bhargav (At Office stage)
    app3 = int(
        db.execute(
            """INSERT INTO no_due_applications
               (student_id, academic_year, semester, overall_status, current_stage, faculty_status, library_status, office_status, submitted_at, updated_at)
               VALUES (?, '2025-2026', 5, 'PENDING', 'OFFICE', 'APPROVED', 'APPROVED', 'PENDING', ?, ?)""",
            (stu_profile_ids["1KG24CS003"], now, now),
        ).lastrowid
    )
    for stage, action, actor, rem in [
        ("STUDENT", "SUBMITTED", stu_user_ids["1KG24CS003"], "No Due application submitted."),
        ("FACULTY", "APPROVED", faculty_user_ids["FAC-CSE-01"], "Departmental clearance approved."),
        ("LIBRARY", "APPROVED", lib_uid, "Returned all books and cleared fine."),
    ]:
        db.execute(
            "INSERT INTO approval_history (application_id, stage, action, actor_user_id, remarks, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (app3, stage, action, actor, rem, now),
        )
    db.execute(
        "INSERT INTO notifications (user_id, title, message, category, is_read, created_at) VALUES (?, ?, ?, 'OFFICE', 0, ?)",
        (stu_user_ids["1KG24CS003"], "Pending Office Fees", "Examination fee and Institutional fund balances remain unpaid. Upload receipts to clear.", now),
    )
    db.execute(
        "INSERT INTO notifications (user_id, title, message, category, is_read, created_at) VALUES (?, ?, ?, 'LIBRARY', 0, ?)",
        (faculty_user_ids["FAC-CSE-01"], "Office Clearance Pending", "Bhargav M Thota (1KG24CS003) cleared Library and awaits Office/Accounts verification.", now),
    )

    # Application 4: Charucharita (Rejected at Faculty)
    app4 = int(
        db.execute(
            """INSERT INTO no_due_applications
               (student_id, academic_year, semester, overall_status, current_stage, faculty_status, library_status, office_status, submitted_at, updated_at)
               VALUES (?, '2025-2026', 5, 'REJECTED', 'FACULTY', 'REJECTED', 'PENDING', 'PENDING', ?, ?)""",
            (stu_profile_ids["1KG24EC002"], now, now),
        ).lastrowid
    )
    for stage, action, actor, rem in [
        ("STUDENT", "SUBMITTED", stu_user_ids["1KG24EC002"], "No Due application submitted."),
        ("FACULTY", "REJECTED", faculty_user_ids["FAC-CSE-05"], "Clear VLSI Lab Oscilloscope Probe due (Rs. 250) before approval."),
    ]:
        db.execute(
            "INSERT INTO approval_history (application_id, stage, action, actor_user_id, remarks, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (app4, stage, action, actor, rem, now),
        )
    db.execute(
        "INSERT INTO notifications (user_id, title, message, category, is_read, created_at) VALUES (?, ?, ?, 'FACULTY', 0, ?)",
        (stu_user_ids["1KG24EC002"], "Application Rejected by Faculty", "Remarks: Clear VLSI Lab Oscilloscope Probe due (Rs. 250) before approval.", now),
    )

    db.commit()
    return True
