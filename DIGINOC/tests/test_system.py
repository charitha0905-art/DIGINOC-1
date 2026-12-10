"""End-to-end pytest suite covering RBAC, unified Faculty portal (Faculty/Library/Office), workflow guards, PDF/QR, and Admin reporting."""

from __future__ import annotations

import io
from html import escape
from html.parser import HTMLParser

import pytest

from app import create_app
from app.db import get_db
from app.seed import seed_database


@pytest.fixture()
def app(tmp_path):
    db_file = tmp_path / "test_nodue.db"
    upload_dir = tmp_path / "receipts"
    test_app = create_app(
        {
            "TESTING": True,
            "DATABASE_PATH": str(db_file),
            "UPLOAD_FOLDER": str(upload_dir),
            "AUTO_SEED": True,
        }
    )
    return test_app


@pytest.fixture()
def client(app):
    return app.test_client()


def test_students_have_no_single_assigned_faculty(app):
    with app.app_context():
        rows = get_db().execute(
            "SELECT assigned_faculty_id FROM student_profiles"
        ).fetchall()
        assert rows
        assert all(row["assigned_faculty_id"] is None for row in rows)


def test_active_faculty_roster_matches_subject_mapping(app):
    expected_names = {
        "Mrs. Vyshnavi V J",
        "Mrs. Sushmitha Suresh",
        "Mrs. Mamatha R",
        "Mrs. Archana N",
        "Mrs. Dakshayini G R",
        "Mrs. Nita Meshram",
        "Mrs. Meena G",
        "Ms. S Yasaswini",
        "Mrs. Bindu K P",
        "Mrs. Kavitha K S",
        "Mr. Hanumanth Reddy (Pygenicare)",
    }
    with app.app_context():
        actual_names = {
            row["name"]
            for row in get_db().execute(
                """SELECT u.name FROM users u
                   WHERE u.role = 'FACULTY' AND u.is_active = 1"""
            ).fetchall()
        }
    assert actual_names == expected_names


def test_existing_database_archives_old_faculty_and_adds_requested_roster(tmp_path):
    database_path = tmp_path / "legacy_faculty.db"
    legacy_app = create_app(
        {
            "TESTING": True,
            "DATABASE_PATH": str(database_path),
            "UPLOAD_FOLDER": str(tmp_path / "uploads"),
            "AUTO_SEED": False,
        }
    )
    with legacy_app.app_context():
        db = get_db()
        now = "2026-12-09 00:00:00"
        department_id = db.execute(
            """INSERT INTO departments (code, name, created_at)
               VALUES ('CSE', 'Computer Science & Engineering', ?)""",
            (now,),
        ).lastrowid
        old_user_id = db.execute(
            """INSERT INTO users (login_id, password_hash, role, name, is_active, created_at, updated_at)
               VALUES ('FAC-CSE-01', 'test-hash', 'FACULTY', 'Prof. Vidyasre N', 1, ?, ?)""",
            (now, now),
        ).lastrowid
        old_profile_id = db.execute(
            """INSERT INTO faculty_profiles (user_id, faculty_id, department_id)
               VALUES (?, 'FAC-CSE-01', ?)""",
            (old_user_id, department_id),
        ).lastrowid
        student_user_id = db.execute(
            """INSERT INTO users (login_id, password_hash, role, name, is_active, created_at, updated_at)
               VALUES ('1KG24CS001', 'test-hash', 'STUDENT', 'Test Student', 1, ?, ?)""",
            (now, now),
        ).lastrowid
        student_id = db.execute(
            """INSERT INTO student_profiles (user_id, usn, department_id, semester, academic_year)
               VALUES (?, '1KG24CS001', ?, 6, '2026-2027')""",
            (student_user_id, department_id),
        ).lastrowid
        db.commit()
        assert seed_database() is False
        assert seed_database() is False

        old_user = db.execute(
            "SELECT login_id, is_active FROM users WHERE id = ?",
            (old_user_id,),
        ).fetchone()
        assert old_user["login_id"] == "ARCHIVED-FAC-CSE-01"
        assert old_user["is_active"] == 0
        assert db.execute(
            "SELECT COUNT(*) FROM student_faculty_assignments WHERE faculty_profile_id = ?",
            (old_profile_id,),
        ).fetchone()[0] == 0
        assert db.execute(
            """SELECT COUNT(*) FROM student_faculty_assignments
               WHERE student_id = ?""",
            (student_id,),
        ).fetchone()[0] == 11


def test_existing_seeded_certificates_are_retokenized_without_rebalancing(app):
    with app.app_context():
        db = get_db()
        certificate = db.execute(
            """SELECT c.id, c.student_id, c.certificate_number, sp.usn, u.name
               FROM certificates c
               JOIN student_profiles sp ON sp.id = c.student_id
               JOIN users u ON u.id = sp.user_id
               WHERE c.certificate_number = 'NDC-2026-CSE-00001'"""
        ).fetchone()
        db.execute(
            "UPDATE certificates SET verification_token = 'legacy-token' WHERE id = ?",
            (certificate["id"],),
        )
        db.commit()

        assert seed_database() is False

        refreshed = db.execute(
            "SELECT verification_token FROM certificates WHERE id = ?",
            (certificate["id"],),
        ).fetchone()
        assignment_count = db.execute(
            "SELECT COUNT(*) FROM student_faculty_assignments WHERE student_id = ?",
            (certificate["student_id"],),
        ).fetchone()[0]

    expected_token = (
        f"KSSEM-VER-2026-CHARITHA-A-N-1KG24CS001-{certificate['id']:04d}"
    )
    assert refreshed["verification_token"] == expected_token
    assert assignment_count == 11


def test_every_faculty_is_assigned_to_every_student(app):
    with app.app_context():
        db = get_db()
        faculty_count = db.execute("SELECT COUNT(*) FROM faculty_profiles").fetchone()[0]
        student_count = db.execute("SELECT COUNT(*) FROM student_profiles").fetchone()[0]
        assignment_count = db.execute("SELECT COUNT(*) FROM student_faculty_assignments").fetchone()[0]
        assert assignment_count == faculty_count * student_count


def test_seeded_applications_have_subject_review_records(app):
    with app.app_context():
        db = get_db()
        completed_reviews = db.execute(
            """SELECT COUNT(*) FROM application_subject_reviews
               WHERE application_id = 1 AND status = 'APPROVED'"""
        ).fetchone()[0]
        rejected_app_reviews = db.execute(
            """SELECT COUNT(*) FROM application_subject_reviews
               WHERE application_id = 4 AND status = 'PENDING'"""
        ).fetchone()[0]
    assert completed_reviews == 15
    assert rejected_app_reviews == 15


def test_seeded_student_and_application_records_use_fifth_semester(app):
    with app.app_context():
        db = get_db()
        student_semesters = {
            row["semester"] for row in db.execute("SELECT DISTINCT semester FROM student_profiles")
        }
        application_semesters = {
            row["semester"] for row in db.execute("SELECT DISTINCT semester FROM no_due_applications")
        }
        old_semester_fee_count = db.execute(
            "SELECT COUNT(*) FROM fee_records WHERE title LIKE 'Semester 6%'"
        ).fetchone()[0]

    assert student_semesters == {5}
    assert application_semesters == {5}
    assert old_semester_fee_count == 0


def test_new_faculty_and_students_are_assigned_to_all_existing_counterparts(app):
    with app.app_context():
        db = get_db()
        now = "2026-12-09 00:00:00"
        department_id = db.execute("SELECT id FROM departments WHERE code = 'CSE'").fetchone()["id"]
        faculty_count = db.execute("SELECT COUNT(*) FROM faculty_profiles").fetchone()[0]
        student_count = db.execute("SELECT COUNT(*) FROM student_profiles").fetchone()[0]

        student_user_id = db.execute(
            """INSERT INTO users (login_id, password_hash, role, name, is_active, created_at, updated_at)
               VALUES ('1KG24CS999', 'test-hash', 'STUDENT', 'Test Student', 1, ?, ?)""",
            (now, now),
        ).lastrowid
        student_id = db.execute(
            """INSERT INTO student_profiles (user_id, usn, department_id, semester, academic_year)
               VALUES (?, '1KG24CS999', ?, 6, '2026-2027')""",
            (student_user_id, department_id),
        ).lastrowid
        assert db.execute(
            "SELECT COUNT(*) FROM student_faculty_assignments WHERE student_id = ?",
            (student_id,),
        ).fetchone()[0] == faculty_count

        faculty_user_id = db.execute(
            """INSERT INTO users (login_id, password_hash, role, name, is_active, created_at, updated_at)
               VALUES ('FAC-CSE-99', 'test-hash', 'FACULTY', 'Test Faculty', 1, ?, ?)""",
            (now, now),
        ).lastrowid
        faculty_id = db.execute(
            """INSERT INTO faculty_profiles (user_id, faculty_id, department_id, designation)
               VALUES (?, 'FAC-CSE-99', ?, 'Assistant Professor')""",
            (faculty_user_id, department_id),
        ).lastrowid
        assert db.execute(
            "SELECT COUNT(*) FROM student_faculty_assignments WHERE faculty_profile_id = ?",
            (faculty_id,),
        ).fetchone()[0] == student_count + 1


def login(client, portal: str, login_id: str, password: str):
    return client.post(
        f"/login/{portal}",
        data={"login_id": login_id, "password": password},
        follow_redirects=False,
    )


def logout(client):
    return client.get("/logout", follow_redirects=False)


def get_subject_review_id(app, application_id, faculty_login_id):
    with app.app_context():
        row = get_db().execute(
            """SELECT sr.id
               FROM application_subject_reviews sr
               JOIN faculty_profiles fp ON fp.id = sr.faculty_profile_id
               JOIN users u ON u.id = fp.user_id
               WHERE sr.application_id = ? AND u.login_id = ?
               ORDER BY sr.id
               LIMIT 1""",
            (application_id, faculty_login_id),
        ).fetchone()
    assert row is not None
    return int(row["id"])


def get_subject_review_assignments(app, application_id):
    with app.app_context():
        rows = get_db().execute(
            """SELECT sr.id, sr.subject_name, u.login_id
               FROM application_subject_reviews sr
               JOIN faculty_profiles fp ON fp.id = sr.faculty_profile_id
               JOIN users u ON u.id = fp.user_id
               WHERE sr.application_id = ?
               ORDER BY sr.id""",
            (application_id,),
        ).fetchall()
    return [(int(row["id"]), row["subject_name"], row["login_id"]) for row in rows]


def test_each_faculty_sees_all_students(app, client):
    with app.app_context():
        db = get_db()
        faculty = db.execute(
            """SELECT fp.faculty_id, d.code AS dept_code
               FROM faculty_profiles fp
               JOIN departments d ON d.id = fp.department_id
               JOIN users u ON u.id = fp.user_id
               WHERE u.is_active = 1
               ORDER BY fp.faculty_id"""
        ).fetchall()
        student_usns = [
            row["usn"]
            for row in db.execute(
                "SELECT usn FROM student_profiles ORDER BY usn"
            ).fetchall()
        ]

    for faculty_row in faculty:
        assert login(client, "faculty", faculty_row["faculty_id"], "Faculty@123").status_code == 302
        response = client.get("/dashboard/faculty/")
        assert response.status_code == 200
        for usn in student_usns:
            assert usn.encode() in response.data
        logout(client)


def test_library_and_office_accounts_login_through_faculty_portal(client):
    assert login(client, "faculty", "LIB-01", "Lib@123").status_code == 302
    library_user = client.get("/api/auth/me").get_json()["user"]
    assert library_user["role"] == "LIBRARY"
    assert client.get("/dashboard/library/").status_code == 200
    logout(client)

    assert login(client, "faculty", "OFF-01", "Office@123").status_code == 302
    office_user = client.get("/api/auth/me").get_json()["user"]
    assert office_user["role"] == "OFFICE"
    assert client.get("/dashboard/office/").status_code == 200
    logout(client)


def test_any_faculty_can_approve_only_their_assigned_subject(app, client):
    login(client, "student", "1KG24CS004", "Student@123")
    submission = client.post("/api/applications/apply", json={})
    assert submission.status_code == 201
    application_id = submission.get_json()["application_id"]
    student_dashboard = client.get("/dashboard/student/")
    assert b"Subject Approval Details" in student_dashboard.data
    assert b"15" in student_dashboard.data
    logout(client)

    subject_review_id = get_subject_review_id(app, application_id, "FAC-CSE-04")
    other_subject_review_id = get_subject_review_id(app, application_id, "FAC-CSE-01")
    login(client, "faculty", "FAC-CSE-04", "Faculty@123")
    forbidden = client.post(
        f"/api/applications/{application_id}/decision",
        json={
            "decision": "APPROVED",
            "stage": "FACULTY",
            "subject_review_id": other_subject_review_id,
        },
    )
    assert forbidden.status_code == 403
    approval = client.post(
        f"/api/applications/{application_id}/decision",
        json={
            "decision": "APPROVED",
            "stage": "FACULTY",
            "subject_review_id": subject_review_id,
        },
    )
    assert approval.status_code == 200
    assert approval.get_json()["faculty_status"] == "PENDING"
    assert approval.get_json()["remaining_subject_reviews"] == 14


def test_student_dashboard_shows_completed_and_pending_faculty_work(app, client):
    with app.app_context():
        db = get_db()
        student = db.execute(
            """SELECT id FROM student_profiles
               WHERE usn = '1KG24CS004'"""
        ).fetchone()
        faculty = db.execute(
            """SELECT fp.id, fp.user_id, u.name AS faculty_name
               FROM faculty_profiles fp
               JOIN users u ON u.id = fp.user_id
               WHERE u.login_id = 'FAC-CSE-04'"""
        ).fetchone()
        db.execute(
            """INSERT INTO faculty_work_completions
               (student_id, faculty_profile_id, assignment_completed, attendance_completed,
                faculty_feedback_completed, ia_marks_completed, updated_by_user_id, updated_at)
               VALUES (?, ?, 1, 0, 1, 0, ?, '2026-12-10T00:00:00')""",
            (student["id"], faculty["id"], faculty["user_id"]),
        )
        db.commit()

    login(client, "student", "1KG24CS004", "Student@123")
    response = client.get("/dashboard/student/")
    assert response.status_code == 200
    assert b"Faculty Work Checklist" in response.data
    checklist_table = response.data.decode().split('id="faculty-work-checklist"', 1)[1]
    faculty_row = next(
        row
        for row in checklist_table.split("<tr>")
        if faculty["faculty_name"] in row
    )
    assert faculty_row.count(">Complete</span>") == 2
    assert faculty_row.count(">Pending</span>") == 2


def test_faculty_can_approve_their_subject_across_departments(app, client):
    login(client, "student", "1KG24EC001", "Student@123")
    submission = client.post("/api/applications/apply", json={})
    assert submission.status_code == 201
    application_id = submission.get_json()["application_id"]
    logout(client)

    subject_review_id = get_subject_review_id(app, application_id, "FAC-CSE-01")
    login(client, "faculty", "FAC-CSE-01", "Faculty@123")
    approval = client.post(
        f"/api/applications/{application_id}/decision",
        json={
            "decision": "APPROVED",
            "stage": "FACULTY",
            "subject_review_id": subject_review_id,
        },
    )
    assert approval.status_code == 200


def test_subject_rejection_resubmission_preserves_other_subject_approvals(app, client):
    login(client, "student", "1KG24CS004", "Student@123")
    submission = client.post("/api/applications/apply", json={})
    assert submission.status_code == 201
    application_id = submission.get_json()["application_id"]
    logout(client)

    approved_review_id = get_subject_review_id(app, application_id, "FAC-CSE-01")
    rejected_review_id = get_subject_review_id(app, application_id, "FAC-CSE-05")
    login(client, "faculty", "FAC-CSE-01", "Faculty@123")
    approved = client.post(
        f"/api/applications/{application_id}/decision",
        json={
            "decision": "APPROVED",
            "stage": "FACULTY",
            "subject_review_id": approved_review_id,
        },
    )
    assert approved.status_code == 200
    logout(client)

    login(client, "faculty", "FAC-CSE-05", "Faculty@123")
    rejected = client.post(
        f"/api/applications/{application_id}/decision",
        json={
            "decision": "REJECTED",
            "remarks": "Please resolve the Web Technology Lab issue.",
            "stage": "FACULTY",
            "subject_review_id": rejected_review_id,
        },
    )
    assert rejected.status_code == 200
    logout(client)

    login(client, "student", "1KG24CS004", "Student@123")
    resubmission = client.post("/api/applications/resubmit", json={})
    assert resubmission.status_code == 200
    logout(client)

    with app.app_context():
        db = get_db()
        statuses = {
            row["status"]: row["count"]
            for row in db.execute(
                """SELECT status, COUNT(*) AS count
                   FROM application_subject_reviews
                   WHERE application_id = ?
                   GROUP BY status""",
                (application_id,),
            ).fetchall()
        }
    assert statuses == {"APPROVED": 1, "PENDING": 14}


def test_application_submission_notifies_every_assigned_faculty(app, client):
    login(client, "student", "1KG24CS004", "Student@123")
    submission = client.post("/api/applications/apply", json={})
    assert submission.status_code == 201

    with app.app_context():
        db = get_db()
        expected_faculty = {
            row["login_id"]
            for row in db.execute(
                "SELECT login_id FROM users WHERE role = 'FACULTY' AND is_active = 1"
            ).fetchall()
        }
        notified_faculty = {
            row["login_id"]
            for row in db.execute(
                """SELECT DISTINCT u.login_id
                   FROM notifications n
                   JOIN users u ON u.id = n.user_id
                   WHERE n.title = 'New No Due Request'
                     AND n.message LIKE '%1KG24CS004%'"""
            ).fetchall()
        }
    assert notified_faculty == expected_faculty

    for login_id in sorted(expected_faculty):
        assert login(client, "faculty", login_id, "Faculty@123").status_code == 302
        response = client.get("/dashboard/faculty/")
        assert response.status_code == 200
        assert b"New No Due Request" in response.data
        assert b"1KG24CS004" in response.data
        logout(client)


@pytest.mark.parametrize(
    ("faculty_id", "expected_subjects"),
    [
        ("FAC-CSE-01", ["Software Engineering & Project Management"]),
        ("FAC-CSE-02", ["Computer Networks", "Computer Networks Laboratory"]),
        ("FAC-CSE-03", ["Computer Networks Laboratory", "Unix System Programming"]),
        ("FAC-CSE-04", ["Theory of Computation", "Web Technology Lab"]),
        ("FAC-CSE-05", ["Web Technology Lab"]),
        ("FAC-CSE-06", ["Mini Project"]),
        ("FAC-CSE-07", ["Mini Project", "Research Methodology and IPR"]),
        ("FAC-CSE-08", ["Environmental Studies"]),
        ("FAC-CSE-09", ["National Service Scheme"]),
        ("FAC-CSE-10", ["Physical Education (PE) (Sports and Athletics)"]),
        ("FAC-CSE-11", ["Skill Lab"]),
    ],
)
def test_faculty_dashboard_displays_own_subjects(client, faculty_id, expected_subjects):
    assert login(client, "faculty", faculty_id, "Faculty@123").status_code == 302
    response = client.get("/dashboard/faculty/")
    assert response.status_code == 200
    assert b"<th>Completed Work</th>" in response.data
    for field in (
        "assignment_completed",
        "attendance_completed",
        "faculty_feedback_completed",
        "ia_marks_completed",
    ):
        assert f'name="{field}"'.encode() in response.data
    for subject_name in expected_subjects:
        assert escape(subject_name).encode() in response.data
    logout(client)


class SubjectAllocationTableParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_target_table = False
        self.current_cell = None
        self.current_row = None
        self.rows = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "table" and attributes.get("id") == "subject-faculty-allocation":
            self.in_target_table = True
        elif self.in_target_table and tag == "tr":
            self.current_row = []
        elif self.in_target_table and tag in {"th", "td"}:
            self.current_cell = []

    def handle_data(self, data):
        if self.current_cell is not None:
            self.current_cell.append(data)

    def handle_endtag(self, tag):
        if not self.in_target_table:
            return
        if tag in {"th", "td"} and self.current_cell is not None:
            self.current_row.append("".join(self.current_cell).strip())
            self.current_cell = None
        elif tag == "tr" and self.current_row is not None:
            self.rows.append(self.current_row)
            self.current_row = None
        elif tag == "table":
            self.in_target_table = False


def test_every_student_sees_identical_ordered_subject_faculty_allocation(app, client):
    expected_rows = [
        ["Subject Code", "Subject Name", "Faculty Assigned"],
        ["BCS501", "Software Engineering & Project Management", "Mrs. Vyshnavi V J"],
        ["BCS502", "Computer Networks", "Mrs. Sushmitha Suresh"],
        ["BCS502", "Computer Networks Laboratory", "Mrs. Sushmitha Suresh & Mrs. Mamatha R"],
        ["BCS503", "Theory of Computation", "Mrs. Archana N"],
        ["BCSL504", "Web Technology Lab", "Mrs. Dakshayini G R & Mrs. Archana N"],
        ["BCS515C", "Unix System Programming", "Mrs. Mamatha R"],
        ["BCS586", "Mini Project", "Mrs. Nita Meshram & Mrs. Meena G"],
        ["BRMK557", "Research Methodology and IPR", "Mrs. Meena G"],
        ["BESK508", "Environmental Studies", "Ms. S Yasaswini"],
        ["BNSK559", "National Service Scheme", "Mrs. Bindu K P"],
        ["BPEK559", "Physical Education (PE) (Sports and Athletics)", "Mrs. Kavitha K S"],
        ["—", "Skill Lab", "Mr. Hanumanth Reddy (Pygenicare)"],
    ]

    with app.app_context():
        student_ids = [
            row["login_id"]
            for row in get_db().execute(
                "SELECT login_id FROM users WHERE role = 'STUDENT' ORDER BY login_id"
            ).fetchall()
        ]

    assert student_ids
    for student_id in student_ids:
        assert login(client, "student", student_id, "Student@123").status_code == 302
        response = client.get("/dashboard/student/")
        assert response.status_code == 200

        parser = SubjectAllocationTableParser()
        parser.feed(response.get_data(as_text=True))
        assert parser.rows == expected_rows


def test_student_and_faculty_portals_with_rbac_isolation(client):
    # Landing page & Student / Faculty / Admin login pages load; Library & Office redirect to Faculty
    landing = client.get("/")
    assert landing.status_code == 200
    assert b"Student Portal" in landing.data
    assert b"Faculty Portal" in landing.data

    student_login = client.get("/login/student")
    faculty_login = client.get("/login/faculty")
    assert student_login.status_code == 200
    assert faculty_login.status_code == 200
    assert b"Demo Credentials" not in student_login.data
    assert b"Demo Credentials" not in faculty_login.data
    assert b"Student@123" not in student_login.data
    assert b"Faculty@123" not in faculty_login.data
    assert client.get("/login/library").status_code == 302
    assert "/login/faculty" in client.get("/login/library").headers["Location"]
    assert client.get("/login/office").status_code == 302
    assert "/login/faculty" in client.get("/login/office").headers["Location"]

    # Student cannot log into Faculty portal
    res = client.post("/login/faculty", data={"login_id": "1KG24CS001", "password": "Student@123"})
    assert res.status_code == 200
    assert b"Access denied" in res.data

    # Student logs into Student portal, cannot access Admin, Faculty, Library, or Office routes
    res = login(client, "student", "1KG24CS001", "Student@123")
    assert res.status_code == 302
    assert "/dashboard/student" in res.headers["Location"]
    assert client.get("/dashboard/admin/").status_code == 403
    assert client.get("/dashboard/faculty/").status_code == 403
    assert client.get("/dashboard/library/").status_code == 403
    assert client.get("/dashboard/office/").status_code == 403

    # Student cannot call department approval endpoint
    res_api = client.post("/api/applications/2/decision", json={"decision": "APPROVED"})
    assert res_api.status_code == 403
    logout(client)

    # Faculty logs in and sees Faculty, Library, and Office options under Faculty portal
    fac_login = login(client, "faculty", "FAC-CSE-01", "Faculty@123")
    assert fac_login.status_code == 302
    fac_dash = client.get("/dashboard/faculty/")
    assert fac_dash.status_code == 200
    assert b"Faculty" in fac_dash.data and b"Library" in fac_dash.data and b"Office" in fac_dash.data
    assert client.get("/dashboard/library/").status_code == 200
    assert client.get("/dashboard/office/").status_code == 200


def test_full_subject_workflow_via_unified_portal_and_certificate_generation(app, client):
    # Student 1KG24EC001 (Aditha) has all fees paid & no library dues -> ready to apply
    login(client, "student", "1KG24EC001", "Student@123")
    dash = client.get("/dashboard/student/")
    assert b"Apply for No Due Certificate" in dash.data
    assert b"NOT ELIGIBLE" in client.get("/dashboard/student/hall-ticket").data

    # Submit No Due request
    res = client.post("/api/applications/apply", json={})
    assert res.status_code == 201
    app_id = res.get_json()["application_id"]
    logout(client)

    # Library stage cannot be approved before Faculty stage approves
    login(client, "faculty", "FAC-CSE-02", "Faculty@123")
    premature = client.post(f"/api/applications/{app_id}/decision", json={"decision": "APPROVED", "stage": "LIBRARY"})
    assert premature.status_code == 400
    assert b"after Faculty approval" in premature.data
    logout(client)

    # Every mapped subject-faculty assignment must approve independently.
    review_assignments = get_subject_review_assignments(app, app_id)
    assert len(review_assignments) == 15
    co_taught_reviews = [
        review for review in review_assignments
        if review[1] == "Computer Networks Laboratory"
    ]
    assert len(co_taught_reviews) == 2
    held_review = co_taught_reviews[-1]
    for review_id, _subject_name, faculty_id in review_assignments:
        if review_id == held_review[0]:
            continue
        login(client, "faculty", faculty_id, "Faculty@123")
        review = client.post(
            f"/api/applications/{app_id}/decision",
            json={
                "decision": "APPROVED",
                "stage": "FACULTY",
                "subject_review_id": review_id,
            },
        )
        assert review.status_code == 200
        logout(client)

    with app.app_context():
        db = get_db()
        application = db.execute(
            "SELECT faculty_status, current_stage FROM no_due_applications WHERE id = ?",
            (app_id,),
        ).fetchone()
        remaining_reviews = db.execute(
            """SELECT COUNT(*) FROM application_subject_reviews
               WHERE application_id = ? AND status != 'APPROVED'""",
            (app_id,),
        ).fetchone()[0]
        assert application["faculty_status"] == "PENDING"
        assert application["current_stage"] == "FACULTY"
        assert remaining_reviews == 1
        assert db.execute(
            "SELECT COUNT(*) FROM certificates WHERE application_id = ?",
            (app_id,),
        ).fetchone()[0] == 0

    last_review_id, _, last_faculty_id = held_review
    login(client, "faculty", last_faculty_id, "Faculty@123")
    final_subject_review = client.post(
        f"/api/applications/{app_id}/decision",
        json={
            "decision": "APPROVED",
            "stage": "FACULTY",
            "subject_review_id": last_review_id,
        },
    )
    assert final_subject_review.status_code == 200
    logout(client)

    with app.app_context():
        db = get_db()
        application = db.execute(
            "SELECT faculty_status, current_stage FROM no_due_applications WHERE id = ?",
            (app_id,),
        ).fetchone()
        assert application["faculty_status"] == "APPROVED"
        assert application["current_stage"] == "LIBRARY"
        assert db.execute(
            "SELECT COUNT(*) FROM certificates WHERE application_id = ?",
            (app_id,),
        ).fetchone()[0] == 0

    # Office clearance cannot begin before the Library stage has passed.
    login(client, "faculty", "OFF-01", "Office@123")
    premature_off = client.post(f"/api/applications/{app_id}/decision", json={"decision": "APPROVED", "stage": "OFFICE"})
    assert premature_off.status_code == 400
    logout(client)

    login(client, "faculty", "LIB-01", "Lib@123")
    ok_lib = client.post(f"/api/applications/{app_id}/decision", json={"decision": "APPROVED", "stage": "LIBRARY"})
    assert ok_lib.status_code == 200
    assert ok_lib.get_json()["certificate_number"] is None
    logout(client)

    login(client, "faculty", "OFF-01", "Office@123")
    ok_off = client.post(f"/api/applications/{app_id}/decision", json={"decision": "APPROVED", "stage": "OFFICE"})
    assert ok_off.status_code == 200
    cert_num = ok_off.get_json()["certificate_number"]
    assert cert_num and cert_num.startswith("NDC-")
    logout(client)

    # Student now sees ELIGIBLE FOR HALL TICKET and valid verification
    login(client, "student", "1KG24EC001", "Student@123")
    ht = client.get("/dashboard/student/hall-ticket")
    assert b"ELIGIBLE FOR HALL TICKET" in ht.data
    dash_after = client.get("/dashboard/student/")
    assert cert_num.encode() in dash_after.data

    verify_res = client.get(f"/api/certificates/verify?cert={cert_num}")
    assert verify_res.status_code == 200
    assert verify_res.get_json()["valid"] is True


def test_library_clearance_guard_inside_faculty_portal(client):
    # Jahnavi (1KG24CS007) is at LIBRARY stage with an overdue book & Rs. 75 unpaid fine
    login(client, "faculty", "FAC-CSE-03", "Faculty@123")
    res = client.post("/api/applications/2/decision", json={"decision": "APPROVED", "stage": "LIBRARY"})
    assert res.status_code == 400
    assert b"unreturned books or unpaid library fines" in res.data

    page = client.get("/dashboard/library/?usn=1KG24CS007")
    assert b"Designing Data-Intensive Applications" in page.data

    client.post("/dashboard/library/books/2/return", follow_redirects=True)
    res_still_blocked = client.post("/api/applications/2/decision", json={"decision": "APPROVED", "stage": "LIBRARY"})
    assert res_still_blocked.status_code == 400

    client.post("/dashboard/library/books/2/pay-fine", follow_redirects=True)
    res_ok = client.post("/api/applications/2/decision", json={"decision": "APPROVED", "stage": "LIBRARY"})
    assert res_ok.status_code == 200


def test_office_clearance_guard_and_receipt_upload_flow(client):
    # Bhargav (1KG24CS003) is at OFFICE stage with unpaid Exam & Other fees
    login(client, "faculty", "FAC-CSE-02", "Faculty@123")
    blocked = client.post("/api/applications/3/decision", json={"decision": "APPROVED", "stage": "OFFICE"})
    assert blocked.status_code == 400
    assert b"unpaid mandatory college/exam fees" in blocked.data
    logout(client)

    # Bhargav uploads receipt for fee id 8 & 9
    login(client, "student", "1KG24CS003", "Student@123")
    for fid in (8, 9):
        up = client.post(
            "/dashboard/student/fees/upload",
            data={"fee_id": str(fid), "receipt": (io.BytesIO(b"%PDF-1.4 receipt"), "receipt.pdf")},
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        assert up.status_code == 200
        assert b"RECEIPT UPLOADED" in up.data
    logout(client)

    # Faculty verifies receipts in Office tab & approves Office stage -> generates certificate
    login(client, "faculty", "FAC-CSE-02", "Faculty@123")
    assert client.get("/api/receipts/8").status_code == 200
    for fid in (8, 9):
        client.post(f"/dashboard/office/fees/{fid}/verify", data={"action": "PAID"})
    res_ok = client.post("/api/applications/3/decision", json={"decision": "APPROVED", "stage": "OFFICE"})
    assert res_ok.status_code == 200
    assert res_ok.get_json()["certificate_number"] is not None


def test_rejection_mandatory_remarks_and_subject_resubmission(app, client):
    # Charucharita (1KG24EC002) is currently REJECTED by Faculty.
    login(client, "student", "1KG24EC002", "Student@123")
    ht = client.get("/dashboard/student/hall-ticket")
    assert b"NOT ELIGIBLE" in ht.data
    res = client.post("/api/applications/resubmit", json={})
    assert res.status_code == 200
    logout(client)

    subject_review_id = get_subject_review_id(app, 4, "FAC-CSE-05")
    login(client, "faculty", "FAC-CSE-05", "Faculty@123")
    no_rem = client.post(
        "/api/applications/4/decision",
        json={
            "decision": "REJECTED",
            "remarks": "",
            "stage": "FACULTY",
            "subject_review_id": subject_review_id,
        },
    )
    assert no_rem.status_code == 400
    assert b"Remarks are mandatory" in no_rem.data

    blocked = client.post(
        "/api/applications/4/decision",
        json={
            "decision": "APPROVED",
            "stage": "FACULTY",
            "subject_review_id": subject_review_id,
        },
    )
    assert blocked.status_code == 400
    assert b"Complete Assignment, Attendance, Faculty Feedback, and IA Marks" in blocked.data

    with app.app_context():
        student_id = get_db().execute(
            "SELECT student_id FROM no_due_applications WHERE id = 4"
        ).fetchone()["student_id"]
    saved = client.post(
        f"/dashboard/faculty/students/{student_id}/work-completion",
        data={
            "assignment_completed": "1",
            "attendance_completed": "1",
            "faculty_feedback_completed": "1",
        },
    )
    assert saved.status_code == 302
    with app.app_context():
        faculty_user_id = get_db().execute(
            "SELECT id FROM users WHERE login_id = 'FAC-CSE-05'"
        ).fetchone()["id"]
        completion = get_db().execute(
            """SELECT assignment_completed, attendance_completed,
                      faculty_feedback_completed, ia_marks_completed
               FROM faculty_work_completions
               WHERE student_id = ? AND faculty_profile_id = (
                   SELECT id FROM faculty_profiles WHERE user_id = ?
               )""",
            (student_id, faculty_user_id),
        ).fetchone()
        assert tuple(completion) == (1, 1, 1, 0)

    still_blocked = client.post(
        "/api/applications/4/decision",
        json={
            "decision": "APPROVED",
            "stage": "FACULTY",
            "subject_review_id": subject_review_id,
        },
    )
    assert still_blocked.status_code == 400

    saved_all = client.post(
        f"/dashboard/faculty/students/{student_id}/work-completion",
        data={
            "assignment_completed": "1",
            "attendance_completed": "1",
            "faculty_feedback_completed": "1",
            "ia_marks_completed": "1",
        },
    )
    assert saved_all.status_code == 302

    ok = client.post(
        "/api/applications/4/decision",
        json={
            "decision": "APPROVED",
            "stage": "FACULTY",
            "subject_review_id": subject_review_id,
        },
    )
    assert ok.status_code == 200
    assert ok.get_json()["faculty_status"] == "PENDING"
    assert ok.get_json()["remaining_subject_reviews"] == 14


def test_pdf_download_security_and_qr_verification(client):
    # Another student (Jahnavi) cannot download Charitha's certificate PDF
    login(client, "student", "1KG24CS007", "Student@123")
    assert client.get("/api/certificates/1/pdf").status_code == 403
    logout(client)

    # Charitha (1KG24CS001) can download her own certificate PDF
    login(client, "student", "1KG24CS001", "Student@123")
    pdf_res = client.get("/api/certificates/1/pdf")
    assert pdf_res.status_code == 200
    assert pdf_res.mimetype == "application/pdf"
    assert pdf_res.data.startswith(b"%PDF")

    ok_verify = client.get(
        "/verify/NDC-2026-CSE-00001"
        "?token=KSSEM-VER-2026-CHARITHA-A-N-1KG24CS001-0001"
    )
    assert ok_verify.status_code == 200
    assert b"VERIFIED AUTHENTIC CERTIFICATE" in ok_verify.data

    bad_verify = client.get("/verify/NDC-2026-CSE-00001?token=TAMPERED")
    assert bad_verify.status_code == 200
    assert b"VERIFICATION TOKEN MISMATCH" in bad_verify.data


def test_admin_kpis_account_crud_and_csv_reports(client):
    login(client, "admin", "ADMIN-01", "Admin@123")
    dash = client.get("/dashboard/admin/")
    assert dash.status_code == 200
    assert b"Total Students" in dash.data

    create_res = client.post(
        "/dashboard/admin/users/create",
        data={
            "role": "STUDENT",
            "login_id": "1KG24ME001",
            "name": "Vikram Hegde",
            "email": "vikram.me001@kssem.edu.in",
            "phone": "9900990099",
            "password": "Student@123",
            "department_id": "3",
            "semester": "5",
        },
        follow_redirects=True,
    )
    assert create_res.status_code == 200
    assert b"1KG24ME001" in create_res.data

    for rtype in ("eligibility", "library", "office"):
        csv_res = client.get(f"/dashboard/admin/reports/export?type={rtype}")
        assert csv_res.status_code == 200
        assert "text/csv" in csv_res.mimetype
