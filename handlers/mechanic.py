import logging
from aiogram import Router, F
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, CallbackQuery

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

# Создаем роутер, который будет работать для Механика и Админа
router = Router()
router.message.filter(RoleFilter(["Механик", "Админ"]))
router.callback_query.filter(RoleFilter(["Механик", "Админ"]))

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
@router.message(F.text == "✅ Отметить ТО")
async def start_mark_to(message: Message, state: FSMContext):
    await state.clear()
    vehicle_types = sheets_api.get_vehicle_types()
    if not vehicle_types:
        await message.answer("В справочнике не найдены типы техники.")
        return

    await message.answer(
        "Выберите тип техники, для которой было выполнено ТО:",
        reply_markup=get_vehicle_types_keyboard(vehicle_types)
    )
    await state.set_state(MarkTOState.choosing_vehicle_type)


# --- Шаг 1: Выбор типа техники ---
@router.callback_query(MarkTOState.choosing_vehicle_type, VehicleTypeCallback.filter())
async def handle_to_vehicle_type(query: CallbackQuery, callback_data: VehicleTypeCallback, state: FSMContext):
    v_type = callback_data.v_type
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
@router.callback_query(MarkTOState.choosing_vehicle, VehicleCallback.filter())
async def handle_to_vehicle_choice(query: CallbackQuery, callback_data: VehicleCallback, state: FSMContext):
    gos_nomer = callback_data.gos_nomer
    await state.update_data(gos_nomer=gos_nomer)
    await query.message.edit_text(f"Выбрана техника: <b>{gos_nomer}</b>\n\nТеперь выберите тип проведенного ТО:")
    await query.message.edit_reply_markup(reply_markup=get_to_types_keyboard())
    await state.set_state(MarkTOState.choosing_to_type)


# Файл: /handlers/mechanic.py

# ... (импорты и другие хендлеры) ...

# === ПОЛНЫЙ КОД ХЕНДЛЕРА handle_to_type ДЛЯ ЗАМЕНЫ ===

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
        vehicles_with_issues = sheets_api.get_vehicles_for_to()
        summary_text = (
            f"ТО на <b>{gos_nomer}</b> зафиксировано. Спасибо!\n\n"
            f"<b>Текущая ситуация по цеху:</b>\n"
        )
        if not vehicles_with_issues:
            summary_text += "✅ Машин с проблемами по ТО нет."
        else:
            on_repair_count = len(vehicles_with_issues)
            summary_text += f"  - Машин с проблемами по ТО: <b>{on_repair_count}</b> шт.\n"
        await message.answer(summary_text)
    else:
        await message.answer("❗️ Произошла ошибка при сохранении данных.")