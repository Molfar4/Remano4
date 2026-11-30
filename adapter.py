from datetime import date
import werkzeug.security
import datetime
import json

def ShiftCodeToShiftName(text):
    form = int(text[-2]) if text[-1] != '1' else 10
    coef = 1 if date.today().month<=5 else 0
    grouop= "" if text[-1] == '0' else (' Перша' if text[-1]== '1' else ' Друга') 
    return  str(form + ( date.today().year-int(text[:4])  ) -coef ) + '-' + text[-3] + grouop

def ShiftNameToShiftCode(text):
    year = '2025' if text[:2] == '11' else '2026'
    form = text[0] if text[0]!='1' else '1'
    letter = text[2] if text[0]!='1' else text[3]
    group = text[-1]
    return year + letter + form + group

def GeneratePasswordHash(password):
    return werkzeug.security.generate_password_hash(password)
    
def get_current_shift_window(now_dt=None):
    if now_dt is None:
        now_dt = datetime.datetime.now()
    with open("schedules.json", "r", encoding="utf-8") as f:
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