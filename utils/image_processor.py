# -*- coding: utf-8 -*-
# Файл: utils/image_processor.py

import logging
import os
import cv2
import numpy as np
import img2pdf

from dotenv import load_dotenv

# --- Инициализация ---
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger("ImageProcessor")
load_dotenv()
logger.info("Загружены переменные окружения из .env файла.")

# ==============================================================================
# === НАСТРОЙКИ АЛГОРИТМА (ИГРАЙСЯ ЗДЕСЬ) ===
# ==============================================================================

THRESH_MULTIPLIERS = [0.95, 0.9, 0.85, 0.8, 0.75, 0.7, 0.65, 0.6, 0.55, 0.5]
EPSILON_RANGE = np.arange(0.01, 0.1, 0.005)
MAX_ANGLE_COSINE = 0.3
MAX_BLACK_STREAK = 100
SHRINK_ITERATIONS = 10
SHRINK_FACTOR = 0.99


# ==============================================================================
# === КОД АЛГОРИТМА ===
# ==============================================================================


def angle_cos(p0, p1, p2):
    d1, d2 = (p0 - p1).astype('float'), (p2 - p1).astype('float')
    return abs(np.dot(d1, d2) / np.sqrt(np.dot(d1, d1) * np.dot(d2, d2)))


def line_iterator_custom(p1, p2):
    x1, y1 = p1
    x2, y2 = p2
    dx, dy = abs(x2 - x1), -abs(y2 - y1)
    sx, sy = 1 if x1 < x2 else -1, 1 if y1 < y2 else -1
    err = dx + dy
    while True:
        yield (y1, x1)
        if x1 == x2 and y1 == y2: break
        e2 = 2 * err
        if e2 >= dy: err += dy; x1 += sx
        if e2 <= dx: err += dx; y1 += sy


def is_border_valid(mask: np.ndarray, points: np.ndarray) -> bool:
    for i in range(4):
        p1 = tuple(points[i].astype(int))
        p2 = tuple(points[(i + 1) % 4].astype(int))
        black_pixel_streak = 0
        for y, x in line_iterator_custom(p1, p2):
            if 0 <= y < mask.shape[0] and 0 <= x < mask.shape[1]:
                if mask[y, x] == 0:
                    black_pixel_streak += 1
                else:
                    black_pixel_streak = 0
                if black_pixel_streak >= MAX_BLACK_STREAK:
                    return False
            else:
                return False
    return True


def find_and_straighten_opencv(image: np.ndarray, filename_prefix: str) -> np.ndarray | None:
    logger.info("Попытка выпрямления через OpenCV (метод 'Хирург')...")
    original_image = image.copy()

    # --- НОВОЕ: Получаем размеры исходного изображения ---
    (h, w) = original_image.shape[:2]
    total_image_area = h * w
    min_contour_area = total_image_area * 0.35  # Минимально допустимая площадь контура (35%)
    # ---------------------------------------------------

    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    (_, max_val, _, _) = cv2.minMaxLoc(blurred)

    for i, multiplier in enumerate(THRESH_MULTIPLIERS):
        threshold_value = int(max_val * multiplier)
        logger.info(f"--- Пробуем планку: {multiplier * 100:.0f}% (порог {threshold_value}) ---")

        _, thresh = cv2.threshold(blurred, threshold_value, 255, cv2.THRESH_BINARY)

        contours, _ = cv2.findContours(thresh, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not contours:
            logger.debug("На этой планке контуры не найдены.")
            continue

        # Находим самый большой контур по площади
        doc_contour = max(contours, key=cv2.contourArea)

        # --- НОВОЕ: Проверка на минимальную площадь контура ---
        contour_area = cv2.contourArea(doc_contour)
        area_percentage = (contour_area / total_image_area) * 100
        logger.debug(f"Найден контур площадью {contour_area:.0f} пикселей ({area_percentage:.1f}% от изображения).")

        if contour_area < min_contour_area:
            logger.info(f"Контур слишком маленький ({area_percentage:.1f}% < 35%). Пропускаем.")
            continue  # Переходим к следующей итерации (следующей планке)
        # -------------------------------------------------------

        for epsilon_percent in EPSILON_RANGE:
            approx = cv2.approxPolyDP(doc_contour, epsilon_percent * cv2.arcLength(doc_contour, True), True)

            if len(approx) == 4:
                points = approx.reshape(-1, 2)

                cosines = [angle_cos(points[i], points[(i + 1) % 4], points[(i + 2) % 4]) for i in range(4)]
                if max(cosines) >= MAX_ANGLE_COSINE:
                    logger.debug(f"Отброшен 4-угольник с плохим углом (косинус > {MAX_ANGLE_COSINE}).")
                    continue

                # --- ЗАПУСК "ХИРУРГА" ---
                current_points = points
                for shrink_attempt in range(SHRINK_ITERATIONS):
                    if is_border_valid(thresh, current_points):
                        logger.info(f"ХИРУРГ УСПЕШЕН! Найдена чистая граница после {shrink_attempt} уменьшений.")
                        points = current_points.astype('float32')

                        rect = np.zeros((4, 2), dtype="float32")
                        s = points.sum(axis=1)
                        rect[0] = points[np.argmin(s)]
                        rect[2] = points[np.argmax(s)]
                        diff = np.diff(points, axis=1)
                        rect[1] = points[np.argmin(diff)]
                        rect[3] = points[np.argmax(diff)]

                        (tl, tr, br, bl) = rect
                        width_a = np.sqrt(((br[0] - bl[0]) ** 2) + ((br[1] - bl[1]) ** 2))
                        width_b = np.sqrt(((tr[0] - tl[0]) ** 2) + ((tr[1] - tl[1]) ** 2))
                        max_width = max(int(width_a), int(width_b))
                        height_a = np.sqrt(((tr[0] - br[0]) ** 2) + ((tr[1] - br[1]) ** 2))
                        height_b = np.sqrt(((tl[0] - bl[0]) ** 2) + ((tl[1] - bl[1]) ** 2))
                        max_height = max(int(height_a), int(height_b))

                        dst = np.array(
                            [[0, 0], [max_width - 1, 0], [max_width - 1, max_height - 1], [0, max_height - 1]],
                            dtype="float32")
                        matrix = cv2.getPerspectiveTransform(rect, dst)
                        warped = cv2.warpPerspective(original_image, matrix, (max_width, max_height))

                        return warped
                    else:
                        # Уменьшаем четырехугольник
                        M = cv2.moments(current_points.astype('float32'))
                        if M["m00"] == 0: break
                        cX = int(M["m10"] / M["m00"])
                        cY = int(M["m01"] / M["m00"])
                        center = np.array([cX, cY])

                        shrunk_points = np.zeros_like(current_points)
                        for i, p in enumerate(current_points):
                            shrunk_points[i] = center + SHRINK_FACTOR * (p - center)
                        current_points = shrunk_points

    logger.error("Перебрали все планки, эпсилоны и уменьшения, но не нашли идеальный 4-угольник.")
    return None

def process_image(input_path: str, output_path: str) -> str:
    """
    Возвращает:
    - "success" если обработка прошла успешно
    - "failed_detection" если не удалось найти документ
    - "error" при критической ошибке
    """
    filename = os.path.basename(input_path)
    filename_prefix = os.path.splitext(filename)[0]
    logger.info(f"--- НАЧАЛО ОБРАБОТКИ ФАЙЛА: {filename} ---")

    try:
        original_cv_image = cv2.imread(input_path)
        if original_cv_image is None:
            raise IOError(f"Не удалось прочитать '{filename}'")

        logger.info("Запускаем финальную версию OpenCV обработчика ('Хирург')...")
        final_image = find_and_straighten_opencv(original_cv_image, filename_prefix)

        if final_image is None:
            logger.error("Финальный метод OpenCV не справился - документ не найден.")
            return "failed_detection"

        cv2.imwrite(output_path, final_image)
        logger.info(f"--- УСПЕШНОЕ ЗАВЕРШЕНИЕ ОБРАБОТКИ: {filename} ---")
        return "success"
    except Exception as e:
        logger.error(f"КРИТИЧЕСКАЯ ОШИБКА в process_image для '{filename}': {e}", exc_info=True)
        return "error"


def create_pdf_from_images(image_paths: list, output_path: str):
    logger.info(f"Начало создания PDF '{os.path.basename(output_path)}' из {len(image_paths)} изображений.")
    try:
        valid_paths = [path for path in image_paths if os.path.exists(path)]
        if not valid_paths:
            logger.error("Нет изображений для создания PDF.")
            return
        pdf_dir = os.path.dirname(output_path)
        if not os.path.exists(pdf_dir):
            os.makedirs(pdf_dir, exist_ok=True)
        with open(output_path, "wb") as f:
            f.write(img2pdf.convert(valid_paths))
        logger.info(f"УСПЕХ: PDF-файл '{output_path}' успешно создан.")
    except Exception as e:
        logger.error(f"Ошибка при создании PDF '{output_path}': {e}", exc_info=True)