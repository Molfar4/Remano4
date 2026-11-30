import asyncio
from aiogram import Bot, Dispatcher, types, F
from apscheduler.schedulers.asyncio import AsyncIOScheduler
import json
import logging
import sqlite3
from aiogram.filters import CommandStart, Command
from adapter import get_current_shift_window, ShiftCodeToShiftName
from dotenv import load_dotenv
import os

load_dotenv()

DATABASE = "DBase.db"
TOKEN = os.getenv("StatistToken")
with open ('schedules.json', 'r', encoding='utf-8') as f:
    SCHEDULE_DATA = json.load(f)
SCHEDULER = AsyncIOScheduler(timezone="Europe/Kyiv")
TheTeach = []

bot = Bot(token=TOKEN)
dp = Dispatcher()

def Send_Statistic(chat_code):
    conn = sqlite3.connect(DATABASE)
    cursor = conn.cursor()

    cursor.execute("SELECT manager_id FROM managers WHERE chat_code = ?", (chat_code,))
    manager_id = cursor.fetchone()
    if manager_id is None:
        return "Вас нема в Remano4"
    start_ts, end_ts = get_current_shift_window()
    cursor.execute("SELECT user_id, shift_id FROM attendance WHERE manager_id = ? AND timestamp >= ? AND timestamp < ?", (manager_id[0], start_ts, end_ts))
    records = cursor.fetchall()
    if not records:
        return 'Ніхто не прийшов'
    shift_id = records[0][1]
    Ті_хто_прийшов = [row[0] for row in records]

    cursor.execute("SELECT shift_code FROM shifts WHERE shift_id = ?", (shift_id,))
    
    shift_name = ShiftCodeToShiftName(cursor.fetchone()[0])
    cursor.execute("SELECT user_id, user_name FROM users WHERE shist_id = ?", (shift_id,))
    users = cursor.fetchall() 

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
def Get_Usernames():
    start_ts, end_ts = get_current_shift_window()
    conn = sqlite3.connect(DATABASE)
    cursor = conn.cursor()

    cursor.execute("SELECT chat_code FROM managers WHERE manager_id IN (SELECT manager_id FROM attendance WHERE timestamp >= ? AND timestamp < ?)", (start_ts, end_ts))
    uses = cursor.fetchall()
    if uses is None:
        return None
    else:
        return uses

@dp.message(CommandStart())
async def start_handler(message: types.Message):
    chat_id = message.chat.id
    username = message.from_user.username

    if username:
        conn = sqlite3.connect(DATABASE)
        cursor = conn.cursor()
        print(username)
        cursor.execute("UPDATE managers SET chat_code = ? WHERE username = ?",(chat_id, username),)
        print(username)
        if cursor.rowcount == 0:
            await message.answer('Здається вас не зареєстрували в Remano4')
        else:
            await message.answer(f"Привіт, @{username}! Ви зареєстровані в remano.")
        conn.commit()
        conn.close()
    else:
        await message.answer("Привіт, у вас не відкритий Username")

async def SendStatistickForAllOnTheTime(time_str: str):
    managers = Get_Usernames()
    if managers is not None:
        for manager in managers:
            if(manager[0] not in TheTeach):
                await bot.send_message(chat_id=manager[0], text=f"{Send_Statistic(manager[0])} \nНе забудьте записати в журнал")
    TheTeach.clear()

@dp.message(Command("list"))
async def cmd_name(message: types.Message):
  chat_id = message.chat.id
  TheTeach.append(chat_id)
  await message.answer(Send_Statistic(chat_id))

async def main():
    logging.basicConfig(level=logging.INFO)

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
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())