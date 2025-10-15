# -*- coding: utf-8 -*-
"""
==========================================================================================
        ЕДИНЫЙ СКРИПТ ДЛЯ ПОЛНОГО ПЕРЕСЧЕТА ИСТОРИЧЕСКИХ ДАННЫХ В raw_data
        (ВЕРСИЯ 3.0 - ИСПРАВЛЕНА ЛОГИКА ДЛЯ ПОСЛЕДНЕГО ДНЯ КОНТРАКТА)
==========================================================================================
НАЗНАЧЕНИЕ:
    Этот скрипт полностью перезаписывает столбцы 'Контрагент' (I) и 'Сумма реализации' (J)
    в листе 'raw_data' на основе актуальных данных из листа 'contragents_details'.
    Он предназначен для одноразового запуска с целью исправления ошибок в старых записях.

ВНИМАНИЕ:
    - ОПЕРАЦИЯ НЕОБРАТИМА. Обязательно сделайте резервную копию таблицы перед запуском.
    - Убедитесь, что основной бот остановлен во время работы скрипта.
    - Файл credentials.json должен находиться в той же папке, где вы запускаете скрипт.
==========================================================================================
"""

import gspread
import logging
import sys
from datetime import datetime, timedelta

# --- Константы (скопированы из основного проекта) ---
CREDENTIALS_FILE = 'credentials.json'
SPREADSHEET_NAME = 'Учет Спецтехники'
sh = None  # Глобальная переменная для кеширования подключения


# --- Вспомогательные функции (скопированы из sheets_api.py для самодостаточности) ---

def get_spreadsheet():
    """Функция-менеджер подключения. Возвращает существующее или устанавливает новое."""
    global sh
    if sh is not None:
        return sh
    try:
        logging.info("Устанавливаем новое подключение к Google Sheets...")
        gc = gspread.service_account(filename=CREDENTIALS_FILE)
        sh = gc.open(SPREADSHEET_NAME)
        logging.info("Успешно подключился к Google Sheets.")
        return sh
    except gspread.exceptions.SpreadsheetNotFound:
        logging.critical(f"Критическая ошибка: Таблица с именем '{SPREADSHEET_NAME}' не найдена.")
        print(f"ОШИБКА: Таблица '{SPREADSHEET_NAME}' не найдена. Проверьте имя в константе SPREADSHEET_NAME.")
        return None
    except Exception as e:
        logging.critical(f"Критическая ошибка подключения к Google Sheets: {e}", exc_info=True)
        print(f"КРИТИЧЕСКАЯ ОШИБКА ПОДКЛЮЧЕНИЯ: {e}")
        sh = None
        return None


def to_float(value) -> float:
    """Надежно преобразует любое значение из Google Sheets в float."""
    if value is None:
        return 0.0
    str_value = str(value).strip()
    cleaned_value = str_value.replace(' ', '').replace('\xa0', '').replace('₽', '').replace(',', '')
    try:
        return float(cleaned_value)
    except (ValueError, TypeError):
        return 0.0


# --- Основная функция пересчета ---

def recalculate_all_raw_data():
    """
    ПОЛНОСТЬЮ ПЕРЕСЧИТЫВАЕТ столбцы 'Контрагент' (I) и 'Сумма реализации' (J)
    во всем листе 'raw_data' на основе актуальной логики из 'contragents_details'.
    """
    spreadsheet = get_spreadsheet()
    if not spreadsheet:
        logging.critical("Пересчет невозможен: нет подключения к Google Sheets.")
        print("ОШИБКА: Не удалось подключиться к Google Sheets. Проверьте credentials.json и лог-файл.")
        return False

    print("\n--- НАЧАЛО ПОЛНОГО ПЕРЕСЧЕТА 'raw_data' ---")
    logging.info("--- Запуск полного пересчета 'raw_data' ---")

    try:
        # --- 1. Считываем все необходимые данные в память ОДНИМ запросом ---
        print("Шаг 1/4: Загрузка данных из Google Sheets (может занять некоторое время)...")
        raw_data_sheet = spreadsheet.worksheet("raw_data")
        contragents_sheet = spreadsheet.worksheet("contragents_details")

        all_raw_records = raw_data_sheet.get_all_records()
        all_contracts = contragents_sheet.get_all_records()

        if not all_raw_records:
            print("Лист 'raw_data' пуст. Пересчет не требуется.")
            logging.warning("Попытка пересчета пустого листа 'raw_data'.")
            return True

        print(f"Загружено {len(all_raw_records)} записей из raw_data и {len(all_contracts)} контрактов.")

        # --- 2. Подготавливаем контракты для быстрого поиска ---
        processed_contracts = []
        for contract in all_contracts:
            try:
                start_date = datetime.strptime(contract.get('Дата начала'), '%d.%m.%Y')
                end_date_str = contract.get('Дата завершения')
                # Если дата завершения пуста, используем "бесконечную" дату.
                end_date = datetime.strptime(end_date_str, '%d.%m.%Y') if end_date_str else datetime.max
                contract['start_date_obj'] = start_date
                contract['end_date_obj'] = end_date
                processed_contracts.append(contract)
            except (ValueError, TypeError):
                continue

        # --- 3. Проходим по каждой строке raw_data и готовим пакетное обновление ---
        print("Шаг 2/4: Анализ данных и подготовка обновлений...")
        batch_updates = []

        for row_num, record in enumerate(all_raw_records, start=2):
            try:
                gos_nomer = record.get('Госномер')
                if not gos_nomer:
                    continue

                # Берем только дату, время нам не нужно для сравнения
                report_date_obj = datetime.strptime(record.get('Дата и время записи').split(' ')[0], '%d.%m.%Y')
                work_hours = to_float(record.get('Часы работы', 0))

                correct_contragent_name = "Нет контрагента"
                correct_realization_sum = 0.0

                # Ищем последний подходящий контракт
                for contract in processed_contracts:
                    # <<< ГЛАВНОЕ ИСПРАВЛЕНИЕ ЗДЕСЬ: <= вместо < >>>
                    # Проверяем, что дата отчета находится ВНУТРИ диапазона, включая начальный и конечный дни.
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
                logging.warning(f"Пропущена строка {row_num} в raw_data из-за неверного формата даты.")
                continue

        # --- 4. Отправляем все изменения в Google Sheets ОДНИМ запросом ---
        if not batch_updates:
            print("Шаг 3/4: Не найдено данных для обновления. Возможно, все уже корректно.")
            logging.info("Пересчет завершен, обновления не потребовались.")
            return True

        print(f"Шаг 3/4: Подготовлено {len(batch_updates)} обновлений. Отправка в Google Sheets...")
        raw_data_sheet.batch_update(batch_updates, value_input_option='USER_ENTERED')

        print(f"Шаг 4/4: УСПЕХ! Все {len(batch_updates)} записей в 'raw_data' были пересчитаны.")
        logging.info(f"Полный пересчет 'raw_data' успешно завершен. Обновлено {len(batch_updates)} строк.")
        return True

    except Exception as e:
        print(f"\nКРИТИЧЕСКАЯ ОШИБКА во время пересчета: {e}")
        logging.critical(f"Критическая ошибка при полном пересчете 'raw_data': {e}", exc_info=True)
        return False


# --- Блок для интерактивного запуска скрипта ---

if __name__ == "__main__":
    # Настройка логирования для записи процесса в файл
    logging.basicConfig(level=logging.INFO, filename='recalculation.log',
                        format='%(asctime)s - %(levelname)s - %(message)s')

    print("===================================================================")
    print("      СКРИПТ ДЛЯ ПОЛНОГО ПЕРЕСЧЕТА raw_data (Версия 3.0)")
    print("===================================================================")
    print("\nВНИМАНИЕ! Этот скрипт полностью перезапишет столбцы 'Контрагент'")
    print("и 'Сумма реализации' во ВСЕХ строках листа 'raw_data'.")
    print("Эта операция НЕОБРАТИМА.")
    print("\nПеред запуском убедитесь, что:")
    print("1. Вы сделали РЕЗЕРВНУЮ КОПИЮ вашей Google Таблицы.")
    print("2. Лист 'contragents_details' содержит корректные и актуальные данные.")
    print("3. Основной бот остановлен, чтобы избежать конфликтов записи.")

    try:
        confirm = input("\nВы уверены, что хотите продолжить? (введите 'ДА' для запуска): ")
        if confirm.strip().upper() != 'ДА':
            print("Пересчет отменен пользователем.")
            sys.exit(0)
    except KeyboardInterrupt:
        print("\nПересчет отменен пользователем.")
        sys.exit(0)

    recalculate_all_raw_data()

    print("\n--- Процесс завершен. ---")
    print("Проверьте лист 'raw_data' в вашей Google Таблице.")
    print("Подробный лог операции сохранен в файле 'recalculation.log'.")
