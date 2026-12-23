"""Выбор и проверка детектора и классификатора до смены режима."""

from __future__ import annotations

import json
import logging
from dataclasses import replace

from .config import BASE_DIR
from .classifier import Classifier
from .detector import YoloDetector


LOG = logging.getLogger(__name__)
LEGACY_BUNDLED_VERSIONS = {
    "3.0v.pt": "bundled/umka-3.0.pt",
    "3.1bv.pt": "bundled/umka-3.1b.pt",
}


class ModelMenu:
    def __init__(self, config, dataset):
        self.config = config
        self.dataset = dataset
        self.settings = config.dataset_settings_path.with_name("model-selection.json")
        self.active = None
        self.detector = None
        self.label_ids = {}
        self.mode = "detector"
        self.classifier = None
        self.classifier_id = None
        self.threshold = 0.75
        self.warning = None

    def paths(self):
        paths = {"default": self.config.model_path}
        for group, directory in (("bundled", BASE_DIR / "models"),
                                 ("device", self.settings.parent / "models")):
            for path in sorted(directory.glob("*.pt")):
                if path.is_file():
                    paths[f"{group}/{path.name}"] = path
        return paths

    def classifiers(self):
        folder = self.settings.parent / "classifiers"
        return {p.name: p for p in sorted(folder.glob("*.pt")) if p.is_file()}

    def snapshot(self):
        return {"active": self.active, "mode": self.mode, "classifier": self.classifier_id,
                "threshold": self.threshold, "warning": self.warning,
                "classifiers": list(self.classifiers()), "models": [
            {"id": key, "name": path.name} for key, path in self.paths().items()
        ]}

    def start(self, restore=True):
        saved = {}
        if self.settings.is_file():
            try:
                saved = json.loads(self.settings.read_text(encoding="utf-8"))
                if not isinstance(saved, dict) or not isinstance(saved.get("classes"), list):
                    raise ValueError("Ожидается список классов")
                self.dataset.class_names = list(saved["classes"])
            except (OSError, ValueError) as exc:
                LOG.warning("Не удалось прочитать выбор модели: %s", exc)
                saved = {}
        selected = saved.get("active", "default") if restore else "default"
        # Старые идентификаторы комплектных моделей заканчивались на _trash_<версия>.
        if isinstance(selected, str) and selected.startswith("bundled/"):
            _, separator, version = selected.rpartition("_trash_")
            if separator and selected not in self.paths():
                selected = LEGACY_BUNDLED_VERSIONS.get(version, selected)
        try:
            self.select(selected, saved.get("mode", "detector") if restore else "detector",
                        saved.get("classifier"), saved.get("threshold", 0.75))
        except Exception:
            LOG.exception("Сохранённый режим недоступен, возвращаю детектор")
            try:
                self.select(selected)
            except Exception:
                if selected == "default":
                    raise
                self.select("default")
            self.warning = "Сохранённая модель недоступна. Включён детектор."

    def select(self, key, mode="detector", classifier=None, threshold=0.75):
        if mode not in ("detector", "classifier", "compare"):
            raise ValueError("Неизвестный режим")
        if type(threshold) not in (int, float) or not 0.5 <= threshold <= 1:
            raise ValueError("Порог должен быть от 0,5 до 1")
        path = self.paths().get(key)
        if path is None:
            raise ValueError("Модель отсутствует в списке устройства")
        # Проверяем обе модели до изменения работающего режима и файла настроек.
        import numpy as np
        sample = np.zeros((self.config.image_size, self.config.image_size, 3), dtype=np.uint8)
        detector = self.detector
        if key != self.active:
            detector = YoloDetector(replace(self.config, model_path=path))
            if detector.model.task != "detect":
                raise ValueError("Требуется модель YOLO для обнаружения объектов")
            detector.detect(sample)
        classifier_path = self.classifiers().get(classifier)
        predictor = None
        if mode != "detector":
            if not detector.supports_hand:
                raise ValueError("Для контроля руки нужен детектор с классом hand")
            if classifier_path is None:
                raise ValueError("Выберите установленный классификатор")
            predictor = Classifier(classifier_path)
            predictor.predict(sample)
        elif classifier_path is None:
            classifier = None
        names = detector.model.names
        items = names.items() if isinstance(names, dict) else enumerate(names)
        classes = list(self.dataset.class_names)
        label_ids = {}
        for index, name in sorted(items):
            if name not in classes:
                classes.append(name)
            label_ids[index] = classes.index(name)
        self.settings.parent.mkdir(parents=True, exist_ok=True)
        temp = self.settings.with_suffix(".tmp")
        settings = {"active": key, "classes": classes, "mode": mode,
                    "classifier": classifier, "threshold": threshold}
        temp.write_text(json.dumps(settings, ensure_ascii=False), encoding="utf-8")
        temp.replace(self.settings)
        self.dataset.class_names = classes
        self.label_ids = label_ids
        self.active = key
        self.detector = detector
        self.classifier = predictor
        self.classifier_id = classifier
        self.mode = mode
        self.threshold = threshold
        self.warning = None
