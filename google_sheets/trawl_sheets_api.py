
from datetime import datetime, timedelta
import logging
from .sheets_api import get_spreadsheet, normalize_phone, to_float

RATES = {
    'total_mileage': 12, 'oversized_mileage': 80, 'city_trips': 3000,
    'double_trips': 5000, 'loadings': 2000, 'unloadings': 2000, 'repair_hours': 350
}
TRAWL_REPORTS_SHEET_NAME = "Ежедневные отчеты (Трал)"
MAINTENANCE_SHEET_NAME = "ТО Тралов"
DRIVER_HANDBOOK_SHEET_NAME = "handbook"
OVERSIZED_PAYMENTS_SHEET_NAME = "Выплаты за негабарит"


# google_sheets/trawl_sheets_api.py

async def update_oversized_payment(spreadsheet, driver_fio: str, report_date_obj: datetime, oversized_mileage: float):
    """
    Обновляет или создает запись о выплате за негабарит для текущей недели.
    """
    if oversized_mileage <= 0:
        return  # Если негабарита не было, ничего не делаем

    try:
        worksheet = spreadsheet.worksheet(OVERSIZED_PAYMENTS_SHEET_NAME)

        # 1. Рассчитываем сумму и определяем недельный период
        payment = oversized_mileage * RATES['oversized_mileage']
        start_of_week = report_date_obj - timedelta(days=report_date_obj.weekday())
        end_of_week = start_of_week + timedelta(days=6)
        period_str = f"{start_of_week.strftime('%d.%m.%Y')} - {end_of_week.strftime('%d.%m.%Y')}"

        # 2. Ищем существующую строку для этого водителя и этой недели
        all_records = worksheet.get_all_records()
        row_to_update = None
        row_index = 0

        for i, record in enumerate(all_records, start=2):  # start=2, т.к. нумерация с 1 + шапка
            if record.get("Недельный период") == period_str and record.get("Водитель") == driver_fio:
                row_to_update = record
                row_index = i
                break

        # 3. Обновляем или создаем запись
        if row_to_update:
            # Строка найдена, прибавляем сумму
            current_payment = to_float(row_to_update.get("Сумма негабаритной оплаты", 0))
            new_payment = current_payment + payment
            # Обновляем ячейку в 3-м столбце (С)
            worksheet.update_cell(row_index, 3, new_payment)
            logging.info(
                f"Обновлена выплата за негабарит для {driver_fio} за неделю {period_str}. Новая сумма: {new_payment}")
        else:
            # Строка не найдена, создаем новую
            new_row = [
                period_str,
                driver_fio,
                payment,
                "Не выплачено"
            ]
            worksheet.append_row(new_row, value_input_option='USER_ENTERED')
            logging.info(f"Создана новая запись о выплате за негабарит для {driver_fio} на сумму {payment}")

    except Exception as e:
        logging.error(f"Ошибка при обновлении отчета по негабариту: {e}", exc_info=True)


# google_sheets/trawl_sheets_api.py


def find_duplicate_report_row(worksheet, driver_fio: str, report_date_obj: datetime) -> tuple[int, dict | None]:
    """
    Ищет дубликат отчета.
    Возвращает кортеж: (номер_строки_для_удаления, данные_старой_записи).
    Если дубликат не найден, возвращает (-1, None).
    """
    try:
        all_records = worksheet.get_all_records()
        report_date_str = report_date_obj.strftime('%d.%m.%Y')

        # Идем по таблице с конца, чтобы найти самый свежий дубликат
        for i in range(len(all_records) - 1, -1, -1):
            record = all_records[i]
            record_driver = record.get("Водитель")
            record_date_str_from_sheet = record.get("Дата", "").split(" ")[0]

            if record_driver == driver_fio and record_date_str_from_sheet == report_date_str:
                row_to_delete = i + 2  # +2, т.к. get_all_records() не считает шапку, а нумерация gspread с 1
                logging.info(
                    f"Найден дубликат отчета для {driver_fio} за {report_date_str} в строке {row_to_delete}. Он будет перезаписан.")
                return row_to_delete, record

        return -1, None
    except Exception as e:
        logging.error(f"Ошибка при поиске дубликата отчета: {e}", exc_info=True)
        return -1, None


async def update_oversized_payment(spreadsheet, driver_fio: str, report_date_obj: datetime, oversized_mileage: float,
                                   old_oversized_mileage: float = 0):
    """
    Обновляет или создает запись о выплате за негабарит.
    Учитывает старое значение для корректной перезаписи.
    """
    if oversized_mileage <= 0 and old_oversized_mileage <= 0:
        return

    try:
        worksheet = spreadsheet.worksheet(OVERSIZED_PAYMENTS_SHEET_NAME)

        # Рассчитываем дельту (разницу)
        new_payment = oversized_mileage * RATES['oversized_mileage']
        old_payment = old_oversized_mileage * RATES['oversized_mileage']
        payment_delta = new_payment - old_payment

        start_of_week = report_date_obj - timedelta(days=report_date_obj.weekday())
        end_of_week = start_of_week + timedelta(days=6)
        period_str = f"{start_of_week.strftime('%d.%m.%Y')} - {end_of_week.strftime('%d.%m.%Y')}"

        all_records = worksheet.get_all_records()
        row_to_update_index = -1
        current_payment = 0

        for i, record in enumerate(all_records, start=2):
            if record.get("Недельный период") == period_str and record.get("Водитель") == driver_fio:
                row_to_update_index = i
                current_payment = to_float(record.get("Сумма негабаритной оплаты", 0))
                break

        if row_to_update_index != -1:
            # Строка найдена, обновляем сумму на дельту
            final_payment = current_payment + payment_delta
            worksheet.update_cell(row_to_update_index, 3, final_payment)
        elif payment_delta > 0:
            # Строка не найдена и есть что добавлять, создаем новую
            new_row = [period_str, driver_fio, payment_delta, "Не выплачено"]
            worksheet.append_row(new_row, value_input_option='USER_ENTERED')

    except Exception as e:
        logging.error(f"Ошибка при обновлении отчета по негабариту: {e}", exc_info=True)


async def save_trawl_daily_report(user_phone: str, data: dict) -> tuple[bool, dict]:
    """
    Сохраняет отчет, ПЕРЕЗАПИСЫВАЯ дубликаты.
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet:
        return False, {'status': 'error', 'message': 'Ошибка подключения к Google Таблицам.'}

    try:
        report_date_obj = data.get('report_date_obj')

        # 1. Получаем ФИО водителя
        worksheet_handbook = spreadsheet.worksheet(DRIVER_HANDBOOK_SHEET_NAME)
        # ... (код получения ФИО без изменений)
        driver_fio = "Не найден"
        for row in worksheet_handbook.get("I:J"):
            if len(row) > 1 and normalize_phone(row[0]) == normalize_phone(user_phone):
                driver_fio = row[1]
                break

        # 2. Ищем дубликат
        worksheet_reports = spreadsheet.worksheet(TRAWL_REPORTS_SHEET_NAME)
        row_to_delete, old_record = find_duplicate_report_row(worksheet_reports, driver_fio, report_date_obj)

        old_oversized_mileage = 0
        if row_to_delete != -1:
            # Если дубликат найден, удаляем старую строку
            worksheet_reports.delete_rows(row_to_delete)
            # Запоминаем старое значение негабарита для коррекции
            old_oversized_mileage = to_float(old_record.get('Пробег негабарита', 0))

        # 3. Форматируем дату и время (как и раньше)
        shift_hour = 10 if data.get('shift') == 'day' else 20
        final_datetime = report_date_obj.replace(hour=shift_hour, minute=0, second=0, microsecond=0)
        report_timestamp_str = final_datetime.strftime('%d.%m.%Y %H:%M:%S')

        # 4. Подготовка новой строки для записи
        new_row_main_report = [
            report_timestamp_str, driver_fio, data.get('truck_model'),
            data.get('total_mileage', 0), data.get('oversized_mileage', 0),
            data.get('city_trips', 0), data.get('double_trips', 0),
            data.get('loadings', 0), data.get('unloadings', 0),
            data.get('repair_hours', 0),
        ]

        # 5. Добавляем новую строку (старая уже удалена)
        worksheet_reports.append_row(new_row_main_report, value_input_option='USER_ENTERED')

        # 6. Обновляем отчет по негабариту, передавая и старое, и новое значение
        await update_oversized_payment(
            spreadsheet, driver_fio, report_date_obj,
            to_float(data.get('oversized_mileage', 0)),
            old_oversized_mileage
        )

        # 7. Обновление пробега для ТО
        # ВАЖНО: нужно скорректировать пробег, вычтя старое значение
        total_mileage_delta = to_float(data.get('total_mileage', 0)) - to_float(
            old_record.get('Общий пробег', 0) if old_record else 0)

        notification_data = await update_truck_mileage(
            spreadsheet, data.get('truck_model'),
            total_mileage_delta  # Передаем только разницу в пробеге
        )

        return True, notification_data

    except Exception as e:
        logging.error(f"Ошибка при сохранении/перезаписи отчета трала: {e}", exc_info=True)
        return False, {'status': 'error', 'message': str(e)}


# ... (остальные функции остаются без изменений)
async def update_truck_mileage(spreadsheet, truck_model: str, daily_mileage: int) -> dict:
    """
    Обновляет "Текущий пробег" и возвращает СЛОВАРЬ с информацией для уведомления.
    """
    try:
        worksheet_maintenance = spreadsheet.worksheet(MAINTENANCE_SHEET_NAME)
        cell = worksheet_maintenance.find(truck_model, in_column=1)

        if not cell:
            return {'status': 'ok', 'message': f"Модель '{truck_model}' не найдена в листе ТО. Пробег не обновлен."}

        row_index = cell.row
        # B: Текущий пробег (индекс 2)
        current_total_mileage_str = worksheet_maintenance.cell(row_index, 2).value
        new_total_mileage = to_float(current_total_mileage_str) + daily_mileage
        worksheet_maintenance.update_cell(row_index, 2, new_total_mileage)

        # D: Пробег на момент ТО (индекс 4)
        mileage_at_to_str = worksheet_maintenance.cell(row_index, 4).value
        mileage_at_to = to_float(mileage_at_to_str)

        # Считаем пробег с момента ТО
        mileage_since_to = new_total_mileage - mileage_at_to

        # Проверяем на необходимость уведомлений
        remaining = 10000 - mileage_since_to

        if mileage_since_to >= 11000:  # Критическая просрочка > 1000 км
            return {'status': 'critical', 'model': truck_model, 'overdue_by': mileage_since_to - 10000}
        elif mileage_since_to >= 10000:  # Обычная просрочка
            return {'status': 'overdue', 'model': truck_model, 'overdue_by': mileage_since_to - 10000}
        elif mileage_since_to >= 9000:  # Предупреждение
            return {'status': 'warning', 'model': truck_model, 'remaining': remaining}
        else:  # Все в порядке
            return {'status': 'ok',
                    'message': f"Пробег грузовика {truck_model} обновлен. До ТО осталось ~{int(remaining)} км."}

    except Exception as e:
        logging.error(f"Ошибка при обновлении пробега трала {truck_model}: {e}", exc_info=True)
        return {'status': 'error', 'message': f"Ошибка при обновлении пробега грузовика {truck_model}."}


# ... (остальные функции, например, mark_trawl_to_as_done_manual, остаются без изменений)
# google_sheets/trawl_sheets_api.py
async def mark_trawl_to_as_done_manual(truck_model: str, to_date: str, to_mileage: int) -> bool:
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return False
    try:
        worksheet = spreadsheet.worksheet("ТО Тралов")
        cell = worksheet.find(truck_model, in_column=1)
        if not cell: return False
        row_index = cell.row
        worksheet.update_cell(row_index, 3, to_date)
        worksheet.update_cell(row_index, 4, to_mileage)
        logging.info(f"ТО для трала {truck_model} отмечено вручную. Пробег: {to_mileage}, дата: {to_date}.")
        return True
    except Exception as e:
        logging.error(f"Ошибка при ручной отметке ТО для трала {truck_model}: {e}", exc_info=True)
        return False


# google_sheets/trawl_sheets_api.py
# ... (весь ваш существующий код в файле) ...

async def check_trawl_maintenance_status() -> list[dict]:
    """
    Проверяет статус ТО для всех тралов в таблице 'ТО Тралов'.
    Возвращает список словарей с грузовиками, требующими внимания.
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet:
        logging.error("Проверка ТО тралов: нет подключения к Google Sheets.")
        return []

    trucks_with_issues = []
    try:
        worksheet = spreadsheet.worksheet("ТО Тралов")
        # get_all_records() удобнее, чем get_all_values(), т.к. работает с заголовками
        all_records = worksheet.get_all_records()

        for record in all_records:
            # Используем .get() для безопасного доступа к данным
            model = record.get("Автомобиль")
            if not model:
                continue

            current_mileage = to_float(record.get("Текущий пробег", 0))
            mileage_at_to = to_float(record.get("Пробег на момент ТО", 0))

            mileage_since_to = current_mileage - mileage_at_to

            # Определяем статус на основе пробега с момента ТО
            if mileage_since_to >= 11000:
                trucks_with_issues.append({
                    'status': 'critical',
                    'model': model,
                    'overdue_by': mileage_since_to - 10000
                })
            elif mileage_since_to >= 10000:
                trucks_with_issues.append({
                    'status': 'overdue',
                    'model': model,
                    'overdue_by': mileage_since_to - 10000
                })
            elif mileage_since_to >= 9000:
                trucks_with_issues.append({
                    'status': 'warning',
                    'model': model,
                    'remaining': 10000 - mileage_since_to
                })

        logging.info(f"Проверка ТО тралов завершена. Найдено проблем: {len(trucks_with_issues)}")
        return trucks_with_issues

    except Exception as e:
        logging.error(f"Ошибка при проверке статуса ТО тралов: {e}", exc_info=True)
        return []


# google_sheets/trawl_sheets_api.py

# ... (весь ваш существующий код) ...

def get_trawl_driver_monthly_summary(driver_fio: str) -> dict | None:
    """
    Собирает и рассчитывает итоговую сводку по ЗП для водителя трала за текущий месяц.
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return None

    try:
        worksheet_reports = spreadsheet.worksheet(TRAWL_REPORTS_SHEET_NAME)
        all_reports = worksheet_reports.get_all_records()

        current_month = datetime.now().month
        current_year = datetime.now().year

        # 1. Собираем все данные из ежедневных отчетов за текущий месяц
        total_payment_main = 0
        total_payment_oversized = 0

        for record in all_reports:
            try:
                record_date = datetime.strptime(record.get('Дата', '').split(' ')[0], '%d.%m.%Y')
                if record.get(
                        'Водитель') == driver_fio and record_date.month == current_month and record_date.year == current_year:
                    # Суммируем основную оплату (она теперь считается формулой в таблице)
                    total_payment_main += to_float(record.get('Сумма к оплате', 0))

                    # Отдельно считаем и суммируем негабарит, так как он не входит в "Сумму к оплате"
                    oversized_mileage = to_float(record.get('Пробег негабарита', 0))
                    total_payment_oversized += oversized_mileage * RATES['oversized_mileage']

            except (ValueError, TypeError):
                continue

        # 2. Узнаем, сколько негабаритных было выплачено в этом месяце
        worksheet_oversized = spreadsheet.worksheet(OVERSIZED_PAYMENTS_SHEET_NAME)
        all_oversized_payments = worksheet_oversized.get_all_records()

        total_paid_oversized = 0
        for payment_record in all_oversized_payments:
            try:
                # Проверяем, что запись относится к текущему месяцу и водителю
                period_end_date = datetime.strptime(payment_record.get('Недельный период', '').split(' - ')[1],
                                                    '%d.%m.%Y')
                if (payment_record.get('Водитель') == driver_fio and
                        payment_record.get('Статус выплаты') == 'Выплачено' and
                        period_end_date.month == current_month and
                        period_end_date.year == current_year):
                    total_paid_oversized += to_float(payment_record.get('Сумма негабаритной оплаты', 0))
            except (ValueError, TypeError, IndexError):
                continue

        # 3. Формируем итоговый словарь
        balance_oversized = total_payment_oversized - total_paid_oversized

        return {
            "main_payment": total_payment_main,
            "oversized_accrued": total_payment_oversized,
            "oversized_paid": total_paid_oversized,
            "oversized_balance": balance_oversized,
            "total_earned": total_payment_main + total_payment_oversized
        }

    except Exception as e:
        logging.error(f"Ошибка при получении сводки для водителя трала {driver_fio}: {e}", exc_info=True)
        return None

# google_sheets/trawl_sheets_api.py
# ... (весь ваш существующий код) ...

# === НОВЫЕ ФУНКЦИИ ДЛЯ БУХГАЛТЕРА (ОПЛАТА НЕГАБАРИТА) ===

def get_unpaid_oversized_periods() -> list[dict]:
    """
    Возвращает список уникальных недельных периодов, где есть неоплаченные записи.
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return []
    try:
        worksheet = spreadsheet.worksheet(OVERSIZED_PAYMENTS_SHEET_NAME)
        all_records = worksheet.get_all_records()
        unpaid_periods = set()

        for record in all_records:
            if record.get('Статус выплаты') == 'Не выплачено':
                unpaid_periods.add(record.get('Недельный период'))

        # Сортируем периоды по дате начала для удобства
        sorted_periods = sorted(
            list(unpaid_periods),
            key=lambda p: datetime.strptime(p.split(' - ')[0], '%d.%m.%Y')
        )
        return [{'period': p} for p in sorted_periods]
    except Exception as e:
        logging.error(f"Ошибка при получении неоплаченных периодов по негабариту: {e}", exc_info=True)
        return []


def get_unpaid_drivers_for_oversized_period(period_str: str) -> list[dict]:
    """
    Возвращает список неоплаченных водителей и сумм за конкретный период негабарита.
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return []
    try:
        worksheet = spreadsheet.worksheet(OVERSIZED_PAYMENTS_SHEET_NAME)
        all_values = worksheet.get_all_values() # Используем get_all_values для получения номера строки
        drivers = []
        for i, row in enumerate(all_values, start=1):
            # Проверяем, что в строке достаточно данных и она соответствует условиям
            if len(row) >= 4 and row[0] == period_str and row[3] == 'Не выплачено':
                drivers.append({
                    'row_num': i,
                    'fio': row[1],
                    'payment': row[2]
                })
        return drivers
    except Exception as e:
        logging.error(f"Ошибка при получении водителей для периода негабарита '{period_str}': {e}", exc_info=True)
        return []


def mark_oversized_payment_as_paid(row_num: int) -> bool:
    """
    Устанавливает статус "Выплачено" для указанной строки в отчете по негабариту.
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet: return False
    try:
        worksheet = spreadsheet.worksheet(OVERSIZED_PAYMENTS_SHEET_NAME)
        # D - 4-й столбец "Статус выплаты"
        worksheet.update_cell(row_num, 4, "Выплачено")
        logging.info(f"В отчете по негабариту строка {row_num} отмечена как 'Выплачено'.")
        return True
    except Exception as e:
        logging.error(f"Ошибка при установке статуса 'Выплачено' для негабарита в строке {row_num}: {e}", exc_info=True)
        return False