"""Database migrations and encryption of sensitive fields."""

from __future__ import annotations

from app.db import get_db
from app.encryption import decrypt_field, encrypt_field


def migrate_to_encrypted_fields() -> None:
    """
    Migrate database to store sensitive fields encrypted.
    Idempotent: runs only if columns aren't already encrypted marked.
    """
    db = get_db()

    # Check if migration has already run by looking for encryption markers
    cursor = db.execute("PRAGMA table_info(users)")
    columns = {row[1] for row in cursor.fetchall()}

    # If encrypted columns already exist, skip migration
    if "phone_encrypted" in columns:
        return

    # Add encrypted field columns if they don't exist
    db.execute(
        """
        ALTER TABLE users ADD COLUMN email_encrypted TEXT DEFAULT NULL;
    """
    )
    db.execute(
        """
        ALTER TABLE users ADD COLUMN phone_encrypted TEXT DEFAULT NULL;
    """
    )

    # Encrypt existing data
    users = db.execute("SELECT id, email, phone FROM users WHERE email IS NOT NULL OR phone IS NOT NULL").fetchall()

    for user in users:
        user_id = user["id"]
        email_enc = encrypt_field(user["email"]) if user["email"] else None
        phone_enc = encrypt_field(user["phone"]) if user["phone"] else None

        db.execute(
            "UPDATE users SET email_encrypted = ?, phone_encrypted = ? WHERE id = ?",
            (email_enc, phone_enc, user_id),
        )

    db.commit()


def decrypt_user_data(user_row: dict) -> dict:
    """
    Decrypt sensitive fields from a user database row.
    Returns a new dict with decrypted values in the same keys.
    """
    decrypted = dict(user_row)

    # Decrypt email_encrypted field
    if user_row.get("email_encrypted"):
        decrypted["email"] = decrypt_field(user_row["email_encrypted"])
    elif user_row.get("email"):
        decrypted["email"] = user_row["email"]

    # Decrypt phone_encrypted field
    if user_row.get("phone_encrypted"):
        decrypted["phone"] = decrypt_field(user_row["phone_encrypted"])
    elif user_row.get("phone"):
        decrypted["phone"] = user_row["phone"]

    return decrypted
