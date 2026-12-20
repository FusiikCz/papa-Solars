"""Sítě, ve kterých se smí hledat solární loggery.

Každá síť je samostatný modul. Známá solární síť je v seznamu vždy.
K ní se přidá každá skutečná místní síť počítače a volitelné sítě
z config.yaml. Veřejné adresy, Tailscale a virtuální adaptéry ne.
"""

from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass

SOLAR_SUBNET = "192.168.99.0/24"
SOLAR_NETWORK = ipaddress.ip_network(SOLAR_SUBNET)
SOLAR_PORT = 8899
DISCOVERY_PORT = 48899

_PRIVATE = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
)
_CGNAT = ipaddress.ip_network("100.64.0.0/10")
_SKIP_ADAPTER = (
    "vmware",
    "hyper-v",
    "vethernet",
    "virtualbox",
    "wsl",
    "bluetooth",
    "tailscale",
    "loopback",
    "docker",
    "zerotier",
    "teredo",
    "isatap",
    "wan miniport",
    "pseudo",
)


class OutsideSolarNetwork(ValueError):
    """Cíl není soukromá adresa, na které může být logger."""


@dataclass(frozen=True)
class Lan:
    network: ipaddress.IPv4Network
    source_ip: str | None
    name: str

    @property
    def cidr(self) -> str:
        return str(self.network)

    def hosts(self) -> list[str]:
        return [str(addr) for addr in self.network.hosts()]

    def broadcast(self) -> str:
        return str(self.network.broadcast_address)


def _usable(addr: ipaddress.IPv4Address) -> bool:
    if (
        addr.is_loopback
        or addr.is_multicast
        or addr.is_unspecified
        or addr.is_link_local
        or addr in _CGNAT
    ):
        return False
    return any(addr in net for net in _PRIVATE)


def assert_solar_host(ip: str) -> ipaddress.IPv4Address:
    """Pustí dál jen hostitele v soukromé síti, ne síťovou ani veřejnou adresu."""
    try:
        addr = ipaddress.ip_address(str(ip).strip())
    except ValueError as exc:
        raise OutsideSolarNetwork(f"{ip} není IP adresa") from exc
    if not isinstance(addr, ipaddress.IPv4Address) or not _usable(addr):
        raise OutsideSolarNetwork(f"{ip} není soukromá adresa solárního loggeru.")
    block = ipaddress.ip_network(f"{addr}/24", strict=False)
    if addr in (block.network_address, block.broadcast_address):
        raise OutsideSolarNetwork(f"{ip} není adresa zařízení")
    return addr


def configured_network(text: str) -> ipaddress.IPv4Network:
    """Modul z konfigurace. Největší povolený rozsah je /22, jen soukromé adresy."""
    try:
        net = ipaddress.ip_network(str(text).strip(), strict=False)
    except ValueError as exc:
        raise OutsideSolarNetwork(f"Síť {text} není platný rozsah") from exc
    if not isinstance(net, ipaddress.IPv4Network):
        raise OutsideSolarNetwork(f"Síť {text} není IPv4")
    if net.prefixlen < 22 or net.prefixlen > 30:
        raise OutsideSolarNetwork(f"Síť {text} se ignoruje. Jeden modul je /22 až /30.")
    if not any(net.network_address in block and net.broadcast_address in block for block in _PRIVATE):
        raise OutsideSolarNetwork(f"Síť {text} není soukromá.")
    return net


def _virtual(name: str) -> bool:
    folded = name.casefold()
    return any(part in folded for part in _SKIP_ADAPTER)


def _module(addr: ipaddress.IPv4Address, prefix: int) -> ipaddress.IPv4Network | None:
    if prefix < 16 or prefix > 30:
        return None
    net = ipaddress.ip_network(f"{addr}/{prefix}", strict=False)
    if net.prefixlen < 24:
        net = ipaddress.ip_network(f"{addr}/24", strict=False)
    if net.num_addresses > 1024:
        return None
    return net


def lans_from_adapters(
    adapters: list[tuple[str, str, int]],
    extra: list[str] | None = None,
) -> list[Lan]:
    """Známá solární síť plus jedna položka za každou místní síť."""
    found: dict[str, Lan] = {
        SOLAR_SUBNET: Lan(SOLAR_NETWORK, None, "solární síť"),
    }
    for name, ip, prefix in adapters:
        if _virtual(name):
            continue
        try:
            addr = ipaddress.ip_address(str(ip))
            prefix_len = int(prefix)
        except (TypeError, ValueError):
            continue
        if not isinstance(addr, ipaddress.IPv4Address) or not _usable(addr):
            continue
        net = _module(addr, prefix_len)
        if net is None:
            continue
        key = str(net)
        current = found.get(key)
        if current is None or current.source_ip is None:
            label = "solární síť" if net == SOLAR_NETWORK else name
            found[key] = Lan(net, str(addr), label)
    for text in extra or []:
        try:
            net = configured_network(text)
        except OutsideSolarNetwork:
            continue
        key = str(net)
        if key not in found:
            found[key] = Lan(net, None, key)
    rest = [lan for key, lan in sorted(found.items()) if key != SOLAR_SUBNET]
    return [found[SOLAR_SUBNET], *rest]


def list_adapters() -> list[tuple[str, str, int]]:
    if os.name == "nt":
        return _windows_adapters()
    return _posix_adapters()


def search_lans(extra: list[str] | None = None) -> list[Lan]:
    try:
        adapters = list_adapters()
    except OSError:
        adapters = []
    return lans_from_adapters(adapters, extra)


def _windows_adapters() -> list[tuple[str, str, int]]:
    import ctypes
    from ctypes import wintypes

    iphlpapi = ctypes.WinDLL("iphlpapi")

    class SOCKET_ADDRESS(ctypes.Structure):
        _fields_ = [("lpSockaddr", ctypes.c_void_p), ("iSockaddrLength", ctypes.c_int)]

    class UADDR(ctypes.Structure):
        pass

    UADDR._fields_ = [
        ("Length", wintypes.ULONG),
        ("Flags", wintypes.DWORD),
        ("Next", ctypes.POINTER(UADDR)),
        ("Address", SOCKET_ADDRESS),
        ("PrefixOrigin", ctypes.c_int),
        ("SuffixOrigin", ctypes.c_int),
        ("DadState", ctypes.c_int),
        ("ValidLifetime", wintypes.ULONG),
        ("PreferredLifetime", wintypes.ULONG),
        ("LeaseLifetime", wintypes.ULONG),
        ("OnLinkPrefixLength", ctypes.c_uint8),
    ]

    class ADAPTER(ctypes.Structure):
        pass

    ADAPTER._fields_ = [
        ("Length", wintypes.ULONG),
        ("IfIndex", wintypes.DWORD),
        ("Next", ctypes.POINTER(ADAPTER)),
        ("AdapterName", ctypes.c_char_p),
        ("FirstUnicastAddress", ctypes.POINTER(UADDR)),
        ("FirstAnycastAddress", ctypes.c_void_p),
        ("FirstMulticastAddress", ctypes.c_void_p),
        ("FirstDnsServerAddress", ctypes.c_void_p),
        ("DnsSuffix", ctypes.c_wchar_p),
        ("Description", ctypes.c_wchar_p),
        ("FriendlyName", ctypes.c_wchar_p),
    ]

    flags = 0x0002 | 0x0004 | 0x0008
    size = wintypes.ULONG(16 * 1024)
    for _ in range(3):
        buf = ctypes.create_string_buffer(size.value)
        err = iphlpapi.GetAdaptersAddresses(
            2,
            flags,
            None,
            ctypes.cast(buf, ctypes.POINTER(ADAPTER)),
            ctypes.byref(size),
        )
        if err == 0:
            break
        if err != 111:
            raise OSError(f"GetAdaptersAddresses vrátilo {err}")
    else:
        raise OSError("GetAdaptersAddresses se nevešlo do bufferu")

    rows: list[tuple[str, str, int]] = []
    adapter = ctypes.cast(buf, ctypes.POINTER(ADAPTER))
    while adapter:
        item = adapter.contents
        name = item.FriendlyName or ""
        unicast = item.FirstUnicastAddress
        while unicast:
            address = unicast.contents
            sock = address.Address
            if sock.lpSockaddr and sock.iSockaddrLength >= 8:
                raw = ctypes.string_at(sock.lpSockaddr, sock.iSockaddrLength)
                family = int.from_bytes(raw[:2], "little")
                if family == 2:
                    ip = ".".join(str(byte) for byte in raw[4:8])
                    rows.append((name, ip, int(address.OnLinkPrefixLength)))
            unicast = address.Next
        adapter = item.Next
    return rows


def _posix_adapters() -> list[tuple[str, str, int]]:
    import json
    import subprocess

    try:
        raw = subprocess.check_output(["ip", "-j", "addr"], text=True, timeout=5)
        parsed = json.loads(raw)
    except (OSError, ValueError, subprocess.SubprocessError):
        return []
    rows: list[tuple[str, str, int]] = []
    for iface in parsed:
        name = str(iface.get("ifname") or "")
        for info in iface.get("addr_info") or []:
            if info.get("family") == "inet":
                rows.append((name, str(info["local"]), int(info.get("prefixlen") or 24)))
    return rows
