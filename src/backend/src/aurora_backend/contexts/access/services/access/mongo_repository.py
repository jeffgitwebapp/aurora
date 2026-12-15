"""Repositório de acesso no Mongo: coleções `users`, `permissions` e `profiles`.

Os índices (login único em `users` e `permissions`) são criados na subida pelo
`ensure_indexes` (shared/persistence/mongo.py). Hash e sal ficam como binário (BSON);
as flags, como lista ordenada de nomes.
"""

from datetime import datetime
from typing import Any

from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError

from aurora_backend.contexts.access.services.access.models import (
    LoginTakenError,
    Permission,
    PermissionStatus,
    Profile,
    User,
    UserKind,
    UserNotFoundError,
    parse_flags,
)

Document = dict[str, Any]


class MongoAccessRepository:
    def __init__(self, database: AsyncDatabase[Document]):
        self._users = database["users"]
        self._permissions = database["permissions"]
        self._profiles = database["profiles"]

    async def get_user(self, user_id: str) -> User | None:
        document = await self._users.find_one({"_id": user_id})
        return _user(document) if document else None

    async def get_user_by_login(self, login: str) -> User | None:
        document = await self._users.find_one({"login": login})
        return _user(document) if document else None

    async def insert_user(self, user: User) -> None:
        try:
            await self._users.insert_one(_user_document(user))
        except DuplicateKeyError as exc:
            raise LoginTakenError("Já existe um usuário com este login.") from exc

    async def update_user(self, user: User) -> None:
        result = await self._users.replace_one({"_id": user.id}, _user_document(user))
        if result.matched_count == 0:
            raise UserNotFoundError(user.id)

    async def list_users(self) -> tuple[User, ...]:
        return tuple([_user(document) async for document in self._users.find().sort("login")])

    async def delete_user(self, user_id: str) -> None:
        await self._permissions.delete_one({"_id": user_id})
        await self._users.delete_one({"_id": user_id})

    async def get_permission(self, user_id: str) -> Permission | None:
        document = await self._permissions.find_one({"_id": user_id})
        return _permission(document) if document else None

    async def save_permission(self, permission: Permission) -> None:
        await self._permissions.replace_one(
            {"_id": permission.user_id}, _permission_document(permission), upsert=True
        )

    async def list_permissions(self) -> tuple[Permission, ...]:
        return tuple(
            [_permission(document) async for document in self._permissions.find().sort("login")]
        )

    async def get_profile(self, profile_id: str) -> Profile | None:
        document = await self._profiles.find_one({"_id": profile_id})
        return _profile(document) if document else None

    async def save_profile(self, profile: Profile) -> None:
        await self._profiles.replace_one(
            {"_id": profile.id},
            {
                "_id": profile.id,
                "name": profile.name,
                "flags": sorted(profile.flags),
                "builtin": profile.builtin,
            },
            upsert=True,
        )

    async def list_profiles(self) -> tuple[Profile, ...]:
        return tuple([_profile(document) async for document in self._profiles.find().sort("_id")])


def _user_document(user: User) -> Document:
    return {
        "_id": user.id,
        "login": user.login,
        "kind": user.kind.value,
        "password_salt": user.password_salt,
        "password_hash": user.password_hash,
        "encryption_salt": user.encryption_salt,
        "display_name": user.display_name,
        "must_change_password": user.must_change_password,
        "failed_attempts": user.failed_attempts,
        "locked_until": user.locked_until,
        "created_at": user.created_at,
        "created_by": user.created_by,
    }


def _user(document: Document) -> User:
    return User(
        id=document["_id"],
        login=document["login"],
        kind=UserKind(document["kind"]),
        password_salt=bytes(document["password_salt"]),
        password_hash=bytes(document["password_hash"]),
        encryption_salt=(
            bytes(document["encryption_salt"]) if document.get("encryption_salt") else None
        ),
        display_name=document.get("display_name"),
        must_change_password=bool(document["must_change_password"]),
        failed_attempts=int(document.get("failed_attempts", 0)),
        locked_until=_datetime(document.get("locked_until")),
        created_at=document["created_at"],
        created_by=document.get("created_by"),
    )


def _permission_document(permission: Permission) -> Document:
    return {
        "_id": permission.user_id,
        "user_id": permission.user_id,
        "login": permission.login,
        "profile": permission.profile,
        "status": permission.status.value,
        "flags": sorted(permission.flags),
        "activated_at": permission.activated_at,
        "updated_at": permission.updated_at,
        "updated_by": permission.updated_by,
    }


def _permission(document: Document) -> Permission:
    return Permission(
        user_id=document["user_id"],
        login=document["login"],
        profile=document["profile"],
        status=PermissionStatus(document["status"]),
        flags=parse_flags(document["flags"]),
        activated_at=_datetime(document.get("activated_at")),
        updated_at=document["updated_at"],
        updated_by=document.get("updated_by"),
    )


def _profile(document: Document) -> Profile:
    return Profile(
        id=document["_id"],
        name=document["name"],
        flags=parse_flags(document["flags"]),
        builtin=bool(document.get("builtin", False)),
    )


def _datetime(value: object) -> datetime | None:
    return value if isinstance(value, datetime) else None
