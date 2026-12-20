from pathlib import Path

import pytest

from solar_diag.config import load_config
from solar_diag.discover import parse_discovery
from solar_diag.network import (
    SOLAR_SUBNET,
    OutsideSolarNetwork,
    assert_solar_host,
    lans_from_adapters,
)
from solar_diag.protocol import SolarmanClient


def test_search_is_one_module_per_real_lan():
    lans = lans_from_adapters(
        [
            ("Ethernet 2", "192.168.100.147", 24),
            ("Wi-Fi", "192.168.100.155", 24),
            ("VMware Network Adapter VMnet8", "192.168.174.1", 24),
            ("Tailscale", "100.68.230.120", 32),
            ("Loopback Pseudo-Interface 1", "127.0.0.1", 8),
            ("Ethernet 3", "169.254.238.251", 16),
        ],
        ["192.168.88.0/24"],
    )
    cidrs = [lan.cidr for lan in lans]
    assert cidrs[0] == SOLAR_SUBNET
    assert cidrs.count("192.168.100.0/24") == 1
    assert "192.168.88.0/24" in cidrs
    assert "192.168.174.0/24" not in cidrs
    local = next(lan for lan in lans if lan.cidr == "192.168.100.0/24")
    assert local.source_ip == "192.168.100.147"


def test_rejects_public_and_keeps_private_hosts():
    with pytest.raises(OutsideSolarNetwork):
        assert_solar_host("8.8.8.8")
    with pytest.raises(OutsideSolarNetwork):
        assert_solar_host("169.254.1.10")
    with pytest.raises(OutsideSolarNetwork):
        assert_solar_host("192.168.100.255")
    with pytest.raises(OutsideSolarNetwork):
        assert_solar_host("192.168.100.0")
    assert str(assert_solar_host("192.168.99.40")) == "192.168.99.40"
    assert str(assert_solar_host("192.168.100.20")) == "192.168.100.20"


def test_client_refuses_foreign_ip_before_connecting():
    with pytest.raises(OutsideSolarNetwork):
        SolarmanClient("8.8.8.8", 1)


def test_discovery_drops_public_replies():
    assert parse_discovery(b"8.8.8.8,AABBCCDDEEFF,123456") is None
    assert parse_discovery(b"169.254.1.5,AABBCCDDEEFF,123456") is None
    found = parse_discovery(b"192.168.100.20,AABBCCDDEEFF,3912345678")
    assert found == {"ip": "192.168.100.20", "mac": "AABBCCDDEEFF", "serial": 3912345678}


def test_config_adds_private_modules_and_skips_the_internet(tmp_path: Path):
    path = tmp_path / "config.yaml"
    path.write_text(
        "subnet: 10.0.0.0/8\n"
        "networks:\n"
        "  - 192.168.88.0/24\n"
        "  - 1.1.1.0/24\n"
        "devices:\n"
        "  - ip: 8.8.8.8\n"
        "    serial: 1\n"
        "  - ip: 192.168.100.40\n"
        "    serial: 99\n"
        "    name: Dum\n",
        encoding="utf-8",
    )
    devices, errors, networks = load_config(path)
    assert devices == [{"ip": "192.168.100.40", "serial": 99, "name": "Dum"}]
    assert networks == ["192.168.88.0/24"]
    assert any("10.0.0.0/8" in error for error in errors)
    assert any("8.8.8.8" in error for error in errors)
    assert any("1.1.1.0/24" in error for error in errors)
