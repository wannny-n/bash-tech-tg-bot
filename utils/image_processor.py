# Файл: /utils/image_processor.py (ФИНАЛЬНАЯ ГИБРИДНАЯ ВЕРСИЯ)

import cv2
import numpy as np
from PIL import Image
from fpdf import FPDF
import logging


def _order_points(pts):
    """Сортирует точки контура в порядке: верх-лево, верх-право, низ-право, низ-лево."""
    rect = np.zeros((4, 2), dtype="float32")
    s = pts.sum(axis=1)
    rect[0] = pts[np.argmin(s)]
    rect[2] = pts[np.argmax(s)]
    diff = np.diff(pts, axis=1)
    rect[1] = pts[np.argmin(diff)]
    rect[3] = pts[np.argmax(diff)]
    return rect


def process_image(input_path: str, output_path: str) -> bool:
    """
    Находит самый большой четырехугольный контур (документ) на изображении,
    вырезает и выпрямляет его. Настроен на работу с контрастным фоном.
    """
    try:
        image = cv2.imread(input_path)
        if image is None:
            logging.error(f"Не удалось прочитать изображение: {input_path}")
            return False

        orig = image.copy()

        # 1. Предобработка: серый, размытие, поиск краев
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        blurred = cv2.GaussianBlur(gray, (5, 5), 0)
        edged = cv2.Canny(blurred, 75, 200)

        # 2. Поиск контуров
        contours, _ = cv2.findContours(edged.copy(), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

        # Если контуры вообще не найдены
        if len(contours) == 0:
            logging.warning(f"Контуры не найдены на {input_path}. Сохраняется оригинал.")
            cv2.imwrite(output_path, orig)
            return True

        # Сортируем контуры по площади и берем самый большой
        c = max(contours, key=cv2.contourArea)

        # 3. Аппроксимация контура
        peri = cv2.arcLength(c, True)
        approx = cv2.approxPolyDP(c, 0.02 * peri, True)

        # 4. Проверка и трансформация
        # Если наш аппроксимированный контур имеет 4 точки, то мы предполагаем, что это документ
        if len(approx) == 4:
            logging.info(f"Найден 4-угольный контур для {input_path}.")

            rect = _order_points(approx.reshape(4, 2))
            (tl, tr, br, bl) = rect

            # Расчет ширины и высоты
            widthA = np.sqrt(((br[0] - bl[0]) ** 2) + ((br[1] - bl[1]) ** 2))
            widthB = np.sqrt(((tr[0] - tl[0]) ** 2) + ((tr[1] - tl[1]) ** 2))
            maxWidth = max(int(widthA), int(widthB))

            heightA = np.sqrt(((tr[0] - br[0]) ** 2) + ((tr[1] - br[1]) ** 2))
            heightB = np.sqrt(((tl[0] - bl[0]) ** 2) + ((tl[1] - bl[1]) ** 2))
            maxHeight = max(int(heightA), int(heightB))

            dst = np.array([
                [0, 0], [maxWidth - 1, 0],
                [maxWidth - 1, maxHeight - 1], [0, maxHeight - 1]
            ], dtype="float32")

            M = cv2.getPerspectiveTransform(rect, dst)
            warped = cv2.warpPerspective(orig, M, (maxWidth, maxHeight))

            cv2.imwrite(output_path, warped)
            logging.info(f"Изображение {input_path} успешно обработано.")
        else:
            # Если самый большой контур - не четырехугольник, это не наш документ
            logging.warning(f"Самый большой контур для {input_path} не является 4-угольным. Сохраняется оригинал.")
            cv2.imwrite(output_path, orig)

        return True
    except Exception as e:
        logging.error(f"Критическая ошибка при обработке изображения {input_path}: {e}", exc_info=True)
        try:
            if 'orig' in locals() and orig is not None:
                cv2.imwrite(output_path, orig)
        except Exception as save_e:
            logging.error(f"Не удалось сохранить даже оригинальное изображение: {save_e}")
        return True


def create_pdf_from_images(image_paths: list, output_path: str):
    """Создает PDF из списка оригинальных изображений, каждое на своей странице."""
    pdf = FPDF()
    for image_path in image_paths:
        try:
            with Image.open(image_path) as img:
                width, height = img.size
                # Добавляем страницу, выбирая ориентацию
                pdf.add_page(orientation='P' if height > width else 'L')

                # Масштабируем изображение под размер страницы с отступами
                page_width = pdf.w - 20  # A4: 210mm - 2*10mm
                page_height = pdf.h - 20  # A4: 297mm - 2*10mm

                ratio = min(page_width / width, page_height / height)

                new_width = width * ratio
                new_height = height * ratio

                # Центрируем
                x = (pdf.w - new_width) / 2
                y = (pdf.h - new_height) / 2

                pdf.image(image_path, x=x, y=y, w=new_width, h=new_height)
        except Exception as e:
            logging.error(f"Не удалось добавить изображение {image_path} в PDF: {e}")

    pdf.output(output_path)