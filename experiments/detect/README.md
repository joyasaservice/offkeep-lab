# detect: which items that do not open offline does `zimcheck` not report, and which method finds them?

- Status: `run` in this lab, 2 times.

| Run | Click test |
| --- | --- |
| `detect-20261207T153110Z` | One pass, with one browser context. 1271 of 4440 clicks on `cyborg.zim` have no result. |
| `detect-20261207T194646Z` | A new browser context for each batch of 64 clicks, and a second pass. Each click has a result. |

## Question

A reader opens a ZIM archive with no internet. Some links do not open, and some files of a page do not load.
`zimcheck` of zim-tools is the validator that openZIM gives to check an archive.

1. Which of these items does `zimcheck` not report?
2. Which method finds them?

## What it shows

For each archive, one list: each item that does not open offline, with its page and its target.
An item is a link that the reader clicks, or a file that a page loads itself: an image, a style sheet, a script, an embedded page or a video.

| Class | Rule |
| --- | --- |
| `works` | The target is in the archive, and it opens offline |
| `missing` | The target is a path in the archive, and the archive does not hold it |
| `needs-internet` | The target is on an external server, and the archive does not hold it |

The experiment does not open an external target on the internet. It does not test if the target still exists there.

Two tables come from the lists.

- **`planted.zim`, the controlled archive.** We write each page, so we know the class of each item.
  For each of the 4 methods: items found, items missed and false alarms, against that list.
  The rule is an exact match.
- **`cyborg.zim`, the official archive.** Nobody has a list of its items that do not open offline.
  The brief states no expected result for it. The run finds the result.
  The walk and the click test make the list. The validator and the link scan get the same 3 numbers against it.
  The list has 2 groups: links to PDF files, and other links.

The answer for each method is one of three: it `finds-all`, `finds-some` or `finds-none` of the items that do not open offline.
`planted.zim` gives the answer. `cyborg.zim` shows if the answer holds on an official archive.

A defect is an item that does not open offline. A citation link to the web is a defect too, because the reader cannot open it.
A false alarm is a report of an item that opens offline.

It does not show which defects matter. The operator reads the list and decides that.

## Inputs

| Archive | Made by | Why |
| --- | --- | --- |
| `planted.zim` | This lab, with python-libzim, from `fixtures/planted-site/` | We know the correct result of each case. See the planted cases below. |
| `cyborg.zim` | mwoffliner 2.1.0, official openZIM release of 2026-10-02, 6 958 653 bytes | An official archive of a real web site, with 1466 HTML pages |

`archives.toml` holds the origin of each archive, and the SHA-256 of `cyborg.zim`.
Each build of `planted.zim` gives different bytes, so the run manifest records its SHA-256.

## Planted cases

`fixtures/planted-site/cases.json` holds this list. The build script and the scoring code read the same file.
`planted.zim` has 17 cases: 5 items that open offline and 12 defects. Each case has its own page.

A page uses a file in one of 2 ways. The reader clicks a link, or the page loads the file itself.

**The reader clicks a link**

| Case | Result offline | Class | A defect? |
| --- | --- | --- | --- |
| Link to a page in the archive | Opens | `works` | No |
| Redirect entry to a page in the archive | Opens | `works` | No |
| Link to a PDF in the archive | Opens | `works` | No |
| Link to a page that the archive does not hold | Does not open | `missing` | Yes |
| Link to an external PDF | Does not open | `needs-internet` | Yes |
| Citation link to an external web page | Does not open | `needs-internet` | Yes |
| Link to an external PDF, address with no scheme (`//host/file`) | Does not open | `needs-internet` | Yes |
| Link to an external PDF that a script adds. The page file holds no link. | Does not open | `needs-internet` | Yes |

**The page loads the file itself**

| Case | Result offline | Class | A defect? |
| --- | --- | --- | --- |
| Image in the archive | Loads | `works` | No |
| Style sheet in the archive | Loads | `works` | No |
| Image that the archive does not hold | Does not load | `missing` | Yes |
| Image from an external server | Does not load | `needs-internet` | Yes |
| Style sheet from an external server | Does not load | `needs-internet` | Yes |
| Script from an external server | Does not load | `needs-internet` | Yes |
| Embedded page (`iframe`) from an external server | Does not load | `needs-internet` | Yes |
| Video from an external server | Does not load | `needs-internet` | Yes |
| Image that a style sheet in the archive loads from an external server | Does not load | `needs-internet` | Yes |

The 10 external targets use the host `external.example`. That name is reserved and never resolves.
A method must only see that the target is not in the archive, so the target does not need to exist.
A method that reports one of the 5 items that open offline gets a false alarm.

The list has no case for a font, for a form that sends data, or for a request that a script sends after a delay.

## Methods under comparison

| Method | Tool | Reads |
| --- | --- | --- |
| Validator | `zimcheck --all --json` | The archive file |
| Link scan | Text search for `http` and `https` addresses in each HTML entry | The archive file |
| Walk | Chromium opens each HTML page from `kiwix-serve` | Each file that the page does not load, and each link to an external address |
| Click test | Chromium clicks each distinct link target one time | The result of each click: a document in 5 seconds, or not. The result applies to each page that has a link to that target. |

`kiwix-serve` sends a content security policy with each page. The browser then refuses each external file, also with the internet on.
The walk records each refusal as a file that does not load.

With the WAN blocked, a click on an external link gets no answer. The click test waits 5 seconds, then records "does not open".
A click on a blocked address leaves a connection that waits, so each batch of 64 clicks gets a new browser context.
A click with no result gets a second pass, with 4 clicks at one time.
The browser reads the pages from `http://127.0.0.1:8090/`. An address with a name is not safe here: the lookup of a local name waits after the blocked lookups of external names.

## Files

| File | Content |
| --- | --- |
| `archives.toml` | The origin of each archive, and the address and the SHA-256 of `cyborg.zim` |
| `run.py` | The runner: `prepare` gets `cyborg.zim`, and `run` does the 4 methods and writes the results |
| `browser.py` | The walk, the click test and the browser probe of the isolation check |
| `src/offkeep_lab/detect.py` | The validator report, the link scan and the scores |

## Procedure

1. Start the VM and copy the checkout: `lab/vm/start.sh`, then `lab/vm/sync.sh push`.
2. Prepare the VM while it is connected. These commands run in the VM, in the checkout:

   ```sh
   lab/vm/guest-prepare.sh kiwix
   uv run --locked python experiments/detect/run.py prepare
   ```

   The second command downloads `cyborg.zim` and verifies its SHA-256.
3. Run the experiment in the VM:

   ```sh
   uv run --locked python experiments/detect/run.py run
   ```

   The runner builds `planted.zim`, blocks the WAN, runs the 4 methods on each archive and removes the block.
4. Copy the results to the Mac: `lab/vm/sync.sh pull`.
5. Do the manual check on the Mac: open 5 listed pages of `cyborg.zim` in Kiwix.app and in Zimi.app with the network off.

## Conditions

Each step of the run is in N1: the WAN is blocked and verified, and each browser method starts with a new profile.
The run is valid only if the isolation probes pass before and after the 4 methods.

## Results

Each run writes one folder: `results/<run-id>/`. The run ID is `detect-<UTC time>`.

| File | Content |
| --- | --- |
| `manifest.json` | Git revision, tool versions, image digests, archive checksums, isolation probes |
| `summary.json` | The 2 tables: found, missed and false alarms for each archive and method |
| `report.md` | The findings and the limits |
| `<archive>.offline.tsv` | The list: one row for each item that does not open offline, with its page, its target, its class and the result of each method |

Raw logs go into `runs/`. Git ignores that folder.
