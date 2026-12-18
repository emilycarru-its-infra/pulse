// Service status: every service the site's workbook lists, by service area, with its status.
//
//   const refresh = Pulse.serviceList({ root, read, signIn, keep });
//
// root holds the markup of index.html's <main>: the document, or a shadow root when another page
// shows the list. read() gives the API's response. signIn is the link offered when the sign-in has
// ended, and keep the browser storage key for the last good answer, which a failed read falls back
// on. Both are optional. The caller decides how often to call refresh().

window.Pulse = window.Pulse || {};

Pulse.serviceList = function ({ root, read, signIn, keep }) {
  const RANK = { ok: 0, idle: 1, paused: 2, warn: 3, bad: 4 };
  const $ = (id) => root.getElementById(id);
  let data = null, signature = "", outageSignature = "", chosen = "", view = "status";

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
  // The status in view: the current one, or the one the service will have.
  const statusOf = (service) => service[view];
  const when = (iso) => new Date(iso).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });

  // The labels in use, worst first, each with its level and how many services have it.
  function counts(services) {
    const found = new Map();
    for (const status of services.map(statusOf)) {
      const entry = found.get(status.label) ?? { label: status.label, level: level(status.level), n: 0 };
      entry.n += 1;
      found.set(status.label, entry);
    }
    return [...found.values()].sort((a, b) => RANK[b.level] - RANK[a.level]);
  }

  function headline(list, total) {
    if (list.every((c) => c.level === "ok")) {
      return ["ok", view === "upcoming" ? "No services will be affected" : "All services operational"];
    }
    if (list.every((c) => c.level === "idle")) return ["idle", "No statuses posted yet"];
    const sum = (entries) => entries.reduce((n, c) => n + c.n, 0);
    const affected = list.filter((c) => c.level !== "ok" && c.level !== "idle");
    if (view === "upcoming") {
      const open = sum(list.filter((c) => c.level === "idle"));
      if (!affected.length) return ["idle", `${open} of ${total} services to be confirmed`];
      return [affected[0].level, `${sum(affected)} of ${total} services will be affected${open ? `, ${open} to be confirmed` : ""}`];
    }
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

  function renderOutages(outages, timeZone) {
    const root = $("outages");
    const date = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric", timeZone });
    const dayKey = new Intl.DateTimeFormat(undefined, { year: "numeric", month: "numeric", day: "numeric", timeZone });
    const clock = new Intl.DateTimeFormat(undefined, {
      hour: "numeric", minute: "2-digit", timeZoneName: "shortGeneric", timeZone,
    });
    const wallClock = new Intl.DateTimeFormat(undefined, { hour: "numeric", minute: "2-digit", timeZone });
    const dateTime = new Intl.DateTimeFormat(undefined, {
      month: "short", day: "numeric", hour: "numeric", minute: "2-digit", timeZoneName: "shortGeneric", timeZone,
    });
    const sections = [];
    for (const [active, title] of [[true, "Active incidents"], [false, "Scheduled maintenance"]]) {
      const notices = outages.filter((outage) => outage.active === active);
      if (!notices.length) continue;
      const section = el("section", "outage-group");
      section.append(el("h2", "kicker", title));
      for (const outage of notices) {
        const card = el("article", "outage-card card");
        const head = el("div", "outage-head");
        head.append(el("h3", null, outage.title),
          el("span", active ? "chip warn" : "chip paused", active ? "Active" : "Scheduled"));
        const start = new Date(outage.start);
        const end = new Date(outage.end);
        const sameDay = dayKey.format(start) === dayKey.format(end);
        let dates;
        if (outage.repeatDaily) {
          dates = sameDay ? date.format(start) : date.formatRange(start, end);
          if (!outage.startDateOnly || !outage.endDateOnly) {
            const hours = outage.endDateOnly ? `from ${clock.format(start)}`
              : `${wallClock.format(start)} – ${clock.format(end)}`;
            dates += ` · Daily ${hours}`;
          }
        } else if (outage.startDateOnly && outage.endDateOnly) {
          dates = date.formatRange(start, end);
        } else if (sameDay && outage.endDateOnly) {
          dates = dateTime.format(start);
        } else if (!outage.startDateOnly && !outage.endDateOnly) {
          dates = dateTime.formatRange(start, end);
        } else {
          dates = `${(outage.startDateOnly ? date : dateTime).format(start)} – ${(outage.endDateOnly ? date : dateTime).format(end)}`;
        }
        const meta = [dates, outage.affected && `Affects ${outage.affected}`].filter(Boolean);
        card.append(head, el("p", "outage-meta", meta.join(" · ")));
        if (outage.details || outage.link) {
          const details = el("p", "outage-details", outage.details);
          if (outage.link) {
            const link = el("a", null, "More information");
            link.href = outage.link;
            link.setAttribute("aria-label", `More information about ${outage.title}`);
            if (outage.details) details.append(" ");
            details.append(link);
          }
          card.append(details);
        }
        section.append(card);
      }
      sections.push(section);
    }
    root.replaceChildren(...sections);
    root.hidden = !sections.length;
  }

  function render() {
    const services = all();
    const planned = services.some((s) => s.upcoming);
    if (!planned) view = "status";
    $("view").hidden = !planned;
    for (const b of $("view").children) b.setAttribute("aria-pressed", String(b.dataset.view === view));
    $("preview").hidden = !planned;
    $("preview").textContent = view === "upcoming" ? "Back to current" : "See preview";
    const list = counts(services);
    const [state, title] = headline(list, services.length);
    $("overall").className = `overall card ${state}`;
    $("overall-title").textContent = title;

    // Every configured status has a filter, worst first, even when no service has it now.
    const filters = (data.statuses || []).map((s) => ({
      label: s.label, level: level(s.level), n: list.find((c) => c.label === s.label)?.n ?? 0 })).reverse();
    filters.push(...list.filter((c) => !filters.some((f) => f.label === c.label)));
    if (chosen && !filters.some((c) => c.label === chosen)) chosen = "";
    const focused = root.activeElement?.closest?.("#filters button")?.dataset.status;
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
        li.dataset.text = plain([g.name, s.name, s.about, statusOf(s).label, statusOf(s).details].join(" "));
        li.dataset.status = statusOf(s).label;
        li.append(el("span", "name", s.name), el("span", `chip ${level(statusOf(s).level)}`, statusOf(s).label));
        if (s.about) li.append(el("span", "about fine", s.about));
        if (statusOf(s).details) li.append(el("span", "details", statusOf(s).details));
        ul.append(li);
      }
      const heading = el("h2", "area-heading");
      heading.append(...Pulse.areaIcon(g.icon), el("span", null, g.name));
      card.append(heading, ul);
      return card;
    }));

    $("scope-note").hidden = !data.scopeNote;
    if ($("scope-note").textContent !== (data.scopeNote || "")) $("scope-note").textContent = data.scopeNote || "";
    $("banner").hidden = !data.banner;
    if ($("banner-text").textContent !== (data.banner || "")) $("banner-text").textContent = data.banner || "";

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
    const now = JSON.stringify([next.groups, next.statuses, next.note, next.banner, next.scopeNote]);
    if (now !== signature) { signature = now; render(); }
    const outages = JSON.stringify([next.outages, next.outageTimeZone]);
    if (outages !== outageSignature) {
      outageSignature = outages;
      renderOutages(next.outages || [], next.outageTimeZone);
    }
    $("updated").textContent = next.modified ? `Statuses last edited ${when(next.modified)}` : "";
  }

  function notice(text, link) {
    const box = $("notice");
    box.hidden = !text;
    box.replaceChildren(text || "");
    if (link && signIn) {
      const a = el("a", null, link);
      Object.assign(a, signIn);
      box.append(" ", a);
    }
  }

  async function load() {
    let answer;
    try {
      answer = await read();
      if (answer.type === "opaqueredirect" || answer.status === 401) {
        notice("Your sign-in has expired.", "Sign in again");
        if (!data) $("overall-title").textContent = "Sign in to see service statuses";
        return;
      }
      if (!answer.ok) throw new Error(`HTTP ${answer.status}`);
      const next = await answer.json();
      show(next);
      if (keep) try { localStorage.setItem(keep, JSON.stringify(next)); } catch { /* private browsing */ }
      notice(next.stale ? `These statuses could not be refreshed. They were last checked ${when(next.checked)}.` : "");
    } catch (error) {
      console.error(error);
      if (!data && keep) {
        try { const kept = JSON.parse(localStorage.getItem(keep)); if (kept?.groups) show(kept); } catch { /* none kept */ }
      }
      if (data) notice(`Current statuses are unavailable. These were last checked ${when(data.checked)}.`);
      else $("overall-title").textContent = "Service statuses are unavailable right now";
    }
  }

  function look(next) {
    if (view === next) return;
    view = next;
    render();
  }

  for (const b of $("view").children) b.addEventListener("click", () => look(b.dataset.view));
  $("preview").addEventListener("click", () => look(view === "upcoming" ? "status" : "upcoming"));
  $("search").addEventListener("input", filter);
  Pulse.masonry($("areas"));
  return load;
};
