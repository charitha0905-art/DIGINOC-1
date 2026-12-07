# Digital No Due Management System — KSSEM

A full-stack, responsive college web application built with **Python (Flask)**, **SQLite**, **ReportLab**, and **QRCode** for **KS School of Engineering and Management** to digitize the No Due Certificate clearance workflow.

## Portal Structure
- **Student Portal (`/login/student`):** Log in with USN (e.g., `1KG24CS001`) to apply for No Due Certificate, upload fee receipts, view Library/Faculty/Office statuses, check Hall Ticket eligibility, and download the PDF certificate.
- **Faculty Portal (`/login/faculty`):** Unified staff portal containing tabs/options for **Faculty** (assigned students & departmental dues), **Library** (borrowed books, overdue fines, Library clearance), **Office** (tuition/exam/other fees, receipt verification, Office clearance), and **Approval History**.
- **Public Verification (`/verify`):** QR code and Certificate ID authenticity checker.

## Quick Start

```powershell
.\.venv\Scripts\python.exe run.py
```

Open `http://127.0.0.1:5000` in your browser.

## Run Automated Tests

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

## Demo Login Credentials (Pre-seeded)

| Portal | URL | Login ID | Password | Notes |
| --- | --- | --- | --- | --- |
| Student | `/login/student` | `1KG24CS001` | `Student@123` | Approved & Certified (PDF + Hall Ticket Eligible) |
| Student | `/login/student` | `1KG24CS002` | `Student@123` | Pending at Library (Overdue book + Rs. 75 fine) |
| Student | `/login/student` | `1KG24CS003` | `Student@123` | Pending at Office (Unpaid Exam & Other fees) |
| Student | `/login/student` | `1KG24EC001` | `Student@123` | Ready to click **Apply for No Due Certificate** |
| Student | `/login/student` | `1KG24EC002` | `Student@123` | Rejected by Faculty (Lab due -> Resubmit flow) |
| Faculty | `/login/faculty` | `FAC-CSE-01` | `Faculty@123` | CSE Faculty (includes Faculty, Library & Office options) |
| Faculty | `/login/faculty` | `FAC-ECE-01` | `Faculty@123` | ECE Faculty (includes Faculty, Library & Office options) |
| Admin | `/login/admin` | `ADMIN-01` | `Admin@123` | System Administrator Console |
