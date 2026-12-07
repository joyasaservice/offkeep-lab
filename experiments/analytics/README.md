# analytics: can Matomo work as an offline analytics tool?

- Status: `run` in this lab. The last run is `analytics-20261207T162154Z`.

## Question

A hotspot serves ZIM archives with no internet. The publisher wants to know what people read.
Can the stock Matomo log import report that content use correctly, at a cost that a small device can pay?
Offspot Metrics, which Kiwix made for hotspots, is the reference. The question is not which tool wins.
The two tools report different things, and a hotspot can use one of them or the two together.

## What it shows

Two tables.

- **Accuracy.** Each metric that a tool reports, against the known traffic. The rule is an exact match.
- **Cost.** Memory at rest and at peak, disk for software and for data, and CPU at rest.

The answer is one of three words.

| Word | Rule |
| --- | --- |
| `works-unchanged` | Each metric that Matomo reports is exact, with only its documented options |
| `needs-small-normaliser` | A metric is exact only after a small change to the log before the import |
| `less-appropriate` | A metric stays wrong, or the cost is too high for the server budget |

It does not show the cost on a Raspberry Pi. The VM does not reproduce that hardware.
The traffic is synthetic, so it does not show how real readers behave.

## Inputs

| Input | Content |
| --- | --- |
| `fixtures/zim-corpus` | 3 small ZIM archives in English, French and Swahili, 1040 articles |
| Synthetic traffic | 3 simulated days of requests. The generator records the ground truth. |
| Offspot Metrics v0.3.1 | As shipped, one package for each ZIM |
| Matomo 5.14.3 with MariaDB 11.8.8 | Lean configuration: php-fpm, small database buffers, internet features off |
| Caddy 2.10.2 and kiwix-tools 3.8.2 | Caddy writes the JSON access log in front of `kiwix-serve` |

The manifest records the digest of each image and the SHA-256 of each corpus archive.

## Files

| File | Content |
| --- | --- |
| `traffic.py` | Sends the requests through Caddy, writes `ground-truth.json`, and copies the Caddy log onto the 3 simulated days |
| `expected.py` | The expected value of each metric, from the ground truth |
| `run.py` | The runner: the 5 steps, the comparison and the results |

## Simulated days

Offspot Metrics works in real time, so traffic that arrives in a few seconds goes into one minute of one hour.
For that reason each request has a sequence header. After the traffic, `traffic.py` copies the Caddy log and sets the time of each line to the planned time of its request, on 3 simulated days that end yesterday.
No other part of a line changes, and the two tools read the same copy.

## Procedure

1. Start the VM and copy the checkout: `lab/vm/start.sh`, then `lab/vm/sync.sh push`.
2. Prepare the VM while it is connected. These commands run in the VM, in the checkout:

   ```sh
   lab/vm/guest-prepare.sh kiwix caddy offspot matomo
   uv run --locked --script fixtures/zim-corpus/build_corpus.py
   ```

3. Run the experiment in the VM:

   ```sh
   uv run --locked python experiments/analytics/run.py
   ```

4. Copy the results to the Mac: `lab/vm/sync.sh pull`.

The runner does 5 steps, each with the WAN blocked:

| Step | What it does |
| --- | --- |
| T | Sends the traffic through Caddy and saves the ground truth |
| A | Gives the log to a new Offspot Metrics and reads its indicators |
| B | Imports the log into Matomo site 1 with default options, then archives |
| C | Imports the log into Matomo site 2 with the documented options, then archives |
| D | Batch mode: Matomo is stopped at rest. One cycle starts it, imports into site 3, archives and stops it. |

Then the runner compares each reported value with the expected value.

## Conditions

Each step runs in N1: the WAN is blocked and verified. The server budget is 4 CPU and 4 GiB.
The run is valid only if the isolation probes pass before and after each step.

## Results

Each run writes one folder: `results/<run-id>/`. The run ID is `analytics-<UTC time>`.

| File | Content |
| --- | --- |
| `manifest.json` | Git revision, versions, image digests, corpus checksums, isolation probes |
| `ground-truth.json` | The traffic that the generator sent |
| `summary.json` | The accuracy table and the cost table |
| `accuracy.json` | One row for each check: tool, metric, key, expected value, reported value |
| `report.md` | The findings, the answer and the limits |
| `matomo-import-*.txt` | The output of each Matomo import |

Raw logs and resource samples go into `runs/`. Git ignores that folder.
