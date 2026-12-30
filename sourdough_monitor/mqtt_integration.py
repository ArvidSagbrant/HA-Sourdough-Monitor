# Copyright 2026 Arvid Sagbrant
# SPDX-License-Identifier: Apache-2.0

import json
import threading

import paho.mqtt.client as mqtt

import journal
from home_assistant import supervisor_mqtt_service
from settings import LOG, VERSION, cfg

DEVICE_ID = "sourdough_monitor"
BASE_TOPIC = DEVICE_ID
DISCOVERY_PREFIX = "homeassistant"
mqtt_client = None


PHASE_BUTTONS = (
    ("starter_used", "Starter använd", "mdi:shaker-outline"),
    ("bulk_start", "Start bulk", "mdi:timer-play-outline"),
    ("bulk_end", "Slut bulk", "mdi:timer-stop-outline"),
    ("proof_start", "Start proof", "mdi:bread-slice-outline"),
    ("proof_end", "Slut proof", "mdi:check-circle-outline"),
    ("baked", "Bakad", "mdi:bread-slice"),
)


def get_mqtt_service():
    host = str(cfg.get("mqtt_host", "") or "").strip()
    if not host:
        return supervisor_mqtt_service()
    return (
        host,
        int(cfg.get("mqtt_port", 1883)),
        str(cfg.get("mqtt_username", "") or ""),
        str(cfg.get("mqtt_password", "") or ""),
        bool(cfg.get("mqtt_tls", False)),
    )


def publish(topic, payload, retain=False):
    if mqtt_client is None:
        return
    if not isinstance(payload, str):
        payload = json.dumps(payload, ensure_ascii=False)
    mqtt_client.publish(topic, payload, qos=0, retain=retain)


def publish_binary(topic, payload, retain=False):
    if mqtt_client:
        mqtt_client.publish(topic, payload, qos=0, retain=retain)


def device_block():
    return {
        "identifiers": [DEVICE_ID],
        "name": "Sourdough Monitor",
        "manufacturer": "Local Home Assistant Add-on",
        "model": "OpenCV Sourdough Monitor",
        "sw_version": VERSION,
    }


def publish_discovery():
    dev = device_block()
    av = f"{BASE_TOPIC}/availability"
    for oid, name, unit, icon, sc in [
        ("growth", "Surdeg tillväxt", "%", "mdi:chart-line", "measurement"),
        ("height", "Surdeg höjd", "px", "mdi:arrow-expand-vertical", "measurement"),
        ("edge_y", "Surdeg topp Y", "px", "mdi:axis-y-arrow", "measurement"),
        ("frames", "Surdeg bilder", None, "mdi:image-multiple", "total_increasing"),
        ("elapsed", "Surdeg tid", "min", "mdi:timer-outline", "measurement"),
    ]:
        p = {
            "name": name,
            "unique_id": f"{DEVICE_ID}_{oid}",
            "state_topic": f"{BASE_TOPIC}/state/{oid}",
            "availability_topic": av,
            "device": dev,
            "icon": icon,
        }
        if unit:
            p["unit_of_measurement"] = unit
        if sc:
            p["state_class"] = sc
        publish(f"{DISCOVERY_PREFIX}/sensor/{DEVICE_ID}/{oid}/config", p, True)
    for oid, name, icon in [
        ("status", "Surdeg status", "mdi:state-machine"),
        ("session", "Surdeg session", "mdi:identifier"),
        ("active_bake", "Aktivt bak", "mdi:bread-slice"),
    ]:
        payload = {
            "name": name,
            "unique_id": f"{DEVICE_ID}_{oid}",
            "state_topic": f"{BASE_TOPIC}/state/{oid}",
            "availability_topic": av,
            "device": dev,
            "icon": icon,
        }
        if oid == "active_bake":
            payload["json_attributes_topic"] = f"{BASE_TOPIC}/attributes/{oid}"
        publish(f"{DISCOVERY_PREFIX}/sensor/{DEVICE_ID}/{oid}/config", payload, True)
    publish(
        f"{DISCOVERY_PREFIX}/image/{DEVICE_ID}/preview/config",
        {
            "name": "Surdeg preview",
            "unique_id": f"{DEVICE_ID}_preview",
            "image_topic": f"{BASE_TOPIC}/image/preview",
            "content_type": "image/jpeg",
            "availability_topic": av,
            "device": dev,
        },
        True,
    )
    publish(
        f"{DISCOVERY_PREFIX}/sensor/{DEVICE_ID}/timelapse/config",
        {
            "name": "Surdeg timelapse",
            "unique_id": f"{DEVICE_ID}_timelapse",
            "state_topic": f"{BASE_TOPIC}/state/timelapse",
            "json_attributes_topic": f"{BASE_TOPIC}/attributes/timelapse",
            "availability_topic": av,
            "device": dev,
            "icon": "mdi:movie-open",
        },
        True,
    )
    publish(
        f"{DISCOVERY_PREFIX}/binary_sensor/{DEVICE_ID}/active/config",
        {
            "name": "Surdeg övervakning",
            "unique_id": f"{DEVICE_ID}_active",
            "state_topic": f"{BASE_TOPIC}/state/active",
            "payload_on": "ON",
            "payload_off": "OFF",
            "availability_topic": av,
            "device": dev,
            "icon": "mdi:camera-timer",
        },
        True,
    )
    for oid, name, icon in [
        ("start", "Starta surdeg", "mdi:play"),
        ("stop", "Stoppa och bygg timelapse", "mdi:stop"),
        ("build", "Bygg timelapse nu", "mdi:movie-open-plus"),
    ]:
        publish(
            f"{DISCOVERY_PREFIX}/button/{DEVICE_ID}/{oid}/config",
            {
                "name": name,
                "unique_id": f"{DEVICE_ID}_{oid}",
                "command_topic": f"{BASE_TOPIC}/cmd/{oid}",
                "payload_press": "PRESS",
                "availability_topic": av,
                "device": dev,
                "icon": icon,
            },
            True,
        )
    for phase, name, icon in PHASE_BUTTONS:
        publish(
            f"{DISCOVERY_PREFIX}/button/{DEVICE_ID}/phase_{phase}/config",
            {
                "name": f"Etapp: {name}",
                "unique_id": f"{DEVICE_ID}_phase_{phase}",
                "command_topic": f"{BASE_TOPIC}/cmd/phase/{phase}",
                "payload_press": "PRESS",
                "availability_topic": av,
                "device": dev,
                "icon": icon,
            },
            True,
        )
    publish(av, "online", True)
    publish_journal_state()


def publish_journal_state():
    active_bake_id = journal.get_state("active_bake_id")
    if active_bake_id:
        try:
            b = journal.get_bake(active_bake_id)
            stage, _ = journal.bake_stage(b)
            process = b.get("process") or {}
            publish(f"{BASE_TOPIC}/state/active_bake", b["name"], True)
            publish(
                f"{BASE_TOPIC}/attributes/active_bake",
                {
                    "id": b["id"],
                    "status": b["status"],
                    "started_at": b["started_at"],
                    "stage": stage["label"],
                    "stage_key": stage["key"],
                    "stage_changed_at": stage["changed_at"],
                    "temperature_sensor_entity_id": process.get("temperature_sensor_entity_id"),
                },
                True,
            )
            return
        except KeyError:
            pass
    publish(f"{BASE_TOPIC}/state/active_bake", "none", True)
    publish(f"{BASE_TOPIC}/attributes/active_bake", {}, True)


def on_disconnect(client, userdata, disconnect_flags, reason_code, properties=None):
    if str(reason_code) not in {"0", "Success", "Normal disconnection"}:
        LOG.warning("MQTT frånkopplad: %s", reason_code)
    else:
        LOG.info("MQTT frånkopplad")


def setup_mqtt(*, is_active, start_session, stop_session, build_timelapse):
    def on_connect(client, userdata, flags, reason_code, properties=None):
        if getattr(reason_code, "is_failure", False):
            LOG.error("MQTT-anslutning misslyckades: %s", reason_code)
            return
        client.subscribe(f"{BASE_TOPIC}/cmd/#")
        publish_discovery()
        publish(f"{BASE_TOPIC}/state/active", "ON" if is_active() else "OFF", True)
        LOG.info("MQTT ansluten och discovery publicerad")

    commands = {
        f"{BASE_TOPIC}/cmd/start": start_session,
        f"{BASE_TOPIC}/cmd/stop": stop_session,
        f"{BASE_TOPIC}/cmd/build": build_timelapse,
    }

    def on_message(client, userdata, message):
        if message.payload.decode(errors="replace") != "PRESS":
            return
        if message.topic in commands:
            threading.Thread(target=commands[message.topic], daemon=True).start()
        elif message.topic.startswith(f"{BASE_TOPIC}/cmd/phase/"):
            phase = message.topic.removeprefix(f"{BASE_TOPIC}/cmd/phase/")
            if phase not in {item[0] for item in journal.PHASES}:
                LOG.warning("Okänd bakfas via MQTT: %s", phase)
                return
            bake_id = journal.get_state("active_bake_id")
            if not bake_id:
                LOG.warning("Kan inte sätta bakfas via MQTT: inget aktivt bak")
                return
            threading.Thread(target=journal.phase_bake, args=(bake_id, phase), daemon=True).start()

    global mqtt_client
    host, port, user, password, ssl = get_mqtt_service()
    client = mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2, client_id="sourdough-monitor", clean_session=True
    )
    if user:
        client.username_pw_set(user, password)
    if ssl:
        client.tls_set()
    client.will_set(f"{BASE_TOPIC}/availability", "offline", retain=True)
    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client.on_message = on_message
    client.connect(host, port, 60)
    mqtt_client = client
    client.loop_start()
    LOG.info("MQTT-anslutning initierad: värd=%s port=%s tls=%s", host, port, ssl)
