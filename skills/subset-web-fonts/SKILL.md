---
name: subset-web-fonts
description: Use for any task on self-hosted web fonts (woff2) - measure payload, inventory glyphs, subset, trim axes, review subsets and font CSS, diff renders, check OFL. Not for picking fonts or font-display.
allowed-tools: Read Write Edit Bash(fonttools *) Bash(pyftsubset *) Bash(python3 *)
metadata:
  author: hendriknielaender
  version: 1.0.0
  tags: web-fonts, performance, woff2, fonttools, subsetting
---

# Subset web fonts without changing rendering

## Purpose

The goal is fewer font bytes on every page with rendering that a pixel diff cannot tell apart from today's. Every step either measures, cuts something provably unused, or checks that nothing changed.

## Prerequisites

- Python with `fonttools` and `brotli` (`pyftsubset`, `fonttools varLib.instancer`, `fonttools ttx`)
- Playwright with Chromium, to crawl, measure requests and take screenshots
- a pixel-diff tool (Pillow `ImageChops`, pixelmatch or Playwright's comparison)
- a way to build and serve the site locally, and its original font files

## Ground rules

These are the defaults. Deviate only with the user's approval, and record every deviation for the final report.

- **Any visual change is a regression until the user approves it.** If an optimization would change rendering, don't ship it by default. Tell the user what it saves (bytes per font and per page) and what it changes (which pages, which glyphs, how visibly), and keep the site looking the same unless they say otherwise.
- **Keep the current loading behavior.** Leave `font-display`, fallback font stacks and generated fallback faces (size-adjusted `local()` faces from Next.js fonts, fontaine or Capsize) untouched. The user tuned them, and changing them makes the before/after comparison meaningless.
- **No font processing in the build.** Write a script the user runs by hand, commit its output (subset files and generated `@font-face` CSS), and document when to rerun it. Keep the original fonts in the repo, outside the served directory, so the script can be rerun.
- **Keep scratch work apart.** Write throwaway scripts and test pages with your file-writing tool (not shell heredocs) into a new `mktemp -d` directory, never into the builds you compare, and run each as its own command. Never delete recursively (`rm -rf`), even in /tmp; use fixed output names that reruns overwrite.
- **Leave other consumers of the font files alone.** Server code may import the same files (Open Graph images, PDF rendering, canvas charts). Write subsets to new filenames and repoint only the web `@font-face` rules, so nothing else silently loses glyphs.

## Instructions

A full request runs every step. A partial ask runs only its steps, still with measured evidence: baseline, Step 1; inventory, Step 2; axis trim, Step 3's axes rule then Steps 5-6; subset script, Steps 3-5; review of existing subsets, Step 5's checks plus Step 1's preload check; render check, Step 6; licensing, Step 5's OFL rule.

### Step 1: Measure the current state

Record a baseline before changing anything, in a BASELINE.md file next to the fonts; the final report compares against it.

Per font file (`fonttools ttx -l` lists the tables; a short `TTFont` script reads the rest):

- size as served (woff2 bytes) and format
- glyph count (`numGlyphs` in `maxp`) and mapped codepoints (`cmap` size)
- variable axes from `fvar`: tag, min, default, max
- OpenType features in `GSUB` and `GPOS` (tags per script)
- hinting: TrueType instruction tables (`fpgm`, `prep`, `cvt `, `hdmx`, `VDMX`, `LTSH`) or CFF hints
- the license, and whether it is OFL with a Reserved Font Name (see Step 5)

Per page (Playwright, cache disabled):

- each font request with its transferred bytes, and the page's total font bytes
- every `<link rel="preload" as="font">`, its URL, and whether it has `crossorigin` (without it the browser fetches the font twice)

Pick a representative page set now and reuse it later: home, a long-form article, and pages with code blocks, italics, accented characters, components with their own font settings, and CJK text if any.

### Step 2: Find out what the site actually uses

Inventory from the rendered page: computed styles already include stylesheets, CSS-in-JS and inheritance. Crawl every route in a real browser at a mobile and a desktop width, walk every element that renders text, and read `getComputedStyle`. Then grep the source for states a crawl won't reach: `:hover`/`:focus`, dark mode, other breakpoints, classes toggled by JavaScript.

Collect, per font face (family + style):

**Characters.** Use rendered text per page, not source text, because CSS changes which characters get drawn:
- `::before` / `::after` `content`, `quotes` on `<q>` (curly quotes), string list markers, counters
- `text-transform` (uppercase turns `ß` into `SS`; capitalize changes case), `text-overflow: ellipsis` (the … character, even if no source text contains it)
- `hyphens: auto` inserts the Unicode HYPHEN (code point hex 2010) when the font has it and only falls back to the ASCII hyphen-minus otherwise. Dropping it changes the hyphen glyph on every hyphenated page, so keep it whenever `hyphens: auto` applies.
- form placeholders and values, client-rendered content, pages outside the sitemap (404, search results)

Keep a per-page character set as well as the union; Step 3 needs both.

**Weights, styles and axis values.** Record every used value, not just declared ones:
- one-off overrides such as `style={{ fontWeight: 650 }}` and arbitrary Tailwind values
- relative weights: `bolder` depends on the parent (bolder than 600 is 900)
- bold inside italics (`<em><strong>`) needs the bold weight range in the *italic* file
- `font-variation-settings`, which overrides `font-weight`/`font-stretch` for the same axis, plus custom axes (GRAD, CASL, MONO…)
- optical size: with the default `font-optical-sizing: auto`, `opsz` follows the used font size, so the needed range is the span of sizes that face renders at, clamped to the font's range

**OpenType features.** A feature is in use if the browser applies it, which is more than the CSS names:
- on by default: `kern`, `liga`, `clig`, `calt`, `ccmp`, `locl`, `mark`, `mkmk`, `rlig`, and `rvrn` in variable fonts. They stay unless CSS turns them off everywhere that font renders (e.g. `font-variant-ligatures: none`).
- turned on by CSS: `font-feature-settings`, `font-variant-numeric` (tnum, lnum, onum, pnum, zero, frac, ordn), `font-variant-caps` (smcp, c2sc), `font-variant-ligatures` (dlig, hlig), `font-variant-alternates`, stylistic sets
- everything else is unused and can go

**Coverage today.** Note scripts the fonts don't cover that the system already draws, such as CJK. Leave that as it is; don't add CJK glyphs to the web fonts.

### Step 3: Decide the cut for each font

Write the decisions as a table per font before generating anything; it doubles as the script's config and the report's appendix.

**Characters to keep:** everything used, plus Latin-1 Supplement (U+A0–FF) and Latin Extended-A (U+100–17F), intersected with what the source font contains. The Latin ranges are headroom, so a new name like "Dvořák" doesn't fall back before a rerun.

**Axes:** limit each variable axis to the range in use. Pin an axis to one value only if every use maps to it and nothing overrides it, because a later override would be clamped silently. Update the `@font-face` descriptors (`font-weight: 400 700`, `font-stretch`) to the new range: a descriptor still claiming the old range lets the browser request a value the font now clamps, and a request outside a narrowed descriptor can make it synthesize bold or oblique. Either changes rendering.

**Features:** keep the default-on set and anything CSS enables; drop the rest.

**Hinting:** drop it, and report Windows rendering as unverified (see Limitations).

**Split into two files per face:**
- **Core:** ASCII (U+20–7E) plus the punctuation most pages use: curly quotes ‘ ’ “ ”, en and em dash – —, ellipsis …, and anything else the per-page sets show on most pages (the no-break space, the Unicode HYPHEN under `hyphens: auto`). This file is preloaded.
- **Extended:** everything else kept, behind `unicode-range`, so it only downloads on pages that contain one of its characters.

The split has one rendering cost: kerning, ligatures and mark positioning don't work across two files, since the browser shapes each file's characters as a separate run. A pair like `Té` or `Vä`, or a combining accent, can shift. The pixel diff on accented pages catches this; move those characters into core (report the byte cost) or ask the user to accept the change.

Show the user the decisions table and any expected rendering change before writing the script.

### Step 4: Write the subset script

One script, committed with the source fonts, run by hand: pinned tool versions, deterministic output, no network access.

Typical pipeline per face, using fontTools:

```bash
# 1. Limit axes first, so the subsetter can prune what's no longer reachable
fonttools varLib.instancer Inter.ttf wght=400:700 opsz=14:32 -o Inter-limited.ttf

# 2. Subset, once for core and once for extended
pyftsubset Inter-limited.ttf \
  --unicodes-file=inter-core.txt \
  --layout-features=kern,liga,clig,calt,ccmp,locl,mark,mkmk,rlig,rvrn,tnum \
  --no-hinting --desubroutinize \
  --name-IDs='*' --name-languages='*' --name-legacy \
  --flavor=woff2 --output-file=inter-core.woff2
```

Name the features explicitly rather than relying on pyftsubset's default list, so the kept set is exactly what Step 3 decided. Keep the full name table here; Step 5 renames it.

The script should also:
- generate the `@font-face` CSS, with each `unicode-range` computed from the **output file's own cmap**. A range that claims a character the file lacks makes the browser download the file and still fall back. Core and extended ranges must not overlap.
- put a content hash in each output filename, so caches pick up reruns
- offer a `--check` mode that crawls the built site and lists characters, weights, axis values or features the files lack, so the user can see when a rerun is needed without adding anything to the build

Put a "When to rerun" note at the top of the script and in the fonts README: when content adds characters outside Latin-1/Latin Extended-A that the fonts support, when CSS starts using a new weight, axis value, style or feature, when a font is upgraded or added, or when `--check` reports anything.

### Step 5: Wire it up and check the generated files

**CSS:** declare core and extended as `@font-face` rules with the **same family name** and descriptors, differing only in `src` and `unicode-range` (see Examples). If the extended characters lived in another family listed after a generated fallback face (no `unicode-range`, covers everything), the fallback would draw é and ñ before the real font loads. Within one family the browser picks the right file per character. Keep `font-display` and the fallback stack exactly as they were.

**Preloads:** preload the core file of each face the site preloads today, with the exact `@font-face` URL and `crossorigin`. Don't preload extended files. If a core preload is new, say so in the report.

**OFL Reserved Font Names:** a subset is a modified version under the OFL. If the license declares a Reserved Font Name, rename the font internally: name IDs 1, 3, 4, 6, 16, 17 and the name entries referenced by `fvar`/`STAT`. The CSS `font-family` is the site's own label and can stay.

**Validate every generated file.** Font tools have quirks, so read the output back instead of trusting the command line:
- cmap equals the intended set exactly; nothing lost, nothing extra
- glyph count is plausible (subsetting keeps glyphs reachable through GSUB, like ligatures and small caps)
- `fvar` axes and ranges match Step 3; `avar` and `STAT` are present and consistent; `rvrn` survived if the source had it
- GSUB/GPOS feature tags match the decided list
- hinting tables are gone
- vertical metrics are unchanged: `hhea` ascender/descender/lineGap, `OS/2` typo and win metrics, the `USE_TYPO_METRICS` flag, `unitsPerEm` in `head`. They control line height, so any change shifts layout everywhere.
- name table renamed where the OFL requires it, otherwise intact
- the woff2 decompresses and loads in a browser

### Step 6: Prove rendering is identical

Build the baseline from the **same content**: before the first edit, copy the untouched site into a new `mktemp -d` directory (or check out the pre-change commit), and build both versions the same way, or content edits show up as font regressions.

Screenshot both with Playwright in the same browser build: fixed viewport and `deviceScaleFactor`, animations and carets disabled, wait for document.fonts.ready and network idle, full page. Cover the Step 1 pages at a mobile and a desktop width, including code, italics, bold-in-italic, accented characters (especially next to T, V, W, Y and quotes), components with their own font settings, and CJK.

Diff with a zero threshold, count changed pixels and save the diff images. Explain every non-zero diff as exactly one of:
- **Content change:** baseline and new content differ. Fix the baseline and rerun.
- **Regression:** a glyph, weight, feature or metric changed. Fix it, or bring it to the user with its byte savings and visual cost.
- **Sub-pixel rounding:** scattered single-pixel antialiasing differences with no shape change. Show a zoomed crop as evidence; don't just assert it.

Done means zero unexplained diffs.

### Step 7: Re-measure

Repeat the Step 1 measurements on the new build. Check against the per-page character sets that each extended file loads **only** on pages containing one of its characters, and on every page that does. An ASCII-only page should fetch core files alone.

## Final report

Use the template in [references/final-report.md](references/final-report.md): bytes per font and per page, pixel-diff results, deviations from the brief, how to rerun the script, and follow-ups to mention but not do.

## Examples

Core and extended faces of one family (hashes and ranges illustrative; generate both from each file):

```css
@font-face {
  font-family: "Inter";
  src: url("/fonts/inter-core.3f9a1c2e.woff2") format("woff2");
  font-weight: 400 700;        /* narrowed to the instanced wght range */
  font-display: swap;          /* unchanged */
  unicode-range: U+20-7E, …;   /* from this file's cmap */
}
@font-face {
  font-family: "Inter";        /* same family and descriptors */
  src: url("/fonts/inter-ext.9b07d4aa.woff2") format("woff2");
  font-weight: 400 700;
  font-display: swap;
  unicode-range: U+A1-17F, …;  /* no overlap with core */
}
```

```html
<link rel="preload" href="/fonts/inter-core.3f9a1c2e.woff2" as="font" type="font/woff2" crossorigin>
```

## Troubleshooting

- **Some characters render in a fallback font:** the file their `unicode-range` points to lacks them. Regenerate the ranges from each output file's cmap.
- **The font downloads twice:** the preload URL differs from the `@font-face` URL, or the preload lacks `crossorigin`.
- **Bold or italic looks synthesized:** a used weight or style is outside the narrowed descriptor or axis range. Widen it to cover every used value.
- **`fonttools varLib.instancer` fails on an axis limit:** the limit is outside the font's `fvar` range. Clamp it.

## Limitations

- A pixel diff proves rendering only in the browser and OS it ran on. Hinting barely matters on macOS and Linux, but Windows can render small sizes differently without it.
- Subsets are a snapshot of today's content and CSS; new characters, weights or features need a rerun.
- Some commercial font licenses forbid modification. Check before subsetting anything that isn't OFL or similar.
