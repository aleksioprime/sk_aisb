"""Небольшие неизменяемые модели данных между компонентами приложения."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Detection:
    """Предмет в кадре. Для смешанных отходов нет общей уверенности YOLO."""

    class_name: str
    confidence: float | None
    area: int
    box: tuple[int, int, int, int]
    class_id: int = -1  # Номер класса в модели YOLO; нужен для разметки датасета.
    multiple: bool = False

    @property
    def is_mixed(self) -> bool:
        return self.confidence is None


@dataclass(frozen=True)
class FrameDetections:
    """Результаты распознавания одного кадра для автомата сортировки."""

    object_detection: Detection | None = None
    hand_present: bool = False
    additional: tuple[Detection, ...] = ()


def separate_objects(objects: list[Detection]) -> list[Detection]:
    """Рамки в порядке приоритета. Вложенные и почти совпавшие считаем одним предметом."""
    distinct = []
    for item in objects:
        x, y, r, b = item.box
        for other in distinct:
            x1, y1, x2, y2 = other.box
            overlap = max(0, min(r, x2) - max(x, x1)) * max(0, min(b, y2) - max(y, y1))
            smaller = min((r - x) * (b - y), (x2 - x1) * (y2 - y1))
            if overlap >= 0.5 * smaller:
                break
        else:
            distinct.append(item)
    return distinct


def mixed_group(objects: list[Detection]) -> Detection:
    """Одна команда механизму для всей группы предметов."""
    left, top, right, bottom = zip(*(item.box for item in objects))
    box = min(left), min(top), max(right), max(bottom)
    return Detection("non_recyclable", None, sum(item.area for item in objects), box, multiple=True)


@dataclass(frozen=True)
class SortRequest:
    """Подтверждённое решение, которое нужно передать механизму сортировки."""

    class_name: str
    section: str
    waste_type: str
    confidence: float | None
