---
name: subset-web-fonts
description: Make a website's self-hosted web fonts load faster without changing how anything renders — measure the current font payload, inventory exactly which characters, weights, axis values and OpenType features the site uses, subset and split each font into a preloaded core plus a unicode-range extended file, and prove the result is pixel-identical with before/after screenshot diffs. Use this whenever someone wants smaller fonts, fewer font bytes, faster font loading, font subsetting, woff2 optimization, unicode-range splitting, trimming variable font axes, or better LCP/FCP caused by fonts, even if they only say "our fonts are too heavy" or "can we shrink the Inter files". Not for choosing new typefaces, tuning font-display/FOUT behavior, or fixing layout shift.
---

# Subset web fonts without changing rendering

The goal is fewer font bytes on every page with rendering that a pixel diff cannot tell apart from today's. Byte savings are only worth having if the site looks exactly the same, so every step below either measures, cuts something provably unused, or checks that nothing changed.

## Ground rules

These are the defaults. Deviate only with the user's approval, and record every deviation for the final report.

- **Any visual change is a regression until the user approves it.** If an optimization would change rendering, don't ship it by default. Tell the user what it saves (bytes, per font and per page) and what it changes (which pages, which glyphs, how visibly), then keep the site looking the same unless they say otherwise.
- **Keep the current loading behavior.** Leave `font-display`, fallback font stacks and any generated fallback faces (size-adjusted `local()` faces from tools like Next.js fonts, fontaine or Capsize) untouched. The user tuned those for their own reasons, and changing them would make the before/after comparison meaningless.
- **No font processing in the build.** Write a script the user runs by hand, commit its output (the subset files and the generated `@font-face` CSS), and document when it needs rerunning. Keep the original source fonts in the repo, outside the served directory, so the script can be rerun.
- **Leave other consumers of the font files alone.** Server code may import the same files (Open Graph image generation, PDF rendering, canvas charts). Write subsets to new filenames and repoint only the web `@font-face` rules, so nothing else silently loses glyphs.

## Step 1: Measure the current state

Record a baseline before changing anything; the final report compares against it. Save the numbers to a file (e.g. `fonts/BASELINE.md`) so they survive the session.

Per font file (fontTools reads all of this: `pip install fonttools brotli`, then `fonttools ttx -l` for the table list, or a short `TTFont` script):

- file size as served (woff2 bytes), plus format
- glyph count (`maxp.numGlyphs`) and mapped codepoints (`cmap` size)
- variable axes from `fvar`: tag, min, default, max
- OpenType features in `GSUB` and `GPOS` (tags per script)
- hinting: TrueType instruction tables (`fpgm`, `prep`, `cvt `, `hdmx`, `VDMX`, `LTSH`) or CFF hints
- the license, and whether it is OFL with a Reserved Font Name (see Step 5)

Per page (drive a real browser with Playwright, cache disabled):

- each font request with its transferred bytes, and the total font bytes for the page
- what the page preloads: every `<link rel="preload" as="font">` and its URL, and whether it carries `crossorigin` (without it the browser fetches the font twice)

Pick a representative page set now and reuse it everywhere later: the home page, a long-form article, and pages with code blocks, italics, accented characters, components with their own font settings, and CJK text if the site has any.

## Step 2: Find out what the site actually uses

The safest inventory comes from the rendered page, because computed styles already include stylesheets, inline component styles, CSS-in-JS, Tailwind utilities and inheritance. Crawl every route in a real browser, walk every element that renders text, and read `getComputedStyle`. Then grep the source for states a crawl won't reach: `:hover` and `:focus` styles, dark mode, media queries at other widths, and classes toggled by JavaScript. Crawl at a mobile and a desktop width.

Collect, per font face (family + style):

**Characters.** Gather the rendered text per page, not the source text, because CSS changes which characters get drawn:
- `::before` / `::after` `content`, `quotes` on `<q>` (curly quotes), list markers given as strings, counters
- `text-transform` (uppercase can turn `ß` into `SS`; capitalize changes case), `text-overflow: ellipsis` (U+2026)
- `hyphens: auto` inserts U+2010 HYPHEN when the font contains it and only falls back to U+002D otherwise. Dropping U+2010 changes the hyphen glyph on every page with automatic hyphenation, so keep it whenever `hyphens: auto` applies.
- form placeholders and values, client-rendered content, and pages outside the sitemap (404, search results)

Keep a per-page character set as well as the union; Step 3 needs both.

**Weights, styles and axis values.** Record every used value, not just declared ones:
- one-off overrides such as `style={{ fontWeight: 650 }}` and arbitrary Tailwind values
- relative weights: `bolder` computes to different values depending on the parent (bolder than 600 is 900)
- bold inside italics (`<em><strong>`) needs the bold weight range in the *italic* file
- `font-variation-settings`, which overrides `font-weight`/`font-stretch` for the same axis, plus custom axes (GRAD, CASL, MONO…)
- optical size: with the default `font-optical-sizing: auto`, browsers set `opsz` from the used font size, so the needed `opsz` range is the span of font sizes that face renders at, clamped to the font's own range

**OpenType features.** A feature is "in use" if the browser applies it, which is more than what the CSS names:
- on by default in browsers: `kern`, `liga`, `clig`, `calt`, `ccmp`, `locl`, `mark`, `mkmk`, `rlig`, and `rvrn` in variable fonts. These stay unless CSS turns them off everywhere that font renders (e.g. `font-variant-ligatures: none`).
- turned on by CSS: `font-feature-settings`, `font-variant-numeric` (tnum, lnum, onum, pnum, zero, frac, ordn), `font-variant-caps` (smcp, c2sc), `font-variant-ligatures` (dlig, hlig), `font-variant-alternates`, stylistic sets
- everything else in the font is unused and can go

**Coverage today.** Note which scripts the fonts don't cover and the system already draws, such as CJK. Leave that as it is: don't add CJK glyphs to the web fonts if system fonts render them today.

## Step 3: Decide the cut for each font

Write the decisions down as a table per font before generating anything; it doubles as the script's config and the report's appendix.

**Characters to keep:** everything used, plus Latin-1 Supplement (U+00A0–00FF) and Latin Extended-A (U+0100–017F), intersected with what the source font actually contains. The Latin ranges are headroom, so new content with a name like "Dvořák" doesn't fall back to a system font before anyone reruns the script.

**Axes:** limit each variable axis to the range in use. Pin an axis to a single value only if every use maps to that one value and nothing overrides it, because a later inline override or `font-variation-settings` would be clamped silently. Update the `@font-face` descriptors (`font-weight: 400 700`, `font-stretch`) to the new range. A descriptor that still claims the old range lets the browser request a value the font now clamps; a request outside a narrowed descriptor can make the browser synthesize bold or oblique. Either one changes rendering.

**Features:** keep the default-on set and anything CSS enables; drop the rest.

**Hinting:** drop it. Be honest about one limit: hinting doesn't affect rendering on macOS, and only slightly on Linux, but Windows can render small sizes differently without it. A pixel diff taken on macOS cannot prove Windows is unchanged, so report this as unverified unless you can diff on Windows too.

**Split into two files per face:**
- **Core:** ASCII (U+0020–007E) plus the punctuation most pages use: curly quotes U+2018/2019/201C/201D, en and em dash U+2013/2014, ellipsis U+2026, and anything else the per-page sets show on most pages (U+00A0 no-break space, U+2010 under `hyphens: auto`). This file is preloaded.
- **Extended:** everything else kept, behind `unicode-range`, so it only downloads on pages that contain one of its characters.

The split has one rendering cost to check. Kerning, ligatures and mark positioning don't work across two font files, because the browser shapes each file's characters as a separate run. A pair like `Té` or `Vä`, or a base letter with a combining accent, can space or position differently when its two characters sit in different files. The pixel diff on accented pages catches this. If it shows up, the fix is to move the affected characters into core (report the byte cost) or to ask the user to accept the change.

Show the user the decisions table and any expected rendering change before writing the script.

## Step 4: Write the subset script

One script, committed with the source fonts, run by hand. Make it reproducible: pinned tool versions, deterministic output, and no network access.

Typical pipeline per face, using fontTools:

```bash
# 1. Limit axes first, so the subsetter can prune what's no longer reachable
fonttools varLib.instancer src/Inter.ttf wght=400:700 opsz=14:32 -o build/Inter-limited.ttf

# 2. Subset, once for core and once for extended
pyftsubset build/Inter-limited.ttf \
  --unicodes-file=build/inter-core.txt \
  --layout-features=kern,liga,clig,calt,ccmp,locl,mark,mkmk,rlig,rvrn,tnum \
  --no-hinting --desubroutinize \
  --name-IDs='*' --name-languages='*' --name-legacy \
  --flavor=woff2 --output-file=public/fonts/inter-core.woff2
```

Name the features explicitly rather than relying on pyftsubset's default list, so the kept set is exactly what Step 3 decided. Keep the full name table here; Step 5 renames it.

The script should also:
- generate the `@font-face` CSS, with each file's `unicode-range` computed from the **output file's own cmap**. If a range claims a character the file lacks, the browser downloads the file and still falls back. Core and extended ranges must not overlap.
- give each output file a content hash in its filename, so caches pick up reruns
- offer a `--check` mode that crawls the built site and lists characters, weights, axis values or features outside what the files contain. This gives the user a manual way to see when a rerun is needed, without adding anything to the build.

Put a "When to rerun" note at the top of the script and in the fonts README. Rerun when content adds characters outside Latin-1/Latin Extended-A that the fonts support, when CSS starts using a new weight, axis value, style or OpenType feature, when a font is upgraded or added, or when `--check` reports anything.

## Step 5: Wire it up and check the generated files

**CSS:** declare core and extended as `@font-face` rules with the **same family name** and the same descriptors, differing only in `src` and `unicode-range`. This matters because of fallback faces. If the extended characters lived in a different family listed after a generated fallback face (which has no `unicode-range` and covers everything), the fallback would draw é and ñ before the real font ever loads. Within one family the browser picks the right file per character first. Keep `font-display` and the fallback stack exactly as they were.

**Preloads:** preload the core file of each face the site preloads today, using the exact URL from `@font-face` and `crossorigin`. Don't preload extended files. If preloading a core file would add a preload the site didn't have before, say so in the report.

**OFL Reserved Font Names:** a subset is a modified version under the OFL. If the license declares a Reserved Font Name, rename the font internally: name IDs 1, 3, 4, 6, 16, 17 and the variable-font name entries referenced by `fvar`/`STAT`. The CSS `font-family` name is the site's own label and can stay, so nothing else in the CSS has to change.

**Check every generated file.** Font tools have quirks, so read the output back instead of trusting the command line:
- cmap equals the intended set exactly; no characters lost, none extra
- glyph count is plausible (subsetting pulls in glyphs reachable through GSUB, like ligatures and small caps)
- `fvar` axes and ranges match Step 3; `avar` and `STAT` are present and consistent; `rvrn` survived if the source had it
- GSUB/GPOS feature tags match the decided list
- hinting tables are gone
- vertical metrics are unchanged byte for byte: `hhea` ascender/descender/lineGap, `OS/2` typo and win metrics, the `USE_TYPO_METRICS` flag, and `head.unitsPerEm`. These control line height, so any change shifts layout on every page.
- name table: renamed where the OFL requires it, otherwise intact
- the woff2 decompresses and loads in a browser

## Step 6: Prove rendering is identical

Build a baseline from the **same content**: check out the pre-change commit, keep the content identical, and build both versions the same way. Otherwise content edits show up as font regressions.

Screenshot both with Playwright in the same browser build: fixed viewport and `deviceScaleFactor`, animations and carets disabled, wait for `document.fonts.ready` and network idle, full page. Cover the Step 1 page set at a mobile and a desktop width, and include pages with code, italics, bold-in-italic, accented characters (especially next to T, V, W, Y and quotes), components with their own font settings, and CJK.

Diff with a zero threshold to count changed pixels, and save the diff images. Explain every non-zero diff as exactly one of:
- **Content change:** baseline and new content differ. Fix the baseline and rerun.
- **Regression:** a glyph, weight, feature or metric actually changed. Fix it, or bring it to the user with its byte savings and visual cost.
- **Sub-pixel rounding:** scattered single-pixel antialiasing differences with no shape change. Show a zoomed crop as evidence and don't just assert it.

Done means zero unexplained diffs.

## Step 7: Re-measure

Repeat the Step 1 measurements on the new build. Confirm against the per-page character sets that each extended file loads **only** on pages containing one of its characters, and loads on every page that does. A page with only ASCII and common punctuation should fetch core files alone.

## Final report

Use this structure:

```markdown
# Web font subsetting results

## Bytes per font
| Font file | Before | After (core + extended) | Saved |

## Bytes per page (font bytes, cache disabled)
| Page | Before | After | Saved | Extended files loaded |

## Pixel-diff results
| Page | Width | Changed pixels | Explanation (content / regression fixed / sub-pixel) |
Link or embed the diff images for anything non-zero.

## Deviations from the brief
Each one: what was asked, what was done instead, why, and what it costs (bytes or visual change).
Include unverified risks, such as hinting removal on Windows.

## Rerunning the script
The exact command, the prerequisites, and the "when to rerun" list.
```

## Possible follow-ups

Mention these but don't do them unprompted, because both change loading behavior:
- inline the core font as a data URI in the global stylesheet to remove a request from the critical path
- precache the extended files during idle time (for example with a service worker or `requestIdleCallback` + `fetch`) so the first accented page doesn't wait on them
