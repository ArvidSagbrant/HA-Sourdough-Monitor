# Copyright 2026 Arvid Sagbrant
# SPDX-License-Identifier: Apache-2.0

import hashlib
import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from home_assistant import read_temperature_sensor
from settings import LOG, media_uri
import settings

DB_PATH = Path("/data/sourdough_journal.db")
MAX_PHOTO_BYTES = 15 * 1024 * 1024
MAX_PHOTO_EDGE = 2560
on_change = None


SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS bakes (
 id TEXT PRIMARY KEY, name TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active', started_at TEXT NOT NULL, finished_at TEXT,
 recipe_json TEXT NOT NULL DEFAULT '{}', process_json TEXT NOT NULL DEFAULT '{}', bake_json TEXT NOT NULL DEFAULT '{}',
 result_json TEXT NOT NULL DEFAULT '{}', media_json TEXT NOT NULL DEFAULT '{}', notes TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY AUTOINCREMENT, bake_id TEXT NOT NULL, kind TEXT NOT NULL, ts TEXT NOT NULL, data_json TEXT NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS measurements (seq INTEGER PRIMARY KEY AUTOINCREMENT, bake_id TEXT NOT NULL, session TEXT, ts TEXT NOT NULL, growth REAL, height_px INTEGER, edge_y INTEGER, confidence REAL, status TEXT, temperature_c REAL, temperature_sensor TEXT);
CREATE TABLE IF NOT EXISTS app_state (key TEXT PRIMARY KEY, value TEXT);
CREATE INDEX IF NOT EXISTS idx_events_bake_ts ON events(bake_id,ts);
CREATE INDEX IF NOT EXISTS idx_measurements_bake_ts ON measurements(bake_id,ts);
"""
JSON_COLS = ("recipe", "process", "bake", "result", "media")
PHASES = (
    ("starter_used", "starter_used_at", "Degblandning"),
    ("bulk_start", "bulk_start", "Bulkjäsning"),
    ("bulk_end", "bulk_end", "Formning"),
    ("proof_start", "proof_start", "Slutjäsning"),
    ("proof_end", "proof_end", "Redo att baka"),
    ("baked", "baked_at", "Bakad"),
)


def now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def phase_time_iso(value=None):
    if value is None or value == "":
        return now_iso()
    if not isinstance(value, str):
        raise ValueError("Etapptiden måste vara en ISO 8601-sträng")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as e:
        raise ValueError("Ogiltig etapptid") from e
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Etapptiden måste innehålla tidszon")
    return parsed.astimezone().isoformat(timespec="seconds")


@contextmanager
def db(*, write=False):
    connection = sqlite3.connect(DB_PATH, timeout=10)
    connection.row_factory = sqlite3.Row
    try:
        # Reserve the write transaction before reading JSON that will be merged.
        with connection:
            if write:
                connection.execute("BEGIN IMMEDIATE")
            yield connection
    finally:
        connection.close()


def init_db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with db() as c:
        c.executescript(SCHEMA)
        columns = {r["name"] for r in c.execute("PRAGMA table_info(measurements)").fetchall()}
        if "temperature_c" not in columns:
            c.execute("ALTER TABLE measurements ADD COLUMN temperature_c REAL")
        if "temperature_sensor" not in columns:
            c.execute("ALTER TABLE measurements ADD COLUMN temperature_sensor TEXT")
        c.execute(
            "DELETE FROM app_state WHERE key='active_bake_id' AND value NOT IN (SELECT id FROM bakes)"
        )


def decode_bake(r):
    d = dict(r)
    for k in JSON_COLS:
        d[k] = json.loads(d.pop(k + "_json") or "{}")
    return d


def bake_stage(bake):
    stage = {"key": "planning", "label": "Planering", "changed_at": bake.get("started_at")}
    process = bake.get("process") or {}
    history = []
    for phase, key, label in PHASES:
        if process.get(key):
            stage = {"key": phase, "label": label, "changed_at": process[key]}
            history.append({**stage})
    return stage, history


def enrich_bake(bake):
    stage, history = bake_stage(bake)
    bake["stage"] = stage
    bake["stage_history"] = history
    return bake


def _get_state(connection, key):
    row = connection.execute("SELECT value FROM app_state WHERE key=?", (key,)).fetchone()
    return row["value"] if row else None


def get_state(key):
    with db() as connection:
        return _get_state(connection, key)


def _set_state(connection, key, value):
    if value is None:
        connection.execute("DELETE FROM app_state WHERE key=?", (key,))
    else:
        connection.execute(
            "INSERT INTO app_state(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )


def set_state(key, value):
    with db(write=True) as connection:
        _set_state(connection, key, value)


def _notify():
    if on_change is not None:
        try:
            on_change()
        except Exception:
            LOG.exception("Kunde inte publicera journalens tillstånd")


def _get_bake(connection, bid):
    row = connection.execute("SELECT * FROM bakes WHERE id=?", (bid,)).fetchone()
    if row is None:
        raise KeyError(bid)
    return decode_bake(row)


def get_bake(bid):
    with db() as connection:
        return _get_bake(connection, bid)


def list_bakes(limit=50):
    with db() as connection:
        rows = connection.execute("SELECT * FROM bakes ORDER BY started_at DESC LIMIT ?", (limit,))
        return [enrich_bake(decode_bake(row)) for row in rows]


def _next_bake_id(connection):
    day = datetime.now().astimezone().date().isoformat()
    rows = connection.execute("SELECT id FROM bakes WHERE id LIKE ?", (day + "-%",))
    numbers = []
    for row in rows:
        try:
            numbers.append(int(row["id"].rsplit("-", 1)[1]))
        except ValueError:
            continue
    return f"{day}-{max(numbers, default=0) + 1:02d}"


def _add_event(connection, bid, kind, data):
    connection.execute(
        "INSERT INTO events(bake_id,kind,ts,data_json) VALUES(?,?,?,?)",
        (bid, kind, now_iso(), json.dumps(data, ensure_ascii=False)),
    )


def create_bake(payload):
    stamp = now_iso()
    name = (payload.get("name") or "Nytt surdegsbröd").strip()
    payload = dict(payload)
    process = dict(payload.get("process") or {})
    with db(write=True) as connection:
        bid = payload.get("id") or _next_bake_id(connection)
        sensor = _get_state(connection, "default_temperature_sensor_id")
        if "temperature_sensor_entity_id" not in process and sensor:
            process["temperature_sensor_entity_id"] = sensor
        payload["process"] = process
        sections = [json.dumps(payload.get(key) or {}, ensure_ascii=False) for key in JSON_COLS]
        connection.execute(
            "INSERT INTO bakes(id,name,status,started_at,recipe_json,process_json,bake_json,"
            "result_json,media_json,notes,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                bid,
                name,
                payload.get("status", "active"),
                payload.get("started_at") or stamp,
                *sections,
                payload.get("notes", ""),
                stamp,
                stamp,
            ),
        )
        _set_state(connection, "active_bake_id", bid)
        _add_event(connection, bid, "created", {"name": name})
        bake = _get_bake(connection, bid)
    _notify()
    LOG.info("Bak skapat och aktiverat: id=%s namn=%s", bid, name)
    return bake


def _update_bake(connection, bake, patch):
    bid = bake["id"]
    values = {
        key: patch[key]
        for key in ("name", "status", "started_at", "finished_at", "notes")
        if key in patch
    }
    for key in JSON_COLS:
        if key in patch:
            merged = dict(bake.get(key) or {})
            merged.update(patch[key] or {})
            values[key + "_json"] = json.dumps(merged, ensure_ascii=False)
    values["updated_at"] = now_iso()
    assignments = ", ".join(f"{key}=?" for key in values)
    connection.execute(f"UPDATE bakes SET {assignments} WHERE id=?", (*values.values(), bid))
    _add_event(connection, bid, "updated", patch)


def update_bake(bid, patch):
    with db(write=True) as connection:
        _update_bake(connection, _get_bake(connection, bid), patch)
        bake = _get_bake(connection, bid)
    _notify()
    return bake


def phase_bake(bid, phase, data=None):
    keys = {phase: key for phase, key, _ in PHASES}
    if phase not in keys:
        raise ValueError("Okänd fas")
    data = dict(data or {})
    phase_at = phase_time_iso(data.pop("at", None))
    patch = {"process": {**data, keys[phase]: phase_at}}
    if phase == "baked":
        patch.update(status="finished", finished_at=phase_at)
    with db(write=True) as connection:
        _update_bake(connection, _get_bake(connection, bid), patch)
        _add_event(connection, bid, phase, {**data, "at": phase_at})
        bake = _get_bake(connection, bid)
    _notify()
    LOG.info("Bakfas uppdaterad: bak=%s fas=%s tid=%s", bid, phase, phase_at)
    return enrich_bake(bake)


def set_active_bake(bid):
    with db(write=True) as connection:
        if bid is not None:
            _get_bake(connection, bid)
        _set_state(connection, "active_bake_id", bid)
    _notify()
    LOG.info("Aktivt bak ändrat: bak=%s", bid or "inget")
    return bid


def set_default_temperature_sensor(entity_id):
    entity_id = str(entity_id or "").strip() or None
    if entity_id and (
        not entity_id.startswith("sensor.")
        or any(
            char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_."
            for char in entity_id
        )
    ):
        raise ValueError("Ogiltigt sensor-id")
    set_state("default_temperature_sensor_id", entity_id)
    return entity_id


def bake_temperature(bid):
    if not bid:
        return None
    sensor = (get_bake(bid).get("process") or {}).get("temperature_sensor_entity_id")
    return read_temperature_sensor(sensor) if sensor else None


def record_frame(state, bid, session, growth, height, edge, confidence, status, reading):
    with db(write=True) as connection:
        _set_state(connection, "monitor_session", state)
        if bid:
            connection.execute(
                "INSERT INTO measurements(bake_id,session,ts,growth,height_px,edge_y,confidence,"
                "status,temperature_c,temperature_sensor) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    bid,
                    session,
                    now_iso(),
                    growth,
                    height,
                    edge,
                    confidence,
                    status,
                    reading["temperature_c"] if reading else None,
                    reading["entity_id"] if reading else None,
                ),
            )


def bake_detail(bid):
    out = enrich_bake(get_bake(bid))
    with db() as c:
        out["events"] = [
            dict(r)
            for r in c.execute(
                "SELECT seq,kind,ts,data_json FROM events WHERE bake_id=? ORDER BY ts, seq", (bid,)
            ).fetchall()
        ]
        for e in out["events"]:
            e["data"] = json.loads(e.pop("data_json") or "{}")
        m = c.execute(
            "SELECT COUNT(*) n, MIN(growth) min_growth, MAX(growth) max_growth, AVG(growth) avg_growth, COUNT(temperature_c) temperature_n, MIN(temperature_c) min_temperature_c, MAX(temperature_c) max_temperature_c, AVG(temperature_c) avg_temperature_c, (SELECT temperature_c FROM measurements latest WHERE latest.bake_id=? AND temperature_c IS NOT NULL ORDER BY ts DESC, seq DESC LIMIT 1) latest_temperature_c, (SELECT ts FROM measurements latest WHERE latest.bake_id=? AND temperature_c IS NOT NULL ORDER BY ts DESC, seq DESC LIMIT 1) latest_temperature_at FROM measurements WHERE bake_id=?",
            (bid, bid, bid),
        ).fetchone()
        out["measurement_summary"] = dict(m)
    sensor = (out.get("process") or {}).get("temperature_sensor_entity_id")
    if sensor:
        try:
            out["temperature"] = read_temperature_sensor(sensor)
        except Exception as e:
            out["temperature"] = {"entity_id": sensor, "available": False, "error": str(e)}
    for photo in out.get("media", {}).get("photos", []):
        photo["url"] = (
            f"api/bakes/{quote(bid,safe='')}/photos/{quote(str(photo.get('id','')),safe='')}"
        )
    return out


def bake_photo_dir(bid):
    return settings.MEDIA_ROOT / "bakes" / hashlib.sha256(bid.encode()).hexdigest()[:20]


def photo_path(bid, photo_id):
    if not photo_id or any(
        c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-" for c in photo_id
    ):
        raise ValueError("Ogiltigt foto-id")
    return bake_photo_dir(bid) / (photo_id + ".jpg")


def _photos(bake):
    return [
        dict(photo) for photo in bake.get("media", {}).get("photos", []) if isinstance(photo, dict)
    ]


def add_bake_photo(bid, data, original_name="", caption="", featured=False):
    import cv2
    import numpy as np

    if not data:
        raise ValueError("Bilden är tom")
    if len(data) > MAX_PHOTO_BYTES:
        raise ValueError("Bilden är för stor (max 15 MB)")
    get_bake(bid)
    image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("Filen kunde inte läsas som en bild")
    height, width = image.shape[:2]
    scale = min(1.0, MAX_PHOTO_EDGE / max(height, width))
    if scale < 1:
        size = (max(1, round(width * scale)), max(1, round(height * scale)))
        image = cv2.resize(image, size, interpolation=cv2.INTER_AREA)
    height, width = image.shape[:2]
    photo_id = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:8]
    dest = photo_path(bid, photo_id)
    dest.parent.mkdir(parents=True, exist_ok=True)
    temp = dest.with_suffix(".tmp.jpg")
    photo = {
        "id": photo_id,
        "filename": original_name[:200] or "photo.jpg",
        "caption": caption[:500],
        "featured": bool(featured),
        "uploaded_at": now_iso(),
        "width": width,
        "height": height,
        "media_content_id": media_uri(dest),
    }
    try:
        if not cv2.imwrite(str(temp), image, [cv2.IMWRITE_JPEG_QUALITY, 88]):
            raise RuntimeError("Bilden kunde inte sparas")
        temp.replace(dest)
        with db(write=True) as connection:
            bake = _get_bake(connection, bid)
            photos = _photos(bake)
            if featured:
                for item in photos:
                    item["featured"] = False
            photos.append(photo)
            _update_bake(connection, bake, {"media": {"photos": photos}})
            _add_event(
                connection,
                bid,
                "photo_added",
                {
                    "id": photo_id,
                    "filename": photo["filename"],
                    "featured": photo["featured"],
                },
            )
    except Exception:
        temp.unlink(missing_ok=True)
        dest.unlink(missing_ok=True)
        raise
    _notify()
    LOG.info("Foto tillagt: bak=%s foto=%s featured=%s", bid, photo_id, photo["featured"])
    return {**photo, "url": f"api/bakes/{quote(bid, safe='')}/photos/{quote(photo_id, safe='')}"}


def set_featured_photo(bid, photo_id):
    with db(write=True) as connection:
        bake = _get_bake(connection, bid)
        photos = _photos(bake)
        if not any(photo.get("id") == photo_id for photo in photos):
            raise KeyError(photo_id)
        for photo in photos:
            photo["featured"] = photo.get("id") == photo_id
        _update_bake(connection, bake, {"media": {"photos": photos}})
        _add_event(connection, bid, "photo_featured", {"id": photo_id})
    _notify()
    LOG.info("Utvalt foto ändrat: bak=%s foto=%s", bid, photo_id)
    return bake_detail(bid)


def delete_bake_photo(bid, photo_id):
    with db(write=True) as connection:
        bake = _get_bake(connection, bid)
        photos = _photos(bake)
        remaining = [photo for photo in photos if photo.get("id") != photo_id]
        if len(remaining) == len(photos):
            raise KeyError(photo_id)
        path = photo_path(bid, photo_id)
        _update_bake(connection, bake, {"media": {"photos": remaining}})
        _add_event(connection, bid, "photo_deleted", {"id": photo_id})
    try:
        path.unlink(missing_ok=True)
    except OSError:
        LOG.exception("Kunde inte radera bildfil för %s", photo_id)
    _notify()
    LOG.info("Foto raderat: bak=%s foto=%s", bid, photo_id)
