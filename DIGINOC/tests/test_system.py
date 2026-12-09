"""End-to-end pytest suite covering RBAC, unified Faculty portal (Faculty/Library/Office), workflow guards, PDF/QR, and Admin reporting."""

from __future__ import annotations

import io

import pytest

from app import create_app
from app.db import get_db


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


def test_student_assignments_are_equal_across_department_faculty(app):
    with app.app_context():
        db = get_db()
        rows = db.execute(
            """SELECT d.code AS department,
                      fp.faculty_id,
                      COUNT(*) AS student_count
               FROM student_profiles sp
               JOIN departments d ON d.id = sp.department_id
               JOIN faculty_profiles fp ON fp.id = sp.assigned_faculty_id
               JOIN users u ON u.id = sp.user_id
               WHERE u.is_active = 1
               GROUP BY d.code, fp.faculty_id
               ORDER BY d.code, fp.faculty_id"""
        ).fetchall()

        cse_counts = [row["student_count"] for row in rows if row["department"] == "CSE"]
        ece_counts = [row["student_count"] for row in rows if row["department"] == "ECE"]
        assert cse_counts
        assert ece_counts
        assert max(cse_counts) - min(cse_counts) <= 1
        assert max(ece_counts) - min(ece_counts) <= 1


def login(client, portal: str, login_id: str, password: str):
    return client.post(
        f"/login/{portal}",
        data={"login_id": login_id, "password": password},
        follow_redirects=False,
    )


def logout(client):
    return client.get("/logout", follow_redirects=False)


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


def test_full_sequential_workflow_via_faculty_portal_and_certificate_generation(client):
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
    login(client, "faculty", "FAC-ECE-01", "Faculty@123")
    premature = client.post(f"/api/applications/{app_id}/decision", json={"decision": "APPROVED", "stage": "LIBRARY"})
    assert premature.status_code == 400
    assert b"after Faculty approval" in premature.data
    logout(client)

    # Wrong faculty (FAC-CSE-01) cannot approve ECE student's Faculty stage
    login(client, "faculty", "FAC-CSE-01", "Faculty@123")
    wrong_fac = client.post(f"/api/applications/{app_id}/decision", json={"decision": "APPROVED", "stage": "FACULTY"})
    assert wrong_fac.status_code == 403
    logout(client)

    # Assigned ECE Faculty approves Faculty stage, then Library stage, then Office stage
    login(client, "faculty", "FAC-ECE-01", "Faculty@123")
    ok_fac = client.post(f"/api/applications/{app_id}/decision", json={"decision": "APPROVED", "stage": "FACULTY"})
    assert ok_fac.status_code == 200
    assert ok_fac.get_json()["certificate_number"] is None

    # Office cannot approve before Library approves
    premature_off = client.post(f"/api/applications/{app_id}/decision", json={"decision": "APPROVED", "stage": "OFFICE"})
    assert premature_off.status_code == 400

    # Library stage approves
    ok_lib = client.post(f"/api/applications/{app_id}/decision", json={"decision": "APPROVED", "stage": "LIBRARY"})
    assert ok_lib.status_code == 200
    assert ok_lib.get_json()["certificate_number"] is None

    # Office stage approves -> automatically triggers Certificate generation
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
    # Bhargav (1KG24CS002) is at OFFICE stage with unpaid Exam & Other fees
    login(client, "faculty", "FAC-CSE-02", "Faculty@123")
    blocked = client.post("/api/applications/3/decision", json={"decision": "APPROVED", "stage": "OFFICE"})
    assert blocked.status_code == 400
    assert b"unpaid mandatory college/exam fees" in blocked.data
    logout(client)

    # Bhargav uploads receipt for fee id 8 & 9
    login(client, "student", "1KG24CS002", "Student@123")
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


def test_rejection_mandatory_remarks_and_resubmission(client):
    # Charucharita (1KG24EC002) is currently REJECTED by Faculty (has uncleared lab due id 2)
    login(client, "student", "1KG24EC002", "Student@123")
    ht = client.get("/dashboard/student/hall-ticket")
    assert b"NOT ELIGIBLE" in ht.data
    res = client.post("/api/applications/resubmit", json={})
    assert res.status_code == 200
    logout(client)

    login(client, "faculty", "FAC-ECE-02", "Faculty@123")
    no_rem = client.post("/api/applications/4/decision", json={"decision": "REJECTED", "remarks": "", "stage": "FACULTY"})
    assert no_rem.status_code == 400
    assert b"Remarks are mandatory" in no_rem.data

    blocked = client.post("/api/applications/4/decision", json={"decision": "APPROVED", "stage": "FACULTY"})
    assert blocked.status_code == 400

    client.post("/dashboard/faculty/dues/2/clear")
    ok = client.post("/api/applications/4/decision", json={"decision": "APPROVED", "stage": "FACULTY"})
    assert ok.status_code == 200


def test_pdf_download_security_and_qr_verification(client):
    # Another student (Jahnavi) cannot download Charitha's certificate PDF
    login(client, "student", "1KG24CS007", "Student@123")
    assert client.get("/api/certificates/1/pdf").status_code == 403
    logout(client)

    # Charitha (1KG24CS003) can download her own certificate PDF
    login(client, "student", "1KG24CS003", "Student@123")
    pdf_res = client.get("/api/certificates/1/pdf")
    assert pdf_res.status_code == 200
    assert pdf_res.mimetype == "application/pdf"
    assert pdf_res.data.startswith(b"%PDF")

    ok_verify = client.get(
        "/verify/NDC-2026-CSE-00001"
        "?token=KSSEM-VER-2026-CHARITHA-A-N-1KG24CS003-0001"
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
            "semester": "6",
        },
        follow_redirects=True,
    )
    assert create_res.status_code == 200
    assert b"1KG24ME001" in create_res.data

    for rtype in ("eligibility", "library", "office"):
        csv_res = client.get(f"/dashboard/admin/reports/export?type={rtype}")
        assert csv_res.status_code == 200
        assert "text/csv" in csv_res.mimetype
