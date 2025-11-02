import sqlite3
import json

# ... (твой код init_db, add_user, get_all_users и т.д.) ...


# Путь к файлу базы данных
DB_PATH = 'db/users.db'


def init_db():
    """Инициализирует базу данных и создает таблицы, если они не существуют."""
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        # Ваша основная таблица пользователей
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                phone_number TEXT NOT NULL UNIQUE,
                full_name TEXT,
                role TEXT NOT NULL,
                registration_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        # --- НАШЕ ИЗМЕНЕНИЕ: Добавляем создание новой таблицы ---
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS trawl_drivers (
                user_id INTEGER PRIMARY KEY,
                FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
            )
        """)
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



def get_users_by_role(role_name: str) -> list:
    """Возвращает всех пользователей с указанной ролью."""
    # Используем правильный путь и контекстный менеджер
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()

        # Загружаем роли из JSON-файла
        try:
            with open('roles.json', 'r', encoding='utf-8') as f:
                roles_data = json.load(f)
        except FileNotFoundError:
            roles_data = {}

        # Находим все телефоны для нужной роли
        target_phones = []
        if role_name == "Машинист":
            all_phones_with_roles = set(roles_data.keys())
            # Здесь в запросе к БД была логическая ошибка: вы использовали "phone",
            # а в таблице users колонка называется "phone_number". Исправим это.
            cursor.execute("SELECT phone_number FROM users")
            all_users_phones = {row[0] for row in cursor.fetchall()}
            target_phones = list(all_users_phones - all_phones_with_roles)
        else:
            target_phones = [phone for phone, role in roles_data.items() if role == role_name]

        if not target_phones:
            return []

        # Также исправим названия колонок в запросе на те, что есть в таблице users
        # (id -> user_id, phone -> phone_number, name -> full_name, username отсутствует)
        placeholders = ', '.join(['?'] * len(target_phones))
        query = f"SELECT user_id, phone_number, full_name, role FROM users WHERE phone_number IN ({placeholders})"
        cursor.execute(query, target_phones)
        users = cursor.fetchall()

        return users

# db/database.py

# ... (весь ваш существующий код до этого места) ...

# === НОВЫЕ ФУНКЦИИ ДЛЯ РАБОТЫ С ВОДИТЕЛЯМИ ТРАЛА ===

def add_trawl_driver(user_id: int):
    """
    Добавляет ID пользователя в список водителей трала.
    Использует INSERT OR IGNORE, чтобы избежать ошибок, если ID уже существует.
    """
    try:
        with sqlite3.connect(DB_PATH) as conn:
            cursor = conn.cursor()
            cursor.execute("INSERT OR IGNORE INTO trawl_drivers (user_id) VALUES (?)", (user_id,))
            conn.commit()
    except sqlite3.Error as e:
        # В реальном приложении здесь лучше использовать logging
        print(f"Ошибка при добавлении водителя трала {user_id}: {e}")

def is_trawl_driver(user_id: int) -> bool:
    """
    Проверяет, есть ли ID пользователя в таблице водителей трала.
    Возвращает True, если есть, и False, если нет или произошла ошибка.
    """
    try:
        with sqlite3.connect(DB_PATH) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT 1 FROM trawl_drivers WHERE user_id = ?", (user_id,))
            return cursor.fetchone() is not None
    except sqlite3.Error as e:
        print(f"Ошибка при проверке водителя трала {user_id}: {e}")
        return False

# db/database.py
# ... (весь ваш существующий код) ...

# === НОВАЯ ФУНКЦИЯ ДЛЯ ПОЛУЧЕНИЯ ВСЕХ ВОДИТЕЛЕЙ ТРАЛОВ ===

def get_trawl_driver_ids() -> list[int]:
    """
    Возвращает список user_id всех пользователей из таблицы trawl_drivers.
    """
    try:
        with sqlite3.connect(DB_PATH) as conn:
            cursor = conn.cursor()
            cursor.execute('SELECT user_id FROM trawl_drivers')
            # Преобразуем список кортежей [(123,), (456,)] в простой список [123, 456]
            return [item[0] for item in cursor.fetchall()]
    except sqlite3.Error as e:
        print(f"Ошибка при получении ID водителей трала: {e}")
        return []