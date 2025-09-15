# Файл: /filters/role_filter.py (небольшое, но важное изменение)
from aiogram.filters import Filter
from aiogram.types import Message, CallbackQuery # Добавляем CallbackQuery
from typing import Union # Добавляем Union

from db.database import get_user_role

class RoleFilter(Filter):
    def __init__(self, allowed_roles: list[str]) -> None: # Меняем название на allowed_roles
        self.allowed_roles = allowed_roles

    async def __call__(self, event: Union[Message, CallbackQuery]) -> bool: # Работаем с event
        user_role = get_user_role(event.from_user.id)
        return user_role in self.allowed_roles