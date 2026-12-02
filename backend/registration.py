from dataclasses import dataclass

import cv2
import numpy as np


@dataclass
class Registration:
    image: np.ndarray
    source_centers: list[list[float]]
    target_centers: list[list[float]]
    transform: np.ndarray


def register_page(image: np.ndarray, width_mm: float, height_mm: float, markers: list[dict]) -> Registration:
    height, width = image.shape[:2]
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    _, mask = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    marker_area = markers[0]['width'] * markers[0]['height'] * width * height
    candidates = []
    for contour in contours:
        area = cv2.contourArea(contour)
        if not .20 * marker_area <= area <= 4 * marker_area:
            continue
        polygon = cv2.approxPolyDP(contour, .04 * cv2.arcLength(contour, True), True)
        if len(polygon) != 4 or not cv2.isContourConvex(polygon):
            continue
        x, y, box_width, box_height = cv2.boundingRect(polygon)
        if not .65 <= box_width / box_height <= 1.55:
            continue
        inside = np.zeros((box_height, box_width), dtype=np.uint8)
        cv2.fillConvexPoly(inside, polygon - np.array([x, y], dtype=np.int32), 255)
        if cv2.mean(mask[y:y + box_height, x:x + box_width], mask=inside)[0] < 255 * .80:
            continue
        candidates.append(polygon.reshape(4, 2).astype(np.float32))

    size = np.array([width, height])
    targets = [(marker['x'] + marker['width'] / 2, marker['y'] + marker['height'] / 2)
               for marker in markers]
    selected = []
    for target in targets:
        nearby = [(np.linalg.norm(polygon.mean(axis=0) / size - target), polygon)
                  for polygon in candidates]
        nearby = [(distance, polygon) for distance, polygon in nearby if distance <= .18]
        if not nearby:
            raise ValueError('Could not identify a solid registration marker near each page corner')
        selected.append(min(nearby, key=lambda item: item[0])[1])

    output_size = (round(width_mm * 8), round(height_mm * 8))
    source = np.float32([polygon.mean(axis=0) for polygon in selected])
    destination = np.float32(np.array(targets) * output_size)
    transform = cv2.getPerspectiveTransform(source, destination)
    for polygon, marker in zip(selected, markers):
        projected = cv2.perspectiveTransform(polygon[None, :, :], transform)[0]
        expected_area = marker['width'] * marker['height'] * output_size[0] * output_size[1]
        if not .5 * expected_area <= cv2.contourArea(projected) <= 1.65 * expected_area:
            raise ValueError('Detected corner marks do not match the template marker size after alignment')
    aligned = cv2.warpPerspective(image, transform, output_size, borderValue=(255, 255, 255))
    return Registration(aligned, source.tolist(), destination.tolist(), transform)
