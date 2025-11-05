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
TRIP_PAYMENT_RATE = 700  # Новая ставка командировочных
KM_RATE = 5.5
sh = None


# === ЗАМЕНИТЬ ФУНКЦИЮ get_spreadsheet НА ЭТУ ВЕРСИЮ С КЕШИРОВАНИЕМ ===
def get_spreadsheet():
    """Функция-менеджер подключения. Возвращает существующее или устанавливает новое."""
    global sh
    if sh is not None:
        # Если подключение уже есть, просто возвращаем его
        return sh
    try:
        logging.info("Устанавливаем новое подключение к Google Sheets (первый запуск или сброс)...")
        gc = gspread.service_account(filename=CREDENTIALS_FILE)
        sh = gc.open(SPREADSHEET_NAME)
        logging.info("Успешно подключился к Google Sheets.")
        return sh
    except Exception as e:
        logging.critical(f"Критическая ошибка подключения к Google Sheets: {e}", exc_info=True)
        # Важно сбросить sh, чтобы при следующем вызове была попытка переподключения
        sh = None
        return None

# Файл: /google_sheets/sheets_api.py

# ... (после функции get_spreadsheet)

# === ДОБАВИТЬ НОВУЮ ФУНКЦИЮ ===
def refresh_spreadsheet_connection():
    """
    Принудительно сбрасывает текущее подключение к Google Sheets.
    Следующий вызов get_spreadsheet() установит новое соединение.
    """
    global sh
    logging.info("Принудительное обновление соединения с Google Sheets...")
    sh = None
    # Вызываем get_spreadsheet, чтобы сразу же установить новое соединение
    return get_spreadsheet()


# Файл: /google_sheets/sheets_api.py

# === ЗАМЕНИТЬ СТАРУЮ ФУНКЦИЮ to_float НА ЭТУ ===
def to_float(value) -> float:
    """
    Надежно преобразует любое значение из Google Sheets в float.
    Справляется с пробелами, запятыми-разделителями и десятичными точками/запятыми.
    """
    if value is None:
        return 0.0

    str_value = str(value).strip()

    # Сначала удаляем все пробелы и символы валют, которые могут мешать
    # Затем удаляем запятые, которые используются как разделители тысяч (e.g., "1,000,000")
    # Это безопасно, так как мы еще не обрабатывали десятичный разделитель.
    cleaned_value = str_value.replace(' ', '').replace('\xa0', '').replace('₽', '').replace(',', '')

    # В cleaned_value теперь может быть точка как десятичный разделитель (американский формат)
    # или вообще без разделителя. `float()` это обработает.
    # Если бы у вас был европейский формат (123,45), то .replace(',', '.') был бы нужен после удаления тысяч.
    # Но так как запятая-тысячная уже удалена, эта строка становится простой.

    try:
        return float(cleaned_value)
    except (ValueError, TypeError):
        # Если после всех чисток все равно ошибка, возвращаем 0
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
# ЗАМЕНИТЕ ВСЮ ФУНКЦИЮ add_raw_data_row НА ЭТОТ КОД

def add_raw_data_row(user_phone: str, report_data: dict, report_date_obj: datetime | None = None,
                     shift: str | None = None) -> bool:
    """
    Добавляет или ОБНОВЛЯЕТ строку в raw_data.
    Если запись за этот день, на этой технике и в эту смену уже существует,
    старая запись удаляется, а новая добавляется.
    Использует ИСПРАВЛЕННУЮ логику поиска активного контракта.
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet:
        logging.warning("Не могу добавить/обновить запись, нет подключения.")
        return False
    try:
        worksheet_raw = spreadsheet.worksheet("raw_data")

        # --- БЛОК ПОИСКА И УДАЛЕНИЯ ДУБЛИКАТА (остается без изменений) ---
        all_records = worksheet_raw.get_all_records()
        row_to_delete = -1

        if report_date_obj is None: report_date_obj = datetime.now()
        report_date_str = report_date_obj.strftime('%d.%m.%Y')
        gos_nomer_to_check = report_data.get('gos_nomer')

        for i in range(len(all_records) - 1, -1, -1):
            record = all_records[i]
            try:
                record_date = datetime.strptime(record.get('Дата и время записи').split(' ')[0], '%d.%m.%Y')
                record_phone = normalize_phone(record.get('Телефон машиниста'))
                record_gos_nomer = record.get('Госномер')
                record_hour = datetime.strptime(record.get('Дата и время записи'), '%d.%m.%Y %H:%M:%S').hour
                record_shift = 'day' if record_hour < 15 else 'night'

                if (record_phone == normalize_phone(user_phone) and
                        record_date.strftime('%d.%m.%Y') == report_date_str and
                        record_gos_nomer == gos_nomer_to_check and
                        record_shift == shift):
                    row_to_delete = i + 2
                    logging.info(f"Найден дубликат отчета в строке {row_to_delete}. Он будет перезаписан.")
                    break
            except (ValueError, TypeError):
                continue

        if row_to_delete != -1:
            worksheet_raw.delete_rows(row_to_delete)
        # --- КОНЕЦ БЛОКА ---


        # === КЛЮЧЕВОЕ ИСПРАВЛЕНИЕ ЛОГИКИ ПОИСКА КОНТРАГЕНТА ===
        worksheet_contragents = spreadsheet.worksheet("contragents_details")
        all_contracts = worksheet_contragents.get_all_records()
        
        # Определяем время для отчета
        shift_hour = 10 if shift == 'day' else 20
        final_datetime = report_date_obj.replace(hour=shift_hour, minute=0, second=0, microsecond=0)
        report_timestamp_str = final_datetime.strftime('%d.%m.%Y %H:%M:%S')
        work_hours = to_float(report_data.get('work_hours', 0))

        # Устанавливаем значения по умолчанию
        contragent_name = "Нет контрагента"
        realization_sum = 0

        if gos_nomer_to_check:
            # Проходим по ВСЕМ контрактам без 'break'. 
            # Последний найденный активный контракт будет итоговым.
            # Это решает проблему, если в таблице есть дубли или старые записи неверно помечены.
            for contract in all_contracts:
                if contract.get('Госномер') == gos_nomer_to_check:
                    try:
                        # Преобразуем даты, делая сравнение более надежным
                        start_date = datetime.strptime(contract.get('Дата начала'), '%d.%m.%Y')
                        end_date_str = contract.get('Дата завершения')
                        
                        # Если дата завершения есть, берем ее. Если нет - считаем контракт "бесконечным".
                        end_date = datetime.strptime(end_date_str, '%d.%m.%Y') if end_date_str else datetime.max

                        # САМАЯ ВАЖНАЯ ПРОВЕРКА:
                        # 1. Статус должен быть "В работе".
                        # 2. Дата отчета должна быть НЕ РАНЬШЕ даты начала.
                        # 3. Дата отчета должна быть СТРОГО МЕНЬШЕ даты завершения.
                        #    Используем .date() для корректного сравнения дней без учета времени.
                        if (contract.get('Статус') == 'В работе' and
                                start_date.date() <= report_date_obj.date() < end_date.date()):
                            
                            # Если нашли активный контракт, обновляем данные.
                            # Если позже найдется еще один (например, более новый), он перезапишет эти.
                            contragent_name = contract.get('Контрагент')
                            rate = to_float(contract.get('Ставка часа'))
                            realization_sum = work_hours * rate
                            
                    except (ValueError, TypeError):
                        # Просто пропускаем строки с некорректным форматом дат
                        continue
        # === КОНЕЦ ИСПРАВЛЕННОЙ ЛОГИКИ ===

        # --- Логика добавления строки (остается без изменений) ---
        row_to_insert = [
            report_timestamp_str, user_phone, report_data.get('day_type', ''),
            gos_nomer_to_check, to_float(report_data.get('repair_hours', 0)),
            work_hours, to_float(report_data.get('fuel', 0)),
            report_data.get('status', ''), contragent_name, realization_sum,
            report_data.get('condition_rating', ''), to_float(report_data.get('mileage', 0))
        ]

        worksheet_raw.append_row(row_to_insert, value_input_option='USER_ENTERED')
        logging.info(f"Данные для {user_phone} успешно записаны в raw_data. Контрагент: {contragent_name}, Сумма: {realization_sum}")
        return True

    except Exception as e:
        logging.error(f"Произошла ошибка при записи в лист 'raw_data': {e}", exc_info=True)
        return False

def get_driver_monthly_summary(user_phone: str) -> dict | None:
    """
    Считает итоговую сводку для машиниста. Зарплату считает из raw_data.
    Командировочные = (суточные за каждый день) + (дорожные за пробег).
    Выплаты по-прежнему берет из 'commandirovochnye'.
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return None
    try:
        # --- Блок 1: Расчет ЗП и сбор данных для командировочных ---
        worksheet_raw = spreadsheet.worksheet("raw_data")
        all_raw_records = worksheet_raw.get_all_records()
        current_month, current_year = datetime.now().month, datetime.now().year
        phone_to_find_normalized = normalize_phone(user_phone)

        driver_records_current_month = []
        for record in all_raw_records:
            try:
                record_date = datetime.strptime(record['Дата и время записи'].split(' ')[0], '%d.%m.%Y')
                phone_from_sheet_normalized = normalize_phone(record.get('Телефон машиниста', ''))
                if (phone_from_sheet_normalized == phone_to_find_normalized and
                        record_date.month == current_month and record_date.year == current_year):
                    driver_records_current_month.append(record)
            except (ValueError, TypeError):
                continue

        # Расчет ЗП (без изменений)
        worksheet_handbook = spreadsheet.worksheet("handbook")
        rates_data = {row[0]: to_float(row[2]) for row in worksheet_handbook.get("A2:C") if len(row) > 2 and row[0]}
        vehicle_types_map = {row[0]: row[2] for row in worksheet_handbook.get("E2:G") if len(row) > 2 and row[0]}
        total_work_hours, earned_rub = 0, 0
        REPAIR_RATE = 250
        for record in driver_records_current_month:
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

        # --- Блок 2: Расчет КОМАНДИРОВОЧНЫХ (НОВАЯ ЛОГИКА С ДОРОЖНЫМИ) ---

        # Находим уникальные дни, за которые положены суточные
        trip_days = set()
        for record in driver_records_current_month:
            day_type = record.get('Тип дня')
            status = record.get('Статус')
            if day_type in ['work', 'work_repair', 'repair'] or status == 'ПО':
                trip_days.add(record['Дата и время записи'].split(' ')[0])

        # Считаем сумму суточных
        accrued_base_trip = len(trip_days) * TRIP_PAYMENT_RATE

        # Считаем сумму дорожных за весь пробег в месяце
        # ВАЖНО: Убедитесь, что столбец в таблице называется именно "Пробег (км)"
        total_mileage = sum(to_float(rec.get('Пробег (км)', 0)) for rec in driver_records_current_month)
        accrued_mileage_payment = total_mileage * KM_RATE

        # Итого начислено
        total_accrued_trip = accrued_base_trip + accrued_mileage_payment

        # --- Блок 3: Расчет ВЫПЛАТ (без изменений) ---
        worksheet_trips = spreadsheet.worksheet("commandirovochnye")
        all_trip_records = worksheet_trips.get_all_records()
        total_paid_trip = 0
        for record in all_trip_records:
            try:
                phone_from_sheet = normalize_phone(record.get('Телефон машиниста'))
                period_str = record.get('Период отчета', '')
                if ' - ' not in period_str: continue
                period_end_date = datetime.strptime(period_str.split(' - ')[1], '%d.%m.%Y')

                if (phone_from_sheet == phone_to_find_normalized and
                        period_end_date.month == current_month and
                        period_end_date.year == current_year and
                        record.get('Статус') == 'Оплачен'):
                    total_paid_trip += to_float(record.get('Сумма к выплате (руб)'))
            except (ValueError, TypeError, AttributeError, IndexError):
                continue

        balance_trip = total_accrued_trip - total_paid_trip

        return {
            "worked_hours": round(total_work_hours, 2),
            "earned_rub": int(earned_rub),
            "trip_total_accrued": int(total_accrued_trip),
            "trip_total_paid": int(total_paid_trip),
            "trip_balance": int(balance_trip),
            "mileage": int(accrued_mileage_payment),
            "accrued_base_trip": int(accrued_base_trip)
        }
    except Exception as e:
        logging.error(f"Критическая ошибка при получении сводки для {user_phone}: {e}", exc_info=True)
        return None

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


def mark_to_as_done(gos_nomer: str, to_type: str, user_full_name: str, fact_data: dict) -> bool:
    """
    Отмечает ТО как выполненное.
    СБРАСЫВАЕТ наработку до 0 только после ТО-2000, начиная новый цикл.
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

        # --- НОВАЯ ЛОГИКА С ЦИКЛОМ И СБРОСОМ ---

        # Если было выполнено ТО-2000
        if str(to_type) == "2000":
            # 1. Сбрасываем текущую наработку в 0
            worksheet_tracker.update_cell(cell.row, 2, 0)  # B: Текущая наработка
            # 2. Устанавливаем следующее ТО на 250
            worksheet_tracker.update_cell(cell.row, 3, 250)  # C: Следующее ТО
            logging.info(f"Для {gos_nomer} выполнен цикл ТО-2000. Наработка сброшена, следующее ТО установлено на 250.")

        # Если было выполнено любое другое ТО
        else:
            # Карта следующих ТО
            next_to_map = {
                "250": 500, "500": 750, "750": 1000, "1000": 1250,
                "1250": 1500, "1500": 1750, "1750": 2000
            }
            next_to_target_value = next_to_map.get(str(to_type), 250)  # По умолчанию 250, если что-то пойдет не так

            # Обновляем ТОЛЬКО ячейку 'Следующее ТО' (колонка C)
            worksheet_tracker.update_cell(cell.row, 3, next_to_target_value)
            logging.info(f"Для {gos_nomer} отмечено ТО-{to_type}. Следующее ТО установлено на {next_to_target_value}.")

        # --- Часть 2: Запись в to_history (остается без изменений) ---
        worksheet_history = spreadsheet.worksheet("to_history")

        to_type_text_for_history = f"ТО-{to_type} ч"

        history_row = [
            datetime.now().strftime('%d.%m.%Y'),
            gos_nomer,
            to_type_text_for_history,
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

        logging.info(f"ТО ({to_type_text_for_history}) для {gos_nomer} отмечено и записано в историю.")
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

# Файл: /google_sheets/sheets_api.py

def add_contragent_object(data: dict) -> str:
    """
    Добавляет новую запись о контрагенте/объекте/машине в 'contragents_details'.
    Если объект уже существует, копирует из него адрес.
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return "error"
    try:
        worksheet = spreadsheet.worksheet("contragents_details")
        all_records = worksheet.get_all_records()

        # Проверяем на дубликат "машина + объект"
        for record in all_records:
            if record.get('Госномер') == data.get('gos_nomer') and \
               record.get('Объект') == data.get('object_name') and \
               record.get('Статус') == 'В работе':
                logging.warning(
                    f"Попытка дублирования: {data.get('gos_nomer')} уже на объекте {data.get('object_name')}")
                return "duplicate"

        # Ищем существующую запись для этого объекта, чтобы скопировать адрес
        address_to_use = data.get('address') # По умолчанию используем адрес из FSM (для новых договоров)
        for record in all_records:
            if record.get('Контрагент') == data.get('contragent_name') and \
               record.get('Объект') == data.get('object_name'):
                # Нашли! Берем адрес из этой записи.
                address_from_sheet = record.get('Адрес')
                if address_from_sheet:
                    address_to_use = address_from_sheet
                    logging.info(f"Найден существующий объект. Адрес '{address_to_use}' будет скопирован.")
                    break # Нам достаточно первой найденной записи

        # Генерируем новый ID
        new_id = f"OBJ-{len(all_records) + 2:03d}"

        # Собираем строку для записи
        row_to_insert = [
            new_id,
            data.get('contragent_name'),
            data.get('object_name'),
            data.get('gos_nomer'),
            to_float(data.get('rate')),
            to_float(data.get('relocation_cost')),
            address_to_use, # <-- Используем найденный или исходный адрес
            data.get('shift_type'),
            data.get('start_date'),
            "",  # Дата завершения (пусто)
            "В работе"  # Статус
        ]
        worksheet.append_row(row_to_insert, value_input_option='USER_ENTERED')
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

def close_object(row_num: int, close_date: datetime) -> bool:
    """Изменяет статус объекта на 'Завершен' и ставит дату завершения."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return False
    try:
        worksheet = spreadsheet.worksheet("contragents_details")
        # J: Дата завершения (столбец 10), K: Статус (столбец 11)
        worksheet.batch_update([
            {'range': f'J{row_num}', 'values': [[close_date.strftime('%d.%m.%Y')]]},
            {'range': f'K{row_num}', 'values': [['Завершен']]}
        ])
        logging.info(f"Объект в строке {row_num} закрыт с датой {close_date.strftime('%d.%m.%Y')}.")
        return True
    except Exception as e:
        logging.error(f"Ошибка при закрытии объекта в строке {row_num}: {e}", exc_info=True)
        return False

def get_contragent_summary(contragent_name: str) -> dict | None:
    """Получает финансовую сводку по контрагенту из 'contragents_debts'."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet:
        logging.error(f"Сводка для '{contragent_name}': нет подключения к Sheets.")
        return None

    logging.info(f"Начинаю поиск сводки для контрагента: '{contragent_name}'")
    try:
        worksheet = spreadsheet.worksheet("contragents_debts")

        # Ищем ячейку с именем контрагента
        cell = worksheet.find(contragent_name, in_column=1)
        if not cell:
            logging.warning(f"Контрагент '{contragent_name}' не найден в листе contragents_debts.")
            return {"total_realization": 0.0, "total_payment": 0.0, "debt": 0.0}

        logging.info(f"Контрагент '{contragent_name}' найден в строке {cell.row}.")

        # --- КЛЮЧЕВОЕ ИЗМЕНЕНИЕ ---
        # Запрашиваем всю строку, получая СЫРЫЕ, НЕФОРМАТИРОВАННЫЕ числовые значения.
        # Это самый надежный способ избежать проблем с форматами "1,234,567.89".
        row_range = f'B{cell.row}:D{cell.row}'
        values = worksheet.get(row_range, value_render_option='UNFORMATTED_VALUE')

        # 'values' будет в формате [[val_B, val_C, val_D]].
        # Если строка пустая, gspread может вернуть [[], [], []] или что-то подобное.
        row_values = values[0] if values else []
        logging.info(f"Получены сырые значения для строки {cell.row}: {row_values}")

        # Безопасно извлекаем и преобразуем значения
        realization = to_float(row_values[0] if len(row_values) > 0 else 0)
        payment = to_float(row_values[1] if len(row_values) > 1 else 0)
        debt = to_float(row_values[2] if len(row_values) > 2 else 0)

        result = {
            'total_realization': realization,
            'total_payment': payment,
            'debt': debt
        }

        logging.info(f"Сводка для '{contragent_name}' успешно сформирована: {result}")
        return result

    except Exception as e:
        logging.error(f"Критическая ошибка при получении сводки для '{contragent_name}': {e}", exc_info=True)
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


# Файл: /google_sheets/sheets_api.py

def add_payment(row_num: int, amount: float) -> bool:
    """Добавляет (прибавляет) сумму оплаты к существующей в 'contragents_debts'."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return False
    try:
        worksheet = spreadsheet.worksheet("contragents_debts")
        current_payment = to_float(worksheet.cell(row_num, 3).value)
        new_payment = current_payment + amount

        # --- ВОТ КЛЮЧЕВОЕ ИСПРАВЛЕНИЕ ---
        # Мы используем метод .update() с опцией USER_ENTERED.
        # 'C' - это третий столбец (Оплата)
        worksheet.update(f'C{row_num}', [[new_payment]], value_input_option='USER_ENTERED')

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
            hours = to_float(record.get('Часы работы', 0))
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



# === КОД НОВОЙ ФУНКЦИИ generate_tech_condition_timesheet ===

def generate_tech_condition_timesheet(month: int, year: int):
    """
    Генерирует табель учета состояния техники (день/ночь).
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet:
        logging.error("Не удалось сгенерировать табель состояния: нет подключения к Sheets.")
        return "error"

    # ИЗМЕНЕНИЕ 1: Новое имя для отчета, чтобы не путать со старым.
    report_sheet_name = f"Состояние техники ({month:02d}.{year})"
    logging.info(f"--- Запуск генерации табеля состояния техники: {report_sheet_name} ---")
    try:
        # --- 1. Подготовка листа (без изменений) ---
        try:
            worksheet = spreadsheet.worksheet(report_sheet_name)
            worksheet.clear()
        except gspread.exceptions.WorksheetNotFound:
            worksheet = spreadsheet.add_worksheet(title=report_sheet_name, rows="100", cols="100")

        # --- 2. Сбор и подготовка данных (без изменений) ---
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
            logging.warning(f"Нет данных для табеля состояния за {month:02d}.{year}.")
            return "no_data"

        # --- 3. Рисуем сложную шапку (без изменений) ---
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

            # ИЗМЕНЕНИЕ 2: Получаем "Оценку состояния" вместо "Часов работы"
            condition = record.get('Оценка состояния')  # Просто берем значение из столбца

            # Вставляем значение, если оно есть (не пустое)
            if gos_nomer in all_sorted_vehicles and condition:
                col_offset = all_sorted_vehicles.index(gos_nomer) * 2
                col_num = 2 + col_offset + (0 if shift == 'day' else 1)
                body_batch_updates.append(
                    {'range': gspread.utils.rowcol_to_a1(day + 3, col_num), 'values': [[condition]]})

        if body_batch_updates:
            worksheet.batch_update(body_batch_updates, value_input_option='USER_ENTERED')

        # --- 5. ИЗМЕНЕНИЕ 3: Блок с итогами (сумма, сумма в рублях) полностью удален ---
        # Больше не нужно считать часы и деньги.

        logging.info(f"Табель состояния техники '{report_sheet_name}' успешно сгенерирован.")
        return "success"
    except Exception as e:
        logging.error(f"Ошибка при генерации табеля состояния техники: {e}", exc_info=True)
        return "error"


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


# Файл: /google_sheets/sheets_api.py
import gspread


def find_raw_data_entry(gos_nomer: str, report_date: datetime) -> dict | None:
    """Находит одну или несколько записей в raw_data по госномеру и дате."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return None
    try:
        worksheet = spreadsheet.worksheet("raw_data")
        all_records = worksheet.get_all_records()

        found_entries = []
        report_date_str = report_date.strftime('%d.%m.%Y')

        for i, record in enumerate(all_records, start=2):  # start=2, чтобы знать номер строки
            record_date_from_sheet = record.get('Дата и время записи', '').split(' ')[0]
            if record.get('Госномер') == gos_nomer and record_date_from_sheet == report_date_str:
                record['row_num'] = i  # Добавляем номер строки, он нам понадобится
                found_entries.append(record)

        return found_entries if found_entries else None
    except Exception as e:
        logging.error(f"Ошибка при поиске записи {gos_nomer} за {report_date.strftime('%d.%m.%Y')}: {e}")
        return None


def correct_hours_in_raw_data(row_num: int, work_hours: float, repair_hours: float) -> bool:
    """Перезаписывает часы работы и ремонта в конкретной строке raw_data."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return False
    try:
        worksheet = spreadsheet.worksheet("raw_data")
        # E: Часы ремонта (индекс 5), F: Часы работы (индекс 6)
        # Используем batch_update для обновления двух ячеек одним запросом
        worksheet.batch_update([
            {'range': f'E{row_num}', 'values': [[repair_hours]]},  # <-- Просто передаем число
            {'range': f'F{row_num}', 'values': [[work_hours]]}  # <-- И здесь тоже
        ], value_input_option='USER_ENTERED')

        logging.info(
            f"В строке {row_num} листа raw_data часы скорректированы на: {work_hours} (раб), {repair_hours} (рем).")
        return True
    except Exception as e:
        logging.error(f"Ошибка при корректировке часов в строке {row_num}: {e}")
        return False


def get_active_contracts_for_editing() -> list[dict]:
    """
    Возвращает сгруппированный список активных объектов для выбора.
    Структура handbook: A:ID, B:Контрагент, C:Объект, D:Госномер ... K:Статус
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return []
    try:
        worksheet = spreadsheet.worksheet("contragents_details")
        all_records = worksheet.get_all_records()

        contracts = defaultdict(list)

        # Нам нужен номер строки, поэтому лучше использовать get_all_values
        all_values = worksheet.get_all_values()
        headers = all_values[0] if all_values else []
        # Находим индексы нужных столбцов
        try:
            contr_idx = headers.index('Контрагент')
            obj_idx = headers.index('Объект')
            gn_idx = headers.index('Госномер')
            status_idx = headers.index('Статус')
        except ValueError:
            logging.error("В 'contragents_details' отсутствуют необходимые заголовки.")
            return []

        for i, row in enumerate(all_values[1:], start=2):
            if len(row) > status_idx and row[status_idx] == "В работе":
                contragent = row[contr_idx]
                obj = row[obj_idx]
                gos_nomer = row[gn_idx]
                contracts[(contragent, obj)].append({'gos_nomer': gos_nomer, 'row_num': i})

        result = [{'contragent': c, 'object': o, 'vehicles': v} for (c, o), v in contracts.items()]
        return result
    except Exception as e:
        logging.error(f"Ошибка при получении списка активных контрактов: {e}", exc_info=True)
        return []


def stop_vehicle_on_object(row_num: int, stop_date: datetime) -> bool:
    """Останавливает работу техники: меняет статус и ставит дату завершения."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return False
    try:
        worksheet = spreadsheet.worksheet("contragents_details")
        # J: Дата завершения (10), K: Статус (11)
        worksheet.batch_update([
            {'range': f'J{row_num}', 'values': [[stop_date.strftime('%d.%m.%Y')]]},
            {'range': f'K{row_num}', 'values': [['Завершен']]}
        ])
        logging.info(f"Техника в строке {row_num} остановлена с {stop_date.strftime('%d.%m.%Y')}.")
        return True
    except Exception as e:
        logging.error(f"Ошибка при остановке техники в строке {row_num}: {e}", exc_info=True)
        return False


def update_shift_type(row_nums: list[int], new_shift_type: int) -> bool:
    """Изменяет сменность для всех машин на одном объекте."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return False
    try:
        worksheet = spreadsheet.worksheet("contragents_details")
        batch_updates = []
        for row_num in row_nums:
            # H: Сменность (8-й столбец)
            batch_updates.append({'range': f'H{row_num}', 'values': [[new_shift_type]]})
        if batch_updates:
            worksheet.batch_update(batch_updates)
            logging.info(f"Сменность для строк {row_nums} обновлена на {new_shift_type}.")
        return True
    except Exception as e:
        logging.error(f"Ошибка при изменении сменности для строк {row_nums}: {e}", exc_info=True)
        return False


# Файл: /google_sheets/sheets_api.py

def generate_line_report(month: int, year: int):
    """
    Ежедневно генерирует отчет "Машинисты на линии" за текущий месяц.
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet:
        logging.error("Отчет 'На линии': нет подключения к Sheets.")
        return "error"

    report_sheet_name = f"Line Report ({month:02d}.{year})"
    logging.info(f"--- Запуск генерации отчета 'Машинисты на линии': {report_sheet_name} ---")
    try:
        # --- 1. Подготовка листа ---
        try:
            worksheet = spreadsheet.worksheet(report_sheet_name)
            worksheet.clear()
        except gspread.exceptions.WorksheetNotFound:
            worksheet = spreadsheet.add_worksheet(title=report_sheet_name, rows="50", cols="5")

        # --- 2. Сбор и подготовка данных ---
        worksheet_contragents = spreadsheet.worksheet("contragents_details")
        worksheet_raw = spreadsheet.worksheet("raw_data")

        all_contracts = worksheet_contragents.get_all_records()
        all_raw_data = worksheet_raw.get_all_records()

        # --- 3. Генерация отчета ---
        headers = [["дата", "кол-во на линии:", "кол-во людей, которых не хватает:"]]
        worksheet.update('A1', headers)

        days_in_month = (datetime(year, month + 1, 1) - timedelta(days=1)).day if month != 12 else 31

        batch_updates = []

        for day in range(1, days_in_month + 1):
            current_date = datetime(year, month, day)

            # --- а) Считаем ПЛАН (сколько машин должно быть на линии) ---
            planned_shifts = 0
            for contract in all_contracts:
                try:
                    start_date = datetime.strptime(contract.get('Дата начала'), '%d.%m.%Y')
                    end_date_str = contract.get('Дата завершения')
                    end_date = datetime.strptime(end_date_str, '%d.%m.%Y') if end_date_str else datetime.max

                    # Проверяем, что объект активен в этот день
                    if start_date <= current_date < end_date and contract.get('Статус') == 'В работе':
                        planned_shifts += int(contract.get('Сменность', 1))
                except (ValueError, TypeError):
                    continue

            # --- б) Считаем ФАКТ (сколько машинистов было на объекте) ---
            # Логика: отчет за 10-е число включает ночь с 9 на 10 и день 10-го.
            # Значит, для даты 10.09 мы ищем отчеты за 10.09 (день) и за 09.09 (ночь).

            date_str_day = current_date.strftime('%d.%m.%Y')
            date_str_night = (current_date - timedelta(days=1)).strftime('%d.%m.%Y')

            drivers_on_line = set()
            for record in all_raw_data:
                try:
                    record_datetime = datetime.strptime(record.get('Дата и время записи'), '%d.%m.%Y %H:%M:%S')
                    record_date_str = record_datetime.strftime('%d.%m.%Y')

                    shift = 'day' if record_datetime.hour < 15 else 'night'

                    # Статусы, которые считаются "на линии"
                    on_line_statuses = ['work', 'work_repair', 'repair']
                    if record.get('Статус') == 'ПО':  # Простой на объекте
                        on_line_statuses.append('downtime')

                    if record.get('Тип дня') in on_line_statuses:
                        driver_phone = normalize_phone(record.get('Телефон машиниста'))
                        # Если это дневная смена за текущий день
                        if shift == 'day' and record_date_str == date_str_day:
                            drivers_on_line.add(driver_phone)
                        # Если это ночная смена за предыдущий день
                        elif shift == 'night' and record_date_str == date_str_night:
                            drivers_on_line.add(driver_phone)
                except (ValueError, TypeError):
                    continue

            fact_on_line = len(drivers_on_line)
            shortage = planned_shifts - fact_on_line if planned_shifts > fact_on_line else 0

            # --- в) Готовим строку для записи ---
            row_index = day + 1  # +1, т.к. шапка
            date_as_text = f"'{current_date.strftime('%d.%m')}"
            row_data = [
                date_as_text,
                fact_on_line if fact_on_line > 0 else "",
                shortage if shortage > 0 else ""
            ]
            batch_updates.append({'range': f'A{row_index}:C{row_index}', 'values': [row_data]})

        if batch_updates:
            worksheet.batch_update(batch_updates, value_input_option='USER_ENTERED')

        logging.info(f"Отчет 'Машинисты на линии' для {report_sheet_name} успешно сгенерирован.")
        return "success"

    except Exception as e:
        logging.error(f"Ошибка при генерации отчета 'Машинисты на линии': {e}", exc_info=True)
        return "error"


# Файл: /google_sheets/sheets_api.py
# Убедись, что в начале файла есть: from datetime import datetime, timedelta

def change_contract_rate(row_num: int, new_rate: float, change_date: datetime) -> bool:
    """
    Изменяет ставку для техники. Закрывает старую запись и создает новую.
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return False
    try:
        worksheet = spreadsheet.worksheet("contragents_details")

        # --- 1. Получаем данные из старой строки ---
        old_row_values = worksheet.row_values(row_num)

        # Если строка пустая или короткая, выходим
        if not old_row_values or len(old_row_values) < 11:
            logging.error(f"Не удалось прочитать данные из строки {row_num} для изменения ставки.")
            return False

        # --- 2. Закрываем старую запись ---
        # Дата завершения - это день до вступления в силу новой цены
        end_date_for_old = change_date - timedelta(days=1)

        # J: Дата завершения (10), K: Статус (11)
        worksheet.batch_update([
            {'range': f'J{row_num}', 'values': [[end_date_for_old.strftime('%d.%m.%Y')]]},
            {'range': f'K{row_num}', 'values': [['Завершен (изм. цены)']]}
        ])
        logging.info(f"Запись в строке {row_num} закрыта для изменения ставки.")

        # --- 3. Создаем новую запись на основе старой ---
        # Генерируем новый ID
        all_records = worksheet.get_all_records()
        new_id = f"OBJ-{len(all_records) + 2:03d}"

        # Собираем новую строку
        new_row_to_insert = [
            new_id,  # A: ID
            old_row_values[1],  # B: Контрагент
            old_row_values[2],  # C: Объект
            old_row_values[3],  # D: Госномер
            new_rate,  # E: Ставка часа (НОВАЯ)
            old_row_values[5],  # F: Перебазировка
            old_row_values[6],  # G: Адрес
            old_row_values[7],  # H: Сменность
            change_date.strftime('%d.%m.%Y'),  # I: Дата начала (НОВАЯ)
            "",  # J: Дата завершения (пусто)
            "В работе"  # K: Статус (новый)
        ]

        worksheet.append_row(new_row_to_insert, value_input_option='USER_ENTERED')
        logging.info(f"Создана новая запись для {old_row_values[3]} с новой ставкой {new_rate}.")

        return True

    except Exception as e:
        logging.error(f"Ошибка при изменении ставки для строки {row_num}: {e}", exc_info=True)
        return False

# Файл: /google_sheets/sheets_api.py

# ... (весь твой существующий код) ...

# === БЛОК 8: НОВЫЕ ФУНКЦИИ ДЛЯ ПЕРЕСЧЕТА РЕАЛИЗАЦИИ ===

def _get_rate_for_date(gos_nomer: str, report_date: datetime, all_contracts: list[dict]) -> float:
    """
    Вспомогательная функция. Находит ставку для техники на конкретную дату.
    Принимает на вход уже загруженный список всех контрактов для оптимизации.
    """
    for contract in all_contracts:
        if contract.get('Госномер') == gos_nomer:
            try:
                start_date = datetime.strptime(contract.get('Дата начала'), '%d.%m.%Y')
                end_date_str = contract.get('Дата завершения')
                end_date = datetime.strptime(end_date_str, '%d.%m.%Y') if end_date_str else datetime.max
                if start_date.date() <= report_date.date() <= end_date.date():
                    return to_float(contract.get('Ставка часа'))
            except (ValueError, TypeError):
                continue
    return 0.0


def recalculate_realization_for_row(row_num: int):
    """
    НОВАЯ ФУНКЦИЯ: Пересчитывает сумму реализации для ОДНОЙ строки в raw_data.
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return
    try:
        raw_data_sheet = spreadsheet.worksheet("raw_data")
        contragents_sheet = spreadsheet.worksheet("contragents_details")

        # Получаем все данные для пересчета
        row_values = raw_data_sheet.row_values(row_num)
        headers = raw_data_sheet.row_values(1)
        record = dict(zip(headers, row_values))

        gos_nomer = record.get('Госномер')
        work_hours = to_float(record.get('Часы работы', 0))
        report_date = datetime.strptime(record.get('Дата и время записи', '').split(' ')[0], '%d.%m.%Y')

        # Находим правильную ставку и считаем
        all_contracts = contragents_sheet.get_all_records()
        rate = _get_rate_for_date(gos_nomer, report_date, all_contracts)
        new_realization_sum = work_hours * rate

        # Обновляем только одну ячейку
        raw_data_sheet.update_cell(row_num, 10, new_realization_sum) # J - Сумма реализации
        logging.info(f"Сумма реализации в строке {row_num} пересчитана: {new_realization_sum} руб.")
    except Exception as e:
        logging.error(f"Ошибка при пересчете реализации для строки {row_num}: {e}", exc_info=True)


def get_contract_details_for_recalculation(row_num: int) -> dict | None:
    """
    Получает госномер и дату начала из строки в contragents_details.
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return None
    try:
        worksheet = spreadsheet.worksheet("contragents_details")
        row_values = worksheet.row_values(row_num)
        if len(row_values) < 9: return None
        return {
            'gos_nomer': row_values[3],  # D: Госномер (индекс 3, т.к. нумерация с 0)
            'start_date': datetime.strptime(row_values[8], '%d.%m.%Y')  # I: Дата начала (индекс 8)
        }
    except Exception:
        return None

def recalculate_realization_for_vehicle(gos_nomer: str, from_date: datetime):
    """
    НОВАЯ ФУНКЦИЯ: Массово пересчитывает сумму реализации для одной машины с определенной даты.
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return
    logging.info(f"Запуск массового пересчета реализации для {gos_nomer} с {from_date.strftime('%d.%m.%Y')}")
    try:
        raw_data_sheet = spreadsheet.worksheet("raw_data")
        contragents_sheet = spreadsheet.worksheet("contragents_details")

        all_raw_records = raw_data_sheet.get_all_records()
        all_contracts = contragents_sheet.get_all_records()

        batch_updates = []
        for i, record in enumerate(all_raw_records, start=2):
            if record.get('Госномер') == gos_nomer:
                try:
                    record_date = datetime.strptime(record.get('Дата и время записи', '').split(' ')[0], '%d.%m.%Y')
                    if record_date.date() >= from_date.date():
                        work_hours = to_float(record.get('Часы работы', 0))
                        correct_rate = _get_rate_for_date(gos_nomer, record_date, all_contracts)
                        new_realization = work_hours * correct_rate
                        batch_updates.append({'range': f'J{i}', 'values': [[new_realization]]})
                except (ValueError, TypeError):
                    continue
        if batch_updates:
            raw_data_sheet.batch_update(batch_updates, value_input_option='USER_ENTERED')
            logging.info(f"Пересчет реализации для {gos_nomer} завершен. Обновлено {len(batch_updates)} записей.")
    except Exception as e:
        logging.error(f"Ошибка при массовом пересчете реализации для {gos_nomer}: {e}", exc_info=True)


# Файл: /google_sheets/sheets_api.py

# ... (в конец файла) ...

# Файл: /google_sheets/sheets_api.py

# ... (в конец файла вместо старого БЛОКА 8) ...

# === БЛОК 8: НОВАЯ ЛОГИКА УЧЕТА КОМАНДИРОВОЧНЫХ ===

# Файл: /google_sheets/sheets_api.py

def update_trip_payment_report():
    """
    (ДЛЯ ПЛАНИРОВЩИКА) Ежедневно обновляет отчет по командировочным.
    Заполняет основные столбцы (D, E) и добавляет детализацию
    по суточным и дорожным в конец таблицы (столбцы G, H).
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet:
        logging.error("Отчет по командировочным: нет подключения.")
        return False

    logging.info("--- Запуск ежедневного обновления отчета по командировочным (с доп. столбцами) ---")
    try:
        worksheet_report = spreadsheet.worksheet("commandirovochnye")
        all_report_data = worksheet_report.get_all_values()

        # --- 1. Архивируем старые оплаченные записи ---
        today = datetime.now()
        thirty_days_ago = today - timedelta(days=30)
        rows_to_delete = []

        # Индекс столбца статуса F (индекс 5)
        status_col_index = 5

        for i, row in enumerate(all_report_data[1:], start=2):
            if len(row) > status_col_index and row[status_col_index] == 'Оплачен':
                try:
                    period_end_date_str = row[0].split(' - ')[1]
                    period_end_date = datetime.strptime(period_end_date_str, '%d.%m.%Y')
                    if period_end_date < thirty_days_ago:
                        rows_to_delete.append(i)
                except (ValueError, TypeError, IndexError):
                    continue
        if rows_to_delete:
            for row_index in sorted(rows_to_delete, reverse=True):
                worksheet_report.delete_rows(row_index)
            logging.info(f"Архивировано {len(rows_to_delete)} старых оплаченных записей.")
            all_report_data = worksheet_report.get_all_values()

        # --- 2. Собираем свежие данные из raw_data за ТЕКУЩИЙ МЕСЯЦ ---
        worksheet_raw = spreadsheet.worksheet("raw_data")
        all_raw_records = worksheet_raw.get_all_records()
        current_month, current_year = today.month, today.year

        # --- 3. Группируем данные по неделям, считая дни и пробег ---
        periods_data = defaultdict(lambda: defaultdict(lambda: {'unique_days': set(), 'mileage': 0.0}))

        for record in all_raw_records:
            try:
                record_date = datetime.strptime(record.get('Дата и время записи').split(' ')[0], '%d.%m.%Y')
                if record_date.month == current_month and record_date.year == current_year:
                    phone = normalize_phone(record.get('Телефон машиниста'))
                    if not phone: continue

                    start_of_week = record_date - timedelta(days=record_date.weekday())
                    end_of_week = start_of_week + timedelta(days=6)
                    period_str = f"{start_of_week.strftime('%d.%m.%Y')} - {end_of_week.strftime('%d.%m.%Y')}"

                    periods_data[period_str][phone]['mileage'] += to_float(record.get('Пробег (км)', 0))

                    day_type, status = record.get('Тип дня'), record.get('Статус')
                    if day_type in ['work', 'repair', 'work_repair'] or status == 'ПО':
                        periods_data[period_str][phone]['unique_days'].add(record_date.date())
            except (ValueError, TypeError):
                continue

        # --- 4. ОБНОВЛЯЕМ или ДОБАВЛЯЕМ записи в отчет ---
        worksheet_handbook = spreadsheet.worksheet("handbook")
        driver_mapping = {normalize_phone(row[0]): row[1] for row in worksheet_handbook.get("I2:J")}

        report_rows_map = {(row[0], normalize_phone(row[1])): i for i, row in enumerate(all_report_data, start=1) if
                           len(row) > 1 and row[0] and row[1]}
        batch_updates = []
        new_rows_to_append = []

        for period_str, phones_data in periods_data.items():
            for phone, data in phones_data.items():
                driver_fio = driver_mapping.get(phone, f"Телефон: +{phone}")
                days_count = len(data.get('unique_days', set()))
                mileage = data.get('mileage', 0)

                # Считаем суммы раздельно
                base_payment = days_count * TRIP_PAYMENT_RATE
                mileage_payment = mileage * KM_RATE
                total_payment = base_payment + mileage_payment

                if total_payment == 0: continue

                row_key = (period_str, phone)

                if row_key in report_rows_map:  # ОБНОВЛЯЕМ
                    row_index = report_rows_map[row_key]
                    current_status = all_report_data[row_index - 1][status_col_index] if len(
                        all_report_data[row_index - 1]) > status_col_index else ""
                    if current_status != 'Оплачен':
                        # Обновляем старые столбцы D и E
                        batch_updates.append({
                            'range': f'D{row_index}:E{row_index}',
                            'values': [[days_count, total_payment]]
                        })
                        # И обновляем новые столбцы G и H
                        batch_updates.append({
                            'range': f'G{row_index}:H{row_index}',
                            'values': [[base_payment, mileage_payment]]
                        })
                else:  # ДОБАВЛЯЕМ
                    # Создаем полную строку с пустым местом для столбца F (Статус)
                    # A - Период, B - Телефон, C - ФИО, D - Дни, E - Итого, F - Статус, G - Суточные, H - Дорожные
                    new_rows_to_append.append(
                        [period_str, f"+{phone}", driver_fio, days_count, total_payment, 'Не оплачен', base_payment,
                         mileage_payment]
                    )

        if batch_updates:
            worksheet_report.batch_update(batch_updates, value_input_option='USER_ENTERED')
            logging.info(f"Обновлено {len(batch_updates)} записей в отчете по командировочным.")
        if new_rows_to_append:
            # Используем append_rows, который сам найдет место для вставки
            worksheet_report.append_rows(new_rows_to_append, value_input_option='USER_ENTERED')
            logging.info(f"Добавлено {len(new_rows_to_append)} новых записей в отчет по командировочным.")

        logging.info("Отчет по командировочным успешно обновлен (с доп. столбцами).")
        return True
    except Exception as e:
        logging.error(f"Критическая ошибка при обновлении отчета по командировочным: {e}", exc_info=True)
        return False
def get_unpaid_trip_periods() -> list[dict]:
    """
    (ДЛЯ БУХГАЛТЕРА) Возвращает список уникальных неоплаченных периодов.
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return []
    try:
        worksheet = spreadsheet.worksheet("commandirovochnye")
        all_records = worksheet.get_all_records()
        unpaid_periods = set()

        for record in all_records:
            if record.get('Статус') == 'Не оплачен':
                unpaid_periods.add(record.get('Период отчета'))

        # Сортируем периоды по дате начала для удобства
        sorted_periods = sorted(
            list(unpaid_periods),
            key=lambda p: datetime.strptime(p.split(' - ')[0], '%d.%m.%Y')
        )
        return [{'period': p} for p in sorted_periods]
    except Exception as e:
        logging.error(f"Ошибка при получении неоплаченных периодов: {e}", exc_info=True)
        return []


def get_unpaid_drivers_for_period(period_str: str) -> list[dict]:
    """
    (ДЛЯ БУХГАЛТЕРА) Возвращает список неоплаченных машинистов за конкретный период.
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return []
    try:
        worksheet = spreadsheet.worksheet("commandirovochnye")
        all_values = worksheet.get_all_values()
        drivers = []
        for i, row in enumerate(all_values, start=1):
            if len(row) >= 6 and row[0] == period_str and row[5] == 'Не оплачен':
                drivers.append({
                    'row_num': i,
                    'fio': row[2],
                    'days': row[3],
                    'payment': row[4]
                })
        return drivers
    except Exception as e:
        logging.error(f"Ошибка при получении машинистов для периода '{period_str}': {e}", exc_info=True)
        return []


def mark_trip_payment_as_paid(row_num: int) -> bool:
    """
    (ДЛЯ БУХГАЛТЕРА) Устанавливает статус "Оплачен" для строки в отчете.
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return False
    try:
        worksheet = spreadsheet.worksheet("commandirovochnye")
        # F - 6-й столбец "Статус"
        worksheet.update_cell(row_num, 6, "Оплачен")
        logging.info(f"В отчете командировочных строка {row_num} отмечена как 'Оплачен'.")
        return True
    except Exception as e:
        logging.error(f"Ошибка при установке статуса 'Оплачен' для строки {row_num}: {e}", exc_info=True)
        return False


# Файл: /google_sheets/sheets_api.py
# ... (в самый конец файла, после всех существующих функций) ...

def recalculate_all_raw_data():
    """
    ПОЛНОСТЬЮ ПЕРЕСЧИТЫВАЕТ столбцы 'Контрагент' (I) и 'Сумма реализации' (J)
    во всем листе 'raw_data' на основе актуальной логики из 'contragents_details'.
    """
    # ... (здесь полный код функции recalculate_all_raw_data из нашего предыдущего ответа) ...
    # Убедитесь, что здесь находится именно версия 3.0, которая правильно
    # обрабатывает последний день контракта (с проверкой <=)
    spreadsheet = get_spreadsheet()
    if not spreadsheet:
        logging.critical("Плановый пересчет невозможен: нет подключения к Google Sheets.")
        return False

    logging.info("--- Запуск планового полного пересчета 'raw_data' ---")

    try:
        raw_data_sheet = spreadsheet.worksheet("raw_data")
        contragents_sheet = spreadsheet.worksheet("contragents_details")

        all_raw_records = raw_data_sheet.get_all_records()
        all_contracts = contragents_sheet.get_all_records()

        if not all_raw_records:
            logging.warning("Плановый пересчет: лист 'raw_data' пуст.")
            return True

        processed_contracts = []
        for contract in all_contracts:
            try:
                start_date = datetime.strptime(contract.get('Дата начала'), '%d.%m.%Y')
                end_date_str = contract.get('Дата завершения')
                end_date = datetime.strptime(end_date_str, '%d.%m.%Y') if end_date_str else datetime.max
                contract['start_date_obj'] = start_date
                contract['end_date_obj'] = end_date
                processed_contracts.append(contract)
            except (ValueError, TypeError):
                continue

        batch_updates = []

        for row_num, record in enumerate(all_raw_records, start=2):
            try:
                gos_nomer = record.get('Госномер')
                if not gos_nomer: continue
                report_date_obj = datetime.strptime(record.get('Дата и время записи').split(' ')[0], '%d.%m.%Y')
                work_hours = to_float(record.get('Часы работы', 0))

                correct_contragent_name = "Нет контрагента"
                correct_realization_sum = 0.0

                for contract in processed_contracts:
                    if (contract.get('Госномер') == gos_nomer and
                            contract['start_date_obj'].date() <= report_date_obj.date() <= contract[
                                'end_date_obj'].date()):
                        correct_contragent_name = contract.get('Контрагент')
                        rate = to_float(contract.get('Ставка часа'))
                        correct_realization_sum = work_hours * rate

                batch_updates.append({
                    'range': f'I{row_num}:J{row_num}',
                    'values': [[correct_contragent_name, correct_realization_sum]]
                })

            except (ValueError, TypeError):
                logging.warning(
                    f"Плановый пересчет: пропущена строка {row_num} в raw_data из-за неверного формата даты.")
                continue

        if not batch_updates:
            logging.info("Плановый пересчет завершен, обновления не потребовались.")
            return True

        raw_data_sheet.batch_update(batch_updates, value_input_option='USER_ENTERED')

        logging.info(f"Плановый полный пересчет 'raw_data' успешно завершен. Обновлено {len(batch_updates)} строк.")
        return True

    except Exception as e:
        logging.critical(f"Критическая ошибка при плановом полном пересчете 'raw_data': {e}", exc_info=True)
        return False


import gspread
from collections import defaultdict
from datetime import datetime, timedelta
import logging


# Предполагается, что у вас есть функции get_spreadsheet(), normalize_phone() и to_float()

def generate_salary_report_v3(month: int, year: int):
    """
    Генерирует зарплатный табель в формате "Матрица" с подстолбцами для каждого госномера.
    Строки - дни. Столбцы - Машинист -> Госномер.
    Итоговые строки суммируют данные по всем госномерам машиниста.
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet:
        logging.error("Не удалось сгенерировать табель ЗП: нет подключения к Sheets.")
        return "error"

    report_sheet_name = f"ЗАРПЛАТА ({month:02d}.{year})"
    logging.info(f"--- Запуск генерации табеля (матрица с подстолбцами v3): {report_sheet_name} ---")

    try:
        # --- 1. Подготовка листа ---
        try:
            worksheet_salary = spreadsheet.worksheet(report_sheet_name)
            worksheet_salary.clear()
            worksheet_salary.clear_basic_filter()
            worksheet_salary.unmerge_cells(f'A1:ZZ{100 + days_in_month}')  # Очистка объединений на всем листе
        except gspread.exceptions.WorksheetNotFound:
            worksheet_salary = spreadsheet.add_worksheet(title=report_sheet_name, rows="1000", cols="100")
        except NameError:  # Если days_in_month еще не определена
            worksheet_salary.unmerge_cells('A1:ZZ150')

        # --- 2. Сбор и подготовка данных ---
        worksheet_raw = spreadsheet.worksheet("raw_data")
        all_raw_records = worksheet_raw.get_all_records()

        month_records = []
        for record in all_raw_records:
            try:
                record_date = datetime.strptime(record.get('Дата и время записи', '').split(' ')[0], '%d.%m.%Y')
                if record_date.month == month and record_date.year == year:
                    month_records.append(record)
            except (ValueError, TypeError):
                continue

        days_in_month = (datetime(year, month + 1, 1) - timedelta(days=1)).day if month != 12 else 31

        if not month_records:
            logging.warning(f"Нет данных в raw_data за {month:02d}.{year} для построения табеля.")
            worksheet_salary.update('A1', [['Нет данных за этот период']])
            # Код архивации (в конце) все равно выполнится
        else:
            driver_daily_data = defaultdict(lambda: defaultdict(lambda: defaultdict(float)))

            for record in month_records:
                phone = normalize_phone(record.get('Телефон машиниста'))
                if not phone: continue
                day = datetime.strptime(record['Дата и время записи'].split(' ')[0], '%d.%m.%Y').day
                gos_nomer = record.get('Госномер') or "Б/Н"

                work_h = to_float(record.get('Часы работы', 0))
                repair_h = to_float(record.get('Часы ремонта', 0))

                driver_daily_data[phone][day][gos_nomer] += work_h + repair_h

            # Получаем справочные данные
            worksheet_handbook = spreadsheet.worksheet("handbook")
            driver_mapping = {normalize_phone(row[0]): row[1] for row in worksheet_handbook.get("I2:J")}
            rates_data = {row[0]: to_float(row[2]) for row in worksheet_handbook.get("A2:C")}
            vehicle_types_map = {row[0]: row[2] for row in worksheet_handbook.get("E2:G")}
            REPAIR_RATE = 250

            active_drivers_phones = sorted(list(driver_daily_data.keys()))

            # --- 3. Формирование структуры таблицы и шапки ---
            driver_vehicles = defaultdict(set)
            for phone, days in driver_daily_data.items():
                for day, vehicles in days.items():
                    driver_vehicles[phone].update(vehicles.keys())

            # columns_map: {phone: {'start_col': int, 'end_col': int, 'vehicles': [str]}}
            columns_map = {}
            header_row_1 = ["Дата"]
            header_row_2 = [""]

            merge_requests = []

            current_col_index = 2  # Начинаем со столбца B
            for phone in active_drivers_phones:
                fio = driver_mapping.get(phone, f"+{phone}")
                vehicles = sorted(list(driver_vehicles[phone]))

                start_col = current_col_index
                header_row_2.extend(vehicles)

                num_subcolumns = len(vehicles)
                if num_subcolumns == 0: continue

                header_row_1.extend([fio] + [''] * (num_subcolumns - 1))
                end_col = current_col_index + num_subcolumns - 1

                columns_map[phone] = {
                    'start_col': start_col,
                    'end_col': end_col,
                    'vehicles': vehicles
                }

                if num_subcolumns > 1:
                    merge_requests.append({
                        "mergeCells": {
                            "range": {
                                "sheetId": worksheet_salary.id,
                                "startRowIndex": 0,
                                "endRowIndex": 1,
                                "startColumnIndex": start_col - 1,
                                "endColumnIndex": end_col
                            },
                            "mergeType": "MERGE_COLUMNS"
                        }
                    })
                current_col_index += num_subcolumns

            batch_updates = []
            batch_updates.append(
                {'range': f'A1:{gspread.utils.rowcol_to_a1(1, len(header_row_1))}', 'values': [header_row_1]})
            batch_updates.append(
                {'range': f'A2:{gspread.utils.rowcol_to_a1(2, len(header_row_2))}', 'values': [header_row_2]})

            # --- 4. Заполнение тела таблицы ---
            for day in range(1, days_in_month + 1):
                row_index = day + 2
                row_values = [['' for _ in range(len(header_row_2))]]  # Создаем пустую строку
                row_values[0][0] = f"{day:02d}.{month:02d}"

                col_idx = 1  # Индекс для row_values, 0 это дата
                for phone in active_drivers_phones:
                    if phone not in columns_map: continue
                    vehicles_for_driver = columns_map[phone]['vehicles']
                    for gosnomer in vehicles_for_driver:
                        hours = driver_daily_data[phone].get(day, {}).get(gosnomer, 0)
                        if hours > 0:
                            row_values[0][col_idx] = hours
                        col_idx += 1

                batch_updates.append({
                    'range': f'A{row_index}',
                    'values': row_values
                })

            # --- 5. Считаем и формируем итоги ---
            row_after_days = 3 + days_in_month

            # Пересчитываем исходные данные для ЗП
            driver_totals = defaultdict(lambda: {'total_work_h': 0.0, 'total_repair_h': 0.0, 'salary': 0.0})
            for record in month_records:
                phone = normalize_phone(record.get('Телефон машиниста'))
                if not phone: continue
                work_h = to_float(record.get('Часы работы', 0))
                repair_h = to_float(record.get('Часы ремонта', 0))
                gos_nomer = record.get('Госномер')

                driver_totals[phone]['total_work_h'] += work_h
                driver_totals[phone]['total_repair_h'] += repair_h
                driver_totals[phone]['salary'] += repair_h * REPAIR_RATE

                if gos_nomer and work_h > 0:
                    vehicle_type = vehicle_types_map.get(gos_nomer)
                    rate = rates_data.get(vehicle_type, 0) if vehicle_type else 0
                    driver_totals[phone]['salary'] += work_h * rate

            # Формируем строки для вывода
            total_work_hours_row = ['Итого рабочие часы']
            total_repair_hours_row = ['Итого ремонт/простой']
            final_salary_row = ['Итого З/П']

            for phone in active_drivers_phones:
                if phone not in columns_map: continue

                info = columns_map[phone]
                num_subcolumns = info['end_col'] - info['start_col'] + 1

                totals = driver_totals[phone]

                # Добавляем пустые ячейки для выравнивания
                total_work_hours_row.extend([''] * (num_subcolumns - 1))
                total_repair_hours_row.extend([''] * (num_subcolumns - 1))
                final_salary_row.extend([''] * (num_subcolumns - 1))

                total_work_hours_row.append(totals['total_work_h'] if totals['total_work_h'] > 0 else "")
                total_repair_hours_row.append(totals['total_repair_h'] if totals['total_repair_h'] > 0 else "")
                final_salary_row.append(f"{totals['salary']:,.2f} ₽".replace(',', ' ') if totals['salary'] > 0 else "")

                # Объединяем ячейки для итоговых сумм
                if num_subcolumns > 1:
                    for i, row_num in enumerate([row_after_days, row_after_days + 1, row_after_days + 2]):
                        merge_requests.append({
                            "mergeCells": {
                                "range": {
                                    "sheetId": worksheet_salary.id,
                                    "startRowIndex": row_num - 1,
                                    "endRowIndex": row_num,
                                    "startColumnIndex": info['start_col'] - 1,
                                    "endColumnIndex": info['end_col']
                                },
                                "mergeType": "MERGE_ALL"
                            }
                        })

            batch_updates.append({'range': f'A{row_after_days}', 'values': [total_work_hours_row]})
            batch_updates.append({'range': f'A{row_after_days + 1}', 'values': [total_repair_hours_row]})
            batch_updates.append({'range': f'A{row_after_days + 2}', 'values': [final_salary_row]})

            # --- 6. Отправка всех изменений и форматирование ---
            if batch_updates:
                worksheet_salary.batch_update(batch_updates, value_input_option='USER_ENTERED')

            if merge_requests:
                spreadsheet.batch_update({'requests': merge_requests})

                # --- 7. АРХИВАЦИЯ (без изменений) ---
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



# Предполагается, что у вас есть функции get_spreadsheet() и to_float()
# В файле sheets_api.py

def get_contragent_name_by_row(row_num: int) -> str | None:
    """
    Получает имя контрагента с листа 'contragents_details' по номеру строки.
    Имя контрагента находится в столбце B.
    """
    try:
        # Убедитесь, что функция get_spreadsheet() доступна
        spreadsheet = get_spreadsheet()
        worksheet = spreadsheet.worksheet("contragents_details")

        # Получаем значение из ячейки B<row_num>
        # Индексы в gspread начинаются с 1
        name = worksheet.cell(row=row_num, col=2).value  # col=2 это столбец B

        return name if name else None

    except gspread.exceptions.WorksheetNotFound:
        logging.error("Лист 'contragents_details' не найден.")
        return None
    except Exception as e:
        logging.error(f"Ошибка при получении имени контрагента для строки {row_num}: {e}", exc_info=True)
        return None
def generate_repair_timesheet(month: int, year: int):
    """
    Генерирует табель учета ремонтных часов и простоев техники.
    Структура: Тип техники -> Госномер -> день/ночь.
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet:
        logging.error("Не удалось сгенерировать табель ремонтов: нет подключения к Sheets.")
        return "error"

    report_sheet_name = f"Ремонтные часы ({month:02d}.{year})"
    logging.info(f"--- Запуск генерации табеля ремонтов и простоев: {report_sheet_name} ---")
    try:
        # --- 1. Подготовка листа ---
        days_in_month = (datetime(year, month + 1, 1) - timedelta(days=1)).day if month != 12 else 31

        try:
            worksheet = spreadsheet.worksheet(report_sheet_name)
            worksheet.clear()
            worksheet.clear_basic_filter()
            worksheet.unmerge_cells(f'A1:ZZ{days_in_month + 10}')
        except gspread.exceptions.WorksheetNotFound:
            worksheet = spreadsheet.add_worksheet(title=report_sheet_name, rows="200", cols="100")
        except Exception as e:
            logging.warning(f"Не удалось полностью очистить лист, но продолжаем: {e}")

        # --- 2. Сбор и подготовка данных ---
        worksheet_handbook = spreadsheet.worksheet("handbook")
        worksheet_raw = spreadsheet.worksheet("raw_data")

        all_vehicles_by_type = defaultdict(list)
        all_vehicles_raw = worksheet_handbook.get("E2:G")
        for row in all_vehicles_raw:
            if row and len(row) > 2 and row[0] and row[2]:
                all_vehicles_by_type[row[2]].append(row[0])

        month_records = []
        for r in worksheet_raw.get_all_records():
            try:
                date_str = r.get('Дата и время записи', '').strip()
                if date_str:
                    record_date = datetime.strptime(date_str.split(' ')[0], '%d.%m.%Y')
                    if record_date.month == month and record_date.year == year:
                        month_records.append(r)
            except (ValueError, IndexError):
                continue

        if not month_records:
            worksheet.update('A1', [['Нет данных за этот период']])
            logging.warning(f"Нет данных для табеля ремонтов за {month:02d}.{year}.")
            # Архив все равно выполнится
        else:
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

                header_merge_requests.append({
                    "mergeCells": {
                        "range": {"sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": 1,
                                  "startColumnIndex": col_cursor - 1,
                                  "endColumnIndex": col_cursor + len(vehicles_in_type) * 2 - 1},
                        "mergeType": "MERGE_ALL"
                    }
                })

                for gos_nomer in vehicles_in_type:
                    headers2.append(gos_nomer)
                    headers2.append("")
                    header_merge_requests.append({
                        "mergeCells": {
                            "range": {"sheetId": sheet_id, "startRowIndex": 1, "endRowIndex": 2,
                                      "startColumnIndex": col_cursor - 1, "endColumnIndex": col_cursor + 1},
                            "mergeType": "MERGE_ALL"
                        }
                    })
                    headers3.extend(["день", "ночь"])
                    col_cursor += 2

            worksheet.batch_update([
                {'range': 'A1', 'values': [headers1]},
                {'range': 'A2', 'values': [headers2]},
                {'range': 'A3', 'values': [headers3]}
            ], value_input_option='USER_ENTERED')

            if header_merge_requests:
                spreadsheet.batch_update({'requests': header_merge_requests})

            # --- 4. Агрегация данных и заполнение тела таблицы ---
            # tech_data[gosnomer][day][shift] = {'repair_h': 0.0, 'status': ''}
            tech_data = defaultdict(lambda: defaultdict(lambda: defaultdict(lambda: {'repair_h': 0.0, 'status': ''})))

            for record in month_records:
                try:
                    dt_obj = datetime.strptime(record['Дата и время записи'], '%d.%m.%Y %H:%M:%S')
                    day = dt_obj.day
                    gos_nomer = record.get('Госномер')
                    if not gos_nomer: continue

                    shift = 'day' if dt_obj.hour < 15 else 'night'

                    status = str(record.get('Статус', '')).strip().upper()
                    repair_h = to_float(record.get('Часы ремонта', 0))

                    tech_data[gos_nomer][day][shift]['repair_h'] += repair_h
                    if status in ['П', 'ПО']:
                        # Если для одной смены есть и ремонт, и простой, сохраняем оба.
                        # Но при отображении будем решать, что показать.
                        tech_data[gos_nomer][day][shift]['status'] = status
                except (ValueError, TypeError, IndexError):
                    continue

            body_batch_updates = []
            for day in range(1, days_in_month + 1):
                row_index = day + 3
                row_data = [f"{day:02d}.{month:02d}.{year}"]
                for gos_nomer in all_sorted_vehicles:
                    day_data = tech_data[gos_nomer].get(day, {})

                    # Логика для дневной смены
                    day_shift_data = day_data.get('day', {})
                    if day_shift_data.get('repair_h', 0) > 0:
                        cell_value_day = day_shift_data['repair_h']
                    elif day_shift_data.get('status'):
                        cell_value_day = day_shift_data['status']
                    else:
                        cell_value_day = ''
                    row_data.append(cell_value_day)

                    # Логика для ночной смены
                    night_shift_data = day_data.get('night', {})
                    if night_shift_data.get('repair_h', 0) > 0:
                        cell_value_night = night_shift_data['repair_h']
                    elif night_shift_data.get('status'):
                        cell_value_night = night_shift_data['status']
                    else:
                        cell_value_night = ''
                    row_data.append(cell_value_night)

                body_batch_updates.append({
                    'range': f'A{row_index}:{gspread.utils.rowcol_to_a1(row_index, len(row_data))}',
                    'values': [row_data]
                })

            if body_batch_updates:
                worksheet.batch_update(body_batch_updates, value_input_option='USER_ENTERED')

            # --- 5. Добавляем итоговые строки ---
            row_after_days = days_in_month + 4

            repair_row = ["Итого часов ремонта"]
            downtime_row = ["Итого дней простоя"]
            merge_requests_footer = []

            col_cursor = 2
            for v_type in sorted_types:
                for gos_nomer in sorted(all_vehicles_by_type.get(v_type, [])):
                    total_repair_h = 0
                    downtime_days = set()

                    for day, shifts in tech_data[gos_nomer].items():
                        day_has_downtime = False
                        for shift_data in shifts.values():
                            total_repair_h += shift_data.get('repair_h', 0)
                            if shift_data.get('status') in ['П', 'ПО']:
                                day_has_downtime = True
                        if day_has_downtime:
                            downtime_days.add(day)

                    repair_row.extend([f"{total_repair_h} ч." if total_repair_h > 0 else "", ""])
                    downtime_row.extend([f"{len(downtime_days)} дн." if downtime_days else "", ""])

                    # Запрос на объединение ячеек для итогов
                    merge_range_footer = {
                        "sheetId": sheet_id,
                        "startColumnIndex": col_cursor - 1,
                        "endColumnIndex": col_cursor + 1
                    }

                    merge_requests_footer.append({
                        "mergeCells": {
                            "range": {**merge_range_footer, "startRowIndex": row_after_days - 1,
                                      "endRowIndex": row_after_days},
                            "mergeType": "MERGE_ALL"
                        }
                    })
                    merge_requests_footer.append({
                        "mergeCells": {
                            "range": {**merge_range_footer, "startRowIndex": row_after_days,
                                      "endRowIndex": row_after_days + 1},
                            "mergeType": "MERGE_ALL"
                        }
                    })
                    col_cursor += 2

            # Применяем выравнивание к итоговым ячейкам
            footer_range = f'B{row_after_days}:{gspread.utils.rowcol_to_a1(row_after_days + 1, len(repair_row))}'
            worksheet.format(footer_range, {'horizontalAlignment': 'CENTER', 'verticalAlignment': 'MIDDLE'})

            worksheet.update(f'A{row_after_days}', [repair_row, downtime_row], value_input_option='USER_ENTERED')

            if merge_requests_footer:
                spreadsheet.batch_update({'requests': merge_requests_footer})

        # --- 6. АРХИВАЦИЯ (опционально, можно добавить) ---
        # --- 6. АРХИВАЦИЯ ---
        logging.info("Проверка и удаление старых листов 'Ремонтные часы'...")

        # Определяем префикс для поиска листов
        ARCHIVE_PREFIX = "Ремонтные часы ("

        # Определяем дату, ранее которой листы считаются старыми (например, 90 дней назад)
        # .replace(day=1) гарантирует, что мы сравниваем начала месяцев
        three_months_ago = (datetime.now().replace(day=1) - timedelta(days=90)).replace(day=1)

        all_worksheets = spreadsheet.worksheets()

        for worksheet in all_worksheets:
            # Проверяем, является ли лист отчетом по ремонтам и не является ли он текущим
            if worksheet.title.startswith(ARCHIVE_PREFIX) and worksheet.title != report_sheet_name:
                try:
                    # Извлекаем дату из названия листа, например, '11.2025' из 'Ремонтные часы (11.2025)'
                    date_str = worksheet.title.split('(')[1].split(')')[0]

                    # Преобразуем строку 'ММ.ГГГГ' в объект datetime
                    sheet_date = datetime.strptime(f"01.{date_str}", '%d.%m.%Y')

                    # Сравниваем дату листа с пороговой датой
                    if sheet_date.date() < three_months_ago.date():
                        spreadsheet.del_worksheet(worksheet)
                        logging.info(f"Удален старый лист: {worksheet.title}")
                except (ValueError, IndexError) as e:
                    # Пропускаем листы, у которых не удалось распознать дату в названии
                    logging.warning(f"Не удалось обработать имя листа '{worksheet.title}' для архивации: {e}")
                    continue

        logging.info(f"Табель ремонтов и простоев '{report_sheet_name}' успешно сгенерирован.")
        return "success"

    except Exception as e:
        logging.error(f"Ошибка при генерации табеля ремонтов: {e}", exc_info=True)
        return "error"


def generate_fuel_timesheet(month: int, year: int):
    """
    Генерирует табель учета расхода топлива техники.
    Структура: Тип техники -> Госномер -> расход топлива по дням.
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet:
        logging.error("Не удалось сгенерировать табель топлива: нет подключения к Sheets.")
        return "error"

    report_sheet_name = f"Учет топлива ({month:02d}.{year})"
    logging.info(f"--- Запуск генерации табеля топлива: {report_sheet_name} ---")
    try:
        # --- 1. Подготовка листа ---
        days_in_month = (datetime(year, month + 1, 1) - timedelta(days=1)).day if month != 12 else 31

        try:
            worksheet = spreadsheet.worksheet(report_sheet_name)
            worksheet.clear()
            worksheet.clear_basic_filter()
            worksheet.unmerge_cells(f'A1:ZZ{days_in_month + 10}')
        except gspread.exceptions.WorksheetNotFound:
            worksheet = spreadsheet.add_worksheet(title=report_sheet_name, rows="200", cols="100")
        except Exception as e:
            logging.warning(f"Не удалось полностью очистить лист, но продолжаем: {e}")

        # --- 2. Сбор и подготовка данных ---
        worksheet_handbook = spreadsheet.worksheet("handbook")
        worksheet_raw = spreadsheet.worksheet("raw_data")

        all_vehicles_by_type = defaultdict(list)
        all_vehicles_raw = worksheet_handbook.get("E2:G")
        for row in all_vehicles_raw:
            if row and len(row) > 2 and row[0] and row[2]:
                all_vehicles_by_type[row[2]].append(row[0])

        month_records = []
        for r in worksheet_raw.get_all_records():
            try:
                date_str = r.get('Дата и время записи', '').strip()
                if date_str:
                    record_date = datetime.strptime(date_str.split(' ')[0], '%d.%m.%Y')
                    if record_date.month == month and record_date.year == year:
                        month_records.append(r)
            except (ValueError, IndexError):
                continue

        if not month_records:
            worksheet.update('A1', [['Нет данных за этот период']])
            logging.warning(f"Нет данных для табеля топлива за {month:02d}.{year}.")
            return "success"

        # --- 3. Рисуем шапку ---
        headers1, headers2 = [""], ["Дата"]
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
            headers1.extend([""] * (len(vehicles_in_type) - 1))

            header_merge_requests.append({
                "mergeCells": {
                    "range": {"sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": 1,
                              "startColumnIndex": col_cursor - 1,
                              "endColumnIndex": col_cursor + len(vehicles_in_type) - 1},
                    "mergeType": "MERGE_ALL"
                }
            })

            for gos_nomer in vehicles_in_type:
                headers2.append(gos_nomer)
                col_cursor += 1

        worksheet.batch_update([
            {'range': 'A1', 'values': [headers1]},
            {'range': 'A2', 'values': [headers2]}
        ], value_input_option='USER_ENTERED')

        if header_merge_requests:
            spreadsheet.batch_update({'requests': header_merge_requests})

        # --- 4. Агрегация данных по топливу ---
        # fuel_data[gosnomer][day] = total_fuel
        fuel_data = defaultdict(lambda: defaultdict(float))

        for record in month_records:
            try:
                dt_obj = datetime.strptime(record['Дата и время записи'], '%d.%m.%Y %H:%M:%S')
                day = dt_obj.day
                gos_nomer = record.get('Госномер')
                if not gos_nomer: continue

                fuel = to_float(record.get('Топливо', 0))
                fuel_data[gos_nomer][day] += fuel
            except (ValueError, TypeError, IndexError):
                continue

        # --- 5. Заполнение тела таблицы ---
        body_batch_updates = []
        for day in range(1, days_in_month + 1):
            row_index = day + 2
            row_data = [f"{day:02d}.{month:02d}.{year}"]

            for gos_nomer in all_sorted_vehicles:
                day_fuel = fuel_data[gos_nomer].get(day, 0)
                cell_value = day_fuel if day_fuel > 0 else ""
                row_data.append(cell_value)

            body_batch_updates.append({
                'range': f'A{row_index}:{gspread.utils.rowcol_to_a1(row_index, len(row_data))}',
                'values': [row_data]
            })

        if body_batch_updates:
            worksheet.batch_update(body_batch_updates, value_input_option='USER_ENTERED')

        # --- 6. Итоговая строка ---
        row_after_days = days_in_month + 3
        total_row = ["Итого топлива за месяц"]

        for gos_nomer in all_sorted_vehicles:
            total_fuel = sum(fuel_data[gos_nomer].values())
            total_row.append(f"{total_fuel} л." if total_fuel > 0 else "")

        worksheet.update(f'A{row_after_days}', [total_row], value_input_option='USER_ENTERED')

        # --- 7. Архивация старых отчетов ---
        logging.info("Проверка и удаление старых листов 'Учет топлива'...")
        ARCHIVE_PREFIX = "Учет топлива ("
        three_months_ago = (datetime.now().replace(day=1) - timedelta(days=90)).replace(day=1)

        all_worksheets = spreadsheet.worksheets()

        for worksheet in all_worksheets:
            if worksheet.title.startswith(ARCHIVE_PREFIX) and worksheet.title != report_sheet_name:
                try:
                    date_str = worksheet.title.split('(')[1].split(')')[0]
                    sheet_date = datetime.strptime(f"01.{date_str}", '%d.%m.%Y')

                    if sheet_date.date() < three_months_ago.date():
                        spreadsheet.del_worksheet(worksheet)
                        logging.info(f"Удален старый лист: {worksheet.title}")
                except (ValueError, IndexError) as e:
                    logging.warning(f"Не удалось обработать имя листа '{worksheet.title}' для архивации: {e}")
                    continue

        logging.info(f"Табель учета топлива '{report_sheet_name}' успешно сгенерирован.")
        return "success"

    except Exception as e:
        logging.error(f"Ошибка при генерации табеля топлива: {e}", exc_info=True)
        return "error"