# Файл: main.py (ПОЛНАЯ ВЕРСИЯ С ЛОГИРОВАНИЕМ)

import asyncio
import logging
import sys
import os
from datetime import datetime

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.client.session.aiohttp import AiohttpSession
from config import BOT_TOKEN
from db.database import init_db
from handlers import common, driver, mechanic, manager, accountant, admin, broadcast, trawl_driver
from scheduler.tasks import scheduler, scheduled_job_wrapper, morning_summary_job_wrapper, daily_report_job_wrapper, \
    weekly_trip_report_job_wrapper, daily_reminder_job_wrapper, daily_salary_update_job_wrapper, \
    daily_tech_timesheet_update_job_wrapper, driver_inactivity_check_job_wrapper, trip_payment_report_job_wrapper, \
    trawl_maintenance_check_job_wrapper, full_recalculation_job_wrapper, test_ocenka_table, \
    test_remont_table, update_all_monthly_reports


async def main() -> None:
    # --- НАСТРОЙКА ЛОГИРОВАНИЯ ---

    # Создаем папку для логов, если она не существует
    logs_folder = 'logs'
    os.makedirs(logs_folder, exist_ok=True)

    # Формируем имя файла лога с текущей датой и временем
    log_filename = os.path.join(logs_folder, f"bot_{datetime.now().strftime('%Y-%m-%d_%H-%M-%S')}.log")

    # Настраиваем базовую конфигурацию логирования
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(levelname)s - %(message)s',
        handlers=[
            logging.FileHandler(log_filename, encoding='utf-8'),  # Обработчик для записи в файл
            logging.StreamHandler(sys.stdout)  # Обработчик для вывода в консоль
        ]
    )

    logging.info("--- Запуск бота ---")

    logging.info("Инициализация базы данных...")
    init_db()
    #proxy_url = "http://proxy.server:3128"
    #session = AiohttpSession(proxy=proxy_url)
    bot = Bot(
        token=BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
        #session = session
    )
    dp = Dispatcher()

    dp.include_router(common.router)
    dp.include_router(driver.router)
    dp.include_router(mechanic.router)
    dp.include_router(manager.router)
    dp.include_router(accountant.router)
    dp.include_router(admin.router)
    dp.include_router(broadcast.router)
    dp.include_router(trawl_driver.router)

    # Добавляем задачу в планировщик, передавая в нее объект bot
    scheduler.add_job(
        scheduled_job_wrapper,
        trigger='cron',
        hour=6,
        minute=23,
        kwargs={'bot': bot}
    )
    scheduler.add_job(
        morning_summary_job_wrapper,
        trigger='cron',
        hour=7,  # Утром в 9:00
        minute=0,
        kwargs={'bot': bot}
    )
    scheduler.add_job(
        daily_report_job_wrapper,
        trigger='cron',
        hour=6,
        minute=35,
        kwargs={'bot': bot}  # <-- УБЕДИТЕСЬ, ЧТО ЭТА СТРОКА ДОБАВЛЕНА
    )
    #scheduler.add_job(
    #    weekly_trip_report_job_wrapper,
    #    trigger='cron', day_of_week='mon', hour=20, minute=39  # Каждый понедельник в 10:00
    #)
    scheduler.add_job(
        daily_reminder_job_wrapper,
        trigger='cron', hour=16, minute=0, # Каждый день в 18:00 по МСК
        kwargs={'bot': bot}
    )
    scheduler.add_job(
        daily_salary_update_job_wrapper,
        trigger='cron', hour=5, minute=40  # Каждый день в 7 утра
    )
    scheduler.add_job(
        daily_tech_timesheet_update_job_wrapper,
        trigger='interval',
        hours=10
    )


    scheduler.add_job(
        driver_inactivity_check_job_wrapper,
        trigger='cron', hour=9, minute=16,  # Понедельник и Четверг в 11:00
        kwargs={'bot': bot}
    )
    scheduler.add_job(
        trip_payment_report_job_wrapper,
        trigger='cron',
        hour=3,  # Каждый день в 5 утра по МСК
        minute=0
    )

    scheduler.add_job(
        trawl_maintenance_check_job_wrapper,
        trigger='cron',
        hour=4,  # Каждый день в 8 утра по МСК
        minute=50,
        kwargs={'bot': bot}
    )
    scheduler.add_job(
        full_recalculation_job_wrapper,
        trigger='interval',
        hours=48,
        id='full_raw_data_recalculation'  # Даем задаче уникальный ID
    )
    scheduler.add_job(
        test_ocenka_table,
        trigger='interval',
        hours=9,
        minutes=30
    )

    scheduler.add_job(
        test_remont_table,
        trigger='interval',
        hours=10
    )

    scheduler.add_job(
        update_all_monthly_reports,
        trigger='interval',
        seconds=30
    )



    scheduler.start()
    logging.info("Планировщик задач запущен.")

    await bot.delete_webhook(drop_pending_updates=True)
    logging.info("Запуск polling...")
    await dp.start_polling(bot)
    required_paths = [
        'temp_files/uploads',
        'temp_files/processed'
    ]

    for path in required_paths:
        # os.makedirs с exist_ok=True создает папку и все родительские,
        # и не выдает ошибку, если они уже существуют.
        os.makedirs(path, exist_ok=True)
        logging.info(f"Папка {path} проверена/создана.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logging.info("--- Бот остановлен вручную ---")
