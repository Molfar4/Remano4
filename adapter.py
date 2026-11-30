import datetime
import json
import os
import re
from zoneinfo import ZoneInfo
import werkzeug.security

APP_TIMEZONE = ZoneInfo(os.getenv("TZ", "Europe/Kyiv"))
BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def get_app_now() -> datetime.datetime:
    """Return current naive datetime in the configured application timezone."""
    return datetime.datetime.now(APP_TIMEZONE).replace(tzinfo=None)


def ShiftNameToShiftCode(text):
    match = re.fullmatch(r'(\d{1,2})-([А-ЯҐЄІЇ])([12])?', text.strip())
    if not match:
        raise ValueError(f"Невірний формат назви класу: {text!r}")

    grade = int(match.group(1))
    letter = match.group(2)
    group = match.group(3) or '0'

    base = 10 if grade in (10, 11) else grade
    digit = '1' if grade in (10, 11) else str(grade)

    today = get_app_now().date()
    coef = 1 if today.month <= 5 else 0
    admission_year = today.year - grade + base - coef

    return f"{admission_year}{letter}{digit}{group}"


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

def GeneratePasswordHash(password):
    return werkzeug.security.generate_password_hash(password)
    
def get_current_shift_window(now_dt=None):
    if now_dt is None:
        now_dt = get_app_now()
    schedules_path = os.path.join(BASE_DIR, "schedules.json")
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