// Service status: every service the site's workbook lists, by service area, with its status.
// /api/services gives the list. The last good answer is kept in the browser, so a failed read
// shows older statuses with their age instead of an empty page.

// Service area icons, drawn on a 24-unit grid. A site picks them by name in services.json.
const ICONS = {
  desk: '<path d="M4 14v-2a8 8 0 0 1 16 0v2"/><rect x="2.5" y="13" width="4.5" height="6" rx="1.5"/><rect x="17" y="13" width="4.5" height="6" rx="1.5"/><path d="M19.5 19a3 3 0 0 1-3 2.5H13"/>',
  building: '<rect x="5" y="3" width="14" height="18" rx="1"/><path d="M9 7h.01M15 7h.01M9 11h.01M15 11h.01M10 21v-5h4v5"/>',
  chat: '<path d="M20 4H4a1 1 0 0 0-1 1v11a1 1 0 0 0 1 1h3v4l5-4h8a1 1 0 0 0 1-1V5a1 1 0 0 0-1-1z"/><path d="M7.5 9h9M7.5 12.5h6"/>',
  folder: '<path d="M3 6a1 1 0 0 1 1-1h5l2.5 3H20a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1z"/>',
  laptop: '<rect x="4.5" y="5" width="15" height="10.5" rx="1"/><path d="M2 19h20"/>',
  download: '<path d="M12 3v12M7 10.5l5 5 5-5M4 20h16"/>',
  apps: '<rect x="3.5" y="3.5" width="7" height="7" rx="1"/><rect x="13.5" y="3.5" width="7" height="7" rx="1"/><rect x="3.5" y="13.5" width="7" height="7" rx="1"/><rect x="13.5" y="13.5" width="7" height="7" rx="1"/>',
  screen: '<path d="M3 4h18M4.5 4v11h15V4M12 15v3M8 21l4-3 4 3"/>',
  camera: '<path d="M4 7h3.5L9 4.5h6L16.5 7H20a1 1 0 0 1 1 1v11a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1z"/><circle cx="12" cy="13" r="3.5"/>',
  image: '<rect x="3" y="4" width="18" height="16" rx="1"/><circle cx="8.5" cy="9.5" r="1.5"/><path d="M3.5 18l5.5-5 4 3.5 3-2.5 4.5 4"/>',
  printer: '<path d="M7 8V3h10v5M7 17H4a1 1 0 0 1-1-1V9a1 1 0 0 1 1-1h16a1 1 0 0 1 1 1v7a1 1 0 0 1-1 1h-3"/><rect x="7" y="14" width="10" height="7"/>',
  network: '<path d="M2.5 9.5a14 14 0 0 1 19 0M5.5 13a9.5 9.5 0 0 1 13 0M8.5 16.3a5 5 0 0 1 7 0M12 20h.01"/>',
  person: '<circle cx="12" cy="8" r="4"/><path d="M4.5 21a7.5 7.5 0 0 1 15 0"/>',
  key: '<circle cx="8" cy="15.5" r="4.5"/><path d="M11.3 12.2 20 3.5M16 7.5l3 3"/>',
  shield: '<path d="M12 3l8 3v5.5c0 4.5-3.2 8-8 9.5-4.8-1.5-8-5-8-9.5V6z"/><path d="M8.5 12l2.5 2.5 4.5-5"/>',
  book: '<path d="M12 6.5C10 5 7 4.5 3 4.5v14c4 0 7 .5 9 2 2-1.5 5-2 9-2v-14c-4 0-7 .5-9 2zM12 6.5v14"/>',
  window: '<rect x="3" y="4" width="18" height="16" rx="1"/><path d="M3 9h18M6.5 6.5h.01M9.5 6.5h.01"/>',
  chart: '<path d="M4 3.5V20h16.5M8.5 16v-4M13 16V7.5M17.5 16v-6"/>',
  globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c2.8 2.7 4 5.7 4 9s-1.2 6.3-4 9c-2.8-2.7-4-5.7-4-9s1.2-6.3 4-9z"/>',
  plan: '<rect x="5" y="4.5" width="14" height="16.5" rx="1"/><path d="M9 3h6v3.5H9zM8.5 11h7M8.5 15h5"/>',
};

const RANK = { ok: 0, idle: 1, paused: 2, warn: 3, bad: 4 };
const KEEP = "pulse-services";
const $ = (id) => document.getElementById(id);
let data = null, signature = "", chosen = "";

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

// "wifi" finds "Wi-Fi".
const plain = (text) => text.toLowerCase().replace(/[-.'’]/g, "");
const level = (l) => (l in RANK ? l : "idle");
const all = () => data.groups.flatMap((g) => g.services);
const when = (iso) => new Date(iso).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });

// The labels in use, worst first, each with its level and how many services have it.
function counts(services) {
  const found = new Map();
  for (const { status } of services) {
    const entry = found.get(status.label) ?? { label: status.label, level: level(status.level), n: 0 };
    entry.n += 1;
    found.set(status.label, entry);
  }
  return [...found.values()].sort((a, b) => RANK[b.level] - RANK[a.level]);
}

function headline(list, total) {
  if (list.every((c) => c.level === "ok")) return ["ok", "All services operational"];
  if (list.every((c) => c.level === "idle")) return ["idle", "No statuses posted yet"];
  const sum = (entries) => entries.reduce((n, c) => n + c.n, 0);
  const affected = list.filter((c) => c.level !== "ok" && c.level !== "idle");
  if (affected.length) return [affected[0].level, `${sum(affected)} of ${total} services affected`];
  return ["idle", `${sum(list.filter((c) => c.level === "idle"))} of ${total} services have no known status`];
}

function filter() {
  const words = plain($("search").value).split(/\s+/).filter(Boolean);
  let shown = 0;
  for (const area of $("areas").children) {
    let any = false;
    for (const row of area.querySelectorAll(".service")) {
      row.hidden = !(words.every((w) => row.dataset.text.includes(w)) && (!chosen || row.dataset.status === chosen));
      if (!row.hidden) { any = true; shown += 1; }
    }
    area.hidden = !any;
  }
  $("none").hidden = shown > 0;
  for (const b of $("filters").children) b.setAttribute("aria-pressed", String(b.dataset.status === chosen));
}

function render() {
  const services = all();
  const list = counts(services);
  const [state, title] = headline(list, services.length);
  $("overall").className = `overall card ${state}`;
  $("overall-title").textContent = title;

  if (chosen && !list.some((c) => c.label === chosen)) chosen = "";
  $("filters").replaceChildren(...(list.length > 1 ? list : []).map((c) => {
    const b = el("button", `chip ${c.level}`, c.label);
    b.type = "button";
    b.dataset.status = c.label;
    b.append(el("span", null, String(c.n)));
    b.addEventListener("click", () => { chosen = chosen === c.label ? "" : c.label; filter(); });
    return b;
  }));

  $("areas").replaceChildren(...data.groups.map((g) => {
    const card = el("section", "area card");
    const ul = el("ul");
    for (const s of g.services) {
      const li = el("li", "service");
      li.dataset.text = plain([g.name, s.name, s.about, s.status.label].join(" "));
      li.dataset.status = s.status.label;
      li.append(el("span", "name", s.name), el("span", `chip ${level(s.status.level)}`, s.status.label));
      if (s.about) li.append(el("span", "about fine", s.about));
      ul.append(li);
    }
    const heading = el("h2");
    if (Object.hasOwn(ICONS, g.icon ?? "")) {
      const icon = el("span", "icon");
      icon.setAttribute("aria-hidden", "true");
      icon.innerHTML = `<svg viewBox="0 0 24 24">${ICONS[g.icon]}</svg>`;
      heading.append(icon);
    }
    heading.append(el("span", null, g.name));
    card.append(heading, ul);
    return card;
  }));

  $("banner").hidden = !data.banner;
  $("banner").textContent = data.banner || "";

  const meanings = (data.statuses || []).filter((s) => s.about);
  $("meanings").hidden = !meanings.length;
  $("meanings-list").replaceChildren(...meanings.flatMap((s) => {
    const dt = el("dt");
    dt.append(el("span", `chip ${level(s.level)}`, s.label));
    return [dt, el("dd", null, s.about)];
  }));
  $("foot").hidden = !data.note;
  $("foot").textContent = data.note || "";
  filter();
}

function show(next) {
  data = next;
  const now = JSON.stringify([next.groups, next.statuses, next.note, next.banner]);
  if (now !== signature) { signature = now; render(); }
  $("updated").textContent = next.modified ? `Statuses last edited ${when(next.modified)}` : "";
}

function notice(text, link) {
  const box = $("notice");
  box.hidden = !text;
  box.replaceChildren(text || "");
  if (!link) return;
  const a = el("a", null, link);
  a.href = location.href;
  // A sign-in page refuses to open inside another page, so an embedded one gets its own tab.
  if (window.top !== window.self) { a.href = "/"; a.target = "_blank"; a.rel = "noopener"; }
  box.append(" ", a);
}

async function load() {
  let answer;
  try {
    answer = await fetch("/api/services", { cache: "no-store", redirect: "manual" });
    if (answer.type === "opaqueredirect" || answer.status === 401) {
      notice("Your sign-in has expired.", "Sign in again");
      if (!data) $("overall-title").textContent = "Sign in to see service statuses";
      return;
    }
    if (!answer.ok) throw new Error(`HTTP ${answer.status}`);
    const next = await answer.json();
    show(next);
    try { localStorage.setItem(KEEP, JSON.stringify(next)); } catch { /* private browsing */ }
    notice(next.stale ? `These statuses could not be refreshed. They were last checked ${when(next.checked)}.` : "");
  } catch (error) {
    console.error(error);
    if (!data) {
      try { const kept = JSON.parse(localStorage.getItem(KEEP)); if (kept?.groups) show(kept); } catch { /* none kept */ }
    }
    if (data) notice(`Current statuses are unavailable. These were last checked ${when(data.checked)}.`);
    else $("overall-title").textContent = "Service statuses are unavailable right now";
  }
}

$("search").addEventListener("input", filter);
(async () => {
  const site = await fetch("/hub/site.json").then((r) => (r.ok ? r.json() : {})).catch(() => ({}));
  await Pulse.shell({ current: "services", compact: true, title: site.title || "Service Status", hideOverview: true });
  Pulse.poll(load, 10000);
})();
Pulse.masonry($("areas"));
