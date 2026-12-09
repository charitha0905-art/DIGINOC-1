"""Database seed script with realistic college demo accounts and workflows."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.auth import hash_password
from app.db import get_db, utc_now_iso
from app.encryption import encrypt_field


def _days_ago(days: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")


def _days_ahead(days: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%d")


def _student_verification_token(student_name: str, usn: str, year: str, sequence: int) -> str:
    name_part = "".join(char if char.isalnum() else "-" for char in student_name.upper()).strip("-")
    name_part = "-".join(part for part in name_part.split("-") if part)
    usn_part = "".join(char if char.isalnum() else "-" for char in usn.upper()).strip("-")
    return f"KSSEM-VER-{year}-{name_part}-{usn_part}-{sequence:04d}"


def _rebalance_student_faculty_assignments(db) -> None:
    """Distribute students evenly across faculty within each department."""
    certificates = db.execute(
        """SELECT c.id, c.certificate_number, u.name AS student_name, sp.usn
           FROM certificates c
           JOIN no_due_applications a ON a.id = c.application_id
           JOIN student_profiles sp ON sp.id = c.student_id
           JOIN users u ON u.id = sp.user_id"""
    ).fetchall()
    for certificate in certificates:
        year = certificate["certificate_number"][4:8] if len(certificate["certificate_number"]) >= 8 else "2026"
        db.execute(
            "UPDATE certificates SET verification_token = ? WHERE id = ?",
            (
                _student_verification_token(
                    certificate["student_name"],
                    certificate["usn"],
                    year,
                    certificate["id"],
                ),
                certificate["id"],
            ),
        )

    departments = db.execute(
        "SELECT id, code FROM departments WHERE code IN ('CSE', 'ECE') ORDER BY code"
    ).fetchall()

    for department in departments:
        faculty = db.execute(
            """SELECT fp.id
               FROM faculty_profiles fp
               JOIN users u ON u.id = fp.user_id
               WHERE fp.department_id = ? AND u.is_active = 1
               ORDER BY fp.faculty_id COLLATE NOCASE""",
            (department["id"],),
        ).fetchall()
        if not faculty:
            continue

        students = db.execute(
            """SELECT sp.id
               FROM student_profiles sp
               JOIN users u ON u.id = sp.user_id
               WHERE sp.department_id = ? AND u.is_active = 1
               ORDER BY u.name COLLATE NOCASE, sp.usn COLLATE NOCASE""",
            (department["id"],),
        ).fetchall()

        for index, student in enumerate(students):
            db.execute(
                "UPDATE student_profiles SET assigned_faculty_id = ? WHERE id = ?",
                (faculty[index % len(faculty)]["id"], student["id"]),
            )


def seed_database(force: bool = False) -> bool:
    """Populate initial demo data if the database is empty. Returns True if seeded."""
    db = get_db()
    existing = db.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()
    if existing and existing["cnt"] > 0 and not force:
        _rebalance_student_faculty_assignments(db)
        _rebalance_student_faculty_assignments(db)
        db.commit()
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
    faculty_specs = [
        ("FAC-CSE-01", "Faculty@123", "Prof. Vidyasre N", "vidyasre.n@kssem.edu.in", "9845000011", "CSE", "Associate Professor"),
        ("FAC-CSE-02", "Faculty@123", "Prof. Mamatha R", "mamatha.r@kssem.edu.in", "9845000012", "CSE", "Associate Professor"),
        ("FAC-CSE-03", "Faculty@123", "Prof. Dakshayani G R", "dakshayani.gr@kssem.edu.in", "9845000013", "CSE", "Assistant Professor"),
        ("FAC-CSE-04", "Faculty@123", "Prof. Bindu K P", "bindu.kp@kssem.edu.in", "9845000014", "CSE", "Assistant Professor"),
        ("FAC-ECE-01", "Faculty@123", "Prof. Shreyas M", "shreyas.m@kssem.edu.in", "9845000015", "ECE", "Associate Professor"),
        ("FAC-ECE-02", "Faculty@123", "Prof. Vikas Shanabhog", "vikas.shanabhog@kssem.edu.in", "9845000016", "ECE", "Assistant Professor"),
    ]
    faculty_profile_ids: dict[str, int] = {}
    faculty_user_ids: dict[str, int] = {}
    for fid, pwd, name, email, phone, dept_code, desig in faculty_specs:
        u_cur = db.execute(
            """INSERT INTO users (login_id, password_hash, role, name, email_encrypted, phone_encrypted, is_active, created_at, updated_at)
               VALUES (?, ?, 'FACULTY', ?, ?, ?, 1, ?, ?)""",
            (fid, hash_password(pwd), name, encrypt_field(email), encrypt_field(phone), now, now),
        )
        uid = int(u_cur.lastrowid)
        f_cur = db.execute(
            """INSERT INTO faculty_profiles (user_id, faculty_id, department_id, designation)
               VALUES (?, ?, ?, ?)""",
            (uid, fid, dept_ids[dept_code], desig),
        )
        faculty_profile_ids[fid] = int(f_cur.lastrowid)
        faculty_user_ids[fid] = uid

    # 4. Students covering every realistic workflow state
    students = [
        # Alphabetical by student name. CSE students are distributed across CSE faculty;
        # ECE students are distributed across ECE faculty.
        ("1KG24EC001", "Student@123", "Aditha D Shetty", "aditha.shetty.ec001@kssem.edu.in", "9900110004", "ECE", 6, "2025-2026", "FAC-ECE-01"),
        ("1KG24CS001", "Student@123", "Anusha H N", "anusha.hn.cs001@kssem.edu.in", "9900110009", "CSE", 6, "2025-2026", "FAC-CSE-01"),
        ("1KG24CS002", "Student@123", "Bhargav M Thota", "bhargav.thota.cs002@kssem.edu.in", "9900110003", "CSE", 6, "2025-2026", "FAC-CSE-02"),
        ("1KG24CS003", "Student@123", "CHARITHA A N", "charithaan@kssem.edu.in", "9900110001", "CSE", 6, "2025-2026", "FAC-CSE-03"),
        ("1KG24EC002", "Student@123", "Charucharita M P", "charucharita.mp.ec002@kssem.edu.in", "9900110005", "ECE", 6, "2025-2026", "FAC-ECE-02"),
        ("1KG24CS004", "Student@123", "Gowthami S", "gowthami.s.cs004@kssem.edu.in", "9900110006", "CSE", 6, "2025-2026", "FAC-CSE-04"),
        ("1KG24CS005", "Student@123", "H Mohamed Zaid", "h.mohamed.zaid.cs005@kssem.edu.in", "9900110008", "CSE", 6, "2025-2026", "FAC-CSE-01"),
        ("1KG24CS006", "Student@123", "Harsha Y M", "harsha.ym.cs006@kssem.edu.in", "9900110007", "CSE", 6, "2025-2026", "FAC-CSE-02"),
        ("1KG24CS007", "Student@123", "JAHNAVI N V", "jahnavinv@kssem.edu.in", "9900110002", "CSE", 6, "2025-2026", "FAC-CSE-03"),
        ("1KG24CS008", "Student@123", "Jayashree L", "jayashree.l.cs008@kssem.edu.in", "9900110010", "CSE", 6, "2025-2026", "FAC-CSE-04"),
        ("1KG24CS009", "Student@123", "Jeevan R", "jeevan.r.cs009@kssem.edu.in", "9900110011", "CSE", 6, "2025-2026", "FAC-CSE-01"),
        ("1KG24CS010", "Student@123", "Likhith Gowda R", "likhith.gowda.cs010@kssem.edu.in", "9900110012", "CSE", 6, "2025-2026", "FAC-CSE-02"),
        ("1KG24CS011", "Student@123", "Lochana R Natekar", "lochana.natekar.cs011@kssem.edu.in", "9900110013", "CSE", 6, "2025-2026", "FAC-CSE-03"),
        ("1KG24CS012", "Student@123", "M Bharath", "m.bharath.cs012@kssem.edu.in", "9900110014", "CSE", 6, "2025-2026", "FAC-CSE-04"),
        ("1KG24CS013", "Student@123", "M R Dheemanth", "m.r.dheemanth.cs013@kssem.edu.in", "9900110015", "CSE", 6, "2025-2026", "FAC-CSE-01"),
        ("1KG24CS014", "Student@123", "M Sumukh Bhat", "m.sumukh.bhat.cs014@kssem.edu.in", "9900110016", "CSE", 6, "2025-2026", "FAC-CSE-02"),
        ("1KG24CS015", "Student@123", "Madesh M", "madesh.m.cs015@kssem.edu.in", "9900110017", "CSE", 6, "2025-2026", "FAC-CSE-03"),
        ("1KG24CS016", "Student@123", "Meghana S", "meghana.s.cs016@kssem.edu.in", "9900110018", "CSE", 6, "2025-2026", "FAC-CSE-04"),
    ]

    stu_profile_ids: dict[str, int] = {}
    stu_user_ids: dict[str, int] = {}
    for usn, pwd, name, email, phone, dept_code, sem, acad_yr, fac_id in students:
        u_cur = db.execute(
            """INSERT INTO users (login_id, password_hash, role, name, email_encrypted, phone_encrypted, is_active, created_at, updated_at)
               VALUES (?, ?, 'STUDENT', ?, ?, ?, 1, ?, ?)""",
            (usn, hash_password(pwd), name, encrypt_field(email), encrypt_field(phone), now, now),
        )
        uid = int(u_cur.lastrowid)
        s_cur = db.execute(
            """INSERT INTO student_profiles (user_id, usn, department_id, semester, academic_year, assigned_faculty_id)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (uid, usn, dept_ids[dept_code], sem, acad_yr, faculty_profile_ids[fac_id]),
        )
        stu_profile_ids[usn] = int(s_cur.lastrowid)
        stu_user_ids[usn] = uid

    # 5. Departmental Dues
    # Charitha (cleared)
    db.execute(
        "INSERT INTO departmental_dues (student_id, title, amount, is_cleared, remarks, updated_by_id, updated_at) VALUES (?, ?, 0, 1, ?, ?, ?)",
        (stu_profile_ids["1KG24CS003"], "DBMS & Cloud Lab Record", "Verified and cleared", faculty_user_ids["FAC-CSE-03"], now),
    )
    # Charucharita (uncleared lab due causing Faculty rejection)
    db.execute(
        "INSERT INTO departmental_dues (student_id, title, amount, is_cleared, remarks, updated_by_id, updated_at) VALUES (?, ?, 250.0, 0, ?, ?, ?)",
        (stu_profile_ids["1KG24EC002"], "VLSI Lab Oscilloscope Probe Replacement", "Pending lab verification", faculty_user_ids["FAC-ECE-02"], now),
    )

    # 6. Library Records
    # Charitha: returned all books, no fines
    db.execute(
        """INSERT INTO library_records (student_id, book_title, book_code, isbn, borrowed_at, due_date, returned_at, fine_amount, fine_paid, status)
           VALUES (?, 'Clean Architecture', 'LIB-CS-104', '978-0134494166', ?, ?, ?, 0.0, 1, 'RETURNED')""",
        (stu_profile_ids["1KG24CS003"], _days_ago(40), _days_ago(26), _days_ago(28)),
    )
    # Jahnavi: 1 overdue book with unpaid fine + 1 borrowed book
    db.execute(
        """INSERT INTO library_records (student_id, book_title, book_code, isbn, borrowed_at, due_date, returned_at, fine_amount, fine_paid, status)
           VALUES (?, 'Designing Data-Intensive Applications', 'LIB-CS-209', '978-1449373320', ?, ?, NULL, 75.0, 0, 'OVERDUE')""",
        (stu_profile_ids["1KG24CS007"], _days_ago(30), _days_ago(15)),
    )
    # Bhargav: returned with fine paid
    db.execute(
        """INSERT INTO library_records (student_id, book_title, book_code, isbn, borrowed_at, due_date, returned_at, fine_amount, fine_paid, status)
           VALUES (?, 'Operating System Concepts', 'LIB-CS-301', '978-1119800361', ?, ?, ?, 20.0, 1, 'RETURNED')""",
        (stu_profile_ids["1KG24CS002"], _days_ago(25), _days_ago(10), _days_ago(6)),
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
        ("1KG24CS003", "TUITION", "Semester 6 Tuition Fee", 45000.0, 45000.0, 1, "PAID", None, "Verified online NEFT", off_uid, now),
        ("1KG24CS003", "EXAM", "Semester 6 Examination Fee", 2500.0, 2500.0, 1, "PAID", None, "Receipt verified", off_uid, now),
        ("1KG24CS003", "OTHER", "Student Activity & Lab Fee", 1500.0, 1500.0, 1, "PAID", None, "Paid at counter", off_uid, now),
        # Jahnavi: all paid
        ("1KG24CS007", "TUITION", "Semester 6 Tuition Fee", 45000.0, 45000.0, 1, "PAID", None, "Verified", off_uid, now),
        ("1KG24CS007", "EXAM", "Semester 6 Examination Fee", 2500.0, 2500.0, 1, "PAID", None, "Verified", off_uid, now),
        ("1KG24CS007", "OTHER", "Placement Training Fee", 1500.0, 1500.0, 1, "PAID", None, "Verified", off_uid, now),
        # Bhargav: Tuition paid, Exam unpaid, Other unpaid
        ("1KG24CS002", "TUITION", "Semester 6 Tuition Fee", 45000.0, 45000.0, 1, "PAID", None, "Verified", off_uid, now),
        ("1KG24CS002", "EXAM", "Semester 6 Examination Fee", 2500.0, 0.0, 1, "UNPAID", None, "Pending payment", None, None),
        ("1KG24CS002", "OTHER", "University Sports & Library Fund", 1000.0, 0.0, 1, "UNPAID", None, "Pending payment", None, None),
        # Aditha: all paid (ready to apply cleanly!)
        ("1KG24EC001", "TUITION", "Semester 6 Tuition Fee", 45000.0, 45000.0, 1, "PAID", None, "Verified", off_uid, now),
        ("1KG24EC001", "EXAM", "Semester 6 Examination Fee", 2500.0, 2500.0, 1, "PAID", None, "Verified", off_uid, now),
        ("1KG24EC001", "OTHER", "Department Workshop Fee", 1200.0, 1200.0, 1, "PAID", None, "Verified", off_uid, now),
        # Charucharita: Tuition paid, Exam unpaid
        ("1KG24EC002", "TUITION", "Semester 6 Tuition Fee", 45000.0, 45000.0, 1, "PAID", None, "Verified", off_uid, now),
        ("1KG24EC002", "EXAM", "Semester 6 Examination Fee", 2500.0, 0.0, 1, "UNPAID", None, "Pending payment", None, None),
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
               VALUES (?, '2025-2026', 6, 'APPROVED', 'COMPLETED', 'APPROVED', 'APPROVED', 'APPROVED', ?, ?, ?)""",
            (stu_profile_ids["1KG24CS003"], now, now, now),
        ).lastrowid
    )
    for stage, action, actor, rem in [
        ("STUDENT", "SUBMITTED", stu_user_ids["1KG24CS003"], "No Due application submitted."),
        ("FACULTY", "APPROVED", faculty_user_ids["FAC-CSE-03"], "All  CSE lab and project work cleared."),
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
            stu_profile_ids["1KG24CS003"],
            _student_verification_token("CHARITHA A N", "1KG24CS003", "2026", 1),
            now,
        ),
    )
    for title, msg, cat in [
        ("Final No Due Certificate Generated", "Your Digital No Due Certificate (NDC-2026-CSE-00001) is ready for download.", "CERTIFICATE"),
        ("Hall Ticket Eligibility Updated", "Status updated: ELIGIBLE FOR HALL TICKET.", "HALL_TICKET"),
    ]:
        db.execute(
            "INSERT INTO notifications (user_id, title, message, category, is_read, created_at) VALUES (?, ?, ?, ?, 0, ?)",
            (stu_user_ids["1KG24CS003"], title, msg, cat, now),
        )

    # Application 2: Jahnavi (At Library stage)
    app2 = int(
        db.execute(
            """INSERT INTO no_due_applications
               (student_id, academic_year, semester, overall_status, current_stage, faculty_status, library_status, office_status, submitted_at, updated_at)
               VALUES (?, '2025-2026', 6, 'PENDING', 'LIBRARY', 'APPROVED', 'PENDING', 'PENDING', ?, ?)""",
            (stu_profile_ids["1KG24CS007"], now, now),
        ).lastrowid
    )
    for stage, action, actor, rem in [
        ("STUDENT", "SUBMITTED", stu_user_ids["1KG24CS007"], "No Due application submitted."),
        ("FACULTY", "APPROVED", faculty_user_ids["FAC-CSE-03"], "Departmental academics verified."),
    ]:
        db.execute(
            "INSERT INTO approval_history (application_id, stage, action, actor_user_id, remarks, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (app2, stage, action, actor, rem, now),
        )
    db.execute(
        "INSERT INTO notifications (user_id, title, message, category, is_read, created_at) VALUES (?, ?, ?, 'LIBRARY', 0, ?)",
        (stu_user_ids["1KG24CS007"], "Pending Library Dues", "Overdue book 'Designing Data-Intensive Applications' and Rs. 75 fine must be cleared.", now),
    )
    db.execute(
        "INSERT INTO notifications (user_id, title, message, category, is_read, created_at) VALUES (?, ?, ?, 'FACULTY', 0, ?)",
        (faculty_user_ids["FAC-CSE-03"], "Library Clearance Pending", "JAHNAVI N V (1KG24CS007) passed Faculty review and awaits Library clearance.", now),
    )

    # Application 3: Bhargav (At Office stage)
    app3 = int(
        db.execute(
            """INSERT INTO no_due_applications
               (student_id, academic_year, semester, overall_status, current_stage, faculty_status, library_status, office_status, submitted_at, updated_at)
               VALUES (?, '2025-2026', 6, 'PENDING', 'OFFICE', 'APPROVED', 'APPROVED', 'PENDING', ?, ?)""",
            (stu_profile_ids["1KG24CS002"], now, now),
        ).lastrowid
    )
    for stage, action, actor, rem in [
        ("STUDENT", "SUBMITTED", stu_user_ids["1KG24CS002"], "No Due application submitted."),
        ("FACULTY", "APPROVED", faculty_user_ids["FAC-CSE-02"], "Departmental clearance approved."),
        ("LIBRARY", "APPROVED", lib_uid, "Returned all books and cleared fine."),
    ]:
        db.execute(
            "INSERT INTO approval_history (application_id, stage, action, actor_user_id, remarks, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (app3, stage, action, actor, rem, now),
        )
    db.execute(
        "INSERT INTO notifications (user_id, title, message, category, is_read, created_at) VALUES (?, ?, ?, 'OFFICE', 0, ?)",
        (stu_user_ids["1KG24CS002"], "Pending Office Fees", "Examination fee and Institutional fund balances remain unpaid. Upload receipts to clear.", now),
    )
    db.execute(
        "INSERT INTO notifications (user_id, title, message, category, is_read, created_at) VALUES (?, ?, ?, 'LIBRARY', 0, ?)",
        (faculty_user_ids["FAC-CSE-02"], "Office Clearance Pending", "Bhargav M Thota (1KG24CS002) cleared Library and awaits Office/Accounts verification.", now),
    )

    # Application 4: Charucharita (Rejected at Faculty)
    app4 = int(
        db.execute(
            """INSERT INTO no_due_applications
               (student_id, academic_year, semester, overall_status, current_stage, faculty_status, library_status, office_status, submitted_at, updated_at)
               VALUES (?, '2025-2026', 6, 'REJECTED', 'FACULTY', 'REJECTED', 'PENDING', 'PENDING', ?, ?)""",
            (stu_profile_ids["1KG24EC002"], now, now),
        ).lastrowid
    )
    for stage, action, actor, rem in [
        ("STUDENT", "SUBMITTED", stu_user_ids["1KG24EC002"], "No Due application submitted."),
        ("FACULTY", "REJECTED", faculty_user_ids["FAC-ECE-02"], "Clear VLSI Lab Oscilloscope Probe due (Rs. 250) before approval."),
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
