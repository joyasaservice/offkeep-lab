# offkeep-lab

Experiments on offline ZIM archives. Each experiment answers one question and writes its evidence into its own `results/` folder.

## Experiments

| Experiment | Question | Status |
| --- | --- | --- |
| [detect](experiments/detect/README.md) | Which items that do not open offline does `zimcheck` not report, and which method finds them? | `run` |
| [analytics](experiments/analytics/README.md) | Can Matomo work as an offline analytics tool? | `not-run` |
| [updates](experiments/updates/README.md) | Can a device update a ZIM with a small download? | `not-run` |

## Layout

| Path | Content |
| --- | --- |
| `experiments/<name>/README.md` | The brief: question, what it shows, inputs, procedure, conditions, results |
| `experiments/<name>/results/<run-id>/` | Curated evidence of one run, in Git |
| `experiments/<name>/runs/` | Raw output, not in Git |
| `experiments/_template/` | The brief for a new experiment |
| `src/offkeep_lab/` | Shared code: isolation probes, Compose wrapper, evidence records, planted cases |
| `lab/vm/` | The disposable Debian VM that runs each experiment |
| `lab/network/` | The nftables rules that block the WAN in the VM |
| `lab/apps/` | One Compose recipe for each application |
| `fixtures/` | Inputs that this lab builds |
| `tests/` | Unit tests. They need no VM, no browser and no network. |
| [METHOD.md](METHOD.md) | The rules for each run |

## Development

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then run these commands in this folder:

```sh
uv sync --locked
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked pyright
uv run --locked pytest
```

The CI job runs the same checks through `pre-commit`.

## Run an experiment

Experiments run only in the lab VM. See [lab/README.md](lab/README.md) for the VM commands.
The firewall of the developer host does not change.
