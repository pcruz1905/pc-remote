"""Which address to listen on, and which Host and Origin values belong to the app."""

import ipaddress
import os
import socket
from dataclasses import dataclass

DEFAULT_PORT = 8765
PROBE_ADDRESS = ("192.0.2.1", 9)


class NoLanAddress(Exception):
    """No private IPv4 address on the default route."""


@dataclass(frozen=True)
class Endpoint:
    ip: str
    port: int

    @property
    def hosts(self) -> frozenset[str]:
        return frozenset({f"{self.ip}:{self.port}", f"{socket.gethostname()}.local:{self.port}"})

    @property
    def origins(self) -> frozenset[str]:
        return frozenset(f"http://{host}" for host in self.hosts)

    @property
    def url(self) -> str:
        return f"http://{self.ip}:{self.port}/"


def probe_address() -> tuple[str, int]:
    """The router, from the main routing table, which a VPN's policy routes leave alone."""
    with open("/proc/net/route") as routes:
        for line in list(routes)[1:]:
            fields = line.split()
            if fields[1] == "00000000" and fields[2] != "00000000":
                gateway = socket.inet_ntoa(bytes.fromhex(fields[2])[::-1])
                return (gateway, PROBE_ADDRESS[1])
    return PROBE_ADDRESS


def lan_ip() -> str:
    """The source address the kernel picks to reach the router. Nothing is sent."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.connect(probe_address())
        ip = probe.getsockname()[0]
    address = ipaddress.ip_address(ip)
    if not address.is_private or address.is_loopback or address.is_link_local:
        raise NoLanAddress(ip)
    return ip


def endpoint() -> Endpoint:
    return Endpoint(lan_ip(), int(os.environ.get("PCR_PORT", DEFAULT_PORT)))
