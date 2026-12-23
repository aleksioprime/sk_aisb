"""Проверки режимов, обратной связи, ручной проверки и подготовки задания."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from zipfile import ZipFile

try:
    import cv2
    import numpy as np
except ImportError:
    np = None

from sorter.application import UmkaApplication
from sorter.classifier import LABELS, Prediction, square
from sorter.config import AppConfig
from sorter.models import Detection, FrameDetections
from sorter.review import ReviewStore
from tools.train_classifier import prepare


@unittest.skipIf(np is None, "нужны OpenCV и NumPy")
class ClassificationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = root = Path(tmp.name)
        cfg = AppConfig(dataset_settings_path=root / "settings.json", dataset_dir=root / "yolo",
                        crop_path=root / "crop.json", events_path=root / "events.jsonl",
                        background_dir=root / "refs", background_path=root / "old.png",
                        stats_path=root / "stats.json")
        self.app = UmkaApplication(cfg)
        self.store = self.app.review
        self.models = self.app.models
        self.detector = Mock(supports_hand=True)
        self.detector.model.task = "detect"
        self.detector.model.names = ["hand", "paper"]
        self.detector.config.model_path = Path("detect.pt")
        self.detector.detect.return_value = FrameDetections(Detection("paper", .91, 6400, (100, 100, 180, 180), 1))
        self.classifier = Mock()
        self.classifier.predict.return_value = Prediction("plastic", .95, False)
        for name, model in [("Classifier", self.classifier), ("YoloDetector", self.detector)]:
            p = patch("sorter.model_menu." + name, return_value=model)
            p.start()
            self.addCleanup(p.stop)
        self.path = root / "classifiers" / "test.pt"
        self.path.parent.mkdir()
        self.path.touch()
        self.models.start()
        self.frame = np.full((480, 640, 3), 100, np.uint8)
        self.app.platform.request_capture()
        self.app.platform.capture_if_requested(self.frame)
        self.frame[140:220, 200:280] = 230

    def select(self, mode):
        status, _ = self.app._select_model({"id": "default", "mode": mode, "classifier": "test.pt"})
        self.assertEqual(status, 200)

    def frames(self, count=5):
        for _ in range(count):
            self.app._process_frame(self.frame)

    def test_compare_does_not_control_hardware_and_feedback_requires_review(self):
        self.select("compare")
        self.store.configure(True)
        self.frames()
        request, key = self.app.sort_queue.get_nowait()
        self.assertEqual(request.section, "section_4")
        self.assertTrue(self.app.feedback("no", key))
        self.assertFalse(self.app.feedback("yes", key))
        item = self.store.page({"filter": "different"})["items"][0]
        self.assertEqual(item["answer"], "no")
        self.assertEqual(item["details"]["classifier"], "plastic")
        self.assertEqual(item["id"], key)
        self.assertIsNone(item["label"])
        with self.assertRaises(ValueError):
            self.store.enqueue()
        self.store.review(key, "organic", "банан")
        job = self.store.enqueue()
        self.store.review(key, "skip")
        archive = self.store.package(job["id"])
        self.addCleanup(archive.unlink)
        with ZipFile(archive) as z:
            self.assertIn(f"organic/{key}.jpg", z.namelist())
            self.assertEqual(json.loads(z.read("manifest.json"))[0]["series"], "банан")

    def test_classifier_decides_and_no_yolo_label_is_fabricated(self):
        self.select("classifier")
        self.app.dataset.save_settings({"enabled": True})
        self.frames()
        self.assertEqual(self.app.sort_queue.get_nowait()[0].section, "section_3")
        self.assertFalse(self.store.path.exists())
        self.assertEqual(self.app.dataset.snapshot()["counts"]["unverified"], 0)

    def test_both_hand_guards_and_empty_scene(self):
        self.select("classifier")
        self.detector.detect.return_value = FrameDetections(hand_present=True)
        self.frames(9)
        self.assertTrue(self.app.controller.waiting_for_hand)
        self.detector.detect.return_value = FrameDetections()
        self.classifier.predict.return_value = Prediction("plastic", .76, True)
        self.frames(9)
        self.assertTrue(self.app.controller.waiting_for_hand)
        self.classifier.predict.return_value = Prediction("paper", .95, False)
        self.frame[:] = 100
        self.frames(12)
        self.assertTrue(self.app.sort_queue.empty())

    def test_weak_prediction_needs_mixed_mode(self):
        self.select("classifier")
        self.classifier.predict.return_value = Prediction("plastic", .51, False)
        self.frames(10)
        self.assertTrue(self.app.sort_queue.empty())
        self.app._set_mixed({"enabled": True})
        self.frames(8)
        self.assertEqual(self.app.sort_queue.get_nowait()[0].section, "section_1")

    def test_restore_failure_and_rollback(self):
        self.select("compare")
        self.models.start()
        self.assertEqual(self.models.mode, "compare")
        before = self.models.settings.read_bytes()
        self.classifier.predict.side_effect = ValueError("invalid")
        with self.assertRaises(ValueError):
            self.select("classifier")
        self.assertEqual(before, self.models.settings.read_bytes())
        self.assertEqual(self.models.mode, "compare")
        with self.assertLogs("sorter.model_menu", level="ERROR"):
            self.models.start()
        self.assertEqual(self.models.mode, "detector")
        self.assertIsNone(self.models.classifier)

    def test_manual_capture_and_series(self):
        self.app.camera = Mock()
        self.app.camera.fresh_frame.return_value = self.frame
        body = {"classification": True, "category": "hand", "series": "рука 1"}
        self.assertEqual(self.app._take_photo(body)[0], 409)
        self.app._capture_mode({"active": True})
        self.assertEqual(self.app._take_photo(body)[0], 201)
        item = self.store.page({})["items"][0]
        self.assertEqual(item["series"], "рука 1")
        image = cv2.imdecode(np.frombuffer(self.store.image(item["id"]), np.uint8), 1)
        self.assertEqual(image.shape, square(self.app.crop.apply(self.frame)[0]).shape)
        with self.assertRaises(ValueError):
            self.store.review(item["id"], "../escape")
        self.store.configure(True)
        self.assertTrue(ReviewStore(self.store.path).enabled)

    def test_manual_item_views_next_and_resume(self):
        app = self.app
        app.camera = Mock()
        app.camera.fresh_frame.return_value = self.frame
        self.assertEqual(app._next_item({"number": 1})[0], 409)
        first = app._capture_mode({"active": True})[1]["item"]
        self.assertEqual(first["series"], "Предмет 001")
        body = {"classification": True, "category": "paper", "number": first["number"]}
        for shots in (1, 2):
            saved = app._take_photo(body)[1]["item"]
            self.assertEqual(saved, dict(first, category="paper", shots=shots))
        self.assertEqual(app._capture_options({})[1]["item"], saved)
        self.assertEqual(app._capture_mode({"active": True})[1]["item"], saved)
        self.assertEqual(app._take_photo(dict(body, category="hand"))[0], 409)
        self.assertEqual(app._next_item(body)[1]["series"], "Предмет 002")
        self.assertEqual(app._next_item(body)[0], 409)
        self.assertEqual(app._take_photo(body)[0], 409)
        self.assertEqual(app.camera.fresh_frame.call_count, 2)
        app._take_photo(dict(body, number=2, category="plastic", series=" "))
        self.assertCountEqual([row["series"] for row in self.store.page({"filter": "manual"})["items"]],
                              ["Предмет 001", "Предмет 001", "Предмет 002"])
        self.assertIsNone(app._capture_mode({"active": False})[1]["item"])
        self.assertFalse(app.manual)
        self.store.add(self.frame, "paper", {}, series="Предмет 003")
        app.review = ReviewStore(self.store.path)
        self.assertEqual(app._capture_mode({"active": True})[1]["item"]["series"], "Предмет 004")
        self.assertFalse(app.review.enabled)

    def test_grouped_split(self):
        for label in LABELS:
            for n in (1, 1, 2, 3):
                key = self.store.add(self.frame, label, {})
                self.store.review(key, label, label + str(n))
        archive = self.store.package(self.store.enqueue()["id"])
        self.addCleanup(archive.unlink)
        folder = self.root / "output"
        prepare(archive, folder)
        for label in LABELS:
            sizes = [len(list((folder / split / label).glob("*.jpg"))) for split in ("train", "val", "test")]
            self.assertEqual(sorted(sizes), [1, 1, 2])
