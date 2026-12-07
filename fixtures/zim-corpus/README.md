# ZIM corpus

3 small ZIM archives with real Wikipedia text. The `analytics` experiment serves them and sends its traffic to them.

| File | Content |
| --- | --- |
| `build_corpus.py` | Downloads the 3 source archives, samples the articles and builds the corpus |
| `build_corpus.py.lock` | The locked dependencies of the script |

## Build

Run this command in the lab VM, in the checkout, while the VM is connected:

```sh
uv run --locked --script fixtures/zim-corpus/build_corpus.py
```

The output goes to `lab/state/fixtures/zim-corpus/`. Git ignores that folder.
`manifest.json` in that folder records each sampled article, each duplicate and the SHA-256 of each archive.

## Sources

The script pins each source by its SHA-256, as Kiwix publishes it.

| Source on `download.kiwix.org/zim/wikipedia/` | Language |
| --- | --- |
| `wikipedia_en_chemistry_nopic_2026-10.zim` | English |
| `wikipedia_fr_chemistry_nopic_2026-10.zim` | French |
| `wikipedia_sw_all_nopic_2026-10.zim` | Swahili |

## Archive content

| Archive | Articles | Why |
| --- | --- | --- |
| `corpus_en` | 420: 400 sampled, and 20 copies with a different title | The main language |
| `corpus_fr` | 320: 300 sampled, and 20 English articles of `corpus_en` | A second language with accents |
| `corpus_sw` | 300 | A language of East African offline deployments |

- Each archive has the full-text index of Kiwix, the standard metadata and a 48 px illustration.
- The redirect entries of the sources stay. The traffic uses them as alias pages.
- The sample uses a fixed seed, so a second build selects the same articles.
- The script reads only the user entries of a source. It does not copy metadata, listings or search indexes.

## Licence

The text is from Wikipedia, under CC BY-SA. The script and this document are under the licence of this repository.
