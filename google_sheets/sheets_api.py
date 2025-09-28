# Файл: /google_sheets/sheets_api.py (ЧАСТЬ 1 из 3)

import gspread
import logging
from datetime import datetime, timedelta
from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from collections import defaultdict
import gspread.utils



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

# Файл: /google_sheets/sheets_api.py

def add_raw_data_row(user_phone: str, report_data: dict, report_date_obj: datetime | None = None,
                     shift: str | None = None):
    """
    Добавляет строку с данными в raw_data, НЕ затрагивая столбцы с формулами.
    Числа передаются как числа, чтобы Google Sheets сам их отформатировал.
    """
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

        # === ГЛАВНОЕ ИСПРАВЛЕНИЕ: Готовим данные ПРАВИЛЬНО ===
        # Числа должны передаваться как числа (float), а не строки с запятыми
        data_to_insert = [
            report_timestamp_str,
            user_phone,
            report_data.get('day_type', ''),
            report_data.get('gos_nomer', ''),
            to_float(report_data.get('repair_hours', 0)),
            to_float(report_data.get('work_hours', 0)),
            to_float(report_data.get('fuel', 0)),
            report_data.get('status', '')
        ]

        # Оценка состояния (столбец K)
        condition_rating = report_data.get('condition_rating', '')

        # === ИСПРАВЛЕНИЕ №2: Оставляем ТОЛЬКО ОДИН метод записи ===

        # 1. Находим номер следующей пустой строки
        # get_all_values() - самый надежный способ
        all_values = worksheet.get_all_values()
        next_row_num = len(all_values) + 1

        # 2. Готовим пакетное обновление только для нужных столбцов
        batch_updates = [
            # Записываем данные в столбцы A-H
            {'range': f'A{next_row_num}:H{next_row_num}', 'values': [data_to_insert]},
            # Записываем оценку в столбец K
            {'range': f'K{next_row_num}', 'values': [[condition_rating]]}
        ]

        # 3. Выполняем запись ОДИН РАЗ
        worksheet.batch_update(batch_updates, value_input_option='USER_ENTERED')

        logging.info(f"Данные для {user_phone} успешно записаны в строку {next_row_num} листа 'raw_data'.")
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


# Файл: /google_sheets/sheets_api.py

# ... (импорты и другие функции) ...

# === ПОЛНЫЙ КОД ФУНКЦИИ mark_to_as_done ДЛЯ ЗАМЕНЫ ===

def mark_to_as_done(gos_nomer: str, to_type: str, user_full_name: str, fact_data: dict) -> bool:
    """
    Отмечает ТО как выполненное и записывает фактический расход в to_history.
    Работает с числовым форматом to_type (например, "250").
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet:
        logging.error(f"Не удалось отметить ТО для {gos_nomer}: нет подключения к Sheets.")
        return False
    try:
        # --- Часть 1: Обновление to_tracker ---
        worksheet_tracker = spreadsheet.worksheet("to_tracker")
        cell = worksheet_tracker.find(gos_nomer, in_column=1)
        if not cell:
            logging.warning(f"Не найден госномер {gos_nomer} в to_tracker для отметки ТО.")
            return False

        # Карта следующих ТО
        next_to_map = {
            "250": "500", "500": "750", "750": "1000", "1000": "1250",
            "1250": "1500", "1500": "1750", "1750": "2000", "2000": "250"
        }
        next_to_target_value = next_to_map.get(str(to_type), "250")

        # Если это ТО-2000, сбрасываем счетчик наработки
        if str(to_type) == "2000":
            worksheet_tracker.update_cell(cell.row, 2, 0)  # B: Текущая наработка
            logging.info(f"Сброшена наработка для {gos_nomer} после ТО-2000.")

        # Обновляем ячейку 'Следующее ТО' (колонка C) на новое числовое значение
        worksheet_tracker.update_cell(cell.row, 3, int(next_to_target_value))

        # --- Часть 2: Запись в to_history ---
        worksheet_history = spreadsheet.worksheet("to_history")

        # Формируем красивую строку для записи в историю (например, "ТО-250 ч")
        to_type_text_for_history = f"ТО-{to_type} ч"

        history_row = [
            datetime.now().strftime('%d.%m.%Y'),
            gos_nomer,
            to_type_text_for_history,  # <-- Записываем красивый текст
            user_full_name,
            to_float(fact_data.get('Моторное масло (ДВС)', 0)),
            to_float(fact_data.get('Гидравлическое масло', 0)),
            to_float(fact_data.get('Масло в трансмиссии (КПП, ГТ)', 0)),
            to_float(fact_data.get('Антифриз', 0)),
            to_float(fact_data.get('Масло в ведущих мостах, вальце', 0)),
            int(to_float(fact_data.get('Фильтры Масла ДВС', 0))),
            int(to_float(fact_data.get('Фильтры Топливные', 0))),
            int(to_float(fact_data.get('Фильтры Воздушный', 0))),
            int(to_float(fact_data.get('Фильтры Гидравлические', 0))),
            int(to_float(fact_data.get('Фильтры кпп гтр', 0))),
            fact_data.get('comment', "Выполнено через Telegram-бот")
        ]
        worksheet_history.append_row(history_row)

        logging.info(f"ТО ({to_type_text_for_history}) для {gos_nomer} отмечено с фактическим расходом.")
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


# Файл: /google_sheets/sheets_api.py

def get_to_norms(vehicle_type: str, to_type: str) -> dict:
    """
    Возвращает нормативы расхода для указанного вида ТО и ТИПА ТЕХНИКИ.
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return {}
    try:
        worksheet = spreadsheet.worksheet("to_handbook")
        all_records = worksheet.get_all_records()

        norms = {}
        for record in all_records:
            # === ИЗМЕНЕНИЕ: Сравниваем строку с числом ===
            # Приводим значение из ячейки к строке для надежного сравнения
            record_to_type = str(record.get('Моточасы', '')).strip()

            if record.get('Тип техники') == vehicle_type and record_to_type == to_type:
                # Нашли! Собираем все непустые значения.
                for key, value in record.items():
                    if key not in ['Тип техники', 'Моточасы'] and value not in ['', None]:
                        norms[key] = value
                break

        logging.info(f"Получены нормативы для {vehicle_type} (ТО-{to_type}): {norms}")
        return norms
    except Exception as e:
        logging.error(f"Ошибка при получении нормативов для {vehicle_type} (ТО-{to_type}): {e}")
        return {}

def get_vehicle_type_by_gosnomer(gos_nomer: str) -> str | None:
    """Возвращает тип техники по ее госномеру из handbook."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return None
    try:
        worksheet = spreadsheet.worksheet("handbook")
        # E: Госномер, G: Тип
        all_vehicles = worksheet.get("E2:G")
        for row in all_vehicles:
            if len(row) > 0 and row[0] == gos_nomer:
                # Возвращаем тип из 3-го столбца нашего диапазона (G)
                return row[2] if len(row) > 2 else None
        return None
    except Exception as e:
        logging.error(f"Ошибка при поиске типа для госномера {gos_nomer}: {e}")
        return None


# Файл: /google_sheets/sheets_api.py
def create_repair_request(data: dict, driver_fio: str) -> int | None:
    """
    Создает новую заявку на ремонт в листе 'repair_requests'.
    Возвращает ID созданной заявки.
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return None
    try:
        worksheet = spreadsheet.worksheet("repair_requests")
        # Генерируем новый ID
        last_id = len(worksheet.get_all_values())
        new_id = f"REQ-{last_id + 1:03d}"

        request_row = [
            new_id,
            datetime.now().strftime('%d.%m.%Y'),
            data.get('gos_nomer'),
            driver_fio,
            data.get('condition_rating'),
            data.get('condition_text', '').split(' ', 1)[1],  # Убираем эмодзи
            "Создана",  # Статус
            # Остальные поля пустые
            "", "", ""
        ]
        worksheet.append_row(request_row)
        logging.info(f"Создана новая заявка на ремонт: {new_id} для {data.get('gos_nomer')}")
        return new_id
    except Exception as e:
        logging.error(f"Ошибка при создании заявки на ремонт: {e}", exc_info=True)
        return None


def check_long_downtime():
    """
    Анализирует простой техники и обновляет статусы в to_tracker.
    Вызывается ежедневно.
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet:
        logging.error("Контроль простоя: не удалось подключиться к Google Sheets.")
        return

    logging.info("--- Запуск ежедневной проверки длительного простоя ---")
    try:
        # --- 1. Получаем сырые данные о работе ---
        worksheet_raw = spreadsheet.worksheet("raw_data")
        all_raw_records = worksheet_raw.get_all_records()

        # --- 2. Находим дату последней АКТИВНОСТИ для каждой машины ---
        last_activity = {}
        today = datetime.now()

        for record in all_raw_records:
            gos_nomer = record.get('Госномер')
            if not gos_nomer:
                continue

            day_type = record.get('Тип дня')
            # Активностью считаем только дни, когда была работа или ремонт
            if day_type in ['work', 'work_repair', 'repair']:
                try:
                    record_date = datetime.strptime(record['Дата и время записи'].split(' ')[0], '%d.%m.%Y')

                    # Если для этой машины уже есть дата, сравниваем и берем самую свежую
                    if gos_nomer not in last_activity or record_date > last_activity[gos_nomer]:
                        last_activity[gos_nomer] = record_date
                except (ValueError, TypeError):
                    continue

        # --- 3. Проходим по всему парку в to_tracker и обновляем статусы ---
        worksheet_tracker = spreadsheet.worksheet("to_tracker")
        # get_all_records() - умный метод, берет только строки с данными
        tracker_records = worksheet_tracker.get_all_records()

        batch_updates = []
        # enumerate(..., start=2), потому что get_all_records не включает шапку,
        # а нумерация строк в таблице начинается с 1 (данные со 2-й).
        for row_idx, record in enumerate(tracker_records, start=2):
            gos_nomer = record.get('Госномер')
            # Пропускаем пустые строки, которые get_all_records мог случайно захватить
            if not gos_nomer:
                continue

            downtime_status = "ОК"  # Статус по умолчанию

            if gos_nomer in last_activity:
                days_inactive = (today - last_activity[gos_nomer]).days
                if days_inactive >= 14:
                    downtime_status = f"Простой > 14 дней"
                elif days_inactive >= 7:
                    downtime_status = f"Простой > 7 дней"
            else:
                # Если машина есть в трекере, но в raw_data по ней нет ВООБЩЕ записей о работе/ремонте
                downtime_status = "Нет данных об активности"

            # Готовим пакетное обновление для столбца F ("Статус простоя")
            batch_updates.append({'range': f'F{row_idx}', 'values': [[downtime_status]]})

        if batch_updates:
            worksheet_tracker.batch_update(batch_updates)
            logging.info("Статусы простоя в 'to_tracker' успешно обновлены.")
        else:
            logging.info("Не найдено техники для обновления статусов простоя.")

    except Exception as e:
        logging.error(f"Ошибка при проверке длительного простоя: {e}", exc_info=True)


# Файл: /google_sheets/sheets_api.py

def generate_morning_protocol() -> list | None:
    """
    Формирует комплексный утренний отчет ("Протокол совещания")
    по состоянию всего парка техники с учетом сменности.
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet:
        logging.error("Утренний протокол: не удалось подключиться к Google Sheets.")
        return None

    logging.info("--- Запуск формирования утреннего протокола ---")
    try:
        # --- 1. Собираем все необходимые исходные данные ---
        worksheet_handbook = spreadsheet.worksheet("handbook")
        worksheet_raw = spreadsheet.worksheet("raw_data")

        # Получаем полный список техники из справочника {'госномер': 'тип'}
        all_vehicles = {row[0]: row[2] for row in worksheet_handbook.get("E2:G") if row and row[0]}
        if not all_vehicles:
            logging.warning("Справочник техники (handbook E:G) пуст. Отчет не может быть сформирован.")
            return []

        # Получаем данные по машинистам {'телефон': 'ФИО'}
        driver_mapping = {normalize_phone(row[0]): row[1] for row in worksheet_handbook.get("I2:J")}

        # Берем отчеты за последние 4 дня, чтобы надежно покрыть окно в 3 дня
        today = datetime.now()
        date_limit = today - timedelta(days=4)
        all_raw_records = worksheet_raw.get_all_records()

        # --- 2. Анализируем отчеты и определяем последнее состояние для каждой машины ---
        # Структура: { 'госномер': {'date': объект_даты, 'status': "текст", 'details': "текст", 'has_night_shift_yesterday': True/False} }
        last_statuses = {}
        yesterday_str = (today - timedelta(days=1)).strftime('%d.%m.%Y')

        for record in all_raw_records:
            try:
                # Преобразуем дату из строки в объект datetime для сравнений
                record_date_obj = datetime.strptime(record['Дата и время записи'], '%d.%m.%Y %H:%M:%S')

                # Пропускаем слишком старые записи
                if record_date_obj.date() < date_limit.date():
                    continue

                gos_nomer = record.get('Госномер')
                if not gos_nomer: continue

                # Инициализируем запись, если видим машину впервые
                if gos_nomer not in last_statuses:
                    last_statuses[gos_nomer] = {'date': datetime.min, 'has_night_shift_yesterday': False}

                # Определяем, была ли у машины ночная смена именно ВЧЕРА
                shift = 'day' if record_date_obj.hour < 15 else 'night'
                if record_date_obj.strftime('%d.%m.%Y') == yesterday_str and shift == 'night':
                    last_statuses[gos_nomer]['has_night_shift_yesterday'] = True

                # Обновляем последнее состояние, только если текущая запись свежее
                if record_date_obj > last_statuses[gos_nomer]['date']:
                    day_type = record.get('Тип дня')
                    status = ""
                    if day_type in ['work', 'work_repair']:
                        status = "Работает"
                    elif day_type == 'repair':
                        status = "Ремонт"
                    elif day_type == 'downtime':
                        status = "Ожидание"
                    else:
                        continue

                    driver_phone = normalize_phone(record.get('Телефон машиниста'))
                    driver_fio = driver_mapping.get(driver_phone, str(record.get('Телефон машиниста')))
                    hours = to_float(record.get('Часы работы', 0)) + to_float(record.get('Часы ремонта', 0))
                    details = f"{driver_fio}, {hours:g} ч."

                    last_statuses[gos_nomer].update({
                        'date': record_date_obj,
                        'status': status,
                        'details': details
                    })
            except (ValueError, TypeError):
                continue

        # --- 3. Собираем итоговый отчет для КАЖДОЙ машины из парка ---
        final_report = []
        yesterday = today - timedelta(days=1)
        three_days_ago = today - timedelta(days=3)

        for gos_nomer in all_vehicles.keys():
            report_line = {'gos_nomer': gos_nomer, 'status': '', 'details': ''}

            if gos_nomer in last_statuses:
                vehicle_status = last_statuses[gos_nomer]
                # Если последний отчет был вчера
                if vehicle_status['date'].date() == yesterday.date():
                    report_line['status'] = vehicle_status['status']

                    # Формируем "Решение" с учетом сменности
                    if report_line['status'] == "Работает":
                        shifts = 2 if vehicle_status.get('has_night_shift_yesterday') else 1
                        report_line['details'] = f"Работает в {shifts} смен{'у' if shifts == 1 else 'ы'}"
                    else:
                        report_line['details'] = vehicle_status['details']
                # Если отчета за вчера нет, но есть за последние 3 дня
                elif vehicle_status['date'].date() >= three_days_ago.date():
                    report_line['status'] = "Нет отчета"
                    report_line['details'] = f"Последний отчет был {vehicle_status['date'].strftime('%d.%m')}"
                # Если последний отчет был еще раньше
                else:
                    report_line['status'] = "Неопределен"
                    report_line['details'] = "Нет данных более 3 дней"
            else:
                # Если по машине вообще никогда не было отчетов
                report_line['status'] = "Неопределен"
                report_line['details'] = "Нет данных в raw_data"

            final_report.append(report_line)

        # --- 4. Сортируем отчет в нужном порядке ---
        status_order = {"Работает": 1, "Ремонт": 2, "Ожидание": 3, "Нет отчета": 4, "Неопределен": 5}
        final_report.sort(key=lambda x: (status_order.get(x['status'], 99), x['gos_nomer']))

        # --- 5. Записываем в таблицу ---
        worksheet_report = spreadsheet.worksheet("Morning Report")
        worksheet_report.clear()

        rows_to_write = [['№', 'Тема', 'Статус', 'Решение']]
        for i, line in enumerate(final_report, start=1):
            rows_to_write.append([i, line['status'], line['gos_nomer'], line['details']])

        worksheet_report.update('A1', rows_to_write)
        logging.info("Утренний протокол успешно сформирован.")
        return rows_to_write[1:]

    except Exception as e:
        logging.error(f"Ошибка при формировании утреннего протокола: {e}", exc_info=True)
        return None


# Файл: /google_sheets/sheets_api.py

# Убедись, что в начале файла есть этот импорт
from collections import defaultdict
import gspread.utils


# === ПОЛНЫЙ КОД ФУНКЦИИ generate_salary_report ДЛЯ ЗАМЕНЫ ===

def generate_salary_report(month: int, year: int):
    """
    Генерирует или полностью перезаписывает зарплатный табель за указанный месяц
    в формате "Матрица": Строки - дни, Столбцы - машинисты.
    (Финальная, надежная версия с пакетным обновлением ячеек).
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet:
        logging.error(f"Не удалось сгенерировать табель ЗП: нет подключения к Sheets.")
        return "error"

    report_sheet_name = f"ЗАРПЛАТА ({month:02d}.{year})"
    logging.info(f"--- Запуск генерации табеля (матрица): {report_sheet_name} ---")
    try:
        # --- 1. Подготовка листа: создаем или очищаем ---
        try:
            worksheet_salary = spreadsheet.worksheet(report_sheet_name)
            worksheet_salary.clear()
        except gspread.exceptions.WorksheetNotFound:
            worksheet_salary = spreadsheet.add_worksheet(title=report_sheet_name, rows="1000", cols="50")

        # --- 2. Сбор и подготовка всех данных за нужный месяц ---
        worksheet_raw = spreadsheet.worksheet("raw_data")
        all_raw_records = worksheet_raw.get_all_records()

        month_records = []
        for record in all_raw_records:
            try:
                record_date = datetime.strptime(record['Дата и время записи'].split(' ')[0], '%d.%m.%Y')
                if record_date.month == month and record_date.year == year:
                    month_records.append(record)
            except (ValueError, TypeError):
                continue

        if not month_records:
            logging.warning(f"Нет данных в raw_data за {month:02d}.{year} для построения табеля.")
            worksheet_salary.update('A1', [['Нет данных за этот период']])
            # Код архивации (ниже) все равно должен выполниться
        else:
            # Группируем все записи по телефону и дню
            driver_daily_data = defaultdict(lambda: defaultdict(list))
            for record in month_records:
                phone = normalize_phone(record.get('Телефон машиниста'))
                if not phone: continue
                day = datetime.strptime(record['Дата и время записи'].split(' ')[0], '%d.%m.%Y').day
                driver_daily_data[phone][day].append({
                    'gos_nomer': record.get('Госномер'),
                    'work_h': to_float(record.get('Часы работы', 0)),
                    'repair_h': to_float(record.get('Часы ремонта', 0))
                })

            # Получаем справочные данные
            worksheet_handbook = spreadsheet.worksheet("handbook")
            driver_mapping = {normalize_phone(row[0]): row[1] for row in worksheet_handbook.get("I2:J")}
            rates_data = {row[0]: to_float(row[2]) for row in worksheet_handbook.get("A2:C")}
            vehicle_types_map = {row[0]: row[2] for row in worksheet_handbook.get("E2:G")}
            REPAIR_RATE = 250

            # --- 3. Генерация отчета через пакетное обновление ---

            active_drivers_phones = sorted(list(driver_daily_data.keys()))
            active_drivers_fio = [driver_mapping.get(phone, f"+{phone}") for phone in active_drivers_phones]

            # Готовим список всех обновлений, чтобы отправить их одной пачкой
            batch_updates = []

            # --- Формируем шапку ---
            headers = ["Дата"] + active_drivers_fio
            batch_updates.append({
                'range': f'A1:{gspread.utils.rowcol_to_a1(1, len(headers))}',
                'values': [headers]
            })

            # --- Заполняем тело таблицы (даты и часы) ---
            days_in_month = (datetime(year, month + 1, 1) - timedelta(days=1)).day if month != 12 else 31

            for day in range(1, days_in_month + 1):
                row_index = day + 1
                # Добавляем дату в столбец А
                batch_updates.append({
                    'range': f'A{row_index}',
                    'values': [[f"{day:02d}.{month:02d}"]]
                })

                # Пробегаемся по машинистам (столбцам)
                for col_index, phone in enumerate(active_drivers_phones, start=2):
                    day_records = driver_daily_data[phone].get(day, [])
                    total_hours_for_day = sum(r['work_h'] + r['repair_h'] for r in day_records)
                    if total_hours_for_day > 0:
                        batch_updates.append({
                            'range': gspread.utils.rowcol_to_a1(row_index, col_index),
                            'values': [[total_hours_for_day]]
                        })

            # --- Считаем и формируем итоги ---
            row_after_days = 2 + days_in_month

            total_work_hours_row = ["Итого рабочие часы"]
            total_repair_hours_row = ["Итого ремонт/простой"]
            final_salary_row = ["Итого З/П"]

            for phone in active_drivers_phones:
                total_work_h, total_repair_h, salary = 0, 0, 0
                for day, records in driver_daily_data[phone].items():
                    for record in records:
                        work_h, repair_h = record['work_h'], record['repair_h']
                        total_work_h += work_h
                        total_repair_h += repair_h
                        salary += repair_h * REPAIR_RATE
                        gos_nomer = record['gos_nomer']
                        if gos_nomer and work_h > 0:
                            vehicle_type = vehicle_types_map.get(gos_nomer)
                            rate = rates_data.get(vehicle_type, 0) if vehicle_type else 0
                            salary += work_h * rate

                total_work_hours_row.append(total_work_h if total_work_h > 0 else "")
                total_repair_hours_row.append(total_repair_h if total_repair_h > 0 else "")
                final_salary_row.append(f"{salary:,.2f} ₽".replace(',', ' '))

            # Добавляем итоги в список обновлений
            batch_updates.append({'range': f'A{row_after_days}', 'values': [total_work_hours_row]})
            batch_updates.append({'range': f'A{row_after_days + 1}', 'values': [total_repair_hours_row]})
            batch_updates.append({'range': f'A{row_after_days + 2}', 'values': [final_salary_row]})

            # --- Отправляем все изменения одной командой ---
            if batch_updates:
                worksheet_salary.batch_update(batch_updates, value_input_option='USER_ENTERED')

        # --- 4. АРХИВАЦИЯ (выполняется всегда) ---
        logging.info("Проверка и удаление старых зарплатных листов...")
        three_months_ago = (datetime.now().replace(day=1) - timedelta(days=90)).replace(day=1)
        all_worksheets = spreadsheet.worksheets()
        for worksheet in all_worksheets:
            if worksheet.title.startswith("ЗАРПЛАТА (") and worksheet.title != report_sheet_name:
                try:
                    date_str = worksheet.title.split('(')[1].split(')')[0]
                    sheet_date = datetime.strptime(f"01.{date_str}", '%d.%m.%Y')
                    if sheet_date.date() < three_months_ago.date():
                        spreadsheet.del_worksheet(worksheet)
                        logging.info(f"Удален старый лист: {worksheet.title}")
                except (ValueError, IndexError):
                    continue

        logging.info(f"Зарплатный табель '{report_sheet_name}' успешно сгенерирован/обновлен.")
        return "success"

    except Exception as e:
        logging.error(f"Ошибка при генерации зарплатного табеля: {e}", exc_info=True)
        return "error"


# Файл: /google_sheets/sheets_api.py
from collections import defaultdict
import gspread.utils


# === ПОЛНЫЙ КОД ФУНКЦИИ generate_tech_timesheet ДЛЯ ЗАМЕНЫ ===

def generate_tech_timesheet(month: int, year: int):
    """
    Генерирует табель учета техники (день/ночь) с объединенными итогами.
    (Оптимизированная версия с пакетными запросами).
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet:
        logging.error(f"Не удалось сгенерировать табель техники: нет подключения к Sheets.")
        return "error"

    report_sheet_name = f"Табель ({month:02d}.{year})"
    logging.info(f"--- Запуск генерации табеля техники: {report_sheet_name} ---")
    try:
        # --- 1. Подготовка листа ---
        try:
            worksheet = spreadsheet.worksheet(report_sheet_name)
            worksheet.clear()
        except gspread.exceptions.WorksheetNotFound:
            worksheet = spreadsheet.add_worksheet(title=report_sheet_name, rows="100", cols="100")

        # --- 2. Сбор и подготовка данных ---
        worksheet_handbook = spreadsheet.worksheet("handbook")
        worksheet_raw = spreadsheet.worksheet("raw_data")

        all_vehicles_by_type = defaultdict(list)
        all_vehicles_raw = worksheet_handbook.get("E2:G")
        for row in all_vehicles_raw:
            if row and row[0] and len(row) > 2 and row[2]:
                all_vehicles_by_type[row[2]].append(row[0])

        month_records = [
            r for r in worksheet_raw.get_all_records()
            if r.get('Дата и время записи') and
               datetime.strptime(r['Дата и время записи'].split(' ')[0], '%d.%m.%Y').month == month and
               datetime.strptime(r['Дата и время записи'].split(' ')[0], '%d.%m.%Y').year == year
        ]

        if not month_records:
            worksheet.update('A1', [['Нет данных за этот период']])
            logging.warning(f"Нет данных для табеля техники за {month:02d}.{year}.")
            return "no_data"

        # --- 3. Рисуем сложную шапку ---
        headers1, headers2, headers3 = [""], [""], ["Дата"]
        sorted_types = sorted(all_vehicles_by_type.keys())
        all_sorted_vehicles = []
        col_cursor = 2
        header_merge_requests = []
        sheet_id = worksheet.id

        for v_type in sorted_types:
            vehicles_in_type = sorted(all_vehicles_by_type[v_type])
            if not vehicles_in_type: continue

            all_sorted_vehicles.extend(vehicles_in_type)

            headers1.append(v_type)
            headers1.extend([""] * (len(vehicles_in_type) * 2 - 1))

            if len(vehicles_in_type) > 1:
                header_merge_requests.append({
                    "mergeCells": {
                        "range": {"sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": 1,
                                  "startColumnIndex": col_cursor - 1,
                                  "endColumnIndex": col_cursor + len(vehicles_in_type) * 2 - 1},
                        "mergeType": "MERGE_COLUMNS"
                    }
                })

            for gos_nomer in vehicles_in_type:
                headers2.append(gos_nomer)
                headers2.append("")
                header_merge_requests.append({
                    "mergeCells": {
                        "range": {"sheetId": sheet_id, "startRowIndex": 1, "endRowIndex": 2,
                                  "startColumnIndex": col_cursor - 1, "endColumnIndex": col_cursor + 1},
                        "mergeType": "MERGE_COLUMNS"
                    }
                })
                headers3.extend(["день", "ночь"])
                col_cursor += 2

        worksheet.update('A1', [headers1, headers2, headers3])
        if header_merge_requests:
            spreadsheet.batch_update({'requests': header_merge_requests})

        # --- 4. Заполняем тело таблицы ---
        days_in_month = (datetime(year, month + 1, 1) - timedelta(days=1)).day if month != 12 else 31
        body_batch_updates = []
        for day in range(1, days_in_month + 1):
            body_batch_updates.append({'range': f'A{day + 3}', 'values': [[f"{day:02d}.{month:02d}.{year}"]]})
        for record in month_records:
            day = datetime.strptime(record['Дата и время записи'].split(' ')[0], '%d.%m.%Y').day
            gos_nomer = record.get('Госномер')
            shift = 'day' if datetime.strptime(record['Дата и время записи'],
                                               '%d.%m.%Y %H:%M:%S').hour < 15 else 'night'
            hours = to_float(record.get('Часы работы', 0)) + to_float(record.get('Часы ремонта', 0))
            if gos_nomer in all_sorted_vehicles and hours > 0:
                col_offset = all_sorted_vehicles.index(gos_nomer) * 2
                col_num = 2 + col_offset + (0 if shift == 'day' else 1)
                body_batch_updates.append({'range': gspread.utils.rowcol_to_a1(day + 3, col_num), 'values': [[hours]]})
        if body_batch_updates:
            worksheet.batch_update(body_batch_updates, value_input_option='USER_ENTERED')

        # --- 5. Добавляем итоги с пакетным обновлением ---
        row_after_days = 4 + days_in_month
        worksheet.update(f'A{row_after_days}', [["сумма"], ["сумма в рублях"]], value_input_option='USER_ENTERED')

        rates_data = {row[0]: to_float(row[2]) for row in worksheet_handbook.get("A2:C")}
        vehicle_types_map = {row[0]: row[2] for row in worksheet_handbook.get("E2:G")}

        footer_batch_updates = []
        footer_merge_requests = []
        col_cursor = 2
        for gos_nomer in all_sorted_vehicles:
            footer_merge_requests.append({
                "mergeCells": {
                    "range": {"sheetId": sheet_id, "startRowIndex": row_after_days - 1, "endRowIndex": row_after_days,
                              "startColumnIndex": col_cursor - 1, "endColumnIndex": col_cursor + 1},
                    "mergeType": "MERGE_ALL"
                }
            })
            footer_merge_requests.append({
                "mergeCells": {
                    "range": {"sheetId": sheet_id, "startRowIndex": row_after_days, "endRowIndex": row_after_days + 1,
                              "startColumnIndex": col_cursor - 1, "endColumnIndex": col_cursor + 1},
                    "mergeType": "MERGE_ALL"
                }
            })

            day_col_letter = gspread.utils.rowcol_to_a1(1, col_cursor).rstrip('1')
            night_col_letter = gspread.utils.rowcol_to_a1(1, col_cursor + 1).rstrip('1')

            sum_hours_formula = f"=SUM({day_col_letter}4:{day_col_letter}{row_after_days - 1}) + SUM({night_col_letter}4:{night_col_letter}{row_after_days - 1})"
            footer_batch_updates.append(
                {'range': gspread.utils.rowcol_to_a1(row_after_days, col_cursor), 'values': [[sum_hours_formula]]})

            vehicle_type = vehicle_types_map.get(gos_nomer)
            rate = rates_data.get(vehicle_type, 0) if vehicle_type else 0
            sum_money_formula = f"={gspread.utils.rowcol_to_a1(row_after_days, col_cursor)} * {rate}"
            footer_batch_updates.append(
                {'range': gspread.utils.rowcol_to_a1(row_after_days + 1, col_cursor), 'values': [[sum_money_formula]]})

            col_cursor += 2

        if footer_merge_requests:
            spreadsheet.batch_update({'requests': footer_merge_requests})
        if footer_batch_updates:
            worksheet.batch_update(footer_batch_updates, value_input_option='USER_ENTERED')

        logging.info(f"Табель техники '{report_sheet_name}' (день/ночь) успешно сгенерирован.")
        return "success"
    except Exception as e:
        logging.error(f"Ошибка при генерации табеля техники: {e}", exc_info=True)
        return "error"


# Файл: /google_sheets/sheets_api.py

# === БЛОК 7: Функции для контроля простоя машинистов ===

# Файл: /google_sheets/sheets_api.py

# === ПОЛНОСТЬЮ ЗАМЕНИТЕ ЭТУ ФУНКЦИЮ ===
def check_driver_inactivity() -> list[dict]:
    """
    Анализирует активность машинистов и обновляет их статусы в handbook.
    (Исправленная версия с get_all_values).
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet:
        logging.error("Контроль простоя машинистов: нет подключения.")
        return []

    logging.info("--- Запуск ежедневной проверки простоя машинистов ---")
    try:
        worksheet_handbook = spreadsheet.worksheet("handbook")
        worksheet_raw = spreadsheet.worksheet("raw_data")

        # === ИЗМЕНЕНИЕ: Используем get_all_values() ===
        # Получаем все данные как простой список списков
        handbook_data = worksheet_handbook.get_all_values()

        # Преобразуем его в список словарей вручную, беря только нужные столбцы
        # I (индекс 8) - Телефон, J (индекс 9) - ФИО
        all_drivers = []
        for i, row in enumerate(handbook_data):
            if i == 0: continue  # Пропускаем шапку
            if len(row) > 9 and row[8]:  # Если есть телефон в колонке I
                all_drivers.append({
                    'row_num': i + 1,
                    'phone': row[8],
                    'name': row[9] if len(row) > 9 else ''
                })

        all_raw_records = worksheet_raw.get_all_records()

        # 1. Находим дату последнего отчета (этот блок без изменений)
        last_report_dates = {}
        for record in all_raw_records:
            phone_raw = record.get('Телефон машиниста')
            if not phone_raw: continue
            phone = normalize_phone(phone_raw)
            try:
                record_date = datetime.strptime(record['Дата и время записи'].split(' ')[0], '%d.%m.%Y')
                if phone not in last_report_dates or record_date > last_report_dates[phone]:
                    last_report_dates[phone] = record_date
            except (ValueError, TypeError):
                continue

        # 2. Обновляем статусы и собираем список для уведомлений
        today = datetime.now()
        batch_updates = []
        problem_drivers = []

        for driver in all_drivers:
            phone_normalized = normalize_phone(driver['phone'])
            status = "Активен"
            days_inactive = -1

            if phone_normalized in last_report_dates:
                days_inactive = (today - last_report_dates[phone_normalized]).days
                if days_inactive >= 14:
                    status = "Риск ухода (Красная зона)"
                elif days_inactive >= 7:
                    status = "В простое (Желтая зона)"
            else:
                status = "Нет данных об активности"

            # Готовим обновление для столбца K (11-й столбец)
            batch_updates.append({
                'range': f"K{driver['row_num']}",
                'values': [[status]]
            })

            if status != "Активен":
                problem_drivers.append({
                    'phone': driver['phone'],
                    'name': driver['name'],
                    'status': status,
                    'days': days_inactive if days_inactive != -1 else 'N/A'
                })

        if batch_updates:
            worksheet_handbook.batch_update(batch_updates)
            logging.info("Статусы занятости машинистов в handbook обновлены.")

        return problem_drivers

    except Exception as e:
        logging.error(f"Ошибка при проверке простоя машинистов: {e}", exc_info=True)
        return []


def update_driver_availability(phone: str, is_ready: bool):
    """Обновляет статус машиниста в handbook после его ответа."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return
    try:
        worksheet = spreadsheet.worksheet("handbook")
        phone_normalized = normalize_phone(phone)

        # Находим строку по номеру телефона
        cell = worksheet.find(phone, in_column=9)  # Ищем в колонке I
        if not cell:
            # Альтернативный поиск, если в таблице номер без +
            all_phones = worksheet.get('I2:I')
            for i, p_row in enumerate(all_phones, start=2):
                if p_row and normalize_phone(p_row[0]) == phone_normalized:
                    cell = worksheet.cell(i, 9)
                    break

        if cell:
            new_status = "Готов к работе" if is_ready else "Не готов (личные причины)"
            worksheet.update_cell(cell.row, 11, new_status)  # Обновляем статус в колонке K
            logging.info(f"Обновлен статус доступности для {phone} на '{new_status}'")

    except Exception as e:
        logging.error(f"Ошибка при обновлении доступности машиниста {phone}: {e}")