# updates: can a device update a ZIM with a small download?

- Status: `run` in this lab. The last run is `updates-20261207T165322Z`.

## Question

A device holds an old release of a ZIM archive. A new release exists.
How many bytes does the device download, and how much memory, storage and time does it use, to get the new release?
The result must be correct, and the old release must stay readable if the update fails.

## What it shows

One table: update method by cost.

| Method | Role |
| --- | --- |
| Full download | The baseline |
| Whole-file binary patch | The best method that needs no new code |
| Grouped update | The candidate. The publisher sends only the changed payload groups and the record changes. |

The table shows the saving of the grouped update against the two other methods, at a fixed memory ceiling.
The run also shows the smallest memory ceiling at which the update completes.

It does not show a general memory limit for devices. The run uses one release chain and one group size.
It does not select a method for deployment. The yardsticks for that decision are not set.

## Inputs

| Input | Content |
| --- | --- |
| Small fixture | 3 controlled versions of a small ZIM. The runner builds them. |
| Chemistry chain | Published Wikipedia Chemistry `nopic` releases of July and October 2026, then a controlled follow-up release |
| zim-tools 3.8.0 and kiwix-tools 3.8.2 | The validator and the stock reader |

`archives.toml` holds the URL and the SHA-256 of each published release.
The follow-up release is the October release with one changed article and one changed description.

## Files

| File | Content |
| --- | --- |
| `run.py` | The runner: `prepare` and `run` |
| `baseline.py` | Measures the full download and the whole-file patch with `xdelta3` and `zstd` |
| `update_package.py` | The publisher and the installer. The installer can start again after a stop. |
| `update_groups.py` | The grouped package format: payload groups of a fixed size, and the record changes |
| `updater_core.py`, `zimlayout.py` | They read a ZIM, give its canonical identity and build a ZIM with libzim |
| `update_fixture.py` | Builds the small fixture and the follow-up release |
| `update_recovery_probe.py` | Stops an install of the small fixture at each state change, then checks the recovery |
| `update_measure.py`, `measure.sh` | Install one package under a cgroup memory ceiling, in a network namespace with only loopback |
| `updater_reader_check.py` | The checks through the stock reader: articles, links, redirects, titles and searches |

## Procedure

1. Start the VM and copy the checkout: `lab/vm/start.sh`, then `lab/vm/sync.sh push`.
2. Prepare the VM while it is connected. These commands run in the VM, in the checkout:

   ```sh
   lab/vm/guest-prepare.sh kiwix
   uv run --locked python experiments/updates/run.py prepare
   ```

3. Run the experiment in the VM. It takes about 45 minutes.

   ```sh
   uv run --locked python experiments/updates/run.py run
   ```

4. Copy the results to the Mac: `lab/vm/sync.sh pull`.

The runner does these steps:

| Step | Condition | What it does |
| --- | --- | --- |
| 1 | N0 | Builds the small fixture and the follow-up release |
| 2 | N0 | Publishes one grouped package for each step of the chain, with groups of 8 000 000 bytes |
| 3 | N1 | Small fixture: 2 updates in sequence, then one stopped install at each state change |
| 4 | N1 | Measures the full download and the whole-file patch for July to October |
| 5 | N1 | For each ceiling of 950, 800, 650 and 500 MB: a new collection with July, then the 2 packages |
| 6 | N1 | Checks each installed archive |

If an install fails, the runner checks that the old release is still the current one.

## Checks on each installed archive

All 4 must pass. If one fails, the install has the outcome `fail`.

- The canonical identity is equal to the published release.
- `zimcheck` passes structure and checksum.
- The stock reader opens articles, follows links and redirects, and lists titles.
- The saved search queries give the same results in the same order as the reference.

## Conditions

The publisher step runs in N0. The install runs in N1, from a package on local disk.
The memory value is the cgroup measurement, not the RSS sample.

## Results

Each run writes one folder: `results/<run-id>/`. The run ID is `updates-<UTC time>`.

| File | Content |
| --- | --- |
| `manifest.json` | Git revision, tool versions, release checksums, group size, isolation probes |
| `summary.json` | The table: method by cost, and the result of each memory ceiling |
| `report.md` | The findings and the limits |
| `checks.json` | The result of the 4 checks for each install |
| `inputs.sha256` | The checksums of the releases before and after the run |

Packages, installed archives and raw logs go into `runs/`. Git ignores that folder.
