# Method

These rules apply to the 3 experiments of this lab: `detect`, `analytics` and `updates`.

## Before a run

1. Write the brief first. Use `experiments/_template/README.md`.
2. State the question and what the result shows. State also what the result does not show.
3. Fix the answer words and the rule for each word before the run.
4. Do not write an expected result as a conclusion. The run finds the result.

## Environment

- Each experiment runs in the disposable VM in `lab/vm/`.
- Application containers, the browser and the firewall rules stay in the VM.
- The firewall of the developer host does not change.
- Pin each tool by version. Pin each container image by digest. Record a SHA-256 for each input file.

One step runs on the Mac, because its tools are Mac applications: the manual check of `detect` with Kiwix.app and Zimi.app.

## Network conditions

| Condition | Definition | Command in the VM |
| --- | --- | --- |
| N0 | Connected. The firewall logs each new WAN connection. | `lab/network/isolation.sh observe` |
| N1 | Isolated. The firewall blocks the WAN, and the probes verify the block. | `lab/network/isolation.sh isolate` |

| Experiment | N0 | N1 |
| --- | --- | --- |
| `detect` | None | All steps |
| `analytics` | None | All steps |
| `updates` | The publisher step | The install |

Rules for N1:

- The nftables rules in `lab/network/` block the WAN. They cover IPv4, IPv6 and DNS, for the VM and for each container.
- Request interception in the browser is not sufficient as a block.
- The probes in `offkeep_lab.isolation` verify the block before and after each N1 run.
- An N1 run is valid only if the probes pass. If they fail, its outcome is `not-run`.
- A step that uses a browser starts each N1 run with a new browser profile. The browser cache is then empty, so it cannot supply a file that the archive does not hold.

## Outcome words

Each brief defines its own answer words. These 3 words apply to a single check in each experiment.

| Word | Meaning |
| --- | --- |
| `pass` | The check ran and met its rule |
| `fail` | The check ran and did not meet its rule |
| `not-run` | The check did not run. This is never a `pass`. |

A `fail` is a useful result. Record it and keep it.

## Evidence

Each run writes one folder: `experiments/<name>/results/<run-id>/`. The run ID is `<name>-<UTC time>`.

| File | Content |
| --- | --- |
| `manifest.json` | Git revision and changes, machine, tool versions, image digests, input checksums |
| `summary.json` | The measured values, in the tables that the brief names |
| `report.md` | The findings and the limits |

- Raw logs, archives and samples go into `experiments/<name>/runs/`. Git ignores that folder.
- Do not change the folder of an earlier run. A new run gets a new folder.
- Do not put passwords, keys or session tokens into a result.
- Do not present a generated value as a measurement.

## Measurements

These rules apply to `analytics` and `updates`, which measure cost.

- Give memory and storage in bytes. A report can show MiB or MB with the unit.
- Give time in seconds.
- Keep the raw samples. For a summary, give the sample count and the method.
- A value from the VM does not show the performance of real hardware.
