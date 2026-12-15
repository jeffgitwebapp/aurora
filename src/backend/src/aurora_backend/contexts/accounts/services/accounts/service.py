"""Serviço de contas da relatora (G2/T7): usuários no acesso, registros cifrados no banco.

- A conta é um usuário `reporter` (login = apelido minúsculo, `display_name` = como foi
  digitado) com a permissão do perfil `reporter` (flag `report`), no mesmo repositório de
  acesso da equipe: Mongo quando configurado, memória nos testes e sem Mongo.
- Conversas, diário, plano de segurança e progresso nos módulos ficam em
  `reporter_records`, cifrados com AES-GCM. A chave vem da senha (scrypt com um sal
  próprio, separado do sal do hash de login) e só existe na sessão aberta: o banco não
  guarda texto em claro nem a chave. O AAD amarra cada registro ao usuário e ao id.
- Sessão e bloqueio (5 erros → 60 s, contados por apelido, exista ou não a conta, para
  não revelar cadastros) seguem em memória do processo, como antes (V-09).
- Toda rota da relatora exige a flag `report` ativa (G2/T8), lida a cada chamada: sem
  ela, `ReportAccessDeniedError` → `403` (handler em `contexts/accounts/__init__.py`).
"""

import json
import os
import secrets
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from aurora_backend.contexts.access.services.access import (
    AccessRepository,
    Flag,
    InMemoryAccessRepository,
    LoginTakenError,
    Permission,
    PermissionStatus,
    User,
    UserKind,
)
from aurora_backend.contexts.access.services.access.models import BUILTIN_PROFILES
from aurora_backend.contexts.accounts.services.accounts.models import (
    MAX_JOURNAL_ENTRIES,
    MAX_MODULE_SECTION,
    MAX_SAVED_CONVERSATIONS,
    MAX_TRACKED_MODULES,
    MODULE_ID_PATTERN,
    AccountLockedError,
    AccountSession,
    ConversationNotFoundError,
    ConversationSummary,
    InvalidConversationError,
    InvalidCredentialsError,
    InvalidJournalEntryError,
    InvalidModuleProgressError,
    InvalidSessionError,
    JournalEntry,
    JournalEntryNotFoundError,
    ModuleProgress,
    NicknameTakenError,
    ReportAccessDeniedError,
    SafetyPlan,
    SavedConversation,
    SavedMessage,
    TrustedContact,
    validate_journal_entry,
    validate_messages,
    validate_registration,
    validate_safety_plan,
)
from aurora_backend.contexts.accounts.services.accounts.records import (
    InMemoryReporterRecords,
    RecordKind,
    ReporterRecord,
    ReporterRecords,
)
from aurora_backend.shared.security.passwords import derive, hash_password, verify_password

MAX_FAILED_ATTEMPTS = 5
LOCK_SECONDS = 60
SESSION_TTL_SECONDS = 30 * 60
EXCERPT_LENGTH = 80
REPORTER_PROFILE = next(profile for profile in BUILTIN_PROFILES if profile.id == "reporter")
SAFETY_PLAN_ID = "current"
NICKNAME_TAKEN_MESSAGE = "Este apelido já está em uso. Escolha outro."
REPORT_DENIED_MESSAGE = (
    "Esta conta não tem acesso à área logada no momento. Fale com a equipe do Aurora."
)


@dataclass
class _FailedAttempts:
    count: int = 0
    locked_until: float = 0.0


@dataclass
class _Session:
    user_id: str
    nickname: str
    expires_at: float
    # Chave derivada da senha no login; existe só enquanto a sessão está aberta.
    encryption_key: bytes


@dataclass
class AccountService:
    clock: Callable[[], float] = time.monotonic
    wall_clock: Callable[[], float] = time.time
    access: AccessRepository = field(default_factory=InMemoryAccessRepository)
    records: ReporterRecords = field(default_factory=InMemoryReporterRecords)
    _sessions: dict[str, _Session] = field(default_factory=dict)
    # Contado por apelido, exista ou não a conta, para o bloqueio não revelar cadastros.
    _failures: dict[str, _FailedAttempts] = field(default_factory=dict)
    # Hash de referência para gastar o mesmo tempo quando o apelido não existe.
    _dummy_salt: bytes = field(default_factory=lambda: os.urandom(16))

    def use_storage(self, access: AccessRepository, records: ReporterRecords) -> None:
        """Liga o serviço ao armazenamento aberto na subida do app (lifespan)."""
        self.access = access
        self.records = records
        self._sessions.clear()

    async def register(self, nickname: str, password: str) -> AccountSession:
        validate_registration(nickname, password)
        key = nickname.casefold()
        if await self.access.get_user_by_login(key) is not None:
            raise NicknameTakenError(NICKNAME_TAKEN_MESSAGE)
        salt, digest = hash_password(password)
        now = datetime.fromtimestamp(self.wall_clock(), UTC)
        user = User(
            id=uuid.uuid4().hex,
            login=key,
            kind=UserKind.REPORTER,
            password_salt=salt,
            password_hash=digest,
            must_change_password=False,
            created_at=now,
            created_by=None,
            encryption_salt=os.urandom(16),
            display_name=nickname,
        )
        try:
            await self.access.insert_user(user)
        except LoginTakenError as exc:
            raise NicknameTakenError(NICKNAME_TAKEN_MESSAGE) from exc
        await self.access.save_permission(
            Permission(
                user_id=user.id,
                login=key,
                profile=REPORTER_PROFILE.id,
                status=PermissionStatus.ACTIVE,
                flags=REPORTER_PROFILE.flags,
                updated_at=now,
                updated_by=None,
                activated_at=now,
            )
        )
        return self._start_session(user, password)

    async def login(self, nickname: str, password: str) -> AccountSession:
        key = nickname.casefold()
        now = self.clock()
        failures = self._failures.setdefault(key, _FailedAttempts())
        if failures.locked_until > now:
            raise AccountLockedError("Muitas tentativas. Aguarde 1 minuto e tente novamente.")

        user = await self.access.get_user_by_login(key)
        if user is None or user.kind is not UserKind.REPORTER:
            derive(password, self._dummy_salt)
            user = None
        if user is None or not verify_password(password, user.password_salt, user.password_hash):
            failures.count += 1
            if failures.count >= MAX_FAILED_ATTEMPTS:
                failures.count = 0
                failures.locked_until = now + LOCK_SECONDS
            raise InvalidCredentialsError("Apelido ou senha incorretos.")

        self._failures.pop(key, None)
        await self._ensure_report_access(user.id)
        return self._start_session(user, password)

    async def current(self, token: str) -> str:
        return (await self._session(token)).nickname

    async def current_user_id(self, token: str) -> str:
        return (await self._session(token)).user_id

    async def logout(self, token: str) -> None:
        self._sessions.pop(token, None)

    async def save_conversation(
        self,
        token: str,
        messages: tuple[SavedMessage, ...],
    ) -> ConversationSummary:
        session = await self._session(token)
        validate_messages(messages)
        if await self.records.count(session.user_id, RecordKind.CONVERSATION) >= (
            MAX_SAVED_CONVERSATIONS
        ):
            raise InvalidConversationError("Limite de conversas salvas atingido.")

        record = self._seal(
            session,
            RecordKind.CONVERSATION,
            secrets.token_urlsafe(12),
            [{"role": message.role, "text": message.text} for message in messages],
            message_count=len(messages),
        )
        await self.records.put(record)
        return self._summary(session, record)

    async def list_conversations(self, token: str) -> tuple[ConversationSummary, ...]:
        session = await self._session(token)
        stored = await self.records.list(session.user_id, RecordKind.CONVERSATION)
        summaries = [self._summary(session, record) for record in stored]
        return tuple(sorted(summaries, key=lambda summary: summary.saved_at, reverse=True))

    async def get_conversation(self, token: str, conversation_id: str) -> SavedConversation:
        session = await self._session(token)
        record = await self.records.get(session.user_id, RecordKind.CONVERSATION, conversation_id)
        if record is None:
            raise ConversationNotFoundError("Conversa não encontrada.")
        return SavedConversation(
            id=conversation_id,
            saved_at=record.saved_at,
            messages=self._messages(session, record),
        )

    async def delete_conversation(self, token: str, conversation_id: str) -> None:
        session = await self._session(token)
        if not await self.records.delete(session.user_id, RecordKind.CONVERSATION, conversation_id):
            raise ConversationNotFoundError("Conversa não encontrada.")

    async def list_module_progress(self, token: str) -> tuple[ModuleProgress, ...]:
        session = await self._session(token)
        stored = await self.records.list(session.user_id, RecordKind.MODULE_PROGRESS)
        return tuple(self._progress(session, record) for record in stored)

    async def save_module_progress(
        self,
        token: str,
        module_id: str,
        section: int,
        completed: bool,
    ) -> ModuleProgress:
        session = await self._session(token)
        if not MODULE_ID_PATTERN.fullmatch(module_id) or not 0 <= section <= MAX_MODULE_SECTION:
            raise InvalidModuleProgressError("Progresso inválido.")
        stored = await self.records.get(session.user_id, RecordKind.MODULE_PROGRESS, module_id)
        previous = self._progress(session, stored) if stored is not None else None
        if previous is None and (
            await self.records.count(session.user_id, RecordKind.MODULE_PROGRESS)
            >= MAX_TRACKED_MODULES
        ):
            raise InvalidModuleProgressError("Limite de módulos acompanhados atingido.")
        progress = ModuleProgress(
            module_id=module_id,
            section=section,
            # Uma vez concluído, rever o módulo não desfaz a conclusão.
            completed=completed or (previous is not None and previous.completed),
        )
        await self.records.put(
            self._seal(
                session,
                RecordKind.MODULE_PROGRESS,
                module_id,
                {"section": progress.section, "completed": progress.completed},
            )
        )
        return progress

    async def list_journal(self, token: str) -> tuple[JournalEntry, ...]:
        session = await self._session(token)
        stored = await self.records.list(session.user_id, RecordKind.JOURNAL)
        entries = [self._journal_entry(session, record) for record in stored]
        return tuple(
            sorted(
                entries,
                key=lambda entry: (entry.entry_date, entry.entry_time or ""),
                reverse=True,
            )
        )

    async def save_journal_entry(
        self,
        token: str,
        entry_id: str | None,
        entry_date: str,
        entry_time: str | None,
        description: str,
    ) -> JournalEntry:
        session = await self._session(token)
        validate_journal_entry(
            entry_date,
            entry_time,
            description,
            datetime.fromtimestamp(self.wall_clock()).date(),
        )
        if entry_id is None:
            if await self.records.count(session.user_id, RecordKind.JOURNAL) >= (
                MAX_JOURNAL_ENTRIES
            ):
                raise InvalidJournalEntryError("Limite de registros atingido.")
            entry_id = secrets.token_urlsafe(12)
        elif await self.records.get(session.user_id, RecordKind.JOURNAL, entry_id) is None:
            raise JournalEntryNotFoundError("Registro não encontrado.")

        record = self._seal(
            session,
            RecordKind.JOURNAL,
            entry_id,
            {"date": entry_date, "time": entry_time, "description": description},
        )
        await self.records.put(record)
        return self._journal_entry(session, record)

    async def delete_journal_entry(self, token: str, entry_id: str) -> None:
        session = await self._session(token)
        if not await self.records.delete(session.user_id, RecordKind.JOURNAL, entry_id):
            raise JournalEntryNotFoundError("Registro não encontrado.")

    async def get_safety_plan(self, token: str) -> SafetyPlan:
        session = await self._session(token)
        record = await self.records.get(session.user_id, RecordKind.SAFETY_PLAN, SAFETY_PLAN_ID)
        if record is None:
            return SafetyPlan(contacts=(), notes="", updated_at=None)
        payload = self._open(session, record)
        return SafetyPlan(
            contacts=tuple(TrustedContact(**contact) for contact in payload["contacts"]),
            notes=payload["notes"],
            updated_at=record.saved_at,
        )

    async def save_safety_plan(
        self,
        token: str,
        contacts: tuple[TrustedContact, ...],
        notes: str,
    ) -> SafetyPlan:
        session = await self._session(token)
        validate_safety_plan(contacts, notes)
        payload = {
            "contacts": [{"name": c.name.strip(), "phone": c.phone.strip()} for c in contacts],
            "notes": notes,
        }
        await self.records.put(self._seal(session, RecordKind.SAFETY_PLAN, SAFETY_PLAN_ID, payload))
        return await self.get_safety_plan(token)

    async def delete_account(self, token: str) -> None:
        session = await self._session(token)
        await self.records.delete_all(session.user_id)
        await self.access.delete_user(session.user_id)
        user_key = session.nickname.casefold()
        self._failures.pop(user_key, None)
        for other_token in [
            other_token
            for other_token, other in self._sessions.items()
            if other.user_id == session.user_id
        ]:
            del self._sessions[other_token]

    async def _session(self, token: str) -> _Session:
        session = self._sessions.get(token)
        if session is None or session.expires_at <= self.clock():
            self._sessions.pop(token, None)
            raise InvalidSessionError("Sessão encerrada.")
        if await self.access.get_user(session.user_id) is None:
            self._sessions.pop(token, None)
            raise InvalidSessionError("Sessão encerrada.")
        # Lida do banco a cada chamada (GR-03): desativar vale na requisição seguinte.
        await self._ensure_report_access(session.user_id)
        return session

    async def _ensure_report_access(self, user_id: str) -> None:
        permission = await self.access.get_permission(user_id)
        if permission is None or not permission.allows(Flag.REPORT):
            raise ReportAccessDeniedError(REPORT_DENIED_MESSAGE)

    def _start_session(self, user: User, password: str) -> AccountSession:
        assert user.encryption_salt is not None  # toda relatora tem sal de cifra
        token = secrets.token_urlsafe(32)
        nickname = user.display_name or user.login
        self._sessions[token] = _Session(
            user_id=user.id,
            nickname=nickname,
            expires_at=self.clock() + SESSION_TTL_SECONDS,
            encryption_key=derive(password, user.encryption_salt),
        )
        return AccountSession(nickname=nickname, token=token)

    @staticmethod
    def _associated_data(user_id: str, kind: RecordKind, record_id: str) -> bytes:
        return f"{user_id}:{kind.value}:{record_id}".encode()

    def _seal(
        self,
        session: _Session,
        kind: RecordKind,
        record_id: str,
        payload: Any,
        *,
        message_count: int = 0,
    ) -> ReporterRecord:
        nonce = os.urandom(12)
        return ReporterRecord(
            user_id=session.user_id,
            kind=kind,
            record_id=record_id,
            saved_at=self.wall_clock(),
            nonce=nonce,
            ciphertext=AESGCM(session.encryption_key).encrypt(
                nonce,
                json.dumps(payload).encode(),
                self._associated_data(session.user_id, kind, record_id),
            ),
            message_count=message_count,
        )

    def _open(self, session: _Session, record: ReporterRecord) -> Any:
        return json.loads(
            AESGCM(session.encryption_key).decrypt(
                record.nonce,
                record.ciphertext,
                self._associated_data(session.user_id, record.kind, record.record_id),
            )
        )

    def _messages(self, session: _Session, record: ReporterRecord) -> tuple[SavedMessage, ...]:
        return tuple(SavedMessage(**message) for message in self._open(session, record))

    def _progress(self, session: _Session, record: ReporterRecord) -> ModuleProgress:
        payload = self._open(session, record)
        return ModuleProgress(
            module_id=record.record_id,
            section=payload["section"],
            completed=payload["completed"],
        )

    def _journal_entry(self, session: _Session, record: ReporterRecord) -> JournalEntry:
        payload = self._open(session, record)
        return JournalEntry(
            id=record.record_id,
            entry_date=payload["date"],
            entry_time=payload["time"],
            description=payload["description"],
            updated_at=record.saved_at,
        )

    def _summary(self, session: _Session, record: ReporterRecord) -> ConversationSummary:
        messages = self._messages(session, record)
        first_text = next(
            (message.text for message in messages if message.role == "user"),
            messages[0].text,
        )
        excerpt = " ".join(first_text.split())
        if len(excerpt) > EXCERPT_LENGTH:
            excerpt = f"{excerpt[:EXCERPT_LENGTH].rstrip()}…"
        return ConversationSummary(
            id=record.record_id,
            saved_at=record.saved_at,
            message_count=record.message_count,
            excerpt=excerpt,
        )
