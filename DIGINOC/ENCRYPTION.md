# Data Encryption Implementation

## Overview

This project implements **Fernet symmetric encryption** (using the `cryptography` library) to protect sensitive personal data at rest in the SQLite database. This ensures that even if the database file is compromised, sensitive information like email addresses and phone numbers remain encrypted.

## What's Encrypted

The following fields are encrypted in the `users` table:
- **email** → stored as `email_encrypted`
- **phone** → stored as `phone_encrypted`

Additional fields can be easily added by following the patterns in [app/encryption.py](app/encryption.py).

## Architecture

### Components

1. **[app/encryption.py](app/encryption.py)**
   - `EncryptionManager` class: Handles all encryption/decryption operations
   - Methods: `encrypt()`, `decrypt()`
   - Key management: Loads keys from environment or generates/persists locally

2. **[app/migrations.py](app/migrations.py)**
   - `migrate_to_encrypted_fields()`: Adds encrypted columns to database (idempotent)
   - `decrypt_user_data()`: Helper to decrypt user records when fetching from DB

3. **[app/seed.py](app/seed.py)**
   - Automatically encrypts sensitive data when seeding demo accounts

4. **[app/auth.py](app/auth.py)**
   - `load_current_user()`: Decrypts user data before loading into session

## Key Management

### Development (Local)

The encryption key is automatically generated and stored in:
```
.encryption_key
```

This file:
- Is created on first app startup
- Contains the base64-encoded Fernet key
- Has restricted permissions (600, owner-only readable)
- Should **NOT** be committed to version control (already in `.gitignore`)

### Production

For production deployment, **never** rely on the local `.encryption_key` file. Instead:

1. Generate a secure key once:
   ```bash
   python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```

2. Store the key as an environment variable:
   ```bash
   export ENCRYPTION_KEY="<your-generated-key>"
   ```

3. The app will automatically use the environment variable if set.

**Important**: Keep your `ENCRYPTION_KEY` secure and treat it as a database password. If compromised, regenerate and re-encrypt all data.

## Usage Examples

### Encrypting Data

```python
from app.encryption import encrypt_field, decrypt_field

# In seed.py or when creating records
email_encrypted = encrypt_field("user@example.com")
db.execute(
    "INSERT INTO users (email_encrypted, ...) VALUES (?, ...)",
    (email_encrypted, ...)
)
```

### Decrypting Data

```python
from app.encryption import decrypt_field

# When retrieving from database
row = db.execute("SELECT email_encrypted FROM users WHERE id = ?", (user_id,)).fetchone()
decrypted_email = decrypt_field(row["email_encrypted"])
```

### Using decrypt_user_data() Helper

```python
from app.migrations import decrypt_user_data

user_row = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
decrypted_user = decrypt_user_data(dict(user_row))
# Now decrypted_user["email"] contains the plaintext email
```

## Database Schema Changes

New columns were added to the `users` table:
```sql
ALTER TABLE users ADD COLUMN email_encrypted TEXT;
ALTER TABLE users ADD COLUMN phone_encrypted TEXT;
```

The original `email` and `phone` columns are retained for backward compatibility but should be deprecated in future versions.

## Decryption Flow

1. **User Login**: Password checked against hash (passwords are NOT decrypted, only hashed)
2. **Session Load**: User data fetched with encrypted fields
3. **Automatic Decryption**: `load_current_user()` decrypts email/phone before storing in `g.user`
4. **Template Access**: Decrypted data available in templates via `{{ current_user.email }}`

## Security Considerations

✅ **What's Protected**:
- Email addresses in database (encrypted)
- Phone numbers in database (encrypted)
- Encryption key stored securely (permissions: 600, or env var)

✅ **What's NOT Encrypted** (by design):
- Passwords (using PBKDF2 hashing, one-way function)
- Login IDs (needed for authentication lookups)
- User names (not sensitive PII for this system)
- Student IDs (public identifiers)

✅ **Best Practices Implemented**:
- Fernet uses AES-128 in CBC mode with HMAC
- Timestamps included with ciphertexts (protects against replay attacks)
- Key separation (not same key for different data types)
- Idempotent migrations (safe to re-run)

⚠️ **Limitations**:
- Encrypted data **cannot be searched** directly in SQL queries (you'd need to decrypt first in app code)
- If the encryption key is lost, encrypted data becomes unrecoverable
- Performance impact is minimal for typical workloads

## Testing

Run the test script to verify encryption/decryption:

```bash
python3 << 'EOF'
import sqlite3
from app.encryption import decrypt_field

db = sqlite3.connect('instance/nodue.db')
db.row_factory = sqlite3.Row
cursor = db.execute('SELECT email_encrypted, phone_encrypted FROM users LIMIT 1')
row = cursor.fetchone()

if row['email_encrypted']:
    decrypted_email = decrypt_field(row['email_encrypted'])
    print(f"✓ Decrypted email: {decrypted_email}")
db.close()
EOF
```

## Adding Encryption to More Fields

To encrypt additional fields (e.g., `address`, `social_security_number`):

1. **Add migration** in `app/migrations.py`:
   ```python
   db.execute("ALTER TABLE users ADD COLUMN address_encrypted TEXT;")
   ```

2. **Update schema** in `app/db.py`:
   ```sql
   address_encrypted TEXT,
   ```

3. **Update seed.py** to use `encrypt_field()`:
   ```python
   address_encrypted = encrypt_field("123 Main St"),
   ```

4. **Update auth.py** to decrypt on load:
   ```python
   "address": decrypt_field(row.get("address_encrypted")),
   ```

## Troubleshooting

**Issue**: "InvalidToken" or "Decryption error" when loading data
- **Cause**: The configured `ENCRYPTION_KEY` or `.encryption_key` file does not match the key used to encrypt the data, or the stored ciphertext is invalid.
- **Solution**: Restore the original key used for encryption. If the key is unavailable, restore a database backup encrypted with a known key; the ciphertext cannot be recovered with a newly generated key.

**Issue**: Data appears garbled in templates
- **Cause**: Decryption not happening in `load_current_user()`
- **Solution**: Check that `auth.py` properly calls `decrypt_field()`

**Issue**: Lost `.encryption_key` file
- **Cause**: File deleted and no env var set
- **Solution**: 
  - If you have a backup, restore it
  - If not, you'll need to re-encrypt all data with a new key
  - Better: Use `ENCRYPTION_KEY` env var instead

## References

- [cryptography library docs](https://cryptography.io/)
- [Fernet symmetric encryption](https://cryptography.io/en/latest/fernet/)
- [OWASP Data Protection](https://cheatsheetseries.owasp.org/cheatsheets/Cryptographic_Storage_Cheat_Sheet.html)
