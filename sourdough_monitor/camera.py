# Copyright 2026 Arvid Sagbrant
# SPDX-License-Identifier: Apache-2.0

import re
import statistics
import subprocess
import time
from urllib.parse import quote, urlsplit, urlunsplit

import cv2
import numpy as np
import requests

from settings import LOG, cfg, current_detection, current_roi


class CameraError(RuntimeError):
    pass


def camera_url_with_credentials(url):
    u = str(cfg.get("camera_username", "") or "")
    p = str(cfg.get("camera_password", "") or "")
    if not u:
        return url
    parts = urlsplit(url)
    if "@" in parts.netloc:
        return url
    auth = quote(u, safe="") + (":" + quote(p, safe="") if p else "")
    return urlunsplit(
        (parts.scheme, f"{auth}@{parts.netloc}", parts.path, parts.query, parts.fragment)
    )


def safe_camera_error(value):
    text = re.sub(r"(?i)([a-z][a-z0-9+.-]*://)[^\s/@]+@", r"\1***@", str(value))
    password = str(cfg.get("camera_password", "") or "")
    return text.replace(password, "***") if password else text


def fetch_snapshot_frame():
    LOG.debug("Hämtar snapshot-bildruta")
    try:
        auth = (
            (cfg["camera_username"], cfg.get("camera_password", ""))
            if cfg.get("camera_username")
            else None
        )
        r = requests.get(cfg["camera_url"], auth=auth, timeout=15)
        r.raise_for_status()
        img = cv2.imdecode(np.frombuffer(r.content, np.uint8), cv2.IMREAD_COLOR)
    except requests.RequestException as e:
        raise CameraError(safe_camera_error(e)) from None
    if img is None:
        raise CameraError("Snapshot kunde inte avkodas")
    LOG.debug("Snapshot-bildruta hämtad: bredd=%s höjd=%s", img.shape[1], img.shape[0])
    return img


def fetch_rtsp_frame():
    timeout = max(5, int(cfg.get("camera_timeout_seconds", 20)))
    attempts = 1 + max(0, int(cfg.get("camera_retries", 1)))
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-rtsp_transport",
        str(cfg.get("rtsp_transport", "tcp")),
        "-i",
        camera_url_with_credentials(cfg["camera_url"]),
        "-map",
        "0:v:0",
        "-frames:v",
        "1",
        "-f",
        "image2pipe",
        "-vcodec",
        "mjpeg",
        "pipe:1",
    ]
    last_error = "okänt kamerafel"
    for attempt in range(1, attempts + 1):
        started = time.monotonic()
        LOG.debug(
            "Hämtar RTSP-bildruta: transport=%s försök=%s/%s timeout=%ss",
            cfg.get("rtsp_transport", "tcp"),
            attempt,
            attempts,
            timeout,
        )
        try:
            p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
            if p.returncode or not p.stdout:
                detail = safe_camera_error(p.stderr.decode(errors="replace").strip())
                last_error = "ffmpeg avslutades utan en bildruta" + (
                    f": {detail[:500]}" if detail else ""
                )
            else:
                img = cv2.imdecode(np.frombuffer(p.stdout, np.uint8), cv2.IMREAD_COLOR)
                if img is not None:
                    LOG.debug(
                        "RTSP-bildruta hämtad: bredd=%s höjd=%s tid=%.2fs",
                        img.shape[1],
                        img.shape[0],
                        time.monotonic() - started,
                    )
                    return img
                last_error = "RTSP-bildrutan kunde inte avkodas"
        except subprocess.TimeoutExpired:
            last_error = f"RTSP-kameran svarade inte inom {timeout} sekunder"
        except OSError as e:
            last_error = f"ffmpeg kunde inte startas: {safe_camera_error(e)}"
        if attempt < attempts:
            LOG.warning(
                "RTSP-hämtning misslyckades (försök %s/%s): %s; försöker igen",
                attempt,
                attempts,
                last_error,
            )
            time.sleep(2)
    raise CameraError(f"{last_error} efter {attempts} försök")


def fetch_frame():
    return (
        fetch_snapshot_frame()
        if str(cfg.get("camera_source", "snapshot")).lower() == "snapshot"
        else fetch_rtsp_frame()
    )


def roi_from_image(img, roi=None):
    h, w = img.shape[:2]
    r = current_roi() if roi is None else roi
    x = int(w * r["roi_x_pct"] / 100)
    y = int(h * r["roi_y_pct"] / 100)
    x2 = min(w, x + int(w * r["roi_width_pct"] / 100))
    y2 = min(h, y + int(h * r["roi_height_pct"] / 100))
    return x, y, x2, y2


def detect_top(img, params=None, *, roi=None, edge_history=None):
    p = {**current_detection(), **(params or {})}
    x1, y1, x2, y2 = roi_from_image(img, roi)
    crop = img[y1:y2, x1:x2]
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    blur = int(p["blur_kernel"])
    if blur > 1:
        gray = cv2.GaussianBlur(gray, (blur, blur), 0)
    grad = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=int(p["sobel_kernel"]))
    if p["polarity"] == "dark_to_light":
        grad = np.maximum(grad, 0)
    elif p["polarity"] == "light_to_dark":
        grad = np.maximum(-grad, 0)
    else:
        grad = np.abs(grad)
    # Median across the width rejects narrow reflections and vertical jar details.
    score = np.percentile(grad, 65, axis=1)
    smooth = int(p["row_smoothing"])
    if smooth > 1:
        score = cv2.GaussianBlur(score.reshape(-1, 1), (1, smooth), 0).ravel()
    start = max(0, int(len(score) * int(p["search_top_pct"]) / 100))
    stop = min(len(score), int(len(score) * int(p["search_bottom_pct"]) / 100))
    # Once a session has a stable edge, only accept physically plausible movement.
    # Expressing the limit as a percentage keeps it independent of camera resolution.
    continuity_start, continuity_stop = start, stop
    if edge_history and int(p["max_jump_pct"]) > 0:
        previous = int(statistics.median(edge_history)) - y1
        max_jump = max(1, int(len(score) * int(p["max_jump_pct"]) / 100))
        continuity_start = max(start, previous - max_jump)
        continuity_stop = min(stop, previous + max_jump + 1)
    usable = score[continuity_start:continuity_stop]
    if not len(usable):
        raise ValueError("Tomt sökintervall")
    ly = int(np.argmax(usable)) + continuity_start
    conf = float(score[ly] / (np.mean(usable) + 1e-6))
    gy = y1 + ly
    if edge_history is not None:
        edge_history.append(gy)
        sy = int(statistics.median(edge_history))
    else:
        sy = gy
    order = np.argsort(usable)[::-1]
    candidates = []
    for index in order:
        row = int(index) + continuity_start
        if all(abs(row - old) >= max(3, smooth // 2) for old in candidates):
            candidates.append(row)
        if len(candidates) >= int(p["candidate_count"]):
            break
    return sy, max(1, y2 - sy), conf, (x1, y1, x2, y2), [y1 + r for r in candidates]


def draw_contrast_line(img, start, end, color, thickness=1):
    cv2.line(img, start, end, (0, 0, 0), thickness + 4, cv2.LINE_AA)
    cv2.line(img, start, end, color, thickness, cv2.LINE_AA)


def draw_contrast_rectangle(img, start, end, color, thickness=1):
    cv2.rectangle(img, start, end, (0, 0, 0), thickness + 4, cv2.LINE_AA)
    cv2.rectangle(img, start, end, color, thickness, cv2.LINE_AA)


def draw_contrast_text(img, text, origin, color, font_scale=0.8, thickness=2):
    font = cv2.FONT_HERSHEY_SIMPLEX
    (width, height), baseline = cv2.getTextSize(text, font, font_scale, thickness)
    x, y = origin
    padding = 6
    cv2.rectangle(
        img,
        (x - padding, y - height - padding),
        (x + width + padding, y + baseline + padding),
        (0, 0, 0),
        cv2.FILLED,
    )
    cv2.putText(img, text, (x, y), font, font_scale, color, thickness, cv2.LINE_AA)


def annotate(img, edge, roi, growth, conf, status):
    x1, y1, x2, y2 = roi
    out = img.copy()
    draw_contrast_rectangle(out, (x1, y1), (x2, y2), (255, 255, 255), 2)
    draw_contrast_line(out, (x1, edge), (x2, edge), (255, 255, 255), 3)
    draw_contrast_text(
        out, f"{growth:.1f}%  conf {conf:.2f}  {status}", (x1, max(30, y1 - 10)), (255, 255, 255)
    )
    return out


def annotate_detection(img, edge, roi, conf, candidates, params):
    x1, y1, x2, y2 = roi
    out = img.copy()
    draw_contrast_rectangle(out, (x1, y1), (x2, y2), (0, 229, 255), 2)
    for y in candidates[1:]:
        draw_contrast_line(out, (x1, y), (x2, y), (0, 140, 255), 1)
    draw_contrast_line(out, (x1, edge), (x2, edge), (80, 255, 80), 3)
    top = y1 + int((y2 - y1) * int(params["search_top_pct"]) / 100)
    bottom = y1 + int((y2 - y1) * int(params["search_bottom_pct"]) / 100)
    draw_contrast_line(out, (x1, top), (x2, top), (255, 120, 80), 1)
    draw_contrast_line(out, (x1, bottom), (x2, bottom), (255, 120, 80), 1)
    draw_contrast_text(
        out,
        f"VALD KANT y={edge}  konfidens={conf:.2f}",
        (x1, max(28, y1 - 10)),
        (80, 255, 80),
        0.65,
        2,
    )
    return out
