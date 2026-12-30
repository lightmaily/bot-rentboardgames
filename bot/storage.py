from __future__ import annotations

import asyncio
import json
import logging
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from redis.asyncio import Redis
from redis.exceptions import WatchError

from bot.config import Config, validate_redis_prefix

logger = logging.getLogger(__name__)

INITIAL_GAMES: tuple[str, ...] = (
    "Нуар",
    "Бункер",
    "Манчкин",
    "Crypto Boss",
    "Шахматы",
    "UNO All Wild",
    "UNO Teams",
    "UNO No Mercy",
    "DOS",
    "ONO99",
)

INITIAL_GAME_DESCRIPTIONS: dict[str, str] = {
    "Нуар": "2–9 игроков · 15–30 мин · дедукция и скрытые роли",
    "Бункер": "4–16 игроков · 30–60 мин · дискуссионная игра на выживание",
    "Манчкин": "3–6 игроков · 60–90 мин · весёлая пародия на RPG",
    "Crypto Boss": "2–6 игроков · 30–60 мин · экономическая стратегия",
    "Шахматы": "2 игрока · 15–60 мин · классическая стратегия",
    "UNO All Wild": "2–10 игроков · 15–20 мин · все карты дикие, быстрый хаос",
    "UNO Teams": "4–8 игроков · 20–30 мин · командная версия UNO",
    "UNO No Mercy": "2–6 игроков · 20–30 мин · жёсткая версия UNO с крупными штрафами",
    "DOS": "2–4 игрока · 20–30 мин · продолжение UNO с двумя стопками сброса",
    "ONO99": "2–6 игроков · 15–20 мин · карточная арифметика, не превысь 99",
}


@dataclass(frozen=True)
class GameWithStatus:
    id: int
    name: str
    is_active: bool
    description: str | None = None
    return_checklist: str | None = None
    loan_id: int | None = None
    borrower_id: int | None = None
    borrower_name: str | None = None
    borrower_username: str | None = None
    taken_at: str | None = None
    due_date: date | None = None

    @property
    def is_taken(self) -> bool:
        return self.loan_id is not None


@dataclass(frozen=True)
class ExtensionRequest:
    id: int
    user_id: int
    user_name: str
    username: str | None
    loan_ids: tuple[int, ...]
    game_names: tuple[str, ...]
    comment: str
    days: int
    status: str  # "pending" | "approved" | "rejected"
    created_at: str


@dataclass(frozen=True)
class CollectionStats:
    total_games: int
    taken_games: int
    free_games: int
    total_loans: int
    active_loans: int
    completed_loans: int
    top_games: tuple[tuple[str, int], ...]
    top_borrowers: tuple[tuple[str, int], ...]
    avg_days_held: float | None


@dataclass(frozen=True)
class LoanRecord:
    id: int
    game_id: int
    game_name: str
    user_id: int
    user_name: str
    username: str | None
    taken_at: str
    due_date: date
    take_comment: str | None
    take_photo_file_id: str
    returned_at: str | None = None
    return_photo_file_id: str | None = None
    return_comment: str | None = None
    returned_by_admin: bool = False
    last_reminded_at: date | None = None
    last_reminder_type: str | None = None


class GamesAlreadyTakenError(Exception):
    """Raised when one or more selected games are already borrowed."""

    def __init__(self, taken_games: list[GameWithStatus]) -> None:
        self.taken_games = taken_games
        names = ", ".join(g.name for g in taken_games)
        super().__init__(f"Games already taken: {names}")


class GameNotFoundError(Exception):
    """Raised when one or more requested games do not exist or are inactive."""


class Storage(Protocol):
    """Common async storage interface implemented by Redis and local fallback."""

    backend_name: str

    async def init(self) -> None: ...
    async def ping(self) -> bool: ...
    async def close(self) -> None: ...
    async def is_user_authorized(self, user_id: int) -> bool: ...
    async def authorize_user(self, user_id: int, full_name: str, username: str | None) -> None: ...
    async def list_active_games_with_status(self) -> list[GameWithStatus]: ...
    async def get_game_with_status(self, game_id: int) -> GameWithStatus | None: ...
    async def add_game(self, name: str) -> tuple[int, bool]: ...
    async def archive_game(self, game_id: int) -> bool: ...
    async def update_game_info(
        self,
        game_id: int,
        *,
        description: str | None = None,
        return_checklist: str | None = None,
        update_description: bool = False,
        update_checklist: bool = False,
    ) -> GameWithStatus | None: ...
    async def subscribe_waitlist(self, game_id: int, user_id: int) -> bool: ...
    async def pop_waitlist(self, game_id: int) -> list[int]: ...
    async def create_extension_request(
        self,
        user_id: int,
        user_name: str,
        username: str | None,
        loan_ids: list[int],
        comment: str,
        days: int = 7,
    ) -> ExtensionRequest | None: ...
    async def resolve_extension_request(
        self,
        request_id: int,
        approve: bool,
    ) -> tuple[ExtensionRequest | None, list[LoanRecord]]: ...
    async def get_stats(self) -> CollectionStats: ...
    async def create_loans(
        self,
        game_ids: list[int],
        user_id: int,
        user_name: str,
        username: str | None,
        due_date: date,
        take_photo_file_id: str,
        take_comment: str | None = None,
        now: datetime | None = None,
    ) -> list[LoanRecord]: ...
    async def get_all_active_loans(self) -> list[LoanRecord]: ...
    async def get_user_active_loans(self, user_id: int) -> list[LoanRecord]: ...
    async def return_loans(
        self,
        loan_ids: list[int],
        user_id: int,
        return_photo_file_id: str,
        return_comment: str | None = None,
        now: datetime | None = None,
    ) -> list[LoanRecord]: ...
    async def force_return_loan(
        self,
        loan_id: int,
        now: datetime | None = None,
    ) -> LoanRecord | None: ...
    async def get_history(self, limit: int = 10) -> list[LoanRecord]: ...
    async def clear_history(self) -> int: ...
    async def extend_loans_due_date(
        self,
        loan_ids: list[int],
        user_id: int,
        days: int = 7,
    ) -> list[LoanRecord]: ...
    async def update_loan_due_date(
        self,
        loan_id: int,
        user_id: int,
        new_due_date: date,
    ) -> LoanRecord | None: ...
    async def get_loans_needing_reminders(
        self,
        today: date,
    ) -> tuple[list[LoanRecord], list[LoanRecord]]: ...
    async def mark_loans_reminded(
        self,
        loan_ids: list[int],
        reminded_date: date,
        reminder_type: str,
    ) -> None: ...


def _game_sort_key(name: str) -> str:
    """Case-insensitive alphabetical sort key with Russian 'ё' normalized to 'е'."""
    return name.casefold().replace("ё", "е")


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    return date.fromisoformat(value)


def _loan_to_dict(loan: LoanRecord) -> dict[str, Any]:
    return {
        "id": loan.id,
        "game_id": loan.game_id,
        "game_name": loan.game_name,
        "user_id": loan.user_id,
        "user_name": loan.user_name,
        "username": loan.username,
        "taken_at": loan.taken_at,
        "due_date": loan.due_date.isoformat(),
        "take_comment": loan.take_comment,
        "take_photo_file_id": loan.take_photo_file_id,
        "returned_at": loan.returned_at,
        "return_photo_file_id": loan.return_photo_file_id,
        "return_comment": loan.return_comment,
        "returned_by_admin": loan.returned_by_admin,
        "last_reminded_at": loan.last_reminded_at.isoformat() if loan.last_reminded_at else None,
        "last_reminder_type": loan.last_reminder_type,
    }


def _dict_to_loan(data: dict[str, Any]) -> LoanRecord:
    return LoanRecord(
        id=int(data["id"]),
        game_id=int(data["game_id"]),
        game_name=str(data["game_name"]),
        user_id=int(data["user_id"]),
        user_name=str(data["user_name"]),
        username=data.get("username"),
        taken_at=str(data["taken_at"]),
        due_date=date.fromisoformat(data["due_date"]),
        take_comment=data.get("take_comment"),
        take_photo_file_id=str(data["take_photo_file_id"]),
        returned_at=data.get("returned_at"),
        return_photo_file_id=data.get("return_photo_file_id"),
        return_comment=data.get("return_comment"),
        returned_by_admin=bool(data.get("returned_by_admin", False)),
        last_reminded_at=_parse_date(data.get("last_reminded_at")),
        last_reminder_type=data.get("last_reminder_type"),
    )


def _game_with_status(
    game_data: dict[str, Any],
    active_loan: LoanRecord | None,
) -> GameWithStatus:
    return GameWithStatus(
        id=int(game_data["id"]),
        name=str(game_data["name"]),
        is_active=bool(game_data["is_active"]),
        description=game_data.get("description") or None,
        return_checklist=game_data.get("return_checklist") or None,
        loan_id=active_loan.id if active_loan else None,
        borrower_id=active_loan.user_id if active_loan else None,
        borrower_name=active_loan.user_name if active_loan else None,
        borrower_username=active_loan.username if active_loan else None,
        taken_at=active_loan.taken_at if active_loan else None,
        due_date=active_loan.due_date if active_loan else None,
    )


def _dict_to_ext_request(data: dict[str, Any]) -> ExtensionRequest:
    return ExtensionRequest(
        id=int(data["id"]),
        user_id=int(data["user_id"]),
        user_name=str(data["user_name"]),
        username=data.get("username"),
        loan_ids=tuple(int(x) for x in data["loan_ids"]),
        game_names=tuple(str(x) for x in data["game_names"]),
        comment=str(data["comment"]),
        days=int(data.get("days", 7)),
        status=str(data["status"]),
        created_at=str(data["created_at"]),
    )


def _compute_stats(
    active_games: list[GameWithStatus],
    all_loans: list[LoanRecord],
) -> CollectionStats:
    taken_count = sum(1 for g in active_games if g.is_taken)
    active_loans_count = sum(1 for l in all_loans if l.returned_at is None)
    completed = [l for l in all_loans if l.returned_at is not None]

    game_counts: Counter[str] = Counter(l.game_name for l in all_loans)
    borrower_counts: Counter[str] = Counter(
        f"{l.user_name} (@{l.username})" if l.username else l.user_name
        for l in all_loans
    )

    durations: list[float] = []
    for l in completed:
        try:
            taken_dt = datetime.fromisoformat(l.taken_at)
            ret_dt = datetime.fromisoformat(l.returned_at or "")
            diff_days = max(0.0, (ret_dt - taken_dt).total_seconds() / 86400.0)
            durations.append(diff_days)
        except ValueError:
            continue

    avg_days = round(sum(durations) / len(durations), 1) if durations else None

    return CollectionStats(
        total_games=len(active_games),
        taken_games=taken_count,
        free_games=len(active_games) - taken_count,
        total_loans=len(all_loans),
        active_loans=active_loans_count,
        completed_loans=len(completed),
        top_games=tuple(game_counts.most_common(5)),
        top_borrowers=tuple(borrower_counts.most_common(5)),
        avg_days_held=avg_days,
    )


def _select_reminders(
    active_loans: list[LoanRecord],
    today: date,
) -> tuple[list[LoanRecord], list[LoanRecord]]:
    """Classify active loans into (upcoming, overdue) needing reminders on `today`."""
    upcoming: list[LoanRecord] = []
    overdue: list[LoanRecord] = []

    for loan in active_loans:
        days_left = (loan.due_date - today).days
        if 0 <= days_left <= 1:
            if loan.last_reminder_type != "upcoming" and loan.last_reminded_at != today:
                upcoming.append(loan)
        elif days_left < 0:
            if loan.last_reminder_type != "overdue" or loan.last_reminded_at is None:
                overdue.append(loan)
            elif (today - loan.last_reminded_at).days >= 3:
                overdue.append(loan)

    return upcoming, overdue


class RedisGameStorage:
    """Async Redis storage with strict `{REDIS_KEY_PREFIX}:*` key isolation."""

    backend_name = "redis"

    def __init__(
        self,
        redis_client: Redis,
        timezone: ZoneInfo,
        prefix: str = "boardgames",
    ) -> None:
        self.prefix = validate_redis_prefix(prefix)
        self.redis = redis_client
        self.timezone = timezone

    @classmethod
    def from_url(
        cls,
        redis_url: str,
        timezone: ZoneInfo,
        prefix: str = "boardgames",
    ) -> RedisGameStorage:
        validated_prefix = validate_redis_prefix(prefix)
        client = Redis.from_url(
            redis_url,
            decode_responses=True,
            health_check_interval=30,
            socket_connect_timeout=10,
            socket_timeout=10,
        )
        return cls(redis_client=client, timezone=timezone, prefix=validated_prefix)

    def k(self, *parts: str) -> str:
        """Build a strictly isolated Redis key under `{REDIS_KEY_PREFIX}:*`."""
        return f"{self.prefix}:{':'.join(parts)}"

    def _now_dt(self, now: datetime | None = None) -> datetime:
        return now if now is not None else datetime.now(self.timezone)

    def _now_iso(self, now: datetime | None = None) -> str:
        return self._now_dt(now).isoformat(timespec="seconds")

    async def ping(self) -> bool:
        return bool(await self.redis.ping())

    async def close(self) -> None:
        await self.redis.aclose()

    async def init(self) -> None:
        """Verify Redis connection and seed starter games if `{prefix}:games` is empty."""
        await self.redis.ping()

        games_key = self.k("games")
        seq_key = self.k("seq", "game")

        async with self.redis.pipeline(transaction=True) as pipe:
            while True:
                try:
                    await pipe.watch(games_key, seq_key)
                    existing_count = await pipe.hlen(games_key)
                    if existing_count > 0:
                        await pipe.unwatch()
                        return

                    now_iso = self._now_iso()
                    mapping: dict[str, str] = {}
                    for idx, name in enumerate(INITIAL_GAMES, start=1):
                        mapping[str(idx)] = json.dumps(
                            {
                                "id": idx,
                                "name": name,
                                "is_active": True,
                                "description": INITIAL_GAME_DESCRIPTIONS.get(name),
                                "return_checklist": None,
                                "created_at": now_iso,
                            },
                            ensure_ascii=False,
                        )

                    pipe.multi()
                    pipe.hset(games_key, mapping=mapping)
                    pipe.set(seq_key, len(INITIAL_GAMES))
                    await pipe.execute()
                    return
                except WatchError:
                    continue

    # --- Access control ---

    async def is_user_authorized(self, user_id: int) -> bool:
        return bool(await self.redis.hexists(self.k("auth_users"), str(user_id)))

    async def authorize_user(
        self,
        user_id: int,
        full_name: str,
        username: str | None,
    ) -> None:
        payload = json.dumps(
            {
                "user_id": user_id,
                "full_name": full_name,
                "username": username,
                "authorized_at": self._now_iso(),
            },
            ensure_ascii=False,
        )
        await self.redis.hset(self.k("auth_users"), str(user_id), payload)

    # --- Internal helpers ---

    async def _load_all_games_dict(self) -> dict[int, dict[str, Any]]:
        raw = await self.redis.hgetall(self.k("games"))
        return {int(k): json.loads(v) for k, v in raw.items()}

    async def _load_active_loans_by_game(self) -> dict[int, LoanRecord]:
        active_map = await self.redis.hgetall(self.k("loans", "active"))
        if not active_map:
            return {}

        loan_ids = list(active_map.values())
        raw_loans = await self.redis.hmget(self.k("loans"), loan_ids)
        loans_by_id: dict[str, LoanRecord] = {}
        for lid, raw in zip(loan_ids, raw_loans):
            if raw:
                loans_by_id[str(lid)] = _dict_to_loan(json.loads(raw))

        result: dict[int, LoanRecord] = {}
        for gid_str, lid_str in active_map.items():
            loan = loans_by_id.get(str(lid_str))
            if loan is not None and loan.returned_at is None:
                result[int(gid_str)] = loan
        return result

    # --- Games catalog ---

    async def list_active_games_with_status(self) -> list[GameWithStatus]:
        games = await self._load_all_games_dict()
        active_loans = await self._load_active_loans_by_game()
        result = [
            _game_with_status(g, active_loans.get(gid))
            for gid, g in games.items()
            if g.get("is_active", True)
        ]
        result.sort(key=lambda g: (_game_sort_key(g.name), g.id))
        return result

    async def get_game_with_status(self, game_id: int) -> GameWithStatus | None:
        raw_game = await self.redis.hget(self.k("games"), str(game_id))
        if not raw_game:
            return None
        game_data = json.loads(raw_game)

        active_loan_id = await self.redis.hget(self.k("loans", "active"), str(game_id))
        active_loan: LoanRecord | None = None
        if active_loan_id:
            raw_loan = await self.redis.hget(self.k("loans"), str(active_loan_id))
            if raw_loan:
                candidate = _dict_to_loan(json.loads(raw_loan))
                if candidate.returned_at is None:
                    active_loan = candidate
        return _game_with_status(game_data, active_loan)

    async def add_game(self, name: str) -> tuple[int, bool]:
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Название игры не может быть пустым.")
        folded = clean_name.casefold()

        games_key = self.k("games")
        seq_key = self.k("seq", "game")

        async with self.redis.pipeline(transaction=True) as pipe:
            while True:
                try:
                    await pipe.watch(games_key, seq_key)
                    raw_games = await pipe.hgetall(games_key)
                    existing: dict[str, Any] | None = None
                    for v in raw_games.values():
                        g = json.loads(v)
                        if str(g["name"]).casefold() == folded:
                            existing = g
                            break

                    if existing is not None:
                        if existing.get("is_active", True):
                            await pipe.unwatch()
                            raise ValueError(f"Игра «{clean_name}» уже есть в коллекции.")
                        existing["is_active"] = True
                        existing["name"] = clean_name
                        pipe.multi()
                        pipe.hset(
                            games_key,
                            str(existing["id"]),
                            json.dumps(existing, ensure_ascii=False),
                        )
                        await pipe.execute()
                        return int(existing["id"]), True

                    current_seq = int(await pipe.get(seq_key) or 0)
                    new_id = max(current_seq, max((int(k) for k in raw_games), default=0)) + 1
                    new_game = {
                        "id": new_id,
                        "name": clean_name,
                        "is_active": True,
                        "created_at": self._now_iso(),
                    }
                    pipe.multi()
                    pipe.set(seq_key, new_id)
                    pipe.hset(games_key, str(new_id), json.dumps(new_game, ensure_ascii=False))
                    await pipe.execute()
                    return new_id, False
                except WatchError:
                    continue

    async def archive_game(self, game_id: int) -> bool:
        games_key = self.k("games")
        async with self.redis.pipeline(transaction=True) as pipe:
            while True:
                try:
                    await pipe.watch(games_key)
                    raw = await pipe.hget(games_key, str(game_id))
                    if not raw:
                        await pipe.unwatch()
                        return False
                    game = json.loads(raw)
                    if not game.get("is_active", True):
                        await pipe.unwatch()
                        return False
                    game["is_active"] = False
                    pipe.multi()
                    pipe.hset(games_key, str(game_id), json.dumps(game, ensure_ascii=False))
                    await pipe.execute()
                    return True
                except WatchError:
                    continue

    # --- Borrowing & returning ---

    async def create_loans(
        self,
        game_ids: list[int],
        user_id: int,
        user_name: str,
        username: str | None,
        due_date: date,
        take_photo_file_id: str,
        take_comment: str | None = None,
        now: datetime | None = None,
    ) -> list[LoanRecord]:
        unique_ids = list(dict.fromkeys(game_ids))
        if not unique_ids:
            raise ValueError("At least one game must be selected.")

        games_key = self.k("games")
        active_key = self.k("loans", "active")
        loans_key = self.k("loans")
        seq_key = self.k("seq", "loan")
        history_key = self.k("loans", "history")

        now_dt = self._now_dt(now)
        taken_at_iso = now_dt.isoformat(timespec="seconds")
        history_score = now_dt.timestamp()

        async with self.redis.pipeline(transaction=True) as pipe:
            while True:
                try:
                    await pipe.watch(games_key, active_key, seq_key)

                    raw_games = await pipe.hmget(games_key, [str(gid) for gid in unique_ids])
                    games: list[dict[str, Any]] = []
                    for raw in raw_games:
                        if raw:
                            g = json.loads(raw)
                            if g.get("is_active", True):
                                games.append(g)

                    if len(games) != len(unique_ids):
                        await pipe.unwatch()
                        raise GameNotFoundError("Одна или несколько выбранных игр не найдены.")

                    games.sort(key=lambda g: int(g["id"]))

                    active_loan_ids = await pipe.hmget(
                        active_key,
                        [str(g["id"]) for g in games],
                    )
                    taken_games: list[GameWithStatus] = []
                    for g, lid in zip(games, active_loan_ids):
                        if lid:
                            raw_loan = await pipe.hget(loans_key, str(lid))
                            loan_obj = _dict_to_loan(json.loads(raw_loan)) if raw_loan else None
                            taken_games.append(_game_with_status(g, loan_obj))

                    if taken_games:
                        await pipe.unwatch()
                        raise GamesAlreadyTakenError(taken_games)

                    current_seq = int(await pipe.get(seq_key) or 0)
                    created_loans: list[LoanRecord] = []
                    loans_mapping: dict[str, str] = {}
                    active_mapping: dict[str, str] = {}
                    history_mapping: dict[str, float] = {}

                    for offset, g in enumerate(games, start=1):
                        loan_id = current_seq + offset
                        record = LoanRecord(
                            id=loan_id,
                            game_id=int(g["id"]),
                            game_name=str(g["name"]),
                            user_id=user_id,
                            user_name=user_name,
                            username=username,
                            taken_at=taken_at_iso,
                            due_date=due_date,
                            take_comment=take_comment,
                            take_photo_file_id=take_photo_file_id,
                        )
                        created_loans.append(record)
                        loans_mapping[str(loan_id)] = json.dumps(
                            _loan_to_dict(record),
                            ensure_ascii=False,
                        )
                        active_mapping[str(record.game_id)] = str(loan_id)
                        history_mapping[str(loan_id)] = history_score + (loan_id * 1e-6)

                    pipe.multi()
                    pipe.set(seq_key, current_seq + len(games))
                    pipe.hset(loans_key, mapping=loans_mapping)
                    pipe.hset(active_key, mapping=active_mapping)
                    pipe.zadd(history_key, history_mapping)
                    await pipe.execute()
                    created_loans.sort(key=lambda l: (_game_sort_key(l.game_name), l.id))
                    return created_loans
                except WatchError:
                    continue

    async def get_all_active_loans(self) -> list[LoanRecord]:
        active_by_game = await self._load_active_loans_by_game()
        loans = list(active_by_game.values())
        loans.sort(key=lambda l: (_game_sort_key(l.game_name), l.id))
        return loans

    async def get_user_active_loans(self, user_id: int) -> list[LoanRecord]:
        loans = await self.get_all_active_loans()
        return [loan for loan in loans if loan.user_id == user_id]

    async def return_loans(
        self,
        loan_ids: list[int],
        user_id: int,
        return_photo_file_id: str,
        return_comment: str | None = None,
        now: datetime | None = None,
    ) -> list[LoanRecord]:
        unique_ids = list(dict.fromkeys(loan_ids))
        if not unique_ids:
            return []

        loans_key = self.k("loans")
        active_key = self.k("loans", "active")
        history_key = self.k("loans", "history")

        now_dt = self._now_dt(now)
        returned_at_iso = now_dt.isoformat(timespec="seconds")
        history_score = now_dt.timestamp()

        async with self.redis.pipeline(transaction=True) as pipe:
            while True:
                try:
                    await pipe.watch(loans_key, active_key)
                    raw_loans = await pipe.hmget(loans_key, [str(lid) for lid in unique_ids])

                    updated_loans: list[LoanRecord] = []
                    loans_mapping: dict[str, str] = {}
                    game_ids_to_free: list[str] = []
                    history_mapping: dict[str, float] = {}

                    for raw in raw_loans:
                        if not raw:
                            continue
                        data = json.loads(raw)
                        if int(data["user_id"]) != user_id or data.get("returned_at") is not None:
                            continue
                        data["returned_at"] = returned_at_iso
                        data["return_photo_file_id"] = return_photo_file_id
                        data["return_comment"] = return_comment
                        record = _dict_to_loan(data)
                        updated_loans.append(record)
                        loans_mapping[str(record.id)] = json.dumps(data, ensure_ascii=False)
                        game_ids_to_free.append(str(record.game_id))
                        history_mapping[str(record.id)] = history_score + (record.id * 1e-6)

                    if not updated_loans:
                        await pipe.unwatch()
                        return []

                    updated_loans.sort(key=lambda l: (_game_sort_key(l.game_name), l.id))
                    pipe.multi()
                    pipe.hset(loans_key, mapping=loans_mapping)
                    pipe.hdel(active_key, *game_ids_to_free)
                    pipe.zadd(history_key, history_mapping)
                    await pipe.execute()
                    return updated_loans
                except WatchError:
                    continue

    async def force_return_loan(
        self,
        loan_id: int,
        now: datetime | None = None,
    ) -> LoanRecord | None:
        loans_key = self.k("loans")
        active_key = self.k("loans", "active")
        history_key = self.k("loans", "history")

        now_dt = self._now_dt(now)
        returned_at_iso = now_dt.isoformat(timespec="seconds")
        history_score = now_dt.timestamp() + (loan_id * 1e-6)

        async with self.redis.pipeline(transaction=True) as pipe:
            while True:
                try:
                    await pipe.watch(loans_key, active_key)
                    raw = await pipe.hget(loans_key, str(loan_id))
                    if not raw:
                        await pipe.unwatch()
                        return None
                    data = json.loads(raw)
                    if data.get("returned_at") is not None:
                        await pipe.unwatch()
                        return None

                    data["returned_at"] = returned_at_iso
                    data["returned_by_admin"] = True
                    data["return_comment"] = "Принудительный возврат администратором"
                    record = _dict_to_loan(data)

                    pipe.multi()
                    pipe.hset(loans_key, str(loan_id), json.dumps(data, ensure_ascii=False))
                    pipe.hdel(active_key, str(record.game_id))
                    pipe.zadd(history_key, {str(loan_id): history_score})
                    await pipe.execute()
                    return record
                except WatchError:
                    continue

    async def get_history(self, limit: int = 10) -> list[LoanRecord]:
        if limit <= 0:
            return []
        loan_ids = await self.redis.zrevrange(self.k("loans", "history"), 0, limit - 1)
        if not loan_ids:
            return []
        raw_loans = await self.redis.hmget(self.k("loans"), loan_ids)
        return [_dict_to_loan(json.loads(raw)) for raw in raw_loans if raw]

    async def clear_history(self) -> int:
        """Delete completed (returned) loan records from history without touching active loans."""
        loans_key = self.k("loans")
        history_key = self.k("loans", "history")

        async with self.redis.pipeline(transaction=True) as pipe:
            while True:
                try:
                    await pipe.watch(loans_key, history_key)
                    raw_all = await pipe.hgetall(loans_key)
                    completed_ids = [
                        lid
                        for lid, raw in raw_all.items()
                        if json.loads(raw).get("returned_at") is not None
                    ]
                    if not completed_ids:
                        await pipe.unwatch()
                        return 0

                    pipe.multi()
                    pipe.hdel(loans_key, *completed_ids)
                    pipe.zrem(history_key, *completed_ids)
                    await pipe.execute()
                    return len(completed_ids)
                except WatchError:
                    continue

    # --- Reminders & extensions ---

    async def extend_loans_due_date(
        self,
        loan_ids: list[int],
        user_id: int,
        days: int = 7,
    ) -> list[LoanRecord]:
        unique_ids = list(dict.fromkeys(loan_ids))
        if not unique_ids:
            return []

        loans_key = self.k("loans")
        async with self.redis.pipeline(transaction=True) as pipe:
            while True:
                try:
                    await pipe.watch(loans_key)
                    raw_loans = await pipe.hmget(loans_key, [str(lid) for lid in unique_ids])

                    updated_loans: list[LoanRecord] = []
                    loans_mapping: dict[str, str] = {}
                    for raw in raw_loans:
                        if not raw:
                            continue
                        data = json.loads(raw)
                        if int(data["user_id"]) != user_id or data.get("returned_at") is not None:
                            continue
                        old_due = date.fromisoformat(data["due_date"])
                        new_due = old_due + timedelta(days=days)
                        data["due_date"] = new_due.isoformat()
                        data["last_reminded_at"] = None
                        data["last_reminder_type"] = None
                        record = _dict_to_loan(data)
                        updated_loans.append(record)
                        loans_mapping[str(record.id)] = json.dumps(data, ensure_ascii=False)

                    if not updated_loans:
                        await pipe.unwatch()
                        return []

                    updated_loans.sort(key=lambda l: (_game_sort_key(l.game_name), l.id))
                    pipe.multi()
                    pipe.hset(loans_key, mapping=loans_mapping)
                    await pipe.execute()
                    return updated_loans
                except WatchError:
                    continue

    async def update_loan_due_date(
        self,
        loan_id: int,
        user_id: int,
        new_due_date: date,
    ) -> LoanRecord | None:
        """Set a specific new due_date for an active loan owned by user_id."""
        loans_key = self.k("loans")
        async with self.redis.pipeline(transaction=True) as pipe:
            while True:
                try:
                    await pipe.watch(loans_key)
                    raw = await pipe.hget(loans_key, str(loan_id))
                    if not raw:
                        await pipe.unwatch()
                        return None
                    data = json.loads(raw)
                    if int(data["user_id"]) != user_id or data.get("returned_at") is not None:
                        await pipe.unwatch()
                        return None

                    data["due_date"] = new_due_date.isoformat()
                    data["last_reminded_at"] = None
                    data["last_reminder_type"] = None
                    record = _dict_to_loan(data)

                    pipe.multi()
                    pipe.hset(loans_key, str(loan_id), json.dumps(data, ensure_ascii=False))
                    await pipe.execute()
                    return record
                except WatchError:
                    continue

    async def get_loans_needing_reminders(
        self,
        today: date,
    ) -> tuple[list[LoanRecord], list[LoanRecord]]:
        active_loans = await self.get_all_active_loans()
        return _select_reminders(active_loans, today)

    async def mark_loans_reminded(
        self,
        loan_ids: list[int],
        reminded_date: date,
        reminder_type: str,
    ) -> None:
        unique_ids = list(dict.fromkeys(loan_ids))
        if not unique_ids:
            return

        loans_key = self.k("loans")
        async with self.redis.pipeline(transaction=True) as pipe:
            while True:
                try:
                    await pipe.watch(loans_key)
                    raw_loans = await pipe.hmget(loans_key, [str(lid) for lid in unique_ids])

                    loans_mapping: dict[str, str] = {}
                    for raw in raw_loans:
                        if not raw:
                            continue
                        data = json.loads(raw)
                        if data.get("returned_at") is not None:
                            continue
                        data["last_reminded_at"] = reminded_date.isoformat()
                        data["last_reminder_type"] = reminder_type
                        loans_mapping[str(data["id"])] = json.dumps(data, ensure_ascii=False)

                    if not loans_mapping:
                        await pipe.unwatch()
                        return

                    pipe.multi()
                    pipe.hset(loans_key, mapping=loans_mapping)
                    await pipe.execute()
                    return
                except WatchError:
                    continue

    # --- Game metadata, waitlist, extension requests & stats ---

    async def update_game_info(
        self,
        game_id: int,
        *,
        description: str | None = None,
        return_checklist: str | None = None,
        update_description: bool = False,
        update_checklist: bool = False,
    ) -> GameWithStatus | None:
        games_key = self.k("games")
        async with self.redis.pipeline(transaction=True) as pipe:
            while True:
                try:
                    await pipe.watch(games_key)
                    raw = await pipe.hget(games_key, str(game_id))
                    if not raw:
                        await pipe.unwatch()
                        return None
                    game = json.loads(raw)
                    if update_description:
                        game["description"] = (description or "").strip() or None
                    if update_checklist:
                        game["return_checklist"] = (return_checklist or "").strip() or None
                    pipe.multi()
                    pipe.hset(games_key, str(game_id), json.dumps(game, ensure_ascii=False))
                    await pipe.execute()
                    break
                except WatchError:
                    continue
        return await self.get_game_with_status(game_id)

    async def subscribe_waitlist(self, game_id: int, user_id: int) -> bool:
        wait_key = self.k("waitlist")
        async with self.redis.pipeline(transaction=True) as pipe:
            while True:
                try:
                    await pipe.watch(wait_key)
                    raw = await pipe.hget(wait_key, str(game_id))
                    subscribers: list[int] = json.loads(raw) if raw else []
                    if user_id in subscribers:
                        await pipe.unwatch()
                        return False
                    subscribers.append(user_id)
                    pipe.multi()
                    pipe.hset(wait_key, str(game_id), json.dumps(subscribers))
                    await pipe.execute()
                    return True
                except WatchError:
                    continue

    async def pop_waitlist(self, game_id: int) -> list[int]:
        wait_key = self.k("waitlist")
        async with self.redis.pipeline(transaction=True) as pipe:
            while True:
                try:
                    await pipe.watch(wait_key)
                    raw = await pipe.hget(wait_key, str(game_id))
                    if not raw:
                        await pipe.unwatch()
                        return []
                    subscribers: list[int] = [int(x) for x in json.loads(raw)]
                    pipe.multi()
                    pipe.hdel(wait_key, str(game_id))
                    await pipe.execute()
                    return subscribers
                except WatchError:
                    continue

    async def create_extension_request(
        self,
        user_id: int,
        user_name: str,
        username: str | None,
        loan_ids: list[int],
        comment: str,
        days: int = 7,
    ) -> ExtensionRequest | None:
        unique_ids = list(dict.fromkeys(loan_ids))
        if not unique_ids:
            return None

        loans_key = self.k("loans")
        ext_key = self.k("ext_requests")
        seq_key = self.k("seq", "ext")

        async with self.redis.pipeline(transaction=True) as pipe:
            while True:
                try:
                    await pipe.watch(loans_key, ext_key, seq_key)
                    raw_loans = await pipe.hmget(loans_key, [str(lid) for lid in unique_ids])
                    valid_loans: list[LoanRecord] = []
                    for raw in raw_loans:
                        if not raw:
                            continue
                        rec = _dict_to_loan(json.loads(raw))
                        if rec.user_id == user_id and rec.returned_at is None:
                            valid_loans.append(rec)

                    if not valid_loans:
                        await pipe.unwatch()
                        return None

                    valid_loans.sort(key=lambda l: (_game_sort_key(l.game_name), l.id))
                    req_id = int(await pipe.get(seq_key) or 0) + 1
                    payload = {
                        "id": req_id,
                        "user_id": user_id,
                        "user_name": user_name,
                        "username": username,
                        "loan_ids": [l.id for l in valid_loans],
                        "game_names": [l.game_name for l in valid_loans],
                        "comment": comment.strip(),
                        "days": days,
                        "status": "pending",
                        "created_at": self._now_iso(),
                    }
                    pipe.multi()
                    pipe.set(seq_key, req_id)
                    pipe.hset(ext_key, str(req_id), json.dumps(payload, ensure_ascii=False))
                    await pipe.execute()
                    return _dict_to_ext_request(payload)
                except WatchError:
                    continue

    async def resolve_extension_request(
        self,
        request_id: int,
        approve: bool,
    ) -> tuple[ExtensionRequest | None, list[LoanRecord]]:
        ext_key = self.k("ext_requests")
        resolved_req: ExtensionRequest | None = None

        async with self.redis.pipeline(transaction=True) as pipe:
            while True:
                try:
                    await pipe.watch(ext_key)
                    raw = await pipe.hget(ext_key, str(request_id))
                    if not raw:
                        await pipe.unwatch()
                        return None, []
                    data = json.loads(raw)
                    if data.get("status") != "pending":
                        await pipe.unwatch()
                        return None, []
                    data["status"] = "approved" if approve else "rejected"
                    resolved_req = _dict_to_ext_request(data)
                    pipe.multi()
                    pipe.hset(ext_key, str(request_id), json.dumps(data, ensure_ascii=False))
                    await pipe.execute()
                    break
                except WatchError:
                    continue

        if not approve or resolved_req is None:
            return resolved_req, []

        extended = await self.extend_loans_due_date(
            list(resolved_req.loan_ids),
            user_id=resolved_req.user_id,
            days=resolved_req.days,
        )
        return resolved_req, extended

    async def get_stats(self) -> CollectionStats:
        active_games = await self.list_active_games_with_status()
        raw_loans = await self.redis.hgetall(self.k("loans"))
        all_loans = [_dict_to_loan(json.loads(v)) for v in raw_loans.values()]
        return _compute_stats(active_games, all_loans)


class LocalJsonStorage:
    """Local JSON-file fallback storage for running locally without Redis."""

    backend_name = "local_json"

    def __init__(self, file_path: str | Path, timezone: ZoneInfo) -> None:
        self.file_path = Path(file_path)
        self.timezone = timezone
        self._lock = asyncio.Lock()
        self._data: dict[str, Any] = {
            "seq": {"game": 0, "loan": 0, "ext": 0},
            "games": {},
            "loans": {},
            "active_by_game": {},
            "auth_users": {},
            "waitlist": {},
            "ext_requests": {},
        }

    def _now_dt(self, now: datetime | None = None) -> datetime:
        return now if now is not None else datetime.now(self.timezone)

    def _now_iso(self, now: datetime | None = None) -> str:
        return self._now_dt(now).isoformat(timespec="seconds")

    def _save(self) -> None:
        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.file_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.file_path)

    async def ping(self) -> bool:
        return True

    async def close(self) -> None:
        return None

    async def init(self) -> None:
        async with self._lock:
            if self.file_path.exists():
                self._data = json.loads(self.file_path.read_text(encoding="utf-8"))
            if not self._data["games"]:
                now_iso = self._now_iso()
                for idx, name in enumerate(INITIAL_GAMES, start=1):
                    self._data["games"][str(idx)] = {
                        "id": idx,
                        "name": name,
                        "is_active": True,
                        "description": INITIAL_GAME_DESCRIPTIONS.get(name),
                        "return_checklist": None,
                        "created_at": now_iso,
                    }
                self._data["seq"]["game"] = len(INITIAL_GAMES)
                self._save()

    async def is_user_authorized(self, user_id: int) -> bool:
        async with self._lock:
            return str(user_id) in self._data["auth_users"]

    async def authorize_user(
        self,
        user_id: int,
        full_name: str,
        username: str | None,
    ) -> None:
        async with self._lock:
            self._data["auth_users"][str(user_id)] = {
                "user_id": user_id,
                "full_name": full_name,
                "username": username,
                "authorized_at": self._now_iso(),
            }
            self._save()

    def _active_loan_for_game(self, game_id: int) -> LoanRecord | None:
        lid = self._data["active_by_game"].get(str(game_id))
        if not lid:
            return None
        raw = self._data["loans"].get(str(lid))
        if not raw or raw.get("returned_at") is not None:
            return None
        return _dict_to_loan(raw)

    async def list_active_games_with_status(self) -> list[GameWithStatus]:
        async with self._lock:
            result = [
                _game_with_status(g, self._active_loan_for_game(int(gid)))
                for gid, g in self._data["games"].items()
                if g.get("is_active", True)
            ]
            result.sort(key=lambda g: (_game_sort_key(g.name), g.id))
            return result

    async def get_game_with_status(self, game_id: int) -> GameWithStatus | None:
        async with self._lock:
            g = self._data["games"].get(str(game_id))
            if not g:
                return None
            return _game_with_status(g, self._active_loan_for_game(game_id))

    async def add_game(self, name: str) -> tuple[int, bool]:
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Название игры не может быть пустым.")
        folded = clean_name.casefold()

        async with self._lock:
            for g in self._data["games"].values():
                if str(g["name"]).casefold() == folded:
                    if g.get("is_active", True):
                        raise ValueError(f"Игра «{clean_name}» уже есть в коллекции.")
                    g["is_active"] = True
                    g["name"] = clean_name
                    self._save()
                    return int(g["id"]), True

            new_id = int(self._data["seq"]["game"]) + 1
            self._data["seq"]["game"] = new_id
            self._data["games"][str(new_id)] = {
                "id": new_id,
                "name": clean_name,
                "is_active": True,
                "created_at": self._now_iso(),
            }
            self._save()
            return new_id, False

    async def archive_game(self, game_id: int) -> bool:
        async with self._lock:
            g = self._data["games"].get(str(game_id))
            if not g or not g.get("is_active", True):
                return False
            g["is_active"] = False
            self._save()
            return True

    async def create_loans(
        self,
        game_ids: list[int],
        user_id: int,
        user_name: str,
        username: str | None,
        due_date: date,
        take_photo_file_id: str,
        take_comment: str | None = None,
        now: datetime | None = None,
    ) -> list[LoanRecord]:
        unique_ids = list(dict.fromkeys(game_ids))
        if not unique_ids:
            raise ValueError("At least one game must be selected.")

        async with self._lock:
            games: list[dict[str, Any]] = []
            for gid in unique_ids:
                g = self._data["games"].get(str(gid))
                if g and g.get("is_active", True):
                    games.append(g)

            if len(games) != len(unique_ids):
                raise GameNotFoundError("Одна или несколько выбранных игр не найдены.")

            games.sort(key=lambda g: int(g["id"]))
            taken = [
                _game_with_status(g, self._active_loan_for_game(int(g["id"])))
                for g in games
                if self._active_loan_for_game(int(g["id"])) is not None
            ]
            if taken:
                raise GamesAlreadyTakenError(taken)

            taken_at_iso = self._now_iso(now)
            created: list[LoanRecord] = []
            for g in games:
                loan_id = int(self._data["seq"]["loan"]) + 1
                self._data["seq"]["loan"] = loan_id
                record = LoanRecord(
                    id=loan_id,
                    game_id=int(g["id"]),
                    game_name=str(g["name"]),
                    user_id=user_id,
                    user_name=user_name,
                    username=username,
                    taken_at=taken_at_iso,
                    due_date=due_date,
                    take_comment=take_comment,
                    take_photo_file_id=take_photo_file_id,
                )
                self._data["loans"][str(loan_id)] = _loan_to_dict(record)
                self._data["active_by_game"][str(record.game_id)] = str(loan_id)
                created.append(record)

            self._save()
            created.sort(key=lambda l: (_game_sort_key(l.game_name), l.id))
            return created

    async def get_all_active_loans(self) -> list[LoanRecord]:
        async with self._lock:
            loans = [
                loan
                for gid in list(self._data["active_by_game"])
                if (loan := self._active_loan_for_game(int(gid))) is not None
            ]
            loans.sort(key=lambda l: (_game_sort_key(l.game_name), l.id))
            return loans

    async def get_user_active_loans(self, user_id: int) -> list[LoanRecord]:
        return [l for l in await self.get_all_active_loans() if l.user_id == user_id]

    async def return_loans(
        self,
        loan_ids: list[int],
        user_id: int,
        return_photo_file_id: str,
        return_comment: str | None = None,
        now: datetime | None = None,
    ) -> list[LoanRecord]:
        unique_ids = list(dict.fromkeys(loan_ids))
        returned_at_iso = self._now_iso(now)
        async with self._lock:
            updated: list[LoanRecord] = []
            for lid in unique_ids:
                raw = self._data["loans"].get(str(lid))
                if not raw or int(raw["user_id"]) != user_id or raw.get("returned_at") is not None:
                    continue
                raw["returned_at"] = returned_at_iso
                raw["return_photo_file_id"] = return_photo_file_id
                raw["return_comment"] = return_comment
                self._data["active_by_game"].pop(str(raw["game_id"]), None)
                updated.append(_dict_to_loan(raw))
            if updated:
                self._save()
            updated.sort(key=lambda l: (_game_sort_key(l.game_name), l.id))
            return updated

    async def update_loan_due_date(
        self,
        loan_id: int,
        user_id: int,
        new_due_date: date,
    ) -> LoanRecord | None:
        async with self._lock:
            raw = self._data["loans"].get(str(loan_id))
            if not raw or int(raw["user_id"]) != user_id or raw.get("returned_at") is not None:
                return None
            raw["due_date"] = new_due_date.isoformat()
            raw["last_reminded_at"] = None
            raw["last_reminder_type"] = None
            self._save()
            return _dict_to_loan(raw)

    async def force_return_loan(
        self,
        loan_id: int,
        now: datetime | None = None,
    ) -> LoanRecord | None:
        async with self._lock:
            raw = self._data["loans"].get(str(loan_id))
            if not raw or raw.get("returned_at") is not None:
                return None
            raw["returned_at"] = self._now_iso(now)
            raw["returned_by_admin"] = True
            raw["return_comment"] = "Принудительный возврат администратором"
            self._data["active_by_game"].pop(str(raw["game_id"]), None)
            self._save()
            return _dict_to_loan(raw)

    async def get_history(self, limit: int = 10) -> list[LoanRecord]:
        async with self._lock:
            loans = [_dict_to_loan(raw) for raw in self._data["loans"].values()]
            loans.sort(key=lambda l: (l.returned_at or l.taken_at, l.id), reverse=True)
            return loans[:limit]

    async def clear_history(self) -> int:
        async with self._lock:
            completed_ids = [
                lid
                for lid, raw in self._data["loans"].items()
                if raw.get("returned_at") is not None
            ]
            for lid in completed_ids:
                self._data["loans"].pop(lid, None)
            if completed_ids:
                self._save()
            return len(completed_ids)

    async def extend_loans_due_date(
        self,
        loan_ids: list[int],
        user_id: int,
        days: int = 7,
    ) -> list[LoanRecord]:
        async with self._lock:
            updated: list[LoanRecord] = []
            for lid in dict.fromkeys(loan_ids):
                raw = self._data["loans"].get(str(lid))
                if not raw or int(raw["user_id"]) != user_id or raw.get("returned_at") is not None:
                    continue
                new_due = date.fromisoformat(raw["due_date"]) + timedelta(days=days)
                raw["due_date"] = new_due.isoformat()
                raw["last_reminded_at"] = None
                raw["last_reminder_type"] = None
                updated.append(_dict_to_loan(raw))
            if updated:
                self._save()
            updated.sort(key=lambda l: (_game_sort_key(l.game_name), l.id))
            return updated

    async def update_loan_due_date(
        self,
        loan_id: int,
        user_id: int,
        new_due_date: date,
    ) -> LoanRecord | None:
        async with self._lock:
            raw = self._data["loans"].get(str(loan_id))
            if not raw or int(raw["user_id"]) != user_id or raw.get("returned_at") is not None:
                return None
            raw["due_date"] = new_due_date.isoformat()
            raw["last_reminded_at"] = None
            raw["last_reminder_type"] = None
            self._save()
            return _dict_to_loan(raw)

    async def get_loans_needing_reminders(
        self,
        today: date,
    ) -> tuple[list[LoanRecord], list[LoanRecord]]:
        return _select_reminders(await self.get_all_active_loans(), today)

    async def mark_loans_reminded(
        self,
        loan_ids: list[int],
        reminded_date: date,
        reminder_type: str,
    ) -> None:
        async with self._lock:
            changed = False
            for lid in dict.fromkeys(loan_ids):
                raw = self._data["loans"].get(str(lid))
                if not raw or raw.get("returned_at") is not None:
                    continue
                raw["last_reminded_at"] = reminded_date.isoformat()
                raw["last_reminder_type"] = reminder_type
                changed = True
            if changed:
                self._save()

    async def update_game_info(
        self,
        game_id: int,
        *,
        description: str | None = None,
        return_checklist: str | None = None,
        update_description: bool = False,
        update_checklist: bool = False,
    ) -> GameWithStatus | None:
        async with self._lock:
            g = self._data["games"].get(str(game_id))
            if not g:
                return None
            if update_description:
                g["description"] = (description or "").strip() or None
            if update_checklist:
                g["return_checklist"] = (return_checklist or "").strip() or None
            self._save()
            return _game_with_status(g, self._active_loan_for_game(game_id))

    async def subscribe_waitlist(self, game_id: int, user_id: int) -> bool:
        async with self._lock:
            wl = self._data.setdefault("waitlist", {})
            subs: list[int] = wl.setdefault(str(game_id), [])
            if user_id in subs:
                return False
            subs.append(user_id)
            self._save()
            return True

    async def pop_waitlist(self, game_id: int) -> list[int]:
        async with self._lock:
            wl = self._data.setdefault("waitlist", {})
            subs = [int(x) for x in wl.pop(str(game_id), [])]
            if subs:
                self._save()
            return subs

    async def create_extension_request(
        self,
        user_id: int,
        user_name: str,
        username: str | None,
        loan_ids: list[int],
        comment: str,
        days: int = 7,
    ) -> ExtensionRequest | None:
        async with self._lock:
            valid_loans: list[LoanRecord] = []
            for lid in dict.fromkeys(loan_ids):
                raw = self._data["loans"].get(str(lid))
                if not raw:
                    continue
                rec = _dict_to_loan(raw)
                if rec.user_id == user_id and rec.returned_at is None:
                    valid_loans.append(rec)
            if not valid_loans:
                return None
            valid_loans.sort(key=lambda l: (_game_sort_key(l.game_name), l.id))
            seq = self._data["seq"]
            req_id = int(seq.get("ext", 0)) + 1
            seq["ext"] = req_id
            payload = {
                "id": req_id,
                "user_id": user_id,
                "user_name": user_name,
                "username": username,
                "loan_ids": [l.id for l in valid_loans],
                "game_names": [l.game_name for l in valid_loans],
                "comment": comment.strip(),
                "days": days,
                "status": "pending",
                "created_at": self._now_iso(),
            }
            self._data.setdefault("ext_requests", {})[str(req_id)] = payload
            self._save()
            return _dict_to_ext_request(payload)

    async def resolve_extension_request(
        self,
        request_id: int,
        approve: bool,
    ) -> tuple[ExtensionRequest | None, list[LoanRecord]]:
        async with self._lock:
            reqs = self._data.setdefault("ext_requests", {})
            data = reqs.get(str(request_id))
            if not data or data.get("status") != "pending":
                return None, []
            data["status"] = "approved" if approve else "rejected"
            self._save()
            resolved = _dict_to_ext_request(data)

        if not approve:
            return resolved, []
        extended = await self.extend_loans_due_date(
            list(resolved.loan_ids),
            user_id=resolved.user_id,
            days=resolved.days,
        )
        return resolved, extended

    async def get_stats(self) -> CollectionStats:
        active_games = await self.list_active_games_with_status()
        async with self._lock:
            all_loans = [_dict_to_loan(raw) for raw in self._data["loans"].values()]
        return _compute_stats(active_games, all_loans)


def create_storage(config: Config) -> RedisGameStorage | LocalJsonStorage:
    """Create Redis storage when REDIS_URL/REDIS_HOST is set, else local JSON fallback."""
    if config.redis_url:
        return RedisGameStorage.from_url(
            redis_url=config.redis_url,
            timezone=config.timezone,
            prefix=config.redis_key_prefix,
        )
    logger.warning(
        "REDIS_URL/REDIS_HOST not set — using local fallback storage at %s",
        config.local_storage_path,
    )
    return LocalJsonStorage(
        file_path=config.local_storage_path,
        timezone=config.timezone,
    )
