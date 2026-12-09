# Digital No Due Management System — Implementation Plan

## 1. Project Overview & Goals
Build a full-stack, responsive web application (**Digital No Due Management System**) that replaces paper-based No Due forms and manual signatures for a college. Students apply online for clearance across **Faculty**, **Library**, and **Office/Accounts** departments. Only when all required departments approve does the system automatically generate a tamper-verifiable **Digital No Due Certificate (PDF + QR Code)** and mark the student as **Eligible for Hall Ticket** issuance.

---

## 2. Recommended Tech Stack
- **Framework:** Next.js (App Router) with TypeScript (unified frontend + backend API routes, SSR/middleware RBAC).
- **Styling & UI:** Tailwind CSS + Lucide React icons.
  - **Color Palette:** Navy Blue (`#0F294A` / `#1E3A8A`), White (`#FFFFFF`), Light Blue (`#EFF6FF` / `#3B82F6`).
  - **Status Indicators:** Pending (`Yellow`), Approved (`Green`), Rejected (`Red`).
- **Database & ORM:** Prisma ORM + SQLite (zero-config local development; easily switchable to PostgreSQL in production).
- **Authentication & Security:**
  - `bcryptjs` for password hashing.
  - `jose` for signed HTTP-only JWT session cookies.
  - `zod` for strict input validation on all forms and API routes.
- **PDF & QR Code Generation:**
  - `pdf-lib` (or `@react-pdf/renderer`) for structured, formal college PDF certificate generation.
  - `qrcode` for generating verifiable QR codes embedded in the PDF and preview modal.
- **File Uploads (Fee Receipts):** Local upload handler storing validated PDF/JPG/PNG receipts under `uploads/receipts/` (served via an authenticated API route so student payment records remain protected).

---

## 3. System Architecture & Role-Based Access Control (RBAC)

### 3.1 Separate Login Portals
Each role has its own dedicated login route and login identifier:
1. **Student Portal (`/login/student`)** — Login with **USN / Student ID** + Password.
2. **Faculty Portal (`/login/faculty`)** — Login with **Faculty ID** + Password.
3. **Library Portal (`/login/library`)** — Login with **Library Staff ID** + Password.
4. **Office / Accounts Portal (`/login/office`)** — Login with **Office Staff ID** + Password.
5. **Admin Portal (`/login/admin`)** — Login with **Admin ID / Email** + Password.
- **Landing Page (`/`)**: Clean institutional portal selector linking to the 5 login pages plus a public **Verify Certificate (`/verify`)** tool.

### 3.2 Security & Isolation Rules
- Login endpoints validate both credentials **and** that the user's `role` matches the portal being used, and `isActive === true`.
- Next.js Middleware protects `/dashboard/student/*`, `/dashboard/faculty/*`, `/dashboard/library/*`, `/dashboard/office/*`, and `/dashboard/admin/*` by verifying the JWT cookie and role.
- Every API route re-verifies the session and role server-side (never trusting client state).
- Students can only view/modify their own profile, receipts, and application; they have **no** endpoint to alter approval statuses or generate certificates directly.

---

## 4. Database Schema Design (Prisma)

### Core Models
1. **`User`**
   - `id`, `loginId` (unique: USN, Faculty ID, Staff ID, or Admin ID), `passwordHash`, `role` (`STUDENT | FACULTY | LIBRARY | OFFICE | ADMIN`), `name`, `email`, `phone`, `isActive`, `createdAt`, `updatedAt`.
2. **`Department`**
   - `id`, `code` (e.g., `CSE`, `ECE`, `ME`), `name`, `createdAt`.
3. **`StudentProfile`**
   - `id`, `userId` (unique FK -> User), `usn` (unique), `departmentId` (FK -> Department), `semester` (Int), `academicYear` (String), `assignedFacultyId` (FK -> FacultyProfile).
4. **`FacultyProfile`**
   - `id`, `userId` (unique FK -> User), `facultyId` (unique), `departmentId` (FK -> Department), `designation`.
5. **`NoDueApplication`**
   - `id`, `studentId` (FK -> StudentProfile), `academicYear`, `semester`
   - `overallStatus` (`PENDING | APPROVED | REJECTED`)
   - `currentStage` (`FACULTY | LIBRARY | OFFICE | COMPLETED`)
   - `facultyStatus` (`PENDING | APPROVED | REJECTED`)
   - `libraryStatus` (`PENDING | APPROVED | REJECTED`)
   - `officeStatus` (`PENDING | APPROVED | REJECTED`)
   - `submittedAt`, `resubmittedAt`, `completedAt`, `updatedAt`.
6. **`ApprovalHistory` (Audit Log)**
   - `id`, `applicationId` (FK -> NoDueApplication), `stage` (`FACULTY | LIBRARY | OFFICE | SYSTEM`), `action` (`SUBMITTED | RESUBMITTED | APPROVED | REJECTED | CERTIFICATE_GENERATED`), `actorUserId` (FK -> User), `remarks` (nullable, mandatory on rejection), `createdAt`.
7. **`LibraryRecord`**
   - `id`, `studentId` (FK -> StudentProfile), `bookTitle`, `bookCode`, `isbn`, `borrowedAt`, `dueDate`, `returnedAt` (nullable), `fineAmount` (Decimal/Float), `finePaid` (Boolean), `status` (`BORROWED | OVERDUE | RETURNED`).
8. **`FeeRecord`**
   - `id`, `studentId` (FK -> StudentProfile), `feeType` (`TUITION | EXAM | OTHER`), `title`, `totalAmount`, `paidAmount`, `status` (`UNPAID | RECEIPT_UPLOADED | PAID`), `receiptPath` (nullable), `verifiedById` (nullable FK -> User), `verifiedAt` (nullable), `updatedAt`.
9. **`Certificate`**
   - `id`, `certificateNumber` (unique, e.g., `NDC-2026-CSE-00042`), `applicationId` (unique FK -> NoDueApplication), `studentId` (FK -> StudentProfile), `verificationToken` (unique cryptographic hash), `issuedAt`, `isValid` (Boolean).
10. **`Notification`**
    - `id`, `userId` (FK -> User), `title`, `message`, `category` (`SUBMISSION | FACULTY | LIBRARY | OFFICE | CERTIFICATE | HALL_TICKET`), `isRead` (Boolean), `createdAt`.

---

## 5. Multi-Department Workflow & Strict Business Logic

### 5.1 Sequential Approval Pipeline
1. **Apply (`STUDENT`):** Student clicks **Apply for No Due Certificate** on their dashboard. System creates `NoDueApplication` with `currentStage = FACULTY` and all 3 department statuses `PENDING`. Sends notifications to the student and every active faculty member assigned to them.
2. **Faculty Verification (`FACULTY`):**
   - Any assigned faculty member can review student details and departmental dues.
   - **Approve:** Sets `facultyStatus = APPROVED`, advances `currentStage = LIBRARY`, notifies student & library staff.
   - **Reject:** Requires non-empty `remarks`. Sets `facultyStatus = REJECTED`, `overallStatus = REJECTED`, notifies student.
3. **Library Verification (`LIBRARY`):**
   - Available once `facultyStatus === APPROVED`.
   - Server enforces guard: Library **cannot** approve if the student has any unreturned `LibraryRecord` (`returnedAt === null`) or unpaid fine (`fineAmount > 0 && !finePaid`).
   - **Approve:** Sets `libraryStatus = APPROVED`, advances `currentStage = OFFICE`, notifies student & office staff.
   - **Reject:** Requires `remarks`. Sets `libraryStatus = REJECTED`, `overallStatus = REJECTED`, notifies student.
4. **Office / Accounts Verification (`OFFICE`):**
   - Available once `libraryStatus === APPROVED`.
   - Server enforces guard: Office **cannot** approve if any mandatory `FeeRecord` has `status !== PAID` or `paidAmount < totalAmount`.
   - **Approve:** Sets `officeStatus = APPROVED`, triggers **Completion Check**.
   - **Reject:** Requires `remarks`. Sets `officeStatus = REJECTED`, `overallStatus = REJECTED`, notifies student.
5. **Automatic Certificate & Hall Ticket Update (`SYSTEM`):**
   - Inside a database transaction, whenever an approval completes, the server checks:
     `facultyStatus === APPROVED && libraryStatus === APPROVED && officeStatus === APPROVED`.
   - Only if **all three** are `APPROVED`:
     - Marks `overallStatus = APPROVED`, `currentStage = COMPLETED`, `completedAt = now()`.
     - Creates `Certificate` with unique `certificateNumber` and `verificationToken`.
     - Logs `CERTIFICATE_GENERATED` in `ApprovalHistory`.
     - Sends notifications for **Final No Due Certificate Generated** and **Hall Ticket Eligibility Updated**.
6. **Rejection & Resubmission Loop:**
   - If any department rejects, the student resolves the issue (e.g., returns overdue book, pays fine, or uploads missing fee receipt) and clicks **Resubmit Application**.
   - Only the rejected stage (and `overallStatus`) resets to `PENDING`, preserving prior approvals and recording `RESUBMITTED` in `ApprovalHistory`.

### 5.2 Hall Ticket Eligibility Rules
Computed authoritatively from application & certificate state:
- **Certificate issued (`overallStatus === APPROVED` & valid `Certificate` exists):**
  -> `ELIGIBLE FOR HALL TICKET` (Green)
- **Any department rejected (`overallStatus === REJECTED`):**
  -> `NOT ELIGIBLE – DUES NOT CLEARED` (Red)
- **Not applied or any stage still pending:**
  -> `NOT ELIGIBLE – APPROVAL PENDING` (Yellow)

---

## 6. Module & UI Specifications

### 6.1 Shared Layout & UX
- Responsive sidebar layout (collapsible drawer on mobile/tablet, fixed sidebar on desktop).
- Top bar with user role badge, notification bell (unread count + dropdown), and logout button.
- Consistent card grids, progress bars, sortable/searchable tables, and Yellow/Green/Red status pills.

### 6.2 Student Dashboard (`/dashboard/student`)
- **Profile Summary Card:** Student Name, USN, Department, Semester, and Academic Year. Any active faculty member in the department may review the student.
- **Approval Progress Stepper:** Visual 3-step tracker (Faculty -> Library -> Office) + overall progress percentage bar.
- **Department Status Cards:** Faculty Approval Status, Library Due Status, Office Fee Due Status (with rejection remarks displayed clearly if rejected).
- **Primary CTA:** Prominent **Apply for No Due Certificate** button (or **Resubmit Application** when rejected, **Download No Due Certificate PDF** when approved).
- **Sub-pages:**
  - **My Fees & Receipts:** View Tuition/Exam/Other fee breakdown, total outstanding, upload payment receipt.
  - **Library Status:** View borrowed/returned books and any pending fines.
  - **Hall Ticket Eligibility:** Dedicated status panel showing exact eligibility message and requirements checklist.
  - **Approval History & Notifications:** Full timeline of actions with timestamps and remarks.

### 6.3 Faculty Dashboard (`/dashboard/faculty`)
- **Assigned Students Overview:** Search by USN/Name, filter by Pending / Approved / Rejected.
- **Verification Workspace:** Any assigned faculty member can view the student profile, academic details, and departmental dues checklist.
- **Actions:** **Approve** or **Reject** (modal requiring remarks).
- **History Tab:** View all past approvals/rejections with timestamps and remarks.

### 6.4 Library Management Module (`/dashboard/library`)
- **Student Lookup:** Search any student by USN or Student ID.
- **Borrowing & Fines Manager:**
  - Issue / view borrowed books (`bookTitle`, `bookCode`, `borrowedAt`, `dueDate`).
  - Mark book as returned; auto-calculate overdue fine (configurable daily rate, e.g., ₹5/day overdue).
  - Mark fine as paid.
- **No Due Clearance Queue:** View requests awaiting Library verification; Approve (enabled only when all books are returned & fines paid) or Reject with remarks.

### 6.5 Office & Fees Management Module (`/dashboard/office`)
- **Student Fee Ledger:** Search by USN; view Tuition Fee, Examination Fee, Other College Fees, and **Total Outstanding Amount**.
- **Receipt Verification & Payment Updates:** View uploaded receipts, mark payments as verified/paid or reject invalid receipts, add/adjust fee items.
- **No Due Clearance Queue:** View requests awaiting Office verification; Approve (enabled only when outstanding balance is `0` and all required fees are `PAID`) or Reject with remarks.

### 6.6 Admin Dashboard & Reports (`/dashboard/admin`)
- **KPI Summary Cards:**
  - Total Students
  - Total No Due Applications
  - Approved Applications
  - Pending Applications
  - Rejected Applications
  - Students Eligible for Hall Tickets
  - Students with Pending Library Dues
  - Students with Pending Office Fees
- **Management Modules:**
  - **Users & Accounts:** Create, edit, activate/deactivate Student, Faculty, Library Staff, and Office Staff accounts.
  - **Departments & Faculty Review Access:** Manage departments; every active faculty account is assigned to every student and may review any request.
  - **Applications Monitor & Audit Log:** Inspect every application, its current stage, and full approval history.
  - **Hall Ticket Eligibility List & Reports:** Filter eligible vs. non-eligible students, export CSV/PDF reports.

### 6.7 Digital No Due Certificate PDF & QR Verification
- **PDF Endpoint (`GET /api/certificates/[id]/pdf`):**
  - Renders an official college-styled PDF containing:
    - College Name, Emblem/Logo, Header
    - Title: `DIGITAL NO DUE CERTIFICATE`
    - Student Name, USN, Department, Semester, Academic Year
    - Faculty Approval Status (`APPROVED` + Approver & Date)
    - Library Clearance Status (`APPROVED` + Approver & Date)
    - Office/Accounts Clearance Status (`APPROVED` + Approver & Date)
    - Exact Required Statement: *"This is to certify that the above-mentioned student has cleared all the required academic, library, and financial dues of the institution and is eligible for Hall Ticket issuance."*
    - Date of Issue, Unique Certificate ID, and embedded **QR Code** pointing to `/verify/[certificateNumber]?token=[verificationToken]`.
- **Public Verification Page (`/verify` & `/verify/[certificateNumber]`):**
  - Displays verified student & clearance details when valid, or an invalid/revoked warning if tampered.

---

## 7. Project Folder Structure
```text
├── prisma/
│   ├── schema.prisma
│   └── seed.ts                 # Demo departments, admin, staff, faculty, students, fees, library records
├── public/
│   └── college-logo.svg        # Institutional logo for UI and PDF certificates
├── uploads/
│   └── receipts/               # Stored fee payment receipts
├── src/
│   ├── app/
│   │   ├── page.tsx            # Portal selector + verification link
│   │   ├── verify/             # Public QR certificate verification pages
│   │   ├── login/
│   │   │   ├── student/page.tsx
│   │   │   ├── faculty/page.tsx
│   │   │   ├── library/page.tsx
│   │   │   ├── office/page.tsx
│   │   │   └── admin/page.tsx
│   │   ├── dashboard/
│   │   │   ├── student/        # Student dashboard, fees, library view, hall ticket
│   │   │   ├── faculty/        # Faculty queue & history
│   │   │   ├── library/        # Book records, fines, clearance queue
│   │   │   ├── office/         # Fee ledger, receipt verification, clearance queue
│   │   │   └── admin/          # KPIs, user/dept CRUD, reports, audit logs
│   │   └── api/
│   │       ├── auth/           # login, logout, me
│   │       ├── applications/   # apply, resubmit, list, detail, approve/reject
│   │       ├── library/        # search student, borrow/return, fine payment
│   │       ├── office/         # fee records, receipt upload, verify payment
│   │       ├── certificates/   # PDF generation, verification lookup
│   │       ├── notifications/  # fetch & mark read
│   │       └── admin/          # users, departments, assignments, stats, reports
│   ├── components/             # Shared Sidebar, StatusBadge, Stepper, NotificationBell, DataTable
│   ├── lib/
│   │   ├── auth.ts             # JWT sign/verify, password hashing, session helpers
│   │   ├── prisma.ts           # Prisma client singleton
│   │   ├── workflow.ts         # Stage transitions, clearance guards, certificate trigger
│   │   ├── pdf.ts              # PDF + QR generator
│   │   └── validators.ts       # Zod schemas
│   └── middleware.ts           # Route-level RBAC protection
└── package.json
```

---

## 8. Phased Implementation Plan

### Phase 1: Project Setup & Database Foundation
1. Initialize Next.js (TypeScript, Tailwind CSS, ESLint) in the project workspace.
2. Install dependencies (`prisma`, `@prisma/client`, `bcryptjs`, `jose`, `zod`, `lucide-react`, `pdf-lib`, `qrcode`).
3. Author `prisma/schema.prisma` with all 10 models and run initial migration.
4. Build `prisma/seed.ts` with realistic sample college data (Departments, Admin, Faculty, Library/Office staff, Students in various clearance states, Books, Fees) for immediate testing.

### Phase 2: Authentication & RBAC Infrastructure
1. Implement `src/lib/auth.ts` (JWT session cookies, `requireRole()` helper) and `src/middleware.ts`.
2. Create `/api/auth/login`, `/api/auth/logout`, `/api/auth/me`.
3. Build the institutional landing page (`/`) and the 5 dedicated login pages (`/login/student`, `/login/faculty`, `/login/library`, `/login/office`, `/login/admin`) with college branding.

### Phase 3: Core Workflow Engine & Notifications
1. Implement `src/lib/workflow.ts` encapsulating:
   - Application submission & resubmission.
   - Stage-order validation (`FACULTY -> LIBRARY -> OFFICE`).
   - Library due/fine clearance check & Office outstanding fee clearance check.
   - Atomic transaction to issue `Certificate` only when all 3 departments approve.
   - Automatic `ApprovalHistory` audit entry + `Notification` creation on every state change.
2. Build `/api/applications/*` and `/api/notifications/*`.

### Phase 4: Department Modules & Dashboards
1. **Shared Dashboard Shell:** Responsive Navy/White/Light Blue sidebar layout + live Notification Bell.
2. **Student Dashboard:** Profile, progress stepper, status badges, Apply/Resubmit flow, Fee receipt upload, Library view, Hall Ticket Eligibility module.
3. **Faculty Dashboard:** Assigned students list, USN search, Approve/Reject with mandatory remarks, Approval History.
4. **Library Module:** Book borrowing/return CRUD, overdue fine calculation, fine payment tracking, Library approval queue.
5. **Office & Fees Module:** Fee breakdown (Tuition, Exam, Other), receipt upload/verification API, payment status updates, Office approval queue.

### Phase 5: PDF Certificate Generation & QR Verification
1. Build `src/lib/pdf.ts` using `pdf-lib` + `qrcode` to generate the formatted **DIGITAL NO DUE CERTIFICATE** with college logo, all required fields, certification statement, unique Certificate ID, and QR code.
2. Create `GET /api/certificates/[id]/pdf` (restricted to the owning student or Admin).
3. Build public `/verify` and `/verify/[certificateNumber]` pages + `GET /api/certificates/verify`.

### Phase 6: Admin Console & Reporting
1. Build Admin KPI dashboard with all 8 required counts/metrics.
2. Implement CRUD interfaces for Students, Faculty, Library/Office staff, Departments, and Faculty-Student assignments.
3. Build searchable/filterable reports (Eligible vs. Non-Eligible students, Pending Library/Office dues) with CSV download + Audit Log viewer.

### Phase 7: Verification & Polish
1. Test all 13 business logic rules end-to-end (including verifying students cannot self-approve/generate certificates, rejections block certificates and Hall Ticket eligibility, and resubmission works cleanly).
2. Verify responsive layout across desktop, tablet, and mobile viewports.
3. Run TypeScript typecheck, production build (`npm run build`), and end-to-end smoke tests across all 5 portals.
