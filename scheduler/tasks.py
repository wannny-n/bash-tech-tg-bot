# Файл: /scheduler/tasks.py (ФИНАЛЬНАЯ ПОЛНАЯ ВЕРСИЯ)

import logging
import asyncio
from datetime import datetime, timedelta
from aiogram import Bot
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from dateutil.relativedelta import relativedelta

from google_sheets.trawl_sheets_api import check_trawl_maintenance_status # <-- ДОБАВИТЬ
# Импортируем ВСЕ нужные нам функции из sheets_api
from google_sheets.sheets_api import (
    update_moto_hours_daily,
    get_daily_mechanic_summary,
    generate_morning_protocol,
    generate_weekly_trip_report,
    check_long_downtime,
    generate_salary_report,
    generate_salary_report_v3,
    generate_tech_timesheet,
    generate_line_report,  # <-- НАШ НОВЫЙ ОТЧЕТ
    check_driver_inactivity, update_trip_payment_report, recalculate_all_raw_data, generate_tech_condition_timesheet,
    generate_repair_timesheet, generate_fuel_timesheet
)
from db.database import get_user_ids_by_role, get_user_by_phone
from keyboards.inline import get_driver_availability_keyboard


# --- ЗАДАЧА 1: Вечернее обновление наработки и точечные уведомления о ТО ---
async def scheduled_job_wrapper(bot: Bot):
    logging.info("Плановая задача: поиск адресатов и запуск обновления наработки...")
    mechanic_ids = get_user_ids_by_role('Механик')
    admin_ids = get_user_ids_by_role('Админ')
    if not mechanic_ids:
        logging.warning("Плановая задача: не найдено механиков для отправки уведомлений.")
    result = await update_moto_hours_daily(bot=bot, mechanic_ids=mechanic_ids, admin_ids=admin_ids)
    logging.info(f"Плановая задача обновления наработки завершена. Результат: {result}")


# --- ЗАДАЧА 2: Утренняя сводка для механика ---
async def morning_summary_job_wrapper(bot: Bot):
    logging.info("Плановая задача: утренняя сводка для механика.")
    mechanic_ids = get_user_ids_by_role('Механик')
    if not mechanic_ids:
        logging.warning("Утренняя сводка: не найдено механиков.")
        return
    loop = asyncio.get_event_loop()
    summary_data = await loop.run_in_executor(None, get_daily_mechanic_summary)
    if summary_data:
        overdue = summary_data.get('overdue_to_count', 0)
        repairing = summary_data.get('repairing_count', 0)
        message_text = (f"<b>Доброе утро! Сводка на сегодняшний день:</b>\n\n"
                        f"  - <b>Просрочено ТО:</b> {overdue} ед. {'Просьба принять меры!' if overdue > 0 else ''}\n"
                        f"  - <b>На ремонте (вчера):</b> {repairing} ед. {'Назначьте ответственных.' if repairing > 0 else ''}\n\n"
                        f"Для работы с ТО используйте кнопки ниже.")
        for user_id in mechanic_ids:
            try:
                await bot.send_message(user_id, message_text)
            except Exception as e:
                logging.warning(f"Не удалось отправить утреннюю сводку механику ({user_id}): {e}")
        logging.info(f"Утренняя сводка отправлена {len(mechanic_ids)} механикам.")
    else:
        logging.error("Не удалось собрать данные для утренней сводки.")


# --- ЗАДАЧА 3: Утренние отчеты (Протокол + На линии) ---
async def daily_report_job_wrapper(bot: Bot):
    """
    Обертка для всех утренних отчетов.
    """
    logging.info("Выполняется плановая задача: утренние отчеты.")
    loop = asyncio.get_event_loop()

    # Определяем текущий месяц и год
    now = datetime.now()
    month = now.month
    year = now.year

    # Последовательно запускаем все тяжелые функции генерации
    await loop.run_in_executor(None, check_long_downtime)
    # Передаем нужные аргументы в generate_line_report
    await loop.run_in_executor(None, generate_line_report, month, year)

    # Генерируем "Протокол совещания" и отправляем его, как и раньше
    report_data = await loop.run_in_executor(None, generate_morning_protocol)

    admin_ids = get_user_ids_by_role('Админ')
    if not admin_ids:
        logging.warning("Утренний протокол: не найдено админов для отправки.")
        return

    if report_data is not None:
        yesterday_date_str = (datetime.now() - timedelta(days=1)).strftime('%d.%m.%Y')
        if not report_data:
            message_text = f"📊 <b>Ежедневный отчет за {yesterday_date_str}</b>\n\nЗа вчерашний день не было активности техники."
        else:
            message_text = f"📊 <b>Протокол совещания на {datetime.now().strftime('%d.%m.%Y')}</b> успешно сформирован в Google Таблице."
            status_counts = {}
            for row in report_data:
                status = row[1]
                status_counts[status] = status_counts.get(status, 0) + 1
            if status_counts:
                summary_lines = [f"  - {status}: {count} шт." for status, count in status_counts.items()]
                message_text += "\n\n<b>Краткая сводка:</b>\n" + "\n".join(summary_lines)

        for admin_id in admin_ids:
            try:
                await bot.send_message(admin_id, message_text)
            except Exception as e:
                logging.warning(f"Не удалось отправить уведомление о протоколе админу ({admin_id}): {e}")
        logging.info("Уведомление об утреннем протоколе успешно отправлено.")
    else:
        logging.error("Не удалось сформировать утренний протокол.")

# --- ЗАДАЧА 4: Еженедельный отчет по командировочным ---
def weekly_trip_report_job_wrapper():
    logging.info("Плановая задача: формирование отчета по командировочным.")
    generate_weekly_trip_report()
    logging.info("Задача формирования отчета по командировочным завершена.")


# --- ЗАДАЧА 5: Ежедневное напоминание машинистам ---
async def daily_reminder_job_wrapper(bot: Bot):
    logging.info("Плановая задача: напоминание машинистам.")
    driver_ids = get_user_ids_by_role('Машинист')
    if not driver_ids:
        logging.info("Напоминание: не найдено машинистов.")
        return
    message_text = ("👋 Добрый вечер! Напоминаем о необходимости сдать ежедневный отчет.\n\n"
                    "Пожалуйста, нажмите на кнопку '📝 Сдать отчет' в меню.")
    sent_count = 0
    for user_id in driver_ids:
        try:
            await bot.send_message(user_id, message_text)
            sent_count += 1
        except Exception as e:
            logging.warning(f"Не удалось отправить напоминание машинисту ({user_id}): {e}")
    logging.info(f"Напоминания отправлены {sent_count} из {len(driver_ids)} машинистов.")


async def update_all_monthly_reports():
    """
    Ежедневно обновляет все месячные отчеты (ЗП, ремонты, состояние)
    за текущий, прошлый и позапрошлый месяцы.
    """
    logging.info("--- [ШЕДУЛЕР] Запуск ежедневного обновления месячных отчетов ---")
    today = datetime.now()

    # Определяем периоды для обновления: текущий, прошлый и позапрошлый месяцы
    periods_to_update = [
        (today.year, today.month),
        ((today - relativedelta(months=1)).year, (today - relativedelta(months=1)).month),
        ((today - relativedelta(months=2)).year, (today - relativedelta(months=2)).month),
    ]

    # Убираем дубликаты на всякий случай
    unique_periods = sorted(list(set(periods_to_update)), reverse=True)

    loop = asyncio.get_event_loop()

    for year, month in unique_periods:
        try:
            logging.info(f"--- Обновление отчетов за {month:02d}.{year} ---")

            # Поскольку ваши функции синхронные, запускаем их в executor'е

            # 1. Зарплатный табель (используем v3)
            await loop.run_in_executor(None, generate_salary_report_v3, month, year)
            logging.info(f"Табель 'ЗАРПЛАТА' за {month:02d}.{year} обновлен.")

            # 2. Табель состояния техники
            await loop.run_in_executor(None, generate_tech_condition_timesheet, month, year)
            logging.info(f"Табель 'Состояние техники' за {month:02d}.{year} обновлен.")

            # 3. Табель ремонтов и простоев
            await loop.run_in_executor(None, generate_repair_timesheet, month, year)
            logging.info(f"Табель 'Ремонтные часы' за {month:02d}.{year} обновлен.")

            await loop.run_in_executor(None, generate_fuel_timesheet, month, year)
            logging.info(f"Табель 'Учет топлива' за {month:02d}.{year} обновлен.")
        except Exception as e:
            logging.error(f"Критическая ошибка при генерации отчетов за {month:02d}.{year}: {e}", exc_info=True)
            # Продолжаем со следующим периодом, даже если один не удался
            continue

    logging.info("--- [ШЕДУЛЕР] Ежедневное обновление месячных отчетов завершено ---")
# --- ЗАДАЧА 6: Ежедневное обновление табеля ЗП ---
def daily_salary_update_job_wrapper():
    logging.info("Плановая задача: ежедневное обновление табеля ЗП.")
    now = datetime.now()
    generate_salary_report_v3(now.month, now.year)
    logging.info("Задача ежедневного обновления табеля ЗП завершена.")


def daily_tech_timesheet_update_job_wrapper():
    logging.info("Плановая задача: ежедневное обновление табеля техники.")
    now = datetime.now()
    generate_tech_timesheet(now.month, now.year)
    logging.info("Задача ежедневного обновления табеля техники завершена.")

def test_ocenka_table():
    logging.info("Плановая задача обновление табеля состояния")
    now = datetime.now()
    generate_tech_condition_timesheet(now.month, now.year)
    logging.info("конец")

def test_remont_table():
    logging.info("Плановая задача обновление табеля ремонта и простоя")
    now = datetime.now()
    generate_repair_timesheet(now.month, now.year)
    logging.info("конец")
# --- ЗАДАЧА 8: Проверка простоя машинистов ---
async def driver_inactivity_check_job_wrapper(bot: Bot):
    logging.info("Плановая задача: проверка простоя машинистов.")
    loop = asyncio.get_event_loop()
    problem_drivers = await loop.run_in_executor(None, check_driver_inactivity)
    if not problem_drivers:
        logging.info("Простаивающих машинистов не найдено.")
        return

    admin_ids = get_user_ids_by_role('Админ')
    mechanic_ids = get_user_ids_by_role('Механик')
    recipients = set(admin_ids + mechanic_ids)
    summary_text = "<b>⚠️ Внимание! Следующие машинисты давно не работали:</b>\n\n"
    for driver in problem_drivers:
        summary_text += f" - <b>{driver['name']}</b> ({driver['phone']})\n   <i>Статус: {driver['status']}</i>\n"
    summary_text += "\nИм были отправлены запросы о готовности к работе."
    for user_id in recipients:
        try:
            await bot.send_message(user_id, summary_text)
        except Exception as e:
            logging.warning(f"Не удалось отправить сводку по простою машинистов пользователю {user_id}: {e}")

    for driver in problem_drivers:
        user = get_user_by_phone(driver['phone'])
        if user:
            user_id = user[0]
            message_text = (f"Здравствуйте, {driver['name']}!\n\n"
                            "Заметили, что вы давно не выходили на смены. Все в порядке?\n"
                            "<b>Готовы ли вы сейчас принимать заявки на работу?</b>")
            try:
                await bot.send_message(user_id, message_text, reply_markup=get_driver_availability_keyboard())
            except Exception as e:
                logging.warning(f"Не удалось отправить запрос о готовности машинисту {user_id}: {e}")
        else:
            logging.warning(f"Не найден user_id для машиниста с телефоном {driver['phone']}.")
    logging.info(f"Сводка и запросы по {len(problem_drivers)} простаивающим машинистам отправлены.")

# Файл: scheduler/tasks.py
# scheduler/tasks.py
# ... (другие ваши задачи) ...

# --- НОВАЯ ЗАДАЧА: Ежедневная проверка ТО для тралов ---
# scheduler/tasks.py
# ... (импорты)
# Убедитесь, что эти импорты есть
from db.database import get_user_ids_by_role, get_trawl_driver_ids
from google_sheets.trawl_sheets_api import check_trawl_maintenance_status


# ЗАМЕНИТЕ ЭТУ ФУНКЦИЮ
async def trawl_maintenance_check_job_wrapper(bot: Bot):
    """
    Ежедневно проверяет статус ТО тралов и рассылает уведомления
    Механикам, Админам и ВСЕМ ВОДИТЕЛЯМ ТРАЛОВ.
    """
    logging.info("SCHEDULER: Запуск задачи проверки ТО тралов...")

    trucks_with_issues = await check_trawl_maintenance_status()

    if not trucks_with_issues:
        logging.info("SCHEDULER: Проблем с ТО тралов не найдено.")
        return

    # --- НАШИ ИЗМЕНЕНИЯ ---
    # Получаем ID всех групп получателей
    mechanic_ids = get_user_ids_by_role("Механик")
    admin_ids = get_user_ids_by_role("Админ")
    trawl_driver_ids = get_trawl_driver_ids()  # <--- Получаем ID водителей тралов из БД
    # ---------------------

    for truck in trucks_with_issues:
        status = truck.get('status')
        model = truck.get('model')
        message_text = ""

        # Формируем текст сообщения (как и раньше)
        if status == 'warning':
            remaining = int(truck.get('remaining', 0))
            message_text = f"🟡 <b>Внимание! Скоро плановое ТО для {model}!</b> 🟡\n\nОсталось: <b>~{remaining}</b> км.\n\nПожалуйста, спланируйте заезд на сервис."
        elif status == 'overdue':
            overdue = int(truck.get('overdue_by', 0))
            message_text = f"🔴 <b>СРОЧНО! Просрочено ТО для {model}!</b> 🔴\n\nПерепробег: <b>~{overdue}</b> км.\n\nНеобходимо как можно скорее пройти техническое обслуживание."
        elif status == 'critical':
            overdue = int(truck.get('overdue_by', 0))
            message_text = f"🚨 <b>КРИТИЧЕСКАЯ ПРОСРОЧКА ТО для {model}!</b> 🚨\n\nПерепробег: <b>~{overdue}</b> км.\n\nТребуется незамедленный заезд на сервис."

        if not message_text:
            continue

        # --- ОБЪЕДИНЯЕМ ВСЕХ ПОЛУЧАТЕЛЕЙ В ОДИН СПИСОК ---
        all_recipients = set(mechanic_ids + trawl_driver_ids)
        if status == 'critical':
            all_recipients.update(admin_ids)
        # ----------------------------------------------------

        # Рассылаем всем из общего списка
        for user_id in all_recipients:
            try:
                await bot.send_message(user_id, message_text)
            except Exception as e:
                logging.warning(f"SCHEDULER: Не удалось отправить уведомление о ТО трала пользователю {user_id}: {e}")

    logging.info(f"SCHEDULER: Уведомления о ТО тралов ({len(trucks_with_issues)} шт.) разосланы.")

def trip_payment_report_job_wrapper():
    """Синхронная обертка для ежедневного обновления отчета по командировочным."""
    logging.info("SCHEDULER: Запуск задачи обновления отчета по командировочным...")
    try:
        update_trip_payment_report()
    except Exception as e:
        logging.error(f"SCHEDULER: Ошибка в задаче обновления отчета по командировочным: {e}", exc_info=True)


async def full_recalculation_job_wrapper():
    """Обертка для запуска полного пересчета raw_data."""
    logging.info("--- [Scheduler] Запуск планового полного пересчета raw_data (каждые 48 часов) ---")
    try:
        # APScheduler сам выполнит синхронную функцию в отдельном потоке
        recalculate_all_raw_data()
        logging.info("--- [Scheduler] Плановый пересчет raw_data успешно завершен ---")
    except Exception as e:
        logging.error(f"Критическая ошибка во время планового пересчета raw_data: {e}", exc_info=True)

# --- Создание объекта планировщика ---
scheduler = AsyncIOScheduler(timezone="Europe/Moscow")