# What broken and off look like

Each entry gives what you see, the usual cause, and the fix that removes the cause. The "not this" line names a fix that only hides the symptom (Principle 3).

## Contents
- [Width](#width)
- [Touch](#touch)
- [Slow network and CPU](#slow-network-and-cpu)
- [Everywhere](#everywhere)

## Width

**Page scrolls sideways / content cut off at the right edge.**
Cause: a fixed `width` or `min-width` wider than the phone, a long unbreakable string (URL, email, code), a wide table or `pre`, a `100vw` element plus a scrollbar, or negative margins on a full-bleed section.
Fix: `max-width: 100%` and `min-width: 0` on flex and grid children, `overflow-wrap: anywhere` on user text, wrap tables in their own `overflow-x: auto` container, `width: 100%` instead of `100vw`.
Not this: `overflow-x: hidden` on `html` or `body`. The script still reports overflow when the root hides it. Removing such a band-aid exposes everything else that overflows: fix those too.

**Layout gets cramped or collapses between breakpoints** (768 and 1024 are the usual victims: too narrow for desktop, too wide for mobile).
Cause: breakpoints tuned for 375 and 1440 only, or fixed column counts.
Fix: `grid-template-columns: repeat(auto-fit, minmax(16rem, 1fr))`, container queries for components that live in different-width slots, or a breakpoint where the content breaks, not where a device is.

**Text cut off, overlapping, or one word per line.**
Cause: fixed heights on text containers, `white-space: nowrap` without an ellipsis, absolute positioning over flowing text, font sizes that don't scale down.
Fix: let height follow content (`min-height` instead of `height`), truncate on purpose with `text-overflow: ellipsis` plus the full text in a `title` or tooltip, `clamp()` for large headings.

**Navigation unusable on phones.** Links wrap onto three lines, or the hamburger opens a menu taller than the screen that doesn't scroll.
Fix: a collapsed menu below the width where links fit, and `max-height: 100dvh; overflow-y: auto` on the open menu.

**Images stretched, squashed, or overflowing.**
Fix: `max-width: 100%; height: auto`, or `object-fit: cover` with a fixed `aspect-ratio`.

**Landscape phone (812×375): modal or sticky header taller than the screen, so the content or the close button is unreachable.**
Fix: `max-height: 100dvh` with internal scroll. Keep sticky bars short, or make them unstick in short viewports with `@media (max-height: 500px)`.

## Touch

**Tap targets under 44×44 px**, or close together. Under 24 px fails WCAG 2.5.8.
Fix: padding on the element itself, not a bigger icon. A pseudo-element can grow the hit area without changing the look.

**Things that only work on hover**: dropdowns that open on `:hover`, actions revealed on row hover, tooltips that carry needed information.
Fix: open on click or tap, show the actions on touch (`@media (hover: none)`), and put needed information in the page.

**Sticky hover**: a button stays highlighted after a tap.
Fix: wrap hover styles in `@media (hover: hover) and (pointer: fine)`.

**Tapping an input zooms the page** (iOS Safari, font size under 16 px).
Fix: `font-size: 16px` (or `1rem`) on inputs on touch devices.
Not this: `maximum-scale=1` or `user-scalable=no` in the viewport meta. Both block zoom for people who need it.

**The keyboard covers the focused input or the submit button.**
Cause: `100vh` layouts, fixed footers.
Fix: `100dvh`, `scroll-margin-bottom` on inputs, and no fixed bottom bars on form pages.

**Wrong keyboard.** A text keyboard for email, phone or number fields, or autocorrect on usernames.
Fix: `type="email"`, `type="tel"`, `inputmode="numeric"`, `autocomplete=…`, `autocapitalize="off"`.

**Horizontal swipe areas (carousels, tabs) that fight vertical scroll**, or a drawer that can't be swiped closed.
Fix: `touch-action: pan-y` on vertical scrollers with horizontal gestures, `overscroll-behavior: contain` on inner scrollers, and scroll snap instead of custom JS where possible.

**Fixed bars cover more than a quarter of the screen** (header, cookie banner, chat bubble, app install prompt all stacked).
Fix: shorter headers on phones, a header that hides on scroll down, banners that sit in the flow or are dismissible in one tap.

For deeper native-feel issues (tap highlight, 300 ms delay, pull-to-refresh, safe areas), use the mobile-native skill if it's installed.

## Slow network and CPU

Read the filmstrip as a user would. What can they see and do at 1, 3 and 5 seconds?

**Blank screen for seconds** (no first content before about 3 s on 3G).
Cause: a client-rendered app shell waiting on a big bundle, render-blocking CSS or JS in `<head>`, or a redirect chain.
Fix: server-render or prerender the shell, `defer` or `async` scripts, inline critical CSS, split the bundle by route, remove redirects.
Not this: a full-screen spinner. It's a blank screen with an animation.

**Text invisible while fonts load**, then pops in.
Fix: `font-display: swap` (or `optional`), preload the one or two fonts above the fold, and a fallback with matched metrics (`size-adjust`, `ascent-override`) so the swap doesn't shift the text.

**Content jumps as images, ads, embeds or data arrive.**
Fix: `width`/`height` or `aspect-ratio` on media, reserved space for late blocks, skeletons the same size as the content. For a thorough hunt, use the fix-layout-shift skill if it's installed.

**Page visible but dead**: taps do nothing for seconds while JS loads or hydrates.
Fix: less JS before interaction (split, lazy-load below the fold, drop unused dependencies), real `<a href>` links and `<form action>` that work before hydration, and no long tasks on load (see the long tasks column).

**Huge transfer**: over about 1 MB for a first view, or a single file over 300 KB.
Fix: correctly sized responsive images (`srcset`/`sizes`, AVIF or WebP), `loading="lazy"` below the fold, compression (gzip or brotli) on the server, and replacing heavy libraries used for one function.

**Slow feedback after a tap on a slow network**: a button that does nothing visible until the request returns.
Fix: immediate pressed and pending state (disable and show progress), optimistic updates where safe, and timeouts with a retry message instead of an endless spinner.

**Errors that only happen slowly**: race conditions where code assumes data or a script has arrived, or timeouts.
Check the report's JS errors and failed loads for the slow pass. They often differ from the fast pass.

## Everywhere

- JS errors and failed loads (4xx/5xx) in the report, at any width.
- Missing viewport meta: phones render a zoomed-out desktop page.
- Focus is invisible or lands behind an overlay when using the keyboard (tablet users with keyboards hit this too).
- Contrast drops on light-on-image hero text when the image is slow to arrive. Check early filmstrip frames, since the text may render white on white.
