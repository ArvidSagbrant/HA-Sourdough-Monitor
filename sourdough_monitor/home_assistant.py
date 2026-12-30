# Copyright 2026 Arvid Sagbrant
# SPDX-License-Identifier: Apache-2.0

import os
from urllib.parse import quote

import requests


def supervisor_mqtt_service():
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        raise RuntimeError("SUPERVISOR_TOKEN saknas")
    r = requests.get(
        "http://supervisor/services/mqtt", headers={"Authorization": f"Bearer {token}"}, timeout=10
    )
    r.raise_for_status()
    body = r.json()
    if body.get("result") != "ok":
        raise RuntimeError(body.get("message") or "MQTT-tjänsten kunde inte hämtas")
    data = body.get("data") or {}
    return (
        str(data["host"]),
        int(data.get("port", 1883)),
        str(data.get("username", "") or ""),
        str(data.get("password", "") or ""),
        bool(data.get("ssl", False)),
    )


def home_assistant_headers():
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        raise RuntimeError("SUPERVISOR_TOKEN saknas")
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def temperature_c(value, unit):
    value = float(value)
    normalized = str(unit or "").strip().replace("°", "").upper()
    if normalized in {"F", "℉"}:
        return (value - 32) * 5 / 9
    if normalized == "K":
        return value - 273.15
    return value


def temperature_sensor_from_state(state):
    entity_id = str(state.get("entity_id") or "")
    attributes = state.get("attributes") or {}
    unit = attributes.get("unit_of_measurement") or ""
    if not entity_id.startswith("sensor.") or attributes.get("device_class") != "temperature":
        raise ValueError("Entiteten är inte en temperatursensor")
    try:
        value = round(temperature_c(state.get("state"), unit), 2)
    except (TypeError, ValueError):
        raise ValueError("Temperatursensorn saknar ett numeriskt värde")
    return {
        "entity_id": entity_id,
        "name": attributes.get("friendly_name") or entity_id,
        "temperature_c": value,
        "source_value": state.get("state"),
        "source_unit": unit,
        "updated_at": state.get("last_updated") or state.get("last_changed"),
        "available": True,
    }


def list_temperature_sensors():
    r = requests.get(
        "http://supervisor/core/api/states", headers=home_assistant_headers(), timeout=10
    )
    r.raise_for_status()
    sensors = []
    for state in r.json():
        try:
            sensors.append(temperature_sensor_from_state(state))
        except ValueError:
            pass
    return sorted(sensors, key=lambda sensor: sensor["name"].casefold())


def read_temperature_sensor(entity_id):
    entity_id = str(entity_id or "").strip()
    if not entity_id.startswith("sensor.") or any(
        c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_."
        for c in entity_id
    ):
        raise ValueError("Ogiltigt sensor-id")
    r = requests.get(
        "http://supervisor/core/api/states/" + quote(entity_id, safe=""),
        headers=home_assistant_headers(),
        timeout=10,
    )
    r.raise_for_status()
    return temperature_sensor_from_state(r.json())
