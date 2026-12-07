"""Checks of the resource sample summary with hand-written inputs. No lab."""

from pathlib import Path

import pytest

from offkeep_lab import resources
from offkeep_lab.resources import nearest_rank
from offkeep_lab.resources import summarise as summarise_resources


def test_nearest_rank_quantile_does_not_interpolate() -> None:
    values = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0]
    assert nearest_rank(values, 0.5) == 0.5
    assert nearest_rank(values, 0.95) == 1.0
    assert nearest_rank([0.7], 0.95) == 0.7


def test_resource_summary_uses_vm_capacity_and_skips_restarts(tmp_path: Path) -> None:
    samples = tmp_path / "resources.csv"
    samples.write_text(
        "time,scope,cpu_usec,memory_bytes\n"
        # VM: 2 s of CPU time per 1 s of wall time on 4 CPUs = 50% of capacity.
        "0.0,vm,0,100\n"
        "1.0,vm,2000000,300\n"
        "2.0,vm,4000000,200\n"
        # Container restarted between t=1 and t=2: its counter goes backwards.
        "0.0,web,0,10\n"
        "1.0,web,1000000,20\n"
        "2.0,web,500000,30\n",
        encoding="utf-8",
    )
    summary = summarise_resources(samples, cpus=4)
    vm, web = summary["scopes"]["vm"], summary["scopes"]["web"]
    assert (vm["samples"], vm["cpu_intervals"], vm["cpu_median"]) == (3, 2, 0.5)
    assert (vm["memory_median_bytes"], vm["memory_max_bytes"]) == (200, 300)
    assert (web["cpu_intervals"], web["cpu_median"]) == (1, 0.25)
    assert summary["quantile_method"] == "nearest-rank"


def test_slice_state_reads_budget_peak_and_oom_events(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(resources, "CGROUP_FS", tmp_path)
    assert resources.slice_state() is None
    budget = tmp_path / resources.SERVER_SLICE
    budget.mkdir()
    (budget / "memory.max").write_text("4294967296\n")
    (budget / "cpu.max").write_text("400000 100000\n")
    (budget / "memory.peak").write_text("1073741824\n")
    (budget / "memory.events").write_text("low 0\nhigh 0\nmax 2\noom 1\noom_kill 1\n")
    state = resources.slice_state()
    assert state is not None
    assert state["memory_peak_bytes"] == 1 << 30
    assert state["memory_events"]["oom_kill"] == 1
    assert state["cpu_max"] == "400000 100000"
    container = tmp_path / resources.SERVER_SLICE / "docker-abc.scope"
    container.mkdir()
    assert resources.container_cgroup("abc") == container
    assert resources.container_cgroup("missing") is None
