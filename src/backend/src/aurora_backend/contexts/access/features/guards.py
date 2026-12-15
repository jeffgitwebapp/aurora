"""Guardas FastAPI das rotas protegidas (GR-03): o backend é a autoridade.

- Sem sessão válida (sem token, expirada, usuário desativado) → `401`.
- Sessão com senha provisória → `401` com o aviso de troca: ela só serve para
  `POST /api/access/password` e `GET /api/access/me`, que não usam estas guardas.
- Sessão válida sem nenhuma das flags pedidas → `403`, com o texto do backend, e um
  evento `access_denied` na auditoria (método, rota com o molde, flags pedidas).

Sessão, status e flags são lidos do repositório a cada requisição. Uso:

    @router.get("/users")
    async def users(identity: Annotated[StaffIdentity, Depends(require_flag(Flag.MANAGE_ACCESS))])

`require_flag(A, B)` libera quem tiver qualquer uma das flags (leitura de documentos
também para revisão e publicação, seção 5.4).
"""

from collections.abc import Awaitable, Callable

from fastapi import HTTPException, Request, status

from aurora_backend.contexts.access.features.dependencies import AccessServiceDep, StaffTokenDep
from aurora_backend.contexts.access.services.access.models import Flag
from aurora_backend.contexts.access.services.access.service import (
    CHANGE_PASSWORD_NOTICE,
    InvalidStaffSessionError,
    StaffIdentity,
)
from aurora_backend.contexts.access.services.audit import AuditAction, Outcome

FORBIDDEN_MESSAGE = "Seu acesso não permite esta ação. Fale com a administração."


async def require_session(service: AccessServiceDep, token: StaffTokenDep) -> StaffIdentity:
    try:
        identity = await service.identify(token)
    except InvalidStaffSessionError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from exc
    if identity.must_change_password:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, CHANGE_PASSWORD_NOTICE)
    return identity


def require_flag(
    *flags: Flag,
) -> Callable[[Request, AccessServiceDep, StaffTokenDep], Awaitable[StaffIdentity]]:
    if not flags:
        raise ValueError("require_flag precisa de pelo menos uma flag.")
    needed = frozenset(flags)

    async def guard(
        request: Request, service: AccessServiceDep, token: StaffTokenDep
    ) -> StaffIdentity:
        identity = await require_session(service, token)
        if not identity.flags & needed:
            await service.audit.record(
                AuditAction.ACCESS_DENIED,
                Outcome.DENIED,
                actor_id=identity.user_id,
                actor_login=identity.login,
                method=request.method,
                route=request.scope.get("route").path if request.scope.get("route") else "",
                required_flags=tuple(sorted(needed)),
            )
            raise HTTPException(status.HTTP_403_FORBIDDEN, FORBIDDEN_MESSAGE)
        return identity

    return guard
