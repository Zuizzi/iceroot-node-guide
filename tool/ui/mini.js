/* The small window of the slot countdown on a PC. */
"use strict";
const KEY = location.hash.slice(1), $ = id => document.getElementById(id);
const ask = (path, body) => fetch(path, { method: "POST", headers: { "X-Key": KEY }, body: JSON.stringify(body) }).then(r => r.json());
const line = (text, cls = "") => Object.assign(document.createElement("p"), { textContent: text, className: cls });
async function tick() {
  try {
    const { hero: h, theme, bad } = await ask("/call/mini", {});
    document.documentElement.dataset.theme = theme === "system" ? matchMedia("(prefers-color-scheme:light)").matches ? "light" : "dark" : theme;
    const big = Object.assign(document.createElement("div"), { textContent: h.big, className: `big mid ${h.color}` }), strip = document.createElement("div");
    strip.className = "strip";
    strip.append(...(h.view?.cells ?? []).map((c, i) => Object.assign(document.createElement("i"), { className: c + (h.view.mines.includes(i + 1) ? " mine" : "") })));
    $("hero").replaceChildren(line(h.top), big, line(h.line, "s"), ...(h.view ? [strip] : []));
    $("bad").textContent = bad;
  } catch (e) { console.log("mini: " + e); }
  setTimeout(tick, 1000);
}
document.addEventListener("dblclick", () => ask("/native/show", []));
tick();
