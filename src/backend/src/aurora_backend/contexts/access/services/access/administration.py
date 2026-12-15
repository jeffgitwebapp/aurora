"""Gestão de acessos pela administração (G2/T5), atrás da flag `manage_access`.

- Usuário novo da equipe: e-mail, perfil e uma senha provisória gerada aqui, devolvida
  uma única vez. Fica `pending` até a pessoa trocar a senha no primeiro acesso.
- Mudar perfil copia as flags do perfil; `flags` ajusta uma a uma. Vale para qualquer
  usuário, inclusive a relatora (GU-02).
- Desativar e reativar; reativar quem ainda não trocou a senha volta a `pending`.
- Nova senha provisória: para quem esqueceu (sem e-mail de recuperação).
- Perfis personalizados; os perfis padrão do plano não mudam.
- O último admin ativo (status `active` com `manage_access`) não pode perder a flag
  nem ser desativado.
"""

import secrets
import string
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from aurora_backend.contexts.access.services.access.models import (
    Flag,
    InvalidAccessDataError,
    Permission,
    PermissionStatus,
    Profile,
    ProfileNotFoundError,
    User,
    UserKind,
    UserNotFoundError,
    normalize_email,
    validate_profile,
)
from aurora_backend.contexts.access.services.access.port import AccessRepository
from aurora_backend.contexts.access.services.audit import AuditAction, AuditRecorder, Outcome
from aurora_backend.shared.security.passwords import hash_password, validate_password_policy

TEMPORARY_PASSWORD_LENGTH = 14
LAST_ADMIN_MESSAGE = (
    "Este é o último acesso ativo com gestão de acessos; ele não pode perder essa "
    "permissão nem ser desativado."
)


class LastAdminError(Exception):
    """A mudança deixaria o sistema sem nenhum admin ativo."""


class ProfileConflictError(Exception):
    """Perfil já existe ou é padrão (não editável)."""


@dataclass(frozen=True)
class UserView:
    id: str
    login: str
    kind: UserKind
    profile: str
    status: PermissionStatus
    flags: frozenset[Flag]
    must_change_password: bool
    created_at: datetime
    activated_at: datetime | None


@dataclass(frozen=True)
class CreatedUser:
    user: UserView
    temporary_password: str


@dataclass(frozen=True)
class UserChanges:
    profile: str | None = None
    flags: frozenset[Flag] | None = None
    status: PermissionStatus | None = None


def generate_temporary_password() -> str:
    alphabet = string.ascii_letters + string.digits
    while True:
        password = "".join(secrets.choice(alphabet) for _ in range(TEMPORARY_PASSWORD_LENGTH))
        try:
            validate_password_policy(password)
        except ValueError:
            continue
        return password


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass
class AccessAdministration:
    repository: AccessRepository
    clock: Callable[[], datetime] = _now
    password_generator: Callable[[], str] = generate_temporary_password
    audit: AuditRecorder = field(default_factory=AuditRecorder)

    async def list_users(self) -> tuple[UserView, ...]:
        permissions = {item.user_id: item for item in await self.repository.list_permissions()}
        return tuple(
            _view(user, permissions[user.id])
            for user in await self.repository.list_users()
            if user.id in permissions
        )

    async def create_user(self, actor_id: str, login: str, profile_id: str) -> CreatedUser:
        email = normalize_email(login)
        profile = await self._profile(profile_id)
        now = self.clock()
        password = self.password_generator()
        salt, digest = hash_password(password)
        user = User(
            id=uuid.uuid4().hex,
            login=email,
            kind=UserKind.STAFF,
            password_salt=salt,
            password_hash=digest,
            must_change_password=True,
            created_at=now,
            created_by=actor_id,
        )
        await self.repository.insert_user(user)
        permission = Permission(
            user_id=user.id,
            login=email,
            profile=profile.id,
            status=PermissionStatus.PENDING,
            flags=profile.flags,
            updated_at=now,
            updated_by=actor_id,
        )
        await self.repository.save_permission(permission)
        await self._record(
            AuditAction.USER_CREATED, actor_id, "user", user.id, login=email, profile=profile.id
        )
        return CreatedUser(_view(user, permission), password)

    async def update_user(self, actor_id: str, user_id: str, changes: UserChanges) -> UserView:
        user, current = await self._user(user_id)
        updated = current
        if changes.profile is not None:
            profile = await self._profile(changes.profile)
            updated = updated.with_changes(profile=profile.id, flags=profile.flags)
        if changes.flags is not None:
            updated = updated.with_changes(flags=changes.flags)
        if changes.status is not None:
            if changes.status is PermissionStatus.PENDING:
                raise InvalidAccessDataError("Use active ou disabled.")
            status = changes.status
            if status is PermissionStatus.ACTIVE and user.must_change_password:
                status = PermissionStatus.PENDING  # ainda precisa trocar a senha
            updated = updated.with_changes(status=status)
        if updated == current:
            return _view(user, current)

        changed = _changes(current, updated)
        try:
            await self._ensure_an_admin_remains(current, updated)
        except LastAdminError:
            await self._record(
                AuditAction.USER_UPDATED,
                actor_id,
                "user",
                user.id,
                outcome=Outcome.DENIED,
                reason="last_admin",
                **changed,
            )
            raise
        updated = updated.with_changes(updated_at=self.clock(), updated_by=actor_id)
        await self.repository.save_permission(updated)
        await self._record(AuditAction.USER_UPDATED, actor_id, "user", user.id, **changed)
        return _view(user, updated)

    async def reset_password(self, actor_id: str, user_id: str) -> CreatedUser:
        user, permission = await self._user(user_id)
        if user.kind is not UserKind.STAFF:
            raise InvalidAccessDataError(
                "A senha da relatora não pode ser trocada pela administração: ela cifra os "
                "dados dela."
            )
        password = self.password_generator()
        salt, digest = hash_password(password)
        user = user.with_changes(
            password_salt=salt,
            password_hash=digest,
            must_change_password=True,
            failed_attempts=0,
            locked_until=None,
        )
        await self.repository.update_user(user)
        await self._record(AuditAction.PASSWORD_RESET, actor_id, "user", user.id, login=user.login)
        return CreatedUser(_view(user, permission), password)

    async def list_profiles(self) -> tuple[Profile, ...]:
        return await self.repository.list_profiles()

    async def create_profile(self, profile: Profile, *, actor_id: str | None = None) -> Profile:
        profile = Profile(profile.id, profile.name.strip(), profile.flags, builtin=False)
        validate_profile(profile)
        if await self.repository.get_profile(profile.id) is not None:
            raise ProfileConflictError("Já existe um perfil com este identificador.")
        await self.repository.save_profile(profile)
        await self._record(
            AuditAction.PROFILE_CREATED,
            actor_id,
            "profile",
            profile.id,
            flags=tuple(sorted(profile.flags)),
        )
        return profile

    async def update_profile(
        self,
        profile_id: str,
        *,
        name: str | None = None,
        flags: frozenset[Flag] | None = None,
        actor_id: str | None = None,
    ) -> Profile:
        profile = await self._profile(profile_id)
        if profile.builtin:
            raise ProfileConflictError("Os perfis padrão não podem ser editados.")
        updated = Profile(
            profile.id,
            name.strip() if name is not None else profile.name,
            flags if flags is not None else profile.flags,
        )
        validate_profile(updated)
        await self.repository.save_profile(updated)
        await self._record(
            AuditAction.PROFILE_UPDATED,
            actor_id,
            "profile",
            profile.id,
            flags=tuple(sorted(updated.flags)),
            renamed=updated.name != profile.name,
        )
        return updated

    async def _record(
        self,
        action: AuditAction,
        actor_id: str | None,
        target_type: str,
        target_id: str,
        *,
        outcome: Outcome = Outcome.SUCCESS,
        **details: str | bool | tuple[str, ...] | None,
    ) -> None:
        actor = await self.repository.get_user(actor_id) if actor_id else None
        await self.audit.record(
            action,
            outcome,
            actor_id=actor_id,
            actor_login=actor.login if actor else None,
            target_type=target_type,
            target_id=target_id,
            **details,
        )

    async def _user(self, user_id: str) -> tuple[User, Permission]:
        user = await self.repository.get_user(user_id)
        permission = await self.repository.get_permission(user_id)
        if user is None or permission is None:
            raise UserNotFoundError("Usuário não encontrado.")
        return user, permission

    async def _profile(self, profile_id: str) -> Profile:
        profile = await self.repository.get_profile(profile_id)
        if profile is None:
            raise ProfileNotFoundError("Perfil não encontrado.")
        return profile

    async def _ensure_an_admin_remains(self, current: Permission, updated: Permission) -> None:
        if not current.allows(Flag.MANAGE_ACCESS) or updated.allows(Flag.MANAGE_ACCESS):
            return
        others = [
            item
            for item in await self.repository.list_permissions()
            if item.user_id != current.user_id and item.allows(Flag.MANAGE_ACCESS)
        ]
        if not others:
            raise LastAdminError(LAST_ADMIN_MESSAGE)


def _changes(before: Permission, after: Permission) -> dict[str, str | tuple[str, ...]]:
    changed: dict[str, str | tuple[str, ...]] = {"login": before.login}
    if before.profile != after.profile:
        changed["profile_before"], changed["profile_after"] = before.profile, after.profile
    if before.flags != after.flags:
        changed["flags_before"] = tuple(sorted(before.flags))
        changed["flags_after"] = tuple(sorted(after.flags))
    if before.status != after.status:
        changed["status_before"] = before.status.value
        changed["status_after"] = after.status.value
    return changed


def _view(user: User, permission: Permission) -> UserView:
    return UserView(
        id=user.id,
        login=user.login,
        kind=user.kind,
        profile=permission.profile,
        status=permission.status,
        flags=permission.flags,
        must_change_password=user.must_change_password,
        created_at=user.created_at,
        activated_at=permission.activated_at,
    )
