#!/usr/bin/env node
// Capture a web frontend the way real users see it: at several widths, with
// touch emulation on phone and tablet widths, and on a throttled 3G connection.
// Writes screenshots, a load filmstrip, automatic findings, and a report.
//
//   node capture.cjs run <baseURL> [options]       -> <out>/report.md + screenshots
//   node capture.cjs compare <before> <after> [--out <pair.png>] [--title "..."]
//   node capture.cjs login <baseURL> [--storage-state <file>]
//   node capture.cjs --help
//
// run options:
//   --routes /,/pricing        routes to load (default /)
//   --widths 320,375,768,1024,1440   layout pass widths
//   --slow-widths 375          widths for the slow pass (3G + 4x CPU + filmstrip)
//   --network 3g|slow4g|none   slow pass network (default 3g)
//   --mode both|layout|slow    which passes to run (default both)
//   --touch auto|on|off        auto = touch + mobile UA below 1024px (default auto)
//   --height <px>              viewport height (default by width; 375 with --widths 812 = landscape phone)
//   --label before             names the output folder (default "baseline")
//   --out <dir>                output folder (default out/slow-frontend/<label>)
//   --selector <css>           screenshot only this element (for per-fix pairs)
//   --click <css>  --fill "<css>::<text>"  --press <key>  --scroll <css>  --wait <ms>
//                              steps run in the given order after load, before
//                              the screenshot (taps instead of clicks under touch)
//   --storage-state <file>     a signed-in session saved by `login`
//   --settle <ms>              extra wait after the page is idle (default 1500)
//   --timeout <ms>             per page load (default 90000)
//   --chrome <path>            browser executable to use instead of the defaults
//
// `compare` takes two PNGs, or two capture folders that each hold exactly one
// screenshot (a --selector capture of one route at one width). --out defaults
// to compare.png next to the before folder.
//
// `login` opens a visible browser at baseURL. The user signs in themselves;
// the session is saved to the storage-state file (default
// out/slow-frontend/session.json) every 2s until they close the window. No
// password passes through this script or the agent running it.
//
// Elements are named by CSS selector only, never by their text: the page may
// render anyone's content, and the report is read by an agent. URLs are
// reported without query strings for the same reason (tokens live there).
//
// Needs playwright-core, resolved from this script's folder (npm install in
// it installs the pinned version), NODE_PATH, or the current project.
// Browser: --chrome, else Playwright's Chromium, else installed Google Chrome,
// else any Chromium an earlier Playwright install left in its default cache.
"use strict";
const fs = require("fs");
const path = require("path");

// DevTools' presets. Throughput is in bytes per second.
const NETWORK = {
  "3g": { latency: 2000, downloadThroughput: (500 * 1024 * 0.8) / 8, uploadThroughput: (500 * 1024 * 0.8) / 8 },
  slow4g: { latency: 562.5, downloadThroughput: (1.6 * 1024 * 1024 * 0.9) / 8, uploadThroughput: (750 * 1024 * 0.9) / 8 },
};
const MOBILE_UA =
  "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36";
const FILM_TIMES = [0.5, 1, 2, 3, 5, 8, 12, 20, 30, 45, 60, 90];

const slug = (s) => s.replace(/[^a-z0-9]+/gi, "-").replace(/^-|-$/g, "").toLowerCase() || "home";
const heightFor = (w) => (w <= 340 ? 568 : w < 600 ? 812 : w < 1000 ? 1024 : 900);
const stripQuery = (u) => {
  try {
    const x = new URL(u);
    return x.origin + x.pathname;
  } catch {
    return String(u).split(/[?#]/)[0];
  }
};
const kb = (n) => (n >= 1024 * 1024 ? (n / 1024 / 1024).toFixed(2) + " MB" : Math.round(n / 1024) + " KB");
const sec = (ms) => (ms == null ? "—" : (ms / 1000).toFixed(1) + " s");

function parseArgs(argv) {
  const [cmd, ...rest] = argv;
  const o = { cmd, _: [], steps: [] };
  const STEP = new Set(["click", "fill", "press", "scroll", "wait"]);
  const FLAG = new Set(["headed", "help"]);
  for (let i = 0; i < rest.length; i++) {
    const a = rest[i];
    if (!a.startsWith("--")) {
      o._.push(a);
      continue;
    }
    let key = a.slice(2);
    let val;
    if (key.includes("=")) [key, val] = [key.slice(0, key.indexOf("=")), key.slice(key.indexOf("=") + 1)];
    else if (FLAG.has(key)) val = true;
    else val = rest[++i];
    if (val === undefined) die(`--${key} needs a value`);
    if (STEP.has(key)) o.steps.push({ kind: key, arg: val });
    else o[key.replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = val;
  }
  return o;
}

function die(msg, code = 1) {
  console.error(msg);
  process.exit(code);
}

function loadPlaywright() {
  // require() searches this script's folder upwards and NODE_PATH; the project
  // folder comes last, for a project that already depends on playwright-core.
  module.paths.push(path.join(process.cwd(), "node_modules"));
  try {
    return require("playwright-core");
  } catch {}
  die(`playwright-core not found. Install the pinned version next to this script:\n  npm install --prefix "${__dirname}"`, 2);
}

// Any Chromium an earlier Playwright install left behind, newest first, so a
// version mismatch doesn't force a fresh download.
function cachedChromiums() {
  const os = require("os");
  const roots = [
    path.join(os.homedir(), "Library", "Caches", "ms-playwright"),
    path.join(os.homedir(), ".cache", "ms-playwright"),
    path.join(os.homedir(), "AppData", "Local", "ms-playwright"),
  ];
  const bins = [
    ["chrome-mac-arm64", "Google Chrome for Testing.app", "Contents", "MacOS", "Google Chrome for Testing"],
    ["chrome-mac", "Google Chrome for Testing.app", "Contents", "MacOS", "Google Chrome for Testing"],
    ["chrome-mac", "Chromium.app", "Contents", "MacOS", "Chromium"],
    ["chrome-linux64", "chrome"],
    ["chrome-linux", "chrome"],
    ["chrome-win64", "chrome.exe"],
    ["chrome-win", "chrome.exe"],
  ];
  const found = [];
  for (const root of roots) {
    let dirs = [];
    try {
      dirs = fs.readdirSync(root).filter((d) => /^chromium-\d+$/.test(d));
    } catch {
      continue;
    }
    dirs.sort((a, b) => +b.split("-")[1] - +a.split("-")[1]);
    for (const d of dirs)
      for (const b of bins) {
        const p = path.join(root, d, ...b);
        if (fs.existsSync(p)) found.push(p);
      }
  }
  return found;
}

async function launch(chromium, headed, chrome) {
  const base = { headless: !headed };
  const tries = [];
  if (chrome) tries.push({ ...base, executablePath: path.resolve(chrome) });
  tries.push(base, { ...base, channel: "chrome" });
  for (const p of cachedChromiums()) tries.push({ ...base, executablePath: p });
  const errors = [];
  for (const t of tries) {
    try {
      return await chromium.launch(t);
    } catch (e) {
      errors.push(String(e.message).split("\n")[0]);
    }
  }
  die(
    `Could not start a browser. Install Playwright's Chromium with:\n  node "${path.join(path.dirname(require.resolve("playwright-core")), "cli.js")}" install chromium\nor pass --chrome <path to Chrome or Chromium>.\n` +
      errors.map((e) => "  - " + e).join("\n"),
    2,
  );
}

// ---------------------------------------------------------------- in-page code
// Both functions run inside the page, so they must be self-contained.

function perfObserve() {
  const sel = (el) => {
    const one = (e) => {
      let s = e.tagName.toLowerCase();
      if (e.id) s += "#" + e.id;
      const c = typeof e.className === "string" ? e.className.trim().split(/\s+/).filter(Boolean).slice(0, 2) : [];
      if (c.length) s += "." + c.join(".");
      return s;
    };
    const parts = [];
    for (let e = el; e && e.nodeType === 1 && parts.length < 3 && e !== document.body; e = e.parentElement) parts.unshift(one(e));
    return parts.join(" > ");
  };
  window.__perf = { fcp: null, lcp: null, lcpEl: null, cls: 0, shifts: [], longTasks: 0, longTaskMs: 0 };
  const P = window.__perf;
  const obs = (type, fn) => {
    try {
      new PerformanceObserver((l) => l.getEntries().forEach(fn)).observe({ type, buffered: true });
    } catch {}
  };
  obs("paint", (e) => {
    if (e.name === "first-contentful-paint") P.fcp = e.startTime;
  });
  obs("largest-contentful-paint", (e) => {
    P.lcp = e.startTime;
    P.lcpEl = e.element ? sel(e.element) : null;
  });
  obs("layout-shift", (e) => {
    if (e.hadRecentInput) return;
    P.cls += e.value;
    if (P.shifts.length < 20)
      P.shifts.push({
        t: Math.round(e.startTime),
        value: +e.value.toFixed(4),
        moved: (e.sources || []).map((s) => (s.node && s.node.nodeType === 1 ? sel(s.node) : null)).filter(Boolean).slice(0, 3),
      });
  });
  obs("longtask", (e) => {
    P.longTasks++;
    P.longTaskMs += e.duration;
  });
}

function auditPage({ touch }) {
  const one = (e) => {
    let s = e.tagName.toLowerCase();
    if (e.id) s += "#" + e.id;
    const c = typeof e.className === "string" ? e.className.trim().split(/\s+/).filter(Boolean).slice(0, 2) : [];
    if (c.length) s += "." + c.join(".");
    const t = e.getAttribute("data-testid");
    if (t) s += `[data-testid="${t.slice(0, 40)}"]`;
    return s;
  };
  const sel = (el) => {
    const parts = [];
    for (let e = el; e && e.nodeType === 1 && parts.length < 3 && e !== document.body; e = e.parentElement) parts.unshift(one(e));
    return parts.join(" > ");
  };
  const shown = (el, r) => {
    if (r.width === 0 || r.height === 0) return false;
    const cs = getComputedStyle(el);
    return cs.visibility !== "hidden" && cs.display !== "none" && +cs.opacity !== 0;
  };
  const vw = document.documentElement.clientWidth;
  const vh = window.innerHeight;
  const root = getComputedStyle(document.documentElement);
  const body = getComputedStyle(document.body);
  const clipX = (cs) => ["hidden", "clip", "auto", "scroll"].includes(cs.overflowX);
  const out = {
    viewport: [vw, vh],
    media: { hover: matchMedia("(hover: hover)").matches, coarse: matchMedia("(pointer: coarse)").matches },
    scrollWidth: document.documentElement.scrollWidth,
    overflowMaskedByRoot: ["hidden", "clip"].includes(root.overflowX) || ["hidden", "clip"].includes(body.overflowX),
    overflow: [],
    clippedText: [],
    smallTargets: [],
    smallInputs: [],
    viewportMeta: null,
    oversizedImages: [],
    unsizedImages: 0,
    fixedCover: { fraction: 0, elements: [] },
  };
  const all = Array.from(document.body.querySelectorAll("*")).slice(0, 8000);

  // 1. Horizontal overflow: report the outermost element that pokes out on the
  // right, unless an ancestor below <body> clips it on purpose (a carousel).
  // Run even when the root hides overflow: that only hides the bug.
  if (out.scrollWidth > vw + 1 || out.overflowMaskedByRoot) {
    for (const el of all) {
      const r = el.getBoundingClientRect();
      if (r.right <= vw + 1 || !shown(el, r)) continue;
      if (getComputedStyle(el).position === "fixed") {
        if (r.left >= vw) continue; // off-canvas drawer
        if (r.left <= 1 && r.right >= out.scrollWidth - 1) continue; // stretched by the overflow, not causing it
      }
      let clipped = false;
      for (let p = el.parentElement; p && p !== document.body; p = p.parentElement)
        if (clipX(getComputedStyle(p))) {
          clipped = true;
          break;
        }
      if (clipped) continue;
      const parent = el.parentElement;
      if (parent && parent !== document.body && parent.getBoundingClientRect().right > vw + 1) continue;
      out.overflow.push({ el: sel(el), right: Math.round(r.right), width: Math.round(r.width) });
      if (out.overflow.length >= 10) break;
    }
  }

  // 2. Text cut off without an ellipsis.
  for (const el of all) {
    if (out.clippedText.length >= 10) break;
    const cs = getComputedStyle(el);
    if (!["hidden", "clip"].includes(cs.overflowX) || cs.textOverflow === "ellipsis") continue;
    if (!Array.from(el.childNodes).some((n) => n.nodeType === 3 && n.textContent.trim())) continue;
    if (el.scrollWidth > el.clientWidth + 2 || el.scrollHeight > el.clientHeight + 2) {
      const r = el.getBoundingClientRect();
      if (shown(el, r)) out.clippedText.push({ el: sel(el), shown: [el.clientWidth, el.clientHeight], needs: [el.scrollWidth, el.scrollHeight] });
    }
  }

  // 3. Tap targets (touch only). Under 24px fails WCAG 2.5.8; under 44px is
  // below the platform guidance and easy to miss with a thumb.
  if (touch) {
    const q =
      'a[href], button, input:not([type=hidden]), select, textarea, summary, [role=button], [role=link], [role=tab], [role=checkbox], [role=switch], [role=menuitem], [onclick]';
    for (const el of document.querySelectorAll(q)) {
      let target = el;
      if ((el.type === "checkbox" || el.type === "radio") && el.closest("label")) target = el.closest("label");
      const r = target.getBoundingClientRect();
      if (!shown(target, r)) continue;
      const cs = getComputedStyle(el);
      // A link inside running text is exempt.
      if (el.tagName === "A" && cs.display === "inline" && el.parentElement && el.parentElement.textContent.trim().length > el.textContent.trim().length + 20) continue;
      if (r.width < 44 || r.height < 44)
        out.smallTargets.push({ el: sel(target), size: [Math.round(r.width), Math.round(r.height)], fails24: r.width < 24 || r.height < 24 });
    }
    out.smallTargets.sort((a, b) => a.size[0] * a.size[1] - b.size[0] * b.size[1]);
    out.smallTargetCount = out.smallTargets.length;
    out.smallTargets = out.smallTargets.slice(0, 15);

    // 4. Inputs under 16px make iOS Safari zoom the page on focus.
    for (const el of document.querySelectorAll("input:not([type=hidden]):not([type=checkbox]):not([type=radio]):not([type=range]), textarea, select")) {
      const r = el.getBoundingClientRect();
      const fs = parseFloat(getComputedStyle(el).fontSize);
      if (shown(el, r) && fs < 16) out.smallInputs.push({ el: sel(el), fontSize: fs });
    }
    out.smallInputs = out.smallInputs.slice(0, 10);
  }

  // 5. Viewport meta.
  const vm = document.querySelector('meta[name="viewport"]');
  out.viewportMeta = vm ? vm.getAttribute("content") : null;

  // 6. Images: far bigger than shown (wasted bytes on 3G), or with no size
  // reserved (they push content down when they arrive).
  const dpr = window.devicePixelRatio || 1;
  for (const img of document.images) {
    const r = img.getBoundingClientRect();
    if (!shown(img, r)) continue;
    if (img.naturalWidth > r.width * dpr * 2 && img.naturalWidth - r.width * dpr > 400)
      out.oversizedImages.push({ src: stripQ(img.currentSrc || img.src), natural: [img.naturalWidth, img.naturalHeight], shown: [Math.round(r.width), Math.round(r.height)] });
    const cs = getComputedStyle(img);
    if (!img.getAttribute("width") && !img.getAttribute("height") && cs.aspectRatio === "auto") out.unsizedImages++;
  }
  out.oversizedImages = out.oversizedImages.slice(0, 10);
  function stripQ(u) {
    try {
      const x = new URL(u, location.href);
      return x.protocol === "data:" ? "data: URI" : x.origin + x.pathname;
    } catch {
      return "?";
    }
  }

  // 7. Fixed and sticky bars eating the viewport.
  let covered = 0;
  for (const el of all) {
    const cs = getComputedStyle(el);
    if (cs.position !== "fixed" && cs.position !== "sticky") continue;
    const r = el.getBoundingClientRect();
    if (!shown(el, r) || r.width < vw * 0.5 || r.bottom <= 0 || r.top >= vh) continue;
    let nested = false;
    for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
      const pp = getComputedStyle(p).position;
      if (pp === "fixed" || pp === "sticky") nested = true;
    }
    if (nested) continue;
    const h = Math.min(r.bottom, vh) - Math.max(r.top, 0);
    if (h >= vh * 0.9) continue; // a full-screen overlay is a different finding
    covered += h;
    out.fixedCover.elements.push({ el: sel(el), position: cs.position, height: Math.round(h) });
  }
  out.fixedCover.fraction = +(covered / vh).toFixed(2);
  return out;
}

// ---------------------------------------------------------------- helpers

async function runSteps(page, steps, touch) {
  for (const s of steps) {
    if (s.kind === "wait") await page.waitForTimeout(+s.arg);
    else if (s.kind === "press") await page.keyboard.press(s.arg);
    else if (s.kind === "scroll") await page.locator(s.arg).first().scrollIntoViewIfNeeded();
    else if (s.kind === "click") {
      const loc = page.locator(s.arg).first();
      if (touch) await loc.tap();
      else await loc.click();
    } else if (s.kind === "fill") {
      const i = s.arg.lastIndexOf("::");
      if (i < 0) die(`--fill needs "<css>::<text>", got ${s.arg}`);
      await page.locator(s.arg.slice(0, i)).first().fill(s.arg.slice(i + 2));
    }
    await page.waitForTimeout(400);
  }
}

function watchErrors(page) {
  const errors = { console: [], page: [], failed: [] };
  page.on("console", (m) => m.type() === "error" && errors.console.length < 10 && errors.console.push(m.text().slice(0, 200)));
  page.on("pageerror", (e) => errors.page.length < 10 && errors.page.push(String(e.message).slice(0, 200)));
  page.on("requestfailed", (r) => errors.failed.length < 10 && errors.failed.push(`${stripQuery(r.url())} (${(r.failure() || {}).errorText})`));
  page.on("response", (r) => r.status() >= 400 && errors.failed.length < 10 && errors.failed.push(`${stripQuery(r.url())} (${r.status()})`));
  return errors;
}

async function newContext(browser, w, touch, o) {
  return browser.newContext({
    viewport: { width: w, height: +(o.height || heightFor(w)) },
    isMobile: touch,
    hasTouch: touch,
    deviceScaleFactor: touch ? 2 : 1,
    userAgent: touch ? MOBILE_UA : undefined,
    storageState: o.storageState || undefined,
  });
}

async function settle(page, o) {
  await page.waitForLoadState("networkidle", { timeout: 10000 }).catch(() => {});
  await page.evaluate(() => document.fonts && document.fonts.ready).catch(() => {});
  await page.waitForTimeout(+(o.settle || 1500));
}

// Lay images out in one row on a blank page and screenshot it: a filmstrip or
// a before/after pair without any image library.
async function compose(browser, items, outPath, { title, thumb, max } = {}) {
  const page = await browser.newPage({ viewport: { width: 800, height: 600 } });
  const cells = items
    .map(
      (it) =>
        `<figure><div class="lbl">${esc(it.label)}</div><img src="data:image/png;base64,${fs.readFileSync(it.path).toString("base64")}"></figure>`,
    )
    .join("");
  await page.setContent(`<!doctype html><style>
    body{margin:0;padding:16px;background:#f4f4f5;font:14px/1.3 -apple-system,system-ui,sans-serif;color:#18181b;display:inline-block}
    h1{font-size:15px;margin:0 0 12px;font-weight:600}
    .row{display:flex;gap:12px;align-items:flex-start}
    figure{margin:0;background:#fff;border:1px solid #d4d4d8;border-radius:6px;padding:8px}
    .lbl{font-weight:600;margin-bottom:6px;font-variant-numeric:tabular-nums}
    img{display:block;${thumb ? `width:${thumb}px` : `max-width:${max}px`};height:auto;outline:1px solid #e4e4e7}
  </style>${title ? `<h1>${esc(title)}</h1>` : ""}<div class="row">${cells}</div>`);
  await page.waitForFunction(() => Array.from(document.images).every((i) => i.complete));
  await page.locator("body").screenshot({ path: outPath });
  await page.close();
}
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

// ---------------------------------------------------------------- passes

async function layoutPass(browser, url, w, touch, o, dir) {
  const ctx = await newContext(browser, w, touch, o);
  const page = await ctx.newPage();
  const errors = watchErrors(page);
  const name = `${w}-${touch ? "touch" : "mouse"}`;
  const res = { width: w, touch, errors };
  try {
    await page.goto(url, { waitUntil: "load", timeout: +(o.timeout || 90000) });
    await settle(page, o);
    await runSteps(page, o.steps, touch);
    if (o.selector) {
      res.shot = path.join(dir, `${name}.png`);
      await page.locator(o.selector).first().screenshot({ path: res.shot, scale: "css" });
    } else {
      res.shot = path.join(dir, `${name}.png`);
      await page.screenshot({ path: res.shot, scale: "css" });
      res.full = path.join(dir, `${name}-full.png`);
      await page.screenshot({ path: res.full, scale: "css", fullPage: true });
    }
    res.audit = await page.evaluate(auditPage, { touch });
  } catch (e) {
    res.error = String(e.message).split("\n")[0];
  }
  await ctx.close();
  return res;
}

async function slowPass(browser, url, w, touch, o, dir) {
  const ctx = await newContext(browser, w, touch, o);
  await ctx.addInitScript(perfObserve);
  const page = await ctx.newPage();
  const errors = watchErrors(page);
  const cdp = await ctx.newCDPSession(page);
  const network = o.network || "3g";
  await cdp.send("Network.enable");
  await cdp.send("Network.setCacheDisabled", { cacheDisabled: true });
  if (network !== "none") {
    if (!NETWORK[network]) die(`--network must be 3g, slow4g or none`);
    await cdp.send("Network.emulateNetworkConditions", { offline: false, ...NETWORK[network] });
  }
  if (touch) await cdp.send("Emulation.setCPUThrottlingRate", { rate: 4 });

  const reqs = new Map();
  let bytes = 0;
  cdp.on("Network.responseReceived", (e) => reqs.set(e.requestId, { url: stripQuery(e.response.url), type: e.type, bytes: 0 }));
  cdp.on("Network.loadingFinished", (e) => {
    bytes += e.encodedDataLength;
    const r = reqs.get(e.requestId);
    if (r) r.bytes = e.encodedDataLength;
  });

  const filmDir = path.join(dir, `slow-${w}-${touch ? "touch" : "mouse"}`);
  fs.mkdirSync(filmDir, { recursive: true });
  const res = { width: w, touch, network, cpu: touch ? 4 : 1, errors, frames: [] };
  const timeout = +(o.timeout || 90000);
  const t0 = Date.now();
  let loadedAt = null;
  const nav = page
    .goto(url, { waitUntil: "load", timeout })
    .then(() => (loadedAt = Date.now() - t0))
    .catch((e) => (res.error = String(e.message).split("\n")[0]));

  // A screenshot under CPU throttling can take a second or more, so each frame
  // is labelled with the time it finished, and a slot that has already passed
  // is skipped instead of producing a duplicate.
  for (const t of FILM_TIMES) {
    const due = t * 1000;
    if (due > timeout || res.error) break;
    if (loadedAt != null && due > loadedAt + 2000 && res.frames.length >= 3) break;
    const wait = due - (Date.now() - t0);
    if (wait < -500 && res.frames.length) continue;
    if (wait > 0) await new Promise((r) => setTimeout(r, wait));
    const tmp = path.join(filmDir, `tmp.png`);
    try {
      await page.screenshot({ path: tmp, scale: "css", timeout: 15000 });
      const at = Date.now() - t0;
      const p = path.join(filmDir, `t-${(at / 1000).toFixed(1).padStart(4, "0")}s.png`);
      fs.renameSync(tmp, p);
      res.frames.push({ at, path: p });
    } catch {}
  }
  await nav;
  res.loadMs = loadedAt;
  if (!res.error) {
    await settle(page, o);
    res.settledMs = Date.now() - t0;
    const p = path.join(filmDir, "final.png");
    await page.screenshot({ path: p, scale: "css" });
    res.frames.push({ at: res.settledMs, path: p, final: true });
    res.perf = await page.evaluate(() => {
      const n = performance.getEntriesByType("navigation")[0];
      return { ...window.__perf, dcl: n ? n.domContentLoadedEventEnd : null };
    });
  }
  res.bytes = bytes;
  res.responses = reqs.size;
  res.largest = [...reqs.values()].sort((a, b) => b.bytes - a.bytes).slice(0, 6);
  if (res.frames.length) {
    res.filmstrip = path.join(dir, `slow-${w}-${touch ? "touch" : "mouse"}-filmstrip.png`);
    await compose(
      browser,
      res.frames.map((f) => ({ path: f.path, label: f.final ? `settled ${sec(f.at)}` : sec(f.at) })),
      res.filmstrip,
      { title: `${stripQuery(url)} · ${w}px · ${network} · CPU ${res.cpu}x · cache off`, thumb: Math.min(180, w) },
    );
  }
  await ctx.close();
  return res;
}

// ---------------------------------------------------------------- report

function findingLines(a, touch) {
  const L = [];
  if (!a) return L;
  if (a.overflow.length)
    L.push(
      `**Horizontal overflow**: page is ${a.scrollWidth}px wide in a ${a.viewport[0]}px viewport` +
        (a.overflowMaskedByRoot ? " (hidden by overflow-x on html/body, still clipped)" : "") +
        `. Pokes out: ` + a.overflow.map((x) => `\`${x.el}\` (right edge ${x.right}px)`).join(", "),
    );
  if (a.clippedText.length) L.push(`**Text cut off**: ` + a.clippedText.map((x) => `\`${x.el}\` (${x.shown.join("×")} shown, needs ${x.needs.join("×")})`).join(", "));
  if (touch && a.smallTargetCount)
    L.push(
      `**Small tap targets** (${a.smallTargetCount} under 44px, ${a.smallTargets.filter((x) => x.fails24).length}+ under 24px): ` +
        a.smallTargets.slice(0, 8).map((x) => `\`${x.el}\` ${x.size.join("×")}`).join(", "),
    );
  if (touch && a.smallInputs.length) L.push(`**Inputs under 16px** (iOS zooms on focus): ` + a.smallInputs.map((x) => `\`${x.el}\` ${x.fontSize}px`).join(", "));
  if (a.viewportMeta == null) L.push(`**No viewport meta tag**: phones render the desktop layout zoomed out`);
  else if (/user-scalable\s*=\s*(no|0)|maximum-scale\s*=\s*1(\.0)?\b/.test(a.viewportMeta)) L.push(`**Zoom disabled** by viewport meta: \`${a.viewportMeta}\``);
  if (a.fixedCover.fraction >= 0.25)
    L.push(`**Fixed/sticky bars cover ${Math.round(a.fixedCover.fraction * 100)}% of the viewport**: ` + a.fixedCover.elements.map((x) => `\`${x.el}\` ${x.height}px`).join(", "));
  if (a.oversizedImages.length) L.push(`**Oversized images**: ` + a.oversizedImages.map((x) => `${x.src} ${x.natural.join("×")} shown at ${x.shown.join("×")}`).join(", "));
  if (a.unsizedImages) L.push(`**${a.unsizedImages} image(s) with no reserved size** (shift when they load)`);
  if (touch && (a.media.hover || !a.media.coarse)) L.push(`_Note: touch emulation did not switch media queries (hover: ${a.media.hover}, coarse: ${a.media.coarse})._`);
  return L;
}

function errorLines(e) {
  const L = [];
  if (e.page.length) L.push(`**JS errors**: ` + e.page.map((x) => "`" + x + "`").join("; "));
  if (e.console.length) L.push(`**Console errors**: ` + e.console.slice(0, 5).map((x) => "`" + x + "`").join("; "));
  if (e.failed.length) L.push(`**Failed loads**: ` + e.failed.join(", "));
  return L;
}

function writeReport(out, meta, results) {
  const rel = (p) => (p ? path.relative(out, p) : "—");
  const md = [];
  md.push(`# slow-frontend capture: ${meta.label}`, "");
  md.push(`- URL: ${stripQuery(meta.baseURL)}`, `- Taken: ${meta.at}`, `- Routes: ${meta.routes.join(", ")}`);
  md.push(`- Layout pass: ${meta.widths.join(", ")}px, touch ${meta.touch}, no throttling`);
  md.push(`- Slow pass: ${meta.slowWidths.join(", ")}px, ${meta.network}, cache off, CPU 4x under touch`, "");
  md.push(`Automatic findings are leads, not verdicts: confirm each one in the screenshots.`, "");
  for (const route of meta.routes) {
    const R = results.filter((r) => r.route === route);
    md.push(`## ${route}`, "");
    const lay = R.filter((r) => r.pass === "layout");
    if (lay.length) {
      md.push(`### Layout`, "", `| Width | Input | Screenshot | Full page | Findings |`, `| --- | --- | --- | --- | --- |`);
      for (const r of lay) {
        const n = r.error ? "load failed" : findingLines(r.audit, r.touch).length + errorLines(r.errors).length;
        md.push(`| ${r.width} | ${r.touch ? "touch" : "mouse"} | ${rel(r.shot)} | ${rel(r.full)} | ${n} |`);
      }
      md.push("");
      for (const r of lay) {
        const L = r.error ? [`**Load failed**: ${r.error}`] : [...findingLines(r.audit, r.touch), ...errorLines(r.errors)];
        if (!L.length) continue;
        md.push(`**${r.width}px ${r.touch ? "touch" : "mouse"}**`, "", ...L.map((l) => `- ${l}`), "");
      }
    }
    for (const r of R.filter((r) => r.pass === "slow")) {
      md.push(`### Slow: ${r.width}px ${r.touch ? "touch" : "mouse"}, ${r.network}, CPU ${r.cpu}x`, "");
      if (r.error) md.push(`- **Load failed**: ${r.error}`);
      const p = r.perf || {};
      md.push(`| First content | Largest content | DOM ready | Load | Settled | Total shift | Long tasks | Transferred | Responses |`);
      md.push(`| --- | --- | --- | --- | --- | --- | --- | --- | --- |`);
      md.push(
        `| ${sec(p.fcp)} | ${sec(p.lcp)} | ${sec(p.dcl)} | ${sec(r.loadMs)} | ${sec(r.settledMs)} | ${p.cls != null ? p.cls.toFixed(3) : "—"} | ${p.longTasks ?? "—"} (${p.longTaskMs != null ? Math.round(p.longTaskMs) + " ms" : "—"}) | ${kb(r.bytes)} | ${r.responses} |`,
        "",
      );
      md.push(`- Filmstrip: ${rel(r.filmstrip)}`);
      if (p.lcpEl) md.push(`- Largest content element: \`${p.lcpEl}\``);
      if (p.shifts && p.shifts.length)
        md.push(`- Shifts: ` + p.shifts.slice(0, 6).map((s) => `${sec(s.t)} ${s.value}${s.moved.length ? " (" + s.moved.map((m) => "`" + m + "`").join(", ") + ")" : ""}`).join("; "));
      if (r.largest.length) md.push(`- Largest downloads: ` + r.largest.map((x) => `${x.url} ${kb(x.bytes)}`).join(", "));
      md.push(...errorLines(r.errors).map((l) => `- ${l}`), "");
    }
  }
  fs.writeFileSync(path.join(out, "report.md"), md.join("\n"));
  fs.writeFileSync(path.join(out, "report.json"), JSON.stringify({ meta, results }, null, 2));
}

// ---------------------------------------------------------------- commands

async function cmdRun(o) {
  const baseURL = o._[0] || die("usage: capture.cjs run <baseURL> [options]");
  const routes = (o.routes || "/").split(",").map((s) => s.trim()).filter(Boolean);
  const widths = (o.widths || "320,375,768,1024,1440").split(",").map(Number);
  const slowWidths = (o.slowWidths || "375").split(",").map(Number);
  const mode = o.mode || "both";
  const touchMode = o.touch || "auto";
  const touchFor = (w) => (touchMode === "on" ? true : touchMode === "off" ? false : w < 1024);
  const label = o.label || "baseline";
  const out = path.resolve(o.out || path.join("out", "slow-frontend", label));
  fs.mkdirSync(out, { recursive: true });

  const { chromium } = loadPlaywright();
  const browser = await launch(chromium, o.headed, o.chrome);
  const results = [];
  for (const route of routes) {
    const url = new URL(route, baseURL).href;
    const dir = path.join(out, slug(route));
    fs.mkdirSync(dir, { recursive: true });
    // A rerun into the same folder replaces the screenshots this script wrote there before,
    // so compare never sees stale shots and nobody has to clear the folder by hand.
    for (const file of fs.readdirSync(dir)) if (/^\d+-(touch|mouse)\.png$/.test(file)) fs.unlinkSync(path.join(dir, file));
    if (mode !== "slow")
      for (const w of widths) {
        process.stderr.write(`layout ${route} ${w}px\n`);
        results.push({ route, pass: "layout", ...(await layoutPass(browser, url, w, touchFor(w), o, dir)) });
      }
    if (mode !== "layout")
      for (const w of slowWidths) {
        process.stderr.write(`slow   ${route} ${w}px ${o.network || "3g"}\n`);
        results.push({ route, pass: "slow", ...(await slowPass(browser, url, w, touchFor(w), o, dir)) });
      }
  }
  await browser.close();
  const meta = { label, baseURL, at: new Date().toISOString(), routes, widths, slowWidths, network: o.network || "3g", touch: touchMode, steps: o.steps, selector: o.selector || null };
  writeReport(out, meta, results);
  console.log(path.join(out, "report.md"));
}

// A capture folder stands for its one screenshot: a --selector capture of one
// route at one width. Full-page shots and filmstrip frames are skipped.
function onePng(p) {
  if (!fs.existsSync(p)) die(`not found: ${p}`);
  if (!fs.statSync(p).isDirectory()) return p;
  const found = [];
  for (const route of fs.readdirSync(p)) {
    const dir = path.join(p, route);
    if (!fs.statSync(dir).isDirectory()) continue;
    for (const file of fs.readdirSync(dir)) if (/^\d+-(touch|mouse)\.png$/.test(file)) found.push(path.join(dir, file));
  }
  if (found.length !== 1)
    die(`${p} holds ${found.length} screenshots; pass the PNG files instead:\n` + found.map((x) => "  " + x).join("\n"));
  return found[0];
}

async function cmdCompare(o) {
  const [before, after] = o._;
  if (!before || !after) die("usage: capture.cjs compare <before> <after> [--out <pair.png>] [--title text]");
  const out = path.resolve(o.out || path.join(path.dirname(path.resolve(before)), "compare.png"));
  const pair = [
    { path: onePng(before), label: "Before" },
    { path: onePng(after), label: "After" },
  ];
  const { chromium } = loadPlaywright();
  const browser = await launch(chromium, false, o.chrome);
  fs.mkdirSync(path.dirname(out), { recursive: true });
  await compose(browser, pair, out, { title: o.title, max: 720 });
  await browser.close();
  console.log(out);
}

async function cmdLogin(o) {
  const baseURL = o._[0] || die("usage: capture.cjs login <baseURL> [--storage-state <file>]");
  const file = path.resolve(o.storageState || path.join("out", "slow-frontend", "session.json"));
  fs.mkdirSync(path.dirname(file), { recursive: true });
  const { chromium } = loadPlaywright();
  const browser = await launch(chromium, true, o.chrome);
  const ctx = await browser.newContext();
  const page = await ctx.newPage();
  await page.goto(baseURL);
  console.log(`Sign in in the browser window, then close it. Saving the session to ${file}`);
  const save = () => ctx.storageState({ path: file }).catch(() => {});
  const timer = setInterval(save, 2000);
  await new Promise((r) => page.on("close", r));
  clearInterval(timer);
  await browser.close().catch(() => {});
  console.log(`Saved ${file}`);
}

// --help prints the usage comment at the top of this file.
function help() {
  const lines = fs.readFileSync(__filename, "utf8").split("\n").slice(1);
  const end = lines.findIndex((l) => !l.startsWith("//"));
  console.log(lines.slice(0, end).map((l) => l.slice(l.startsWith("// ") ? 3 : 2)).join("\n"));
}

const o = parseArgs(process.argv.slice(2));
let main;
if (!o.cmd || o.cmd === "--help" || o.cmd === "-h" || o.cmd === "help" || o.help) help();
else if (o.cmd === "run") main = cmdRun(o);
else if (o.cmd === "compare") main = cmdCompare(o);
else if (o.cmd === "login") main = cmdLogin(o);
else die(`unknown command ${o.cmd}: use run, compare or login (see --help)`);
if (main) main.catch((e) => die(e.stack || String(e)));
