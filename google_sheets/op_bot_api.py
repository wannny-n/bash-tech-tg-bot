# Файл: /google_sheets/op_bot_api.py
import gspread
import logging
from datetime import datetime

# --- Константы для ОП-Бота ---
CREDENTIALS_FILE = 'credentials.json' # Предполагаем, что ключ тот же
OP_BOT_SPREADSHEET_NAME = 'ОП-Бот CRM' # <-- Имя таблицы нашего ОП-Бота

# Кэшируем подключение, чтобы не делать лишних запросов
op_bot_sh = None

def get_op_bot_spreadsheet():
    """Возвращает подключение к таблице ОП-Бота."""
    global op_bot_sh
    if op_bot_sh is not None:
        return op_bot_sh
    try:
        gc = gspread.service_account(filename=CREDENTIALS_FILE)
        op_bot_sh = gc.open(OP_BOT_SPREADSHEET_NAME)
        logging.info("Успешно подключился к Google Sheets (ОП-Бот).")
        return op_bot_sh
    except Exception as e:
        logging.critical(f"Критическая ошибка подключения к таблице ОП-Бота: {e}")
        op_bot_sh = None
        return None

def get_client_by_name(client_name: str) -> dict | None:
    """Находит клиента по имени в 'crm_clients' ОП-Бота."""
    spreadsheet = get_op_bot_spreadsheet()
    if not spreadsheet: return None
    try:
        sheet = spreadsheet.worksheet('crm_clients')
        # Ищем по столбцу "Компания"
        cell = sheet.find(client_name, in_column=4) # D - 4-й столбец
        if cell:
            row_data = sheet.row_values(cell.row)
            headers = sheet.row_values(1)
            return dict(zip(headers, row_data))
        return None
    except Exception as e:
        logging.error(f"ОП-АПИ: Ошибка при поиске клиента '{client_name}': {e}")
        return None

def update_bonus_balance(user_id: int, user_fio: str, amount_change: float) -> float | None:
    """Обновляет бонусный баланс менеджера в 'bonus_balance' ОП-Бота."""
    spreadsheet = get_op_bot_spreadsheet()
    if not spreadsheet: return None
    try:
        sheet = spreadsheet.worksheet('bonus_balance')
        cell = sheet.find(str(user_id), in_column=1)
        
        if cell:
            # Обновляем существующий баланс
            current_balance_str = str(sheet.cell(cell.row, 4).value).replace(" ", "").replace(",", ".")
            current_balance = float(current_balance_str) if current_balance_str else 0.0
            new_balance = current_balance + amount_change
            sheet.update_cell(cell.row, 4, new_balance)
        else:
            # Создаем новую запись, если менеджера еще нет в таблице
            new_balance = amount_change
            # Столбцы: ID, ФИО, Процент (пока 0), Баланс
            row_data = [user_id, user_fio, 0, new_balance] 
            sheet.append_row(row_data)

        logging.info(f"ОП-АПИ: Бонусный баланс для {user_id} обновлен. Новый баланс: {new_balance}")
        return new_balance
    except Exception as e:
        logging.error(f"ОП-АПИ: Ошибка обновления бонусного баланса для {user_id}: {e}")
        return None
        
def get_bonus_balances() -> dict:
    """Возвращает словарь всех бонусных балансов из 'bonus_balance' ОП-Бота."""
    spreadsheet = get_op_bot_spreadsheet()
    if not spreadsheet: return {}
    try:
        sheet = spreadsheet.worksheet('bonus_balance')
        all_balances = sheet.get_all_records()
        return {b.get('ID Менеджера'): b for b in all_balances}
    except Exception as e:
        logging.error(f"ОП-АПИ: Ошибка получения бонусных балансов: {e}")
        return {}


def create_payment_signal(client_name: str, amount: float) -> bool:
    """Просто добавляет сигнал об оплате в таблицу ОП-Бота."""
    try:
        spreadsheet = get_op_bot_spreadsheet()
        if not spreadsheet: return False
        sheet = spreadsheet.worksheet('bonus_payments')

        # Столбцы: Дата, Сумма, Контрагент, Статус
        row_data = [
            datetime.now().strftime("%d.%m.%Y %H:%M"),
            amount,
            client_name,
            "Новый"
        ]
        sheet.append_row(row_data, value_input_option='USER_ENTERED')
        logging.info(f"Создан сигнал об оплате от '{client_name}' на сумму {amount}")
        return True
    except Exception as e:
        logging.error(f"ОП-АПИ: Ошибка при создании сигнала об оплате: {e}")
        return False