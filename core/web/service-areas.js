// Service area icons, drawn on a 24-unit grid. A site picks them by name in its own data.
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
  nodes: '<rect x="9" y="3" width="6" height="5" rx="1"/><path d="M12 8v4m-7 4v-4h14v4"/><rect x="2" y="16" width="6" height="5" rx="1"/><rect x="16" y="16" width="6" height="5" rx="1"/>',
  person: '<circle cx="12" cy="8" r="4"/><path d="M4.5 21a7.5 7.5 0 0 1 15 0"/>',
  key: '<circle cx="8" cy="15.5" r="4.5"/><path d="M11.3 12.2 20 3.5M16 7.5l3 3"/>',
  shield: '<path d="M12 3l8 3v5.5c0 4.5-3.2 8-8 9.5-4.8-1.5-8-5-8-9.5V6z"/><path d="M8.5 12l2.5 2.5 4.5-5"/>',
  book: '<path d="M12 6.5C10 5 7 4.5 3 4.5v14c4 0 7 .5 9 2 2-1.5 5-2 9-2v-14c-4 0-7 .5-9 2zM12 6.5v14"/>',
  graduation: '<path d="m2.5 9 9.5-4.5L21.5 9 12 13.5 2.5 9zM6.5 11v5c3 2.5 8 2.5 11 0v-5M21.5 9v6"/>',
  window: '<rect x="3" y="4" width="18" height="16" rx="1"/><path d="M3 9h18M6.5 6.5h.01M9.5 6.5h.01"/>',
  gear: '<path d="M10 3h4l.6 2.3 1.8 1 2.3-.6 2 3.5-1.7 1.7v2.2l1.7 1.7-2 3.5-2.3-.6-1.8 1L14 21h-4l-.6-2.3-1.8-1-2.3.6-2-3.5L5 13.1v-2.2L3.3 9.2l2-3.5 2.3.6 1.8-1L10 3z"/><circle cx="12" cy="12" r="3"/>',
  chart: '<path d="M4 3.5V20h16.5M8.5 16v-4M13 16V7.5M17.5 16v-6"/>',
  globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c2.8 2.7 4 5.7 4 9s-1.2 6.3-4 9c-2.8-2.7-4-5.7-4-9s1.2-6.3 4-9z"/>',
  plan: '<rect x="5" y="4.5" width="14" height="16.5" rx="1"/><path d="M9 3h6v3.5H9zM8.5 11h7M8.5 15h5"/>',
};

window.Pulse = window.Pulse || {};

// The named icon in a list, ready to spread into append(), or an empty list for an unknown name.
Pulse.areaIcon = function (name) {
  if (!Object.hasOwn(ICONS, name ?? "")) return [];
  const icon = document.createElement("span");
  icon.className = "area-icon";
  icon.setAttribute("aria-hidden", "true");
  icon.innerHTML = `<svg viewBox="0 0 24 24">${ICONS[name]}</svg>`;
  return [icon];
};
