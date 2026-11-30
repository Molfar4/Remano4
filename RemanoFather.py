import asyncio
import logging
import sqlite3
from contextlib import closing
from typing import Optional
from aiogram import Bot, Dispatcher, Router, F
from aiogram.fsm.state import State, StatesGroup
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,)

from adapter import GeneratePasswordHash, ShiftNameToShiftCode
from dotenv import load_dotenv
import os

load_dotenv()

logging.basicConfig(level=logging.INFO)

BOT_TOKEN =  api_key = os.getenv("FatherToken")

router = Router()

DB_PATH = "DBase.db"



class AddManagerFSM(StatesGroup):
    password = State()
    name = State()
    username = State()


class AddShiftFSM(StatesGroup):
    name = State()


class ConfigureAccessFSM(StatesGroup):
    choosing_manager = State()
    choosing_shifts = State()

def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.row_factory = sqlite3.Row
    return conn




# ---------------------------------------------------------------- managers

class DuplicateManagerError(Exception):
    """Пароль (хеш) або username вже заняті іншим вчителем."""


def add_manager(name: str, username: Optional[str], key_hash: str) -> int:
    username = username.lstrip("@") if username else None
    try:
        with closing(get_connection()) as conn, conn:
            cur = conn.execute(
                "INSERT INTO managers (name, key_hesh, username) VALUES (?, ?, ?)",
                (name, key_hash, username),
            )
            return cur.lastrowid
    except sqlite3.IntegrityError as e:
        raise DuplicateManagerError(str(e)) from e


def get_all_managers() -> list[sqlite3.Row]:
    with closing(get_connection()) as conn:
        return conn.execute(
            "SELECT manager_id, name, username FROM managers ORDER BY name"
        ).fetchall()


def get_manager(manager_id: int) -> Optional[sqlite3.Row]:
    with closing(get_connection()) as conn:
        return conn.execute(
            "SELECT * FROM managers WHERE manager_id = ?", (manager_id,)
        ).fetchone()


# ------------------------------------------------------------------ shifts

class DuplicateShiftError(Exception):
    """Такой shift_code уже существует."""


def add_shift(shift_code: str) -> int:
    try:
        with closing(get_connection()) as conn, conn:
            cur = conn.execute(
                "INSERT INTO shifts (shift_code) VALUES (?)", (shift_code,)
            )
            return cur.lastrowid
    except sqlite3.IntegrityError as e:
        raise DuplicateShiftError(str(e)) from e


def get_all_shifts() -> list[sqlite3.Row]:
    with closing(get_connection()) as conn:
        return conn.execute(
            "SELECT shift_id, shift_code FROM shifts ORDER BY shift_code"
        ).fetchall()


# ------------------------------------------------------------ manager_access

def get_manager_shift_ids(manager_id: int) -> set[int]:
    with closing(get_connection()) as conn:
        rows = conn.execute(
            "SELECT shift_id FROM manager_access WHERE manager_id = ?",
            (manager_id,),
        ).fetchall()
    return {row["shift_id"] for row in rows}


def grant_access(manager_id: int, shift_id: int) -> None:
    with closing(get_connection()) as conn, conn:
        conn.execute(
            "INSERT OR IGNORE INTO manager_access (manager_id, shift_id) VALUES (?, ?)",
            (manager_id, shift_id),
        )


def revoke_access(manager_id: int, shift_id: int) -> None:
    with closing(get_connection()) as conn, conn:
        conn.execute(
            "DELETE FROM manager_access WHERE manager_id = ? AND shift_id = ?",
            (manager_id, shift_id),
        )


def toggle_access(manager_id: int, shift_id: int) -> bool:
    """Переключає доступ видасть True якщо виданий"""
    current = get_manager_shift_ids(manager_id)
    if shift_id in current:
        revoke_access(manager_id, shift_id)
        return False
    grant_access(manager_id, shift_id)
    return True


def main_menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="➕ Додати вчителя", callback_data="menu:add_manager")],
            [InlineKeyboardButton(text="➕ Добавить клас", callback_data="menu:add_shift")],
            [InlineKeyboardButton(text="⚙ Налаштувати доступи", callback_data="menu:config_access")],
        ]
    )


def cancel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="✖ Отмена", callback_data="menu:cancel")]]
    )


def managers_list_kb(managers) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text=f"{m['name']} (@{m['username']})" if m["username"] else m["name"],
                               callback_data=f"cfg:manager:{m['manager_id']}")]
        for m in managers
    ]
    rows.append([InlineKeyboardButton(text="✖ Відмінити", callback_data="menu:cancel")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def shifts_toggle_kb(shifts, granted_ids: set[int]) -> InlineKeyboardMarkup:
    rows = []
    for s in shifts:
        mark = "✅" if s["shift_id"] in granted_ids else "⬜"
        rows.append([InlineKeyboardButton(
            text=f"{mark} {s['shift_code']}",
            callback_data=f"cfg:toggle:{s['shift_id']}",
        )])
    rows.append([InlineKeyboardButton(text="✅ Готово", callback_data="cfg:done")])
    rows.append([InlineKeyboardButton(text="⬅ Назад до вчителів", callback_data="menu:config_access")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


# ------------------------------------------------------------------- start



@router.message(CommandStart(), F.from_user.id == 6271268193)
async def cmd_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("Головне меню:", reply_markup=main_menu_kb())

@router.message(CommandStart(), F.from_user.id != 6271268193)
async def other_users(message: Message):
  await message.answer("Бот закритий.")

@router.callback_query(F.data == "menu:cancel")
async def cb_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.message.edit_text("Відмінено. Головне меню:", reply_markup=main_menu_kb())
    await callback.answer()


# ================================================================ ADD MANAGER

@router.callback_query(F.data == "menu:add_manager")
async def cb_add_manager_start(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AddManagerFSM.password)
    await callback.message.edit_text(
        "Введіть пароль для нового вчителя:", reply_markup=cancel_kb()
    )
    await callback.answer()


@router.message(AddManagerFSM.password)
async def add_manager_password(message: Message, state: FSMContext) -> None:
    await state.update_data(password=message.text)
    await state.set_state(AddManagerFSM.name)
    await message.answer("Введіть ім'я вчителя:", reply_markup=cancel_kb())


@router.message(AddManagerFSM.name)
async def add_manager_name(message: Message, state: FSMContext) -> None:
    await state.update_data(name=message.text)
    await state.set_state(AddManagerFSM.username)
    await message.answer(
        "Введіть telegram username вчителя (можна з @, або '-' якщо немає):",
        reply_markup=cancel_kb(),
    )


@router.message(AddManagerFSM.username)
async def add_manager_username(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    password = data["password"]
    name = data["name"]
    raw_username = message.text.strip()
    username = None if raw_username in ("-", "") else raw_username.lstrip("@")

    key_hash = GeneratePasswordHash(password)

    try:
        manager_id = add_manager(name=name, username=username, key_hash=key_hash)
    except DuplicateManagerError:
        await message.answer(
            "Помилка: такий пароль чи username уже використовує інший учитель. "
            "Спробуйте знову.",
            reply_markup=cancel_kb(),
        )
        return

    await state.clear()
    await message.answer(
        f"Учитель доданий ✅\nID: {manager_id}\nІм'я: {name}\n"
        f"Username: @{username}" if username else f"Учитель доданий ✅\nID: {manager_id}\nИмя: {name}",
        reply_markup=main_menu_kb(),
    )


# ================================================================== ADD SHIFT

@router.callback_query(F.data == "menu:add_shift")
async def cb_add_shift_start(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AddShiftFSM.name)
    await callback.message.edit_text("Введіть назву нового класу:", reply_markup=cancel_kb())
    await callback.answer()


@router.message(AddShiftFSM.name)
async def add_shift_name(message: Message, state: FSMContext) -> None:
    shift_name = message.text.strip().upper()
    shift_code = ShiftNameToShiftCode(shift_name)

    try:
        shift_id = add_shift(shift_code)
    except DuplicateShiftError:
        await message.answer(
            "Помилка, клас с таки кодом уже існує, виберіть іншу назву.",
            reply_markup=cancel_kb(),
        )
        return

    await state.clear()
    await message.answer(
        f"Клас доданий ✅\nID: {shift_id}\nКод: {shift_code}",
        reply_markup=main_menu_kb(),
    )


# ============================================================ CONFIGURE ACCESS

@router.callback_query(F.data == "menu:config_access")
async def cb_config_access_start(callback: CallbackQuery, state: FSMContext) -> None:
    managers = get_all_managers()
    if not managers:
        await callback.message.edit_text(
            "Спочатку додайте хоча б одного вчителя.", reply_markup=main_menu_kb()
        )
        await callback.answer()
        return

    await state.set_state(ConfigureAccessFSM.choosing_manager)
    await callback.message.edit_text(
        "Виберіть вчителя якому треба дати доступи:",
        reply_markup=managers_list_kb(managers),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("cfg:manager:"))
async def cb_config_access_pick_manager(callback: CallbackQuery, state: FSMContext) -> None:
    manager_id = int(callback.data.split(":")[2])
    manager = get_manager(manager_id)
    shifts = get_all_shifts()

    if not shifts:
        await callback.message.edit_text(
            "Спочатку додайте хоча б один клас.", reply_markup=main_menu_kb()
        )
        await state.clear()
        await callback.answer()
        return

    granted = get_manager_shift_ids(manager_id)
    await state.set_state(ConfigureAccessFSM.choosing_shifts)
    await state.update_data(manager_id=manager_id)

    await callback.message.edit_text(
        f"Доступи вчителів «{manager['name']}».\n"
        f"Натискайте на класси щоб видати\забрати доступ:",
        reply_markup=shifts_toggle_kb(shifts, granted),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("cfg:toggle:"))
async def cb_config_access_toggle(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    manager_id = data.get("manager_id")
    if manager_id is None:
        await callback.answer("Сесія закінчилас, почніть заново.", show_alert=True)
        return

    shift_id = int(callback.data.split(":")[2])
    toggle_access(manager_id, shift_id)

    shifts = get_all_shifts()
    granted = get_manager_shift_ids(manager_id)
    await callback.message.edit_reply_markup(reply_markup=shifts_toggle_kb(shifts, granted))
    await callback.answer()


@router.callback_query(F.data == "cfg:done")
async def cb_config_access_done(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.message.edit_text("Доступи збережені ✅\nГлавне меню:", reply_markup=main_menu_kb())
    await callback.answer()

async def main() -> None:
    bot = Bot(token=BOT_TOKEN)
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())