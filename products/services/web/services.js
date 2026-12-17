// The service status page: service-list.js draws the list, from /api/services.

(async () => {
  const site = await fetch("/hub/site.json").then((r) => (r.ok ? r.json() : {})).catch(() => ({}));
  // A site can keep a draft on another of its host names: { "hosts": { "draft.example.org": "/draft/" } }.
  const draft = site.hosts?.[location.hostname];
  if (draft && draft !== location.pathname) { location.replace(draft); return; }
  // A sign-in page refuses to open inside another page, so an embedded one gets its own tab.
  const signIn = window.top === window.self ? { href: location.href } : { href: "/", target: "_blank", rel: "noopener" };
  const refresh = Pulse.serviceList({ root: document, signIn, keep: "pulse-services",
    read: () => fetch("/api/services", { cache: "no-store", redirect: "manual" }) });
  await Pulse.shell({ current: "services", compact: true, title: site.title || "Service Status", hideOverview: true });
  Pulse.poll(refresh, 10000);
})();
