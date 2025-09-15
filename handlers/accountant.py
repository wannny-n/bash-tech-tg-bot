# Файл: /handlers/accountant.py (НОВЫЙ ФАЙЛ)

import logging
import asyncio
from aiogram import Router, F
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, CallbackQuery
from aiogram.filters import StateFilter
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.filters.callback_data import CallbackData

from filters.role_filter import RoleFilter
from utils.states import AddPaymentState
from google_sheets import sheets_api

router = Router()
router.message.filter(RoleFilter(["Бухгалтер", "Админ"]))
router.callback_query.filter(RoleFilter(["Бухгалтер", "Админ"]))


# --- CallbackData и клавиатура ---
class SelectContragentForPayment(CallbackData, prefix="pay_contr"):
    row_num: int
    name: str


def get_contragents_for_payment_keyboard(contragents: list[dict]):
    builder = InlineKeyboardBuilder()
    for contr in contragents:
        builder.button(
            text=contr.get('name'),
            callback_data=SelectContragentForPayment(row_num=contr.get('row_num'), name=contr.get('name'))
        )
    builder.adjust(1)
    return builder.as_markup()


# --- Начало диалога ---
@router.message(F.text == "💸 Внести оплату")
async def start_add_payment(message: Message, state: FSMContext):
    await state.clear()
    contragents = sheets_api.get_all_contragents()
    if not contragents:
        await message.answer("В системе пока нет контрагентов для внесения оплат.")
        return

    await message.answer(
        "Выберите контрагента, от которого поступила оплата:",
        reply_markup=get_contragents_for_payment_keyboard(contragents)
    )
    await state.set_state(AddPaymentState.choosing_contragent)


# --- Обработка отмены ---
@router.message(StateFilter(AddPaymentState), F.text.casefold() == "отмена")
async def cancel_handler(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Действие отменено.")


# --- Шаг 1: Выбор контрагента ---
@router.callback_query(AddPaymentState.choosing_contragent, SelectContragentForPayment.filter())
async def handle_contragent_for_payment(query: CallbackQuery, callback_data: SelectContragentForPayment,
                                        state: FSMContext):
    await state.update_data(row_num=callback_data.row_num, name=callback_data.name)
    await query.message.edit_text(
        f"Выбран контрагент: <b>{callback_data.name}</b>\n\nВведите сумму поступившей оплаты (только число):")
    await state.set_state(AddPaymentState.entering_payment_amount)


# --- Шаг 2: Ввод суммы и завершение ---
@router.message(AddPaymentState.entering_payment_amount)
async def enter_payment_amount(message: Message, state: FSMContext):
    try:
        amount = float(message.text.strip().replace(',', '.'))
        if amount <= 0:
            await message.answer("Сумма должна быть положительным числом. Попробуйте еще раз.")
            return

        user_data = await state.get_data()
        row_num = user_data.get("row_num")
        contragent_name = user_data.get("name")
        await state.clear()

        success = sheets_api.add_payment(row_num, amount)

        if success:
            await message.answer(
                f"✅ Оплата от <b>{contragent_name}</b> на сумму <b>{amount:,}</b> руб. зачислена.".replace(',', ' '))

            await asyncio.sleep(2)  # Даем таблице время на пересчет
            summary = sheets_api.get_contragent_summary(contragent_name)

            response_text = f"<b>Итог по контрагенту «{contragent_name}»:</b>\n"
            if summary:
                response_text += (
                    f"  - Общая реализация: <b>{summary['total_realization']:,}</b> руб.\n"
                    f"  - Сумма оплат: <b>{summary['total_payment']:,}</b> руб.\n"
                    f"  - Дебиторская задолженность: <b>{summary['debt']:,}</b> руб."
                ).replace(',', ' ')
            else:
                response_text += "Не удалось получить финансовую сводку."

            await message.answer(response_text)
        else:
            await message.answer("❗️ Произошла ошибка при сохранении данных. Обратитесь к администратору.")

    except (ValueError, TypeError):
        await message.answer(
            "<b>Неверный формат суммы.</b> Пожалуйста, введите только число (например, 150000.50) или напишите 'отмена'.")
