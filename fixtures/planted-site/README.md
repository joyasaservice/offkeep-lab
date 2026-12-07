# Planted site

A small site with known offline failures. The `detect` experiment uses it as the controlled archive.

| File | Content |
| --- | --- |
| `cases.json` | The 17 planted cases: 5 items that open offline and 12 defects |
| `build.py` | Builds `planted.zim` |

## Build

```sh
uv run --locked python fixtures/planted-site/build.py --out experiments/detect/runs/fixture
```

The command writes `planted.zim` and `planted.sha256`, the checksum of that build, into the output folder.

## Archive content

| Entry | Type |
| --- | --- |
| `index` | The main page, with a link to each case page |
| `case-<id>` | One page for each case. It holds one element with the attribute `data-case="<id>"`. In the `script-link` case, a script adds that element in the browser. |
| `target-page` | The target of the internal link |
| `old-name` | A redirect to `target-page` |
| `docs/included.pdf` | A PDF that the archive holds |
| `assets/photo.png` | An image that the archive holds |
| `assets/style.css` | A style sheet that the archive holds |
| `assets/external-css-image.css` | A style sheet that the archive holds. It loads an image from the external host. |

## Element types

The `element` value of a case selects the HTML that the build script writes.

| `element` | HTML | The reader clicks it |
| --- | --- | --- |
| `link` | `<a href>` | Yes |
| `script-link` | A script that adds an `<a href>` | Yes |
| `image` | `<img src>` | No |
| `stylesheet` | `<link rel="stylesheet" href>` | No |
| `script` | `<script src>` | No |
| `iframe` | `<iframe src>` | No |
| `media` | `<video src>` | No |
| `css-image` | `background-image: url(...)` in a style sheet of the archive | No |

## External targets

10 cases point to the host `external.example`. The archive does not hold these targets.
The name is reserved and never resolves, so no web site gets a request.

## Limits

- Two builds do not give the same bytes, because the ZIM writer puts a new identifier into each file. The manifest of each run records the SHA-256 of the build that the run used.
- The licence of the content is the licence of this repository. The site has no third-party content.
