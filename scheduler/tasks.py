# Файл: /scheduler/tasks.py (ПОЛНАЯ ВЕРСИЯ С ЛОГИРОВАНИЕМ)

import logging
from aiogram import Bot
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from google_sheets.sheets_api import update_moto_hours_daily, get_daily_mechanic_summary, generate_daily_report, \
    generate_weekly_trip_report
from db.database import get_user_ids_by_role

async def scheduled_job_wrapper(bot: Bot):
    """
    Обертка для плановой задачи. Теперь она сама находит, кому отправлять уведомления.
    """
    logging.info("Выполняется плановая задача: поиск адресатов и запуск обновления...")

    mechanic_ids = get_user_ids_by_role('Механик')
    admin_ids = get_user_ids_by_role('Админ')

    if not mechanic_ids:
        logging.warning("Плановая задача: не найдено ни одного пользователя с ролью 'Механик'. Уведомления не будут отправлены.")
        # Можно раскомментировать, если нужно обновлять наработку даже без механиков
        # await update_moto_hours_daily(bot=bot, mechanic_ids=[], admin_ids=admin_ids)
        return

    logging.info(f"Найдены получатели: {len(mechanic_ids)} механик(ов), {len(admin_ids)} админ(ов).")

    result = await update_moto_hours_daily(
        bot=bot,
        mechanic_ids=mechanic_ids,
        admin_ids=admin_ids
    )
    logging.info(f"Плановая задача завершена. Результат: {result}")


async def morning_summary_job_wrapper(bot: Bot):
    """
    Обертка для утренней сводки для механика.
    """
    logging.info("Выполняется плановая задача: утренняя сводка для механика.")

    mechanic_ids = get_user_ids_by_role('Механик')
    if not mechanic_ids:
        logging.warning("Утренняя сводка: не найдено пользователей с ролью 'Механик'.")
        return

    summary_data = get_daily_mechanic_summary()

    if summary_data:
        overdue = summary_data.get('overdue_to_count', 0)
        repairing = summary_data.get('repairing_count', 0)

        message_text = (
            f"<b>Доброе утро! Сводка на сегодняшний день:</b>\n\n"
            f"  - <b>Просрочено ТО:</b> {overdue} ед. техники. {'Просьба принять срочные меры!' if overdue > 0 else ''}\n"
            f"  - <b>На ремонте (вчера):</b> {repairing} ед. техники. {'Назначьте ответственных.' if repairing > 0 else ''}\n\n"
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


# Файл: /scheduler/tasks.py (только измененная функция)

# ... (импорты и другие функции остаются БЕЗ ИЗМЕНЕНИЙ) ...
from datetime import datetime, timedelta  # <-- Убедитесь, что эти импорты есть


# === ПОЛНОСТЬЮ ЗАМЕНИТЕ СТАРУЮ ФУНКЦИЮ НА ЭТУ ===
async def daily_report_job_wrapper(bot: Bot):
    """
    Обертка для задачи формирования ежедневного отчета и отправки в Telegram.
    """
    logging.info("Выполняется плановая задача: формирование и отправка ежедневного отчета.")

    # 1. Находим Админов
    admin_ids = get_user_ids_by_role('Админ')
    if not admin_ids:
        logging.warning("Ежедневный отчет: не найдено пользователей с ролью 'Админ' для отправки.")
        # Все равно формируем отчет в таблице, так как это отдельная задача
        generate_daily_report()
        return

    # 2. Формируем отчет и получаем данные
    report_data = generate_daily_report()

    # 3. Формируем и отправляем сообщение
    if report_data is not None:
        yesterday_date_str = (datetime.now() - timedelta(days=1)).strftime('%d.%m.%Y')

        if not report_data:
            message_text = f"📊 <b>Ежедневный отчет за {yesterday_date_str}</b>\n\nЗа вчерашний день не было активности техники."
        else:
            message_text = f"📊 <b>Ежедневный отчет по парку за {yesterday_date_str}</b>\n\n"

            status_map = {
                'Работа': [],
                'Ремонт': [],
                'Простой': [],
                'Простой на объекте': []
            }

            for row in report_data:
                # row = [Госномер, Статус, Часы, Машинист]
                status = row[1]
                if status in status_map:
                    # Форматируем часы: убираем .0, если число целое
                    hours_str = f"{row[2]:g}"
                    status_map[status].append(f"  - <code>{row[0]}</code> ({row[3]}, {hours_str} ч.)")

            if status_map['Работа']:
                message_text += "<b>В работе:</b>\n" + "\n".join(status_map['Работа']) + "\n\n"
            if status_map['Ремонт']:
                message_text += "<b>На ремонте:</b>\n" + "\n".join(status_map['Ремонт']) + "\n\n"
            if status_map['Простой'] or status_map['Простой на объекте']:
                message_text += "<b>Простой:</b>\n"
                if status_map['Простой']:
                    message_text += "\n".join(status_map['Простой']) + "\n"
                if status_map['Простой на объекте']:
                    message_text += "\n".join(status_map['Простой на объекте']) + "\n"

        # Рассылаем сообщение всем админам
        for admin_id in admin_ids:
            try:
                await bot.send_message(admin_id, message_text)
            except Exception as e:
                logging.warning(f"Не удалось отправить ежедневный отчет админу ({admin_id}): {e}")

        logging.info("Ежедневный отчет успешно отправлен админам.")
    else:
        logging.error("Не удалось сформировать данные для ежедневного отчета (ошибка в sheets_api).")


def weekly_trip_report_job_wrapper():
    """Обертка для еженедельного отчета по командировочным."""
    logging.info("Выполняется плановая задача: формирование отчета по командировочным.")
    generate_weekly_trip_report()
    logging.info("Задача формирования отчета по командировочным завершена.")

# === КОНЕЦ ВСТАВКИ ===

# Файл: /scheduler/tasks.py

# ... (импорты и все предыдущие функции) ...

# === НАЧАЛА ВСТАВКИ ===

async def daily_reminder_job_wrapper(bot: Bot):
    """
    Обертка для ежедневного напоминания машинистам о сдаче отчета.
    """
    logging.info("Выполняется плановая задача: напоминание машинистам.")

    # 1. Находим всех пользователей с ролью "Машинист"
    driver_ids = get_user_ids_by_role('Машинист')
    if not driver_ids:
        logging.info("Напоминание: не найдено пользователей с ролью 'Машинист'.")
        return

    # 2. Формируем сообщение
    message_text = (
        "👋 Добрый вечер! Напоминаем о необходимости сдать ежедневный отчет.\n\n"
        "Пожалуйста, нажмите на кнопку '📝 Сдать отчет' в меню."
    )

    sent_count = 0
    # 3. Рассылаем напоминание каждому
    for user_id in driver_ids:
        try:
            await bot.send_message(user_id, message_text)
            sent_count += 1
        except Exception as e:
            # Логируем, если пользователь заблокировал бота или другая ошибка
            logging.warning(f"Не удалось отправить напоминание машинисту ({user_id}): {e}")

    logging.info(f"Напоминания о сдаче отчета отправлены {sent_count} из {len(driver_ids)} машинистов.")


# === КОНЕЦ ВСТАВКИ ===

scheduler = AsyncIOScheduler(timezone="Europe/Moscow")
