"""Repositório de acesso em memória: sem Mongo configurado e nos testes.

Os dados somem quando o processo reinicia, como as contas do protótipo antes da G2.
"""

from aurora_backend.contexts.access.services.access.models import (
    LoginTakenError,
    Permission,
    Profile,
    User,
    UserNotFoundError,
)


class InMemoryAccessRepository:
    def __init__(self) -> None:
        self._users: dict[str, User] = {}
        self._permissions: dict[str, Permission] = {}
        self._profiles: dict[str, Profile] = {}

    async def get_user(self, user_id: str) -> User | None:
        return self._users.get(user_id)

    async def get_user_by_login(self, login: str) -> User | None:
        return next((user for user in self._users.values() if user.login == login), None)

    async def insert_user(self, user: User) -> None:
        if user.id in self._users or await self.get_user_by_login(user.login) is not None:
            raise LoginTakenError("Já existe um usuário com este login.")
        self._users[user.id] = user

    async def update_user(self, user: User) -> None:
        if user.id not in self._users:
            raise UserNotFoundError(user.id)
        self._users[user.id] = user

    async def list_users(self) -> tuple[User, ...]:
        return tuple(sorted(self._users.values(), key=lambda user: user.login))

    async def delete_user(self, user_id: str) -> None:
        self._users.pop(user_id, None)
        self._permissions.pop(user_id, None)

    async def get_permission(self, user_id: str) -> Permission | None:
        return self._permissions.get(user_id)

    async def save_permission(self, permission: Permission) -> None:
        self._permissions[permission.user_id] = permission

    async def list_permissions(self) -> tuple[Permission, ...]:
        return tuple(sorted(self._permissions.values(), key=lambda item: item.login))

    async def get_profile(self, profile_id: str) -> Profile | None:
        return self._profiles.get(profile_id)

    async def save_profile(self, profile: Profile) -> None:
        self._profiles[profile.id] = profile

    async def list_profiles(self) -> tuple[Profile, ...]:
        return tuple(sorted(self._profiles.values(), key=lambda profile: profile.id))
