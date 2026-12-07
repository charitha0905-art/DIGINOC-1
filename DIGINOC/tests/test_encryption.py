"""Tests for data encryption functionality."""

from __future__ import annotations

import pytest
from cryptography.fernet import Fernet

from app.encryption import EncryptionManager, decrypt_field, encrypt_field


@pytest.fixture()
def app(tmp_path):
    """Create app fixture for encryption tests."""
    from app import create_app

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


class TestEncryption:
    """Test encryption and decryption of sensitive data."""

    def test_encrypt_decrypt_string(self):
        """Test basic encryption and decryption."""
        plaintext = "user@example.com"
        encrypted = encrypt_field(plaintext)
        
        assert encrypted is not None
        assert encrypted != plaintext
        
        decrypted = decrypt_field(encrypted)
        assert decrypted == plaintext

    def test_encrypt_none_returns_none(self):
        """Test that encrypting None returns None."""
        assert encrypt_field(None) is None

    def test_decrypt_none_returns_none(self):
        """Test that decrypting None returns None."""
        assert decrypt_field(None) is None

    def test_encrypt_decrypt_phone_number(self):
        """Test encryption of phone numbers."""
        phone = "9900110001"
        encrypted = encrypt_field(phone)
        decrypted = decrypt_field(encrypted)
        
        assert decrypted == phone
        assert encrypted != phone

    def test_encrypt_multiple_times_different_ciphertext(self):
        """Test that encrypting the same plaintext produces different ciphertexts."""
        plaintext = "test@example.com"
        encrypted1 = encrypt_field(plaintext)
        encrypted2 = encrypt_field(plaintext)
        
        # Fernet includes timestamps, so ciphertexts should differ
        assert encrypted1 != encrypted2
        
        # But both should decrypt to the same value
        assert decrypt_field(encrypted1) == plaintext
        assert decrypt_field(encrypted2) == plaintext

    def test_decrypt_invalid_ciphertext_raises_error(self):
        """Test that invalid ciphertext raises an error."""
        with pytest.raises(RuntimeError, match="Decryption error"):
            decrypt_field("not-a-valid-ciphertext")

    def test_decrypt_with_different_key_has_actionable_error(self):
        """Test that a key mismatch explains how to recover decryption."""
        ciphertext = Fernet(Fernet.generate_key()).encrypt(b"private value").decode()

        with pytest.raises(RuntimeError, match="configured ENCRYPTION_KEY does not match"):
            decrypt_field(ciphertext)

    def test_encrypt_special_characters(self):
        """Test encryption of special characters."""
        plaintext = "user+tag@example.com (Work Email)"
        encrypted = encrypt_field(plaintext)
        decrypted = decrypt_field(encrypted)
        
        assert decrypted == plaintext

    def test_encrypt_unicode_characters(self):
        """Test encryption of Unicode characters."""
        plaintext = "用户@例え.jp"
        encrypted = encrypt_field(plaintext)
        decrypted = decrypt_field(encrypted)
        
        assert decrypted == plaintext

    def test_encrypt_empty_string(self):
        """Test encryption of empty string."""
        plaintext = ""
        encrypted = encrypt_field(plaintext)
        decrypted = decrypt_field(encrypted)
        
        assert decrypted == plaintext
        assert encrypted != plaintext

    def test_encryption_manager_singleton_cipher(self):
        """Test that EncryptionManager reuses the same cipher."""
        cipher1 = EncryptionManager._get_cipher()
        cipher2 = EncryptionManager._get_cipher()
        
        assert cipher1 is cipher2


class TestAuthenticationWithEncryption:
    """Test authentication flow with encrypted user data."""

    def test_authenticate_student_with_encrypted_data(self, app):
        """Test that student authentication works with encrypted email/phone."""
        from app.auth import authenticate_user

        with app.app_context():
            user, error = authenticate_user("1KG24CS001", "Student@123", "STUDENT")
            
            assert user is not None
            assert error is None
            assert user["name"] == "Aarav Sharma"
            assert user["email"] == "aarav.cs001@kssem.edu.in"
            assert user["phone"] == "9900110001"

    def test_authenticate_admin_with_encrypted_data(self, app):
        """Test that admin authentication works with encrypted email/phone."""
        from app.auth import authenticate_user

        with app.app_context():
            user, error = authenticate_user("ADMIN-01", "Admin@123", "ADMIN")
            
            assert user is not None
            assert error is None
            assert user["name"] == "Dr. Rajesh Kulkarni"
            assert user["email"] == "admin@kssem.edu.in"
            assert user["phone"] == "9845000001"

    def test_authenticate_with_wrong_password(self, app):
        """Test that wrong password fails even with encrypted data."""
        from app.auth import authenticate_user

        with app.app_context():
            user, error = authenticate_user("1KG24CS001", "WrongPassword", "STUDENT")
            
            assert user is None
            assert error is not None
            assert "Invalid credentials" in error

    def test_authenticate_with_wrong_role(self, app):
        """Test that wrong role fails."""
        from app.auth import authenticate_user

        with app.app_context():
            user, error = authenticate_user("1KG24CS001", "Student@123", "ADMIN")
            
            assert user is None
            assert error is not None
            assert "Access denied" in error
