# analytics: can Matomo work as an offline analytics tool?

- Status: `not-run` in this lab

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
| `fixtures/zim-corpus` | 3 small ZIM archives in English, French and Swahili, about 1000 articles |
| Synthetic traffic | 3 simulated days of requests. The generator records the ground truth. |
| Offspot Metrics v0.3.1 | As shipped, one package for each ZIM |
| Matomo 5.14.3 with MariaDB 11.8.8 | Lean configuration: php-fpm, small database buffers, internet features off |
| Caddy 2.10.2 and kiwix-tools 3.8.2 | Caddy writes the JSON access log in front of `kiwix-serve` |

The manifest pins each image by digest.

## Procedure

1. Send the traffic through Caddy and save the ground truth.
2. Give the log to Offspot Metrics and read its indicators.
3. Import the log into Matomo with default options, then with the documented options.
4. Run Matomo in batch mode: start, import, archive, stop.
5. Compare each reported value with the ground truth and sample the resources.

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
| `report.md` | The findings, the answer and the limits |
| `matomo-import-*.txt` | The output of each Matomo import |

Raw logs and resource samples go into `runs/`. Git ignores that folder.
