# analytics: run `analytics-20261207T162154Z`

- Isolation check in each step: `pass`
- Condition: N1. Simulated days: 2026-12-04, 2026-12-05, 2026-12-06.
- Traffic: 2059 requests in 85 sessions from 16 devices.

## Accuracy

| Tool | Metric | Exact checks | Not exact (key: expected / reported) |
| --- | --- | --- | --- |
| offspot | home visits | 12 of 12 |  |
| offspot | minutes of activity | 12 of 12 |  |
| matomo-default | pages opened per ZIM | 9 of 9 |  |
| matomo-default | articles with a wrong page count | 3 of 3 |  |
| matomo-default | pages opened (all) | 0 of 3 | 2026-12-04: 130 / 145, 2026-12-05: 152 / 170, 2026-12-06: 102 / 126 |
| matomo-default | tracked by its own default rules | 3 of 3 |  |
| matomo-default | visits | 3 of 3 |  |
| matomo-default | unique visitors | 0 of 3 | 2026-12-04: 12 / 31, 2026-12-05: 13 / 31, 2026-12-06: 11 / 23 |
| matomo-default | searches | 0 of 3 | 2026-12-04: 5 / 0, 2026-12-05: 6 / 0, 2026-12-06: 8 / 0 |
| matomo-options | tracked by its documented options | 3 of 3 |  |
| matomo-options | redirects | 3 of 3 |  |
| matomo-options | HTTP errors (404) | 3 of 3 |  |
| matomo-options | stylesheets and scripts | 3 of 3 |  |
| matomo-options | visits | 3 of 3 |  |
| matomo-options | unique visitors | 0 of 3 | 2026-12-04: 12 / 31, 2026-12-05: 13 / 31, 2026-12-06: 11 / 23 |
| matomo-options | searches | 3 of 3 |  |
| matomo-batch | tracked by its documented options | 3 of 3 |  |
| matomo-batch | redirects | 3 of 3 |  |
| matomo-batch | HTTP errors (404) | 3 of 3 |  |
| matomo-batch | stylesheets and scripts | 3 of 3 |  |
| matomo-batch | visits | 3 of 3 |  |
| matomo-batch | unique visitors | 0 of 3 | 2026-12-04: 12 / 31, 2026-12-05: 13 / 31, 2026-12-06: 11 / 23 |
| matomo-batch | searches | 3 of 3 |  |

## Cost

| Measure | Offspot Metrics | Matomo, always on | Matomo, batch mode |
| --- | --- | --- | --- |
| Working memory at rest | 58 MiB | 68 MiB | 0 MiB |
| Working memory at peak | 101 MiB | 173 MiB, and the importer 39 MiB | 176 MiB, and the importer 39 MiB |
| CPU at rest, median, part of all VM CPUs | 0.0116 | 0.0001 | 0 |
| Data on disk | 86097 bytes | 40862135 bytes | The same |
| Software on disk | images 148454759 bytes | images 453288791 bytes, code 68033226 bytes | The same |
| Time | 109.7 s to the final report | import 6.88 s, archive 1.63 s | start 11.39 s, import 6.67 s, archive 2.71 s, stop 0.44 s |

## Findings

1. **Offspot Metrics is exact.** 24 of 24 checks agree with the expected values: home visits and minutes of activity, for each archive and each day.
2. **Matomo with the documented options is exact, with one exception.** 18 of 21 checks agree: tracked requests, redirects, HTTP errors, style sheets and scripts, visits and searches.
3. **The exception is unique visitors.** Matomo reports 31, 31 and 23 for the 3 days. The traffic has 12, 13 and 11 devices. Batch mode gives the same values.
4. **Matomo with default options does not count searches.** It reports 0 for each day. The option that sets the search parameter to `pattern` corrects this.
5. **Matomo with default options counts more pages than a reader opened.** It reports 145, 170 and 126 for 130, 152 and 102. It counts each `/suggest` answer of the search box as a page.
6. **Batch mode removes the cost at rest.** Matomo uses 68 MiB at rest when it stays on, and 0 MiB when it is stopped. One cycle is 21 seconds: start, import, archive and stop.
7. **Offspot Metrics uses less memory and less disk.** Its peak is 101 MiB, and the peak of Matomo is 173 MiB plus 39 MiB for the importer. Its data is 86 kB, and the data of Matomo is 41 MB.
8. **The firewall blocked each WAN attempt.** The isolation check passed in each step and after the run.

## Limits

- **The traffic is synthetic.** 16 simulated devices send 2059 requests. The accuracy result applies to this traffic and to these 3 archives.
- **Each request arrives in a few seconds, not in 3 days.** `traffic.py` sets the time of each log line to the planned time. The two tools read that copy, not a log that Caddy wrote during 3 days.
- **The run does not name the source of each blocked connection.** The counts for each step include the isolation probes and name lookups of the VM host. The run cannot assign a count to one tool.
- **The manifest has no server budget state.** The runner read it before a container started in the budget. The resource samples show that the containers ran in `labserver.slice`.
- **The cause of the unique visitor values is not measured.** The run shows the difference and does not explain it.
- **The Git revision is empty in the manifest.** The lab files had no commit at the time of the run.
