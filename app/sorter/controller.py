"""Потокобезопасный автомат состояний процесса сортировки."""

from __future__ import annotations

import threading

from .models import Detection, SortRequest


class SortingController:
    """Подтверждать детекции и не сортировать один предмет повторно.

    Состояния автомата:

    * ``IDLE`` - площадка свободна;
    * ``CANDIDATE`` - один класс накапливает подтверждающие кадры;
    * ``SORTING`` - команда выполняется отдельным потоком механизма;
    * ``WAITING_FOR_REMOVAL`` - ждать освобождения площадки или смены предмета.
    """

    MIXED_FRAMES = 8
    IDLE = "IDLE"
    CANDIDATE = "CANDIDATE"
    SORTING = "SORTING"
    WAITING_FOR_REMOVAL = "WAITING_FOR_REMOVAL"

    def __init__(self, stable_frames: int, clear_frames: int, class_to_section: dict, class_to_type: dict):
        self.stable_frames = stable_frames
        self.clear_frames = clear_frames
        self.class_to_section = class_to_section
        self.class_to_type = class_to_type
        self.state = self.IDLE
        self.mixed_box: tuple[int, int, int, int] | None = None
        self.candidate: str | None = None
        self.candidate_count = 0
        self._reset_removal()
        self.waiting_for_hand = False
        self.hand_clear_count = 0
        self._lock = threading.Lock()

    def observe(self, detection: Detection | None, *, hand_present: bool = False,
                replacement: bool = False) -> SortRequest | None:
        """Обработать очередной результат зрения и, если он устойчив, дать команду."""
        with self._lock:
            if hand_present:
                self.waiting_for_hand = True
                self.hand_clear_count = 0
                self._reset_removal()
                if self.state == self.CANDIDATE:
                    self._reset()
                return None
            if self.waiting_for_hand:
                self.hand_clear_count += 1
                if self.hand_clear_count < self.stable_frames:
                    return None
                self.waiting_for_hand = False
            if self.state == self.WAITING_FOR_REMOVAL:
                # Один пропуск детектора или смена метки не означают, что предмет сменился.
                if detection is None:
                    self.clear_count += 1
                    self.replacement_count = self.unchanged_count = 0
                    if self.clear_count >= self.clear_frames:
                        self._reset()
                    return None
                self.clear_count = 0
                self.unchanged_count = 0 if replacement else self.unchanged_count + 1
                self.replacement_count = self.replacement_count + 1 if replacement else 0
                if self.replacement_count < self.clear_frames:
                    return None
                self._reset()
            return self._observe(detection)

    def _observe(self, detection: Detection | None) -> SortRequest | None:
        """Выполнить переход автомата; вызывается только под ``_lock``."""
        if self.state == self.SORTING:
            return None
        if detection is None:
            self._reset()
            return None

        # Два источника могут вести в одну секцию. Подтверждаем их раздельно.
        mixed = detection.is_mixed
        same = detection.class_name == self.candidate and mixed == (self.mixed_box is not None)
        if same and mixed:
            # Сравниваем с первой рамкой серии, чтобы не принять движение за предмет.
            x, y, r, b = self.mixed_box
            x1, y1, x2, y2 = detection.box
            overlap = max(0, min(r, x2) - max(x, x1)) * max(0, min(b, y2) - max(y, y1))
            union = (r - x) * (b - y) + (x2 - x1) * (y2 - y1) - overlap
            same = overlap >= 0.6 * union
        if same:
            self.candidate_count += 1
        else:
            # Стабилизируется класс, а не секция: два разных класса не могут
            # случайно сложиться в одну подтверждённую последовательность.
            self.mixed_box = detection.box if mixed else None
            self.candidate = detection.class_name
            self.candidate_count = 1
        self.state = self.CANDIDATE

        required = max(self.MIXED_FRAMES, self.stable_frames) if mixed else self.stable_frames
        if self.candidate_count < required:
            return None

        class_name = detection.class_name
        self.state = self.SORTING
        return SortRequest(
            class_name=class_name,
            section=self.class_to_section[class_name],
            waste_type=self.class_to_type[class_name],
            confidence=detection.confidence,
        )

    def discard_candidate(self) -> None:
        """Начинать подтверждение заново после смены режима или модели."""
        with self._lock:
            if self.state == self.CANDIDATE:
                self._reset()

    def sorting_finished(self) -> None:
        """Отметить успешное завершение механизма и ждать удаления предмета."""
        with self._lock:
            if self.state == self.SORTING:
                self.state = self.WAITING_FOR_REMOVAL
                self._reset_removal()

    def sorting_failed(self) -> None:
        """После ошибки механизма вернуть автомат в исходное состояние."""
        with self._lock:
            self._reset()

    def _reset(self) -> None:
        """Сбросить кандидата и счётчики в состояние ожидания."""
        self.state = self.IDLE
        self.mixed_box = None
        self.candidate = None
        self.candidate_count = 0
        self._reset_removal()

    def _reset_removal(self) -> None:
        self.clear_count = 0
        self.replacement_count = 0
        self.unchanged_count = 0
