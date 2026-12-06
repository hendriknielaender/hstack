# Final report template

Fill this in at the end of the work. Keep the tables; drop a section only if it truly does not apply.

```markdown
# Web font subsetting results

## Bytes per font
| Font file | Before | After (core + extended) | Saved |

## Bytes per page (font bytes, cache disabled)
| Page | Before | After | Saved | Extended files loaded |

## What was kept, per face
Characters beyond ASCII and why (CSS-generated content, hyphens: auto, headroom), OpenType features, axis ranges, and anything dropped that CSS names, with the evidence it changes no glyph.

## Pixel-diff results
| Page | Width | Changed pixels | Explanation (content / regression fixed / sub-pixel) |
Give the paths of the screenshots and diff images, and embed or link anything non-zero.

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
