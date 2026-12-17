// Writes src/webparts/serviceStatus/generated/ui.ts: the services page's own markup, styles and
// script, ready to draw inside a SharePoint page.
//
//   node build-ui.mjs <settings.json> <tokens.css> [version]
//
// settings.json: { "resource": the API's application ID URI, "endpoint": its /api/embedded address,
// "page": the full status page }. They are fixed in the package and are not web part properties, so
// an editor of a SharePoint page cannot have a person's token sent somewhere else. version, as
// 1.2.3.4, is the package's.

import { mkdirSync, readFileSync, writeFileSync } from "node:fs";

const [settingsFile, tokensFile, version] = process.argv.slice(2);
const at = (path) => new URL(path, import.meta.url);
const read = (path) => readFileSync(at(path), "utf8");
const settings = JSON.parse(readFileSync(settingsFile, "utf8"));
for (const key of ["resource", "endpoint", "page"]) if (!settings[key]) throw new Error(`settings.json has no ${key}`);

const DARK = ":host([data-dark])";
const DARK_MEDIA = "@media (prefers-color-scheme: dark)";
const strip = (css) => css.replace(/\/\*[\s\S]*?\*\//g, "");

// The SharePoint page decides light or dark, not the device, so the dark rules hang on an attribute.
function darken(css) {
  let out = "", rest = css;
  for (let at = rest.indexOf(DARK_MEDIA); at >= 0; at = rest.indexOf(DARK_MEDIA)) {
    const open = rest.indexOf("{", at);
    let end = open + 1;
    for (let depth = 1; depth; end += 1) depth += { "{": 1, "}": -1 }[rest[end]] ?? 0;
    const rules = rest.slice(open + 1, end - 1).replace(/([^{}]+)\{/g, (_, selectors) =>
      `${selectors.split(",").map((s) => (s.trim() === ":root" ? DARK : `${DARK} ${s.trim()}`)).join(", ")} {`);
    out += rest.slice(0, at) + rules;
    rest = rest.slice(end);
  }
  return out + rest;
}

const css = darken(strip([readFileSync(tokensFile, "utf8"), read("../../../core/web/base.css"),
  read("../../../core/web/service-areas.css"), read("../web/services.css")].join("\n")))
  .replace(/:root/g, ":host").replace("html, body", ".status").replace(/main\.doc/g, ".doc")
  .replace("color-scheme: light dark", "color-scheme: light")
  + `\n${DARK} { color-scheme: dark; }\n.status { background: transparent; }\n`;

const main = /<main class="doc">([\s\S]*?)<\/main>/.exec(read("../web/index.html"))[1];
const markup = `<div class="status embedded"><div class="doc product-page">${main.replace('href="/"', `href="${settings.page}"`)}</div></div>`;
const script = ["../../../core/web/masonry.js", "../../../core/web/service-areas.js", "../web/service-list.js"].map(read).join("\n");

const mount = `
// Whether the page behind the web part is dark.
function dark(node) {
  for (let e = node; e; e = e.parentElement) {
    const [r, g, b, a = 1] = (getComputedStyle(e).backgroundColor.match(/[\\d.]+/g) || [0, 0, 0, 0]).map(Number);
    if (a > 0.5) return 0.299 * r + 0.587 * g + 0.114 * b < 128;
  }
  return false;
}

export function mount(root: ShadowRoot, read: () => Promise<Response>): () => void {
  const style = document.createElement("style");
  style.textContent = css;
  const body = document.createElement("div");
  body.innerHTML = markup;
  root.replaceChildren(style, body);
  const refresh = Pulse.serviceList({ root, read, signIn: { href: settings.page, target: "_blank", rel: "noopener" } });
  const tick = () => { root.host.toggleAttribute("data-dark", dark(root.host)); if (!document.hidden) refresh(); };
  const timer = setInterval(tick, 10000);
  document.addEventListener("visibilitychange", tick);
  tick();
  return () => { clearInterval(timer); document.removeEventListener("visibilitychange", tick); };
}
`;

mkdirSync(at("src/webparts/serviceStatus/generated/"), { recursive: true });
writeFileSync(at("src/webparts/serviceStatus/generated/ui.ts"), `/* eslint-disable */
// @ts-nocheck
// Written by build-ui.mjs. Do not edit.
declare const Pulse: any;
${script}
export const settings: { resource: string; endpoint: string; page: string } = ${JSON.stringify(settings)};
const css = ${JSON.stringify(css)};
const markup = ${JSON.stringify(markup)};
${mount}`);

if (version) {
  const file = at("config/package-solution.json");
  const solution = JSON.parse(readFileSync(file, "utf8"));
  solution.solution.version = version;
  for (const feature of solution.solution.features) feature.version = version;
  writeFileSync(file, `${JSON.stringify(solution, null, 2)}\n`);
}
