import logging
import asyncio
from datetime import datetime, timedelta
from aiogram import Bot
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from google_sheets.sheets_api import (
    update_moto_hours_daily,
    get_daily_mechanic_summary,
    generate_daily_report,
    generate_weekly_trip_report,
    check_long_downtime, generate_morning_protocol, generate_salary_report, generate_tech_timesheet,
    check_driver_inactivity
)
from db.database import get_user_ids_by_role


# === ЗАДАЧА 1: Вечернее обновление наработки и уведомления о ТО ===
async def scheduled_job_wrapper(bot: Bot):
    """Обертка для обновления моточасов и отправки точечных уведомлений о ТО."""
    logging.info("Плановая задача: поиск адресатов и запуск обновления наработки...")
    mechanic_ids = get_user_ids_by_role('Механик')
    admin_ids = get_user_ids_by_role('Админ')
    if not mechanic_ids:
        logging.warning("Плановая задача: не найдено механиков для отправки уведомлений.")

    # Эта функция асинхронная, ее можно вызывать напрямую
    result = await update_moto_hours_daily(bot=bot, mechanic_ids=mechanic_ids, admin_ids=admin_ids)
    logging.info(f"Плановая задача обновления наработки завершена. Результат: {result}")


# === ЗАДАЧА 2: Утренняя сводка для механика ===
async def morning_summary_job_wrapper(bot: Bot):
    """Обертка для утренней сводки для механика."""
    logging.info("Плановая задача: утренняя сводка для механика.")
    mechanic_ids = get_user_ids_by_role('Механик')
    if not mechanic_ids:
        logging.warning("Утренняя сводка: не найдено механиков.")
        return

    # Запускаем синхронную функцию в отдельном потоке, чтобы не блокировать бота
    loop = asyncio.get_event_loop()
    summary_data = await loop.run_in_executor(None, get_daily_mechanic_summary)

    if summary_data:
        overdue = summary_data.get('overdue_to_count', 0)
        repairing = summary_data.get('repairing_count', 0)
        message_text = (
            f"<b>Доброе утро! Сводка на сегодняшний день:</b>\n\n"
            f"  - <b>Просрочено ТО:</b> {overdue} ед. {'Просьба принять меры!' if overdue > 0 else ''}\n"
            f"  - <b>На ремонте (вчера):</b> {repairing} ед. {'Назначьте ответственных.' if repairing > 0 else ''}\n\n"
            f"Для работы с ТО используйте кнопки ниже."
        )
        for user_id in mechanic_ids:
            try:
                await bot.send_message(user_id, message_text)
            except Exception as e:
                logging.warning(f"Не удалось отправить утреннюю сводку механику ({user_id}): {e}")
        logging.info(f"Утренняя сводка отправлена {len(mechanic_ids)} механикам.")
    else:
        logging.error("Не удалось собрать данные для утренней сводки.")


async def daily_report_job_wrapper(bot: Bot):
    """
    Обертка для утреннего протокола. Формирует его и отправляет админам.
    """
    logging.info("Выполняется плановая задача: формирование утреннего протокола.")
    loop = asyncio.get_event_loop()

    # Запускаем новую функцию
    report_data = await loop.run_in_executor(None, generate_morning_protocol)

    admin_ids = get_user_ids_by_role('Админ')
    if not admin_ids:
        logging.warning("Утренний протокол: не найдено админов для отправки.")
        return

    if report_data is not None:
        today_str = datetime.now().strftime('%d.%m.%Y')
        message_text = f"📊 <b>Протокол совещания на {today_str}</b> успешно сформирован в Google Таблице."

        # Собираем краткую сводку для сообщения в Telegram
        status_counts = {}
        for row in report_data:  # row = [№, Тема, Статус, Решение]
            status = row[1]  # Берем "Тему"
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


# === ЗАДАЧА 4: Еженедельный отчет по командировочным ===
def weekly_trip_report_job_wrapper():
    """Обертка для еженедельного отчета. НЕ требует bot и асинхронности."""
    logging.info("Плановая задача: формирование отчета по командировочным.")
    generate_weekly_trip_report()
    logging.info("Задача формирования отчета по командировочным завершена.")


# === ЗАДАЧА 5: Ежедневное напоминание машинистам ===
async def daily_reminder_job_wrapper(bot: Bot):
    """Обертка для ежедневного напоминания машинистам о сдаче отчета."""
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


def daily_salary_update_job_wrapper():
    """
    Ежедневно ПОЛНОСТЬЮ ПЕРЕСТРАИВАЕТ табель ЗП за ТЕКУЩИЙ месяц.
    """
    logging.info("Плановая задача: ежедневное обновление табеля ЗП.")

    now = datetime.now()
    month = now.month
    year = now.year

    # Просто вызываем нашу мощную функцию для текущего месяца
    generate_salary_report(month, year)
    logging.info("Задача ежедневного обновления табеля ЗП завершена.")

# === ЗАДАЧА 7: Ежедневное обновление ТАБЕЛЯ ТЕХНИКИ (НОВАЯ) ===
def daily_tech_timesheet_update_job_wrapper():
    logging.info("Плановая задача: ежедневное обновление табеля техники.")
    now = datetime.now()
    generate_tech_timesheet(now.month, now.year)
    logging.info("Задача ежедневного обновления табеля техники завершена.")


# Файл: /scheduler/tasks.py
from keyboards.inline import get_driver_availability_keyboard  # <-- Новый импорт
from db.database import get_user_by_phone  # <-- Нужна новая функция в db


async def driver_inactivity_check_job_wrapper(bot: Bot):
    """Проверяет простой машинистов и рассылает уведомления."""
    logging.info("Плановая задача: проверка простоя машинистов.")
    loop = asyncio.get_event_loop()

    problem_drivers = await loop.run_in_executor(None, check_driver_inactivity)
    if not problem_drivers:
        logging.info("Простаивающих машинистов не найдено.")
        return

    # --- Уведомляем руководство ---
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

    # --- Уведомляем самих машинистов ---
    for driver in problem_drivers:
        # Находим user_id машиниста в нашей локальной базе по номеру телефона
        user = get_user_by_phone(driver['phone'])
        if user:
            user_id = user[0]  # user_id - первый элемент кортежа
            message_text = (
                f"Здравствуйте, {driver['name']}!\n\n"
                "Заметили, что вы давно не выходили на смены. Все в порядке?\n"
                "<b>Готовы ли вы сейчас принимать заявки на работу?</b>"
            )
            try:
                await bot.send_message(user_id, message_text, reply_markup=get_driver_availability_keyboard())
            except Exception as e:
                logging.warning(f"Не удалось отправить запрос о готовности машинисту {user_id}: {e}")
        else:
            logging.warning(
                f"Не найден user_id для машиниста с телефоном {driver['phone']}. Невозможно отправить уведомление.")

    logging.info(f"Сводка и запросы по {len(problem_drivers)} простаивающим машинистам отправлены.")
# --- Создание объекта планировщика ---
# Он создается здесь, а добавляются задачи и запускается он в main.py
scheduler = AsyncIOScheduler(timezone="Europe/Moscow")