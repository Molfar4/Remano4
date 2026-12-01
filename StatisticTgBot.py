import hashlib
import json
import logging
import os
from typing import Optional

from aiohttp import web
from aiogram import Bot, Dispatcher, types
from aiogram.filters import Command, CommandStart
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from dotenv import load_dotenv
from libsql_client import Client, create_client

load_dotenv()

from adapter import ShiftCodeToShiftName, get_current_shift_window

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SCHEDULES_PATH = os.path.join(BASE_DIR, "schedules.json")

DBASE_LINK = os.getenv("DBaseLink")
DBASE_TOKEN = os.getenv("DBaseToken")
TOKEN = os.getenv("StatistToken")
TIMEZONE = os.getenv("TZ", "Europe/Kyiv")
WEBHOOK_BASE_URL = (os.getenv("WEBHOOK_URL") or os.getenv("RENDER_EXTERNAL_URL") or "").strip().rstrip("/")
WEBHOOK_PATH = "/" + os.getenv("WEBHOOK_PATH", "/webhook").strip().lstrip("/")
RAW_WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "").strip()
WEBHOOK_SECRET = (
    hashlib.sha256(RAW_WEBHOOK_SECRET.encode("utf-8")).hexdigest()
    if RAW_WEBHOOK_SECRET
    else None
)

logger = logging.getLogger(__name__)

dp = Dispatcher()
TheTeach: set[int] = set()


def load_schedule_data() -> list[dict]:
    with open(SCHEDULES_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def create_db_client() -> Client:
    if not DBASE_LINK:
        raise RuntimeError("DBaseLink is not set in environment")
    return create_client(url=DBASE_LINK, auth_token=DBASE_TOKEN)


async def build_statistic_text(chat_code: int, client: Client) -> str:
    manager_res = await client.execute(
        "SELECT manager_id FROM managers WHERE chat_code = ?",
        (chat_code,),
    )
    manager_row = manager_res.rows[0] if manager_res.rows else None
    if manager_row is None:
        return "Вас нема в Remano4"

    shift_window = get_current_shift_window()
    if not shift_window:
        return "Зараз не час занять за розкладом"
    start_ts, end_ts = shift_window

    records_res = await client.execute(
        "SELECT user_id, shift_id FROM attendance WHERE manager_id = ? AND timestamp >= ? AND timestamp < ?",
        (manager_row[0], start_ts, end_ts),
    )
    records = records_res.rows
    if not records:
        return "Ніхто не прийшов"

    shift_id = records[0][1]
    present_user_ids = {row[0] for row in records}

    shift_res = await client.execute(
        "SELECT shift_code FROM shifts WHERE shift_id = ?",
        (shift_id,),
    )
    if not shift_res.rows:
        return "Клас не знайдено в базі даних"
    shift_name = ShiftCodeToShiftName(shift_res.rows[0][0])

    users_res = await client.execute(
        "SELECT user_id, user_name FROM users WHERE shist_id = ?",
        (shift_id,),
    )
    users = users_res.rows

    answer = (
        f"Сьогодні {start_ts[:10]}\n"
        f"В классі {shift_name} на урок з {start_ts[11:16]} - {end_ts[11:16]} прийшли:\n\n"
    )
    absent_users = []
    for user in users:
        if user[0] in present_user_ids:
            answer += f"✅ {user[1]}\n"
        else:
            answer += f"❌ {user[1]}\n"
            absent_users.append(user[1])

    if absent_users:
        absent_str = ", ".join(absent_users)
        answer += f"\n Із {len(users)} учнів, {len(absent_users)} не прийшли: {absent_str}."
    else:
        answer += f"\n Всі {len(users)} учнів прийшли на урок."
    return answer


async def Send_Statistic(chat_code: int, client: Optional[Client] = None) -> str:
    if client is not None:
        return await build_statistic_text(chat_code, client)
    async with create_db_client() as db_client:
        return await build_statistic_text(chat_code, db_client)


async def Get_Usernames(client: Optional[Client] = None):
    shift_window = get_current_shift_window()
    if not shift_window:
        return []
    start_ts, end_ts = shift_window

    query = (
        "SELECT chat_code FROM managers "
        "WHERE chat_code IS NOT NULL "
        "AND manager_id IN (SELECT manager_id FROM attendance WHERE timestamp >= ? AND timestamp < ?)"
    )
    if client is not None:
        res = await client.execute(query, (start_ts, end_ts))
        return res.rows

    async with create_db_client() as db_client:
        res = await db_client.execute(query, (start_ts, end_ts))
        return res.rows


@dp.message(CommandStart())
async def start_handler(message: types.Message):
    chat_id = message.chat.id
    username = message.from_user.username if message.from_user else None

    if username:
        clean_username = username.lstrip("@")
        logger.info("Start command from @%s (chat_id=%s)", clean_username, chat_id)
        async with create_db_client() as client:
            res = await client.execute(
                "UPDATE managers SET chat_code = ? WHERE LOWER(username) = LOWER(?)",
                (chat_id, clean_username),
            )
        if res.rows_affected == 0:
            await message.answer("Здається вас не зареєстрували в Remano4")
        else:
            await message.answer(f"Привіт, @{clean_username}! Ви зареєстровані в remano.")
    else:
        await message.answer("Привіт, у вас не відкритий Username")


async def SendStatistickForAllOnTheTime(time_str: str, bot: Bot):
    logger.info("Running scheduled attendance check for %s", time_str)
    try:
        async with create_db_client() as client:
            managers = await Get_Usernames(client=client)
            for manager in managers:
                chat_id = manager[0]
                if not chat_id or chat_id in TheTeach:
                    continue
                try:
                    stat_text = await Send_Statistic(chat_id, client=client)
                    await bot.send_message(
                        chat_id=chat_id,
                        text=f"{stat_text} \nНе забудьте записати в журнал",
                    )
                except Exception:
                    logger.exception("Failed to send scheduled statistic to chat_id=%s", chat_id)
    finally:
        TheTeach.clear()


@dp.message(Command("list"))
async def cmd_name(message: types.Message):
    chat_id = message.chat.id
    TheTeach.add(chat_id)
    stat_text = await Send_Statistic(chat_id)
    await message.answer(stat_text)


async def health_handler(request: web.Request) -> web.Response:
    return web.json_response({"status": "ok"})


def create_app() -> web.Application:
    if not TOKEN:
        raise RuntimeError("StatistToken is not set in environment")
    if not DBASE_LINK:
        raise RuntimeError("DBaseLink is not set in environment")
    if not WEBHOOK_BASE_URL:
        raise RuntimeError("WEBHOOK_URL or RENDER_EXTERNAL_URL is not set in environment")

    bot = Bot(token=TOKEN)
    schedule_data = load_schedule_data()
    scheduler = AsyncIOScheduler(timezone=TIMEZONE)
    webhook_url = f"{WEBHOOK_BASE_URL}{WEBHOOK_PATH}"

    web_app = web.Application()
    web_app.router.add_get("/", health_handler)
    web_app.router.add_get("/health", health_handler)

    async def on_startup(app: web.Application) -> None:
        async with create_db_client() as client:
            await client.execute("SELECT 1")
        logger.info("Database connection check succeeded")

        for item in schedule_data:
            time_str = item["check"]
            hour, minute = map(int, time_str.split(":"))
            scheduler.add_job(
                SendStatistickForAllOnTheTime,
                trigger="cron",
                hour=hour,
                minute=minute,
                args=[time_str, bot],
                misfire_grace_time=120,
                coalesce=True,
            )
        scheduler.start()
        logger.info("Scheduler started (%s jobs, timezone=%s)", len(schedule_data), TIMEZONE)

        await bot.set_webhook(
            url=webhook_url,
            secret_token=WEBHOOK_SECRET,
            allowed_updates=dp.resolve_used_update_types(),
            drop_pending_updates=False,
        )
        logger.info("Telegram webhook set to %s", webhook_url)

    async def on_shutdown(app: web.Application) -> None:
        if scheduler.running:
            scheduler.shutdown(wait=False)

    web_app.on_startup.append(on_startup)
    web_app.on_shutdown.append(on_shutdown)

    webhook_requests_handler = SimpleRequestHandler(
        dispatcher=dp,
        bot=bot,
        secret_token=WEBHOOK_SECRET,
    )
    webhook_requests_handler.register(web_app, path=WEBHOOK_PATH)
    setup_application(web_app, dp, bot=bot)
    return web_app


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    port = int(os.getenv("PORT", "8080"))
    web_app = create_app()
    logger.info("Starting webhook server on 0.0.0.0:%s (path=%s)", port, WEBHOOK_PATH)
    web.run_app(web_app, host="0.0.0.0", port=port)


if __name__ == "__main__":
    main()
