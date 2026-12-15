"""Adaptador HTTP da feature SessaoDaEquipe (seção 5.4 do plano)."""

from fastapi import APIRouter, HTTPException, Response, status

from aurora_backend.contexts.access.features.dependencies import AccessServiceDep, StaffTokenDep
from aurora_backend.contexts.access.features.schemas import (
    PasswordChangeRequest,
    StaffIdentityResponse,
    StaffLoginRequest,
    StaffLoginResponse,
)
from aurora_backend.contexts.access.services.access.service import (
    AccessDisabledError,
    InvalidLoginError,
    InvalidStaffSessionError,
    LoginLockedError,
    WrongCurrentPasswordError,
)
from aurora_backend.shared.security.passwords import WeakPasswordError


def create_staff_session_router() -> APIRouter:
    router = APIRouter(prefix="/api/access", tags=["acesso"])

    @router.post("/login", response_model=StaffLoginResponse)
    async def login(request: StaffLoginRequest, service: AccessServiceDep) -> StaffLoginResponse:
        try:
            session = await service.login(request.login, request.password)
        except InvalidLoginError as exc:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from exc
        except LoginLockedError as exc:
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, str(exc)) from exc
        except AccessDisabledError as exc:
            raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from exc
        return StaffLoginResponse(
            token=session.token,
            login=session.login,
            must_change_password=session.must_change_password,
        )

    @router.get("/me", response_model=StaffIdentityResponse)
    async def me(service: AccessServiceDep, token: StaffTokenDep) -> StaffIdentityResponse:
        try:
            return StaffIdentityResponse.of(await service.identify(token))
        except InvalidStaffSessionError as exc:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from exc

    @router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
    async def logout(service: AccessServiceDep, token: StaffTokenDep) -> Response:
        await service.logout(token)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @router.post("/password", response_model=StaffIdentityResponse)
    async def change_password(
        request: PasswordChangeRequest, service: AccessServiceDep, token: StaffTokenDep
    ) -> StaffIdentityResponse:
        try:
            identity = await service.change_password(
                token, request.current_password, request.new_password
            )
        except InvalidStaffSessionError as exc:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from exc
        except WrongCurrentPasswordError as exc:
            raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from exc
        except WeakPasswordError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
        return StaffIdentityResponse.of(identity)

    return router
