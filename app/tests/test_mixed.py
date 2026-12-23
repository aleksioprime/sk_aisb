"""Проверки от кадра до очереди механизма без камеры и моторов."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

try:
    import cv2
    import numpy as np
except ImportError:
    np = None

from sorter.application import UmkaApplication
from sorter.background import EmptyPlatformFilter
from sorter.config import AppConfig
from sorter.models import Detection, FrameDetections


@unittest.skipIf(np is None, "нужны OpenCV и NumPy")
class MixedTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        config = AppConfig(background_dir=root / "refs", background_path=root / "old.png",
                           events_path=root / "events.jsonl", crop_path=root / "crop.json",
                           stats_path=root / "stats.json", dataset_settings_path=root / "dataset.json")
        self.app = UmkaApplication(config)
        self.detector = self.app.models.detector = Mock(supports_hand=True)
        self.detector.detect.return_value = FrameDetections()
        self.app.dataset = Mock()
        self.empty = np.full((480, 640, 3), 100, np.uint8)
        self.object = self.empty.copy()
        self.object[140:220, 200:280] = 220
        self.platform = self.app.platform
        self.platform.request_capture()
        self.app._process_frame(self.empty)

    def frames(self, frame, count):
        for _ in range(count):
            self.app._process_frame(frame)

    def enable(self, enabled=True):
        status, data = self.app.web.routes["POST", "/api/background/mixed"]({"enabled": enabled})
        self.assertEqual(status, 200)
        self.assertEqual(data["mixedEnabled"], enabled)

    def test_toggle_persists_and_resets_streak(self):
        self.frames(self.object, 10)
        self.assertIsNone(self.app.state.snapshot()["detection"])
        self.enable()
        self.assertTrue(EmptyPlatformFilter(self.platform.directory, 18).mixed_enabled)
        self.frames(self.object, 7)
        self.enable(False)
        self.assertFalse(EmptyPlatformFilter(self.platform.directory, 18).mixed_enabled)
        self.enable()
        self.frames(self.object, 7)
        self.assertTrue(self.app.sort_queue.empty())
        with self.assertRaises(ValueError):
            self.enable("false")

    def test_mixed_sort_and_clear(self):
        self.enable()
        self.frames(self.object, 7)
        self.assertTrue(self.app.sort_queue.empty())
        self.frames(self.object, 1)
        request, event_id = self.app.sort_queue.get_nowait()
        self.assertEqual((request.section, request.waste_type), ("section_1", "non_recyclable"))
        self.app.dataset.record_decision.assert_not_called()
        self.app.events.record_sort(event_id, request, 0.1)
        self.assertIsNone(json.loads(self.app.config.events_path.read_text())["confidence"])
        self.app.controller.sorting_finished()
        self.frames(self.object, 20)
        self.assertTrue(self.app.sort_queue.empty())
        self.frames(self.empty, 10)
        self.assertEqual(self.app.controller.state, "IDLE")

    def finish_first(self):
        self.enable()
        self.frames(self.object, 8)
        _, event_id = self.app.sort_queue.get_nowait()
        self.app.state.accept_feedback("yes", event_id)
        self.app.controller.sorting_finished()
        return event_id

    def test_fast_clear(self):
        self.finish_first()
        self.frames(self.empty, 1)
        self.assertEqual(self.app.controller.state, "WAITING_FOR_REMOVAL")
        self.frames(self.empty, 1)
        self.assertEqual(self.app.controller.state, "IDLE")
        self.assertIsNone(self.app.state.snapshot()["eventId"])

    def test_new_item_without_empty_frame(self):
        event_id = self.finish_first()
        second = self.object.copy()
        second[140:220, 200:280] = 0
        self.frames(second, 2)
        state = self.app.state.snapshot()
        self.assertEqual(state["controllerState"], "CANDIDATE")
        self.assertIsNone(state["lastAnswer"])
        self.assertIsNone(state["eventId"])
        self.frames(second, 7)
        request, next_id = self.app.sort_queue.get_nowait()
        self.assertEqual(request.section, "section_1")
        self.assertNotEqual(event_id, next_id)

    def test_new_item_during_motor_return_and_hand(self):
        self.enable()
        self.frames(self.object, 8)
        self.app.sort_queue.get_nowait()
        moved = np.roll(self.object, 140, axis=1)
        self.frames(moved, 12)
        self.assertTrue(self.app.sort_queue.empty())
        self.app.controller.sorting_finished()
        self.detector.detect.return_value = FrameDetections(hand_present=True)
        self.frames(moved, 10)
        self.assertTrue(self.app.sort_queue.empty())
        self.detector.detect.return_value = FrameDetections()
        self.frames(moved, 13)
        self.assertEqual(self.app.sort_queue.get_nowait()[0].section, "section_1")

    def test_unchanged_item_prompts_removal_despite_flicker(self):
        self.finish_first()
        self.frames(self.empty, 1)
        self.frames(np.roll(self.object, 140, axis=1), 1)
        self.frames(self.object, 12)
        self.assertTrue(self.app.state.snapshot()["needsRemoval"])
        self.assertTrue(self.app.sort_queue.empty())
        self.frames(self.empty, 2)
        self.assertFalse(self.app.state.snapshot()["needsRemoval"])

    def test_movement_and_hand_interrupt_streak(self):
        self.enable()
        self.frames(self.object, 7)
        moved = np.roll(self.object, 120, axis=1)
        self.frames(moved, 7)
        self.detector.detect.return_value = FrameDetections(hand_present=True)
        self.frames(moved, 10)
        self.detector.detect.return_value = FrameDetections()
        self.frames(moved, 10)
        self.assertTrue(self.app.sort_queue.empty())

    def test_model_wins_and_starts_its_own_streak(self):
        self.enable()
        self.frames(self.object, 7)
        self.app.models.label_ids = {2: 5}
        self.detector.detect.return_value = FrameDetections(
            Detection("non_recyclable", 0.97, 6400, (100, 100, 180, 180), 2))
        self.frames(self.object, 4)
        self.assertTrue(self.app.sort_queue.empty())
        self.frames(self.object, 1)
        self.assertEqual(self.app.sort_queue.get_nowait()[0].confidence, 0.97)
        self.app.dataset.record_decision.assert_called_once()

    def test_known_object_keeps_its_section(self):
        self.enable()
        self.app.models.label_ids = {1: 1}
        self.detector.detect.return_value = FrameDetections(
            Detection("paper", 0.9, 6400, (100, 100, 180, 180), 1))
        self.frames(self.object, 5)
        self.assertEqual(self.app.sort_queue.get_nowait()[0].section, "section_4")

    def test_rejected_box_elsewhere_does_not_label_mixed_frame_as_empty(self):
        self.enable()
        self.detector.detect.return_value = FrameDetections(
            Detection("paper", 0.9, 6400, (220, 100, 300, 180), 1))
        self.frames(self.object, 8)
        self.assertEqual(self.app.sort_queue.get_nowait()[0].section, "section_1")
        self.app.dataset.record_background.assert_not_called()

    def two_objects(self, second_class=None):
        frame = self.object.copy()
        frame[140:220, 350:430] = 220
        paper = Detection("paper", 0.95, 6400, (100, 100, 180, 180), 1)
        extra = () if not second_class else (
            Detection(second_class, 0.8, 6400, (250, 100, 330, 180), 2),)
        self.detector.detect.return_value = FrameDetections(paper, additional=extra)
        self.app.models.label_ids = {1: 1, 2: 2}
        return frame

    def assert_mixed_pair(self, frame):
        self.enable()
        self.frames(frame, 7)
        self.assertTrue(self.app.sort_queue.empty())
        self.frames(frame, 1)
        self.assertTrue(self.app.state.snapshot()["detection"]["multiple"])
        self.assertEqual(self.app.sort_queue.get_nowait()[0].section, "section_1")
        self.app.dataset.record_decision.assert_not_called()

    def test_two_known_without_reference(self):
        self.platform.clear()
        self.assert_mixed_pair(self.two_objects("plastic"))

    def test_two_of_same_type(self):
        self.assert_mixed_pair(self.two_objects("paper"))

    def test_known_with_unknown(self):
        self.assert_mixed_pair(self.two_objects())

    def test_two_unknown(self):
        frame = self.two_objects()
        self.detector.detect.return_value = FrameDetections()
        self.assert_mixed_pair(frame)

    def test_disabled_picks_best_of_two(self):
        self.frames(self.two_objects("plastic"), 5)
        self.assertEqual(self.app.sort_queue.get_nowait()[0].section, "section_4")

    def test_duplicate_and_empty_box_are_not_extra_objects(self):
        self.enable()
        self.two_objects("plastic")
        result = self.detector.detect.return_value
        duplicate = Detection("organic", 0.85, 3600, (110, 110, 170, 170), 2)
        self.detector.detect.return_value = FrameDetections(
            result.object_detection, additional=(duplicate, *result.additional))
        self.frames(self.object, 5)
        self.assertEqual(self.app.sort_queue.get_nowait()[0].section, "section_4")

    def test_hand_blocks_multiple_objects(self):
        self.enable()
        frame = self.two_objects("plastic")
        result = self.detector.detect.return_value
        self.detector.detect.return_value = FrameDetections(result.object_detection, True, result.additional)
        self.frames(frame, 10)
        self.assertTrue(self.app.sort_queue.empty())
        self.assertTrue(self.app.controller.waiting_for_hand)

    def test_requires_matching_reference_and_hand_support(self):
        self.enable()
        self.detector.supports_hand = False
        self.frames(self.object, 8)
        self.detector.supports_hand = True
        self.frames(self.object[:-10], 8)
        self.platform.clear()
        self.frames(self.object, 8)
        self.assertTrue(self.app.sort_queue.empty())
        self.assertTrue(self.app.state.snapshot()["platform"]["mixedStatus"])

    def test_preview_in_settings_and_background_variations(self):
        self.enable()
        self.app._set_maintenance({"active": True})
        self.frames(self.object, 10)
        self.assertTrue(self.app.sort_queue.empty())
        self.assertIsNone(self.app.state.snapshot()["detection"]["confidence"])
        self.app._set_maintenance({"active": False})
        small = self.empty.copy()
        small[150:160, 200:220] = 255
        for frame in (self.empty, self.empty + 75, small, np.roll(self.object, -200, axis=1),
                      np.roll(self.object, -120, axis=1)):
            self.frames(frame, 1)
            self.assertIsNone(self.app.state.snapshot()["detection"])
        self.platform.request_capture()
        self.frames(self.object, 10)
        self.assertTrue(self.app.sort_queue.empty())
