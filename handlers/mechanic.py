# Файл: /handlers/mechanic.py (НОВЫЙ ФАЙЛ)

import logging
from aiogram import Router, F
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, CallbackQuery

from filters.role_filter import RoleFilter
from utils.states import MarkTOState
from keyboards.inline import (
    get_vehicles_for_to_keyboard, SelectVehicleForTO,
    get_to_types_keyboard, SelectTOType
)
from google_sheets import sheets_api
from handlers.driver import ( # Импортируем готовые клавиатуры
    get_vehicle_types_keyboard, VehicleTypeCallback,
    get_vehicles_keyboard, VehicleCallback
)
# Создаем роутер, который будет работать только для пользователей с ролью "Механик"
router = Router()
router.message.filter(RoleFilter(["Механик", "Админ"]))
router.callback_query.filter(RoleFilter(["Механик", "Админ"]))


# --- Хендлер для кнопки "Статус ТО" ---
@router.message(F.text == "🛠️ Статус ТО")
async def show_to_status(message: Message):
    vehicles_with_issues = sheets_api.get_vehicles_for_to()
    if not vehicles_with_issues:
        await message.answer("✅ Отлично! Техники, требующей срочного ТО, не найдено.")
        return

    status_text = "<b>Текущий статус по ТО:</b>\n\n"
    for vehicle in vehicles_with_issues:
        gos_nomer = vehicle.get('gos_nomer')
        hours_left = vehicle.get('hours_left')
        if float(hours_left) < 0:
            status_text += f"🚨 <b>{gos_nomer}</b> - ПРОСРОЧКА на {-float(hours_left)} ч.\n"
        else:
            status_text += f"⚠️ <b>{gos_nomer}</b> - осталось {hours_left} ч.\n"

    await message.answer(status_text)


# --- Начало диалога отметки ТО ---
@router.message(F.text == "✅ Отметить ТО")
async def start_mark_to(message: Message, state: FSMContext):
    """
    Начинает диалог отметки ТО с выбора ТИПА техники.
    """
    await state.clear()

    # Получаем список всех типов техники из handbook
    vehicle_types = sheets_api.get_vehicle_types()
    if not vehicle_types:
        await message.answer("В справочнике не найдены типы техники. Сначала добавьте их в режиме Админа.")
        return

    await message.answer(
        "Выберите тип техники, для которой было выполнено ТО:",
        reply_markup=get_vehicle_types_keyboard(vehicle_types)
    )
    # Переводим в состояние выбора типа техники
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
    await query.message.edit_reply_markup(reply_markup=get_to_types_keyboard())  # get_to_types_keyboard из inline.py
    await state.set_state(MarkTOState.choosing_to_type)


# --- Шаг 2: Выбор типа ТО и завершение ---
@router.callback_query(MarkTOState.choosing_to_type, SelectTOType.filter())
async def handle_to_type(query: CallbackQuery, callback_data: SelectTOType, state: FSMContext):
    to_type = callback_data.to_type
    user_data = await state.get_data()
    gos_nomer = user_data.get("gos_nomer")

    await query.message.edit_text(f"Принято: для техники <b>{gos_nomer}</b> выполнено <b>{to_type}</b>.")

    # Вызываем функцию для обновления таблиц
    success = sheets_api.mark_to_as_done(
        gos_nomer=gos_nomer,
        to_type=to_type,
        user_full_name=query.from_user.full_name
    )

    await state.clear()

    # Финальное уведомление по ТЗ
    if success:
        # Получаем свежие данные для сводки
        vehicles_with_issues = sheets_api.get_vehicles_for_to()

        summary_text = (
            f"ТО на <b>{gos_nomer}</b> зафиксировано. Спасибо!\n\n"
            f"<b>Текущая ситуация по цеху:</b>\n"
        )
        if not vehicles_with_issues:
            summary_text += "✅ Машин с проблемами по ТО нет."
        else:
            on_repair_count = len(vehicles_with_issues)  # Упрощенно, пока считаем все проблемы ремонтом
            summary_text += f"  - Машин с проблемами по ТО: <b>{on_repair_count}</b> шт.\n"

        await query.message.answer(summary_text)
    else:
        await query.message.answer(
            "❗️ Произошла ошибка при сохранении данных. Пожалуйста, проверьте логи или обратитесь к администратору.")
