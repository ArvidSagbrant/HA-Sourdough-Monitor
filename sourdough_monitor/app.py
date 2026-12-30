# Copyright 2026 Arvid Sagbrant
# SPDX-License-Identifier: Apache-2.0

import logging
import time

import requests

import journal
import mqtt_integration
import session
import settings
from camera import CameraError, safe_camera_error
from mqtt_integration import BASE_TOPIC, publish
from settings import LOG, VERSION, cfg
from web import start_web_ui

LOG_LEVELS = {"error": logging.ERROR, "info": logging.INFO, "debug": logging.DEBUG}


def configure_logging(value):
    name = str(value or "info").strip().lower()
    if name not in LOG_LEVELS:
        LOG.warning("Okänd loggnivå %r; använder info", value)
        name = "info"
    LOG.setLevel(LOG_LEVELS[name])
    return name


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg.update(settings.load_options())
    level = configure_logging(cfg.get("log_level", "info"))
    LOG.info(
        "Startar Sourdough Monitor %s: loggnivå=%s kamerakälla=%s intervall=%ss",
        VERSION,
        level,
        cfg.get("camera_source", "snapshot"),
        cfg.get("interval_seconds", 60),
    )
    settings.MEDIA_ROOT.mkdir(parents=True, exist_ok=True)
    journal.init_db()
    cfg.update(settings.DETECTION_DEFAULTS)
    cfg.update(settings.load_roi_override())
    cfg.update(settings.load_detection_override())
    session.restore_session()
    journal.on_change = mqtt_integration.publish_journal_state
    start_web_ui()
    mqtt_integration.setup_mqtt(
        is_active=session.is_active,
        start_session=session.start_session,
        stop_session=session.stop_session,
        build_timelapse=session.build_timelapse,
    )
    publish(f"{BASE_TOPIC}/availability", "online", True)
    LOG.info("Sourdough Monitor redo")

    while True:
        try:
            if session.is_active():
                session.process_frame()
                time.sleep(max(1, int(cfg["interval_seconds"])))
            else:
                time.sleep(1)
        except (CameraError, requests.RequestException) as error:
            LOG.error("Kamerafel: %s", safe_camera_error(error))
            if session.is_active():
                publish(f"{BASE_TOPIC}/state/status", "camera_error", True)
            time.sleep(10)
        except Exception:
            LOG.exception("Fel i övervakningsloopen")
            if session.is_active():
                publish(f"{BASE_TOPIC}/state/status", "error", True)
            time.sleep(10)


if __name__ == "__main__":
    main()
