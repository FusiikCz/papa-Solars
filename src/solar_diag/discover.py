"""Hledání Solarman loggerů po jednotlivých sítích."""

from __future__ import annotations

import asyncio
import logging
import socket

from solar_diag.network import (
    DISCOVERY_PORT,
    SOLAR_PORT,
    SOLAR_SUBNET,
    Lan,
    assert_solar_host,
    search_lans,
)

log = logging.getLogger(__name__)

PROBE = b"WIFIKIT-214028-READ"


def parse_discovery(payload: bytes) -> dict | None:
    """Odpověď má tvar ip,mac,serial. Veřejné adresy zahodíme."""
    if payload.strip(b"\x00") == PROBE:
        return None
    text = payload.decode("ascii", errors="ignore").strip("\x00\r\n ")
    parts = [part.strip() for part in text.split(",")]
    if len(parts) < 3 or not parts[2].isdigit():
        return None
    try:
        ip = str(assert_solar_host(parts[0]))
    except ValueError:
        return None
    return {"ip": ip, "mac": parts[1] or None, "serial": int(parts[2])}


def _udp_one(lan: Lan, timeout: float) -> dict[str, dict]:
    found: dict[str, dict] = {}
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        try:
            sock.bind((lan.source_ip or "", 0))
        except OSError:
            sock.bind(("", 0))
        sock.settimeout(timeout)
        sock.sendto(PROBE, (lan.broadcast(), DISCOVERY_PORT))
        while True:
            try:
                data, _addr = sock.recvfrom(1024)
            except socket.timeout:
                break
            item = parse_discovery(data)
            if item:
                found[item["ip"]] = item
    except OSError as exc:
        log.warning("Discovery v %s selhalo: %s", lan.cidr, exc)
    finally:
        sock.close()
    return found


def udp_discover(
    lans: list[Lan] | None = None,
    extra_ips: list[str] | None = None,
    timeout: float = 1.5,
) -> list[dict]:
    found: dict[str, dict] = {}
    for lan in lans or []:
        for ip, item in _udp_one(lan, timeout).items():
            found[ip] = item
    if extra_ips:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.settimeout(timeout)
            for ip in extra_ips:
                try:
                    target = str(assert_solar_host(ip))
                except ValueError:
                    continue
                sock.sendto(PROBE, (target, DISCOVERY_PORT))
            while True:
                try:
                    data, _addr = sock.recvfrom(1024)
                except socket.timeout:
                    break
                item = parse_discovery(data)
                if item:
                    found[item["ip"]] = item
        except OSError as exc:
            log.warning("Discovery na zadané adresy selhalo: %s", exc)
        finally:
            sock.close()
    return list(found.values())


async def tcp_scan(
    lans: list[Lan] | None = None,
    timeout: float = 0.35,
    concurrency: int = 80,
) -> list[str]:
    """Kdo v prohledávaných sítích poslouchá na TCP 8899."""
    hosts: list[str] = []
    seen: set[str] = set()
    for lan in lans or []:
        for ip in lan.hosts():
            if ip not in seen:
                seen.add(ip)
                hosts.append(ip)
    sem = asyncio.Semaphore(concurrency)
    open_hosts: list[str] = []

    async def probe(ip: str) -> None:
        async with sem:
            writer = None
            try:
                _reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(ip, SOLAR_PORT),
                    timeout,
                )
            except (OSError, asyncio.TimeoutError):
                return
            finally:
                if writer is not None:
                    writer.close()
                    try:
                        await writer.wait_closed()
                    except OSError:
                        pass
            open_hosts.append(ip)

    await asyncio.gather(*(probe(ip) for ip in hosts))
    return sorted(open_hosts, key=socket.inet_aton)


def link_status(extra: list[str] | None = None) -> dict:
    lans = search_lans(extra)
    local = [lan for lan in lans if lan.source_ip]
    return {
        "lans": lans,
        "networks": [lan.cidr for lan in lans],
        "on_link": any(lan.source_ip and lan.cidr == SOLAR_SUBNET for lan in lans),
        "source_ip": local[0].source_ip if local else None,
        "local_networks": [lan.cidr for lan in local],
    }
