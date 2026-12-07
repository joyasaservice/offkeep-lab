# detect: run `detect-20261207T194646Z`

- Isolation check before and after the run: `pass`
- Condition: N1. The firewall blocked the WAN, and each browser method had a new profile.

## `planted.zim`

- HTML pages: 19
- Items that do not open offline: 12. The source of this list is the planted cases.
- By class: {"missing": 2, "needs-internet": 10}
- By group: {"other": 9, "pdf": 3}
- Links that the click test clicked: 25
- Clicks that needed a second pass: 0
- Clicks with no result after 2 passes: 0

| Method | Found | Missed | False alarms | Answer | Seconds |
| --- | --- | --- | --- | --- | --- |
| validator | 6 | 6 | 0 | `finds-some` | 0.0 |
| link-scan | 8 | 4 | 0 | `finds-some` | 0.0 |
| walk | 11 | 1 | 0 | `finds-some` | 0.5 |
| click-test | 5 | 7 | 0 | `finds-some` | 5.3 |

| Case | Class | validator | link-scan | walk | click-test |
| --- | --- | --- | --- | --- | --- |
| `external-citation` | `needs-internet` | missed | found | found | found |
| `external-css-image` | `needs-internet` | missed | missed | found | missed |
| `external-iframe` | `needs-internet` | found | found | found | missed |
| `external-image` | `needs-internet` | found | found | found | missed |
| `external-link-no-scheme` | `needs-internet` | missed | missed | found | found |
| `external-media` | `needs-internet` | found | found | found | missed |
| `external-pdf` | `needs-internet` | missed | found | found | found |
| `external-script` | `needs-internet` | found | found | found | missed |
| `external-script-link` | `needs-internet` | missed | found | found | found |
| `external-stylesheet` | `needs-internet` | missed | found | found | missed |
| `missing-image` | `missing` | found | missed | found | missed |
| `missing-page` | `missing` | found | missed | missed | found |

## `cyborg.zim`

- HTML pages: 1466
- Items that do not open offline: 3663. The source of this list is the walk and the click test.
- By class: {"needs-internet": 3663}
- By group: {"other": 3578, "pdf": 85}
- Links that the click test clicked: 4440
- Clicks that needed a second pass: 193
- Clicks with no result after 2 passes: 0

| Method | Found | Missed | False alarms | Answer | Seconds |
| --- | --- | --- | --- | --- | --- |
| validator | 0 | 3663 | 0 | `finds-none` | 0.2 |
| link-scan | 3638 | 25 | 1491 | `finds-some` | 0.1 |
| walk | 3663 | 0 | 0 | `finds-all` | 78.5 |
| click-test | 3659 | 4 | 0 | `finds-some` | 2052.0 |

## Findings

1. **`zimcheck` does not report 6 of the 12 planted defects.** It does not report the 4 external links that a reader clicks, the external style sheet, or the image that a style sheet loads.
2. **`zimcheck` reports the files that a page loads, and the missing internal targets.** It finds the external image, script, embedded page and video, and the 2 missing internal targets.
3. **The walk finds 5 of the 6 defects that `zimcheck` does not report.** It finds 11 of the 12 planted defects. The click test finds the one that the walk misses, a link to a page that the archive does not hold. The two together find 12 of 12, with no false alarm.
4. **`zimcheck` reports `cyborg.zim` as valid, with no external dependency.** The walk finds 3663 links to external addresses in the same archive, on each of its 1466 pages. 85 of them go to PDF files.
5. **The click test now gives a result for each of the 4440 links of `cyborg.zim`.** Each batch of 64 clicks has a new browser context. 193 clicks needed the second pass, and no click is without a result.
6. **The click test confirms 3659 of the 3663 items, with no false alarm.** A second method, which clicks each link, agrees with the walk, which reads each link.
7. **The click test finds no internal link that does not open.** Each of the 936 internal link targets of `cyborg.zim` opens offline.
8. **1466 of the 3663 links are footer links.** mwoffliner adds one link to the original page on the source site to each page.
9. **The link scan finds 3638 of the 3663 links and gives 1491 false alarms.** 1466 false alarms are the `canonical` address in the head of each page, which is not a link. The 25 missed links have an address that the file and the browser write differently, for example `'` and `%27`.
10. **`kiwix-serve` sends a content security policy.** The browser refuses each external file because of it, with the internet on or off.

## Limits

- The click test misses 4 links, all to `http://www.the-scientist.com/`. The browser answers `307` itself, with no network, to change the address to `https`. The click test reads that answer as a page that opens.
- The reference list of `cyborg.zim` comes from the walk. The click test agrees with it, and no list from a person exists for that archive.
- A link to an external address is not always lost content. A credit link under an image that the archive holds counts as a defect by the rule, and the reader loses nothing.
- The run uses one official archive. The result does not apply to each ZIM archive.
- The cause of the clicks with no result in the earlier run is an explanation, not a measurement: connections that wait for a blocked address fill the limit of one browser context.
