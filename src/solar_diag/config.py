"""Volitelné sítě a loggery. Veřejné adresy se nepřidají."""

from __future__ import annotations

from pathlib import Path

import yaml

from solar_diag.network import OutsideSolarNetwork, assert_solar_host, configured_network


def load_config(path: Path) -> tuple[list[dict], list[str], list[str]]:
    if not path.exists():
        return [], [], []
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        return [], ["config.yaml musí být mapa s klíčem devices"], []

    errors: list[str] = []
    networks: list[str] = []
    requested = []
    if raw.get("subnet") is not None:
        requested.append(raw.get("subnet"))
    extra = raw.get("networks") or []
    if isinstance(extra, list):
        requested.extend(extra)
    elif extra is not None:
        errors.append("networks musí být seznam")
    for item in requested:
        try:
            networks.append(str(configured_network(str(item))))
        except OutsideSolarNetwork as exc:
            errors.append(str(exc))

    devices: list[dict] = []
    entries = raw.get("devices") or []
    if not isinstance(entries, list):
        return [], errors + ["devices musí být seznam"], networks

    for item in entries:
        if not isinstance(item, dict) or "ip" not in item:
            errors.append("Položka v devices nemá ip")
            continue
        ip = str(item["ip"]).strip()
        try:
            assert_solar_host(ip)
        except OutsideSolarNetwork as exc:
            errors.append(str(exc))
            continue
        serial_raw = item.get("serial") or 0
        try:
            serial = int(serial_raw)
        except (TypeError, ValueError):
            errors.append(f"{ip}: sériové číslo {serial_raw} není číslo")
            continue
        name = str(item["name"]).strip() if item.get("name") else None
        devices.append({"ip": ip, "serial": serial, "name": name})
    return devices, errors, networks
