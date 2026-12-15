"""Sessão da equipe: login por e-mail, `me`, logout e troca de senha (G2/T3).

- Token opaco em `Authorization: Bearer`, sessões em memória do processo (V-09),
  expiração de 30 min sem uso.
- 5 senhas erradas seguidas bloqueiam o login por 60 s; o contador fica no usuário
  (sobrevive ao reinício). Login inexistente gasta o mesmo tempo de hash.
- Senha provisória (`must_change_password`): a sessão só serve para trocar a senha.
  A troca ativa a permissão `pending` e encerra as outras sessões do usuário.
- Permissões e status são lidos do repositório a cada chamada: desativar ou mudar
  flags vale na requisição seguinte (GR-03).
"""

import os
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from aurora_backend.contexts.access.services.access.models import (
    Flag,
    Permission,
    PermissionStatus,
    User,
    UserKind,
    normalize_email,
)
from aurora_backend.contexts.access.services.access.port import AccessRepository
from aurora_backend.contexts.access.services.audit import AuditAction, AuditRecorder, Outcome
from aurora_backend.shared.security.passwords import (
    WeakPasswordError,
    derive,
    hash_password,
    validate_password_policy,
    verify_password,
)

MAX_FAILED_ATTEMPTS = 5
LOCK_DURATION = timedelta(seconds=60)
SESSION_TTL = timedelta(minutes=30)

INVALID_LOGIN_MESSAGE = "E-mail ou senha incorretos."
LOCKED_MESSAGE = "Muitas tentativas. Aguarde 1 minuto e tente novamente."
DISABLED_MESSAGE = "Este acesso está desativado. Fale com a administração."
SESSION_ENDED_MESSAGE = "Sessão encerrada. Entre novamente."
CHANGE_PASSWORD_NOTICE = "Troque a senha provisória para continuar."
NO_SCREENS_NOTICE = "Seu acesso ainda não tem nenhuma tela liberada. Fale com a administração."
SAME_PASSWORD_MESSAGE = "A nova senha deve ser diferente da atual."
WRONG_CURRENT_PASSWORD_MESSAGE = "A senha atual está incorreta."

# Telas da área /admin (seção 5.6) liberadas por flag; a ordem é a do menu.
SCREENS: tuple[tuple[str, frozenset[Flag]], ...] = (
    (
        "documents",
        frozenset({Flag.MANAGE_DOCUMENTS, Flag.REVIEW_DOCUMENTS, Flag.PUBLISH_DOCUMENTS}),
    ),
    ("publication", frozenset({Flag.PUBLISH_DOCUMENTS})),
    ("access", frozenset({Flag.MANAGE_ACCESS})),
    ("audit", frozenset({Flag.VIEW_AUDIT_LOG})),
)


class InvalidLoginError(Exception):
    """E-mail ou senha incorretos (mensagem genérica)."""


class LoginLockedError(Exception):
    """Login bloqueado depois de erros seguidos."""


class AccessDisabledError(Exception):
    """Usuário com acesso desativado."""


class InvalidStaffSessionError(Exception):
    """Sessão inexistente, expirada ou de usuário que perdeu o acesso."""


class WrongCurrentPasswordError(Exception):
    """Senha atual incorreta na troca."""


@dataclass(frozen=True)
class StaffLogin:
    token: str
    login: str
    must_change_password: bool


@dataclass(frozen=True)
class StaffIdentity:
    """Quem é a sessão agora, já com as flags efetivas (vazias com senha provisória)."""

    user_id: str
    login: str
    profile: str
    profile_name: str
    status: PermissionStatus
    must_change_password: bool
    flags: frozenset[Flag]
    screens: tuple[str, ...]
    notice: str | None

    def allows(self, flag: Flag) -> bool:
        return flag in self.flags


@dataclass
class _Session:
    user_id: str
    expires_at: datetime


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass
class AccessService:
    repository: AccessRepository
    clock: Callable[[], datetime] = _now
    audit: AuditRecorder = field(default_factory=AuditRecorder)
    _sessions: dict[str, _Session] = field(default_factory=dict)
    _dummy_salt: bytes = field(default_factory=lambda: os.urandom(16))

    async def login(self, login: str, password: str) -> StaffLogin:
        now = self.clock()
        try:
            email = normalize_email(login)
        except ValueError:
            derive(password, self._dummy_salt)
            await self._login_event(Outcome.FAILED, None, None, reason="invalid_login")
            raise InvalidLoginError(INVALID_LOGIN_MESSAGE) from None
        user = await self.repository.get_user_by_login(email)
        if user is None or user.kind is not UserKind.STAFF:
            derive(password, self._dummy_salt)
            await self._login_event(Outcome.FAILED, None, email, reason="unknown_login")
            raise InvalidLoginError(INVALID_LOGIN_MESSAGE)
        if user.locked_until is not None and user.locked_until > now:
            await self._login_event(Outcome.DENIED, user.id, user.login, reason="locked")
            raise LoginLockedError(LOCKED_MESSAGE)

        if not verify_password(password, user.password_salt, user.password_hash):
            attempts = user.failed_attempts + 1
            if attempts >= MAX_FAILED_ATTEMPTS:
                user = user.with_changes(failed_attempts=0, locked_until=now + LOCK_DURATION)
            else:
                user = user.with_changes(failed_attempts=attempts, locked_until=None)
            await self.repository.update_user(user)
            await self._login_event(
                Outcome.FAILED,
                user.id,
                user.login,
                reason="wrong_password",
                locked=user.locked_until is not None,
            )
            raise InvalidLoginError(INVALID_LOGIN_MESSAGE)

        permission = await self.repository.get_permission(user.id)
        if permission is None or permission.status is PermissionStatus.DISABLED:
            await self._login_event(Outcome.DENIED, user.id, user.login, reason="disabled")
            raise AccessDisabledError(DISABLED_MESSAGE)
        if user.failed_attempts or user.locked_until is not None:
            await self.repository.update_user(
                user.with_changes(failed_attempts=0, locked_until=None)
            )

        self._drop_expired(now)
        token = secrets.token_urlsafe(32)
        self._sessions[token] = _Session(user.id, now + SESSION_TTL)
        await self._login_event(
            Outcome.SUCCESS,
            user.id,
            user.login,
            must_change_password=user.must_change_password,
        )
        return StaffLogin(token, user.login, user.must_change_password)

    async def identify(self, token: str) -> StaffIdentity:
        user, permission = await self._session_user(token)
        return await self._identity(user, permission)

    async def logout(self, token: str) -> None:
        session = self._sessions.pop(token, None)
        if session is not None:
            user = await self.repository.get_user(session.user_id)
            await self.audit.record(
                AuditAction.LOGOUT,
                Outcome.SUCCESS,
                actor_id=session.user_id,
                actor_login=user.login if user else None,
            )

    async def change_password(
        self, token: str, current_password: str, new_password: str
    ) -> StaffIdentity:
        user, permission = await self._session_user(token)
        try:
            if not verify_password(current_password, user.password_salt, user.password_hash):
                raise WrongCurrentPasswordError(WRONG_CURRENT_PASSWORD_MESSAGE)
            validate_password_policy(new_password)
            if new_password == current_password:
                raise WeakPasswordError(SAME_PASSWORD_MESSAGE)
        except (WrongCurrentPasswordError, WeakPasswordError) as exc:
            reason = (
                "wrong_current_password"
                if isinstance(exc, WrongCurrentPasswordError)
                else "weak_password"
            )
            await self.audit.record(
                AuditAction.PASSWORD_CHANGED,
                Outcome.FAILED,
                actor_id=user.id,
                actor_login=user.login,
                target_type="user",
                target_id=user.id,
                reason=reason,
            )
            raise

        now = self.clock()
        salt, digest = hash_password(new_password)
        user = user.with_changes(
            password_salt=salt,
            password_hash=digest,
            must_change_password=False,
            failed_attempts=0,
            locked_until=None,
        )
        await self.repository.update_user(user)
        activated = permission.status is PermissionStatus.PENDING
        if activated:
            permission = permission.with_changes(
                status=PermissionStatus.ACTIVE,
                activated_at=now,
                updated_at=now,
                updated_by=user.id,
            )
            await self.repository.save_permission(permission)

        for other in [t for t, s in self._sessions.items() if s.user_id == user.id]:
            if other != token:
                del self._sessions[other]
        await self.audit.record(
            AuditAction.PASSWORD_CHANGED,
            Outcome.SUCCESS,
            actor_id=user.id,
            actor_login=user.login,
            target_type="user",
            target_id=user.id,
            activated=activated,
        )
        return await self._identity(user, permission)

    async def _session_user(self, token: str) -> tuple[User, Permission]:
        now = self.clock()
        session = self._sessions.get(token)
        if session is None or session.expires_at <= now:
            self._sessions.pop(token, None)
            raise InvalidStaffSessionError(SESSION_ENDED_MESSAGE)
        user = await self.repository.get_user(session.user_id)
        permission = await self.repository.get_permission(session.user_id)
        if user is None or permission is None or permission.status is PermissionStatus.DISABLED:
            self._sessions.pop(token, None)
            raise InvalidStaffSessionError(SESSION_ENDED_MESSAGE)
        session.expires_at = now + SESSION_TTL
        return user, permission

    async def _identity(self, user: User, permission: Permission) -> StaffIdentity:
        profile = await self.repository.get_profile(permission.profile)
        flags = (
            frozenset()
            if user.must_change_password
            else frozenset(flag for flag in permission.flags if permission.allows(flag))
        )
        screens = tuple(name for name, needed in SCREENS if flags & needed)
        if user.must_change_password:
            notice: str | None = CHANGE_PASSWORD_NOTICE
        elif not screens:
            notice = NO_SCREENS_NOTICE
        else:
            notice = None
        return StaffIdentity(
            user_id=user.id,
            login=user.login,
            profile=permission.profile,
            profile_name=profile.name if profile else permission.profile,
            status=permission.status,
            must_change_password=user.must_change_password,
            flags=flags,
            screens=screens,
            notice=notice,
        )

    async def _login_event(
        self,
        outcome: Outcome,
        user_id: str | None,
        login: str | None,
        **details: str | bool,
    ) -> None:
        await self.audit.record(
            AuditAction.LOGIN, outcome, actor_id=user_id, actor_login=login, **details
        )

    def _drop_expired(self, now: datetime) -> None:
        for token in [t for t, s in self._sessions.items() if s.expires_at <= now]:
            del self._sessions[token]
