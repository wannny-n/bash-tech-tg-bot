# Для безопасности лучше использовать переменные окружения,
# но для старта подойдет и такой вариант.
# Не забудьте вставить сюда токен вашего бота!
import os

import os
from dotenv import load_dotenv
load_dotenv()
BOT_TOKEN = os.getenv("TOKEN")