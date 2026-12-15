"""Contratos HTTP do contexto Acesso."""

from pydantic import BaseModel, Field

from aurora_backend.contexts.access.services.access.service import StaffIdentity


class StaffLoginRequest(BaseModel):
    login: str = Field(max_length=254)
    password: str = Field(max_length=128)


class StaffLoginResponse(BaseModel):
    token: str
    login: str
    must_change_password: bool


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(max_length=128)
    new_password: str = Field(max_length=128)


class StaffIdentityResponse(BaseModel):
    login: str
    profile: str
    profile_name: str
    status: str
    must_change_password: bool
    flags: list[str]
    screens: list[str]
    notice: str | None

    @classmethod
    def of(cls, identity: StaffIdentity) -> "StaffIdentityResponse":
        return cls(
            login=identity.login,
            profile=identity.profile,
            profile_name=identity.profile_name,
            status=identity.status.value,
            must_change_password=identity.must_change_password,
            flags=sorted(identity.flags),
            screens=list(identity.screens),
            notice=identity.notice,
        )
