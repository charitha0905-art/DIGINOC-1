"""Data encryption utilities using Fernet symmetric encryption for sensitive fields."""

from __future__ import annotations

import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken


class EncryptionManager:
    """Manage encryption and decryption of sensitive data fields."""

    _cipher: Fernet | None = None
    _key: bytes | None = None
    _key_file = Path(__file__).parent.parent / ".encryption_key"

    @classmethod
    def _get_cipher(cls) -> Fernet:
        """Retrieve or initialize the Fernet cipher from the app's encryption key."""
        if cls._cipher is None:
            key = cls._get_or_create_key()
            cls._cipher = Fernet(key)
        return cls._cipher

    @classmethod
    def _get_or_create_key(cls) -> bytes:
        """
        Load encryption key from environment, file, or create/store one.
        In production, use ENCRYPTION_KEY environment variable for secure key management.
        """
        if cls._key is not None:
            return cls._key

        # 1. Try environment variable (production)
        key_str = os.environ.get("ENCRYPTION_KEY")
        if key_str:
            cls._key = key_str.encode() if isinstance(key_str, str) else key_str
            return cls._key

        # 2. Try loading from file (development)
        if cls._key_file.exists():
            try:
                with open(cls._key_file, "rb") as f:
                    cls._key = f.read().strip()
                return cls._key
            except Exception as e:
                print(f"[WARNING] Failed to read encryption key file: {e}")

        # 3. Generate a new key and save it (development only)
        new_key = Fernet.generate_key()
        cls._key = new_key
        try:
            with open(cls._key_file, "wb") as f:
                f.write(new_key)
            os.chmod(cls._key_file, 0o600)  # Restrict to owner only
            print(
                f"[INFO] Generated and saved encryption key to {cls._key_file}\n"
                f"[WARNING] For production, set ENCRYPTION_KEY={new_key.decode()} in environment variables."
            )
        except Exception as e:
            print(f"[WARNING] Could not save encryption key to file: {e}")
        return new_key

    @classmethod
    def encrypt(cls, plaintext: str | None) -> str | None:
        """Encrypt a plaintext string using Fernet symmetric encryption."""
        if plaintext is None:
            return None

        try:
            cipher = cls._get_cipher()
            encrypted = cipher.encrypt(plaintext.encode())
            return encrypted.decode()
        except Exception as e:
            raise RuntimeError(f"Encryption error: {e}") from e

    @classmethod
    def decrypt(cls, ciphertext: str | None) -> str | None:
        """Decrypt a Fernet-encrypted ciphertext back to plaintext."""
        if ciphertext is None:
            return None

        try:
            cipher = cls._get_cipher()
            decrypted = cipher.decrypt(ciphertext.encode())
            return decrypted.decode()
        except InvalidToken as e:
            raise RuntimeError(
                "Decryption error: the configured ENCRYPTION_KEY does not match the key "
                "used to encrypt this value, or the stored value is invalid. Restore the "
                "original key or a matching database backup."
            ) from e
        except Exception as e:
            raise RuntimeError(f"Decryption error: {e}") from e


def encrypt_field(value: str | None) -> str | None:
    """Convenience function to encrypt a single field."""
    return EncryptionManager.encrypt(value)


def decrypt_field(value: str | None) -> str | None:
    """Convenience function to decrypt a single field."""
    return EncryptionManager.decrypt(value)
