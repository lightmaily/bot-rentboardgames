# 🎲 Telegram-бот для учёта личной коллекции настольных игр

Бот помогает вести учёт настольных игр, которые вы даёте поиграть друзьям:
- друзья отмечают взятые игры мультивыбором на одном экране;
- обязательные фотоотчёты при выдаче и при возврате отправляются владельцу (в личку или в отдельный архивный чат/канал);
- фоновая задача отслеживает сроки возврата и присылает мягкие напоминания с кнопками «Вернуть сейчас» и «Продлить на неделю»;
- при просрочке напоминает заёмщику (не чаще раза в 3 дня) и уведомляет администратора;
- готов к деплою на **Render (Free Web Service)** с хранением данных в **общем Redis (Redis Labs / Redis Cloud)** со строгой изоляцией ключей по `REDIS_KEY_PREFIX=boardgames` (не пересекается с `botrem:*`).

---

## Изоляция ключей в общем Redis

Все ключи этого бота формируются строго через единый хелпер `k(*parts)` под префиксом `REDIS_KEY_PREFIX` (по умолчанию `boardgames`):
- `boardgames:games` — коллекция игр
- `boardgames:loans` — записи выдач/возвратов
- `boardgames:loans:active` — активные выдачи по ID игры
- `boardgames:loans:history` — индекс последних выдач/возвратов
- `boardgames:auth_users` — авторизованные пользователи (если задан `ACCESS_PASSWORD`)
- `boardgames:seq:game`, `boardgames:seq:loan` — счётчики ID
- `boardgames:fsm:*` — FSM-состояния `aiogram` (`DefaultKeyBuilder(prefix=f"{REDIS_KEY_PREFIX}:fsm")`)

Защита:
- При пустом `REDIS_KEY_PREFIX`, пробелах или значении `botrem` бот **падает с ошибкой при старте** и не подключается к Redis.
- В коде и тестах не используются `FLUSHDB`, `FLUSHALL`, `KEYS *` или незащищённые `SCAN`/`DELETE`.

---

## Стартовая коллекция игр

При первом запуске (если ключ `boardgames:games` пустой) автоматически создаются 10 игр:
1. Нуар
2. Бункер
3. Манчкин
4. Crypto Boss
5. Шахматы
6. UNO All Wild
7. UNO Teams
8. UNO No Mercy
9. DOS
10. ONO99

---

## Структура проекта

```text
.
├── render.yaml              # Blueprint для Render (Free Web Service, Python 3.12.8)
├── requirements.txt         # Зависимости Python
├── .env.example             # Шаблон переменных окружения
├── pytest.ini               # Конфигурация pytest
├── bot/
│   ├── main.py              # Точка входа (python -m bot.main)
│   ├── config.py            # Загрузка настроек и валидация REDIS_KEY_PREFIX
│   ├── storage.py           # RedisGameStorage (изолированный Redis) + LocalJsonStorage (fallback)
│   ├── health.py            # HTTP-сервер /health на 0.0.0.0:$PORT для Render
│   ├── keyboards.py         # Reply- и Inline-клавиатуры
│   ├── middlewares.py       # Проверка опционального ACCESS_PASSWORD
│   ├── scheduler.py         # Ежечасная проверка напоминаний в дневное время (после 11:00)
│   ├── states.py            # FSM-состояния aiogram
│   ├── utils.py             # Парсинг дат, форматирование, отправка фотоотчётов
│   └── handlers/
│       ├── start.py         # /start, пароль доступа, отмена, список игр
│       ├── take.py          # Сценарий «Взять игру»
│       ├── return_game.py   # Сценарий «Вернуть игру» и продление срока из напоминаний
│       └── admin.py         # Админка (активные выдачи, принудительный возврат, каталог, история)
└── tests/
    └── test_bot.py          # Тесты изоляции ключей Redis, выдачи/возврата, мультивыбора и напоминаний
```

---

## Шаг 1. Создание бота в @BotFather

1. Откройте [@BotFather](https://t.me/BotFather) и отправьте `/newbot`.
2. Задайте имя и username бота (оканчивается на `bot`).
3. Скопируйте выданный токен в `BOT_TOKEN`.

### Как узнать свой Telegram ID (`ADMIN_IDS`) и `ARCHIVE_CHAT_ID`
- Напишите [@userinfobot](https://t.me/userinfobot) или [@getmyid_bot](https://t.me/getmyid_bot) и скопируйте число из `Id` в `ADMIN_IDS`.
- Для отдельного архива фотоотчётов создайте закрытый канал/группу, добавьте туда бота с правами отправки сообщений, перешлите любое сообщение оттуда в [@getmyid_bot](https://t.me/getmyid_bot) и впишите ID вида `-100...` в `ARCHIVE_CHAT_ID` (если оставить пустым — отчёты идут админам в личку).

---

## Шаг 2. Настройка `.env` и локальный запуск

```bash
cp .env.example .env
```

Заполните в `.env`:
- `BOT_TOKEN` — токен от `@BotFather`
- `ADMIN_IDS` — ваш Telegram ID (или несколько через запятую)
- `REDIS_URL` — строка подключения к Redis (`redis://default:<PASSWORD>@<HOST>:<PORT>`) **или** отдельно `REDIS_HOST` / `REDIS_PORT` / `REDIS_PASSWORD`
- `REDIS_KEY_PREFIX=boardgames` — обязательно отличный от `botrem`!
- `DEFAULT_TIMEZONE=Asia/Yekaterinburg`

> Если оставить `REDIS_URL` и `REDIS_HOST` пустыми, бот запустится локально с файловым fallback (`data/local_storage.json`) — удобно для разработки без Redis.

Запуск локально (Python 3.11 / 3.12+):

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Запуск автотестов
pytest -v

# Запуск бота
python -m bot.main
```

---

## Шаг 3. Пошаговый деплой на Render (Free Web Service) с общим Redis

### 1. Подготовьте строку подключения к существующему Redis (Redis Labs)
Возьмите тот же `REDIS_URL` из вашего инстанса на [cloud.redis.io](https://cloud.redis.io/) (формат `redis://default:<PASSWORD>@<PUBLIC_ENDPOINT>`). Благодаря `REDIS_KEY_PREFIX=boardgames` этот бот никогда не пересечётся с ключами `botrem:*`.

### 2. Деплой через `render.yaml` (Blueprint)
1. Загрузите проект в свой GitHub-репозиторий (файл `.env` исключён через `.gitignore`).
2. Откройте [dashboard.render.com](https://dashboard.render.com/) → **New +** → **Blueprint** и выберите репозиторий.
3. Render автоматически подхватит [render.yaml](render.yaml):
   - сервис `telegram-boardgames-bot` (`type: web`, `plan: free`, `PYTHON_VERSION: 3.12.8`)
   - команда запуска `python -m bot.main`
   - проверка здоровья `/health`
   - предзаполненные `REDIS_KEY_PREFIX=boardgames` и `DEFAULT_TIMEZONE=Asia/Yekaterinburg`
4. Введите секретные переменные:
   - `BOT_TOKEN`
   - `ADMIN_IDS`
   - `REDIS_URL`
   - при необходимости `ARCHIVE_CHAT_ID` и `ACCESS_PASSWORD`
5. Нажмите **Apply**.

### 3. Поддержание активности на Render Free
На бесплатном плане Render Web Service засыпает через 15 минут без HTTP-трафика. Чтобы бот и напоминания работали без задержек 24/7:
- настройте бесплатный пинг раз в 10 минут (например, в [UptimeRobot](https://uptimerobot.com/) или [cron-job.org](https://cron-job.org/)) на `https://<ваш-сервис>.onrender.com/health`;
- даже если сервис перезапустился или проснулся позже 11:00, бот сразу выполнит проверку напоминаний при старте и далее каждый час (с защитой от дублей через `last_reminded_at` в Redis).
