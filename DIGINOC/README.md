# Digital No Due Management System — KSSEM

A full-stack, responsive college web application built with **Python (Flask)**, **SQLite**, **ReportLab**, and **QRCode** for **KS School of Engineering and Management** to digitize the No Due Certificate clearance workflow.

## Portal Structure
- **Student Portal (`/login/student`):** Log in with USN (e.g., `1KG24CS001`) to apply for No Due Certificate, upload fee receipts, view Library/Faculty/Office statuses, check Hall Ticket eligibility, and download the PDF certificate.
- **Faculty Portal (`/login/faculty`):** Unified staff login for Faculty, Library, and Office accounts. Each faculty member receives student requests and must approve every assigned subject; both faculty listed for a co-taught subject must approve. Library and Office clearances follow after all subject approvals, then the certificate is issued.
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
| Student | `/login/student` | `1KG24CS001` | `Student@123` | Charitha A N - Approved & Certified |
| Student | `/login/student` | `1KG24CS002` | `Student@123` | Jahnavi N V - Pending at Library |
| Student | `/login/student` | `1KG24CS003` | `Student@123` | Bhargav M Thota - Pending at Office |
| Student | `/login/student` | `1KG24EC001` | `Student@123` | Aditha D Shetty - Ready to Apply |
| Student | `/login/student` | `1KG24EC002` | `Student@123` | Charucharita M P - Rejected by Faculty |
| Faculty | `/login/faculty` | `FAC-CSE-01` | `Faculty@123` | Mrs. Vyshnavi V J |
| Faculty | `/login/faculty` | `FAC-CSE-02` | `Faculty@123` | Mrs. Sushmitha Suresh |
| Faculty | `/login/faculty` | `FAC-CSE-03` | `Faculty@123` | Mrs. Mamatha R |
| Faculty | `/login/faculty` | `FAC-CSE-04` | `Faculty@123` | Mrs. Archana N |
| Faculty | `/login/faculty` | `FAC-CSE-05` | `Faculty@123` | Mrs. Dakshayini G R |
| Faculty | `/login/faculty` | `FAC-CSE-06` | `Faculty@123` | Mrs. Nita Meshram |
| Faculty | `/login/faculty` | `FAC-CSE-07` | `Faculty@123` | Mrs. Meena G |
| Faculty | `/login/faculty` | `FAC-CSE-08` | `Faculty@123` | Ms. S Yasaswini |
| Faculty | `/login/faculty` | `FAC-CSE-09` | `Faculty@123` | Mrs. Bindu K P |
| Faculty | `/login/faculty` | `FAC-CSE-10` | `Faculty@123` | Mrs. Kavitha K S |
| Faculty | `/login/faculty` | `FAC-CSE-11` | `Faculty@123` | Mr. Hanumanth Reddy (Pygenicare) |
| Library | `/login/faculty` | `LIB-01` | `Lib@123` | Library clearance |
| Office | `/login/faculty` | `OFF-01` | `Office@123` | Fee verification and clearance |
| Admin | `/login/admin` | `ADMIN-01` | `Admin@123` | System Administrator Console |
