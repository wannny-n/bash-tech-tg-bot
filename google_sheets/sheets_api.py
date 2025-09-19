# Файл: /google_sheets/sheets_api.py (ЧАСТЬ 1 из 3)

import gspread
import logging
from datetime import datetime, timedelta
from aiogram import Bot
from aiogram.exceptions import TelegramAPIError

# --- Константы ---
CREDENTIALS_FILE = 'credentials.json'
SPREADSHEET_NAME = 'Учет Спецтехники'

# --- Глобальная переменная для хранения подключения ---
sh = None


# === БЛОК 1: Подключение и вспомогательные функции ===

def get_spreadsheet():
    """Функция-менеджер подключения. Возвращает или устанавливает подключение."""
    global sh
    if sh is not None:
        return sh
    try:
        logging.info("Устанавливаем новое подключение к Google Sheets...")
        gc = gspread.service_account(filename=CREDENTIALS_FILE)
        sh = gc.open(SPREADSHEET_NAME)
        logging.info("Успешно подключился к Google Sheets.")
        return sh
    except Exception as e:
        logging.critical(f"Критическая ошибка подключения к Google Sheets: {e}", exc_info=True)
        return None


def to_float(value) -> float:
    """Надежно преобразует любое значение из Google Sheets в float."""
    if value is None:
        return 0.0
    str_value = str(value)
    cleaned_value = str_value.replace(' ', '').replace('\xa0', '').replace(',', '.')
    try:
        return float(cleaned_value)
    except (ValueError, TypeError):
        return 0.0


def normalize_phone(phone: str) -> str:
    """Приводит любой номер телефона к единому формату '7...'."""
    clean_phone = ''.join(filter(str.isdigit, str(phone)))
    if len(clean_phone) == 11 and (clean_phone.startswith('7') or clean_phone.startswith('8')):
        return '7' + clean_phone[1:]
    if len(clean_phone) == 10:
        return '7' + clean_phone
    return clean_phone


# === БЛОК 2: Функции для Машиниста ===

def add_raw_data_row(user_phone: str, report_data: dict, report_date_obj: datetime | None = None,
                     shift: str | None = None):
    """Добавляет строку с сырыми данными отчета в лист 'raw_data'."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet:
        logging.warning("Не могу добавить запись, нет подключения.")
        return False
    try:
        worksheet = spreadsheet.worksheet("raw_data")
        if report_date_obj is None:
            report_date_obj = datetime.now()
        shift_hour = 10 if shift == 'day' else 20
        final_datetime = report_date_obj.replace(hour=shift_hour, minute=0, second=0, microsecond=0)
        report_timestamp_str = final_datetime.strftime('%d.%m.%Y %H:%M:%S')
        row_to_insert = [
            report_timestamp_str, user_phone, report_data.get('day_type', ''),
            report_data.get('gos_nomer', ''), to_float(report_data.get('repair_hours', 0)),
            to_float(report_data.get('work_hours', 0)), to_float(report_data.get('fuel', 0)),
            report_data.get('status', '')
        ]
        worksheet.append_row(row_to_insert)
        logging.info(
            f"Данные для {user_phone} за {report_date_obj.strftime('%d.%m.%Y')} ({shift} смена) успешно записаны.")
        return True
    except Exception as e:
        logging.error(f"Произошла ошибка при записи в лист 'raw_data': {e}", exc_info=True)
        return False


def get_driver_monthly_summary(user_phone: str) -> dict | None:
    """Считает итоговую сводку для машиниста, используя ставку типа техники."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return None
    try:
        # Сбор данных по машинисту из raw_data
        worksheet_raw = spreadsheet.worksheet("raw_data")
        all_raw_records = worksheet_raw.get_all_records()
        current_month, current_year = datetime.now().month, datetime.now().year

        driver_records = []
        phone_to_find_normalized = normalize_phone(user_phone)
        for record in all_raw_records:
            try:
                record_date = datetime.strptime(record['Дата и время записи'].split(' ')[0], '%d.%m.%Y')
                phone_from_sheet_normalized = normalize_phone(record.get('Телефон машиниста', ''))
                if phone_from_sheet_normalized == phone_to_find_normalized and record_date.month == current_month and record_date.year == current_year:
                    driver_records.append(record)
            except (ValueError, TypeError):
                continue

        if not driver_records:
            return {"worked_hours": 0, "earned_rub": 0, "trip_days": 0, "trip_payment": 0}

        # Получение справочных данных из handbook
        worksheet_handbook = spreadsheet.worksheet("handbook")
        rates_data = {row[0]: to_float(row[2]) for row in worksheet_handbook.get("A2:C") if len(row) > 2 and row[0]}
        vehicle_types_map = {row[0]: row[2] for row in worksheet_handbook.get("E2:G") if len(row) > 2 and row[0]}

        # Расчеты
        total_work_hours, earned_rub = 0, 0
        trip_dates = set()
        REPAIR_RATE = 250
        for record in driver_records:
            work_hours = to_float(record.get('Часы работы', 0))
            repair_hours = to_float(record.get('Часы ремонта', 0))
            total_work_hours += work_hours + repair_hours

            earned_rub += repair_hours * REPAIR_RATE

            gos_nomer = record.get('Госномер')
            if gos_nomer and work_hours > 0:
                vehicle_type = vehicle_types_map.get(gos_nomer)
                if vehicle_type:
                    base_rate = rates_data.get(vehicle_type, 0)
                    earned_rub += work_hours * base_rate
                else:
                    logging.warning(f"Для госномера {gos_nomer} не найден тип техники, рабочие часы не оплачены.")

            day_type, status = record.get('Тип дня', ''), record.get('Статус', '')
            if day_type in ['work', 'repair', 'work_repair'] or status == 'ПО':
                trip_dates.add(record['Дата и время записи'].split(' ')[0])

        trip_days = len(trip_dates)
        return {
            "worked_hours": round(total_work_hours, 2), "earned_rub": int(earned_rub),
            "trip_days": trip_days, "trip_payment": trip_days * 700
        }
    except Exception as e:
        logging.error(f"Критическая ошибка при получении сводки для {user_phone}: {e}", exc_info=True)
        return None


# Файл: /google_sheets/sheets_api.py (ЧАСТЬ 2 из 3)

# === БЛОК 3: Функции для Механика и Админа (Управление техникой) ===
def get_vehicles_for_to() -> list[dict]:
    spreadsheet = get_spreadsheet()
    if not spreadsheet:
        logging.warning("Не могу получить список техники для ТО, нет подключения.")
        return []
    try:
        worksheet = spreadsheet.worksheet("to_tracker")
        all_records = worksheet.get_all_records()
        vehicles_with_issues = []
        for record in all_records:
            status = record.get('Статус')
            if status and status.strip().upper() != 'ОК':
                vehicles_with_issues.append({
                    'gos_nomer': record.get('Госномер'),
                    'hours_left': record.get('Осталось часов до ТО')
                })
        return vehicles_with_issues
    except Exception as e:
        logging.error(f"Ошибка при получении списка техники для ТО: {e}", exc_info=True)
        return []
def get_vehicle_types() -> list[dict]:
    """Возвращает список типов техники из handbook (A, B, C)."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return []
    try:
        worksheet = spreadsheet.worksheet("handbook")
        types_data = worksheet.get("A2:C")
        return [{'type': row[0], 'code': row[1], 'rate': to_float(row[2])} for row in types_data if
                len(row) > 1 and row[0]]
    except Exception as e:
        logging.error(f"Ошибка при получении типов техники: {e}", exc_info=True)
        return []


def get_vehicles_by_type(vehicle_type: str) -> list[str]:
    """Возвращает список госномеров для указанного типа техники (из E, G)."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return []
    try:
        worksheet = spreadsheet.worksheet("handbook")
        all_vehicles = worksheet.get("E2:G")
        return [row[0] for row in all_vehicles if len(row) > 2 and row[2] == vehicle_type]
    except Exception as e:
        logging.error(f"Ошибка при получении техники по типу '{vehicle_type}': {e}", exc_info=True)
        return []


def add_vehicle_to_handbook(data: dict) -> str:
    """Добавляет технику в handbook (E,F,G) и to_tracker."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return "error"
    try:
        worksheet_handbook = spreadsheet.worksheet("handbook")
        # Ищем в столбце E (Госномер)
        cell = worksheet_handbook.find(data.get('gos_nomer'), in_column=5)
        if cell:
            return "duplicate"

        # E:Госномер, F:Модель, G:Тип
        # Находим первую свободную строку в блоке техники (по столбцу E)
        vehicle_list = worksheet_handbook.col_values(5)
        next_free_row = len(vehicle_list) + 1
        worksheet_handbook.update(
            f'E{next_free_row}:G{next_free_row}',
            [[data.get('gos_nomer'), data.get('model'), data.get('v_type')]]
        )

        worksheet_tracker = spreadsheet.worksheet("to_tracker")
        tracker_row = [data.get('gos_nomer'), 0, 250, "", ""]
        worksheet_tracker.append_row(tracker_row)

        logging.info(f"Добавлена новая техника: {data.get('gos_nomer')}")
        return "success"
    except Exception as e:
        logging.error(f"Ошибка при добавлении техники: {e}", exc_info=True)
        return "error"


def mark_to_as_done(gos_nomer: str, to_type: str, user_full_name: str) -> bool:
    """Отмечает ТО как выполненное: обновляет to_tracker и добавляет запись в to_history."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return False
    try:
        worksheet_tracker = spreadsheet.worksheet("to_tracker")
        cell = worksheet_tracker.find(gos_nomer, in_column=1)
        if not cell:
            logging.warning(f"Не найден госномер {gos_nomer} в to_tracker для отметки ТО.")
            return False

        next_to_map = {"ТО-250": 500, "ТО-500": 750, "ТО-750": 1000, "ТО-1000": 2000, "ТО-2000": 250}
        next_to_target = next_to_map.get(to_type, 250)

        if to_type == "ТО-2000":
            worksheet_tracker.update_cell(cell.row, 2, 0)  # B: Текущая наработка
            logging.info(f"Сброшена наработка для {gos_nomer} после ТО-2000.")

        worksheet_tracker.update_cell(cell.row, 3, next_to_target)  # C: Следующее ТО

        worksheet_history = spreadsheet.worksheet("to_history")
        history_row = [datetime.now().strftime('%d.%m.%Y'), gos_nomer, to_type, user_full_name,
                       "Выполнено через Telegram-бот"]
        worksheet_history.append_row(history_row)

        logging.info(f"ТО ({to_type}) для {gos_nomer} отмечено. Статус в таблице обновится автоматически.")
        return True
    except Exception as e:
        logging.error(f"Ошибка при отметке ТО для {gos_nomer}: {e}", exc_info=True)
        return False


def update_vehicle_type_rate(vehicle_type: str, new_rate: float) -> bool:
    """Обновляет часовую ставку для типа техники в handbook (колонка C)."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return False
    try:
        worksheet = spreadsheet.worksheet("handbook")
        cell = worksheet.find(vehicle_type, in_column=1)  # Ищем в столбце A
        if not cell:
            logging.warning(f"Тип техники '{vehicle_type}' не найден для обновления ставки.")
            return False
        worksheet.update_cell(cell.row, 3, new_rate)  # Обновляем столбец C
        logging.info(f"Обновлена ставка для типа '{vehicle_type}' на {new_rate}")
        return True
    except Exception as e:
        logging.error(f"Ошибка при обновлении ставки для типа '{vehicle_type}': {e}", exc_info=True)
        return False


# === БЛОК 4: Функции для Админа (Управление машинистами) ===

def is_driver_in_handbook(phone: str) -> bool:
    """Проверяет, существует ли машинист с таким телефоном в handbook (колонка I)."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return False
    try:
        worksheet = spreadsheet.worksheet("handbook")
        phone_normalized = normalize_phone(phone)
        phone_list_raw = worksheet.col_values(9)  # Колонка I
        for phone_in_sheet in phone_list_raw:
            if normalize_phone(phone_in_sheet) == phone_normalized:
                return True
        return False
    except Exception as e:
        logging.error(f"Ошибка при проверке наличия машиниста {phone}: {e}", exc_info=True)
        return False


def add_new_driver(data: dict) -> str:
    """Автоматически добавляет ТЕЛЕФОН и ФИО нового машиниста в handbook (колонки I, J)."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return "error"
    try:
        worksheet = spreadsheet.worksheet("handbook")
        phone_list = worksheet.col_values(9)  # Колонка I
        phone_to_add = data.get('phone')
        phone_to_add_normalized = normalize_phone(phone_to_add)
        for phone_in_sheet in phone_list:
            if normalize_phone(phone_in_sheet) == phone_to_add_normalized:
                return "duplicate"
        next_free_row = len(phone_list) + 1
        worksheet.update(f'I{next_free_row}:J{next_free_row}', [[phone_to_add, data.get('fio')]])
        logging.info(f"Автоматически добавлен новый машинист: {data.get('fio')}")
        return "success"
    except Exception as e:
        logging.error(f"Ошибка при автоматическом добавлении машиниста: {e}", exc_info=True)
        return "error"


def add_driver_to_handbook(data: dict) -> str:
    """Добавляет нового машиниста в handbook (колонки I, J, K) от имени админа."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return "error"
    try:
        worksheet = spreadsheet.worksheet("handbook")
        phone_list = worksheet.col_values(9)  # Колонка I
        if data.get('phone') in phone_list:
            return "duplicate"
        next_free_row = len(phone_list) + 1
        worksheet.update(f'I{next_free_row}:J{next_free_row}', [[data.get('phone'), data.get('fio')]])
        logging.info(f"Добавлен новый машинист: {data.get('fio')}")
        return "success"
    except Exception as e:
        logging.error(f"Ошибка при добавлении машиниста: {e}", exc_info=True)
        return "error"


def get_all_drivers_from_handbook() -> list[dict]:
    """Возвращает список машинистов из handbook (колонки I, J)."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return []
    try:
        worksheet = spreadsheet.worksheet("handbook")
        driver_data = worksheet.get("I2:J")
        drivers = []
        for i, row in enumerate(driver_data, start=2):
            if not row or not row[1]: continue
            drivers.append({'row_num': i, 'phone': row[0], 'name': row[1]})
        return drivers
    except Exception as e:
        logging.error(f"Ошибка при получении списка машинистов из handbook: {e}", exc_info=True)
        return []


def get_driver_info_by_phone(phone: str) -> dict | None:
    """Возвращает ФИО машиниста по номеру телефона из handbook (колонки I, J)."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return None
    try:
        worksheet = spreadsheet.worksheet("handbook")
        driver_data = worksheet.get("I2:J")
        phone_normalized = normalize_phone(phone)
        for row in driver_data:
            if len(row) > 1 and normalize_phone(row[0]) == phone_normalized:
                return {'phone': row[0], 'name': row[1]}
        logging.warning(f"Информация (ФИО) для машиниста {phone} не найдена в handbook.")
        return None
    except Exception as e:
        logging.error(f"Ошибка при поиске ФИО для {phone}: {e}", exc_info=True)
        return None
# Файл: /google_sheets/sheets_api.py (ЧАСТЬ 3 из 3)

# === БЛОК 5: Функции для Менеджера/Бухгалтера ===

def add_contragent_object(data: dict) -> str:
    """Добавляет новую запись о контрагенте/объекте в лист 'contragents_details'."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return "error"
    try:
        worksheet = spreadsheet.worksheet("contragents_details")
        all_records = worksheet.get_all_records()
        for record in all_records:
            if record.get('Госномер техники') == data.get('gos_nomer') and \
               record.get('Объект / Договор') == data.get('object_name'):
                logging.warning(f"Попытка дублирования записи: {data.get('gos_nomer')} уже привязан к объекту {data.get('object_name')}")
                return "duplicate"
        row_to_insert = [
            data.get('gos_nomer'), data.get('contragent_name'), to_float(data.get('rate')),
            data.get('object_name'), "В работе", data.get('start_date'), ""
        ]
        worksheet.append_row(row_to_insert)
        logging.info(f"Добавлена новая запись в contragents_details: {row_to_insert}")
        return "success"
    except Exception as e:
        logging.error(f"Ошибка при добавлении контрагента: {e}", exc_info=True)
        return "error"

def get_active_objects() -> list[dict]:
    """Возвращает список всех объектов со статусом 'В работе'."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return []
    try:
        worksheet = spreadsheet.worksheet("contragents_details")
        all_records = worksheet.get_all_records()
        active_objects = []
        for i, record in enumerate(all_records, start=2):
            if record.get('Статус') == "В работе":
                record['row_num'] = i
                active_objects.append(record)
        return active_objects
    except Exception as e:
        logging.error(f"Ошибка при получении списка активных объектов: {e}", exc_info=True)
        return []

def close_object(row_num: int) -> bool:
    """Изменяет статус объекта на 'Завершен' и ставит дату завершения (колонки E, G)."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return False
    try:
        worksheet = spreadsheet.worksheet("contragents_details")
        worksheet.update_cell(row_num, 5, "Завершен") # E: Статус
        worksheet.update_cell(row_num, 7, datetime.now().strftime('%d.%m.%Y')) # G: Дата завершения
        logging.info(f"Объект в строке {row_num} закрыт.")
        return True
    except Exception as e:
        logging.error(f"Ошибка при закрытии объекта в строке {row_num}: {e}", exc_info=True)
        return False

def get_contragent_summary(contragent_name: str) -> dict | None:
    """Получает финансовую сводку по контрагенту из 'contragents_debts'."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return None
    try:
        worksheet = spreadsheet.worksheet("contragents_debts")
        cell = worksheet.find(contragent_name, in_column=1)
        if not cell:
            logging.warning(f"Контрагент '{contragent_name}' не найден в листе contragents_debts.")
            return {"total_realization": 0, "total_payment": 0, "debt": 0}
        row_values = worksheet.row_values(cell.row)
        while len(row_values) < 4: row_values.append('0')
        return {
            'total_realization': to_float(row_values[1]), 'total_payment': to_float(row_values[2]),
            'debt': to_float(row_values[3])
        }
    except Exception as e:
        logging.error(f"Ошибка при получении сводки по контрагенту '{contragent_name}': {e}", exc_info=True)
        return None

def get_all_contragents() -> list[dict]:
    """Возвращает список всех контрагентов из 'contragents_debts'."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return []
    try:
        worksheet = spreadsheet.worksheet("contragents_debts")
        all_records = worksheet.get_all_records()
        return [{'name': record.get('Контрагент'), 'row_num': i + 2} for i, record in enumerate(all_records)]
    except Exception as e:
        logging.error(f"Ошибка при получении списка контрагентов: {e}", exc_info=True)
        return []

def add_payment(row_num: int, amount: float) -> bool:
    """Добавляет (прибавляет) сумму оплаты к существующей в 'contragents_debts'."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return False
    try:
        worksheet = spreadsheet.worksheet("contragents_debts")
        current_payment = to_float(worksheet.cell(row_num, 3).value)
        new_payment = current_payment + amount
        worksheet.update_cell(row_num, 3, new_payment)
        logging.info(f"Обновлена оплата в строке {row_num}. Старое: {current_payment}, новое: {new_payment}")
        return True
    except Exception as e:
        logging.error(f"Ошибка при добавлении оплаты в строке {row_num}: {e}", exc_info=True)
        return False


# === БЛОК 6: Функции для автоматических отчетов ===

async def update_moto_hours_daily(bot: Bot, mechanic_ids: list[int], admin_ids: list[int]):
    """
    Ежедневно обновляет моточасы и рассылает уведомления о ТО.
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet:
        logging.warning("Ежедневное обновление: нет подключения к Google Sheets.")
        return None
    logging.info("--- Запуск ежедневного обновления моточасов ---")
    try:
        # Блок 1: Сбор и обновление наработки
        worksheet_raw = spreadsheet.worksheet("raw_data")
        all_records = worksheet_raw.get_all_records()
        now, yesterday = datetime.now(), datetime.now() - timedelta(days=1)
        daily_hours = {}
        for record in all_records:
            try:
                record_date = datetime.strptime(record['Дата и время записи'], '%d.%m.%Y %H:%M:%S')
                if yesterday <= record_date <= now:
                    gos_nomer = record.get('Госномер')
                    work_hours = to_float(record.get('Часы работы', 0))
                    repair_hours = to_float(record.get('Часы ремонта', 0))
                    total_hours = work_hours + repair_hours
                    if gos_nomer and total_hours > 0:
                        daily_hours.setdefault(gos_nomer, 0)
                        daily_hours[gos_nomer] += total_hours
            except (ValueError, TypeError):
                continue

        if not daily_hours:
            logging.info("За последние 24 часа не было записей о работе техники. Обновление наработки не требуется.")
        else:
            logging.info(f"Собраны данные по наработке за сутки: {daily_hours}")
            worksheet_tracker = spreadsheet.worksheet("to_tracker")
            tracker_data = worksheet_tracker.get_all_values()
            headers = tracker_data[0]
            try:
                gos_nomer_col_idx, narabotka_col_idx = headers.index('Госномер'), headers.index('Текущая наработка')
            except ValueError:
                logging.critical(
                    "Критическая ошибка в 'to_tracker': отсутствуют столбцы 'Госномер' или 'Текущая наработка'.")
                return None
            batch_updates = []
            for row_idx, row_data in enumerate(tracker_data[1:], start=2):
                tracker_gos_nomer = row_data[gos_nomer_col_idx]
                if tracker_gos_nomer in daily_hours:
                    current_narabotka = to_float(row_data[narabotka_col_idx])
                    hours_to_add = daily_hours[tracker_gos_nomer]
                    new_narabotka = current_narabotka + hours_to_add
                    batch_updates.append({'range': f'B{row_idx}', 'values': [[new_narabotka]]})
                    logging.info(
                        f"Подготовлено обновление для {tracker_gos_nomer}: {current_narabotka} + {hours_to_add} = {new_narabotka}")
            if batch_updates:
                worksheet_tracker.batch_update(batch_updates)
                logging.info("Наработка в 'to_tracker' успешно обновлена.")

        # Блок 2: Анализ и отправка уведомлений
        logging.info("--- Проверка статусов ТО и отправка уведомлений ---")
        worksheet_tracker = spreadsheet.worksheet("to_tracker")
        tracker_records = worksheet_tracker.get_all_records()
        notifications_sent = 0
        for record in tracker_records:
            gos_nomer = record.get('Госномер')
            status = record.get('Статус')
            if not status or status.strip().upper() == 'ОК':
                continue
            hours_left = to_float(record.get('Осталось часов до ТО'))

            message_text, send_to_admins = None, False
            if status == "Просрочено":
                message_text = f"🚨 <b>ВНИМАНИЕ: ПРОСРОЧЕНО ТО!</b> 🚨\n\nТехника: <b>{gos_nomer}</b>\nПросрочка: <b>{abs(round(hours_left, 1))}</b> моточасов."
                send_to_admins = True
            elif status == "Скоро ТО (<10ч)":
                message_text = f"⚠️ <b>СРОЧНО: Скоро ТО!</b> ⚠️\n\nТехника: <b>{gos_nomer}</b>\nОсталось: <b>{round(hours_left, 1)}</b> моточасов."
            elif status == "Скоро ТО (<50ч)":
                message_text = f"🔔 <b>УВЕДОМЛЕНИЕ: Плановое ТО</b> 🔔\n\nТехника: <b>{gos_nomer}</b>\nОсталось: <b>{round(hours_left, 1)}</b> моточасов."

            if message_text:
                for user_id in mechanic_ids:
                    try:
                        await bot.send_message(user_id, message_text)
                        notifications_sent += 1
                    except TelegramAPIError as e:
                        logging.warning(f"Не удалось отправить уведомление механику ({user_id}): {e}.")
                if send_to_admins:
                    for user_id in admin_ids:
                        try:
                            await bot.send_message(user_id, message_text)
                            notifications_sent += 1
                        except TelegramAPIError as e:
                            logging.warning(f"Не удалось отправить уведомление админу ({user_id}): {e}.")
                logging.info(f"Уведомление для {gos_nomer} (статус: '{status}') разослано.")
        logging.info(f"Проверка завершена. Всего отправлено сообщений: {notifications_sent}")
        return {"status": "success", "notifications": notifications_sent}
    except Exception as e:
        logging.critical(f"Произошла критическая ошибка при ежедневном обновлении: {e}", exc_info=True)
        return None


def get_daily_mechanic_summary() -> dict:
    """Собирает данные для утренней сводки для механика."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return None
    summary = {'overdue_to_count': 0, 'repairing_count': 0}
    try:
        # Считаем просроченные ТО из to_tracker
        worksheet_tracker = spreadsheet.worksheet("to_tracker")
        all_tracker_records = worksheet_tracker.get_all_records()
        overdue_vehicles = {record.get('Госномер') for record in all_tracker_records if
                            record.get('Статус') == "Просрочено"}
        summary['overdue_to_count'] = len(overdue_vehicles)

        # Считаем технику на ремонте за вчера из raw_data
        worksheet_raw = spreadsheet.worksheet("raw_data")
        all_raw_records = worksheet_raw.get_all_records()
        yesterday_date = (datetime.now() - timedelta(days=1)).strftime('%d.%m.%Y')
        repairing_vehicles = set()
        for record in all_raw_records:
            try:
                record_date_str = record.get('Дата и время записи', '').split(' ')[0]
                if record_date_str == yesterday_date:
                    day_type = record.get('Тип дня')
                    if day_type in ['repair', 'work_repair']:
                        repairing_vehicles.add(record.get('Госномер'))
            except Exception:
                continue
        summary['repairing_count'] = len(repairing_vehicles)

        logging.info(f"Собраны данные для утренней сводки: {summary}")
        return summary
    except Exception as e:
        logging.error(f"Ошибка при сборе данных для утренней сводки механика: {e}", exc_info=True)
        return None


def generate_daily_report() -> list | None:
    """Формирует ежедневный отчет о состоянии парка и возвращает его данные."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return None
    logging.info("--- Запуск формирования ежедневного отчета ---")
    try:
        # Сбор и агрегация данных за вчера
        worksheet_raw = spreadsheet.worksheet("raw_data")
        all_raw_records = worksheet_raw.get_all_records()
        yesterday_date_str = (datetime.now() - timedelta(days=1)).strftime('%d.%m.%Y')
        logging.info(f"Собираем данные для отчета за {yesterday_date_str}")

        report_data = {}
        for record in all_raw_records:
            record_date_str = record.get('Дата и время записи', '').split(' ')[0]
            if record_date_str == yesterday_date_str:
                gos_nomer = record.get('Госномер')
                if not gos_nomer: continue
                if gos_nomer not in report_data:
                    report_data[gos_nomer] = {'status': 'Неизвестно', 'hours': 0,
                                              'driver_phone': record.get('Телефон машиниста')}

                work_hours, repair_hours = to_float(record.get('Часы работы', 0)), to_float(
                    record.get('Часы ремонта', 0))
                report_data[gos_nomer]['hours'] += work_hours + repair_hours

                day_type, current_status = record.get('Тип дня'), report_data[gos_nomer]['status']
                if day_type in ['work', 'work_repair']:
                    report_data[gos_nomer]['status'] = 'Работа'
                elif day_type == 'repair' and current_status != 'Работа':
                    report_data[gos_nomer]['status'] = 'Ремонт'
                elif day_type == 'downtime' and current_status not in ['Работа', 'Ремонт']:
                    report_data[gos_nomer]['status'] = 'Простой' if record.get(
                        'Статус') == 'П' else 'Простой на объекте'

        worksheet_report = spreadsheet.worksheet("Daily Report")
        worksheet_report.clear()

        if not report_data:
            logging.info("Данных за вчерашний день для отчета не найдено.")
            worksheet_report.update('A1', [['Госномер', 'Статус за вчера', 'Отработано часов', 'Машинист']])
            return []

        # Получение ФИО машинистов и формирование отчета
        worksheet_handbook = spreadsheet.worksheet("handbook")
        driver_mapping = {str(row[0]).replace('+', ''): row[1] for row in worksheet_handbook.get("I2:J")}

        final_report_rows = [['Госномер', 'Статус за вчера', 'Отработано часов', 'Машинист']]
        for gos_nomer, data in report_data.items():
            driver_phone_clean = normalize_phone(data.get('driver_phone'))
            driver_fio = driver_mapping.get(driver_phone_clean, str(data.get('driver_phone')))
            final_report_rows.append([gos_nomer, data['status'], data['hours'], driver_fio])

        worksheet_report.update('A1', final_report_rows)
        logging.info(f"Ежедневный отчет сформирован. Обработано {len(final_report_rows) - 1} ед. техники.")
        return final_report_rows[1:]
    except Exception as e:
        logging.error(f"Ошибка при формировании ежедневного отчета: {e}", exc_info=True)
        return None


def generate_weekly_trip_report():
    """Формирует еженедельный отчет по командировочным."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return False
    logging.info("--- Запуск формирования еженедельного отчета по командировочным ---")
    try:
        # Определяем период (прошедшая неделя Пн-Вс)
        today = datetime.now()
        start_of_last_week = today - timedelta(days=today.weekday() + 7)
        end_of_last_week = start_of_last_week + timedelta(days=6)
        period_str = f"{start_of_last_week.strftime('%d.%m.%Y')} - {end_of_last_week.strftime('%d.%m.%Y')}"
        logging.info(f"Отчетный период по командировочным: {period_str}")

        # Сбор и агрегация данных
        worksheet_raw = spreadsheet.worksheet("raw_data")
        all_raw_records = worksheet_raw.get_all_records()
        trip_days_data = {}
        for record in all_raw_records:
            try:
                record_date = datetime.strptime(record.get('Дата и время записи', '').split(' ')[0], '%d.%m.%Y')
                if start_of_last_week <= record_date <= end_of_last_week:
                    day_type, status = record.get('Тип дня'), record.get('Статус')
                    if day_type in ['work', 'repair', 'work_repair'] or status == 'ПО':
                        phone = normalize_phone(record.get('Телефон машиниста'))
                        trip_days_data.setdefault(phone, set()).add(record_date.strftime('%Y-%m-%d'))
            except (ValueError, TypeError):
                continue

        if not trip_days_data:
            logging.info("За прошедшую неделю нет данных для отчета по командировочным.")
            return True

        # Формирование и запись отчета
        worksheet_handbook = spreadsheet.worksheet("handbook")
        driver_mapping = {normalize_phone(row[0]): row[1] for row in worksheet_handbook.get("I2:J")}
        worksheet_report = spreadsheet.worksheet("commandirovochnye")

        row_count = len(worksheet_report.get_all_values())
        if row_count > 1: worksheet_report.delete_rows(2, row_count)

        final_report_rows = []
        for phone, dates in trip_days_data.items():
            driver_fio = driver_mapping.get(phone, f"Телефон: +{phone}")
            days_count = len(dates)
            final_report_rows.append([period_str, f"+{phone}", driver_fio, days_count, days_count * 700])

        if final_report_rows:
            final_report_rows.sort(key=lambda x: x[2])
            worksheet_report.append_rows(final_report_rows, table_range='A2')
            logging.info("Еженедельный отчет по командировочным успешно сформирован.")
        return True
    except Exception as e:
        logging.error(f"Ошибка при формировании отчета по командировочным: {e}", exc_info=True)
        return False