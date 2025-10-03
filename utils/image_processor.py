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


# <<< НОВАЯ ФУНКЦИЯ ДЛЯ ПОИСКА И ОБРЕЗКИ ДОКУМЕНТА >>>
def find_and_crop_document(input_path: str, output_path: str) -> bool:
    """
    Ищет на изображении самый большой четырехугольный контур (похожий на документ)
    и выполняет коррекцию перспективы ("сканирование").
    Возвращает True в случае успеха, False - если контур не найден.
    """
    try:
        logging.info(f"OpenCV: Поиск документа на изображении {input_path}...")
        image = cv2.imread(input_path)
        if image is None:
            logging.error("OpenCV: Не удалось прочитать изображение.")
            return False

        # Сохраняем исходные размеры для масштабирования
        orig_height, orig_width = image.shape[:2]
        ratio = orig_height / 500.0  # Масштабируем для ускорения обработки

        # Создаем копию для изменения размера
        img_resized = cv2.resize(image, (int(orig_width / ratio), 500))

        # 1. Предобработка изображения для поиска контуров
        gray = cv2.cvtColor(img_resized, cv2.COLOR_BGR2GRAY)
        blurred = cv2.GaussianBlur(gray, (5, 5), 0)
        edged = cv2.Canny(blurred, 75, 200)

        # 2. Поиск контуров
        contours, _ = cv2.findContours(edged.copy(), cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        # Сортируем контуры по площади в убывающем порядке и берем топ-5
        contours = sorted(contours, key=cv2.contourArea, reverse=True)[:5]

        doc_contour = None

        # 3. Ищем среди топ-5 контуров тот, который является четырехугольником
        for c in contours:
            peri = cv2.arcLength(c, True)
            # Аппроксимируем контур до многоугольника
            approx = cv2.approxPolyDP(c, 0.02 * peri, True)

            # Если у нашего многоугольника 4 вершины, мы считаем, что это документ
            if len(approx) == 4:
                doc_contour = approx
                break

        if doc_contour is None:
            logging.warning("OpenCV: Не удалось найти 4-угольный контур на изображении.")
            return False

        # 4. Коррекция перспективы (эффект сканера)
        # Масштабируем координаты найденного контура обратно к размеру оригинала
        points = doc_contour.reshape(4, 2) * ratio

        # Определяем порядок точек: верх-лево, верх-право, низ-право, низ-лево
        rect = np.zeros((4, 2), dtype="float32")
        s = points.sum(axis=1)
        rect[0] = points[np.argmin(s)]  # Верх-лево
        rect[2] = points[np.argmax(s)]  # Низ-право

        diff = np.diff(points, axis=1)
        rect[1] = points[np.argmin(diff)]  # Верх-право
        rect[3] = points[np.argmax(diff)]  # Низ-лево

        (tl, tr, br, bl) = rect

        # Вычисляем ширину и высоту итогового изображения
        width_a = np.sqrt(((br[0] - bl[0]) ** 2) + ((br[1] - bl[1]) ** 2))
        width_b = np.sqrt(((tr[0] - tl[0]) ** 2) + ((tr[1] - tl[1]) ** 2))
        max_width = max(int(width_a), int(width_b))

        height_a = np.sqrt(((tr[0] - br[0]) ** 2) + ((tr[1] - br[1]) ** 2))
        height_b = np.sqrt(((tl[0] - bl[0]) ** 2) + ((tl[1] - bl[1]) ** 2))
        max_height = max(int(height_a), int(height_b))

        # Задаем точки для "растягивания" изображения
        dst = np.array([
            [0, 0],
            [max_width - 1, 0],
            [max_width - 1, max_height - 1],
            [0, max_height - 1]], dtype="float32")

        # Получаем матрицу трансформации и применяем ее
        matrix = cv2.getPerspectiveTransform(rect, dst)
        warped = cv2.warpPerspective(image, matrix, (max_width, max_height))

        cv2.imwrite(output_path, warped)
        logging.info(f"OpenCV: Документ успешно найден и выпрямлен. Результат в {output_path}")
        return True

    except Exception as e:
        logging.error(f"OpenCV: Критическая ошибка при поиске документа: {e}", exc_info=True)
        return False


def process_image(input_path: str, output_path: str) -> str:
    """
    Двухступенчатая обработка:
    1. Отправляет изображение в Veryfi API для выпрямления.
    2. В СЛУЧАЕ ОШИБКИ API, ищет и выпрямляет документ с помощью OpenCV.
    3. Принудительно преобразует результат в контрастный Ч/Б скан с помощью OpenCV.
    """
    temp_straightened_path = output_path.replace('.jpg', '_straight.jpg')

    # <<< ИЗМЕНЕННАЯ ЛОГИКА ЭТАПА 1 >>>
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
        img_url = response.json().get('img_url')
        if not img_url:
            raise ValueError("Veryfi API не вернул ссылку на обработанное изображение.")

        img_response = requests.get(img_url)
        img_response.raise_for_status()
        with open(temp_straightened_path, 'wb') as f:
            f.write(img_response.content)
        logging.info(f"Этап 1 завершен. Результат от Veryfi сохранен.")

    except Exception as e:
        logging.error(f"Ошибка на Этапе 1 (Veryfi API): {e}. Включаю резервный метод OpenCV.")

        # <<< РЕЗЕРВНАЯ ЛОГИКА НА OPENCV >>>
        opencv_success = find_and_crop_document(input_path, temp_straightened_path)

        if not opencv_success:
            # Если даже OpenCV не справился, работаем с оригиналом
            try:
                shutil.copy(input_path, temp_straightened_path)
                logging.warning("Резервный метод OpenCV не нашел документ. Обрабатывается оригинал фото.")
            except Exception as copy_e:
                logging.error(f"Не удалось скопировать оригинальное фото: {copy_e}")
                return "error"

    # --- ЭТАП 2: АГРЕССИВНОЕ ПРЕОБРАЗОВАНИЕ В Ч/Б СКАН (остается без изменений) ---
    try:
        logging.info(f"Этап 2: Преобразование в Ч/Б скан...")
        image = cv2.imread(temp_straightened_path)
        if image is None:
            raise ValueError("Не удалось прочитать промежуточное изображение.")

        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        gray = cv2.medianBlur(gray, 3)
        final_image = cv2.adaptiveThreshold(
            gray, 255,
            cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
            cv2.THRESH_BINARY,
            21,
            3
        )
        cv2.imwrite(output_path, final_image)
        logging.info("Этап 2 (Ч/Б преобразование) успешно выполнен.")
        return "success"

    except Exception as e:
        logging.error(f"Ошибка на Этапе 2 (Ч/Б преобразование): {e}")
        try:
            shutil.copy(temp_straightened_path, output_path)
            logging.warning("Ошибка Ч/Б преобразования. Сохранен выпрямленный (не Ч/Б) результат.")
            return "success"
        except Exception as copy_e:
            logging.error(f"Не удалось скопировать даже промежуточное фото: {copy_e}")
            return "error"
    finally:
        # Удаляем временный файл, который был либо от Veryfi, либо от OpenCV
        if os.path.exists(temp_straightened_path):
            os.remove(temp_straightened_path)


def create_pdf_from_images(image_paths: list, output_path: str):
    """
    Создает PDF-файл из списка изображений, каждое на своей странице.
    """
    # ... (эта функция остается без изменений) ...
    pdf = FPDF()
    for image_path in image_paths:
        try:
            with Image.open(image_path) as img:
                width, height = img.size
                pdf.add_page(orientation='P' if height > width else 'L')
                page_width, page_height = pdf.w - 20, pdf.h - 20
                ratio = min(page_width / width, page_height / height)
                new_width, new_height = width * ratio, height * ratio
                x = (pdf.w - new_width) / 2
                y = (pdf.h - new_height) / 2
                pdf.image(image_path, x=x, y=y, w=new_width, h=new_height)
        except Exception as e:
            logging.error(f"Не удалось добавить изображение {image_path} в PDF: {e}")
    pdf.output(output_path)
