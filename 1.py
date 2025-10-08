# Файл: cleanup_duplicates.py

import gspread
from datetime import datetime
import logging
from collections import defaultdict

# --- НАСТРОЙКИ ---
CREDENTIALS_FILE = 'credentials.json'  # Убедись, что этот файл лежит рядом
SPREADSHEET_NAME = 'Учет Спецтехники'  # Имя твоей таблицы
WORKSHEET_NAME = 'raw_data'  # Имя листа для очистки
# -----------------

# Настройка логирования для вывода информации в консоль
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')


def normalize_phone(phone: str) -> str:
    """Приводит номер телефона к единому формату '7...'."""
    if not phone:
        return ""
    clean_phone = ''.join(filter(str.isdigit, str(phone)))
    if len(clean_phone) == 11 and (clean_phone.startswith('7') or clean_phone.startswith('8')):
        return '7' + clean_phone[1:]
    if len(clean_phone) == 10:
        return '7' + clean_phone
    return clean_phone


def main():
    """Основная функция для поиска и удаления дубликатов."""
    logging.info("Подключаюсь к Google Sheets...")
    try:
        gc = gspread.service_account(filename=CREDENTIALS_FILE)
        spreadsheet = gc.open(SPREADSHEET_NAME)
        worksheet = spreadsheet.worksheet(WORKSHEET_NAME)
        logging.info(f"Успешно подключился к листу '{WORKSHEET_NAME}'.")
    except Exception as e:
        logging.critical(f"Не удалось подключиться к Google Sheets. Ошибка: {e}")
        return

    logging.info("Получаю все записи из таблицы. Это может занять некоторое время...")
    all_records = worksheet.get_all_records()
    logging.info(f"Всего найдено записей: {len(all_records)}")

    # Словарь для группировки отчетов
    # Ключ: (телефон, дата, госномер, смена)
    # Значение: список из словарей {'row_num': номер_строки, 'timestamp': объект_даты}
    unique_reports = defaultdict(list)

    logging.info("Анализирую записи на наличие дубликатов...")
    # enumerate(..., start=2), потому что get_all_records не включает шапку, а нумерация строк в таблице с 1
    for i, record in enumerate(all_records, start=2):
        try:
            # Извлекаем и нормализуем ключевые данные
            phone = normalize_phone(record.get('Телефон машиниста'))
            gosnomer = record.get('Госномер')
            timestamp_str = record.get('Дата и время записи')

            if not all([phone, gosnomer, timestamp_str]):
                continue  # Пропускаем строки с неполными данными

            timestamp_obj = datetime.strptime(timestamp_str, '%d.%m.%Y %H:%M:%S')
            date_str = timestamp_obj.strftime('%d.%m.%Y')
            shift = 'day' if timestamp_obj.hour < 15 else 'night'

            # Создаем уникальный ключ для этого отчета
            report_key = (phone, date_str, gosnomer, shift)

            # Добавляем информацию о строке в наш словарь
            unique_reports[report_key].append({'row_num': i, 'timestamp': timestamp_obj})
        except (ValueError, TypeError) as e:
            logging.warning(f"Пропускаю строку {i} из-за ошибки в данных: {e}. Запись: {record}")
            continue

    # Список номеров строк, которые нужно удалить
    rows_to_delete = []

    logging.info("Определяю, какие строки являются устаревшими дубликатами...")
    for report_key, entries in unique_reports.items():
        # Если в группе больше одной записи - это дубликаты
        if len(entries) > 1:
            # Сортируем записи по времени, самые новые - в начале
            entries.sort(key=lambda x: x['timestamp'], reverse=True)

            # Первый элемент (entries[0]) - самый новый, его мы ОСТАВЛЯЕМ.
            # Все остальные - устаревшие дубликаты, добавляем их в список на удаление.
            for entry_to_delete in entries[1:]:
                rows_to_delete.append(entry_to_delete['row_num'])

    if not rows_to_delete:
        logging.info("Отлично! Дубликатов не найдено.")
        return

    logging.info(f"Найдено устаревших дубликатов для удаления: {len(rows_to_delete)}")

    # КРИТИЧЕСКИ ВАЖНЫЙ ШАГ: Сортируем номера строк в ОБРАТНОМ порядке.
    # Это нужно, чтобы при удалении строки не сбивались индексы следующих.
    rows_to_delete.sort(reverse=True)

    logging.info("Начинаю удаление строк. Пожалуйста, подождите...")
    deleted_count = 0
    for row_num in rows_to_delete:
        try:
            worksheet.delete_rows(row_num)
            deleted_count += 1
            logging.info(f"  Удалена строка {row_num}")
        except Exception as e:
            logging.error(f"Не удалось удалить строку {row_num}. Ошибка: {e}")

    logging.info(f"Готово! Всего удалено {deleted_count} дубликатов.")


if __name__ == "__main__":
    # Запускаем основную функцию, если скрипт запущен напрямую
    main()