"""Modelo de domínio do acesso: usuários, permissões por flag e perfis (GU-01 a GU-05).

Coleções no Mongo (seção 5.2 do plano): `users`, `permissions` e `profiles`.
A equipe entra com e-mail; a relatora, com apelido (sem "@"), então os logins nunca
colidem. Um perfil é um modelo de flags; a permissão de cada usuário guarda as flags
efetivas, que o admin pode ajustar uma a uma.
"""

import re
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum

EMAIL_PATTERN = re.compile(r"^[a-z0-9._%+-]+@[a-z0-9-]+(\.[a-z0-9-]+)+$")
MAX_EMAIL_LENGTH = 254
PROFILE_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_-]{1,39}$")
MAX_PROFILE_NAME = 60


class Flag(StrEnum):
    MANAGE_ACCESS = "manage_access"
    MANAGE_DOCUMENTS = "manage_documents"
    REVIEW_DOCUMENTS = "review_documents"
    PUBLISH_DOCUMENTS = "publish_documents"
    VIEW_AUDIT_LOG = "view_audit_log"
    REPORT = "report"


ALL_FLAGS = frozenset(Flag)


class UserKind(StrEnum):
    STAFF = "staff"
    REPORTER = "reporter"


class PermissionStatus(StrEnum):
    PENDING = "pending"
    ACTIVE = "active"
    DISABLED = "disabled"


class InvalidAccessDataError(ValueError):
    """Login, perfil ou flag fora das regras."""


class LoginTakenError(ValueError):
    """Já existe usuário com este login."""


class ProfileNotFoundError(LookupError):
    """Perfil inexistente."""


class UserNotFoundError(LookupError):
    """Usuário inexistente."""


@dataclass(frozen=True)
class User:
    id: str
    login: str
    kind: UserKind
    password_salt: bytes
    password_hash: bytes
    must_change_password: bool
    created_at: datetime
    created_by: str | None
    # Sal da chave de cifra dos dados da relatora (diário, conversas); None para a equipe.
    encryption_salt: bytes | None = None
    # Apelido como a relatora digitou (o `login` é minúsculo); None para a equipe.
    display_name: str | None = None
    failed_attempts: int = 0
    locked_until: datetime | None = None

    def with_changes(self, **changes: object) -> "User":
        return replace(self, **changes)  # type: ignore[arg-type]


@dataclass(frozen=True)
class Permission:
    user_id: str
    login: str
    profile: str
    status: PermissionStatus
    flags: frozenset[Flag]
    updated_at: datetime
    updated_by: str | None
    activated_at: datetime | None = None

    def allows(self, flag: Flag) -> bool:
        return self.status is PermissionStatus.ACTIVE and flag in self.flags

    def with_changes(self, **changes: object) -> "Permission":
        return replace(self, **changes)  # type: ignore[arg-type]


@dataclass(frozen=True)
class Profile:
    id: str
    name: str
    flags: frozenset[Flag]
    builtin: bool = False


BUILTIN_PROFILES: tuple[Profile, ...] = (
    Profile("admin", "Administração", frozenset(Flag) - {Flag.REPORT}, builtin=True),
    Profile(
        "curator",
        "Curadoria",
        frozenset({Flag.MANAGE_DOCUMENTS, Flag.PUBLISH_DOCUMENTS}),
        builtin=True,
    ),
    Profile("reviewer", "Revisão", frozenset({Flag.REVIEW_DOCUMENTS}), builtin=True),
    Profile("reporter", "Relatora", frozenset({Flag.REPORT}), builtin=True),
)


def normalize_email(login: str) -> str:
    email = login.strip().casefold()
    if len(email) > MAX_EMAIL_LENGTH or not EMAIL_PATTERN.fullmatch(email):
        raise InvalidAccessDataError("Informe um e-mail válido.")
    return email


def parse_flags(values: object) -> frozenset[Flag]:
    if not isinstance(values, list | tuple | set | frozenset):
        raise InvalidAccessDataError("As permissões devem ser uma lista.")
    try:
        return frozenset(Flag(value) for value in values)
    except ValueError as exc:
        raise InvalidAccessDataError(f"Permissão desconhecida: {exc}") from exc


def validate_profile(profile: Profile) -> None:
    if not PROFILE_ID_PATTERN.fullmatch(profile.id):
        raise InvalidAccessDataError(
            "O identificador do perfil deve ter de 2 a 40 caracteres: letras minúsculas, "
            "números, hífen ou sublinhado, começando por letra."
        )
    if not profile.name.strip() or len(profile.name) > MAX_PROFILE_NAME:
        raise InvalidAccessDataError("O nome do perfil deve ter de 1 a 60 caracteres.")
