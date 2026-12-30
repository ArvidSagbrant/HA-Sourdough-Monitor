# Copyright 2026 Arvid Sagbrant
# SPDX-License-Identifier: Apache-2.0

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import cv2

from camera import CameraError, annotate_detection, detect_top, fetch_frame
from home_assistant import list_temperature_sensors
from journal import (
    MAX_PHOTO_BYTES,
    add_bake_photo,
    bake_detail,
    create_bake,
    delete_bake_photo,
    get_bake,
    get_state,
    list_bakes,
    phase_bake,
    photo_path,
    set_active_bake,
    set_default_temperature_sensor,
    set_featured_photo,
    update_bake,
)
from session import fermentation_forecast, is_active
from settings import (
    DETECTION_KEYS,
    DETECTION_OVERRIDE_PATH,
    LOG,
    ROI_KEYS,
    ROI_OVERRIDE_PATH,
    cfg,
    clear_detection_override,
    clear_roi_override,
    current_detection,
    current_roi,
    save_detection_override,
    save_roi_override,
    validate_detection,
    validate_roi,
)

UI_ROOT = Path(__file__).resolve().parent
SCRIPTS = {
    "ui.js", "ui-common.js", "ui-journal.js", "ui-camera.js", "ui-calculators.js", "ui-forecast.js"
}


class Handler(BaseHTTPRequestHandler):
    def _allowed(self):
        return self.client_address[0] in {"172.30.32.2", "127.0.0.1", "::1"} or self.client_address[
            0
        ].startswith("172.30.")

    def _json(self, status, obj):
        data = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        n = int(self.headers.get("Content-Length", "0"))
        return json.loads(self.rfile.read(n) or b"{}")

    def _photo(self, bid, photo_id):
        bake = get_bake(bid)
        if not any(
            isinstance(p, dict) and p.get("id") == photo_id
            for p in bake.get("media", {}).get("photos", [])
        ):
            raise KeyError(photo_id)
        data = photo_path(bid, photo_id).read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Cache-Control", "private, max-age=86400")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _static(self, filename, content_type):
        data = (UI_ROOT / filename).read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if not self._allowed():
            return self.send_error(403)
        path = urlparse(self.path).path.rstrip("/")
        qs = parse_qs(urlparse(self.path).query)
        if path in {"", "/"}:
            return self._static("ui.html", "text/html; charset=utf-8")
        if path.removeprefix("/") in SCRIPTS:
            return self._static(path.removeprefix("/"), "text/javascript; charset=utf-8")
        if path.endswith("/api/forecast"):
            try:
                target = float(qs.get("target", ["50"])[0])
                if not 1 <= target <= 300:
                    raise ValueError
            except ValueError:
                return self._json(400, {"error": "Ange ett jäsmål mellan 1 och 300 procent."})
            return self._json(200, fermentation_forecast(target))
        if path.endswith("/api/config") or path == "/api/config":
            return self._json(
                200,
                {
                    "camera_source": cfg.get("camera_source"),
                    "camera_url": cfg.get("camera_url"),
                    **current_roi(),
                    "override_active": ROI_OVERRIDE_PATH.exists(),
                    "active_bake_id": get_state("active_bake_id"),
                    "session_active": is_active(),
                    "default_temperature_sensor_entity_id": get_state(
                        "default_temperature_sensor_id"
                    ),
                },
            )
        if path.endswith("/api/temperature-sensors") or path == "/api/temperature-sensors":
            try:
                return self._json(200, list_temperature_sensors())
            except Exception as e:
                LOG.exception("Kunde inte hämta temperatursensorer")
                return self._json(502, {"error": str(e)})
        if path.endswith("/api/detection") or path == "/api/detection":
            return self._json(
                200, {**current_detection(), "override_active": DETECTION_OVERRIDE_PATH.exists()}
            )
        if path.endswith("/api/detection-preview.jpg") or path == "/api/detection-preview.jpg":
            try:
                raw = {k: qs[k][0] for k in DETECTION_KEYS if k in qs}
                params = validate_detection({**current_detection(), **raw})
                draft_roi = {k: qs[k][0] for k in ROI_KEYS if k in qs}
                roi = validate_roi({**current_roi(), **draft_roi}) if draft_roi else None
            except (ValueError, OverflowError) as e:
                return self._json(400, {"error": str(e)})
            try:
                img = fetch_frame()
                edge, _, conf, bounds, candidates = detect_top(img, params, roi=roi)
                ann = annotate_detection(img, edge, bounds, conf, candidates, params)
                ok, enc = cv2.imencode(".jpg", ann, [cv2.IMWRITE_JPEG_QUALITY, 90])
                if not ok:
                    raise CameraError("Kunde inte koda detektionsbilden")
            except Exception:
                LOG.exception("Detektionspreview misslyckades")
                return self._json(502, {"error": "Kunde inte skapa en detektionsbild"})
            data = enc.tobytes()
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass
            return
        if path.endswith("/api/preview.jpg") or path == "/api/preview.jpg":
            try:
                img = fetch_frame()
                ok, enc = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 88])
                data = enc.tobytes()
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                return self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                return
            except Exception as e:
                LOG.exception("RTSP/Preview misslyckades")
                return self.send_error(502, str(e))
        if path.endswith("/api/bakes") or path == "/api/bakes":
            return self._json(200, list_bakes(min(int(qs.get("limit", ["50"])[0]), 200)))
        if "/api/bakes/" in path and "/photos/" in path:
            rest = path.split("/api/bakes/", 1)[1]
            bid, photo_id = map(unquote, rest.split("/photos/", 1))
            try:
                return self._photo(bid, photo_id)
            except (KeyError, FileNotFoundError, ValueError):
                return self._json(404, {"error": "not_found"})
        if "/api/bakes/" in path:
            bid = unquote(path.split("/api/bakes/", 1)[1].split("/")[0])
            try:
                return self._json(200, bake_detail(bid))
            except KeyError:
                return self._json(404, {"error": "not_found"})
        return self.send_error(404)

    def do_POST(self):
        if not self._allowed():
            return self.send_error(403)
        path = urlparse(self.path).path.rstrip("/")
        try:
            if path.endswith("/api/roi") or path == "/api/roi":
                return self._json(200, save_roi_override(self._body()))
            if path.endswith("/api/detection") or path == "/api/detection":
                return self._json(200, save_detection_override(self._body()))
            if (
                path.endswith("/api/default-temperature-sensor")
                or path == "/api/default-temperature-sensor"
            ):
                return self._json(
                    200,
                    {
                        "default_temperature_sensor_entity_id": set_default_temperature_sensor(
                            self._body().get("id")
                        )
                    },
                )
            if path.endswith("/api/bakes") or path == "/api/bakes":
                return self._json(201, create_bake(self._body()))
            if "/api/bakes/" in path and path.endswith("/photos"):
                bid = unquote(path.split("/api/bakes/", 1)[1].rsplit("/photos", 1)[0])
                n = int(self.headers.get("Content-Length", "0"))
                if n > MAX_PHOTO_BYTES:
                    return self._json(413, {"error": "Bilden är för stor (max 15 MB)"})
                data = self.rfile.read(n)
                name = unquote(self.headers.get("X-Photo-Filename", "photo.jpg"))
                caption = unquote(self.headers.get("X-Photo-Caption", ""))
                featured = self.headers.get("X-Photo-Featured", "false").lower() == "true"
                return self._json(201, add_bake_photo(bid, data, name, caption, featured))
            if "/api/bakes/" in path and "/photos/" in path and path.endswith("/featured"):
                rest = path.split("/api/bakes/", 1)[1].rsplit("/featured", 1)[0]
                bid, photo_id = map(unquote, rest.split("/photos/", 1))
                self._body()
                return self._json(200, set_featured_photo(bid, photo_id))
            if path.endswith("/api/active-bake") or path == "/api/active-bake":
                p = self._body()
                return self._json(200, {"active_bake_id": set_active_bake(p.get("id"))})
            if "/api/bakes/" in path and "/phase/" in path:
                rest = path.split("/api/bakes/", 1)[1]
                bid, phase = rest.split("/phase/", 1)
                return self._json(200, phase_bake(unquote(bid), phase, self._body()))
            if "/api/bakes/" in path and path.endswith("/clone"):
                bid = path.split("/api/bakes/", 1)[1].rsplit("/clone", 1)[0]
                src = get_bake(bid)
                p = self._body()
                return self._json(
                    201,
                    create_bake(
                        {
                            "name": p.get("name") or src["name"] + " kopia",
                            "recipe": src["recipe"],
                            "bake": src["bake"],
                        }
                    ),
                )
        except KeyError:
            return self._json(404, {"error": "not_found"})
        except Exception as e:
            return self._json(400, {"error": str(e)})
        return self.send_error(404)

    def do_PATCH(self):
        if not self._allowed():
            return self.send_error(403)
        path = urlparse(self.path).path.rstrip("/")
        if "/api/bakes/" in path:
            bid = unquote(path.split("/api/bakes/", 1)[1].split("/")[0])
            try:
                return self._json(200, update_bake(bid, self._body()))
            except KeyError:
                return self._json(404, {"error": "not_found"})
        return self.send_error(404)

    def do_DELETE(self):
        if not self._allowed():
            return self.send_error(403)
        path = urlparse(self.path).path.rstrip("/")
        if path.endswith("/api/roi") or path == "/api/roi":
            return self._json(200, clear_roi_override())
        if path.endswith("/api/detection") or path == "/api/detection":
            return self._json(200, clear_detection_override())
        if "/api/bakes/" in path and "/photos/" in path:
            rest = path.split("/api/bakes/", 1)[1]
            bid, photo_id = map(unquote, rest.split("/photos/", 1))
            try:
                delete_bake_photo(bid, photo_id)
                return self._json(200, {"deleted": photo_id})
            except (KeyError, ValueError):
                return self._json(404, {"error": "not_found"})
        return self.send_error(404)

    def log_message(self, fmt, *args):
        LOG.debug("Web UI: " + fmt, *args)


def start_web_ui():
    s = ThreadingHTTPServer(("0.0.0.0", 8099), Handler)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    LOG.info("Webbgränssnitt startat: port=8099")
    return s
