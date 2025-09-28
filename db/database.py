import sqlite3

# Путь к файлу базы данных
DB_PATH = 'db/users.db'

def init_db():
    """Инициализирует базу данных и создает таблицу, если она не существует."""
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                phone_number TEXT NOT NULL UNIQUE,
                full_name TEXT,
                role TEXT NOT NULL,
                registration_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        conn.commit()

def add_user(user_id: int, phone_number: str, full_name: str, role: str):
    """Добавляет или обновляет пользователя в базе данных."""
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        # INSERT OR REPLACE обновит данные, если user_id уже существует
        cursor.execute('''
            INSERT OR REPLACE INTO users (user_id, phone_number, full_name, role)
            VALUES (?, ?, ?, ?)
        ''', (user_id, phone_number, full_name, role))
        conn.commit()

def user_exists(user_id: int) -> bool:
    """Проверяет, существует ли пользователь в базе данных."""
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT 1 FROM users WHERE user_id = ?', (user_id,))
        return cursor.fetchone() is not None

def get_user_role(user_id: int) -> str | None:
    """Возвращает роль пользователя по его ID."""
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT role FROM users WHERE user_id = ?', (user_id,))
        result = cursor.fetchone()
        return result[0] if result else None

def get_user_phone_by_id(user_id: int) -> str | None:
    """Возвращает номер телефона пользователя по его ID."""
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT phone_number FROM users WHERE user_id = ?', (user_id,))
        result = cursor.fetchone()
        return result[0] if result else None

def get_user_ids_by_role(role: str) -> list[int]:
    """
    Возвращает список user_id всех пользователей с указанной ролью.
    """
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT user_id FROM users WHERE role = ?', (role,))
        # fetchall() вернет список кортежей, например [(123,), (456,)]
        # Мы преобразуем его в простой список чисел [123, 456]
        return [item[0] for item in cursor.fetchall()]

# Файл: /db/database.py

def get_all_users() -> list:
    """Возвращает список всех пользователей из базы."""
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT user_id, phone_number, full_name, role FROM users ORDER BY full_name')
        return cursor.fetchall()

def delete_user_by_id(user_id: int) -> int:
    """Удаляет пользователя по его ID."""
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute('DELETE FROM users WHERE user_id = ?', (user_id,))
        conn.commit()
        return cursor.rowcount # Возвращает количество удаленных строк (0 или 1)
def get_user_by_phone(phone_number: str) -> tuple | None:
    """Находит пользователя по номеру телефона."""
    # Нормализуем телефон для поиска
    phone_to_find = normalize_phone(phone_number)
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        # Нам нужно перебрать всех, так как в базе телефон с +, а ищем без
        cursor.execute("SELECT user_id, phone_number FROM users")
        all_users = cursor.fetchall()
        for user in all_users:
            if normalize_phone(user[1]) == phone_to_find:
                return user
        return None

# Вспомогательная функция, если ее еще нет
def normalize_phone(phone: str) -> str:
    clean_phone = ''.join(filter(str.isdigit, str(phone)))
    if len(clean_phone) == 11 and (clean_phone.startswith('7') or clean_phone.startswith('8')):
        return '7' + clean_phone[1:]
    if len(clean_phone) == 10:
        return '7' + clean_phone
    return clean_phone