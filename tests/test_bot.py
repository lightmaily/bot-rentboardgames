from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import fakeredis.aioredis
import pytest

from bot.config import Config, validate_redis_prefix
from bot.keyboards import take_games_keyboard
from bot.scheduler import run_reminder_check
from bot.storage import (
    GamesAlreadyTakenError,
    INITIAL_GAMES,
    LocalJsonStorage,
    RedisGameStorage,
)
from bot.utils import parse_due_date, toggle_selection

TZ = ZoneInfo("Asia/Yekaterinburg")
TEST_PREFIX = "boardgames"


@pytest.fixture
async def redis_client() -> fakeredis.aioredis.FakeRedis:
    client = fakeredis.aioredis.FakeRedis(decode_responses=True)
    yield client
    await client.aclose()


@pytest.fixture
async def db(redis_client: fakeredis.aioredis.FakeRedis) -> RedisGameStorage:
    storage = RedisGameStorage(redis_client, timezone=TZ, prefix=TEST_PREFIX)
    await storage.init()
    return storage


@pytest.fixture
def config() -> Config:
    return Config(
        bot_token="123:test",
        admin_ids=(999,),
        redis_url="redis://localhost:6379/0",
        redis_key_prefix=TEST_PREFIX,
        archive_chat_id=None,
        timezone_name="Asia/Yekaterinburg",
        timezone=TZ,
        access_password=None,
    )


def test_redis_prefix_validation_blocks_empty_and_botrem() -> None:
    assert validate_redis_prefix(None) == "boardgames"
    assert validate_redis_prefix("boardgames") == "boardgames"
    assert validate_redis_prefix("my_games_2") == "my_games_2"

    for invalid in ("", "   ", "botrem", "BOTREM", "BotRem", "bad prefix", "bad:prefix"):
        with pytest.raises(ValueError):
            validate_redis_prefix(invalid)


async def test_shared_redis_isolation_does_not_touch_botrem(
    redis_client: fakeredis.aioredis.FakeRedis,
    config: Config,
) -> None:
    """Verify all written keys use `{REDIS_KEY_PREFIX}:*` and `botrem:*` stays untouched."""
    await redis_client.set("botrem:users", '{"1": "keep_me"}')
    await redis_client.hset("botrem:reminders", "r1", "do_not_touch")
    await redis_client.set("botrem:seq", "42")

    storage = RedisGameStorage(redis_client, timezone=TZ, prefix=TEST_PREFIX)
    await storage.init()
    await storage.authorize_user(101, "Иван", "ivan")
    games = await storage.list_active_games_with_status()
    loans = await storage.create_loans(
        game_ids=[games[0].id],
        user_id=101,
        user_name="Иван",
        username="ivan",
        due_date=date(2026, 6, 10),
        take_photo_file_id="photo_iso",
    )
    await storage.return_loans(
        loan_ids=[loans[0].id],
        user_id=101,
        return_photo_file_id="photo_iso_ret",
    )
    await storage.add_game("Диксит")

    # Verify sibling bot's keys are completely intact
    assert await redis_client.get("botrem:users") == '{"1": "keep_me"}'
    assert await redis_client.hget("botrem:reminders", "r1") == "do_not_touch"
    assert await redis_client.get("botrem:seq") == "42"

    # Scan strictly by explicit prefixes and verify total dbsize matches (no leaked unprefixed keys)
    our_keys = [k async for k in redis_client.scan_iter(match=f"{TEST_PREFIX}:*")]
    botrem_keys = [k async for k in redis_client.scan_iter(match="botrem:*")]
    assert len(our_keys) > 0
    assert all(k.startswith(f"{TEST_PREFIX}:") for k in our_keys)
    assert len(botrem_keys) == 3
    assert await redis_client.dbsize() == len(our_keys) + len(botrem_keys)


async def test_init_seeds_initial_games_once(db: RedisGameStorage) -> None:
    games = await db.list_active_games_with_status()
    expected_sorted = sorted(INITIAL_GAMES, key=lambda n: n.casefold().replace("ё", "е"))
    assert [g.name for g in games] == expected_sorted
    assert len(games) == 10
    assert all(not g.is_taken for g in games)

    # Re-running init must not duplicate games
    await db.init()
    games_again = await db.list_active_games_with_status()
    assert len(games_again) == 10


async def test_games_and_loans_are_always_sorted_alphabetically(db: RedisGameStorage) -> None:
    await db.add_game("Алиас")
    await db.add_game("Ярость Дракулы")
    games = await db.list_active_games_with_status()
    names = [g.name for g in games]
    assert names == sorted(names, key=lambda n: n.casefold().replace("ё", "е"))

    # Borrow in reverse alphabetical order and verify active loans stay sorted by game name
    by_name = {g.name: g.id for g in games}
    loans = await db.create_loans(
        game_ids=[by_name["Ярость Дракулы"], by_name["Алиас"], by_name["Манчкин"]],
        user_id=404,
        user_name="Сорт",
        username="sort",
        due_date=date(2026, 9, 1),
        take_photo_file_id="photo_s",
    )
    assert [l.game_name for l in loans] == ["Алиас", "Манчкин", "Ярость Дракулы"]

    user_loans = await db.get_user_active_loans(404)
    assert [l.game_name for l in user_loans] == ["Алиас", "Манчкин", "Ярость Дракулы"]


async def test_clear_history_keeps_active_loans_and_botrem(
    redis_client: fakeredis.aioredis.FakeRedis,
) -> None:
    await redis_client.set("botrem:keep", "ok")
    db = RedisGameStorage(redis_client, timezone=TZ, prefix=TEST_PREFIX)
    await db.init()
    games = await db.list_active_games_with_status()

    loans = await db.create_loans(
        game_ids=[games[0].id, games[1].id],
        user_id=101,
        user_name="Иван",
        username="ivan",
        due_date=date(2026, 9, 10),
        take_photo_file_id="photo_1",
    )
    # Return first game, keep second game active
    await db.return_loans(
        loan_ids=[loans[0].id],
        user_id=101,
        return_photo_file_id="photo_ret",
    )

    deleted = await db.clear_history()
    assert deleted == 1

    # Active loan is still intact and present in history/active list
    active = await db.get_all_active_loans()
    assert len(active) == 1
    assert active[0].id == loans[1].id

    history = await db.get_history(limit=10)
    assert [h.id for h in history] == [loans[1].id]

    # Second clear removes 0 because only active loan remains
    assert await db.clear_history() == 0
    assert await redis_client.get("botrem:keep") == "ok"


async def test_update_loan_due_date_for_forced_recall(db: RedisGameStorage) -> None:
    games = await db.list_active_games_with_status()
    loans = await db.create_loans(
        game_ids=[games[0].id],
        user_id=808,
        user_name="Саша",
        username="sasha",
        due_date=date(2026, 10, 20),
        take_photo_file_id="photo_r",
    )
    await db.mark_loans_reminded([loans[0].id], date(2026, 10, 19), "upcoming")

    # Wrong user cannot update someone else's loan
    assert await db.update_loan_due_date(loans[0].id, user_id=999, new_due_date=date(2026, 10, 5)) is None

    # Borrower updates to an earlier date after forced recall
    updated = await db.update_loan_due_date(loans[0].id, user_id=808, new_due_date=date(2026, 10, 5))
    assert updated is not None
    assert updated.due_date == date(2026, 10, 5)
    assert updated.last_reminded_at is None
    assert updated.last_reminder_type is None


async def test_waitlist_subscribe_and_pop(db: RedisGameStorage) -> None:
    games = await db.list_active_games_with_status()
    gid = games[0].id

    assert await db.subscribe_waitlist(gid, 101) is True
    assert await db.subscribe_waitlist(gid, 101) is False  # duplicate suppressed
    assert await db.subscribe_waitlist(gid, 202) is True

    popped = await db.pop_waitlist(gid)
    assert popped == [101, 202]
    assert await db.pop_waitlist(gid) == []


async def test_extension_request_requires_admin_approval(db: RedisGameStorage) -> None:
    games = await db.list_active_games_with_status()
    due = date(2026, 11, 10)
    loans = await db.create_loans(
        game_ids=[games[0].id, games[1].id],
        user_id=601,
        user_name="Олег",
        username="oleg",
        due_date=due,
        take_photo_file_id="photo_o",
    )

    # Request 1 -> rejected: due_date must NOT change
    req1 = await db.create_extension_request(
        user_id=601,
        user_name="Олег",
        username="oleg",
        loan_ids=[loans[0].id],
        comment="Не успели доиграть",
        days=7,
    )
    assert req1 is not None
    resolved1, extended1 = await db.resolve_extension_request(req1.id, approve=False)
    assert resolved1 is not None
    assert resolved1.status == "rejected"
    assert extended1 == []
    active_after_reject = {l.id: l for l in await db.get_user_active_loans(601)}
    assert active_after_reject[loans[0].id].due_date == due

    # Request 2 -> approved: due_date extends by +7 days; second resolve is a no-op
    req2 = await db.create_extension_request(
        user_id=601,
        user_name="Олег",
        username="oleg",
        loan_ids=[loans[0].id, loans[1].id],
        comment="Очень просим до выходных",
        days=7,
    )
    assert req2 is not None
    resolved2, extended2 = await db.resolve_extension_request(req2.id, approve=True)
    assert resolved2 is not None
    assert resolved2.status == "approved"
    assert len(extended2) == 2
    assert all(l.due_date == date(2026, 11, 17) for l in extended2)

    # Cannot approve the same request twice
    dup_req, dup_ext = await db.resolve_extension_request(req2.id, approve=True)
    assert dup_req is None
    assert dup_ext == []


async def test_game_description_checklist_and_stats(db: RedisGameStorage) -> None:
    games = await db.list_active_games_with_status()
    g0 = games[0]
    assert g0.description  # seeded starter description present

    updated = await db.update_game_info(
        g0.id,
        description="Новое описание",
        return_checklist="Проверь 54 карты",
        update_description=True,
        update_checklist=True,
    )
    assert updated is not None
    assert updated.description == "Новое описание"
    assert updated.return_checklist == "Проверь 54 карты"

    loans = await db.create_loans(
        game_ids=[g0.id],
        user_id=701,
        user_name="Катя",
        username="katya",
        due_date=date(2026, 12, 10),
        take_photo_file_id="photo_k",
        now=datetime(2026, 12, 1, 12, 0, tzinfo=TZ),
    )
    await db.return_loans(
        loan_ids=[loans[0].id],
        user_id=701,
        return_photo_file_id="photo_k_ret",
        now=datetime(2026, 12, 5, 12, 0, tzinfo=TZ),
    )

    stats = await db.get_stats()
    assert stats.total_games == 10
    assert stats.total_loans == 1
    assert stats.completed_loans == 1
    assert stats.avg_days_held == 4.0
    assert stats.top_games[0] == (g0.name, 1)
    assert stats.top_borrowers[0] == ("Катя (@katya)", 1)


async def test_take_and_partial_return_flow(db: RedisGameStorage) -> None:
    games = await db.list_active_games_with_status()
    g1, g2 = games[0], games[1]
    due = date(2026, 6, 15)

    loans = await db.create_loans(
        game_ids=[g1.id, g2.id],
        user_id=101,
        user_name="Иван",
        username="ivan",
        due_date=due,
        take_photo_file_id="photo_take_1",
        take_comment="Верну на выходных",
        now=datetime(2026, 6, 1, 12, 0, tzinfo=TZ),
    )
    assert len(loans) == 2

    status_map = {g.id: g for g in await db.list_active_games_with_status()}
    assert status_map[g1.id].is_taken
    assert status_map[g1.id].borrower_name == "Иван"
    assert status_map[g1.id].due_date == due
    assert status_map[g2.id].is_taken

    # Partial return: return only g1
    returned = await db.return_loans(
        loan_ids=[loans[0].id],
        user_id=101,
        return_photo_file_id="photo_ret_1",
        return_comment="Все фишки на месте",
        now=datetime(2026, 6, 5, 18, 0, tzinfo=TZ),
    )
    assert len(returned) == 1
    assert returned[0].game_id == g1.id
    assert returned[0].returned_at is not None

    status_map = {g.id: g for g in await db.list_active_games_with_status()}
    assert not status_map[g1.id].is_taken
    assert status_map[g2.id].is_taken

    user_active = await db.get_user_active_loans(101)
    assert len(user_active) == 1
    assert user_active[0].game_id == g2.id


async def test_race_condition_prevents_double_booking(db: RedisGameStorage) -> None:
    games = await db.list_active_games_with_status()
    g1, g2 = games[0], games[1]
    due = date(2026, 6, 20)

    await db.create_loans(
        game_ids=[g1.id],
        user_id=101,
        user_name="Алиса",
        username="alice",
        due_date=due,
        take_photo_file_id="photo_1",
    )

    with pytest.raises(GamesAlreadyTakenError) as exc_info:
        await db.create_loans(
            game_ids=[g1.id, g2.id],
            user_id=202,
            user_name="Боб",
            username="bob",
            due_date=due,
            take_photo_file_id="photo_2",
        )

    assert [g.id for g in exc_info.value.taken_games] == [g1.id]

    g2_status = await db.get_game_with_status(g2.id)
    assert g2_status is not None
    assert not g2_status.is_taken


async def test_admin_operations_and_soft_delete_preserves_history(db: RedisGameStorage) -> None:
    game_id, reactivated = await db.add_game("Каркассон")
    assert not reactivated

    with pytest.raises(ValueError):
        await db.add_game("каркассон")

    loans = await db.create_loans(
        game_ids=[game_id],
        user_id=303,
        user_name="Петя",
        username=None,
        due_date=date(2026, 7, 1),
        take_photo_file_id="photo_p",
    )
    forced = await db.force_return_loan(loans[0].id)
    assert forced is not None
    assert forced.returned_by_admin is True

    assert await db.archive_game(game_id) is True
    active_ids = {g.id for g in await db.list_active_games_with_status()}
    assert game_id not in active_ids

    history = await db.get_history(limit=10)
    assert any(h.game_id == game_id for h in history)

    reactivated_id, reactivated_flag = await db.add_game("Каркассон")
    assert reactivated_id == game_id
    assert reactivated_flag is True


async def test_local_json_fallback_storage(tmp_path: Path) -> None:
    local = LocalJsonStorage(tmp_path / "local.json", timezone=TZ)
    await local.init()
    games = await local.list_active_games_with_status()
    assert len(games) == 10

    loans = await local.create_loans(
        game_ids=[games[0].id],
        user_id=501,
        user_name="Локал",
        username="local",
        due_date=date(2026, 8, 1),
        take_photo_file_id="photo_l",
    )
    assert len(loans) == 1

    # Reload from disk to confirm persistence
    reloaded = LocalJsonStorage(tmp_path / "local.json", timezone=TZ)
    await reloaded.init()
    active = await reloaded.get_user_active_loans(501)
    assert len(active) == 1
    assert active[0].game_id == games[0].id


async def test_user_authorization(db: RedisGameStorage) -> None:
    assert await db.is_user_authorized(555) is False
    await db.authorize_user(555, "Тест", "testuser")
    assert await db.is_user_authorized(555) is True


def test_multiselect_toggle_and_keyboard() -> None:
    selected: list[int] = []
    selected = toggle_selection(selected, 1)
    selected = toggle_selection(selected, 3)
    assert selected == [1, 3]
    selected = toggle_selection(selected, 1)
    assert selected == [3]


async def test_take_games_keyboard_layout(db: RedisGameStorage) -> None:
    games = await db.list_active_games_with_status()
    await db.create_loans(
        game_ids=[games[0].id],
        user_id=101,
        user_name="Алиса",
        username="alice",
        due_date=date(2026, 6, 20),
        take_photo_file_id="photo",
    )
    refreshed = await db.list_active_games_with_status()
    markup = take_games_keyboard(refreshed, selected_ids={refreshed[1].id, refreshed[2].id})

    flat_buttons = [btn for row in markup.inline_keyboard[:-1] for btn in row]
    assert flat_buttons[0].text.startswith("🔒 ")
    assert flat_buttons[1].text.startswith("✅ ")
    assert flat_buttons[2].text.startswith("✅ ")
    assert flat_buttons[3].text.startswith("⬜ ")
    assert all(len(row) <= 2 for row in markup.inline_keyboard[:-1])
    footer_texts = [btn.text for btn in markup.inline_keyboard[-1]]
    assert any("выбрано: 2" in t for t in footer_texts)


def test_parse_due_date() -> None:
    today = date(2026, 12, 20)
    assert parse_due_date("25.12", today) == date(2026, 12, 25)
    assert parse_due_date("05.01", today) == date(2027, 1, 5)
    assert parse_due_date("15.01.2027", today) == date(2027, 1, 15)
    assert parse_due_date("19.12.2026", today) is None
    assert parse_due_date("32.13", today) is None
    assert parse_due_date("завтра", today) is None


async def test_reminder_selection_and_cooldown(db: RedisGameStorage, config: Config) -> None:
    games = await db.list_active_games_with_status()
    due = date(2026, 6, 10)
    loans = await db.create_loans(
        game_ids=[games[0].id],
        user_id=777,
        user_name="Дима",
        username="dima",
        due_date=due,
        take_photo_file_id="photo_d",
    )

    upcoming, overdue = await db.get_loans_needing_reminders(date(2026, 6, 8))
    assert upcoming == []
    assert overdue == []

    bot = AsyncMock()
    u_cnt, o_cnt = await run_reminder_check(bot, db, config, today=date(2026, 6, 9))
    assert (u_cnt, o_cnt) == (1, 0)
    assert bot.send_message.await_count == 1

    upcoming, overdue = await db.get_loans_needing_reminders(date(2026, 6, 10))
    assert upcoming == []
    assert overdue == []

    bot.reset_mock()
    u_cnt, o_cnt = await run_reminder_check(bot, db, config, today=date(2026, 6, 11))
    assert (u_cnt, o_cnt) == (0, 1)
    assert bot.send_message.await_count == 2  # 1 to borrower + 1 to admin

    assert await db.get_loans_needing_reminders(date(2026, 6, 12)) == ([], [])
    assert await db.get_loans_needing_reminders(date(2026, 6, 13)) == ([], [])

    upcoming, overdue = await db.get_loans_needing_reminders(date(2026, 6, 14))
    assert upcoming == []
    assert len(overdue) == 1

    extended = await db.extend_loans_due_date([loans[0].id], user_id=777, days=7)
    assert extended[0].due_date == date(2026, 6, 17)
    assert extended[0].last_reminded_at is None
    assert extended[0].last_reminder_type is None

    upcoming, overdue = await db.get_loans_needing_reminders(date(2026, 6, 16))
    assert len(upcoming) == 1
    assert overdue == []
