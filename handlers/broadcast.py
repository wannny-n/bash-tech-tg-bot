# Файл: handlers/broadcast.py

import asyncio
import logging
from aiogram import Router, F, Bot
from aiogram.filters import StateFilter, Command
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, CallbackQuery
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.filters.callback_data import CallbackData

from db import database as db
from filters.role_filter import RoleFilter
from utils.states import BroadcastState

router = Router()
# Доступ к рассылке есть у Админов (и Создателей, если ты их оставил)
router.message.filter(RoleFilter(["Админ", "Создатель"]))
router.callback_query.filter(RoleFilter(["Админ", "Создатель"]))

class BroadcastTarget(CallbackData, prefix="br_target"):
    role: str

# === БЛОК РАССЫЛКИ ===
@router.message(Command('broad'))
@router.message(F.text == "📢 Рассылка")
async def start_broadcast(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Вы начали создание рассылки.\n"
        "Отправьте сообщение, которое будет разослано пользователям.\n"
        "Вы можете использовать <b>HTML-теги</b> для форматирования."
    )
    await state.set_state(BroadcastState.entering_message)


@router.message(BroadcastState.entering_message)
async def enter_broadcast_message(message: Message, state: FSMContext):
    # Сохраняем и текст, и ID сообщения, чтобы можно было его переслать без потери форматирования
    await state.update_data(
        broadcast_message_id=message.message_id,
        chat_id=message.chat.id
    )

    builder = InlineKeyboardBuilder()
    # Добавляем кнопки для выбора целевой аудитории
    builder.button(text="Всем", callback_data=BroadcastTarget(role="all").pack())
    builder.button(text="Машинистам", callback_data=BroadcastTarget(role="Машинист").pack())
    builder.button(text="Механикам", callback_data=BroadcastTarget(role="Механик").pack())
    builder.button(text="Менеджерам", callback_data=BroadcastTarget(role="Менеджер").pack())
    builder.button(text="Бухгалтерам", callback_data=BroadcastTarget(role="Бухгалтер").pack())
    builder.button(text="Админам", callback_data=BroadcastTarget(role="Админ").pack())
    builder.button(text="❌ Отмена", callback_data="cancel_broadcast")
    builder.adjust(2)

    await message.answer(
        "Ваше сообщение для рассылки готово. Вот предпросмотр:",
    )
    # Отправляем копию сообщения для наглядности
    await message.copy_to(chat_id=message.chat.id)
    await message.answer(
        "<b>Кому отправить это сообщение?</b>",
        reply_markup=builder.as_markup()
    )
    await state.set_state(BroadcastState.choosing_target)


@router.callback_query(BroadcastState.choosing_target, BroadcastTarget.filter())
async def confirm_broadcast(query: CallbackQuery, callback_data: BroadcastTarget, state: FSMContext, bot: Bot):
    target_role = callback_data.role
    await state.update_data(target_role=target_role)

    builder = InlineKeyboardBuilder()
    builder.button(text="✅ Да, отправить", callback_data="confirm_send")
    builder.button(text="❌ Нет, отмена", callback_data="cancel_broadcast")

    target_text_map = {
        "all": "всем пользователям",
        "Машинист": "всем Машинистам",
        "Механик": "всем Механикам",
        "Менеджер": "всем Менеджерам",
        "Бухгалтер": "всем Бухгалтерам",
        "Админ": "всем Админам"
    }
    target_text = target_text_map.get(target_role, "выбранной группе")

    await query.message.edit_text(
        f"Вы уверены, что хотите отправить это сообщение <b>{target_text}</b>?",
        reply_markup=builder.as_markup()
    )
    await state.set_state(BroadcastState.confirming)


@router.callback_query(BroadcastState.confirming, F.data == "confirm_send")
async def process_broadcast(query: CallbackQuery, state: FSMContext, bot: Bot):
    user_data = await state.get_data()
    message_id = user_data.get('broadcast_message_id')
    from_chat_id = user_data.get('chat_id')
    target_role = user_data.get('target_role')
    await state.clear()

    if not all([message_id, from_chat_id, target_role]):
        await query.message.edit_text("❗️ Ошибка: данные для рассылки утеряны. Попробуйте снова.")
        return

    if target_role == "all":
        users = db.get_all_users()
    else:
        users = db.get_users_by_role(target_role)

    if not users:
        await query.message.edit_text("❗️ В базе данных не найдено пользователей для этой рассылки.")
        return

    sent_count = 0
    failed_count = 0
    await query.message.edit_text(f"🚀 Начинаю рассылку для {len(users)} пользователей...")

    for user in users:
        user_id = user[0]
        try:
            # Используем copy_message, чтобы сохранить все: текст, фото, видео, кнопки и т.д.
            await bot.copy_message(chat_id=user_id, from_chat_id=from_chat_id, message_id=message_id)
            sent_count += 1
            await asyncio.sleep(0.1) # Задержка для обхода лимитов Telegram
        except Exception as e:
            failed_count += 1
            logging.warning(f"Не удалось отправить сообщение пользователю {user_id}: {e}")

    await query.message.answer(
        "✅ <b>Рассылка завершена!</b>\n\n"
        f"👍 Отправлено: <b>{sent_count}</b>\n"
        f"👎 Не удалось доставить: <b>{failed_count}</b>"
    )

@router.callback_query(StateFilter(BroadcastState), F.data == "cancel_broadcast")
async def cancel_broadcast(query: CallbackQuery, state: FSMContext):
    await state.clear()
    await query.message.edit_text("Рассылка отменена.")
