"""Checks of the rule that decides if the isolation is verified. No lab, browser or network."""

from offkeep_lab.isolation import evaluate


def _probe(boundary: str, kind: str, reachable: bool) -> dict[str, object]:
    return {"boundary": boundary, "kind": kind, "target": "t", "reachable": reachable}


def _probes(external: bool, local: bool = True) -> list[dict[str, object]]:
    return [
        _probe("vm-host", "external-ipv4-tcp", external),
        _probe("vm-host", "external-ipv6-tcp", False),
        _probe("vm-host", "external-dns", external),
        _probe("vm-host", "local-tcp", local),
        _probe("container:web", "external-ipv4-tcp", external),
        _probe("container:web", "local-tcp", local),
        _probe("browser", "browser-external", external),
        _probe("browser", "browser-local", local),
    ]


def test_isolation_requires_every_external_probe_to_fail() -> None:
    assert evaluate(_probes(external=False), "isolate") == (True, [])
    leaky = _probes(external=False)
    leaky[4]["reachable"] = True
    verified, problems = evaluate(leaky, "isolate")
    assert not verified
    assert problems == [
        "external target reachable while isolated: container:web external-ipv4-tcp t"
    ]


def test_isolation_requires_local_reachability() -> None:
    verified, problems = evaluate(_probes(external=False, local=False), "isolate")
    assert not verified
    assert len(problems) == 3


def test_connected_baseline_needs_working_wan_but_not_ipv6() -> None:
    assert evaluate(_probes(external=True), "observe") == (True, [])
    verified, _ = evaluate(_probes(external=False), "observe")
    assert not verified


def test_isolation_without_container_probes_is_not_verified() -> None:
    probes = [p for p in _probes(external=False) if p["boundary"] != "container:web"]
    verified, problems = evaluate(probes, "isolate")
    assert not verified
    assert "no container boundary was probed" in problems
