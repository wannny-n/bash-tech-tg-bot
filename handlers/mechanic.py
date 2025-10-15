import logging
from aiogram import Router, F
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, CallbackQuery
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram import html

from filters.role_filter import RoleFilter
from utils.states import MarkTOState
from keyboards.inline import (
    get_to_types_keyboard, SelectTOType
)
from google_sheets import sheets_api
from handlers.driver import (
    get_vehicle_types_keyboard, VehicleTypeCallback,
    get_vehicles_keyboard, VehicleCallback
)
from handlers.trawl_driver import start_trawl_to_scenario

# Создаем роутер, который будет работать для Механика и Админа
router = Router()
router.message.filter(RoleFilter(["Машинист", "Механик", "Админ"]))
router.callback_query.filter(RoleFilter(["Машинист", "Механик", "Админ"]))

# Список материалов, по которым будем последовательно задавать вопросы
MATERIALS_TO_ASK = [
    'Моторное масло (ДВС)', 'Гидравлическое масло', 'Масло в трансмиссии (КПП, ГТ)',
    'Антифриз', 'Масло в ведущих мостах, вальце', 'Фильтры Масла ДВС',
    'Фильтры Топливные', 'Фильтры Воздушный', 'Фильтры Гидравлические', 'Фильтры кпп гтр'
]


# --- Хендлер для кнопки "Статус ТО" (без изменений) ---
@router.message(F.text == "🛠️ Статус ТО")
async def show_to_status(message: Message):
    vehicles_with_issues = sheets_api.get_vehicles_for_to()
    if not vehicles_with_issues:
        await message.answer("✅ Отлично! Техники, требующей срочного ТО, не найдено.")
        return

    status_text = "<b>Текущий статус по ТО:</b>\n\n"
    for vehicle in vehicles_with_issues:
        gos_nomer = vehicle.get('gos_nomer')
        hours_left = sheets_api.to_float(vehicle.get('hours_left'))  # Используем to_float для безопасности

        if hours_left < 0:
            status_text += f"🚨 <b>{gos_nomer}</b> - ПРОСРОЧКА на {-hours_left} ч.\n"
        else:
            status_text += f"⚠️ <b>{gos_nomer}</b> - осталось {hours_left} ч.\n"

    await message.answer(status_text)


# --- Начало диалога отметки ТО ---
# handlers/mechanic.py

# ... (импорты, убедитесь, что get_user_role импортируется)
from db.database import get_user_role, is_trawl_driver


# ... (код роутера) ...

@router.message(F.text == "✅ Отметить ТО")
async def start_mark_to(message: Message, state: FSMContext):
    await state.clear()

    user_id = message.from_user.id
    # --- ИЗМЕНЕНИЕ ЗДЕСЬ ---
    user_role = get_user_role(user_id)  # Используем имя функции из вашего файла
    # ------------------------

    user_is_trawl_driver = is_trawl_driver(user_id)

    if user_role == "Машинист" and user_is_trawl_driver:
        builder = InlineKeyboardBuilder()
        builder.button(text="Трал (DAF/Shacman)", callback_data=VehicleTypeCallback(v_type="Трал"))
        keyboard = builder.as_markup()
        prompt_text = "Выберите тип техники для отметки ТО:"

    elif user_role == "Машинист" and not user_is_trawl_driver:
        await message.answer("Эта функция доступна только для водителей тралов, механиков и администраторов.")
        return

    else:  # (user_role in ["Механик", "Админ"])
        vehicle_types = sheets_api.get_vehicle_types()
        if not vehicle_types:
            await message.answer("В справочнике не найдены типы техники.")
            return
        keyboard = get_vehicle_types_keyboard(vehicle_types)
        prompt_text = "Выберите тип техники, для которой было выполнено ТО:"

    await message.answer(prompt_text, reply_markup=keyboard)
    await state.set_state(MarkTOState.choosing_vehicle_type)


# ... (остальной код файла остается без изменений)

# --- Шаг 1: Выбор типа техники ---
@router.callback_query(MarkTOState.choosing_vehicle_type, VehicleTypeCallback.filter())
async def handle_to_vehicle_type(query: CallbackQuery, callback_data: VehicleTypeCallback, state: FSMContext):
    v_type = callback_data.v_type

    # ЕСЛИ ВЫБРАН ТРАЛ - ВЫЗЫВАЕМ ФУНКЦИЮ ИЗ ДРУГОГО ФАЙЛА
    if v_type == "Трал":
        # Передаем управление в trawl_driver.py
        await start_trawl_to_scenario(query, state)

    # ИНАЧЕ - ПРОДОЛЖАЕМ СТАРЫЙ СЦЕНАРИЙ ДЛЯ СПЕЦТЕХНИКИ
    else:
        vehicles = sheets_api.get_vehicles_by_type(v_type)
        if not vehicles:
            await query.message.answer("Для этого типа не найдено машин в справочнике.")
            await state.clear()
            return

        await query.message.edit_text(
            f"Выбран тип: <b>{v_type}</b>\n\nТеперь выберите машину:",
            reply_markup=get_vehicles_keyboard(vehicles)
        )
        await state.set_state(MarkTOState.choosing_vehicle)
# --- Шаг 2: Выбор конкретной машины ---
# Файл: /handlers/mechanic.py

# ... (импорты и другой код) ...

# Вспомогательная функция для определения предыдущего ТО с учетом ЦИКЛОВ
def get_previous_to(next_to_value_str: str) -> str:
    """Определяет предыдущее ТО, корректно обрабатывая цикл в 2000 моточасов."""
    try:
        next_to_value = int(next_to_value_str)
    except (ValueError, TypeError):
        return "N/A" # Если значение некорректно

    # Базовая карта шагов ТО
    to_steps = [250, 500, 750, 1000, 1250, 1500, 1750, 2000]

    # Определяем "локальный" шаг внутри цикла 2000 часов
    local_step = next_to_value % 2000
    if local_step == 0: # Если это конец цикла (2000, 4000, ...)
        local_step = 2000

    # Находим индекс текущего шага в базовой карте
    try:
        current_index = to_steps.index(local_step)
    except ValueError:
        return "N/A" # Нестандартный шаг

    # Если это первый шаг в цикле (250), то предыдущий - это конец прошлого цикла (0, 2000, 4000...)
    if current_index == 0:
        previous_to_value = next_to_value - 250
    # Для всех остальных шагов
    else:
        previous_local_step = to_steps[current_index - 1]
        previous_to_value = (next_to_value - local_step) + previous_local_step

    return str(previous_to_value)


# --- Шаг 2: Выбор конкретной машины (ЗАМЕНИТЬ НА ЭТУ ВЕРСИЮ) ---
# handlers/mechanic.py

# ... (импорты и другой код до этой функции)


@router.callback_query(MarkTOState.choosing_vehicle, VehicleCallback.filter())
async def handle_to_vehicle_choice(query: CallbackQuery, callback_data: VehicleCallback, state: FSMContext):
    gos_nomer = callback_data.gos_nomer
    await state.update_data(gos_nomer=gos_nomer)

    # --- ИСПРАВЛЕННЫЙ БЛОК ПОЛУЧЕНИЯ СВОДКИ (ДЛЯ GSPREAD) ---
    info_text = ""
    try:
        # 1. Получаем объект таблицы через вашу функцию
        spreadsheet = sheets_api.get_spreadsheet()
        if spreadsheet:
            worksheet_tracker = spreadsheet.worksheet("to_tracker")

            # 2. Ищем нужную ячейку с госномером в первом столбце
            cell = worksheet_tracker.find(gos_nomer, in_column=1)

            if cell:
                # 3. Получаем всю строку, где найдена ячейка
                row_data = worksheet_tracker.row_values(cell.row)

                # Извлекаем данные по индексам (A=0, B=1, C=2, D=3, E=4)
                current_hours = row_data[1] if len(row_data) > 1 else 'N/A'
                next_to = row_data[2] if len(row_data) > 2 else 'N/A'
                status = row_data[4] if len(row_data) > 4 else 'N/A'

                previous_to = get_previous_to(next_to)
                safe_status = html.quote(status)  # Экранируем HTML символы

                info_text = (
                    f"\n<b>Сводка по технике:</b>\n"
                    f"  - Текущая наработка: <b>{current_hours} ч.</b>\n"
                    f"  - Предыдущее ТО было на: <b>{previous_to} ч.</b>\n"
                    f"  - Следующее плановое ТО: <b>{next_to} ч.</b>\n"
                )
                if status and status != "ОК":
                    info_text += f"  - <b>Текущий статус: {safe_status}</b> 🚨\n"

    except Exception as e:
        logging.warning(f"Не удалось получить сводку по ТО для {gos_nomer}: {e}")
    # --- КОНЕЦ ИСПРАВЛЕННОГО БЛОКА ---

    message_text = f"Выбрана техника: <b>{gos_nomer}</b>\n{info_text}\nТеперь выберите тип проведенного ТО:"

    await query.message.edit_text(message_text)
    await query.message.edit_reply_markup(reply_markup=get_to_types_keyboard())

    await state.set_state(MarkTOState.choosing_to_type)

@router.callback_query(MarkTOState.choosing_to_type, SelectTOType.filter())
async def handle_to_type(query: CallbackQuery, callback_data: SelectTOType, state: FSMContext):
    to_type_value = callback_data.to_type  # Получаем строковое значение, например "250"
    await state.update_data(to_type=to_type_value)

    user_data = await state.get_data()
    gos_nomer = user_data.get("gos_nomer")

    # Получаем тип техники (например, "Каток") для поиска нормативов
    vehicle_type = sheets_api.get_vehicle_type_by_gosnomer(gos_nomer)
    if not vehicle_type:
        await query.message.answer("Не удалось определить тип для этой техники. Проверьте справочник `handbook`.")
        await state.clear()
        return

    # Получаем нормативы для этого типа техники и вида ТО
    norms = sheets_api.get_to_norms(vehicle_type, to_type_value)

    norms_text = "\n".join([f"  - {key}: <b>{value}</b>" for key, value in norms.items()])
    if not norms_text:
        norms_text = "Нормативы для этого вида ТО не заданы в справочнике `to_handbook`."

    # Формируем красивый текст для отображения пользователю (например, "ТО-250 ч")
    to_type_text_for_user = f"ТО-{to_type_value} ч"

    await query.message.edit_text(
        f"Выбран вид: <b>{to_type_text_for_user}</b>\n\n"
        f"<b>Плановый расход для '{vehicle_type}':</b>\n{norms_text}\n\n"
        "Теперь введите <b>фактический</b> расход материалов."
    )

    # Инициализируем данные для "карусели" вопросов
    await state.update_data(fact_data={}, materials_to_ask=MATERIALS_TO_ASK.copy())
    await ask_next_material(query.message, state)

# --- "Карусель" вопросов о фактическом расходе ---
async def ask_next_material(message: Message, state: FSMContext):
    user_data = await state.get_data()
    materials_left = user_data.get('materials_to_ask', [])

    if not materials_left:
        await message.answer("Все расходы учтены. Введите комментарий к работе (или '-' если нет):")
        await state.set_state(MarkTOState.entering_comment)
        return

    next_material = materials_left.pop(0)
    await state.update_data(materials_to_ask=materials_left, current_material=next_material)
    await message.answer(f"Введите факт. расход для: <b>{next_material}</b>\n(если не было - введите 0)")
    await state.set_state(MarkTOState.entering_fact_data)


@router.message(MarkTOState.entering_fact_data)
async def handle_fact_data(message: Message, state: FSMContext):
    try:
        amount = sheets_api.to_float(message.text)
        user_data = await state.get_data()
        current_material = user_data.get('current_material')
        fact_data = user_data.get('fact_data', {})
        fact_data[current_material] = amount
        await state.update_data(fact_data=fact_data)
        await ask_next_material(message, state)
    except (ValueError, TypeError):
        await message.answer("Пожалуйста, введите число.")


# --- Финальный шаг: ввод комментария и сохранение ---
# Файл: /handlers/mechanic.py

# ... (импорты и другие хендлеры до этого) ...

# --- Финальный шаг: ввод комментария и сохранение (ЗАМЕНИТЬ НА ЭТУ ВЕРСИЮ) ---
@router.message(MarkTOState.entering_comment)
async def handle_comment_and_finish(message: Message, state: FSMContext):
    comment = message.text
    user_data = await state.get_data()
    fact_data = user_data.get('fact_data', {})
    fact_data['comment'] = comment

    gos_nomer = user_data.get('gos_nomer')

    success = sheets_api.mark_to_as_done(
        gos_nomer=gos_nomer,
        to_type=user_data.get('to_type'),
        user_full_name=message.from_user.full_name,
        fact_data=fact_data
    )

    await state.clear()

    if success:
        # Получаем обновленный список машин с проблемами
        vehicles_with_issues = sheets_api.get_vehicles_for_to()

        summary_text = (
            f"✅ ТО на <b>{gos_nomer}</b> зафиксировано. Спасибо!\n\n"
            f"<b>Текущая ситуация по цеху:</b>\n"
        )

        if not vehicles_with_issues:
            summary_text += "👍 Отлично! Машин с проблемами по ТО нет."
        else:
            # --- НАЧАЛО ИЗМЕНЕНИЙ ---
            summary_text += "👇 <b>Техника, требующая внимания:</b>\n"

            problem_lines = []
            for vehicle in vehicles_with_issues:
                v_gos_nomer = vehicle.get('gos_nomer')
                # Безопасно преобразуем часы в число
                hours_left = sheets_api.to_float(vehicle.get('hours_left'))

                if hours_left < 0:
                    # abs() убирает минус для красивого вывода
                    line = f"  🚨 <b>{v_gos_nomer}</b> - ПРОСРОЧКА на {abs(hours_left):g} ч."
                else:
                    line = f"  ⚠️ <b>{v_gos_nomer}</b> - осталось {hours_left:g} ч."
                problem_lines.append(line)

            # Соединяем все строки в один текст
            summary_text += "\n".join(problem_lines)
            # --- КОНЕЦ ИЗМЕНЕНИЙ ---

        await message.answer(summary_text)
    else:
        await message.answer("❗️ Произошла ошибка при сохранении данных.")
