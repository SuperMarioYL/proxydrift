#!/usr/bin/env node
/* Capture the terminal and report.html frames for assets/proxydrift-demo.gif.

Driven by scripts/record-demo.sh.  Reads a JSON spec (produced by
record_demo.py) with a list of frames; for each terminal frame it renders a
dark terminal page and for each report frame it scrolls the real report.html
to the requested element and takes a 1000x484 viewport screenshot.

Requires Playwright for Node.js (the script only depends on the global or
NODE_PATH-visible `playwright` package).  Chromium is launched headless.
*/

const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");

const TERMINAL_STYLE = `
html, body { margin: 0; padding: 0; background: %BG%; overflow: hidden; }
body { position: relative; width: %W%px; height: %H%px; }
.bar { position: absolute; left: 17px; top: 12px; display: flex; gap: 8px; }
.dot { width: 14px; height: 14px; border-radius: 50%; border: 1.5px solid #555a66; box-sizing: border-box; }
pre {
  position: absolute; left: 10px; top: 42px; margin: 0; width: %PREW%px;
  font-family: ui-monospace, "SF Mono", Menlo, Monaco, "PingFang SC",
    "Hiragino Sans GB", "Noto Sans CJK SC", monospace;
  font-size: %FS%px; line-height: %LH%px; color: #e6e6ea;
  white-space: pre-wrap; word-break: normal; overflow-wrap: break-word;
}
.prompt { color: #a3be8c; }
.cursor { display: inline-block; width: 8px; height: 15px; background: #d8d8dc; vertical-align: -2px; }
`;

function escapeHtml(text) {
  return text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function terminalHtml(text, cursor, spec) {
  const style = TERMINAL_STYLE
    .replaceAll("%BG%", spec.background)
    .replaceAll("%W%", String(spec.width))
    .replaceAll("%H%", String(spec.height))
    .replaceAll("%PREW%", String(spec.width - 20))
    .replaceAll("%FS%", String(spec.fontSize))
    .replaceAll("%LH%", String(spec.lineHeight));
  const body = escapeHtml(text).replace(/(^|\n)&gt;/g, '$1<span class="prompt">&gt;</span>');
  const cursorMarkup = cursor ? '<span class="cursor"></span>' : "";
  return `<!doctype html><html><head><meta charset="utf-8"><style>${style}</style></head>`
    + `<body><div class="bar"><span class="dot"></span><span class="dot"></span><span class="dot"></span></div>`
    + `<pre>${body}${cursorMarkup}</pre></body></html>`;
}

async function main() {
  const [, , specPath, outDir] = process.argv;
  if (!specPath || !outDir) {
    console.error("usage: capture_demo.js <spec.json> <out-dir>");
    process.exit(2);
  }
  const spec = JSON.parse(fs.readFileSync(specPath, "utf8"));
  fs.mkdirSync(outDir, { recursive: true });

  const browser = await chromium.launch();
  try {
    const terminal = spec.terminal;
    const termPage = await browser.newPage({
      viewport: { width: terminal.width, height: terminal.height },
      deviceScaleFactor: 1,
    });

    const report = spec.report;
    const reportPage = await browser.newPage({
      viewport: { width: report.width, height: report.height },
      deviceScaleFactor: 1,
    });
    await reportPage.goto("file://" + report.file);
    await reportPage.waitForLoadState("load");
    await reportPage.evaluate(() => document.fonts.ready);
    await reportPage.waitForFunction(() =>
      Array.from(document.images).every((img) => img.complete && img.naturalWidth > 0)
    );

    for (let i = 0; i < spec.frames.length; i += 1) {
      const frame = spec.frames[i];
      const name = `frame-${String(i).padStart(3, "0")}.png`;
      const target = path.join(outDir, name);
      if (frame.kind === "terminal") {
        await termPage.setContent(terminalHtml(frame.text, frame.cursor, terminal));
        await termPage.evaluate(() => document.fonts.ready);
        await termPage.screenshot({ path: target });
      } else if (frame.kind === "report") {
        await reportPage.evaluate(({ selector, offset, bottom, top }) => {
          let y = 0;
          if (bottom) {
            y = document.documentElement.scrollHeight;
          } else if (top !== undefined) {
            y = top;
          } else if (selector) {
            const el = document.querySelector(selector);
            if (!el) throw new Error("missing report selector: " + selector);
            const rect = el.getBoundingClientRect();
            y = window.scrollY + rect.top + (offset || 0);
          }
          window.scrollTo(0, Math.max(0, y));
        }, frame);
        await reportPage.waitForTimeout(60);
        await reportPage.screenshot({ path: target });
      } else {
        throw new Error("unknown frame kind: " + frame.kind);
      }
    }
  } finally {
    await browser.close();
  }
}

main().catch((err) => {
  console.error(err && err.stack ? err.stack : err);
  process.exit(1);
});
