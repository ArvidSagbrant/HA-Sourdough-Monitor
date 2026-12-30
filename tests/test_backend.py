# Copyright 2026 Arvid Sagbrant
# SPDX-License-Identifier: Apache-2.0

import json
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import numpy as np

import forecast
import journal
import session
import settings


class BackendTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.media = root / "media"
        self.media.mkdir()
        self.enterContext(patch.object(settings, "MEDIA_ROOT", self.media))
        self.enterContext(patch.object(journal, "DB_PATH", root / "journal.db"))
        self.enterContext(patch.object(session, "_session", None))
        self.enterContext(
            patch.dict(
                settings.cfg,
                {
                    **settings.DETECTION_DEFAULTS,
                    "roi_x_pct": 10,
                    "roi_y_pct": 10,
                    "roi_width_pct": 80,
                    "roi_height_pct": 80,
                    "smoothing_frames": 5,
                    "keep_sessions": 10,
                    "timelapse_refresh_minutes": 0,
                    "timelapse_fps": 30,
                },
                clear=True,
            )
        )
        journal.init_db()
        self.bake_id = journal.create_bake({"name": "Testbak"})["id"]

    def test_journal_phase_and_sensor_edit_both_survive_concurrent_updates(self):
        first_read = threading.Event()
        second_started = threading.Event()
        release_first = threading.Event()
        read_bake = journal._get_bake

        def pause_first_read(connection, bake_id):
            bake = read_bake(connection, bake_id)
            if not first_read.is_set():
                first_read.set()
                if not release_first.wait(5):
                    raise TimeoutError("First update was not released")
            return bake

        def update_sensor():
            second_started.set()
            journal.update_bake(
                self.bake_id, {"process": {"temperature_sensor_entity_id": "sensor.deg"}}
            )

        with patch.object(journal, "_get_bake", side_effect=pause_first_read):
            with ThreadPoolExecutor(max_workers=2) as pool:
                phase = pool.submit(journal.phase_bake, self.bake_id, "bulk_start")
                try:
                    self.assertTrue(first_read.wait(5))
                    sensor = pool.submit(update_sensor)
                    self.assertTrue(second_started.wait(5))
                    # The second writer must wait for the first transaction.
                    with self.assertRaises(TimeoutError):
                        sensor.result(0.1)
                finally:
                    release_first.set()
                phase.result(5)
                sensor.result(5)

        process = journal.get_bake(self.bake_id)["process"]
        self.assertIn("bulk_start", process)
        self.assertEqual(process["temperature_sensor_entity_id"], "sensor.deg")

    def test_phase_and_its_journal_events_rollback_together(self):
        with journal.db() as connection:
            connection.execute("""
                CREATE TRIGGER reject_phase BEFORE INSERT ON events
                WHEN NEW.kind = 'baked'
                BEGIN SELECT RAISE(ABORT, 'test failure'); END
            """)
        with self.assertRaises(sqlite3.IntegrityError):
            journal.phase_bake(self.bake_id, "baked")

        bake = journal.bake_detail(self.bake_id)
        self.assertEqual(bake["status"], "active")
        self.assertNotIn("baked_at", bake["process"])
        self.assertEqual([event["kind"] for event in bake["events"]], ["created"])

    def test_delayed_frame_is_discarded_after_stop_and_new_session(self):
        camera_started = threading.Event()
        release_camera = threading.Event()

        def fetch_frame():
            camera_started.set()
            if not release_camera.wait(5):
                raise TimeoutError("Camera was not released")
            return self.camera_image()

        session.start_session()
        stopped_dir = session._session.directory
        with patch.object(session.camera, "fetch_frame", side_effect=fetch_frame):
            with patch.object(session, "publish") as publish:
                with ThreadPoolExecutor(max_workers=1) as pool:
                    capture = pool.submit(session.process_frame)
                    try:
                        self.assertTrue(camera_started.wait(5))
                        session.stop_session()
                        self.assertFalse(session.is_active())
                        self.assertIsNone(journal.get_state("monitor_session"))
                        session.start_session()
                        publish.reset_mock()
                    finally:
                        release_camera.set()
                    capture.result(5)
                publish.assert_not_called()

        self.assertNotEqual(session._session.directory, stopped_dir)
        self.assertFalse((stopped_dir / "frames").exists())
        self.assertFalse((self.media / "latest.jpg").exists())
        self.assertEqual(list(session._session.frames_dir.iterdir()), [])
        self.assertEqual(journal.bake_detail(self.bake_id)["measurement_summary"]["n"], 0)
        self.assertEqual(json.loads(journal.get_state("monitor_session"))["frame_no"], 0)

    def test_failed_frame_write_does_not_change_session_or_measurements(self):
        session.start_session()
        with patch.object(session.camera, "fetch_frame", return_value=self.camera_image()):
            with patch.object(session, "_write_image", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    session.process_frame()
        self.assertIsNone(session._session.baseline)
        self.assertEqual(list(session._session.edges), [])
        self.assertEqual(list(session._session.frames_dir.iterdir()), [])
        self.assertEqual(json.loads(journal.get_state("monitor_session"))["frame_no"], 0)
        self.assertEqual(journal.bake_detail(self.bake_id)["measurement_summary"]["n"], 0)

    def test_restart_restores_baseline_history_and_frame_sequence(self):
        session.start_session()
        with patch.object(session.camera, "fetch_frame", return_value=self.camera_image()):
            session.process_frame()
            directory = session._session.directory
            baseline = session._session.baseline
            edges = list(session._session.edges)

            session._session = None
            self.assertTrue(session.restore_session())
            self.assertEqual(session._session.directory, directory)
            self.assertEqual(session._session.baseline, baseline)
            self.assertEqual(list(session._session.edges), edges)
            session.process_frame()

        self.assertEqual(
            sorted(path.name for path in (directory / "frames").iterdir()),
            ["000000.jpg", "000001.jpg"],
        )
        self.assertEqual(json.loads(journal.get_state("monitor_session"))["frame_no"], 2)
        self.assertEqual(journal.bake_detail(self.bake_id)["measurement_summary"]["n"], 2)

    def test_settling_adjusts_baseline_once_and_survives_restart(self):
        session.start_session()
        heights = [100, 91, 90, 90, 80, 80, 80, 135]
        with (
            patch.object(session.camera, "fetch_frame", return_value=self.camera_image()),
            patch.object(session.camera, "detect_top", side_effect=self.detected_heights(heights)),
            patch.object(session, "publish") as publish,
        ):
            for _ in range(3):
                session.process_frame()
            self.assertEqual(session._session.baseline, 100)

            session._session = None
            self.assertTrue(session.restore_session())
            session.process_frame()

            self.assertEqual(session._session.baseline, 90)
            self.assertEqual(list(session._session.growth_values), [100.0])
            self.assertEqual(
                [point["rise"] for point in session.fermentation_forecast(50)["observed"]], [0.0]
            )
            self.assertEqual(session._session.peak_growth, 100.0)
            self.assertEqual(session._session.peak_frame.name, "000003.jpg")
            publish.assert_any_call(f"{session.BASE_TOPIC}/state/growth", "100.0", True)

            session._session = None
            self.assertTrue(session.restore_session())
            for _ in range(4):
                session.process_frame()

        self.assertEqual(session._session.baseline, 90)
        self.assertEqual(session._session.peak_growth, 150.0)
        with journal.db() as connection:
            growth = [
                row["growth"]
                for row in connection.execute("SELECT growth FROM measurements ORDER BY seq")
            ]
        self.assertEqual(growth[:4], [100.0, 91.0, 90.0, 100.0])
        self.assertEqual(growth[-1], 150.0)

    def test_forecast_runs_without_a_bake_and_restores_its_measurements(self):
        journal.set_active_bake(None)
        self.assertEqual(session.fermentation_forecast(50)["status"], "inactive")
        first = datetime.now() - timedelta(minutes=20)
        times = [first, *(first + timedelta(minutes=5 * index) for index in range(5))]
        with (
            patch.object(session, "datetime", wraps=datetime) as clock,
            patch.object(session.camera, "fetch_frame", return_value=self.camera_image()),
            patch.object(
                session.camera, "detect_top", side_effect=self.detected_heights([100, 102, 104, 106, 108])
            ),
        ):
            clock.now.side_effect = times
            session.start_session()
            for _ in range(5):
                session.process_frame()

        session._session = None
        self.assertTrue(session.restore_session())
        for target in (50, 100):
            with self.subTest(target=target):
                result = session.fermentation_forecast(target)
                self.assertEqual(result["status"], "ready")
                self.assertEqual([point["rise"] for point in result["observed"]], [0, 2, 4, 6, 8])
                self.assertAlmostEqual(result["target_at"], first.timestamp() + target * 150)
                self.assertAlmostEqual(result["projected"][-1]["rise"], target)
        self.assertEqual(journal.bake_detail(self.bake_id)["measurement_summary"]["n"], 0)

    def test_forecast_rejects_stale_flat_and_falling_measurements(self):
        times = [0, 300, 600, 900, 1200, 1500]
        for heights in ([100, 100, 100, 100, 100, 100], [100, 104, 108, 112, 111, 109]):
            with self.subTest(heights=heights):
                result = forecast.estimate(list(zip(times, heights)), 100, 50, 1500, 300)
                self.assertEqual(result["status"], "no_rise")
                self.assertIsNone(result["target_at"])
                self.assertEqual(result["projected"], [])

        rising = list(zip(times, [100, 102, 104, 106, 108, 110]))
        self.assertEqual(forecast.estimate(rising[:4], 100, 50, 900, 300)["status"], "collecting")
        self.assertEqual(forecast.estimate(rising, 100, 50, 2500, 300)["status"], "stale")
        restored_signal = [*rising, (2700, 112)]
        result = forecast.estimate(restored_signal, 100, 50, 2700, 300)
        self.assertEqual(result["status"], "collecting")
        self.assertIsNone(result["target_at"])
        far_target = forecast.estimate(rising, 100, 300, 1500, 300)
        self.assertEqual(far_target["status"], "ready")
        self.assertIsNone(far_target["target_at"])
        reached = forecast.estimate(rising, 100, 5, 1500, 300)
        self.assertTrue(reached["reached"])
        self.assertEqual(reached["target_at"], 900)

    def test_transient_and_late_drops_keep_baseline(self):
        session.start_session()
        heights = [100, 90, 90, 100, 90, 90, 90]
        with (
            patch.object(session.camera, "fetch_frame", return_value=self.camera_image()),
            patch.object(session.camera, "detect_top", side_effect=self.detected_heights(heights)),
        ):
            for _ in range(4):
                session.process_frame()
            self.assertEqual(session._session.baseline, 100)
            self.assertEqual(session._session.settling_heights, ())

            session._session.started -= timedelta(minutes=31)
            for _ in range(3):
                session.process_frame()

        self.assertEqual(session._session.baseline, 100)
        self.assertEqual(session._session.growth_values[-1], 90.0)

    def test_fall_after_early_rise_keeps_baseline(self):
        session.start_session()
        heights = [100, 105, 90, 90, 90]
        with (
            patch.object(session.camera, "fetch_frame", return_value=self.camera_image()),
            patch.object(session.camera, "detect_top", side_effect=self.detected_heights(heights)),
        ):
            for _ in heights:
                session.process_frame()

        self.assertEqual(session._session.baseline, 100)
        self.assertEqual(session._session.growth_values[-1], 90.0)

    def test_switching_bakes_during_encoding_keeps_video_and_keyframes_together(self):
        session.start_session()
        with patch.object(session.camera, "fetch_frame", return_value=self.camera_image()):
            session.process_frame()
            session.process_frame()

        def encode(command, *, check):
            Path(command[-1]).write_bytes(b"test video")
            return journal.create_bake({"name": "Nästa bak"})

        with (
            patch.object(session.subprocess, "run", side_effect=encode),
            patch.object(session, "media_uri", side_effect=lambda path: path.name),
        ):
            session.stop_session()

        active = journal.get_state("active_bake_id")
        self.assertNotEqual(active, self.bake_id)
        self.assertEqual(journal.get_bake(active)["media"], {})
        media = journal.get_bake(self.bake_id)["media"]
        self.assertEqual(media["timelapse"], "timelapse.mp4")
        self.assertEqual(media["end"], "end.jpg")

    @staticmethod
    def detected_heights(heights):
        return [(110 - height, height, 5.0, (10, 0, 150, 110), []) for height in heights]

    @staticmethod
    def camera_image():
        image = np.zeros((120, 160, 3), dtype=np.uint8)
        image[62:, :] = 160
        return image
