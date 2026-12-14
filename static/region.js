/* Calendario y valor de las monedas en la PC y el celular. */
(function (root) {
  "use strict";
  const defaults = {zone:"auto", currency:"GBP", rate:20, updated_at:""};
  const key = "dobby.region.v1";
  let prefs = {...defaults};
  const formats = new Map();
  function valid(value) {
    if (!value || !["GBP", "MXN"].includes(value.currency) || !Number.isFinite(value.rate) ||
        value.rate < 0.01 || value.rate > 10000 || typeof value.zone !== "string") return false;
    try { if (value.zone !== "auto") new Intl.DateTimeFormat("en", {timeZone:value.zone}); }
    catch { return false; }
    return typeof value.updated_at === "string";
  }
  function adopt(value) {
    if (!valid(value) || value.updated_at <= prefs.updated_at) return false;
    prefs = {zone:value.zone, currency:value.currency, rate:value.rate, updated_at:value.updated_at};
    try { root.localStorage.setItem(key, JSON.stringify(prefs)); } catch {}
    return true;
  }
  try { adopt(JSON.parse(root.localStorage.getItem(key))); } catch {}
  function zone() {
    return prefs.zone === "auto" ? new Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC" : prefs.zone;
  }
  function parts(moment, name = zone()) {
    let fmt = formats.get(name);
    if (!fmt) {
      fmt = new Intl.DateTimeFormat("en-GB", {timeZone:name, year:"numeric", month:"2-digit",
        day:"2-digit", hour:"2-digit", hourCycle:"h23"});
      formats.set(name, fmt);
    }
    return Object.fromEntries(fmt.formatToParts(new Date(moment)).map(p => [p.type, p.value]));
  }
  function day(moment = new Date(), name = zone()) {
    const p = parts(moment, name);
    return p.year + "-" + p.month + "-" + p.day;
  }
  function label(name) {
    const familiar = {"Europe/London":"Londres", "America/Mexico_City":"Ciudad de México",
      "America/Cancun":"Cancún", "America/Mazatlan":"Mazatlán", "America/Tijuana":"Tijuana",
      "America/Hermosillo":"Hermosillo", "America/Monterrey":"Monterrey"};
    return familiar[name] || name.replaceAll("_", " ");
  }
  function money(pounds) {
    const mx = prefs.currency === "MXN";
    const pennies = Math.round(Number(pounds) * 100);
    const cents = mx ? Math.sign(pennies) * Math.round(Math.abs(pennies) * Math.round(prefs.rate * 100) / 100) : pennies;
    return (mx ? "MX$" : "£") + (cents / 100).toFixed(2);
  }
  function pounds(input, currency = prefs.currency) {
    const text = String(input).trim().replace(",", ".");
    if (!/^\d+(?:\.\d{1,2})?$/.test(text) || Number(text) <= 0) return "";
    if (currency === "GBP") return text;
    const cents = Math.round(Number(text) * 100);
    const pennies = Math.round(cents * 100 / Math.round(prefs.rate * 100));
    return pennies > 0 ? (pennies / 100).toFixed(2) : "";
  }
  function movement(label) {
    return prefs.currency === "GBP" ? label : String(label).replace(/£(\d+(?:\.\d+)?)/g, (_, n) => money(n));
  }
  function controls(save) {
    const box = document.createElement("div");
    function field(title, input) {
      const label = document.createElement("label"); label.textContent = title; label.appendChild(input); box.appendChild(label);
    }
    function select(title, choices, current) {
      const input = document.createElement("select");
      choices.forEach(([id, text]) => {
        const option = document.createElement("option"); option.value = id; option.textContent = text; input.appendChild(option);
      });
      input.value = current; field(title, input); return input;
    }
    const detected = new Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
    const first = ["America/Mexico_City", "America/Cancun", "America/Monterrey", "America/Mazatlan",
      "America/Hermosillo", "America/Tijuana", "Europe/London", "UTC"];
    const zones = [...new Set([...first, detected, ...(prefs.zone === "auto" ? [] : [prefs.zone]),
      ...(Intl.supportedValuesOf ? Intl.supportedValuesOf("timeZone") : [])])];
    const tz = select("Zona horaria", [["auto", "Automática · " + label(detected)], ...zones.map(v => [v, label(v)])], prefs.zone);
    const currency = select("Moneda de la tienda", [["GBP","Libras (GBP)"],["MXN","Pesos mexicanos (MXN)"]], prefs.currency);
    const rate = document.createElement("input"); rate.type = "number"; rate.step = "0.01"; rate.min = "0.01";
    rate.max = "10000"; rate.value = String(prefs.rate); field("Pesos por £1 · equivalencia del juego", rate);
    const go = document.createElement("button"); go.type = "button"; go.textContent = "Guardar región";
    const feedback = document.createElement("p"); feedback.setAttribute("role", "status");
    go.addEventListener("click", async () => {
      const value = {zone:tz.value, currency:currency.value, rate:Math.round(Number(rate.value) * 100) / 100,
        updated_at:new Date().toISOString()};
      if (!valid(value)) { feedback.textContent = "Escribe entre 0.01 y 10,000 pesos por libra."; return; }
      go.disabled = true;
      try { await save(value); feedback.textContent = "Región guardada."; }
      catch { feedback.textContent = "No se pudo guardar la región. Vuelve a intentarlo."; }
      finally { go.disabled = false; }
    });
    box.appendChild(go); box.appendChild(feedback); return box;
  }
  root.DobbyRegion = {current:() => ({...prefs}), adopt, zone, label, parts, day, money, pounds, movement, controls};
})(globalThis);
