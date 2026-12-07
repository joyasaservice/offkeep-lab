# updates: can a device update a ZIM with a small download?

- Status: `not-run` in this lab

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
| Small fixture | Two controlled versions of a small English ZIM, plus a rebuild with no source change |
| Chemistry chain | Published Wikipedia Chemistry `nopic` releases, which include July and October 2026 |
| zim-tools 3.8.0 and kiwix-tools 3.8.2 | The validator and the stock reader |

`archives.toml` holds the URL and the SHA-256 of each release.

## Procedure

1. Run the small fixture: publish, install, then check the result. This takes about 1 hour and finds setup errors early.
2. Measure the two other methods on the Chemistry chain: full download and whole-file patch.
3. Publish the grouped update packages for each step of the chain.
4. Install each package under a cgroup memory ceiling with swap disabled. Use 950, 800, 650 and 500 MB.
5. Check each installed archive, then stop one install at each state change and check the recovery.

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
