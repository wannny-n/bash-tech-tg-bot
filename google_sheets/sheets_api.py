# Файл: /google_sheets/sheets_api.py (ПОЛНАЯ ВЕРСИЯ)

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


# --- Функции для работы с данными ---

# Файл: /google_sheets/sheets_api.py

# === ПОЛНОСТЬЮ ЗАМЕНИТЕ СТАРУЮ ФУНКЦИЮ add_raw_data_row НА ЭТУ ===
def add_raw_data_row(user_phone: str, report_data: dict, report_date_obj: datetime | None = None,
                     shift: str | None = None):
    """
    Добавляет строку с сырыми данными отчета в лист 'raw_data'.
    Использует переданную дату и смену для формирования фиксированной метки времени.
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet:
        logging.warning("Не могу добавить запись, нет подключения к Google Sheets.")
        return False
    try:
        worksheet = spreadsheet.worksheet("raw_data")

        # === ИЗМЕНЕНИЕ: Логика формирования ФИКСИРОВАННОЙ метки времени ===
        if report_date_obj is None:
            report_date_obj = datetime.now()

        # Устанавливаем фиксированное время для смены
        # Дневная смена - 10:00, ночная - 20:00
        shift_hour = 10 if shift == 'day' else 20

        # Собираем итоговую дату и время
        final_datetime = report_date_obj.replace(hour=shift_hour, minute=0, second=0, microsecond=0)

        # Форматируем в нужный нам вид "ДД.ММ.ГГГГ ЧЧ:ММ:СС"
        report_timestamp_str = final_datetime.strftime('%d.%m.%Y %H:%M:%S')

        row_to_insert = [
            report_timestamp_str,  # <-- НОВАЯ ФИКСИРОВАННАЯ ДАТА И ВРЕМЯ
            user_phone,
            report_data.get('day_type', ''),
            report_data.get('gos_nomer', ''),
            report_data.get('repair_hours', 0),
            report_data.get('work_hours', 0),
            report_data.get('fuel', 0),
            report_data.get('status', '')
        ]
        worksheet.append_row(row_to_insert)
        logging.info(
            f"Данные для {user_phone} за {report_date_obj.strftime('%d.%m.%Y')} ({shift} смена) успешно записаны.")
        return True
    except gspread.exceptions.WorksheetNotFound:
        logging.error("Ошибка: лист с названием 'raw_data' не найден в таблице!")
        return False
    except Exception as e:
        logging.error(f"Произошла ошибка при записи в лист 'raw_data': {e}", exc_info=True)
        return False

# Вспомогательная функция (должна быть в файле)
def normalize_phone(phone: str) -> str:
    """Приводит любой номер телефона к единому формату '7...'."""
    clean_phone = ''.join(filter(str.isdigit, str(phone)))
    if len(clean_phone) == 11 and (clean_phone.startswith('7') or clean_phone.startswith('8')):
        return '7' + clean_phone[1:]
    if len(clean_phone) == 10:
        return '7' + clean_phone
    return clean_phone
# === ПОЛНЫЙ КОД ФУНКЦИИ get_driver_monthly_summary ДЛЯ ЗАМЕНЫ ===

def get_driver_monthly_summary(user_phone: str) -> dict | None:
    """
    Считает итоговую сводку для машиниста за ТЕКУЩИЙ месяц,
    используя его персональную ставку из handbook (с нормализацией номеров).
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet:
        logging.warning(f"Не могу получить сводку для {user_phone}, нет подключения к Google Sheets.")
        return None
    try:
        # --- Блок 1: Сбор и подсчет часов и дней из raw_data ---
        worksheet_raw = spreadsheet.worksheet("raw_data")
        all_records = worksheet_raw.get_all_records()
        current_month, current_year = datetime.now().month, datetime.now().year
        driver_records = []

        # Нормализуем телефон пользователя один раз для поиска
        phone_to_find_normalized = normalize_phone(user_phone)

        for record in all_records:
            phone_from_sheet_raw = record.get('Телефон машиниста', '')
            phone_from_sheet_normalized = normalize_phone(phone_from_sheet_raw)

            if record.get('Дата и время записи') and phone_from_sheet_normalized == phone_to_find_normalized:
                try:
                    record_date = datetime.strptime(record['Дата и время записи'].split(' ')[0], '%d.%m.%Y')
                    if record_date.month == current_month and record_date.year == current_year:
                        driver_records.append(record)
                except (ValueError, TypeError):
                    continue

        if not driver_records:
            return {"worked_hours": 0, "earned_rub": 0, "trip_days": 0, "trip_payment": 0}

        total_work_hours, trip_days = 0, 0
        trip_dates = set()  # Используем set для подсчета уникальных дней

        for record in driver_records:
            total_work_hours += to_float(record.get('Часы работы', 0))
            total_work_hours += to_float(record.get('Часы ремонта', 0))

            day_type, status = record.get('Тип дня', ''), record.get('Статус', '')
            if day_type in ['work', 'repair', 'work_repair'] or status == 'ПО':
                # Добавляем дату в set, чтобы считать только уникальные дни
                date_str = record['Дата и время записи'].split(' ')[0]
                trip_dates.add(date_str)

        trip_days = len(trip_dates)

        # --- Блок 2: Поиск ставки в handbook ---
        rate_per_hour = 400  # Ставка по умолчанию
        logging.info(f"Поиск ставки для нормализованного номера: {phone_to_find_normalized}")

        try:
            worksheet_handbook = spreadsheet.worksheet("handbook")
            driver_data = worksheet_handbook.get("D2:F")  # D:Телефон, E:ФИО, F:Ставка

            found = False
            for row in driver_data:
                if not row or not row[0]: continue

                phone_from_sheet_normalized = normalize_phone(row[0])

                if phone_from_sheet_normalized == phone_to_find_normalized:
                    fetched_rate = to_float(row[2] if len(row) > 2 else '0')
                    if fetched_rate > 0:
                        rate_per_hour = fetched_rate
                        logging.info(f"Найдена ставка для {user_phone}: {rate_per_hour} руб/час.")
                    else:
                        logging.warning(
                            f"Ставка для {user_phone} в handbook равна 0 или пуста, используется ставка по умолчанию.")
                    found = True
                    break

            if not found:
                logging.warning(f"Машинист {user_phone} не найден в handbook, используется ставка по умолчанию.")
        except Exception as e:
            logging.error(f"Ошибка при поиске ставки для {user_phone}: {e}. Используется ставка по умолчанию.",
                          exc_info=True)

        # --- Блок 3: Финальные расчеты ---
        earned_rub = total_work_hours * rate_per_hour
        trip_payment_rate = 700
        trip_payment = trip_days * trip_payment_rate

        return {
            "worked_hours": round(total_work_hours, 2),
            "earned_rub": int(earned_rub),
            "trip_days": trip_days,
            "trip_payment": trip_payment
        }

    except Exception as e:
        logging.error(f"Критическая ошибка при получении сводки для {user_phone}: {e}", exc_info=True)
        return None


# Файл: /google_sheets/sheets_api.py

# === ПОЛНОСТЬЮ ЗАМЕНИТЕ СТАРУЮ ФУНКЦИЮ to_float НА ЭТУ ===
def to_float(value) -> float:
    """
    Надежно преобразует любое значение из Google Sheets в float.
    Обрабатывает строки с запятыми и точками, пустые значения, числа и пробелы-разделители.
    """
    if value is None:
        return 0.0

    str_value = str(value)

    # --- ГЛАВНОЕ ИЗМЕНЕНИЕ ---
    # 1. Удаляем все пробелы (обычные и неразрывные)
    # 2. Меняем запятую на точку
    cleaned_value = str_value.replace(' ', '').replace('\xa0', '').replace(',', '.')

    try:
        return float(cleaned_value)
    except (ValueError, TypeError):
        return 0.0


# === ЗАМЕНИТЕ ЭТУ ФУНКЦИЮ ===
async def update_moto_hours_daily(bot: Bot, mechanic_ids: list[int], admin_ids: list[int]):
    """Основная функция: обновляет моточасы и рассылает уведомления."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet:
        logging.warning("Ежедневное обновление: нет подключения к Google Sheets.")
        return None
    logging.info("--- Запуск ежедневного обновления моточасов ---")
    try:
        worksheet_raw = spreadsheet.worksheet("raw_data")
        all_records = worksheet_raw.get_all_records()
        now, yesterday = datetime.now(), datetime.now() - timedelta(days=1)
        daily_hours = {}
        for record in all_records:
            try:
                record_date = datetime.strptime(record['Дата и время записи'], '%d.%m.%Y %H:%M:%S')
                if yesterday <= record_date <= now:
                    gos_nomer = record.get('Госномер')
                    # ИСПОЛЬЗУЕМ НОВУЮ ФУНКЦИЮ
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
                    # ИСПОЛЬЗУЕМ НОВУЮ ФУНКЦИЮ
                    current_narabotka = to_float(row_data[narabotka_col_idx])
                    hours_to_add = daily_hours[tracker_gos_nomer]
                    new_narabotka = current_narabotka + hours_to_add
                    batch_updates.append({'range': f'B{row_idx}', 'values': [[new_narabotka]]})
                    logging.info(
                        f"Подготовлено обновление для {tracker_gos_nomer}: {current_narabotka} + {hours_to_add} = {new_narabotka}")
            if batch_updates:
                worksheet_tracker.batch_update(batch_updates)
                logging.info("Наработка в 'to_tracker' успешно обновлена.")

        logging.info("--- Проверка статусов ТО и отправка уведомлений ---")
        worksheet_tracker = spreadsheet.worksheet("to_tracker")
        tracker_records = worksheet_tracker.get_all_records()
        notifications_sent = 0
        for record in tracker_records:
            gos_nomer = record.get('Госномер')
            status = record.get('Статус')
            if not status or status.strip().upper() == 'ОК':
                continue
            # ИСПОЛЬЗУЕМ НОВУЮ ФУНКЦИЮ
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


def get_vehicles_for_to() -> list[dict]:
    """
    Возвращает список техники, у которой статус НЕ 'ОК'.
    Используется для построения клавиатуры выбора для механика.
    """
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

def mark_to_as_done(gos_nomer: str, to_type: str, user_full_name: str) -> bool:
    """
    Отмечает ТО как выполненное:
    1. Обновляет 'to_tracker': сбрасывает наработку и ставит новую цель.
    2. Добавляет запись в 'to_history'.
    (Статус обновится сам по формуле в таблице)
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet:
        logging.warning("Не могу отметить ТО, нет подключения.")
        return False

    try:
        # --- 1. Обновляем to_tracker ---
        worksheet_tracker = spreadsheet.worksheet("to_tracker")
        cell = worksheet_tracker.find(gos_nomer, in_column=1)
        if not cell:
            logging.warning(f"Не найден госномер {gos_nomer} в to_tracker для отметки ТО.")
            return False

        next_to_map = {
            "ТО-250": 500, "ТО-500": 750, "ТО-750": 1000,
            "ТО-1000": 2000, "ТО-2000": 250
        }
        next_to_target = next_to_map.get(to_type, 250)

        # Если это ТО-2000, сбрасываем счетчик наработки (колонка B)
        if to_type == "ТО-2000":
            worksheet_tracker.update_cell(cell.row, 2, 0)
            logging.info(f"Сброшена наработка для {gos_nomer} после ТО-2000.")

        # Обновляем ячейку 'Следующее ТО' (колонка C)
        worksheet_tracker.update_cell(cell.row, 3, next_to_target)

        # --- 2. Добавляем запись в to_history ---
        worksheet_history = spreadsheet.worksheet("to_history")
        history_row = [
            datetime.now().strftime('%d.%m.%Y'),
            gos_nomer,
            to_type,
            user_full_name,
            "Выполнено через Telegram-бот"
        ]
        worksheet_history.append_row(history_row)

        logging.info(f"ТО ({to_type}) для {gos_nomer} отмечено. Статус в таблице обновится автоматически.")
        return True

    except Exception as e:
        logging.error(f"Ошибка при отметке ТО для {gos_nomer}: {e}", exc_info=True)
        return False


def add_contragent_object(data: dict) -> bool:
    """Добавляет новую запись о контрагенте/объекте в лист 'contragents_details'."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet:
        logging.warning("Не могу добавить контрагента, нет подключения.")
        return False
    try:
        worksheet = spreadsheet.worksheet("contragents_details")

        # Проверяем, существует ли уже такая связка "госномер-объект"
        all_records = worksheet.get_all_records()
        for record in all_records:
            # Проверяем по новому порядку столбцов
            if record.get('Госномер техники') == data.get('gos_nomer') and \
                    record.get('Объект / Договор') == data.get('object_name'):
                logging.warning(
                    f"Попытка дублирования записи: {data.get('gos_nomer')} уже привязан к объекту {data.get('object_name')}")
                return "duplicate"

        # === ГЛАВНОЕ ИЗМЕНЕНИЕ: Собираем строку в НОВОМ порядке ===
        row_to_insert = [
            data.get('gos_nomer'),
            data.get('contragent_name'),
            data.get('rate'),
            data.get('object_name'),
            "В работе",
            data.get('start_date'),  # <-- НОВАЯ ДАТА НАЧАЛА
            ""  # Дата завершения
        ]
        worksheet.append_row(row_to_insert)
        logging.info(f"Добавлена новая запись в contragents_details: {row_to_insert}")
        return True

    except Exception as e:
        logging.error(f"Ошибка при добавлении контрагента: {e}", exc_info=True)
        return False

def get_active_objects() -> list[dict]:
    """Возвращает список всех объектов со статусом 'В работе'."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return []
    try:
        worksheet = spreadsheet.worksheet("contragents_details")
        all_records = worksheet.get_all_records()

        active_objects = []
        for i, record in enumerate(all_records, start=2):  # start=2, чтобы знать номер строки
            if record.get('Статус') == "В работе":
                record['row_num'] = i  # Добавляем номер строки для будущего обновления
                active_objects.append(record)
        return active_objects
    except Exception as e:
        logging.error(f"Ошибка при получении списка активных объектов: {e}", exc_info=True)
        return []


def close_object(row_num: int) -> bool:
    """Изменяет статус объекта на 'Завершен' и ставит дату завершения."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return False
    try:
        worksheet = spreadsheet.worksheet("contragents_details")
        # Обновляем статус (колонка E)
        worksheet.update_cell(row_num, 5, "Завершен")
        # Ставим дату завершения (колонка E)
        worksheet.update_cell(row_num, 7, datetime.now().strftime('%d.%m.%Y'))
        logging.info(f"Объект в строке {row_num} закрыт.")
        return True
    except Exception as e:
        logging.error(f"Ошибка при закрытии объекта в строке {row_num}: {e}", exc_info=True)
        return False


# Файл: /google_sheets/sheets_api.py

# ... (импорты и все предыдущие функции) ...

# === НАЧАЛА ВСТАВКИ ===

def get_daily_mechanic_summary() -> dict:
    """
    Собирает данные для ежедневной утренней сводки для механика.
    - Количество техники с просроченным ТО.
    - Количество техники, бывшей на ремонте за вчерашний день.
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet:
        return None

    summary = {
        'overdue_to_count': 0,
        'repairing_count': 0
    }

    try:
        # --- 1. Считаем просроченные ТО из to_tracker ---
        worksheet_tracker = spreadsheet.worksheet("to_tracker")
        all_tracker_records = worksheet_tracker.get_all_records()

        overdue_vehicles = set()  # Используем set для уникальности
        for record in all_tracker_records:
            status = record.get('Статус')
            if status == "Просрочено":
                overdue_vehicles.add(record.get('Госномер'))

        summary['overdue_to_count'] = len(overdue_vehicles)

        # --- 2. Считаем технику на ремонте за вчера из raw_data ---
        worksheet_raw = spreadsheet.worksheet("raw_data")
        all_raw_records = worksheet_raw.get_all_records()

        # Определяем вчерашнюю дату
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
                continue  # Пропускаем строки с некорректным форматом даты

        summary['repairing_count'] = len(repairing_vehicles)

        logging.info(f"Собраны данные для утренней сводки: {summary}")
        return summary

    except Exception as e:
        logging.error(f"Ошибка при сборе данных для утренней сводки механика: {e}", exc_info=True)
        return None


# Файл: /google_sheets/sheets_api.py

# ... (импорты и все предыдущие функции) ...

# === НАЧАЛА ВСТАВКИ ===

def get_contragent_summary(contragent_name: str) -> dict | None:
    """
    Получает финансовую сводку по конкретному контрагенту из листа 'contragents_debts'.
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet:
        return None
    try:
        worksheet = spreadsheet.worksheet("contragents_debts")
        # Ищем ячейку с нужным названием контрагента в первом столбце
        cell = worksheet.find(contragent_name, in_column=1)

        if not cell:
            logging.warning(f"Контрагент '{contragent_name}' не найден в листе contragents_debts.")
            # Это может случиться, если менеджер добавил первого контрагента,
            # а в таблице его еще нет. Вернем нулевые значения.
            return {
                'total_realization': 0,
                'total_payment': 0,
                'debt': 0
            }

        # Получаем всю строку с данными
        row_values = worksheet.row_values(cell.row)
        while len(row_values) < 4:
            row_values.append('0')

        summary = {
            'total_realization': to_float(row_values[1]),  # B: Общая реализация
            'total_payment': to_float(row_values[2]),  # C: Сумма оплат
            'debt': to_float(row_values[3])  # D: Дебиторская задолженность
        }
        return summary

    except Exception as e:
        logging.error(f"Ошибка при получении сводки по контрагенту '{contragent_name}': {e}", exc_info=True)
        return None


# Файл: /google_sheets/sheets_api.py
# ... (весь предыдущий код) ...

# === НАЧАЛО ВСТАВКИ ===

def get_all_contragents() -> list[dict]:
    """Возвращает список всех уникальных контрагентов из 'contragents_debts'."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return []
    try:
        worksheet = spreadsheet.worksheet("contragents_debts")
        # Получаем все значения из первого столбца, кроме заголовка
        contragents = worksheet.col_values(1)[1:]

        # Находим строку для каждого контрагента
        all_records = worksheet.get_all_records()
        contragent_list = []
        for i, record in enumerate(all_records, start=2):
            contragent_list.append({
                'name': record.get('Контрагент'),
                'row_num': i
            })
        return contragent_list
    except Exception as e:
        logging.error(f"Ошибка при получении списка контрагентов: {e}", exc_info=True)
        return []


def add_payment(row_num: int, amount: float) -> bool:
    """
    Добавляет (прибавляет) сумму оплаты к существующей в 'contragents_debts'.
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return False
    try:
        worksheet = spreadsheet.worksheet("contragents_debts")
        # Получаем текущее значение в ячейке "Сумма оплат" (колонка C)
        current_payment_str = worksheet.cell(row_num, 3).value or '0'
        current_payment = to_float(current_payment_str)

        # Прибавляем новую сумму
        new_payment = current_payment + amount

        # Обновляем ячейку
        worksheet.update_cell(row_num, 3, new_payment)
        logging.info(f"Обновлена оплата в строке {row_num}. Старое значение: {current_payment}, новое: {new_payment}")
        return True
    except Exception as e:
        logging.error(f"Ошибка при добавлении оплаты в строке {row_num}: {e}", exc_info=True)
        return False


# Файл: /google_sheets/sheets_api.py

# ... (весь предыдущий код) ...

def add_vehicle_to_handbook(data: dict) -> str:
    """Добавляет технику в handbook и to_tracker."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return "error"
    try:
        # 1. Добавляем в handbook
        worksheet_handbook = spreadsheet.worksheet("handbook")
        # Проверяем, не существует ли уже такой госномер
        cell = worksheet_handbook.find(data.get('gos_nomer'), in_column=1)
        if cell:
            return "duplicate"

        # Структура: A:Госномер, B:Модель, C:Норма топлива
        handbook_row = [
            data.get('gos_nomer'),
            data.get('model'),
            to_float(data.get('fuel_norm'))
        ]
        worksheet_handbook.append_row(handbook_row, table_range="A:C")

        # 2. Добавляем в to_tracker
        worksheet_tracker = spreadsheet.worksheet("to_tracker")
        tracker_row = [
            data.get('gos_nomer'),
            0,  # Текущая наработка
            250,  # Следующее ТО
            "",  # Формула (будет авто-растянута)
            ""  # Статус
        ]
        worksheet_tracker.append_row(tracker_row)

        logging.info(f"Добавлена новая техника: {data.get('gos_nomer')}")
        return "success"
    except Exception as e:
        logging.error(f"Ошибка при добавлении техники: {e}", exc_info=True)
        return "error"


# Файл: /google_sheets/sheets_api.py

# === ЗАМЕНИТЕ ЭТУ ФУНКЦИЮ ===
def get_all_drivers_from_handbook() -> list[dict]:
    """Возвращает список машинистов и их ставок из handbook."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return []
    try:
        worksheet = spreadsheet.worksheet("handbook")
        # --- ИЗМЕНЕНИЕ: Читаем из правильного диапазона D:F ---
        driver_data = worksheet.get("D2:F")

        drivers = []
        for i, row in enumerate(driver_data, start=2):
            # Проверяем, что в строке есть хотя бы ФИО
            if not row or (len(row) < 2 or not row[1]):
                continue

            drivers.append({
                'row_num': i,
                'phone': row[0] if len(row) > 0 else '',  # D: Телефон
                'name': row[1] if len(row) > 1 else 'Имя не найдено',  # E: ФИО
                'rate': row[2] if len(row) > 2 else 0  # F: Ставка
            })
        return drivers
    except Exception as e:
        logging.error(f"Ошибка при получении списка машинистов из handbook: {e}", exc_info=True)
        return []


# Файл: /google_sheets/sheets_api.py

# === ЗАМЕНИТЕ ЭТУ ФУНКЦИЮ ===
def update_driver_rate(row_num: int, new_rate: float) -> bool:
    """Обновляет часовую ставку машиниста в handbook."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return False
    try:
        worksheet = spreadsheet.worksheet("handbook")
        # --- ИЗМЕНЕНИЕ: Обновляем 6-й столбец (F) ---
        worksheet.update_cell(row_num, 6, new_rate)
        logging.info(f"Обновлена ставка в строке {row_num} на {new_rate}")
        return True
    except Exception as e:
        logging.error(f"Ошибка при обновлении ставки: {e}", exc_info=True)
        return False


# Файл: /google_sheets/sheets_api.py

# ... (импорты и все предыдущие функции) ...

# === НАЧАЛА ВСТАВКИ ===

# Файл: /google_sheets/sheets_api.py (только измененная функция)

# ... (весь код до этой функции остается БЕЗ ИЗМЕНЕНИЙ) ...

# === ПОЛНОСТЬЮ ЗАМЕНИТЕ СТАРУЮ ФУНКЦИЮ НА ЭТУ ===
def generate_daily_report() -> list | None:
    """
    Формирует ежедневный отчет и ВОЗВРАЩАЕТ его данные для отправки в Telegram.
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet:
        logging.error("Ежедневный отчет: не удалось подключиться к Google Sheets.")
        return None

    logging.info("--- Запуск формирования ежедневного отчета ---")
    try:
        # --- 1. Сбор и агрегация данных за вчера ---
        worksheet_raw = spreadsheet.worksheet("raw_data")
        all_raw_records = worksheet_raw.get_all_records()

        yesterday_date_str = (datetime.now() - timedelta(days=1)).strftime('%d.%m.%Y')
        logging.info(f"Собираем данные для отчета за {yesterday_date_str}")

        report_data = {}

        for record in all_raw_records:
            record_date_str = record.get('Дата и время записи', '').split(' ')[0]

            if record_date_str == yesterday_date_str:
                gos_nomer = record.get('Госномер')
                if not gos_nomer:
                    continue

                if gos_nomer not in report_data:
                    report_data[gos_nomer] = {
                        'status': 'Неизвестно',
                        'hours': 0,
                        'driver_phone': record.get('Телефон машиниста')
                    }

                work_hours = to_float(record.get('Часы работы', 0))
                repair_hours = to_float(record.get('Часы ремонта', 0))
                report_data[gos_nomer]['hours'] += work_hours + repair_hours

                day_type = record.get('Тип дня')
                current_status = report_data[gos_nomer]['status']

                if day_type in ['work', 'work_repair']:
                    report_data[gos_nomer]['status'] = 'Работа'
                elif day_type == 'repair' and current_status != 'Работа':
                    report_data[gos_nomer]['status'] = 'Ремонт'
                elif day_type == 'downtime' and current_status not in ['Работа', 'Ремонт']:
                    status = record.get('Статус')
                    report_data[gos_nomer]['status'] = 'Простой' if status == 'П' else 'Простой на объекте'

        if not report_data:
            logging.info("Данных за вчерашний день для формирования отчета не найдено.")
            worksheet_report = spreadsheet.worksheet("Daily Report")
            worksheet_report.clear()
            worksheet_report.update('A1', [['Госномер', 'Статус за вчера', 'Отработано часов', 'Машинист']])
            return []  # Возвращаем пустой список, а не True

        # --- 2. Получаем ФИО машинистов из handbook ---
        worksheet_handbook = spreadsheet.worksheet("handbook")
        # D:Телефон, E:ФИО
        driver_mapping = {str(row[0]).replace('+', ''): row[1] for row in worksheet_handbook.get("D2:E")}

        # --- 3. Формируем итоговые данные ---
        final_report_rows = [['Госномер', 'Статус за вчера', 'Отработано часов', 'Машинист']]

        for gos_nomer, data in report_data.items():
            driver_phone_raw = data.get('driver_phone')
            driver_phone_clean = str(driver_phone_raw).replace('+', '')
            driver_fio = driver_mapping.get(driver_phone_clean, str(driver_phone_raw))

            final_report_rows.append([
                gos_nomer,
                data['status'],
                data['hours'],
                driver_fio
            ])

        # Записываем в таблицу
        worksheet_report = spreadsheet.worksheet("Daily Report")
        worksheet_report.clear()
        worksheet_report.update('A1', final_report_rows)

        logging.info(f"Ежедневный отчет успешно сформирован. Обработано {len(final_report_rows) - 1} ед. техники.")

        # Возвращаем данные отчета (список списков, без заголовка)
        return final_report_rows[1:]

    except Exception as e:
        logging.error(f"Ошибка при формировании ежедневного отчета: {e}", exc_info=True)
        return None


# === КОНЕЦ ВСТАВКИ ===


# Файл: /google_sheets/sheets_api.py

# === ЗАМЕНИТЕ ЭТУ ФУНКЦИЮ ===
def add_driver_to_handbook(data: dict) -> str:
    """Добавляет нового машиниста в handbook."""
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return "error"
    try:
        worksheet = spreadsheet.worksheet("handbook")

        # --- ИЗМЕНЕНИЕ: Ищем телефон в 4-м столбце (D) ---
        phone_list = worksheet.col_values(4)
        if data.get('phone') in phone_list:
            return "duplicate"

        next_free_row = len(phone_list) + 1

        # --- ИЗМЕНЕНИЕ: Обновляем правильный диапазон D:F ---
        worksheet.update(
            f'D{next_free_row}:F{next_free_row}',
            [[
                data.get('phone'),
                data.get('fio'),
                to_float(data.get('rate'))
            ]]
        )

        logging.info(f"Добавлен новый машинист: {data.get('fio')}")
        return "success"
    except Exception as e:
        logging.error(f"Ошибка при добавлении машиниста: {e}", exc_info=True)
        return "error"


# Файл: /google_sheets/sheets_api.py

# ... (импорты и все предыдущие функции) ...

# === НАЧАЛА ВСТАВКИ ===

# Файл: /google_sheets/sheets_api.py

# === ПОЛНОСТЬЮ ЗАМЕНИТЕ СТАРУЮ ФУНКЦИЮ НА ЭТУ ===
def generate_weekly_trip_report():
    """
    Формирует еженедельный отчет по командировочным.
    1. Собирает данные из raw_data за прошедшую неделю (Пн-Вс).
    2. Считает командировочные дни для каждого машиниста.
    3. Записывает результат в лист 'commandirovochnye'.
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet:
        logging.error("Отчет по командировочным: не удалось подключиться к Google Sheets.")
        return False

    logging.info("--- Запуск формирования еженедельного отчета по командировочным ---")
    try:
        # --- 1. Определяем период (прошедшая неделя с понедельника по воскресенье) ---
        today = datetime.now()
        start_of_last_week = today - timedelta(days=today.weekday() + 7)
        end_of_last_week = start_of_last_week + timedelta(days=6)

        period_str = f"{start_of_last_week.strftime('%d.%m.%Y')} - {end_of_last_week.strftime('%d.%m.%Y')}"
        logging.info(f"Отчетный период: {period_str}")

        # --- 2. Сбор и агрегация данных ---
        worksheet_raw = spreadsheet.worksheet("raw_data")
        all_raw_records = worksheet_raw.get_all_records()

        trip_days_data = {}

        for record in all_raw_records:
            try:
                record_date = datetime.strptime(record.get('Дата и время записи', '').split(' ')[0], '%d.%m.%Y')

                if start_of_last_week <= record_date <= end_of_last_week:
                    day_type = record.get('Тип дня')
                    status = record.get('Статус')

                    if day_type in ['work', 'repair', 'work_repair'] or status == 'ПО':
                        phone = str(record.get('Телефон машиниста')).replace('+', '')
                        date_str = record_date.strftime('%Y-%m-%d')

                        trip_days_data.setdefault(phone, set())
                        trip_days_data[phone].add(date_str)

            except (ValueError, TypeError):
                continue

        if not trip_days_data:
            logging.info("За прошедшую неделю нет данных для отчета по командировочным.")
            return True

        # --- 3. Получаем ФИО машинистов ---
        worksheet_handbook = spreadsheet.worksheet("handbook")
        driver_mapping = {str(row[0]).replace('+', ''): row[1] for row in worksheet_handbook.get("D2:E")}

        # --- 4. Формируем и записываем отчет ---
        worksheet_report = spreadsheet.worksheet("commandirovochnye")

        # === ИСПРАВЛЕНИЕ ЗДЕСЬ: Правильная очистка листа ===
        # Получаем количество строк на листе
        row_count = len(worksheet_report.get_all_values())
        if row_count > 1:
            # Удаляем все строки, начиная со второй и до конца
            worksheet_report.delete_rows(2, row_count)
            logging.info(f"Очищено {row_count - 1} строк из старого отчета по командировочным.")

        final_report_rows = []
        trip_rate = 700

        for phone, dates in trip_days_data.items():
            days_count = len(dates)
            payment_amount = days_count * trip_rate
            driver_fio = driver_mapping.get(phone, f"Телефон: +{phone}")

            final_report_rows.append([
                period_str,
                f"+{phone}",
                driver_fio,
                days_count,
                payment_amount
            ])

        if final_report_rows:
            final_report_rows.sort(key=lambda x: x[2])
            # Добавляем новые строки в конец (после шапки)
            worksheet_report.append_rows(final_report_rows, table_range='A2')
            logging.info("Еженедельный отчет по командировочным успешно сформирован.")

        return True

    except Exception as e:
        logging.error(f"Ошибка при формировании отчета по командировочным: {e}", exc_info=True)
        return False