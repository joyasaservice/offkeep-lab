"""WAN isolation control and independent verification inside the lab VM.

Enforcement is nftables (lab/network/isolation.sh). Verification does not trust it: it
probes external IPv4, IPv6 and DNS, and the local applications, from the VM host, from inside
every running application container, and from a browser.
"""

from __future__ import annotations

import re
import subprocess
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from offkeep_lab.compose import ComposeProject

MARKER = Path("/etc/offkeep-lab-vm")

# Well-known anycast resolvers on 443: stable, and unrelated to the applications under test.
EXTERNAL_TCP = (
    ("ipv4", "1.1.1.1", 443),
    ("ipv4", "9.9.9.9", 443),
    ("ipv6", "2606:4700:4700::1111", 443),
)
EXTERNAL_NAME = "example.org"
DIRECT_DNS_SERVER = "1.1.1.1"
BROWSER_EXTERNAL_URL = "https://example.org/"


def require_lab_vm() -> None:
    if not MARKER.exists():
        raise RuntimeError(
            "Refusing: this is not the disposable offkeep-lab VM (no /etc/offkeep-lab-vm)"
        )


def set_mode(root: Path, mode: str) -> None:
    """observe (log WAN connections), isolate (log and drop) or off."""
    require_lab_vm()
    subprocess.run(
        ["sudo", str(root / "environments" / "lab" / "isolation.sh"), mode],
        check=True,
        capture_output=True,
        text=True,
    )


def _shell(prefix: list[str], script: str, timeout: float = 20) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            [*prefix, "bash", "-c", script], capture_output=True, text=True, timeout=timeout
        )
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(prefix, 124, "", "probe timed out")


def _tcp(prefix: list[str], host: str, port: int) -> dict[str, Any]:
    result = _shell(prefix, f"timeout 5 bash -c 'exec 3<>/dev/tcp/{host}/{port}'")
    return {
        "reachable": result.returncode == 0,
        "exit": result.returncode,
        "stderr": result.stderr.strip()[:200],
    }


def _resolve(prefix: list[str], name: str) -> dict[str, Any]:
    result = _shell(prefix, f"timeout 8 getent ahosts {name}")
    return {
        "reachable": result.returncode == 0,
        "exit": result.returncode,
        "addresses": sorted({line.split()[0] for line in result.stdout.splitlines() if line}),
    }


def _boundary(
    name: str, prefix: list[str], local: Iterable[tuple[str, int]], local_kind: str = "local-tcp"
) -> list[dict[str, Any]]:
    probes: list[dict[str, Any]] = []
    for family, host, port in EXTERNAL_TCP:
        probes.append(
            {"boundary": name, "kind": f"external-{family}-tcp", "target": f"{host}:{port}"}
            | _tcp(prefix, host, port)
        )
    probes.append(
        {"boundary": name, "kind": "external-dns", "target": EXTERNAL_NAME}
        | _resolve(prefix, EXTERNAL_NAME)
    )
    for host, port in local:
        probes.append(
            {"boundary": name, "kind": local_kind, "target": f"{host}:{port}"}
            | _tcp(prefix, host, port)
        )
    return probes


# For containers without bash (e.g. Alpine images), probes run from a sidecar that joins the
# container's network namespace (--network container:<name>): the same interfaces, routes and DNS
# settings, with Debian's bash, getent and timeout. Pinned, and pulled during connected preparation
# (lab/vm/guest-prepare.sh), so it is available offline.
PROBE_IMAGE = (
    "debian:13-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0"
)


def _has_bash(container: str) -> bool:
    result = subprocess.run(
        ["docker", "exec", container, "sh", "-c", "command -v bash && command -v timeout"],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.returncode == 0


def collect(
    projects: Iterable[ComposeProject], local: list[tuple[str, int]]
) -> list[dict[str, Any]]:
    """Probe from the VM host and from inside every running container of the projects."""
    probes = _boundary("vm-host", [], local)
    direct = subprocess.run(
        ["dig", "+time=3", "+tries=1", "+short", f"@{DIRECT_DNS_SERVER}", EXTERNAL_NAME],
        capture_output=True,
        text=True,
        check=False,
    )
    probes.append(
        {
            "boundary": "vm-host",
            "kind": "external-dns-direct",
            "target": f"{EXTERNAL_NAME}@{DIRECT_DNS_SERVER}",
            "reachable": direct.returncode == 0 and bool(direct.stdout.strip()),
            "exit": direct.returncode,
        }
    )
    for project in projects:
        for container in project.containers():
            name = str(container.get("Name"))
            if _has_bash(name):
                prefix = ["docker", "exec", name]
            else:
                prefix = [
                    "docker",
                    "run",
                    "--rm",
                    f"--network=container:{name}",
                    "--entrypoint=",
                    PROBE_IMAGE,
                ]
            # Containers need not resolve every lab name, so local probes there are informational.
            for probe in _boundary(f"container:{name}", prefix, local, "local-info"):
                probes.append(probe | {"via": "exec" if prefix[1] == "exec" else "sidecar"})
    return probes


def evaluate(probes: list[dict[str, Any]], mode: str) -> tuple[bool, list[str]]:
    """Check probes against the expected network state.

    isolate: every external probe must fail and every local probe must succeed.
    observe (connected): from the VM host and browser, external IPv4 and DNS must work. IPv6
    depends on the hypervisor's upstream and is recorded, not required. Local probes must succeed.
    """
    problems: list[str] = []
    probed_boundaries = {p["boundary"] for p in probes if p["kind"] != "unsupported"}
    if not any(b.startswith("container:") for b in probed_boundaries):
        problems.append("no container boundary was probed")
    for probe in probes:
        kind, reachable = probe["kind"], probe.get("reachable")
        label = f"{probe['boundary']} {kind} {probe['target']}"
        if kind in {"unsupported", "local-info"}:
            continue
        if kind.startswith("local") or kind == "browser-local":
            if not reachable:
                problems.append(f"local target unreachable: {label}")
        elif mode == "isolate":
            if reachable:
                problems.append(f"external target reachable while isolated: {label}")
        elif probe["boundary"] in {"vm-host", "browser"} and "ipv6" not in kind and not reachable:
            problems.append(f"external target unreachable while connected: {label}")
    return not problems, problems


_LOG_FIELD = re.compile(r"\b(SRC|DST|PROTO|DPT)=(\S+)")


def wan_attempts(since: str, until: str) -> dict[str, Any]:
    """New WAN connections the firewall logged: allowed when observing, dropped when isolated."""
    result = subprocess.run(
        [
            "sudo",
            "journalctl",
            "-k",
            "--no-pager",
            "-o",
            "short-iso",
            "--since",
            since,
            "--until",
            until,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    entries: list[dict[str, str]] = []
    for line in result.stdout.splitlines():
        if "offkeep-lab-wan-" not in line:
            continue
        fields = dict(_LOG_FIELD.findall(line))
        fields["path"] = "forward" if "offkeep-lab-wan-fwd" in line else "output"
        fields["time"] = line.split()[0]
        entries.append(fields)
    destinations = Counter(
        f"{e.get('DST')}:{e.get('DPT', '-')}/{e.get('PROTO', '?')} via {e['path']}" for e in entries
    )
    return {
        "count": len(entries),
        "destinations": dict(destinations.most_common()),
        "entries": entries,
    }


def network_state() -> dict[str, Any]:
    def text(*args: str) -> str:
        result = subprocess.run(args, capture_output=True, text=True, check=False)
        return result.stdout + result.stderr

    return {
        "isolation_mode": text("cat", "/run/offkeep-lab-isolation").strip() or "off",
        "nft_offkeep_lab": text("sudo", "nft", "list", "table", "inet", "offkeep_lab"),
        "ip_addr": text("ip", "-brief", "address"),
        "ip_route": text("ip", "route"),
        "ip6_route": text("ip", "-6", "route"),
        "resolv_conf": text("cat", "/etc/resolv.conf"),
        "docker_networks": text("docker", "network", "ls"),
    }
