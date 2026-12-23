"""Классификация всей рабочей области без обрезки краёв."""

from __future__ import annotations

import math
from dataclasses import dataclass

from .models import Detection, mixed_group

LABELS = ("paper", "plastic", "organic", "other", "empty", "hand", "multiple")
SIZE = 224


def square(frame):
    """Добавить поля перед масштабированием. То же преобразование используется при экспорте."""
    import cv2

    h, w = frame.shape[:2]
    side = max(h, w)
    y, x = (side - h) // 2, (side - w) // 2
    return cv2.copyMakeBorder(frame, y, side - h - y, x, side - w - x,
                              cv2.BORDER_CONSTANT, value=(114, 114, 114))


@dataclass(frozen=True)
class Prediction:
    label: str
    confidence: float
    hand: bool

    def decision(self, foreground, threshold, mixed):
        """Результат классификатора определяет материал, фон подтверждает присутствие."""
        if self.hand or self.label == "empty" or not foreground:
            return None
        if len(foreground) > 1 or self.label == "multiple":
            return mixed_group(foreground) if mixed else None
        region = foreground[0]
        if self.confidence < threshold or self.label == "other":
            return region if mixed else None
        return Detection(self.label, self.confidence, region.area, region.box)


class Classifier:
    def __init__(self, path):
        from ultralytics import YOLO

        self.model = YOLO(str(path))
        if self.model.task != "classify":
            raise ValueError("Нужна модель Ultralytics с задачей classify")
        names = self.model.names
        self.names = [names[i] for i in range(len(names))]
        if sorted(self.names) != sorted(LABELS):
            raise ValueError("Ожидаются классы " + ", ".join(LABELS))

    def predict(self, frame):
        result = self.model.predict(source=square(frame), imgsz=SIZE, verbose=False)[0]
        scores = result.probs.data.cpu().tolist()
        if len(scores) != len(self.names) or not all(math.isfinite(v) and 0 <= v <= 1 for v in scores):
            raise ValueError("Некорректные вероятности классификатора")
        label = self.names[result.probs.top1]
        return Prediction(label, scores[result.probs.top1],
                          label == "hand" or scores[self.names.index("hand")] >= 0.20)
