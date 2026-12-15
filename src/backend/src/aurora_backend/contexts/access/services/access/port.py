"""Porta do repositório de acesso (usuários, permissões e perfis).

Implementações: Mongo (`mongo_repository.py`) e memória (`memory_repository.py`, usada
quando AURORA_MONGODB_URI não está definida e nos testes).
"""

from typing import Protocol

from aurora_backend.contexts.access.services.access.models import Permission, Profile, User


class AccessRepository(Protocol):
    async def get_user(self, user_id: str) -> User | None: ...

    async def get_user_by_login(self, login: str) -> User | None: ...

    async def insert_user(self, user: User) -> None:
        """Novo usuário; login já usado → LoginTakenError."""
        ...

    async def update_user(self, user: User) -> None:
        """Substitui o usuário de mesmo id; inexistente → UserNotFoundError."""
        ...

    async def list_users(self) -> tuple[User, ...]: ...

    async def delete_user(self, user_id: str) -> None:
        """Apaga o usuário e a permissão dele (exclusão de conta da relatora)."""
        ...

    async def get_permission(self, user_id: str) -> Permission | None: ...

    async def save_permission(self, permission: Permission) -> None:
        """Cria ou substitui a permissão do usuário."""
        ...

    async def list_permissions(self) -> tuple[Permission, ...]: ...

    async def get_profile(self, profile_id: str) -> Profile | None: ...

    async def save_profile(self, profile: Profile) -> None: ...

    async def list_profiles(self) -> tuple[Profile, ...]: ...
