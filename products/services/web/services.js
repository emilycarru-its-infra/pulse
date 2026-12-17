// Service status: every service the site's workbook lists, by service area, with its status.
// /api/services gives the list. The last good answer is kept in the browser, so a failed read
// shows older statuses with their age instead of an empty page.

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

  // Every configured status has a filter, worst first, even when no service has it now.
  const filters = (data.statuses || []).map((s) => ({
    label: s.label, level: level(s.level), n: list.find((c) => c.label === s.label)?.n ?? 0 })).reverse();
  filters.push(...list.filter((c) => !filters.some((f) => f.label === c.label)));
  if (chosen && !filters.some((c) => c.label === chosen)) chosen = "";
  const focused = document.activeElement?.closest?.("#filters button")?.dataset.status;
  $("filters").replaceChildren(...filters.map((c) => {
    const b = el("button", `chip ${c.level}`, c.label);
    b.type = "button";
    b.dataset.status = c.label;
    b.append(el("span", null, String(c.n)));
    b.addEventListener("click", () => { chosen = chosen === c.label ? "" : c.label; filter(); });
    return b;
  }));
  if (focused) [...$("filters").children].find((b) => b.dataset.status === focused)?.focus();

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
    const heading = el("h2", "area-heading");
    heading.append(...Pulse.areaIcon(g.icon), el("span", null, g.name));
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
  // A site can keep a draft on another of its host names: { "hosts": { "draft.example.org": "/draft/" } }.
  const draft = site.hosts?.[location.hostname];
  if (draft && draft !== location.pathname) { location.replace(draft); return; }
  await Pulse.shell({ current: "services", compact: true, title: site.title || "Service Status", hideOverview: true });
  Pulse.poll(load, 10000);
})();
Pulse.masonry($("areas"));
