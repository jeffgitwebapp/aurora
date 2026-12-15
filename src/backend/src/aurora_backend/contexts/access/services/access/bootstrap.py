"""Carga inicial do acesso (GU-03, GU-04), executada a cada subida do app.

- Cria os perfis padrão que ainda não existem; perfis existentes ficam como estão.
- Cria o primeiro admin (`jjs@cesar.school`) se ainda não existir: perfil `admin`,
  status `pending`, senha padrão `admin` (ou AURORA_BOOTSTRAP_ADMIN_PASSWORD) e troca
  obrigatória no primeiro acesso. Se ele já existir, nada é alterado: rodar de novo
  nunca volta a senha para o padrão nem desfaz o que o admin mudou.

A senha padrão é aceita só por esta carga; a nova senha segue a política (T3).
"""

import logging
import os
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime

from aurora_backend.contexts.access.services.access.models import (
    BUILTIN_PROFILES,
    Permission,
    PermissionStatus,
    User,
    UserKind,
)
from aurora_backend.contexts.access.services.access.port import AccessRepository
from aurora_backend.shared.security.passwords import hash_password

BOOTSTRAP_ADMIN_LOGIN = "jjs@cesar.school"
BOOTSTRAP_ADMIN_PROFILE = "admin"
DEFAULT_BOOTSTRAP_PASSWORD = "admin"

logger = logging.getLogger("uvicorn.error.aurora")


@dataclass(frozen=True)
class BootstrapResult:
    created_profiles: tuple[str, ...]
    admin_created: bool
    admin_permission_created: bool
    default_password: bool


def _now() -> datetime:
    return datetime.now(UTC)


async def bootstrap_access(
    repository: AccessRepository,
    *,
    env: Mapping[str, str] = os.environ,
    clock: Callable[[], datetime] = _now,
) -> BootstrapResult:
    created_profiles: list[str] = []
    for profile in BUILTIN_PROFILES:
        if await repository.get_profile(profile.id) is None:
            await repository.save_profile(profile)
            created_profiles.append(profile.id)

    now = clock()
    admin = await repository.get_user_by_login(BOOTSTRAP_ADMIN_LOGIN)
    configured = env.get("AURORA_BOOTSTRAP_ADMIN_PASSWORD", "")
    default_password = not configured
    admin_created = False
    if admin is None:
        salt, digest = hash_password(configured or DEFAULT_BOOTSTRAP_PASSWORD)
        admin = User(
            id=uuid.uuid4().hex,
            login=BOOTSTRAP_ADMIN_LOGIN,
            kind=UserKind.STAFF,
            password_salt=salt,
            password_hash=digest,
            must_change_password=True,
            created_at=now,
            created_by=None,
        )
        await repository.insert_user(admin)
        admin_created = True

    permission_created = False
    if await repository.get_permission(admin.id) is None:
        profile = await repository.get_profile(BOOTSTRAP_ADMIN_PROFILE)
        assert profile is not None  # criado acima, se faltava
        await repository.save_permission(
            Permission(
                user_id=admin.id,
                login=admin.login,
                profile=profile.id,
                status=PermissionStatus.PENDING,
                flags=profile.flags,
                updated_at=now,
                updated_by=None,
            )
        )
        permission_created = True

    result = BootstrapResult(
        created_profiles=tuple(created_profiles),
        admin_created=admin_created,
        admin_permission_created=permission_created,
        default_password=default_password and admin_created,
    )
    _log(result)
    return result


def _log(result: BootstrapResult) -> None:
    if result.created_profiles:
        logger.info("aurora.access: perfis criados: %s", ", ".join(result.created_profiles))
    if result.admin_created:
        logger.info(
            "aurora.access: admin inicial %s criado como pendente; troca de senha obrigatória",
            BOOTSTRAP_ADMIN_LOGIN,
        )
        if result.default_password:
            logger.warning(
                "aurora.access: admin inicial com a senha padrão; entre e troque a senha logo "
                "(ou defina AURORA_BOOTSTRAP_ADMIN_PASSWORD antes da primeira subida)"
            )
