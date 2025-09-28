# Файл: /utils/states.py (ПОЛНАЯ ВЕРСИЯ)

from aiogram.fsm.state import State, StatesGroup

class RegistrationState(StatesGroup):
    entering_fio = State()
class ReportState(StatesGroup):
    entering_report_date = State() # <-- Здесь будем вводить дату текстом
    choosing_shift = State()       # <-- Новое состояние для выбора смены
    choosing_day_type = State()
    choosing_vehicle_type = State()
    choosing_vehicle = State()
    entering_vehicle = State()
    entering_work_hours = State()
    entering_repair_hours = State()
    entering_fuel = State()
    choosing_downtime_type = State()
    choosing_condition = State()

# Файл: /utils/states.py
class MarkTOState(StatesGroup):
    choosing_vehicle_type = State() # <-- НОВОЕ
    choosing_vehicle = State()
    choosing_to_type = State()
    entering_fact_data = State()  # <-- ДОБАВЬТЕ ЭТУ СТРОКУ
    entering_comment = State()  # <-- И ЭТУ

# Файл: /utils/states.py
class AddContragentState(StatesGroup):
    entering_contragent_name = State()
    entering_object_name = State()
    choosing_vehicle_type = State() # <-- НОВОЕ
    choosing_gos_nomer = State()    # <-- НОВОЕ
    entering_rate = State()
    entering_start_date = State()

class ManageObjectState(StatesGroup):
    choosing_object_to_close = State()
    confirming_close = State()

class AddPaymentState(StatesGroup):
    choosing_contragent = State()
    entering_payment_amount = State()

# Файл: /utils/states.py
class AdminUserState(StatesGroup):
    choosing_action = State()
    entering_phone_to_add = State()
    choosing_role_to_add = State()
    choosing_user_to_delete = State()
    confirming_delete = State()

# Файл: /utils/states.py
# ... (код других классов) ...

class AddVehicleState(StatesGroup):
    entering_gos_nomer = State()
    entering_model = State()
    entering_fuel_norm = State()

class EditRateState(StatesGroup):
    choosing_driver = State()
    entering_new_rate = State()

# Файл: /utils/states.py
# ... (код других классов) ...

class AddDriverState(StatesGroup):
    entering_phone = State()
    entering_fio = State()
    entering_rate = State()

class WaybillState(StatesGroup):
    waiting_for_photo1 = State()
    waiting_for_photo2 = State()