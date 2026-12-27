# Poetry Kitab (شِعْر كِتَاب)

**Live Arabic prosody (`علم العروض`), 16-meter identification, and broken-verse (`مكسور`) detection inside an OpenType font file — zero JavaScript, zero server, zero text mutation.**

- **Live playground & downloads:** [poetry-kitab.ieasybooks.com](https://poetry-kitab.ieasybooks.com/)
- **Desktop font:** [PoetryKitab.ttf](https://poetry-kitab.ieasybooks.com/PoetryKitab.ttf) (`361 KB`)
- **Web font:** [PoetryKitab.woff2](https://poetry-kitab.ieasybooks.com/PoetryKitab.woff2) (`131 KB` — only `+32 KB` over base `Kitab-Regular`)

Type diacritized classical Arabic poetry anywhere you can load a font (`<textarea>`, web pages, or desktop editors). Inside `OpenType GSUB + GDEF + COLR`, **Poetry Kitab** transcribes each hemistich into Al-Khalil binary beats (`1`/`0`), runs a **342-state Hopcroft-minimized multi-meter DFA** covering all **16 classical Arabic meters (`البحور الستة عشر`)**, compares `صدر` and `عجز` on the same line (including `تام` vs. `مجزوء` compatibility), and renders an emerald meter badge on sound verses or a width-matched crimson wavy underline + `مكسور` badge on broken hemistichs.

## Verified HarfBuzz Accuracy (Strictly Held-Out Test Set)

Evaluated end-to-end by shaping unseen classical verses directly through `uharfbuzz` using `dist/PoetryKitab.ttf` on **170 strictly held-out poems** (`6,659` full abyat / `13,318` hemistichs across 15 meters) plus `1,316` broken verses corrupted across 6 prosodic error modes:

| Metric | HarfBuzz End-to-End Result |
|---|---:|
| **Exact Meter Accuracy (given sound full verse)** | **99.68%** (`5,860 / 5,879` — **100.0%** on 12 of 15 meters) |
| **Single-Hemistich Sound Acceptance** | **93.62%** (`12,468 / 13,318`; Tawil **97.3%**, Basit **96.7%**, Kamil **96.4%**) |
| **Full-Verse (`صدر   عجز`) Sound Acceptance** | **88.29%** (`5,879 / 6,659`) |
| **Broken-Verse (`مكسور`) Detection Recall** | **94.68%** (**F1: 91.45%**, Balanced Acc: **91.18%**) |
| **Drop-Word / Insert-Word Broken Detection** | **99.1%** (94.0% exact broken side) / **100.0%** |
| **Shaping Speed** | **0.24 ms / line** (~3,500–4,100 lines/sec on CPU) |
| **Font Stats** | `131 KB` WOFF2 · `361 KB` TTF · `2,410` glyphs · `582` GSUB lookups · `342` DFA states · `0` leaks |

## Usage in CSS

```css
@font-face {
  font-family: "Poetry Kitab";
  src: url("https://poetry-kitab.ieasybooks.com/PoetryKitab.woff2") format("woff2");
  font-display: swap;
}

@font-palette-values --poetry-light {
  font-family: "Poetry Kitab";
  base-palette: 0; /* 0: Light paper, 1: Dark mode */
}

.poetry-editor {
  font-family: "Poetry Kitab", serif;
  font-palette: --poetry-light;
  white-space: pre;
  overflow-x: auto;
  /* Optional OpenType stylistic sets: */
  /* font-feature-settings: "ss02" 1;  Writer mode: silent on sound lines, alert only when broken */
  /* font-feature-settings: "ss01" 1;  Red wavy underline only (no pills) */
  /* font-feature-settings: "ss03" 1;  Raw Kitab (disable all prosody marks) */
}
```

### Writing Conventions
- **One hemistich per line** or **two hemistichs on one line** separated by 2+ spaces (`   `) or `*`, `/`, `|`, `—`, `\t`.
- Supports **full diacritics** (with sukun `ْ`) and **Al-Diwan style** (omitted sukun and pre-madd vowels), plus **55 bare closed-class Arabic function words** (`من، عن، في، على، إلى، قد، لم، كان، ليس، بين…`).

## Architecture

1. **Pass 0–1 (Diacritic Tagging & Hemistich Delimiters):** Collapses each letter's user marks into 10 prosodic tags without altering visible glyphs or user diacritics.
2. **Pass 2 (`الكتابة العروضية`):** Compiles sun/moon `الـ` assimilation, hamzat wasl, `التقاء الساكنين`, Al-Diwan `اً`/`ىً`, silent plural `وا`, special classical spellings (`الله`/`لله`/`هذا`/`ذلك`/`لكن`/`إله`/`الذي`/`أنا`/`وَهُوَ`), `إشباع هاء الضمير وميم الجمع والقافية`, and pausal `هاء الوصل` into a hidden `GDEF` mark stream (`b0`/`b1`).
3. **Pass 3 (342-State Hopcroft Multi-Meter DFA):** Runs in a single `O(N)` pass via `LookupFlag = 0x0016` (`IGNORE_BASE_GLYPHS | IGNORE_LIGATURES | USE_MARK_FILTERING_SET`), outputting one of 40 exact sub-meter accept subsets.
4. **Pass 4–5 (Cross-Hemistich Compatibility & Backward Propagation):** Intersects `sadr` and `ajuz` sub-meter sets across separators; if broken or mismatched (`تام` vs `مجزوء`), a single `ReverseChainSingleSubst` (Type 8) pass propagates `ERR_FLAG` back to the start of the broken hemistich.
5. **Post-`rlig` `calt` + `COLR`/`CPAL`:** Selects width-matched wavy underline glyphs (`11` width buckets) per shaped Arabic base/ligature/space and renders centered `IBM Plex Sans Arabic` meter badges.

## Rebuild & Evaluate

```sh
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python "fonttools[woff]" uharfbuzz brotli
.venv/bin/python scripts/build_poetry_font.py
```

The build needs only this repository. To run the evaluation, clone the poem corpus next to it first (or set `SHAWARED_DIR` to its path):

```sh
git clone --depth 1 https://github.com/ieasybooks/shawared.git ../shawared
.venv/bin/python scripts/prepare_data.py
.venv/bin/python scripts/eval_poetry_font.py
```

The `arud-mizan` benchmark is skipped unless its data is in `data/arud_mizan/`.

Build the website locally:

```sh
bun install
bun run build
```

## License

Code and site: MIT. Font outlines (`PoetryKitab.ttf` / `.woff2`, `Kitab-Regular.woff2`, IBM Plex UI fonts): SIL Open Font License 1.1. A project of [iEasyBooks](https://ieasybooks.com) — sister font to [Tashkeel Kitab](https://tashkeel-kitab.ieasybooks.com/).
