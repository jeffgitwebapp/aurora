"""Evento de auditoria (RNF06): só metadados, nunca conteúdo.

Nada de senha, token, texto de documento ou de relato. `details` guarda apenas valores
curtos e conhecidos (perfil, status, nomes de flags, campos alterados), validados aqui.
"""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

MAX_DETAIL_VALUE = 200
MAX_DETAILS = 12
# Chaves que nunca entram na auditoria (valores secretos); `must_change_password` é só um booleano.
FORBIDDEN_KEYS = frozenset(
    {"password", "current_password", "new_password", "temporary_password", "token", "secret"}
)
FORBIDDEN_SUFFIXES = ("_hash", "_salt", "_token", "_secret", "_key")


class Outcome(StrEnum):
    SUCCESS = "success"
    FAILED = "failed"
    DENIED = "denied"


class AuditAction(StrEnum):
    LOGIN = "login"
    LOGOUT = "logout"
    PASSWORD_CHANGED = "password_changed"
    ACCESS_DENIED = "access_denied"
    USER_CREATED = "user_created"
    USER_UPDATED = "user_updated"
    PASSWORD_RESET = "password_reset"
    PROFILE_CREATED = "profile_created"
    PROFILE_UPDATED = "profile_updated"
    # Gestão da base (G3): só ids, campos alterados e estados, nunca texto do documento.
    DOCUMENT_UPLOADED = "document_uploaded"
    DOCUMENT_UPDATED = "document_updated"
    DOCUMENT_REMOVED = "document_removed"
    DOCUMENT_REPROCESSED = "document_reprocessed"
    DOCUMENT_DOWNLOADED = "document_downloaded"
    DOCUMENT_REVIEWED = "document_reviewed"
    VERSION_PUBLISHED = "version_published"
    VERSION_ACTIVATED = "version_activated"
    VERSION_DELETED = "version_deleted"


DetailValue = str | int | bool | None | tuple[str, ...]


@dataclass(frozen=True)
class AuditEvent:
    id: str
    at: datetime
    action: AuditAction
    outcome: Outcome
    actor_id: str | None
    actor_login: str | None
    target_type: str | None = None
    target_id: str | None = None
    details: dict[str, DetailValue] = field(default_factory=dict)


def validate_details(details: dict[str, DetailValue]) -> dict[str, DetailValue]:
    if len(details) > MAX_DETAILS:
        raise ValueError("Detalhes de auditoria demais.")
    clean: dict[str, DetailValue] = {}
    for key, value in details.items():
        if not key.isidentifier() or key in FORBIDDEN_KEYS or key.endswith(FORBIDDEN_SUFFIXES):
            raise ValueError(f"Chave de auditoria não permitida: {key}")
        if isinstance(value, tuple):
            value = tuple(str(item)[:MAX_DETAIL_VALUE] for item in value)
        elif isinstance(value, str):
            value = value[:MAX_DETAIL_VALUE]
        elif value is not None and not isinstance(value, bool | int):
            raise ValueError(f"Valor de auditoria não permitido em {key}")
        clean[key] = value
    return clean
