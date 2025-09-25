import logging
import os

import cv2
import numpy as np
import requests
import shutil
from PIL import Image
from fpdf import FPDF

from dotenv import load_dotenv

# Загружаем переменные окружения из .env файла
load_dotenv()

# --- Конфигурация Veryfi API ---
VERYFI_CLIENT_ID = os.getenv("VERYFI_CLIENT_ID")
VERYFI_API_KEY = os.getenv("VERYFI_API_KEY")
VERYFI_USERNAME = os.getenv("VERYFI_USERNAME")


def process_image(input_path: str, output_path: str) -> str:
    """
    Двухступенчатая обработка:
    1. Отправляет изображение в Veryfi API для выпрямления.
    2. Принудительно преобразует результат в контрастный Ч/Б скан с помощью OpenCV.
    """
    temp_veryfi_path = output_path.replace('.jpg', '_veryfi.jpg')

    try:
        logging.info(f"Этап 1: Отправка {input_path} в Veryfi API...")

        if not all([VERYFI_CLIENT_ID, VERYFI_API_KEY, VERYFI_USERNAME]):
            raise ValueError("Не все ключи Veryfi API загружены.")

        headers = {
            "Accept": "application/json",
            "CLIENT-ID": VERYFI_CLIENT_ID,
            "AUTHORIZATION": f"apikey {VERYFI_USERNAME}:{VERYFI_API_KEY}"
        }

        with open(input_path, 'rb') as f:
            files = {'file': (os.path.basename(input_path), f, 'image/jpeg')}
            response = requests.post(
                'https://api.veryfi.com/api/v8/partner/documents',
                headers=headers,
                files=files
            )

        response.raise_for_status()
        processed_data = response.json()

        img_url = processed_data.get('img_url')
        if not img_url:
            raise ValueError("Veryfi API не вернул ссылку на обработанное изображение.")

        img_response = requests.get(img_url)
        img_response.raise_for_status()

        with open(temp_veryfi_path, 'wb') as f:
            f.write(img_response.content)

        logging.info(f"Этап 1 завершен. Результат от Veryfi сохранен.")

    except Exception as e:
        logging.error(f"Ошибка на Этапе 1 (Veryfi API): {e}")
        try:
            # Если Veryfi упал, работаем с оригиналом
            shutil.copy(input_path, temp_veryfi_path)
            logging.warning("Veryfi API не сработал. Обрабатывается оригинал фото.")
        except Exception as copy_e:
            logging.error(f"Не удалось скопировать оригинальное фото: {copy_e}")
            return "error"

    # --- ЭТАП 2: АГРЕССИВНОЕ ПРЕОБРАЗОВАНИЕ В Ч/Б СКАН ---
    try:
        logging.info(f"Этап 2: Преобразование в Ч/Б скан...")
        image = cv2.imread(temp_veryfi_path)
        if image is None:
            raise ValueError("Не удалось прочитать промежуточное изображение.")

        # 1. Преобразуем в оттенки серого
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)

        # 2. Применяем размытие, чтобы убрать мелкий шум
        gray = cv2.medianBlur(gray, 3)

        # 3. Адаптивная бинаризация - главный шаг для "отбеливания"
        # Этот метод превратит фон в белый, а текст - в черный
        final_image = cv2.adaptiveThreshold(
            gray, 255,
            cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
            cv2.THRESH_BINARY,
            21,  # Размер блока анализа (больше, для более "грязных" фонов)
            3  # Константа "агрессивности"
        )

        # Сохраняем финальный Ч/Б результат
        cv2.imwrite(output_path, final_image)
        logging.info("Этап 2 (Ч/Б преобразование) успешно выполнен.")

        return "success"

    except Exception as e:
        logging.error(f"Ошибка на Этапе 2 (Ч/Б преобразование): {e}")
        try:
            # Если и тут ошибка, просто копируем то, что прислал Veryfi
            shutil.copy(temp_veryfi_path, output_path)
            logging.warning("Ошибка Ч/Б преобразования. Сохранен результат от Veryfi.")
            return "success"
        except Exception as copy_e:
            logging.error(f"Не удалось скопировать даже промежуточное фото: {copy_e}")
            return "error"
    finally:
        if os.path.exists(temp_veryfi_path):
            os.remove(temp_veryfi_path)

def create_pdf_from_images(image_paths: list, output_path: str):
    """
    Создает PDF-файл из списка изображений, каждое на своей странице.
    """
    pdf = FPDF()
    for image_path in image_paths:
        try:
            with Image.open(image_path) as img:
                width, height = img.size
                # Добавляем страницу, выбирая ориентацию (портретную или альбомную)
                pdf.add_page(orientation='P' if height > width else 'L')

                # Масштабируем изображение, чтобы оно вписалось в страницу с отступами
                page_width = pdf.w - 20
                page_height = pdf.h - 20

                ratio = min(page_width / width, page_height / height)

                new_width = width * ratio
                new_height = height * ratio

                # Центрируем изображение на странице
                x = (pdf.w - new_width) / 2
                y = (pdf.h - new_height) / 2

                pdf.image(image_path, x=x, y=y, w=new_width, h=new_height)
        except Exception as e:
            logging.error(f"Не удалось добавить изображение {image_path} в PDF: {e}")

    pdf.output(output_path)
