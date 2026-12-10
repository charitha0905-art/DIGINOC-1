"""SQLite database connection, schema initialization, and query helpers."""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Iterator

from flask import current_app, g


def utc_now_iso() -> str:
    """Return current UTC timestamp formatted consistently for SQLite storage."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def get_db_path() -> str:
    """Resolve the active SQLite database path from Flask app config."""
    return current_app.config["DATABASE_PATH"]


def get_db() -> sqlite3.Connection:
    """Return the per-request SQLite connection with row factory and FK enforcement."""
    if "db" not in g:
        db_path = get_db_path()
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        conn = sqlite3.connect(db_path, detect_types=sqlite3.PARSE_DECLTYPES)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        g.db = conn
    return g.db


def close_db(_exc: BaseException | None = None) -> None:
    """Close the per-request database connection at teardown."""
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


@contextmanager
def transaction(conn: sqlite3.Connection | None = None) -> Iterator[sqlite3.Connection]:
    """Execute a database block atomically inside an explicit SQLite transaction."""
    db = conn or get_db()
    try:
        db.execute("BEGIN IMMEDIATE;")
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    login_id TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('STUDENT', 'FACULTY', 'LIBRARY', 'OFFICE', 'ADMIN')),
    name TEXT NOT NULL,
    email TEXT,
    email_encrypted TEXT,
    phone TEXT,
    phone_encrypted TEXT,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS departments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS faculty_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
    faculty_id TEXT NOT NULL UNIQUE,
    department_id INTEGER NOT NULL REFERENCES departments(id),
    designation TEXT NOT NULL DEFAULT 'Assistant Professor'
);

CREATE TABLE IF NOT EXISTS student_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
    usn TEXT NOT NULL UNIQUE,
    department_id INTEGER NOT NULL REFERENCES departments(id),
    semester INTEGER NOT NULL CHECK (semester BETWEEN 1 AND 8),
    academic_year TEXT NOT NULL,
    assigned_faculty_id INTEGER REFERENCES faculty_profiles(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS student_faculty_assignments (
    student_id INTEGER NOT NULL REFERENCES student_profiles(id) ON DELETE CASCADE,
    faculty_profile_id INTEGER NOT NULL REFERENCES faculty_profiles(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (student_id, faculty_profile_id)
);

DROP TRIGGER IF EXISTS assign_all_faculty_to_new_student;
CREATE TRIGGER assign_all_faculty_to_new_student
AFTER INSERT ON student_profiles
BEGIN
    INSERT OR IGNORE INTO student_faculty_assignments (student_id, faculty_profile_id)
    SELECT NEW.id, fp.id
    FROM faculty_profiles fp
    JOIN users u ON u.id = fp.user_id
    WHERE u.is_active = 1;
END;

DROP TRIGGER IF EXISTS assign_new_faculty_to_all_students;
CREATE TRIGGER assign_new_faculty_to_all_students
AFTER INSERT ON faculty_profiles
BEGIN
    INSERT OR IGNORE INTO student_faculty_assignments (student_id, faculty_profile_id)
    SELECT sp.id, NEW.id
    FROM student_profiles sp
    JOIN users u ON u.id = NEW.user_id
    WHERE u.is_active = 1;
END;

CREATE TABLE IF NOT EXISTS no_due_applications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL UNIQUE REFERENCES student_profiles(id) ON DELETE CASCADE,
    academic_year TEXT NOT NULL,
    semester INTEGER NOT NULL,
    overall_status TEXT NOT NULL CHECK (overall_status IN ('PENDING', 'APPROVED', 'REJECTED')),
    current_stage TEXT NOT NULL CHECK (current_stage IN ('FACULTY', 'LIBRARY', 'OFFICE', 'COMPLETED')),
    faculty_status TEXT NOT NULL CHECK (faculty_status IN ('PENDING', 'APPROVED', 'REJECTED')),
    library_status TEXT NOT NULL CHECK (library_status IN ('PENDING', 'APPROVED', 'REJECTED')),
    office_status TEXT NOT NULL CHECK (office_status IN ('PENDING', 'APPROVED', 'REJECTED')),
    submitted_at TEXT NOT NULL,
    resubmitted_at TEXT,
    completed_at TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS application_subject_reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    application_id INTEGER NOT NULL REFERENCES no_due_applications(id) ON DELETE CASCADE,
    subject_code TEXT NOT NULL,
    subject_name TEXT NOT NULL,
    faculty_profile_id INTEGER NOT NULL REFERENCES faculty_profiles(id),
    status TEXT NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'APPROVED', 'REJECTED')),
    remarks TEXT NOT NULL DEFAULT '',
    reviewed_by_user_id INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL,
    reviewed_at TEXT,
    UNIQUE (application_id, subject_code, subject_name, faculty_profile_id)
);

CREATE TABLE IF NOT EXISTS approval_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    application_id INTEGER NOT NULL REFERENCES no_due_applications(id) ON DELETE CASCADE,
    stage TEXT NOT NULL CHECK (stage IN ('FACULTY', 'LIBRARY', 'OFFICE', 'SYSTEM', 'STUDENT')),
    action TEXT NOT NULL CHECK (action IN ('SUBMITTED', 'RESUBMITTED', 'APPROVED', 'REJECTED', 'CERTIFICATE_GENERATED')),
    actor_user_id INTEGER NOT NULL REFERENCES users(id),
    remarks TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS departmental_dues (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL REFERENCES student_profiles(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    amount REAL NOT NULL DEFAULT 0.0,
    is_cleared INTEGER NOT NULL DEFAULT 0,
    remarks TEXT NOT NULL DEFAULT '',
    updated_by_id INTEGER REFERENCES users(id),
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS faculty_work_completions (
    student_id INTEGER NOT NULL REFERENCES student_profiles(id) ON DELETE CASCADE,
    faculty_profile_id INTEGER NOT NULL REFERENCES faculty_profiles(id) ON DELETE CASCADE,
    assignment_completed INTEGER NOT NULL DEFAULT 0 CHECK (assignment_completed IN (0, 1)),
    attendance_completed INTEGER NOT NULL DEFAULT 0 CHECK (attendance_completed IN (0, 1)),
    faculty_feedback_completed INTEGER NOT NULL DEFAULT 0 CHECK (faculty_feedback_completed IN (0, 1)),
    ia_marks_completed INTEGER NOT NULL DEFAULT 0 CHECK (ia_marks_completed IN (0, 1)),
    updated_by_user_id INTEGER NOT NULL REFERENCES users(id),
    updated_at TEXT NOT NULL,
    PRIMARY KEY (student_id, faculty_profile_id)
);

CREATE TABLE IF NOT EXISTS library_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL REFERENCES student_profiles(id) ON DELETE CASCADE,
    book_title TEXT NOT NULL,
    book_code TEXT NOT NULL,
    isbn TEXT NOT NULL DEFAULT '',
    borrowed_at TEXT NOT NULL,
    due_date TEXT NOT NULL,
    returned_at TEXT,
    fine_amount REAL NOT NULL DEFAULT 0.0,
    fine_paid INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL CHECK (status IN ('BORROWED', 'OVERDUE', 'RETURNED'))
);

CREATE TABLE IF NOT EXISTS fee_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL REFERENCES student_profiles(id) ON DELETE CASCADE,
    fee_type TEXT NOT NULL CHECK (fee_type IN ('TUITION', 'EXAM', 'OTHER')),
    title TEXT NOT NULL,
    total_amount REAL NOT NULL,
    paid_amount REAL NOT NULL DEFAULT 0.0,
    is_mandatory INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL CHECK (status IN ('UNPAID', 'RECEIPT_UPLOADED', 'PAID')),
    receipt_path TEXT,
    remarks TEXT NOT NULL DEFAULT '',
    verified_by_id INTEGER REFERENCES users(id),
    verified_at TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS certificates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    certificate_number TEXT NOT NULL UNIQUE,
    application_id INTEGER NOT NULL UNIQUE REFERENCES no_due_applications(id) ON DELETE CASCADE,
    student_id INTEGER NOT NULL UNIQUE REFERENCES student_profiles(id) ON DELETE CASCADE,
    verification_token TEXT NOT NULL UNIQUE,
    issued_at TEXT NOT NULL,
    is_valid INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    category TEXT NOT NULL CHECK (category IN ('SUBMISSION', 'FACULTY', 'LIBRARY', 'OFFICE', 'CERTIFICATE', 'HALL_TICKET')),
    is_read INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_users_role ON users(role);
CREATE INDEX IF NOT EXISTS idx_students_usn ON student_profiles(usn);
CREATE INDEX IF NOT EXISTS idx_student_faculty_faculty ON student_faculty_assignments(faculty_profile_id, student_id);
CREATE INDEX IF NOT EXISTS idx_apps_status ON no_due_applications(overall_status, current_stage);
CREATE INDEX IF NOT EXISTS idx_subject_reviews_faculty_status ON application_subject_reviews(faculty_profile_id, status, application_id);
CREATE INDEX IF NOT EXISTS idx_history_app ON approval_history(application_id);
CREATE INDEX IF NOT EXISTS idx_lib_student ON library_records(student_id);
CREATE INDEX IF NOT EXISTS idx_fee_student ON fee_records(student_id);
CREATE INDEX IF NOT EXISTS idx_notif_user ON notifications(user_id, is_read);
"""


def init_db() -> None:
    """Create all database tables and indexes if they do not exist."""
    db = get_db()
    db.executescript(SCHEMA_SQL)
    db.execute(
        """INSERT OR IGNORE INTO student_faculty_assignments (student_id, faculty_profile_id)
           SELECT sp.id, fp.id
           FROM student_profiles sp
           CROSS JOIN faculty_profiles fp
           JOIN users u ON u.id = fp.user_id
           WHERE u.is_active = 1"""
    )
    db.commit()
