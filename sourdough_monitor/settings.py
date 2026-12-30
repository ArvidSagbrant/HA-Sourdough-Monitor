# Copyright 2026 Arvid Sagbrant
# SPDX-License-Identifier: Apache-2.0

import json
import logging
import threading
from pathlib import Path

LOG = logging.getLogger("sourdough")
VERSION = "0.14.0"
OPTIONS_PATH = Path("/data/options.json")
ROI_OVERRIDE_PATH = Path("/data/roi.json")
DETECTION_OVERRIDE_PATH = Path("/data/detection.json")
MEDIA_ROOT = Path("/media/sourdough")
cfg = {}
cfg_lock = threading.RLock()


DETECTION_DEFAULTS = {
    "blur_kernel": 7,
    "sobel_kernel": 3,
    "row_smoothing": 9,
    "search_top_pct": 5,
    "search_bottom_pct": 95,
    "polarity": "both",
    "candidate_count": 4,
    "max_jump_pct": 8,
}
DETECTION_KEYS = set(DETECTION_DEFAULTS)
ROI_KEYS = ("roi_x_pct", "roi_y_pct", "roi_width_pct", "roi_height_pct")


def load_options():
    return json.loads(OPTIONS_PATH.read_text())


def validate_detection(v):
    out = {}
    for key, lo, hi in [
        ("blur_kernel", 1, 31),
        ("sobel_kernel", 1, 7),
        ("row_smoothing", 1, 51),
        ("search_top_pct", 0, 90),
        ("search_bottom_pct", 10, 100),
        ("candidate_count", 1, 8),
        ("max_jump_pct", 0, 50),
    ]:
        value = int(round(float(v.get(key, DETECTION_DEFAULTS[key]))))
        if not lo <= value <= hi:
            raise ValueError(f"Ogiltigt värde för {key}")
        if key in {"blur_kernel", "sobel_kernel", "row_smoothing"} and value % 2 == 0:
            value += 1
        out[key] = min(value, hi)
    out["polarity"] = str(v.get("polarity", "both"))
    if out["polarity"] not in {"both", "dark_to_light", "light_to_dark"}:
        raise ValueError("Ogiltig kantriktning")
    if out["search_top_pct"] >= out["search_bottom_pct"]:
        raise ValueError("Sökintervallets början måste vara före slutet")
    return out


def load_detection_override():
    try:
        return (
            validate_detection(json.loads(DETECTION_OVERRIDE_PATH.read_text()))
            if DETECTION_OVERRIDE_PATH.exists()
            else {}
        )
    except:
        LOG.exception("Kunde inte läsa detektionsinställningar")
        return {}


def current_detection():
    with cfg_lock:
        return {k: cfg.get(k, DETECTION_DEFAULTS[k]) for k in DETECTION_DEFAULTS}


def save_detection_override(v):
    clean = validate_detection(v)
    tmp = DETECTION_OVERRIDE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(clean, indent=2))
    tmp.replace(DETECTION_OVERRIDE_PATH)
    with cfg_lock:
        cfg.update(clean)
    LOG.info("Detektionsinställningar sparade")
    return clean


def clear_detection_override():
    if DETECTION_OVERRIDE_PATH.exists():
        DETECTION_OVERRIDE_PATH.unlink()
    with cfg_lock:
        cfg.update(DETECTION_DEFAULTS)
    LOG.info("Detektionsinställningar återställda")
    return current_detection()


def load_roi_override():
    try:
        d = json.loads(ROI_OVERRIDE_PATH.read_text()) if ROI_OVERRIDE_PATH.exists() else {}
        allowed = {"roi_x_pct", "roi_y_pct", "roi_width_pct", "roi_height_pct"}
        return {k: int(v) for k, v in d.items() if k in allowed}
    except:
        LOG.exception("Kunde inte läsa ROI override")
        return {}


def validate_roi(v):
    x, y, w, h = [int(round(float(v[k]))) for k in ROI_KEYS]
    if (
        not (0 <= x <= 95 and 0 <= y <= 95 and 5 <= w <= 100 and 5 <= h <= 100)
        or x + w > 100
        or y + h > 100
    ):
        raise ValueError("Ogiltig ROI")
    return dict(roi_x_pct=x, roi_y_pct=y, roi_width_pct=w, roi_height_pct=h)


def current_roi():
    with cfg_lock:
        return {k: int(cfg[k]) for k in ROI_KEYS}


def save_roi_override(v):
    clean = validate_roi(v)
    tmp = ROI_OVERRIDE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(clean, indent=2))
    tmp.replace(ROI_OVERRIDE_PATH)
    with cfg_lock:
        cfg.update(clean)
    LOG.info(
        "ROI sparad: x=%s y=%s bredd=%s höjd=%s",
        clean["roi_x_pct"],
        clean["roi_y_pct"],
        clean["roi_width_pct"],
        clean["roi_height_pct"],
    )
    return clean


def clear_roi_override():
    if ROI_OVERRIDE_PATH.exists():
        ROI_OVERRIDE_PATH.unlink()
    base = load_options()
    with cfg_lock:
        for k in ("roi_x_pct", "roi_y_pct", "roi_width_pct", "roi_height_pct"):
            cfg[k] = base[k]
    LOG.info("ROI återställd till add-on-konfigurationen")
    return current_roi()


def media_uri(path):
    return "media-source://media_source/local/" + path.relative_to(Path("/media")).as_posix()
