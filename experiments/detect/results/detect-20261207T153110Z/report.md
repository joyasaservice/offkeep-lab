# detect: run `detect-20261207T153110Z`

- Isolation check before and after the run: `pass`
- Condition: N1. The firewall blocked the WAN, and each browser method had a new profile.

## `planted.zim`

- HTML pages: 19
- Items that do not open offline: 12. The source of this list is the planted cases.
- By class: {"missing": 2, "needs-internet": 10}
- By group: {"other": 9, "pdf": 3}
- Links that the click test clicked: 25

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

| Method | Found | Missed | False alarms | Answer | Seconds |
| --- | --- | --- | --- | --- | --- |
| validator | 0 | 3663 | 0 | `finds-none` | 0.2 |
| link-scan | 3638 | 25 | 1491 | `finds-some` | 0.1 |
| walk | 3663 | 0 | 0 | `finds-all` | 79.3 |
| click-test | 2527 | 1136 | 0 | `finds-some` | 2280.1 |
