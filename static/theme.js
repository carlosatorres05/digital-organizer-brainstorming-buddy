// Apariencia de DOBBY: tema (Auto, Claro u Oscuro) y color de acento (verde, azul o gris).
// Se carga antes que la página para que no parpadee el tema equivocado. Guarda la elección
// en este navegador; Auto sigue el modo claro u oscuro de Windows y cambia solo si Windows cambia.
// Desde 0.1.63 cada sección puede tener su propio estilo (por ejemplo, el chat oscuro y Empleo claro con azul):
// app.js pone data-scope="light-blue" en la sección y themes.css le da su juego completo de colores.
// El servidor guarda una copia (con su fecha) para que el celular use el mismo estilo y lo pueda cambiar.
(function () {
  "use strict";
  var THEMES = ["auto", "light", "dark"], ACCENTS = ["green", "blue", "gray"];
  var SECTIONS = ["mesa", "history", "memory", "jobs", "game", "connections", "settings"];
  var SCOPES = ["dark-green", "dark-blue", "dark-gray", "light-green", "light-blue", "light-gray"];
  var KEYS = {theme: "dobby.theme", accent: "dobby.accent"}, DEFAULTS = {theme: "dark", accent: "green"};
  var MORE = {sections: "dobby.sections", updated: "dobby.appearance.updated"}, memory = {sections: {}, updated: ""};
  var root = document.documentElement, listeners = [];
  var media = window.matchMedia ? window.matchMedia("(prefers-color-scheme: light)") : null;

  function read(name, allowed) {
    try {
      var value = window.localStorage.getItem(KEYS[name]);
      return allowed.indexOf(value) >= 0 ? value : DEFAULTS[name];
    } catch (error) { return DEFAULTS[name]; }
  }
  function sections() {
    var saved = memory.sections, clean = {};
    try { saved = JSON.parse(window.localStorage.getItem(MORE.sections) || "{}") || {}; } catch (error) { /* Private storage off. */ }
    for (var index = 0; index < SECTIONS.length; index++) {
      var name = SECTIONS[index];
      if (SCOPES.indexOf(saved[name]) >= 0) clean[name] = saved[name];
    }
    return clean;
  }
  function updated() {
    try { return window.localStorage.getItem(MORE.updated) || memory.updated; } catch (error) { return memory.updated; }
  }
  function current() {
    var theme = read("theme", THEMES), accent = read("accent", ACCENTS);
    return {theme: theme, accent: accent, resolved: theme === "auto" ? (media && media.matches ? "light" : "dark") : theme,
            sections: sections(), updated_at: updated()};
  }
  // The style of one section: «light-blue»…, or null when it follows the rest of DOBBY.
  function scope(section) { return sections()[section] || null; }
  function remember(name, value) {
    memory[name] = value;
    try { window.localStorage.setItem(MORE[name], name === "sections" ? JSON.stringify(value) : value); } catch (error) { /* It lasts until DOBBY closes. */ }
  }
  function stamp(when) { remember("updated", when || new Date().toISOString()); }
  function apply() {
    var choice = current();
    root.setAttribute("data-theme", choice.resolved);
    // Chrome and Edge paint the title bar of the DOBBY window with this colour, so it matches the page.
    var bar = document.getElementById ? document.getElementById("theme-color") : null;
    if (bar) bar.setAttribute("content", choice.resolved === "light" ? "#f7f8f8" : "#141516");
    // DOBBY's own window (workbench/window.py) paints its Windows title bar the same way.
    var bridge = window.pywebview && window.pywebview.api;
    if (bridge && bridge.title_bar) { try { bridge.title_bar(choice.resolved); } catch (error) { /* Without it the bar stays dark. */ } }
    if (choice.accent === "green") root.removeAttribute("data-accent"); else root.setAttribute("data-accent", choice.accent);
    for (var index = 0; index < listeners.length; index++) listeners[index](choice);
    return choice;
  }
  function set(change, when) {
    for (var name in KEYS) {
      var allowed = name === "theme" ? THEMES : ACCENTS;
      if (change && allowed.indexOf(change[name]) >= 0) {
        try { window.localStorage.setItem(KEYS[name], change[name]); } catch (error) { /* Private storage off: it applies until DOBBY closes. */ DEFAULTS[name] = change[name]; }
      }
    }
    if (change && change.sections && typeof change.sections === "object") {
      var next = {};
      for (var index = 0; index < SECTIONS.length; index++) {
        var key = SECTIONS[index];
        if (SCOPES.indexOf(change.sections[key]) >= 0) next[key] = change.sections[key];
      }
      remember("sections", next);
    }
    stamp(when);
    return apply();
  }
  // One section: a style from SCOPES, or null to follow the rest of DOBBY.
  function setSection(section, value) {
    if (SECTIONS.indexOf(section) < 0) return current();
    var next = sections();
    if (SCOPES.indexOf(value) >= 0) next[section] = value; else delete next[section];
    return set({sections: next});
  }
  // A copy that is newer than this one (from the server or the phone) replaces it; an older one changes nothing.
  function adopt(copy) {
    if (!copy || !copy.updated_at || String(copy.updated_at) <= String(updated() || "")) return false;
    set({theme: copy.theme, accent: copy.accent, sections: copy.sections || {}}, String(copy.updated_at));
    return true;
  }
  if (window.addEventListener) window.addEventListener("pywebviewready", function () { apply(); });
  if (media) {
    var follow = function () { if (current().theme === "auto") apply(); };
    if (media.addEventListener) media.addEventListener("change", follow); else if (media.addListener) media.addListener(follow);
  }
  window.dobbyTheme = {themes: THEMES, accents: ACCENTS, sections: SECTIONS, scopes: SCOPES, current: current, set: set,
    scope: scope, setSection: setSection, adopt: adopt, onChange: function (fn) { listeners.push(fn); }};
  apply();
})();
