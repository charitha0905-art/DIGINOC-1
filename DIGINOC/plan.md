# Digital No Due Management System — Implementation Plan

## 1. Project Overview & Goals
Build a complete, modern, responsive full-stack web application (**Digital No Due Management System**) for a college to replace manual paper No Due forms and physical signatures. The system digitizes student clearance across **Faculty**, **Library**, and **Office/Accounts** departments. Only when every required department approves does the system automatically generate a tamper-verifiable **Digital No Due Certificate (PDF + QR Code)** and mark the student **Eligible for Hall Ticket** issuance.

---

## 2. Technology Stack
- **Backend Framework:** Python 3 + Flask (`app/` package with Blueprints for modular routes and APIs).
- **Frontend & UI:** Server-rendered Jinja2 templates + responsive modern CSS (Navy Blue `#0F294A`, White `#FFFFFF`, Light Blue `#EFF6FF` / `#2563EB`) + interactive vanilla JavaScript (no external CDN dependencies required for core layout, plus crisp inline SVG icons).
  - **Status Indicators:** Pending (`Yellow`), Approved (`Green`), Rejected (`Red`).
- **Database:** SQLite (`instance/nodue.db`) via Python's built-in `sqlite3` with explicit foreign keys, transactional safety, and clean repository/service helpers.
- **Authentication & Security:**
  - `werkzeug.security` (`generate_password_hash` / `check_password_hash`) for password hashing.
  - Signed HTTP-only Flask session cookies (`itsdangerous`) with strict server-side Role-Based Access Control (RBAC).
  - Server-side input validation across all routes and forms.
- **PDF & QR Code Generation:**
  - `reportlab` for formal, print-ready college **Digital No Due Certificate** PDFs.
  - `qrcode` + `pillow` for generating verifiable QR codes embedded in the PDF and verification page.
- **File Uploads (Fee Receipts):** Validated PDF/JPG/PNG receipt storage under `uploads/receipts/`, served exclusively through an authenticated download endpoint restricted to the owning student, Office staff, and Admin.
- **Testing:** `pytest` for automated unit, workflow, RBAC, PDF, and end-to-end API tests.

---

## 3. System Architecture & Role-Based Access Control (RBAC)

### 3.1 Separate Login Portals
Each role has its own dedicated login page and login identifier:
1. **Student Portal (`/login/student`)** — Login with **USN / Student ID** + Password.
2. **Faculty Portal (`/login/faculty`)** — Login with **Faculty ID** + Password.
3. **Library Portal (`/login/library`)** — Login with **Library Staff ID** + Password.
4. **Office / Accounts Portal (`/login/office`)** — Login with **Office Staff ID** + Password.
5. **Admin Portal (`/login/admin`)** — Login with **Admin ID / Email** + Password.
- **Landing Page (`/`)**: Institutional portal selector linking to all 5 login portals plus the public **Verify Certificate (`/verify`)** lookup page.

### 3.2 Security & Access Isolation Rules
- Login endpoints validate credentials, `is_active == 1`, and verify that `user.role` matches the targeted portal.
- Route decorators (`@login_required`, `@role_required(...)`) enforce role checks on both HTML dashboard routes and `/api/*` endpoints.
- Students can only view their own records, upload fee receipts, and submit/resubmit applications—they cannot alter approval statuses or generate certificates.
- Every active faculty account is assigned to every student and can view and review their requests.
- Library and Office staff can act only on their respective clearance stages.

---

## 4. Database Schema Design (SQLite)

### Core Tables
1. **`users`** — `id`, `login_id` (unique), `password_hash`, `role` (`STUDENT | FACULTY | LIBRARY | OFFICE | ADMIN`), `name`, `email`, `phone`, `is_active`, `created_at`, `updated_at`.
2. **`departments`** — `id`, `code` (unique), `name`, `created_at`.
3. **`faculty_profiles`** — `id`, `user_id` (unique FK -> `users`), `faculty_id` (unique), `department_id` (FK -> `departments`), `designation`.
4. **`student_profiles`** — `id`, `user_id` (unique FK -> `users`), `usn` (unique), `department_id` (FK -> `departments`), `semester`, `academic_year`. Legacy `assigned_faculty_id` is nullable and not used for routing or authorization.
5. **`student_faculty_assignments`** — `student_id` (FK -> `student_profiles`), `faculty_profile_id` (FK -> `faculty_profiles`), `created_at`; a unique pair links every faculty profile to every student.
6. **`no_due_applications`** — `id`, `student_id` (FK -> `student_profiles`), `academic_year`, `semester`, `overall_status` (`PENDING | APPROVED | REJECTED`), `current_stage` (`FACULTY | LIBRARY | OFFICE | COMPLETED`), `faculty_status`, `library_status`, `office_status`, `submitted_at`, `resubmitted_at`, `completed_at`, `updated_at`.
7. **`approval_history`** — `id`, `application_id` (FK -> `no_due_applications`), `stage` (`FACULTY | LIBRARY | OFFICE | SYSTEM`), `action` (`SUBMITTED | RESUBMITTED | APPROVED | REJECTED | CERTIFICATE_GENERATED`), `actor_user_id` (FK -> `users`), `remarks`, `created_at`.
8. **`departmental_dues`** — `id`, `student_id` (FK -> `student_profiles`), `title`, `amount`, `is_cleared`, `remarks`, `updated_by_id` (FK -> `users`), `updated_at`.
9. **`library_records`** — `id`, `student_id` (FK -> `student_profiles`), `book_title`, `book_code`, `isbn`, `borrowed_at`, `due_date`, `returned_at`, `fine_amount`, `fine_paid`, `status` (`BORROWED | OVERDUE | RETURNED`).
10. **`fee_records`** — `id`, `student_id` (FK -> `student_profiles`), `fee_type` (`TUITION | EXAM | OTHER`), `title`, `total_amount`, `paid_amount`, `is_mandatory`, `status` (`UNPAID | RECEIPT_UPLOADED | PAID`), `receipt_path`, `remarks`, `verified_by_id`, `verified_at`, `updated_at`.
11. **`certificates`** — `id`, `certificate_number` (unique), `application_id` (unique FK -> `no_due_applications`), `student_id` (FK -> `student_profiles`), `verification_token` (unique), `issued_at`, `is_valid`.
12. **`notifications`** — `id`, `user_id` (FK -> `users`), `title`, `message`, `category` (`SUBMISSION | FACULTY | LIBRARY | OFFICE | CERTIFICATE | HALL_TICKET`), `is_read`, `created_at`.

---

## 5. Multi-Department Workflow & Strict Business Logic

1. **Apply (`STUDENT`):** Submits request -> `current_stage = FACULTY`, all 3 department statuses = `PENDING`. Logs `SUBMITTED` and notifies the student + all active faculty assigned to that student.
2. **Faculty Verification (`FACULTY`):**
   - Checks departmental dues (`departmental_dues`). Cannot approve if uncleared departmental dues exist.
   - Approve -> `faculty_status = APPROVED`, `current_stage = LIBRARY`, notifies student + library staff.
   - Reject -> requires remarks; `faculty_status = REJECTED`, `overall_status = REJECTED`, notifies student.
3. **Library Verification (`LIBRARY`):**
   - Requires `faculty_status == APPROVED`.
   - Guard: cannot approve if any `library_records` row has `returned_at IS NULL` or (`fine_amount > 0` and `fine_paid == 0`).
   - Approve -> `library_status = APPROVED`, `current_stage = OFFICE`, notifies student + office staff.
   - Reject -> requires remarks; `library_status = REJECTED`, `overall_status = REJECTED`, notifies student.
4. **Office / Accounts Verification (`OFFICE`):**
   - Requires `library_status == APPROVED`.
   - Guard: cannot approve if any mandatory `fee_records` row has `status != 'PAID'` or `paid_amount < total_amount`.
   - Approve -> `office_status = APPROVED`, runs atomic completion check.
   - Reject -> requires remarks; `office_status = REJECTED`, `overall_status = REJECTED`, notifies student.
5. **Automatic Certificate & Hall Ticket Update (`SYSTEM`):**
   - Inside an atomic SQLite transaction, verifies `faculty_status == APPROVED AND library_status == APPROVED AND office_status == APPROVED`.
   - Only if all 3 are `APPROVED`: sets `overall_status = APPROVED`, `current_stage = COMPLETED`, issues `Certificate` (`certificate_number` + `verification_token`), logs `CERTIFICATE_GENERATED`, and sends notifications for Certificate Generated & Hall Ticket Eligibility Updated.
6. **Rejection & Resubmission:**
   - Rejected students resolve the dues/fees and click **Resubmit Application**. Only the rejected stage(s) and `overall_status` reset to `PENDING`, preserving prior approvals and logging `RESUBMITTED`.

### Hall Ticket Eligibility Rules
- Valid `Certificate` & `overall_status == APPROVED` -> `ELIGIBLE FOR HALL TICKET` (Green)
- Any department `REJECTED` -> `NOT ELIGIBLE – DUES NOT CLEARED` (Red)
- Otherwise (not applied or any pending) -> `NOT ELIGIBLE – APPROVAL PENDING` (Yellow)

---

## 6. Project Folder Structure
```text
├── app/
│   ├── __init__.py             # Flask app factory, config, blueprint registration
│   ├── db.py                   # SQLite connection, schema creation, transaction helpers
│   ├── seed.py                 # Realistic college demo data seeder
│   ├── auth.py                 # Password hashing, session management, RBAC decorators
│   ├── workflow.py             # Sequential workflow engine, clearance guards, notifications
│   ├── pdf_generator.py        # ReportLab PDF + QR code Digital No Due Certificate generator
│   └── routes/
│       ├── main.py             # Landing page, 5 login portals, logout, public /verify
│       ├── student.py          # Student dashboard, apply/resubmit, fees/receipts, library, hall ticket
│       ├── faculty.py          # Faculty dashboard, assigned students, departmental dues, approve/reject
│       ├── library.py          # Library portal, USN search, books, fines, clearance queue
│       ├── office.py           # Office portal, fee ledger, receipt verification, clearance queue
│       ├── admin.py            # Admin KPIs, CRUD accounts/depts, eligibility lists, reports, audit logs
│       └── api.py              # JSON APIs, file receipt downloads, certificate PDF & QR verification
├── static/
│   ├── css/styles.css          # Responsive Navy/White/Light Blue college UI theme
│   ├── js/app.js               # Interactive modals, notifications, search/filters, AJAX helpers
│   └── img/college-logo.svg    # College emblem
├── templates/                  # Jinja2 responsive layouts, login pages, and role dashboards
├── tests/
│   └── test_system.py          # Comprehensive pytest suite for RBAC, workflow, guards, PDF, reports
├── uploads/receipts/           # Protected receipt uploads
├── requirements.txt
└── run.py                      # Application entry point
```
