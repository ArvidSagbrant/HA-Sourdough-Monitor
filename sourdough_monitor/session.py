# Copyright 2026 Arvid Sagbrant
# SPDX-License-Identifier: Apache-2.0

import json
import shutil
import statistics
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path

import cv2

import camera
import forecast
import journal
import settings
from mqtt_integration import BASE_TOPIC, publish, publish_binary
from settings import LOG, cfg, media_uri

SETTLING_WINDOW_SECONDS = 30 * 60
SETTLING_MIN_DROP = 0.05
SETTLING_MAX_SPREAD = 0.03
SETTLING_LOCK_RISE = 0.05
SETTLING_CONFIRMATION_FRAMES = 3
MIN_MEASUREMENT_CONFIDENCE = 2.0


@dataclass
class Session:
    directory: Path
    started: datetime
    edges: deque
    growth_values: deque
    active: bool = True
    baseline: int | None = None
    frame_no: int = 0
    peak_growth: float = -1.0
    start_frame: Path | None = None
    peak_frame: Path | None = None
    last_frame: Path | None = None
    last_status: str | None = None
    last_timelapse: float = 0.0
    baseline_locked: bool = False
    settling_heights: tuple[int, ...] = ()
    forecast_samples: deque = field(default_factory=lambda: deque(maxlen=forecast.HISTORY_SAMPLES))

    @property
    def frames_dir(self):
        return self.directory / "frames"


_session = None
_session_lock = threading.Lock()
# Serialize start, stop and video builds. Captures can continue during a video build.
_lifecycle_lock = threading.Lock()


def is_active():
    with _session_lock:
        return _session is not None and _session.active


def fermentation_forecast(target):
    with _session_lock:
        if _session is None or not _session.active:
            return {"status": "inactive"}
        samples = list(_session.forecast_samples)
        baseline = _session.baseline
    return forecast.estimate(
        samples, baseline, target, time.time(), max(1, int(cfg.get("interval_seconds", 60)))
    )


def _session_state(session):
    state = {
        "dir": session.directory.name,
        "started_at": session.started.isoformat(),
        "baseline_height_px": session.baseline,
        "baseline_locked": session.baseline_locked,
        "settling_heights": list(session.settling_heights),
        "forecast_samples": list(session.forecast_samples),
        "frame_no": session.frame_no,
        "peak_growth": session.peak_growth,
        "peak_frame": session.peak_frame.name if session.peak_frame else None,
        "start_frame": session.start_frame.name if session.start_frame else None,
        "last_frame": session.last_frame.name if session.last_frame else None,
        "edge_history": list(session.edges),
        "last_growth_values": list(session.growth_values),
    }
    return json.dumps(state)


def restore_session():
    global _session
    raw = journal.get_state("monitor_session")
    if not raw:
        return False
    try:
        state = json.loads(raw)
        directory = settings.MEDIA_ROOT / state["dir"]
        frames_dir = directory / "frames"
        if (
            directory.parent != settings.MEDIA_ROOT
            or not directory.name.startswith("session_")
            or not frames_dir.is_dir()
        ):
            raise ValueError("Ogiltig sessionskatalog")
        frames = sorted(path for path in frames_dir.glob("*.jpg") if path.stem.isdigit())
        names = {path.name: path for path in frames}
        next_frame = max((int(path.stem) + 1 for path in frames), default=0)
        restored = Session(
            directory,
            (
                datetime.fromisoformat(state["started_at"])
                if state.get("started_at")
                else datetime.now()
            ),
            deque(state.get("edge_history") or [], maxlen=int(cfg["smoothing_frames"])),
            deque(state.get("last_growth_values") or [], maxlen=10),
            baseline=state.get("baseline_height_px"),
            frame_no=max(int(state.get("frame_no") or 0), next_frame),
            peak_growth=float(state.get("peak_growth", -1.0)),
            start_frame=names.get(state.get("start_frame")) or (frames[0] if frames else None),
            peak_frame=names.get(state.get("peak_frame")),
            last_frame=frames[-1] if frames else None,
            last_timelapse=time.monotonic(),
            baseline_locked=state.get(
                "baseline_locked", state.get("baseline_height_px") is not None
            ),
            settling_heights=tuple(state.get("settling_heights", ())),
            forecast_samples=deque(
                (tuple(sample) for sample in state.get("forecast_samples", ())),
                maxlen=forecast.HISTORY_SAMPLES,
            ),
        )
    except (ValueError, TypeError, KeyError, OSError):
        LOG.exception("Kunde inte återuppta sparad session")
        journal.set_state("monitor_session", None)
        return False
    with _session_lock:
        _session = restored
    LOG.info("Återupptar session %s från bild %s", directory.name, restored.frame_no)
    return True


def _publish_timelapse(state, session, frames, path=None):
    attributes = {"session": session.directory.name, "frames": frames}
    if path:
        attributes.update(
            duration_seconds=round(frames / max(1, int(cfg["timelapse_fps"])), 1),
            media_content_id=media_uri(path),
            media_content_type="video/mp4",
            filename=path.name,
        )
    publish(f"{BASE_TOPIC}/state/timelapse", state, True)
    publish(f"{BASE_TOPIC}/attributes/timelapse", attributes, True)


def _build_timelapse(session, bake_id):
    frames = sum(path.stem.isdigit() for path in session.frames_dir.glob("*.jpg"))
    if frames < 2:
        LOG.debug("Timelapse hoppas över: session=%s bilder=%s", session.directory.name, frames)
        return

    output = session.directory / "timelapse.mp4"
    temp = session.directory / "timelapse.tmp.mp4"
    latest = settings.MEDIA_ROOT / "latest.mp4"
    latest_temp = latest.with_suffix(".tmp.mp4")
    fps = int(cfg["timelapse_fps"])
    LOG.info("Bygger timelapse: session=%s bilder=%s fps=%s", session.directory.name, frames, fps)
    try:
        subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-framerate",
                str(fps),
                "-i",
                str(session.frames_dir / "%06d.jpg"),
                "-frames:v",
                str(frames),
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "22",
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                str(temp),
            ],
            check=True,
        )
        temp.replace(output)
        shutil.copy2(output, latest_temp)
        latest_temp.replace(latest)
    finally:
        temp.unlink(missing_ok=True)
        latest_temp.unlink(missing_ok=True)

    with _session_lock:
        _session.last_timelapse = time.monotonic()
        _publish_timelapse("ready", session, frames, latest)
    LOG.info("Timelapse klar: session=%s fil=%s", session.directory.name, output.name)
    if bake_id:
        journal.update_bake(
            bake_id, {"media": {"timelapse": media_uri(output), "session": session.directory.name}}
        )


def build_timelapse():
    with _lifecycle_lock:
        with _session_lock:
            session = _session
        if session is not None:
            _build_timelapse(session, journal.get_state("active_bake_id"))


def _finalize_keyframes(session, bake_id):
    media = {}
    for key, source in [
        ("start", session.start_frame),
        ("peak", session.peak_frame),
        ("end", session.last_frame),
    ]:
        if source and source.exists():
            dest = session.directory / f"{key}.jpg"
            shutil.copy2(source, dest)
            media[key] = media_uri(dest)
    if bake_id and media:
        journal.update_bake(bake_id, {"media": media})
    shutil.rmtree(session.frames_dir, ignore_errors=True)


def _prune_sessions(current):
    sessions = [
        path
        for path in settings.MEDIA_ROOT.iterdir()
        if path.is_dir() and path.name.startswith("session_") and path != current
    ]
    sessions.sort(key=lambda path: path.stat().st_mtime, reverse=True)
    for old in sessions[max(0, int(cfg["keep_sessions"]) - 1) :]:
        shutil.rmtree(old, ignore_errors=True)
        LOG.info("Gammal session raderad: session=%s", old.name)


def start_session():
    global _session
    with _lifecycle_lock, _session_lock:
        if _session is not None and _session.active:
            LOG.debug("Startkommando ignorerat: en session är redan aktiv")
            return
        started = datetime.now()
        base = settings.MEDIA_ROOT / started.strftime("session_%Y%m%d-%H%M%S")
        directory = base
        suffix = 0
        while directory.exists():
            suffix += 1
            directory = base.with_name(f"{base.name}_{suffix:02d}")
        session = Session(
            directory,
            started,
            deque(maxlen=int(cfg["smoothing_frames"])),
            deque(maxlen=10),
            last_timelapse=time.monotonic(),
        )
        session.frames_dir.mkdir(parents=True)
        try:
            journal.set_state("monitor_session", _session_state(session))
        except Exception:
            shutil.rmtree(directory, ignore_errors=True)
            raise
        _session = session
        bake_id = journal.get_state("active_bake_id")
        if bake_id:
            journal.update_bake(
                bake_id,
                {
                    "media": {"session": directory.name},
                    "process": {"starter_monitor_started_at": journal.now_iso()},
                },
            )
        publish(f"{BASE_TOPIC}/state/active", "ON", True)
        publish(f"{BASE_TOPIC}/state/session", directory.name, True)
        publish(f"{BASE_TOPIC}/state/status", "calibrating", True)
        _publish_timelapse("recording", session, 0)
        LOG.info(
            "Övervakningssession startad: session=%s aktivt_bak=%s",
            directory.name,
            bake_id or "inget",
        )
        _prune_sessions(directory)


def stop_session():
    with _lifecycle_lock:
        with _session_lock:
            session = _session
            if session is None or not session.active:
                LOG.debug("Stoppkommando ignorerat: ingen session är aktiv")
                return
            bake_id = journal.get_state("active_bake_id")
            journal.set_state("monitor_session", None)
            session.active = False
            _publish_timelapse("building", session, session.frame_no)
        try:
            _build_timelapse(session, bake_id)
            _finalize_keyframes(session, bake_id)
            publish(f"{BASE_TOPIC}/state/status", "stopped", True)
            LOG.info(
                "Övervakningssession stoppad: session=%s bilder=%s",
                session.directory.name,
                session.frame_no,
            )
        except Exception:
            LOG.exception("Timelapse-bygge misslyckades")
            _publish_timelapse("error", session, session.frame_no)
        finally:
            publish(f"{BASE_TOPIC}/state/active", "OFF", True)


def _infer_status(growth, history):
    if growth < 105:
        return "start"
    if len(history) >= 5:
        values = list(history)
        if growth >= 130 and statistics.mean(values[-2:]) < statistics.mean(values[-5:-2]) - 1:
            return "falling"
        if growth >= 180:
            return "doubled"
    if growth >= 150:
        return "strong_rise"
    if growth >= 110:
        return "rising"
    return "start"


def _track_settling(session, height, confidence, elapsed_seconds):
    baseline = session.baseline
    if elapsed_seconds >= SETTLING_WINDOW_SECONDS or session.baseline_locked:
        return baseline if baseline is not None else height, True, ()
    if baseline is None:
        return height, False, ()
    if confidence < MIN_MEASUREMENT_CONFIDENCE:
        return baseline, False, ()
    change = (height - baseline) / baseline
    if change >= SETTLING_LOCK_RISE:
        return baseline, True, ()
    if change > -SETTLING_MIN_DROP:
        return baseline, False, ()

    heights = (*session.settling_heights, height)[-SETTLING_CONFIRMATION_FRAMES:]
    if (
        len(heights) == SETTLING_CONFIRMATION_FRAMES
        and max(heights) - min(heights) <= baseline * SETTLING_MAX_SPREAD
    ):
        return height, True, ()
    return baseline, False, heights


def _write_image(path, data):
    temporary = path.with_suffix(".tmp.jpg")
    try:
        temporary.write_bytes(data)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def process_frame():
    global _session
    with _session_lock:
        session = _session
        if session is None or not session.active:
            return
    try:
        image = camera.fetch_frame()
    except Exception:
        with _session_lock:
            if _session is not session or not session.active:
                return
        raise

    with _session_lock:
        if _session is not session or not session.active:
            return
        bake_id = journal.get_state("active_bake_id")
    reading = None
    try:
        reading = journal.bake_temperature(bake_id)
    except Exception:
        LOG.exception("Kunde inte läsa temperatursensorn för %s", bake_id)

    with _session_lock:
        if _session is not session or not session.active:
            return
        edges = session.edges.copy()
        edge, height, confidence, roi, _ = camera.detect_top(image, edge_history=edges)
        captured = datetime.now()
        elapsed_seconds = (captured - session.started).total_seconds()
        baseline, baseline_locked, settling_heights = _track_settling(
            session, height, confidence, elapsed_seconds
        )
        rebased = session.baseline is not None and baseline != session.baseline
        growth = 100.0 * height / max(1, baseline)
        growth_values = session.growth_values.copy()
        forecast_samples = session.forecast_samples.copy()
        if rebased:
            growth_values.clear()
            forecast_samples.clear()
        growth_values.append(growth)
        captured_at = captured.timestamp()
        if confidence >= MIN_MEASUREMENT_CONFIDENCE and (
            not forecast_samples or captured_at > forecast_samples[-1][0]
        ):
            forecast_samples.append((captured_at, height))
        status = _infer_status(growth, growth_values)
        annotated = camera.annotate(image, edge, roi, growth, confidence, status)
        ok, encoded = cv2.imencode(".jpg", annotated, [cv2.IMWRITE_JPEG_QUALITY, 88])
        if not ok:
            raise OSError("Bildrutan kunde inte kodas")
        data = encoded.tobytes()
        frame = session.frames_dir / f"{session.frame_no:06d}.jpg"
        peak = rebased or growth > session.peak_growth
        updated = replace(
            session,
            edges=edges,
            growth_values=growth_values,
            baseline=baseline,
            baseline_locked=baseline_locked,
            settling_heights=settling_heights,
            forecast_samples=forecast_samples,
            frame_no=session.frame_no + 1,
            start_frame=session.start_frame or frame,
            peak_growth=growth if peak else session.peak_growth,
            peak_frame=frame if peak else session.peak_frame,
            last_frame=frame,
            last_status=status,
        )
        _write_image(frame, data)
        try:
            journal.record_frame(
                _session_state(updated),
                bake_id,
                session.directory.name,
                growth,
                height,
                edge,
                confidence,
                status,
                reading,
            )
        except Exception:
            frame.unlink(missing_ok=True)
            raise
        _session = updated

        if rebased:
            LOG.info(
                "Startnivå justerad efter sättning: session=%s höjd=%s→%s px",
                session.directory.name,
                session.baseline,
                baseline,
            )
        try:
            _write_image(settings.MEDIA_ROOT / "latest.jpg", data)
        except OSError:
            LOG.exception("Kunde inte spara senaste förhandsbilden")
        publish_binary(f"{BASE_TOPIC}/image/preview", data, True)
        elapsed = int(elapsed_seconds / 60)
        metrics = {
            "growth": f"{growth:.1f}",
            "height": height,
            "edge_y": edge,
            "frames": updated.frame_no,
            "elapsed": elapsed,
            "status": status,
        }
        for key, value in metrics.items():
            publish(f"{BASE_TOPIC}/state/{key}", str(value), True)
        temperature = reading["temperature_c"] if reading else None
        if status != session.last_status:
            LOG.info(
                "Surdegsstatus ändrad: session=%s status=%s tillväxt=%.1f%%",
                session.directory.name,
                status,
                growth,
            )
        LOG.debug(
            "Bildruta bearbetad: session=%s bild=%s tillväxt=%.1f%% höjd=%spx kant_y=%s konfidens=%.2f temperatur=%s",
            session.directory.name,
            updated.frame_no,
            growth,
            height,
            edge,
            confidence,
            temperature if temperature is not None else "saknas",
        )
        _publish_timelapse("recording", updated, updated.frame_no)

    refresh = int(cfg["timelapse_refresh_minutes"]) * 60
    if refresh > 0 and time.monotonic() - updated.last_timelapse >= refresh:
        with _lifecycle_lock:
            with _session_lock:
                if (
                    _session is not updated
                    or not updated.active
                    or time.monotonic() - updated.last_timelapse < refresh
                ):
                    return
            try:
                _build_timelapse(updated, journal.get_state("active_bake_id"))
            except Exception:
                LOG.exception("Periodiskt timelapse-bygge misslyckades")
