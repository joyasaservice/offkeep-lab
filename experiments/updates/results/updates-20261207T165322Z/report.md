# updates: run `updates-20261207T165322Z`

- Firewall check before and after the device part: `pass`
- Conditions: the publisher part in N0, the device part in N1.
  Each install ran in a network namespace with only the loopback interface.
- Group size: 8000000 bytes. MB is 1 000 000 bytes.
- Small fixture, 2 updates and 9 recovery cases: `pass`

## Download for July to October

| Method | Bytes to download | Part of the full download | Result |
| --- | --- | --- | --- |
| Full download | 137906491 | 100.0% | pass |
| Whole-file patch, xdelta3 | 115380806 | 83.7% | pass |
| Whole-file patch, zstd | 116555671 | 84.5% | pass |
| Grouped update | 21312720 | 15.5% | pass |

## Grouped update at each memory ceiling

| Ceiling | Step | Outcome | Seconds | Cgroup peak | Extra storage at peak | 4 checks |
| --- | --- | --- | --- | --- | --- | --- |
| 950.0 MB | July to October | `pass` | 373.86 | 939.0 MB | 247.6 MB | 4 of 4 |
| 950.0 MB | October to the follow-up | `pass` | 332.78 | 848.4 MB | 247.6 MB | 4 of 4 |
| 800.0 MB | July to October | `pass` | 371.76 | 800.0 MB | 248.0 MB | 4 of 4 |
| 800.0 MB | October to the follow-up | `pass` | 323.65 | 800.0 MB | 247.6 MB | 4 of 4 |
| 650.0 MB | July to October | `fail` (oom-kill) |  |  |  | old release kept: yes |
| 500.0 MB | July to October | `fail` (oom-kill) |  |  |  | old release kept: yes |

Smallest ceiling at which the full chain passed: 800.0 MB.

## Findings

1. **The grouped update makes the download 84.5 % smaller.** The device downloads 21.3 MB and not the full release of 137.9 MB.
2. **The whole-file patch makes the download only 16 % smaller.** The device downloads 115.4 MB with `xdelta3` and 116.6 MB with `zstd`.
3. **The grouped update needs much more memory and time than the patch.** It passes at 800 MB and needs about 370 seconds. `xdelta3` applies its patch in 1.7 seconds with 110 MB.
4. **The full chain passes at 950 MB and at 800 MB.** Each of the 4 installs passes the 4 checks.
5. **The install fails at 650 MB and at 500 MB.** The kernel stops it for memory. The July release stays the current one, and its file is not changed.
6. **At 800 MB the install is at the ceiling.** The kernel reports 559 and 263 `max` events and no stop.
7. **A small change gives a small package.** The follow-up package is 1378 bytes. Its install needs the same time and storage as the first one, about 325 seconds and 248 MB.
8. **The small fixture passes.** 2 updates in sequence pass, and each of the 9 stopped installs keeps a readable release and completes on the second try.

## Limits

- The run uses one release chain and one group size of 8 MB. It does not give a general memory limit for a device.
- The follow-up release is controlled: the October release with 2 small changes. It is not a published release.
- The ceiling is the limit of the install process only. A ceiling of 800 MB is not a device with 800 MB.
- The smallest passing ceiling is between 650 and 800 MB. The run does not test a value between them.
- The publisher work is outside the ceiling. It runs on the publisher machine, not on the device.
- Each ceiling and each step has one install. The run does not measure the variation between runs.
- The VM ran other services during the run, and the file cache was warm. The times are not the times of a small device.
- A failed install has no time and no peak. The kernel stops the measure process also.
- The search check uses 5 saved queries. It does not show that each possible search gives the same results.
