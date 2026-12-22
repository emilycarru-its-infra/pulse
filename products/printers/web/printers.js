const NS = "http://www.w3.org/2000/svg";
const WORD = { ready: "Ready", printing: "Printing", attention: "Needs attention", error: "Stopped",
  offline: "Not responding", unknown: "No recent report" };
const ORDER = ["ready", "printing", "attention", "error", "offline", "unknown"];
// States that are a problem worth sorting first: a printer stopped, gone, or not heard from.
const TROUBLE = ["error", "offline", "attention", "unknown"];
const SEVERITY = { ready: 0, printing: 1, unknown: 2, attention: 3, offline: 4, error: 5 };
const WORKING = new Set(["ready", "printing"]);
const SIZE = 44; // a printer's square on the plan, in plan pixels

const state = { floor: null, audience: "public", mode: "map", picked: null, printer: null, hover: null, status: null, drawn: null };
const phone = window.matchMedia("(max-width: 700px)");
const svg = document.getElementById("map");
const content = document.getElementById("content");
const vp = Pulse.viewport(svg, content, {
  onChange: (k) => {
    document.getElementById("zoom-level").textContent = `${Math.round(k * 100)}%`;
    svg.classList.toggle("far", k < 0.45);
    placeBadges(k);
  },
});

const dark = window.matchMedia("(prefers-color-scheme: dark)");
const tintPlan = () => {
  for (const plan of document.querySelectorAll(".floormap .plan")) {
    if (dark.matches) plan.setAttribute("filter", `url(#${plan.dataset.lightFilter || "plan-light"})`);
    else plan.removeAttribute("filter");
  }
};
dark.addEventListener("change", tintPlan);
phone.addEventListener("change", () => { state.cameraFloor = undefined; render(); });

const el = (name, attrs = {}, parent) => {
  const node = document.createElementNS(NS, name);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  parent?.append(node);
  return node;
};
const audienceOf = (p) => p.audience === "students" ? "public" : p.audience;
const printerName = (p) => p.name.replace(/\bstudents?\b/gi, "Public");
const shown = (p) => state.audience === "all" || audienceOf(p) === state.audience;
const PRINTER_PATH = "M6 9V3h12v6M6 17H4a2 2 0 0 1-2-2v-4a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v4a2 2 0 0 1-2 2h-2M6 14h12v7H6zM17 12h2";
const printerIcon = () => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${PRINTER_PATH}"/></svg>`;
function drawPrinterIcon(parent, size) {
  const icon = el("svg", { x: -size / 2, y: -size / 2, width: size, height: size, viewBox: "0 0 24 24", class: "printer-symbol", "aria-hidden": "true" }, parent);
  el("path", { d: PRINTER_PATH }, icon);
}
const kindWord = (p) => (p.inkjet ? "Large-format inkjet" : p.colour ? "Colour laser" : "Black-and-white laser");
// A room's name from the inventory location ("R101 - Print Room" is "Print Room").
const placeName = (p) => p.location.replace(/^\S+\s*-\s*/, "").trim() || p.location;

// Rooms: every printer in one room shares a badge, a drawer and a list card.
function rooms() {
  const map = new Map();
  for (const p of state.status.printers) {
    if (!shown(p)) continue;
    const id = `${p.floor ?? "x"}-${p.room}`;
    if (!map.has(id)) map.set(id, { id, room: p.room, floor: p.floor ?? null, name: placeName(p), printers: [] });
    map.get(id).printers.push(p);
  }
  return [...map.values()];
}
const working = (ps) => ps.filter((p) => WORKING.has(p.state)).length;
const countsOf = (ps) => Object.fromEntries(ORDER.map((k) => [k, ps.filter((p) => p.state === k).length]));
const countsLine = (c) => ["printing", "attention", "error", "offline", "unknown"]
  .filter((k) => c[k]).map((k) => `<b>${c[k]}</b> ${WORD[k].toLowerCase()}`).join(" · ") || "Every printer is ready";

function printerURL(extra = {}) {
  return Pulse.linkURL({ view: state.mode, floor: state.floor, room: state.picked, printer: state.printer, audience: state.audience, ...extra }, true);
}
function recordView(push = true) {
  const url = printerURL();
  if (url !== location.href) history[push ? "pushState" : "replaceState"](null, "", url);
}
function readView() {
  const params = new URLSearchParams(location.hash.slice(1));
  state.mode = params.get("view") === "list" ? "list" : "map";
  state.floor = params.get("floor"); state.picked = params.get("room"); state.printer = params.get("printer");
  const audience = params.get("audience") === "students" ? "public" : params.get("audience");
  state.audience = ["public", "staff", "all"].includes(audience) ? audience : "public";
  state.drawn = null;
  for (const [id, value] of [["mode", state.mode], ["audience", state.audience]]) for (const b of document.querySelectorAll(`#${id} button`)) b.setAttribute("aria-pressed", String(b.dataset.v === value));
}
window.addEventListener("popstate", () => { readView(); if (state.status) { render(); if (state.picked && state.mode === "map") pick(state.picked, state.printer, true, false); } });
window.addEventListener("hashchange", () => { if (location.href !== printerURL()) { readView(); if (state.status) render(); } });

function renderFloors() {
  const tabs = document.getElementById("floors");
  const all = rooms();
  tabs.replaceChildren(...state.status.floors.map((f) => {
    const ps = all.filter((r) => !f.id || r.floor === f.id).flatMap((r) => r.printers);
    const b = document.createElement("button");
    b.type = "button";
    b.role = "tab";
    b.dataset.id = f.id ?? "";
    b.setAttribute("aria-selected", String(f.id === state.floor));
    const name = f.name.replace(/ Floor$/, '<span class="word"> Floor</span>');
    b.innerHTML = `${name}<small>${working(ps)}<span class="tight"> ready</span><span class="word"> of ${ps.length}</span></small>`;
    return b;
  }));
}

// A room's printers sit side by side, centred on the room's label point.
function layout(room) {
  const ps = room.printers.filter((p) => "x" in p);
  const gap = SIZE * 1.25;
  const cols = Math.min(ps.length, 3);
  return ps.map((p, i) => ({
    p,
    x: p.x + ((i % cols) - (cols - 1) / 2) * gap,
    y: p.y + Math.floor(i / cols) * gap,
  }));
}

function campusLayout() {
  const width = Math.max(...state.status.floors.map(f => f.width));
  const height = Math.max(...state.status.floors.map(f => f.height));
  const gap = width * 0.04, header = width * 0.055;
  const frames = state.status.floors.map((floor, i) => ({ floor,
    x: (i % 2) * (width + gap), y: Math.floor(i / 2) * (height + header + gap),
    w: width, h: height + header, header,
  }));
  return { frames, bounds: {x: 0, y: 0, w: width * 2 + gap, h: (height + header) * Math.ceil(frames.length / 2) + gap} };
}

// All plans stay in one world. The existing viewport animates the camera between
// floor rectangles, preserving pan/zoom gestures and reduced-motion preferences.
function renderCampus() {
  const { frames, bounds } = campusLayout();
  const all = rooms();
  content.replaceChildren();
  for (const frame of frames) {
    const { floor, x, y, w, h, header } = frame;
    const group = el("g", {class: "campus-floor", transform: `translate(${x},${y})`, "data-floor": floor.id}, content);
    el("rect", {width: w, height: h, rx: 12, class: "campus-floor-border"}, group);
    const title = el("g", {class: "campus-floor-heading", tabindex: 0, role: "button", "aria-label": `${floor.name}. Zoom in or out.`, "data-floor": floor.id}, group);
    el("rect", {width: w, height: header, fill: "transparent"}, title);
    el("text", {x: header * 0.3, y: header * 0.65, "font-size": header * 0.42}, title).textContent = floor.name;
    const floorRooms = all.filter(r => r.floor === floor.id);
    const printers = floorRooms.flatMap(r => r.printers);
    el("text", {x: w - header * 0.3, y: header * 0.65, "font-size": header * 0.3, "text-anchor": "end"}, title).textContent = `${working(printers)} of ${printers.length} ready`;
    const plan = el("g", {transform: `translate(${(w-floor.width)/2},${header})`}, group);
    el("image", {href: `catalog/${floor.plan}`, width: floor.width, height: floor.height, class: "plan"}, plan);
    const size = w * 0.03;
    for (const room of floorRooms) {
      const spot = room.printers.find(p => Number.isFinite(p.x) && Number.isFinite(p.y));
      if (!spot) continue;
      const worst = [...room.printers].sort((a,b) => SEVERITY[b.state]-SEVERITY[a.state])[0];
      const marker = el("g", {class: `overview-marker ${worst.state}${state.picked === room.id ? " picked" : ""}`, transform: `translate(${spot.x},${spot.y})`, tabindex: 0, role: "button", "data-id": room.id,
        "aria-label": `${room.name}: ${working(room.printers)} of ${room.printers.length} ready. Open room details.`}, plan);
      el("title", {}, marker).textContent = `${room.name}: ${working(room.printers)} of ${room.printers.length} ready`;
      el("rect", {x: -size/2, y: -size/2, width: size, height: size, rx: size*0.14, class: `printer ${worst.state}`}, marker);
      drawPrinterIcon(marker, size * 0.65);
      if (room.printers.length > 1) {
        el("circle", {cx: size*0.42, cy: -size*0.42, r: size*0.25, class: "overview-count"}, marker);
        el("text", {x: size*0.42, y: -size*0.42, "font-size": size*0.3, class: "overview-count-label"}, marker).textContent = room.printers.length;
      }
      el("text", {x: 0, y: size*0.85, "font-size": size*0.34, class: "overview-room-label"}, marker).textContent = room.room;
    }
  }
  tintPlan();
  const other = document.getElementById("floor-overview");
  const unmapped = all.filter(r => !r.floor || !r.printers.some(p => Number.isFinite(p.x) && Number.isFinite(p.y)));
  other.replaceChildren(...unmapped.map(room => {
    const b = document.createElement("button"); b.type = "button";
    b.textContent = `${room.name} · ${working(room.printers)} of ${room.printers.length} ready`;
    b.onclick = () => pick(room.id, null, false); return b;
  }));
  other.hidden = !unmapped.length;
  if (state.cameraFloor === undefined) vp.setHome(bounds);
  if (state.cameraFloor !== state.floor) {
    const target = frames.find(f => f.floor.id === state.floor) || bounds;
    const animate = state.cameraFloor !== undefined;
    state.cameraFloor = state.floor;
    requestAnimationFrame(() => { vp.touch(); vp.frameRect(target, animate); });
  }
}

// Room labels keep one size on screen whatever the zoom; one that would cover another is hidden.
function placeBadges(k = vp.k) {
  const placed = [];
  const badges = [...content.querySelectorAll(".badge")].sort((a, b) => b.dataset.seats - a.dataset.seats);
  for (const b of badges) {
    b.setAttribute("transform", `translate(${b.dataset.x},${b.dataset.y}) scale(${1 / k})`);
    const w = +b.dataset.w, h = +b.dataset.h;
    const box = { x: b.dataset.x * k, y: b.dataset.y * k - h, w, h };
    const clash = placed.some((o) => box.x < o.x + o.w && o.x < box.x + box.w && box.y < o.y + o.h && o.y < box.y + box.h);
    b.style.display = clash ? "none" : "";
    if (!clash) placed.push(box);
  }
}

function openBadges() {
  for (const b of content.querySelectorAll(".badge")) {
    const open = b.dataset.id === state.hover || b.dataset.id === state.picked;
    b.classList.toggle("open", open);
    if (open) b.parentNode.append(b);
  }
}

function homeFor(floor) {
  const spots = rooms().filter((r) => r.floor === floor.id).flatMap(layout);
  if (!phone.matches || !spots.length) return { x: 0, y: 0, w: floor.width, h: floor.height };
  const x0 = Math.min(...spots.map((s) => s.x)), y0 = Math.min(...spots.map((s) => s.y));
  const x1 = Math.max(...spots.map((s) => s.x)), y1 = Math.max(...spots.map((s) => s.y));
  const m = Math.max(x1 - x0, y1 - y0) * 0.08 + SIZE * 2;
  return { x: x0 - m, y: y0 - m, w: x1 - x0 + m * 2, h: y1 - y0 + m * 2 };
}

// Printer details keep installation identities out of the public presentation.
function printerRow(p) {
  const row = document.createElement("div");
  row.className = `printer-row${state.printer === p.id ? " picked" : ""}`;
  row.dataset.printer = p.id;
  row.innerHTML = `<span class="ptag ${p.state}"></span><div class="body">
      <p class="pname"></p><p class="meta"></p><p class="what ${p.state}"></p>
      <div class="levels"></div><p class="meta stats"></p></div>`;
  row.querySelector(".ptag").innerHTML = printerIcon();
  row.querySelector(".ptag").setAttribute("aria-hidden", "true");
  const title = row.querySelector(".pname"); title.textContent = printerName(p);
  title.classList.add("share-heading", "share-scope");
  const room = rooms().find((r) => r.printers.some((item) => item.id === p.id));
  title.append(Pulse.copyLink(() => printerURL({ view: room?.floor ? "map" : "list", floor: room?.floor, room: room?.id, printer: p.id }), printerName(p)));
  row.querySelector(".meta").textContent = `${p.model} · ${kindWord(p)} · ${audienceOf(p) === "public" ? "Public" : "Staff"}`;
  const what = row.querySelector(".what");
  what.textContent = p.detail && p.detail !== WORD[p.state] ? `${WORD[p.state]}: ${p.detail}` : WORD[p.state];
  if ((p.state === "offline" || p.state === "unknown") && p.lastSeen) what.textContent += `, last heard ${Pulse.ago(p.lastSeen)}`;
  for (const warning of p.warnings ?? []) {
    if (warning === p.detail) continue;
    const message = document.createElement("span"); message.className = "attention";
    message.style.display = "block"; message.textContent = warning; what.append(message);
  }
  const measurements = row.querySelector(".levels");
  measurements.className = "measurements";
  const section = (name, kind, values) => {
    const group = document.createElement("section"); group.className = "measurement-section";
    const heading = document.createElement("h4");
    heading.innerHTML = measurementIcon(kind);
    const label = document.createElement("span"); label.textContent = name; heading.append(label);
    const grid = document.createElement("div"); grid.className = "measurement-grid";
    grid.replaceChildren(...values);
    if (!values.length) {
      const missing = document.createElement("p"); missing.className = "level-unavailable";
      missing.textContent = `${name}: not reported`; grid.append(missing);
    }
    group.append(heading, grid); measurements.append(group); return grid;
  };
  section(p.inkjet ? "Ink" : "Toner", "ink", (p.supplies ?? []).map((item, i) =>
    level(item, String(item.name ?? "").replace(/\s*(toner|ink)\s*$/i, "").trim() || `Cartridge ${i + 1}`)));
  section("Paper", "paper", (p.trays ?? []).map(item =>
    level({...item, paper: true}, String(item.name ?? "Paper").replace(/^Tray\s+/i, "Paper "))));
  if (p.receptacles?.length || p.alerts?.length) {
    const extras = section("Other", "other", (p.receptacles ?? []).map(item => level(item)));
    if (p.alerts?.length) {
      const entry = document.createElement("p"); entry.className = "meta device-alerts";
      entry.textContent = `Device alert entries: ${p.alerts.map(a => a.code).join(", ")}. Entries can include past events.`;
      extras.append(entry);
    }
  }
  // Groups have independent clocks: the oldest observation is the conservative shared age.
  const clocks = ["supplies", "trays", "receptacles", "alerts"]
    .filter(field => Number.isFinite(Date.parse(p[`${field}LastSeen`])));
  if (clocks.length) {
    const oldest = clocks.map(field => p[`${field}LastSeen`]).sort((a,b) => Date.parse(a) - Date.parse(b))[0];
    const checked = document.createElement("p"); checked.className = "level-unavailable checked";
    checked.textContent = `Checked ${Pulse.ago(oldest)}${clocks.some(field => p[`${field}Stale`]) ? " · reading expired" : ""}`;
    checked.title = "Oldest observation across supplies, paper and other device information";
    measurements.append(checked);
  }
  const stats = [[p.queue, "waiting"], [p.jobsToday, "jobs today"], [p.pagesToday, "pages today"]]
    .filter(([n]) => n != null).map(([n, words]) => `<b>${n}</b> ${words}`);
  row.querySelector(".stats").innerHTML = stats.join(" · ");
  row.querySelector(".stats").hidden = !stats.length;
  return row;
}

function measurementIcon(kind) {
  const paths = {ink: 'M12 3C9 7 5 11 5 15a7 7 0 0 0 14 0c0-4-4-8-7-12Z',
    paper: 'M7 3h8l4 4v14H7Z M15 3v5h4 M4 6v15 M10 12h6 M10 16h6',
    other: 'M4 7h16v14H4Z M3 3h18v4H3Z M9 11h6'};
  return `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><path d="${paths[kind]}"/></svg>`;
}

function level(s, displayName = null) {
  const div = document.createElement("div");
  div.className = "level";
  const known = typeof s.level === "number" && Number.isFinite(s.level) && s.level >= 0 && s.level <= 100;
  const name = String(s.name ?? (s.paper ? "Paper" : "Supply"));
  const percent = known ? (s.level > 0 && s.level < 1 ? "<1%" : `${Math.round(s.level * 10) / 10}%`) : null;
  const value = known ? `${percent}${s.capacity === "remaining" ? " capacity remaining" : ""}`
    : s.paper && s.state === "empty" ? "Empty"
    : s.paper && s.state === "some_remaining" ? "Paper present · level unavailable" : "Not reported";
  const label = document.createElement("span"); label.textContent = `${displayName ?? name}: ${value}`; div.append(label);
  if (known) {
    const channel = name.toLowerCase().replace(/^(photo|matte) /, "").replace(/ (toner|ink)$/, "");
    const cls = s.level === 0 ? "out" : s.level <= 12 ? "low" : !s.paper && ["black", "cyan", "magenta", "yellow", "grey"].includes(channel) ? `k-${channel}` : "";
    const bar = document.createElement("span"); bar.className = "bar";
    const fill = document.createElement("span"); fill.className = cls; fill.style.width = `${s.level}%`; bar.append(fill); div.append(bar);
  }
  div.title = `${name}: ${value}`;
  return div;
}

// The list has one card per room, rooms with a printer in trouble first, then by floor and room.
function renderList() {
  const cards = rooms()
    .filter((r) => !state.floor || r.floor === state.floor)
    .map((r) => ({ r, c: countsOf(r.printers) }))
    .sort((a, b) => TROUBLE.reduce((n, k) => n + b.c[k] - a.c[k], 0)
      || (a.r.floor ?? "~").localeCompare(b.r.floor ?? "~") || a.r.room.localeCompare(b.r.room))
    .map(({ r, c }) => {
      const card = document.createElement("article");
      card.className = "card space-card";
      card.innerHTML = `<div class="head"><div><p class="room"></p><h3></h3><div class="metadata"><p class="kicker"></p></div></div>
        <p class="free"><b>${working(r.printers)}</b><span>ready of ${r.printers.length}</span></p></div>
        <p class="counts">${countsLine(c)}</p><div class="printers"></div>`;
      const title = card.querySelector(".room"); title.textContent = r.room;
      const heading = document.createElement("div"); heading.className = "share-heading share-scope";
      title.replaceWith(heading); heading.append(title, Pulse.copyLink(() => printerURL({ view: r.floor ? "map" : "list", floor: r.floor, room: r.id, printer: "" }), r.room));
      card.querySelector("h3").textContent = r.name === r.room ? "" : r.name;
      const floorName = r.floor ? state.status.floors.find((f) => f.id === r.floor)?.name : "Not on the floorplans";
      card.querySelector(".kicker").textContent = floorName ?? "";
      if (r.floor && r.printers.some((p) => "x" in p)) {
        const go = document.createElement("button");
        go.type = "button";
        go.className = "on-map";
        go.setAttribute("aria-label", `Show ${r.name} on map`);
        go.title = `Show ${r.name} on map`;
        go.innerHTML = '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><path d="m3 6 6-3 6 3 6-3v15l-6 3-6-3-6 3Z M9 3v15 M15 6v15"/></svg>';
        go.onclick = () => showOnMap(r);
        card.querySelector(".metadata").append(go);
      }
      card.querySelector(".printers").replaceChildren(...r.printers.map(printerRow));
      return card;
    });
  document.getElementById("spaces").replaceChildren(...cards);
}

function renderDrawer() {
  const drawer = document.getElementById("drawer");
  const room = rooms().find((r) => r.id === state.picked);
  if (!room || state.mode !== "map") {
    if (drawer.open) drawer.close();
    return;
  }
  const c = countsOf(room.printers);
  const floor = state.status.floors.find((f) => f.id === room.floor);
  const signature = JSON.stringify([room, state.printer]);
  // Polls must not replace a focused control or reset the dialog's scroll position.
  if (drawer.dataset.signature !== signature) {
    const focusClose = document.activeElement === drawer.querySelector(".close");
    const focusedPrinter = document.activeElement?.closest?.(".printer-row")?.dataset.printer;
    const scroll = drawer.scrollTop;
    drawer.dataset.signature = signature;
    drawer.classList.toggle("single-printer", room.printers.length === 1);
    drawer.innerHTML = `<div class="head"><div><p class="kicker"></p><h3 id="room-title"></h3>
      <p class="room-summary">${working(room.printers)} ready of ${room.printers.length} · ${countsLine(c)}</p></div>
      <button type="button" class="close" aria-label="Close details">Close</button></div><div class="printers"></div>`;
    drawer.querySelector(".kicker").textContent = [floor?.name, room.room].filter(Boolean).join(" · ");
    drawer.querySelector("h3").textContent = room.name;
    drawer.querySelector(".printers").replaceChildren(...room.printers.map(printerRow));
    drawer.querySelector(".close").onclick = () => pick(null);
    drawer.scrollTop = scroll;
    if (focusClose) drawer.querySelector(".close").focus();
    else if (focusedPrinter) Array.from(drawer.querySelectorAll(".printer-row")).find(row => row.dataset.printer === focusedPrinter)?.querySelector("button")?.focus();
  }
  if (!drawer.open) {
    drawer.showModal();
    drawer.querySelector(".close").focus();
    drawer.querySelector(".printer-row.picked")?.scrollIntoView({ block: "nearest" });
  }
}

function applyAccess() {
  if (!state.status) return;
  const staff = state.status.access?.audiences?.includes("staff") === true;
  document.getElementById("audience").hidden = !staff;
  if (!staff && state.audience !== "public") {
    state.audience = "public"; state.picked = null; state.printer = null;
    recordView(false);
  }
}

function render() {
  if (!state.status) return;
  applyAccess();
  document.getElementById("mock").hidden = !state.status.sample;
  const known = state.status.floors.some((f) => f.id === state.floor);
  if (state.floor && !known) state.floor = null;
  renderFloors();
  const all = rooms().flatMap((r) => r.printers);
  document.getElementById("total").innerHTML =
    `<b>${working(all)}</b> ready<span class="word"> of ${all.length} on campus</span>`;
  const map = state.mode === "map";
  document.getElementById("map-view").hidden = !map;
  document.querySelector(".zoom").hidden = !map;
  document.getElementById("list-view").hidden = map;
  document.getElementById("hint").hidden = !map;
  if (map) renderCampus();
  else { document.getElementById("floor-overview").hidden = true; renderList(); }
  renderDrawer();
}

function showOnMap(room) {
  state.mode = "map";
  for (const b of document.querySelectorAll("#mode button")) b.setAttribute("aria-pressed", String(b.dataset.v === "map"));
  if (room.floor !== state.floor) setFloor(room.floor);
  state.drawn = null;
  render();
  document.getElementById("map-view").scrollIntoView({ block: "start" });
  requestAnimationFrame(() => pick(room.id));
}

function pick(id, printer = null, zoom = true, record = true) {
  state.picked = id;
  state.printer = printer;
  render();
  openBadges();
  const room = id && rooms().find((r) => r.id === id);
  if (room?.floor && zoom && state.floor !== room.floor) {
    state.floor = room.floor;
    render();
  }
  if (record) recordView();
}

function setFloor(id) {
  id = id || null;
  if (id === state.floor) id = null;
  state.floor = id;
  state.picked = null;
  state.printer = null;
  state.drawn = null;
  render();
  recordView();
}

document.getElementById("floors").addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (b) setFloor(b.dataset.id);
});
document.getElementById("floors").addEventListener("keydown", (e) => {
  if (!["ArrowLeft", "ArrowRight"].includes(e.key)) return;
  const ids = state.status.floors.map((f) => f.id);
  const i = ids.indexOf(state.floor) + (e.key === "ArrowRight" ? 1 : -1);
  if (i >= 0 && i < ids.length) { setFloor(ids[i]); document.querySelector(`#floors [data-id="${ids[i] ?? ""}"]`)?.focus(); }
});
for (const [id, key] of [["audience", "audience"], ["mode", "mode"]]) {
  document.getElementById(id).addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    // Pressing the selected audience shows every printer; the URL records that explicitly.
    if (key === "audience" && !state.status?.access?.audiences?.includes("staff")) return;
    const off = key === "audience" && state.audience === b.dataset.v;
    state[key] = off ? "all" : b.dataset.v;
    for (const x of e.currentTarget.querySelectorAll("button")) x.setAttribute("aria-pressed", String(x === b && !off));
    if (key === "mode") state.drawn = null;
    render(); recordView();
  });
}
document.getElementById("zoom-in").onclick = () => { vp.touch(); vp.zoomAt(1.25, undefined, undefined, true); };
document.getElementById("zoom-out").onclick = () => { vp.touch(); vp.zoomAt(0.8, undefined, undefined, true); };
document.getElementById("zoom-level").onclick = () => { setFloor(null); vp.home(); };
svg.addEventListener("click", (e) => {
  if (vp.wasDrag()) return;
  const heading = e.target.closest(".campus-floor-heading");
  if (heading) { setFloor(heading.dataset.floor); return; }
  const g = e.target.closest(".overview-marker, .printer-g, .space, .badge");
  pick(g ? g.dataset.id : null, g?.dataset.printer ?? null, !!g);
});
const hover = (e) => {
  const id = e.target.closest?.(".space, .badge")?.dataset.id ?? null;
  if (id !== state.hover) { state.hover = id; openBadges(); }
};
content.addEventListener("pointerover", hover);
content.addEventListener("focusin", hover);
svg.addEventListener("pointerleave", () => { state.hover = null; openBadges(); });
svg.addEventListener("keydown", (e) => {
  const heading = e.target.closest?.(".campus-floor-heading");
  if (heading && ["Enter", " "].includes(e.key)) { e.preventDefault(); setFloor(heading.dataset.floor); return; }
  const g = e.target.closest?.(".overview-marker, .printer-g");
  if (g && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); e.stopPropagation(); pick(g.dataset.id, g.dataset.printer); }
  if (e.key === "Escape") pick(null, null, false);
});

// Open alerts: a printer in a fault long enough to need a person, and what recovered today.
// Alerts are optional: a deployment without the route, or a failed read, just hides the panel.
function renderAlerts(data) {
  const box = document.getElementById("alerts");
  const open = data?.open || [], recent = data?.recent || [];
  box.hidden = !data || (!open.length && !recent.length);
  if (box.hidden) { box.open = false; return; }
  const title = document.getElementById("alerts-title");
  const summary = open.length
    ? `${open.length} printer${open.length === 1 ? "" : "s"} need${open.length === 1 ? "s" : ""} attention`
    : "No printer needs attention";
  if (title.textContent !== summary) title.textContent = summary;
  const list = document.getElementById("alerts-open"); list.replaceChildren();
  for (const a of open) {
    const li = document.createElement("li"); li.className = `alert ${a.state}`;
    const name = document.createElement("b"); name.textContent = printerName(a); li.append(name);
    const where = [a.location || a.room].filter(Boolean).join("");
    const what = a.detail && a.detail !== WORD[a.state] ? `${WORD[a.state]}: ${a.detail}` : WORD[a.state];
    li.append(` ${where ? `· ${where} ` : ""}— ${what}, started ${Pulse.ago(a.since)}${a.recovering ? " (recovering)" : ""}`);
    list.append(li);
  }
  const done = document.getElementById("alerts-recent");
  done.hidden = !recent.length;
  done.textContent = recent.length ? `Recovered in the last day: ${recent.map(printerName).join(", ")}` : "";
}

document.getElementById("drawer").addEventListener("cancel", (event) => { event.preventDefault(); pick(null); });
document.getElementById("drawer").addEventListener("click", (event) => {
  const dialog = event.currentTarget, rect = dialog.getBoundingClientRect();
  if (event.target === dialog && (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom)) pick(null);
});

(async () => {
  readView();
  await Pulse.shell({ current: "printers", compact: true, title: "Printer Status", context: "Printers across campus" });
  const toolbar = document.querySelector(".map-toolbar"); toolbar.classList.add("share-scope"); toolbar.append(Pulse.copyLink(() => printerURL(), "this view"));
  let first = true;
  Pulse.poll(async () => {
    state.status = await fetch("api/status").then((r) => { if (!r.ok) throw new Error("Printer access unavailable"); return r.json(); });
    render();
    fetch("api/alerts").then((r) => (r.ok ? r.json() : null)).then(renderAlerts, () => renderAlerts(null));
    if (first && state.picked) requestAnimationFrame(() => pick(state.picked, state.printer, true, false));
    if (first) { recordView(false); if (state.mode === "list") document.querySelector("#list-view .printer-row.picked")?.scrollIntoView({ block: "nearest" }); }
    first = false;
  }, 15000);
})();

Pulse.masonry(document.getElementById("spaces"));
