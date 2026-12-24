from cryptography.fernet import Fernet, InvalidToken

from app.config import get_settings


class EncryptionConfigError(RuntimeError):
    pass


def _get_fernet() -> Fernet:
    key = get_settings().google_token_encryption_key
    if not key:
        raise EncryptionConfigError("GOOGLE_TOKEN_ENCRYPTION_KEY is not configured.")
    try:
        return Fernet(key.encode("utf-8"))
    except Exception as exc:
        raise EncryptionConfigError("GOOGLE_TOKEN_ENCRYPTION_KEY must be a valid Fernet key.") from exc


def encrypt_secret(plaintext: str) -> str:
    return _get_fernet().encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_secret(ciphertext: str) -> str:
    try:
        return _get_fernet().decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise EncryptionConfigError("Failed to decrypt stored token (invalid key or corrupted data).") from exc
