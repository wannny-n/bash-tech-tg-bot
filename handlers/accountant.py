# Файл: /handlers/accountant.py (НОВЫЙ ФАЙЛ)

import logging
import asyncio
from aiogram import Router, F
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, CallbackQuery, InlineKeyboardButton
from aiogram.filters import StateFilter
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.filters.callback_data import CallbackData

from filters.role_filter import RoleFilter
from utils.states import AddPaymentState, CloseTripPaymentState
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


# === НОВЫЙ ДИАЛОГ "ЗАКРЫТЬ КОМАНДИРОВОЧНЫЕ" ===

class SelectPeriod(CallbackData, prefix="sel_period"):
    period: str


class SelectDriverToPay(CallbackData, prefix="sel_drv_pay"):
    row_num: int


class ConfirmPayment(CallbackData, prefix="conf_pay"):
    action: str
    row_num: int


@router.message(F.text == "🧾 Закрыть командировочные")
async def start_close_trip_payment(message: Message, state: FSMContext):
    await state.clear()
    periods = sheets_api.get_unpaid_trip_periods()
    if not periods:
        await message.answer("На данный момент нет неоплаченных периодов по командировочным.")
        return

    builder = InlineKeyboardBuilder()
    for p in periods:
        builder.button(text=p['period'], callback_data=SelectPeriod(period=p['period']))
    builder.adjust(1)

    await message.answer("<b>Шаг 1/2:</b> Выберите период, за который хотите произвести выплату:",
                         reply_markup=builder.as_markup())
    await state.set_state(CloseTripPaymentState.choosing_period)


@router.callback_query(CloseTripPaymentState.choosing_period, SelectPeriod.filter())
async def handle_period_selection(query: CallbackQuery, callback_data: SelectPeriod, state: FSMContext):
    period = callback_data.period
    await state.update_data(period=period)

    drivers = sheets_api.get_unpaid_drivers_for_period(period)
    if not drivers:
        await query.message.edit_text(
            f"В периоде <b>{period}</b> не найдено машинистов с неоплаченными командировочными. Возможно, данные обновились.")
        await state.clear()
        return

    builder = InlineKeyboardBuilder()

    # В цикле создаем и добавляем кнопки машинистов
    for driver in drivers:
        payment_str = f"{float(driver.get('payment', 0)):,} руб.".replace(',', ' ')
        text = f"{driver.get('fio')} ({payment_str})"

        # <<< ИСПРАВЛЕНИЕ ЗДЕСЬ >>>
        # 1. Создаем объект кнопки InlineKeyboardButton
        button = InlineKeyboardButton(
            text=text,
            callback_data=SelectDriverToPay(row_num=driver.get('row_num')).pack()  # Не забываем .pack()
        )
        # 2. Передаем ГОТОВУЮ кнопку в .row()
        builder.row(button)

    # После цикла создаем и добавляем кнопку "Назад"
    back_button = InlineKeyboardButton(text="« Назад к выбору периода", callback_data="back_to_periods")
    builder.row(back_button)

    await query.message.edit_text(f"<b>Шаг 2/2:</b> Выбран период <b>{period}</b>.\n\nВыберите машиниста для оплаты:",
                                  reply_markup=builder.as_markup())
    await state.set_state(CloseTripPaymentState.choosing_driver)

@router.callback_query(CloseTripPaymentState.choosing_driver, SelectDriverToPay.filter())
async def handle_driver_selection(query: CallbackQuery, callback_data: SelectDriverToPay, state: FSMContext):
    row_num = callback_data.row_num

    # Находим данные по машинисту из текста кнопки, чтобы не делать лишний запрос к таблице
    driver_info_text = ""
    for row in query.message.reply_markup.inline_keyboard:
        button = row[0]
        if button.callback_data == callback_data.pack():
            driver_info_text = button.text
            break

    # Парсим ФИО и сумму
    parts = driver_info_text.rsplit(' (', 1)
    fio = parts[0]
    payment = parts[1][:-5] if len(parts) > 1 else "N/A"  # убираем " руб)"

    builder = InlineKeyboardBuilder()
    builder.button(text="✅ Оплатить", callback_data=ConfirmPayment(action="pay", row_num=row_num))
    builder.button(text="« Назад к списку", callback_data="back_to_drivers")
    builder.adjust(1)

    await query.message.edit_text(
        f"<b>Подтверждение оплаты:</b>\n\n"
        f"<b>Машинист:</b> {fio}\n"
        f"<b>Сумма к выплате:</b> {payment} руб.\n\n"
        f"Отметить эту выплату как <b>'Оплачен'</b>?",
        reply_markup=builder.as_markup()
    )
    await state.set_state(CloseTripPaymentState.confirming_payment)


@router.callback_query(CloseTripPaymentState.confirming_payment, ConfirmPayment.filter(F.action == "pay"))
async def process_payment_confirmation(query: CallbackQuery, callback_data: ConfirmPayment, state: FSMContext):
    row_num = callback_data.row_num
    success = sheets_api.mark_trip_payment_as_paid(row_num)

    if success:
        await query.answer("✅ Статус изменен на 'Оплачен'", show_alert=True)
        user_data = await state.get_data()
        period = user_data.get("period")

        drivers = sheets_api.get_unpaid_drivers_for_period(period)
        if not drivers:
            await query.message.edit_text(f"✅ Отлично! Все командировочные за период <b>{period}</b> выплачены.")
            await state.clear()
            return

        builder = InlineKeyboardBuilder()
        # Применяем ту же самую исправленную логику
        for driver in drivers:
            payment_str = f"{float(driver.get('payment', 0)):,} руб.".replace(',', ' ')
            text = f"{driver.get('fio')} ({payment_str})"

            # <<< ИСПРАВЛЕНИЕ ЗДЕСЬ >>>
            button = InlineKeyboardButton(
                text=text,
                callback_data=SelectDriverToPay(row_num=driver.get('row_num')).pack()
            )
            builder.row(button)

        back_button = InlineKeyboardButton(text="« Назад к выбору периода", callback_data="back_to_periods")
        builder.row(back_button)

        await query.message.edit_text(
            f"Выберите следующего машиниста для оплаты за период <b>{period}</b>:",
            reply_markup=builder.as_markup()
        )
        await state.set_state(CloseTripPaymentState.choosing_driver)
    else:
        await query.answer("❗️ Ошибка при обновлении статуса", show_alert=True)
        await query.message.edit_text("Произошла ошибка. Попробуйте снова.")
        await state.clear()


# --- Навигация "Назад" ---
@router.callback_query(StateFilter(CloseTripPaymentState), F.data == "back_to_drivers")
async def back_to_driver_list(query: CallbackQuery, state: FSMContext):
    # Просто эмулируем нажатие на кнопку выбора периода
    user_data = await state.get_data()
    period = user_data.get("period")
    await handle_period_selection(query, SelectPeriod(period=period), state)


@router.callback_query(StateFilter(CloseTripPaymentState), F.data == "back_to_periods")
async def back_to_period_list(query: CallbackQuery, state: FSMContext):
    # Просто эмулируем нажатие на кнопку старта диалога
    await start_close_trip_payment(query.message, state)
    # Нужно отредактировать сообщение, чтобы убрать инлайн клавиатуру
    await query.message.edit_reply_markup(reply_markup=None)