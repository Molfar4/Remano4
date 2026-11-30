import asyncio
from typing import Optional
from aiogram import Bot, Dispatcher, types, F
from apscheduler.schedulers.asyncio import AsyncIOScheduler
import json
import logging
from aiogram.filters import CommandStart, Command
import datetime
from dotenv import load_dotenv
from libsql_client import Client, create_client
import os
from zoneinfo import ZoneInfo


APP_TIMEZONE = ZoneInfo(os.getenv("TZ", "Europe/Kyiv"))

load_dotenv()

DBASE_LINK = os.getenv("DBaseLink")
DBASE_TOKEN = os.getenv("DBaseToken")
TOKEN = os.getenv("StatistToken")
with open ('schedules.json', 'r', encoding='utf-8') as f:
    SCHEDULE_DATA = json.load(f)
SCHEDULER = AsyncIOScheduler(timezone="Europe/Kyiv")
TheTeach = []

bot = Bot(token=TOKEN)
dp = Dispatcher()

_db_client: Optional[Client] = None

def get_app_now() -> datetime.datetime:
    return datetime.datetime.now(APP_TIMEZONE).replace(tzinfo=None)

def get_current_shift_window(now_dt=None):
    if now_dt is None:
        now_dt = get_app_now()
    schedules_path = "/schedules.json"
    with open(schedules_path, "r", encoding="utf-8") as f:
            schedules = json.load(f)
    now_time = now_dt.time()
    today_date = now_dt.date()

    for item in schedules:
        start_parts = [int(p) for p in item['start'].split(':')]
        end_parts = [int(p) for p in item['end'].split(':')]
        
        start_time = datetime.time(start_parts[0], start_parts[1])
        is_midnight_end = (end_parts[0] == 0 or end_parts[0] == 24) and end_parts[1] == 0
        
        if is_midnight_end:
            start_dt = datetime.datetime.combine(today_date, start_time)
            end_dt = datetime.datetime.combine(today_date + datetime.timedelta(days=1), datetime.time(0, 0))
            if start_dt <= now_dt < end_dt:
                return start_dt.strftime('%Y-%m-%d %H:%M:%S'), end_dt.strftime('%Y-%m-%d %H:%M:%S')
        elif start_parts[0] <= end_parts[0]:
            end_time = datetime.time(end_parts[0], end_parts[1])
            start_dt = datetime.datetime.combine(today_date, start_time)
            end_dt = datetime.datetime.combine(today_date, end_time)
            if start_dt <= now_dt < end_dt:
                return start_dt.strftime('%Y-%m-%d %H:%M:%S'), end_dt.strftime('%Y-%m-%d %H:%M:%S')
        else:
            end_time = datetime.time(end_parts[0], end_parts[1])
            if now_time >= start_time:
                start_dt = datetime.datetime.combine(today_date, start_time)
                end_dt = datetime.datetime.combine(today_date + datetime.timedelta(days=1), end_time)
            else:
                start_dt = datetime.datetime.combine(today_date - datetime.timedelta(days=1), start_time)
                end_dt = datetime.datetime.combine(today_date, end_time)
            if start_dt <= now_dt < end_dt:
                return start_dt.strftime('%Y-%m-%d %H:%M:%S'), end_dt.strftime('%Y-%m-%d %H:%M:%S')

def ShiftCodeToShiftName(text):
    admission_year = int(text[:-3])
    letter = text[-3]
    digit = text[-2]
    group = text[-1]

    base = 10 if digit == '1' else int(digit)
    today = get_app_now().date()
    coef = 1 if today.month <= 5 else 0
    grade = base + (today.year - admission_year) - coef

    suffix = '' if group == '0' else group
    return f"{grade}-{letter}{suffix}"


def get_db_client() -> Client:
    global _db_client
    if _db_client is None or _db_client.closed:
        if not DBASE_LINK:
            raise RuntimeError("DBaseLink is not set in environment")
        _db_client = create_client(url=DBASE_LINK, auth_token=DBASE_TOKEN)
    return _db_client


async def Send_Statistic(chat_code):
    client = get_db_client()

    manager_res = await client.execute("SELECT manager_id FROM managers WHERE chat_code = ?", (chat_code,))
    manager_id = manager_res.rows[0] if manager_res.rows else None
    if manager_id is None:
        return "Вас нема в Remano4"
    start_ts, end_ts = get_current_shift_window()
    records_res = await client.execute(
        "SELECT user_id, shift_id FROM attendance WHERE manager_id = ? AND timestamp >= ? AND timestamp < ?",
        (manager_id[0], start_ts, end_ts),
    )
    records = records_res.rows
    if not records:
        return 'Ніхто не прийшов'
    shift_id = records[0][1]
    Ті_хто_прийшов = [row[0] for row in records]

    shift_res = await client.execute("SELECT shift_code FROM shifts WHERE shift_id = ?", (shift_id,))
    shift_name = ShiftCodeToShiftName(shift_res.rows[0][0])

    users_res = await client.execute("SELECT user_id, user_name FROM users WHERE shist_id = ?", (shift_id,))
    users = users_res.rows

    answer = f"Сьогодні {start_ts[0:11]}\nВ классі {shift_name} на урок з {start_ts[11:16]} - {end_ts[11:16]} прийшли:\n\n"
    Не_прийшли = []
    for user in users:
        if user[0] in Ті_хто_прийшов:
            answer += f"✅ {user[1]}\n"
        else:
            answer += f"❌ {user[1]}\n"
            Не_прийшли.append(user[1])
    if len(Не_прийшли) > 0:
        answer += f"\n Із {len(users)} учнів, {len(Не_прийшли)} не прийшли: {Не_прийшли}."
    else:
        answer += f"\n Всі {len(users)} учнів прийшли на урок."
    return answer


async def Get_Usernames():
    start_ts, end_ts = get_current_shift_window()
    res = await get_db_client().execute(
        "SELECT chat_code FROM managers WHERE manager_id IN (SELECT manager_id FROM attendance WHERE timestamp >= ? AND timestamp < ?)",
        (start_ts, end_ts),
    )
    return res.rows


@dp.message(CommandStart())
async def start_handler(message: types.Message):
    chat_id = message.chat.id
    username = message.from_user.username

    if username:
        print(username)
        res = await get_db_client().execute(
            "UPDATE managers SET chat_code = ? WHERE username = ?",
            (chat_id, username),
        )
        print(username)
        if res.rows_affected == 0:
            await message.answer('Здається вас не зареєстрували в Remano4')
        else:
            await message.answer(f"Привіт, @{username}! Ви зареєстровані в remano.")
    else:
        await message.answer("Привіт, у вас не відкритий Username")


async def SendStatistickForAllOnTheTime(time_str: str):
    managers = await Get_Usernames()
    if managers is not None:
        for manager in managers:
            if(manager[0] not in TheTeach):
                stat_text = await Send_Statistic(manager[0])
                await bot.send_message(chat_id=manager[0], text=f"{stat_text} \nНе забудьте записати в журнал")
    TheTeach.clear()


@dp.message(Command("list"))
async def cmd_name(message: types.Message):
  chat_id = message.chat.id
  TheTeach.append(chat_id)
  await message.answer(await Send_Statistic(chat_id))


async def main():
    logging.basicConfig(level=logging.INFO)

    db_client = get_db_client()
    for item in SCHEDULE_DATA:
        time_str = item["check"]
        hour, minute = map(int, time_str.split(":"))
        SCHEDULER.add_job(
            SendStatistickForAllOnTheTime,
            trigger="cron",
            hour=hour,
            minute=minute,
            args=[time_str], )
    SCHEDULER.start()
    try:
        await dp.start_polling(bot)
    finally:
        await db_client.close()

if __name__ == "__main__":
    asyncio.run(main())