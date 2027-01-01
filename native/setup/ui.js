// Small builders shared by Opensky's windows. Text always goes in as text, so
// a page, a file name or an AI reply can't add markup to these windows.
const icon = (body) => {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("class", "i");
  svg.setAttribute("aria-hidden", "true");
  svg.innerHTML = body;
  return svg;
};
const icons = {
  go: '<path d="m9.5 6 6 6-6 6"/>',
  mic: '<rect x="9" y="3" width="6" height="12" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>',
  back: '<path d="m14.5 6-6 6 6 6"/>',
  stop: '<rect x="7" y="7" width="10" height="10" rx="2.5" fill="currentColor" stroke="none"/>',
  gear: '<path d="M4 7h7m4 0h5M4 17h3m4 0h9"/><circle cx="13" cy="7" r="2.2"/><circle cx="9" cy="17" r="2.2"/>',
  send: '<path d="M12 19V5m-6 6 6-6 6 6"/>',
  close: '<path d="m7 7 10 10M17 7 7 17"/>',
  chat: '<path d="M4 6.5A2.5 2.5 0 0 1 6.5 4h11A2.5 2.5 0 0 1 20 6.5v7a2.5 2.5 0 0 1-2.500 2.500H11l-4.500 4v-4A2.500 2.500 0 0 1 4 13.500z"/><path d="M8.500 10h7"/>',
  here: '<rect x="3" y="5" width="18" height="11" rx="2"/><path d="M1.500 19.500h21M10 10.500v-1a2 2 0 0 1 4 0v1M9.500 10.500h5v3h-5z"/>',
  server:
    '<rect x="3.500" y="4" width="17" height="6.500" rx="2"/><rect x="3.500" y="13.500" width="17" height="6.500" rx="2"/><path d="M7 7.25h.01M7 16.750h.01M11 7.25h6M11 16.750h6"/>',
  lock: '<rect x="5" y="10.500" width="14" height="9.500" rx="2.500"/><path d="M8 10.500V8a4 4 0 0 1 8 0v2.500"/>',
  key: '<circle cx="8" cy="15" r="4.500"/><path d="m11.500 11.500 8-8M16 7l3 3"/>',
};
const draw = (name) => icon(icons[name]);

// h("button.btn.pri", { onclick }, "Continue")
function h(name, props, ...children) {
  const [tag, ...classes] = name.split(".");
  const node = document.createElement(tag || "div");
  if (classes.length) node.className = classes.join(" ");
  if (tag === "button") node.type = "button";
  for (const [key, value] of Object.entries(props || {})) {
    if (value == null || value === false) continue;
    if (key.startsWith("on")) node[key] = value;
    else if (key === "style") node.style.cssText = value;
    else node.setAttribute(key, value === true ? "" : value);
  }
  node.append(...children.flat().filter((c) => c != null && c !== false));
  return node;
}
const platformName = (platform) =>
  platform === "darwin" ? "mac" : platform === "win32" ? "win" : "linux";
// Corner shapes follow the system. Only macOS uses the round ones.
function setPlatform(platform) {
  document.documentElement.classList.add(platformName(platform));
  if (platform !== "darwin") document.documentElement.classList.add("win");
}
const btn = (kind, text, onclick, props) =>
  h("button.btn." + kind, { onclick, ...props }, text);
const two = (...buttons) => h(".two", null, ...buttons);
const round = (kind, label, name, onclick, props) =>
  h(
    "button.rnd" + (kind && "." + kind),
    { "aria-label": label, title: label, onclick, ...props },
    draw(name),
  );
const words = (title, detail, warn) =>
  h(
    "div",
    null,
    title,
    detail && h("small" + (warn ? ".warn" : ""), null, detail),
  );
// A row that opens something. It shows its current value.
