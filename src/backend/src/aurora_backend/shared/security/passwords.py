"""Hash e política de senha, iguais às das contas da relatora (scrypt).

Compartilhado entre a equipe (`access`) e, a partir da G2/T7, a relatora (`accounts`).
"""

import hashlib
import hmac
import os

SALT_BYTES = 16
PASSWORD_MIN_LENGTH = 10
PASSWORD_MAX_LENGTH = 128
_SCRYPT_PARAMS = {"n": 2**14, "r": 8, "p": 1, "dklen": 32}
POLICY_MESSAGE = "A senha deve ter pelo menos 10 caracteres, com letras e números."


class WeakPasswordError(ValueError):
    """Senha fora da política aprovada."""


def derive(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT_PARAMS)


def hash_password(password: str) -> tuple[bytes, bytes]:
    """(sal, hash) de uma senha nova."""
    salt = os.urandom(SALT_BYTES)
    return salt, derive(password, salt)


def verify_password(password: str, salt: bytes, expected: bytes) -> bool:
    return hmac.compare_digest(derive(password, salt), expected)


def validate_password_policy(password: str) -> None:
    if (
        len(password) < PASSWORD_MIN_LENGTH
        or len(password) > PASSWORD_MAX_LENGTH
        or not any(character.isalpha() for character in password)
        or not any(character.isdigit() for character in password)
    ):
        raise WeakPasswordError(POLICY_MESSAGE)
