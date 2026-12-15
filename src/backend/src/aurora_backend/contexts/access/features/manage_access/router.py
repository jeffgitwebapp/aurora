"""Adaptador HTTP da feature GerenciarAcessos (seção 5.4), toda atrás de `manage_access`."""

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from aurora_backend.contexts.access.features.dependencies import AccessAdministrationDep
from aurora_backend.contexts.access.features.guards import require_flag
from aurora_backend.contexts.access.services.access.administration import (
    CreatedUser,
    LastAdminError,
    ProfileConflictError,
    UserChanges,
    UserView,
)
from aurora_backend.contexts.access.services.access.models import (
    Flag,
    InvalidAccessDataError,
    LoginTakenError,
    PermissionStatus,
    Profile,
    ProfileNotFoundError,
    UserNotFoundError,
)
from aurora_backend.contexts.access.services.access.service import StaffIdentity

AdminDep = Annotated[StaffIdentity, Depends(require_flag(Flag.MANAGE_ACCESS))]


class UserResponse(BaseModel):
    id: str
    login: str
    kind: str
    profile: str
    status: str
    flags: list[Flag]
    must_change_password: bool
    created_at: datetime
    activated_at: datetime | None

    @classmethod
    def of(cls, view: UserView) -> "UserResponse":
        return cls(
            id=view.id,
            login=view.login,
            kind=view.kind.value,
            profile=view.profile,
            status=view.status.value,
            flags=sorted(view.flags),
            must_change_password=view.must_change_password,
            created_at=view.created_at,
            activated_at=view.activated_at,
        )


class TemporaryPasswordResponse(BaseModel):
    user: UserResponse
    temporary_password: str
    notice: str = (
        "Esta senha provisória aparece só agora. Entregue-a à pessoa por um canal seguro; "
        "ela vai trocá-la no primeiro acesso."
    )

    @classmethod
    def of(cls, created: CreatedUser) -> "TemporaryPasswordResponse":
        return cls(
            user=UserResponse.of(created.user), temporary_password=created.temporary_password
        )


class CreateUserRequest(BaseModel):
    login: str = Field(max_length=254)
    profile: str = Field(max_length=40)


class UpdateUserRequest(BaseModel):
    profile: str | None = Field(default=None, max_length=40)
    flags: list[Flag] | None = Field(default=None, max_length=len(Flag))
    status: Literal["active", "disabled"] | None = None


class ProfileResponse(BaseModel):
    id: str
    name: str
    flags: list[Flag]
    builtin: bool

    @classmethod
    def of(cls, profile: Profile) -> "ProfileResponse":
        return cls(
            id=profile.id, name=profile.name, flags=sorted(profile.flags), builtin=profile.builtin
        )


class CreateProfileRequest(BaseModel):
    id: str = Field(max_length=40)
    name: str = Field(max_length=60)
    flags: list[Flag] = Field(max_length=len(Flag))


class UpdateProfileRequest(BaseModel):
    name: str | None = Field(default=None, max_length=60)
    flags: list[Flag] | None = Field(default=None, max_length=len(Flag))


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, UserNotFoundError | ProfileNotFoundError):
        return HTTPException(status.HTTP_404_NOT_FOUND, str(exc))
    if isinstance(exc, LoginTakenError | ProfileConflictError | LastAdminError):
        return HTTPException(status.HTTP_409_CONFLICT, str(exc))
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc))


_HANDLED = (
    UserNotFoundError,
    ProfileNotFoundError,
    LoginTakenError,
    ProfileConflictError,
    LastAdminError,
    InvalidAccessDataError,
)


def create_manage_access_router() -> APIRouter:
    router = APIRouter(prefix="/api/access", tags=["acesso"])

    @router.get("/users", response_model=list[UserResponse])
    async def list_users(_: AdminDep, admin: AccessAdministrationDep) -> list[UserResponse]:
        return [UserResponse.of(view) for view in await admin.list_users()]

    @router.post(
        "/users", response_model=TemporaryPasswordResponse, status_code=status.HTTP_201_CREATED
    )
    async def create_user(
        request: CreateUserRequest, actor: AdminDep, admin: AccessAdministrationDep
    ) -> TemporaryPasswordResponse:
        try:
            created = await admin.create_user(actor.user_id, request.login, request.profile)
        except _HANDLED as exc:
            raise _http_error(exc) from exc
        return TemporaryPasswordResponse.of(created)

    @router.patch("/users/{user_id}", response_model=UserResponse)
    async def update_user(
        user_id: str, request: UpdateUserRequest, actor: AdminDep, admin: AccessAdministrationDep
    ) -> UserResponse:
        changes = UserChanges(
            profile=request.profile,
            flags=frozenset(request.flags) if request.flags is not None else None,
            status=PermissionStatus(request.status) if request.status else None,
        )
        try:
            return UserResponse.of(await admin.update_user(actor.user_id, user_id, changes))
        except _HANDLED as exc:
            raise _http_error(exc) from exc

    @router.post("/users/{user_id}/reset-password", response_model=TemporaryPasswordResponse)
    async def reset_password(
        user_id: str, actor: AdminDep, admin: AccessAdministrationDep
    ) -> TemporaryPasswordResponse:
        try:
            return TemporaryPasswordResponse.of(await admin.reset_password(actor.user_id, user_id))
        except _HANDLED as exc:
            raise _http_error(exc) from exc

    @router.get("/profiles", response_model=list[ProfileResponse])
    async def list_profiles(_: AdminDep, admin: AccessAdministrationDep) -> list[ProfileResponse]:
        return [ProfileResponse.of(profile) for profile in await admin.list_profiles()]

    @router.post("/profiles", response_model=ProfileResponse, status_code=status.HTTP_201_CREATED)
    async def create_profile(
        request: CreateProfileRequest, actor: AdminDep, admin: AccessAdministrationDep
    ) -> ProfileResponse:
        try:
            profile = await admin.create_profile(
                Profile(request.id, request.name, frozenset(request.flags)),
                actor_id=actor.user_id,
            )
        except _HANDLED as exc:
            raise _http_error(exc) from exc
        return ProfileResponse.of(profile)

    @router.patch("/profiles/{profile_id}", response_model=ProfileResponse)
    async def update_profile(
        profile_id: str,
        request: UpdateProfileRequest,
        actor: AdminDep,
        admin: AccessAdministrationDep,
    ) -> ProfileResponse:
        try:
            profile = await admin.update_profile(
                profile_id,
                name=request.name,
                flags=frozenset(request.flags) if request.flags is not None else None,
                actor_id=actor.user_id,
            )
        except _HANDLED as exc:
            raise _http_error(exc) from exc
        return ProfileResponse.of(profile)

    return router
