/* Dobby en la esquina (0.1.53): la página de la ventanita que flota sobre tus otras apps.
 *
 * Como las mascotas de ChatGPT: Dobby muestra lo que hacen las IA de todo DOBBY (lo lee del servidor en
 * /api/activity), y debajo tiene controles para escribirle, dictarle, oír sus respuestas y ver la actividad.
 * Un mensaje rápido va al proyecto «Sin proyecto», en un chat que sigue hasta que pulsas «Nuevo chat».
 *
 * 0.1.54: la ventana tiene la forma de lo que se ve (la página le dice a Windows dónde están las tarjetas, la barra
 * y la silueta de Dobby en cada cuadro); se entera al instante de cada cambio; la campana muestra la lista en lugar
 * de la burbuja (antes salía lo mismo dos veces); el micrófono dicta aquí mismo, sin el panel de Windows; y Dobby
 * aparece y desaparece con su magia cuando viene del chat o vuelve a él.
 *
 * La primera parte son reglas puras (se prueban en Node, en tests/test_frontend.cjs); la segunda conecta la página.
 */
(function (root, factory) {
  const corner = factory();
  if (typeof module === "object" && module.exports) module.exports = corner;
  else root.DobbyCorner = corner;
  if (typeof document !== "undefined" && document.getElementById?.("corner")) corner.start();
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  // ---------- Reglas (sin pantalla) ----------

  // The bubble over Dobby: the most important task first, as in ChatGPT.
  function bubbleFor(view, quick = {}) {
    const top = view?.tasks?.[0];
    if (!top) return quick.sending ? {state:"running", text:"Enviando tu mensaje…"} : null;
    const label = top.label || "una tarea";
    const texts = {
      needs_input: () => "Te necesita · " + (top.question || label),
      blocked: () => "Falló · " + label + (top.message ? ": " + top.message : ""),
      ready: () => "Listo · " + label,
      running: () => (top.status || (top.provider || "Una IA") + " trabaja en «" + label + "»") + " · " + (top.seconds || 0) + " s",
    };
    return {state:top.state, text:(texts[top.state] || texts.running)(), task:top,
      canStop:top.state === "running" && top.source === "chat", canDismiss:top.state === "ready" || top.state === "blocked"};
  }

  // Dobby celebrates once when the latest task ended well and nothing else is working. The first reading only
  // remembers where things are, so a task that ended before the corner opened is not celebrated.
  function celebration(seen, view) {
    const last = view?.last;
    if (seen === undefined || seen === null) return {seen:last ? last.serial : 0, celebrate:false};
    if (!last || last.serial <= seen) return {seen, celebrate:false};
    return {seen:last.serial, celebrate:last.outcome === "ok" && !view.working};
  }

  // What Dobby reads aloud: the answer without Markdown marks or code, and not too long.
  function speakable(text, limit = 600) {
    let plain = String(text || "")
      .replace(/```[\s\S]*?```/g, " (hay código en la respuesta) ")
      .replace(/`([^`]*)`/g, "$1")
      .replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1")
      .replace(/^\s{0,3}(#{1,6}|>|[-*+]|\d+[.)])\s+/gm, "")
      .replace(/[*_~|]+/g, "")
      .replace(/\s+/g, " ").trim();
    if (plain.length <= limit) return plain;
    const cut = plain.slice(0, limit), end = Math.max(cut.lastIndexOf(". "), cut.lastIndexOf("? "), cut.lastIndexOf("! "));
    return (end > limit / 2 ? cut.slice(0, end + 1) : cut + "…") + " El resto está en DOBBY.";
  }

  // What failed and what to do: the same rules as describeFailure in app.js, in fewer words.
  function describeFailure(error) {
    const who = error?.provider || "La IA", status = error?.status;
    const kind = error?.kind || (error instanceof TypeError ? "local" : status === 504 ? "timeout" : "");
    const detail = error?.message || "";
    const rows = {
      cancelled: ["Tarea cancelada.", "Tu mensaje volvió al cuadro."],
      timeout: [who + " tardó demasiado.", "Vuelve a enviarlo; si es largo, divídelo."],
      tool: ["Falló una herramienta" + (error?.provider ? " de " + error.provider : "") + ".", "Inténtalo otra vez o apágala en Conexiones."],
      connection: ["Se perdió la conexión con " + (error?.provider || "la IA") + ".", "Revisa tu internet y la sesión en Conexiones de DOBBY."],
      local: ["DOBBY no responde.", "Comprueba que DOBBY sigue abierto y vuelve a enviar."],
      provider: [who + " no pudo completar la tarea.", status === 401 ? "Inicia sesión otra vez en Conexiones." :
        status === 429 ? "Llegaste al límite del plan: espera o elige otra IA." : status === 400 || status === 409 ? "" : "Revisa Conexiones o elige otra IA."],
    };
    const [title, action] = rows[kind] || ["No se pudo completar.", !status || status >= 500 ? "Vuelve a intentarlo." : ""];
    return {kind:rows[kind] ? kind : "other", title, detail:kind === "local" ? "" : detail, action};
  }

  // An answer in the little card: its text without the Markdown marks (the full, formatted answer is in DOBBY).
  function plainAnswer(text) {
    return String(text || "").replace(/```\w*\n?/g, "").replace(/\*\*|__/g, "").replace(/^\s{0,3}#{1,6}\s+/gm, "").replace(/`([^`]*)`/g, "$1").trim();
  }

  function threadText(task) {
    const words = {needs_input:"Te necesita", blocked:"Falló", ready:"Listo", running:"Trabajando"};
    return (words[task.state] || "Trabajando") + " · " + (task.label || "una tarea") + (task.state === "running" ? " · " + (task.seconds || 0) + " s" : "");
  }

  // «Apareciendo» backwards: Dobby waves goodbye and vanishes in a burst of stars (row 0 of the sprite sheet).
  const VANISH = {frames:[5, 4, 3, 2, 1, 0], delays:[160, 120, 110, 110, 130, 180]};

  // Which picture of the sprite sheet the component shows: it moves the sheet by 20 % per column and 33.3 % per row.
  function frameOf(position) {
    const [x, y] = String(position || "").trim().split(/\s+/).map(part => parseFloat(part));
    if (!Number.isFinite(x) || !Number.isFinite(y)) return null;
    const column = Math.round(x / 20), row = Math.round(y / (100 / 3));
    return column >= 0 && column < 6 && row >= 0 && row < 4 ? row * 6 + column : null;
  }

  // Dobby's outline in each of the 24 pictures, as rows of [row, from, to) where he is drawn.
  // `pixels`: the sheet (RGBA) drawn at 6 × size by 4 × size; a pixel counts from `threshold` of opacity.
  function silhouettes(pixels, size, threshold = 64) {
    const width = size * 6, frames = [];
    for (let row = 0; row < 4; row++) for (let column = 0; column < 6; column++) {
      const spans = [];
      for (let y = 0; y < size; y++) {
        const base = ((row * size + y) * width + column * size) * 4 + 3;
        let start = -1;
        for (let x = 0; x <= size; x++) {
          const inside = x < size && pixels[base + x * 4] >= threshold;
          if (inside && start < 0) start = x;
          else if (!inside && start >= 0) { spans.push([y, start, x]); start = -1; }
        }
      }
      frames.push(spans);
    }
    return frames;
  }

  // What the dictation in the corner says to the owner, for each thing that happens (workbench/dictado.ps1).
  function voiceHint(event, heard = false) {
    if (event?.error) {
      const why = {
        privacy: "Windows no deja dictar: activa Configuración › Privacidad y seguridad › Voz › Reconocimiento de voz en línea.",
        microphone: "Windows no deja usar el micrófono: activa Configuración › Privacidad y seguridad › Micrófono › Permitir que las aplicaciones de escritorio accedan.",
        language: "Falta el reconocimiento de voz en español: Configuración › Hora e idioma › Voz.",
        network: "El dictado de Windows necesita internet y no hay conexión.",
      }[event.code] || "No pude usar el dictado de Windows aquí.";
      return why + " También puedes usar Windows + H.";
    }
    if (event?.listening) return "Te escucho… habla y haz una pausa para que lo escriba.";
    if (event?.text) return "Te escucho… sigue hablando, o espera un momento para terminar.";
    if (event?.done) return heard ? "Revisa el texto y pulsa Enter para enviarlo." : "No te oí. Pulsa el micrófono y habla.";
    return "";
  }

  // ---------- La página ----------

  function start() {
    const $ = id => document.getElementById(id);
    const token = document.querySelector('meta[name="workbench-token"]').content;
    // In its little window of Windows the page is cut to what it draws (workbench/corner.py).
    const shaped = new URLSearchParams(location.search).get("forma") === "1";
    document.body.classList.toggle("shaped", shaped);
    document.body.classList.toggle("waiting", shaped);
    const host = () => globalThis.pywebview?.api || null;  // The little window's own API (workbench/corner.py).
    const remember = (key, value) => { try { if (value === undefined) return localStorage.getItem(key); localStorage.setItem(key, value); } catch { return null; } };
    let view = null, seenSerial = null, failures = 0, firstFailure = 0, quick = {sending:null, conversation:null, project:null, retryId:null, decide:null};
    let readAloud = remember("dobby.corner.read") === "1", pollTimer = null, reloading = false, leaving = false;

    async function api(path, data) {
      const response = await fetch(path, data === undefined ? {} : {method:"POST", headers:{"Content-Type":"application/json", "X-Workbench-Token":token}, body:JSON.stringify(data)});
      if (response.status === 403 && !reloading) { reloading = true; location.reload(); }  // DOBBY restarted: a new page brings the new key.
      const result = await response.json();
      if (!response.ok) {
        const error = new Error(result.error || "No se pudo completar.");
        Object.assign(error, {status:response.status, code:result.code, plan:result.plan, kind:result.kind, provider:result.provider, taskId:result.task_id});
        throw error;
      }
      return result;
    }

    // Dobby: the same component as in DOBBY's window; without its images or script, his state as text.
    const ONCE = {appearing:1450, success:1550}, NAMES = {appearing:"Apareciendo…", working:"Trabajando…", success:"¡Listo!", idle:"Esperando"};
    const pet = {shown:null, passing:null, timer:null, ready:!shaped, leaving:false};
    function petState() { return view?.working || quick.sending ? "working" : pet.passing || "idle"; }
    function showPet() {
      const state = petState(), box = $("corner-pet"), figure = $("mascot");
      if (pet.leaving || !pet.ready || state === pet.shown) return;
      pet.shown = state; box.dataset.state = state;
      if (figure.getAttribute("state") !== state) figure.setAttribute("state", state);
      else if (state === "appearing") figure.play?.("appearing");
      $("mascot-text").textContent = "Dobby · " + NAMES[state];
    }
    function passPet(state) {
      clearTimeout(pet.timer); pet.passing = state;
      pet.timer = setTimeout(() => { pet.passing = null; showPet(); }, ONCE[state]);
      showPet();
    }
    if (!globalThis.customElements?.get?.("dobby-mascota")) $("corner-pet").classList.add("text-only");
    else {
      const probe = new Image(); probe.onerror = () => { $("corner-pet").classList.add("text-only"); relayout(); }; probe.src = "/dobby-sprites.png";
    }
    if (globalThis.matchMedia?.("(prefers-reduced-motion: reduce)").matches) $("corner-pet").classList.add("still");
    $("mascot").addEventListener("dobby-statechange", event => {
      if (event.detail?.state === "idle" && pet.passing && petState() === pet.passing) { clearTimeout(pet.timer); pet.passing = null; showPet(); }
    });

    // The shape of the window: the cards, the bar of controls and Dobby's outline in the picture he shows now.
    const shape = {measured:false, busy:false, again:false, sent:false, frame:null, ratio:0};
    function boxes() {
      const list = [];
      for (const id of ["corner-threads", "corner-ask", "corner-bubble", "corner-confirm", "corner-answer", "corner-form", "corner-controls", "corner-menu"]) {
        const node = $(id);
        if (!node || node.hidden || !node.getClientRects().length) continue;
        const box = node.getBoundingClientRect();
        list.push([box.x, box.y, box.width, box.height, parseFloat(getComputedStyle(node).borderTopLeftRadius) || 0]);
      }
      const box = $("corner-pet"), text = $("mascot-text");
      if (pet.ready && box.classList.contains("text-only") && text.getClientRects().length) {
        const area = text.getBoundingClientRect(); list.push([area.x, area.y, area.width, area.height, 10]);
      } else if (pet.ready && !shape.measured && !box.classList.contains("still") && $("mascot").getClientRects().length && !$("mascot").classList.contains("gone")) {
        // Without his outline (it could not be measured), a small rounded square around him.
        const area = $("mascot").getBoundingClientRect(); list.push([area.x, area.y, area.width, area.height, 18]);
      }
      return list;
    }
    function petPart() {
      const box = $("corner-pet"), figure = $("mascot");
      if (!pet.ready || !shape.measured || box.classList.contains("text-only") || figure.classList.contains("gone") || !box.getClientRects().length) return null;
      if (box.classList.contains("still")) {
        const area = box.getBoundingClientRect(), side = figure.getBoundingClientRect().width || 112;
        return {x:area.x + (area.width - side) / 2, y:area.y, frame:18};  // The still picture: the first one of «en espera».
      }
      const frame = frameOf(figure.style.backgroundPosition);
      if (frame === null || !figure.getClientRects().length) return null;
      const area = figure.getBoundingClientRect();
      return {x:area.x, y:area.y, frame};
    }
    async function sendShape() {
      const windows = host();
      if (!shaped || !windows?.shape) return;
      if (shape.busy) { shape.again = true; return; }
      shape.busy = true;
      try {
        do {
          shape.again = false;
          await windows.shape({view:globalThis.innerWidth, boxes:boxes(), pet:petPart()});
          if (!shape.sent) { shape.sent = true; arrive(); }
        } while (shape.again);
      } catch {} finally { shape.busy = false; }
    }
    async function measure() {
      // Dobby's outline at the size he is drawn on this screen, once; then Windows gets only the picture number.
      try {
        const figure = $("mascot"), ratio = globalThis.devicePixelRatio || 1;
        const size = Math.round((figure.getBoundingClientRect().width || 112) * ratio);
        const image = new Image(); image.src = "/dobby-sprites.png"; await image.decode();
        const canvas = document.createElement("canvas"); canvas.width = size * 6; canvas.height = size * 4;
        const context = canvas.getContext("2d", {willReadFrequently:true});
        context.drawImage(image, 0, 0, canvas.width, canvas.height);
        await host().sprite(silhouettes(context.getImageData(0, 0, canvas.width, canvas.height).data, size), ratio);
        shape.measured = true; shape.ratio = ratio;
      } catch { shape.measured = false; }
    }
    function arrive() {
      // The window is cut and shown: now Dobby appears, with his magic.
      pet.ready = true; document.body.classList.remove("waiting");
      passPet("appearing"); relayout();
    }
    // The little window is only as big as what it shows (0.1.55: so nothing big and dark is left around Dobby), keeping
    // its bottom right corner; on top of that Windows cuts it to the cards, the bar and Dobby's outline.
    function wantedSize() {
      const cards = ["corner-threads", "corner-ask", "corner-bubble", "corner-confirm", "corner-answer", "corner-form"].some(id => !$(id).hidden && $(id).getClientRects().length);
      const menu = $("corner-menu");
      let height = Math.ceil($("corner").getBoundingClientRect().height) + 2;
      if (!menu.hidden) height = Math.max(height, Math.ceil(globalThis.innerHeight - menu.getBoundingClientRect().top) + 8);
      let width = 340;
      if (!cards && menu.hidden) {
        const widths = ["corner-controls", "corner-pet"].map(id => $(id).getClientRects().length ? $(id).getBoundingClientRect().width : 0);
        width = Math.ceil(Math.max(...widths) + 24);
      }
      return [width, height];
    }
    let lastSize = "", layoutQueued = false;
    function fitWindow() {
      const [width, height] = wantedSize(), size = width + "x" + height;
      if (size === lastSize || !host()?.fit) return null;
      lastSize = size;
      return host().fit(width, height);
    }
    function relayout() {
      if (layoutQueued) return;
      layoutQueued = true;
      const run = () => {
        layoutQueued = false;
        fitWindow();
        if (shaped && host()?.shape) sendShape();
      };
      if (typeof requestAnimationFrame === "function") requestAnimationFrame(run); else setTimeout(run, 0);
    }
    if (typeof ResizeObserver === "function") new ResizeObserver(() => relayout()).observe($("corner"));
    if (typeof MutationObserver === "function") new MutationObserver(() => {
      const frame = frameOf($("mascot").style.backgroundPosition);
      if (frame !== shape.frame) { shape.frame = frame; if (shape.measured) sendShape(); }
    }).observe($("mascot"), {attributes:true, attributeFilter:["style", "class"]});
    async function connect() {
      if (shaped && host()?.shape && host().sprite && !$("corner-pet").classList.contains("text-only")) await measure();
      lastSize = "";
      try { await fitWindow(); } catch {}
      if (shaped && host()?.shape) sendShape(); else relayout();
    }
    globalThis.addEventListener("pywebviewready", connect);
    globalThis.addEventListener("resize", () => {
      if (shape.measured && (globalThis.devicePixelRatio || 1) !== shape.ratio) measure().then(sendShape); else if (shaped) sendShape();
    });
    if (host()?.shape) connect();
    if (!shaped) arrive();

    // Activity of all DOBBY. The server answers when something changes (or after a few seconds), so Dobby here
    // reacts as fast as the one in the window; while an AI works it answers every second with its new status.
    async function poll() {
      clearTimeout(pollTimer);
      if (leaving) return;
      const asked = Date.now(), before = view && !view.offline ? view.serial : null;
      let fresh = true;
      try {
        const next = await api("/api/activity?esquina=1" + (Number.isInteger(before) ? "&since=" + before + "&wait=8" : ""));
        fresh = next.serial !== before || next.working || next.close;
        view = next; failures = 0; firstFailure = 0;
        if (view.close) return leave(true);
        const result = celebration(seenSerial, view);
        seenSerial = result.seen;
        if (result.celebrate && !quick.sending) passPet("success");
      } catch (error) {
        failures += 1; firstFailure ||= Date.now();
        view = {tasks:[], working:false, offline:true};
        if (Date.now() - firstFailure > 120000) return leave(false);  // DOBBY was closed: Dobby leaves the corner too.
      }
      render();
      // An answer at once with nothing new (an error, or an older DOBBY): wait a moment before asking again.
      pollTimer = setTimeout(poll, failures ? 2500 : !fresh && Date.now() - asked < 400 ? 1000 : 0);
    }

    // Leaving the corner: the cards go, Dobby waves goodbye and vanishes, and the little window closes.
    function vanish() {
      return new Promise(done => {
        const figure = $("mascot"), box = $("corner-pet");
        document.body.classList.add("leaving"); relayout();
        if (!pet.ready || box.classList.contains("text-only") || box.classList.contains("still") || document.body.classList.contains("mini")) return setTimeout(done, 150);
        pet.leaving = true; clearTimeout(figure.timer);  // The component's own timer: its frames stop changing.
        let step = 0;
        const next = () => {
          if (step === VANISH.frames.length) { figure.classList.add("gone"); relayout(); return setTimeout(done, 80); }
          figure.style.backgroundPosition = VANISH.frames[step] * 20 + "% 0%";
          setTimeout(next, VANISH.delays[step++]);
        };
        next();
      });
    }
    async function leave(animated = true) {
      if (leaving) return;
      leaving = true; clearTimeout(pollTimer);
      if (animated) await vanish();
      if (host()?.close) host().close(); else window.close();
    }
    async function backToChat() {
      // «Volver al chat»: he says goodbye here and appears beside the box to write in DOBBY.
      await vanish();
      try { await api("/api/desktop/corner", {action:"left", place:"chat"}); } catch {}
      leaving = true; clearTimeout(pollTimer);
      if (host()?.close) host().close(); else window.close();
    }

    // free mode asks: the same question as in DOBBY's window, with its buttons, so the owner can answer from here.
    const answered = new Set();
    function renderAsk() {
      const card = $("corner-ask"), task = (view?.tasks || []).find(item => item.state === "needs_input" && item.permission?.id && !answered.has(item.permission.id));
      if (!task) { card.hidden = true; card.dataset.permission = ""; return null; }
      if (card.dataset.permission === task.permission.id && !card.hidden) return task;
      const ask = task.permission;
      card.dataset.permission = ask.id;
      $("corner-ask-title").textContent = (ask.provider ? ask.provider + " quiere: " : "") + ask.title + (task.label ? " · " + task.label : "");
      $("corner-ask-note").hidden = !ask.note; $("corner-ask-note").textContent = ask.note ? "Para: " + ask.note : "";
      const lines = ask.diff?.length ? ask.diff.map(row => (row.mark === "@" ? "" : row.mark + " ") + row.text).concat(ask.diff_cut ? ["… sigue: ábrelo en DOBBY para verlo entero."] : []) : [];
      const detail = ask.command || (lines.length ? (ask.target ? ask.target + "\n" : "") + lines.join("\n") : ask.target) || "";
      $("corner-ask-detail").hidden = !detail; $("corner-ask-detail").textContent = detail;
      const warning = [ask.kind === "write" && ask.inside === false ? "Este archivo está fuera de la carpeta de DOBBY." : "", ask.warning || ""].filter(Boolean).join(" ");
      $("corner-ask-warning").hidden = !warning; $("corner-ask-warning").textContent = warning;
      const choices = [["allow", "Permitir", "primary"]];
      if (ask.folder) choices.push(["allow_folder", "Permitir la carpeta", ""]);
      choices.push(["deny", "No", ""], ["stop", "No, y detener", ""], ["open", "Ver en DOBBY", "link"]);
      $("corner-ask-actions").replaceChildren(...choices.map(([choice, label, kind]) => {
        const button = document.createElement("button"); button.type = "button"; button.textContent = label; if (kind) button.className = kind;
        button.onclick = () => choice === "open" ? openTask(task) : answerAsk(task, ask, choice);
        return button;
      }));
      card.hidden = false;
      return task;
    }
    async function answerAsk(task, ask, choice) {
      const buttons = [...$("corner-ask-actions").querySelectorAll("button")];
      for (const button of buttons) button.disabled = true;
      try {
        const reply = await api("/api/elf/decision", {request_id:task.id, permission_id:ask.id, choice});
        answered.add(ask.id);
        if (!reply.accepted) hint("Esa pregunta ya no estaba esperando respuesta.");
      } catch (error) {
        for (const button of buttons) button.disabled = false;
        return hint(describeFailure(error).title);
      }
      $("corner-ask").hidden = true; relayout(); poll();
    }

    function render() {
      showPet();
      const listOpen = $("corner-bell").getAttribute("aria-expanded") === "true";
      const asking = view?.offline ? null : renderAsk();
      const bubble = view?.offline ? {state:"blocked", text:"DOBBY no responde. Si lo cerraste, ábrelo desde su icono."} : bubbleFor(view, quick);
      const box = $("corner-bubble");
      // With the list open the bubble steps aside: the same task is not shown twice. Neither while its question is shown.
      box.hidden = !bubble || listOpen || Boolean(asking && bubble.task?.id === asking.id);
      if (bubble) {
        box.dataset.state = bubble.state;
        $("corner-bubble-text").textContent = bubble.text;
        $("corner-bubble-stop").hidden = !bubble.canStop;
        $("corner-bubble-dismiss").hidden = !bubble.canDismiss;
        box.dataset.task = bubble.task?.id || "";
      }
      const count = view?.tasks?.length || 0;
      $("corner-count").hidden = !count; $("corner-count").textContent = String(count);
      if (listOpen) renderThreads();
      relayout();
    }
    function renderThreads() {
      const list = $("corner-threads"), tasks = view?.tasks || [];
      list.replaceChildren();
      if (!tasks.length) { const empty = document.createElement("p"); empty.className = "hint"; empty.textContent = "No hay actividad ahora."; list.append(empty); }
      for (const task of tasks) {
        // Each task: a click opens it in DOBBY; a chat at work can be stopped from here too.
        const line = document.createElement("div"); line.className = "thread-row";
        const row = document.createElement("button"); row.type = "button"; row.className = "thread"; row.dataset.state = task.state;
        const dot = document.createElement("span"); dot.className = "dot";
        const what = document.createElement("span"); what.className = "what"; what.textContent = threadText(task);
        row.append(dot, what); row.title = task.question || task.message || task.status || "";
        row.onclick = () => openTask(task);
        line.append(row);
        if (task.state === "running" && task.source === "chat") {
          const stop = document.createElement("button"); stop.type = "button"; stop.className = "link"; stop.textContent = "Detener";
          stop.onclick = () => stopTask(task.id, stop);
          line.append(stop);
        } else if (task.state === "ready" || task.state === "blocked") {
          const seen = document.createElement("button"); seen.type = "button"; seen.className = "link"; seen.textContent = "×";
          seen.setAttribute("aria-label", "Ya lo vi"); seen.onclick = async () => { await api("/api/activity/seen", {ids:[task.id]}).catch(() => {}); poll(); };
          line.append(seen);
        }
        list.append(line);
      }
      list.hidden = false;
    }

    async function openDobby(task) {
      try { await host()?.allow_foreground?.(); } catch {}  // So DOBBY's window can come to the front.
      try {
        const reply = task?.conversation_id
          ? await api("/api/desktop/open-chat", {project_id:task.project_id, conversation_id:task.conversation_id})
          : await api("/api/desktop/open-window", {});
        if (reply?.opened === false) window.open("/", "_blank");  // Outside Windows (a test in the browser): a tab.
      } catch { window.open("/", "_blank"); }
    }
    async function openTask(task) {
      await openDobby(task);
      if (task.state === "ready" || task.state === "blocked") { await api("/api/activity/seen", {ids:[task.id]}).catch(() => {}); poll(); }
    }
    $("corner-bubble-open").onclick = () => { const task = (view?.tasks || []).find(item => item.id === $("corner-bubble").dataset.task); if (task) openTask(task); };
    $("corner-bubble-dismiss").onclick = async () => { await api("/api/activity/seen", {ids:[$("corner-bubble").dataset.task]}).catch(() => {}); poll(); };
    async function stopTask(id, button) {
      button.disabled = true;
      try { await api("/api/chat/stop", {request_id:id}); hint(""); } catch (error) { hint(describeFailure(error).title); }
      setTimeout(() => { button.disabled = false; }, 1500);
    }
    $("corner-bubble-stop").onclick = () => stopTask($("corner-bubble").dataset.task, $("corner-bubble-stop"));
    $("corner-bell").onclick = () => {
      const open = $("corner-bell").getAttribute("aria-expanded") !== "true";
      $("corner-bell").setAttribute("aria-expanded", String(open));
      if (!open) $("corner-threads").hidden = true;
      render();
    };

    // The quick chat.
    function showForm(focus = true) { $("corner-form").hidden = false; relayout(); if (focus) $("corner-input").focus(); }
    function hideForm() { $("corner-form").hidden = true; $("corner-hint").hidden = true; $("corner-voice-windows").hidden = true; relayout(); }
    function hint(text) { $("corner-hint").textContent = text; $("corner-hint").hidden = !text; relayout(); }
    $("corner-write").onclick = () => $("corner-form").hidden ? showForm() : hideForm();
    globalThis.cornerShortcut = () => { setMini(false); showForm(); };
    $("corner-input").addEventListener("keydown", event => {
      if (event.key === "Enter" && !event.shiftKey && !event.isComposing) { event.preventDefault(); $("corner-form").requestSubmit(); }
      if (event.key === "Escape") hideForm();
    });
    $("corner-form").onsubmit = event => { event.preventDefault(); if (voice.on) host()?.stop_listening?.(); sendQuick($("corner-input").value); };
    $("corner-new").onclick = () => { quick.conversation = null; quick.retryId = null; $("corner-answer").hidden = true; hint("Nuevo chat: el siguiente mensaje empieza otra conversación."); };

    async function generalProject() {
      if (quick.project) return quick.project;
      const state = await api("/api/state");
      quick.project = (state.projects.find(project => project.kind === "general") || state.projects[0]).id;
      return quick.project;
    }
    function decide(plan) {
      // Little quota left: ask here, as DOBBY's window does, before spending it.
      const left = plan?.quota?.remaining_percent;
      $("corner-confirm-text").textContent = (plan.provider || "La IA") + (typeof left === "number" ? " tiene " + left + " % de cuota." : " no pudo comprobar su cuota.") + " ¿Lo envío igual?";
      $("corner-confirm").hidden = false; relayout();
      return new Promise(resolve => {
        $("corner-confirm-yes").onclick = () => { $("corner-confirm").hidden = true; resolve(true); };
        $("corner-confirm-no").onclick = () => { $("corner-confirm").hidden = true; resolve(false); };
      });
    }
    async function sendQuick(text) {
      text = String(text || "").trim();
      if (!text || quick.sending) return;
      quick.conversation ||= crypto.randomUUID();
      let request;
      try { request = {id:quick.retryId || crypto.randomUUID(), conversation_id:quick.conversation, project_id:await generalProject(), task:text,
        mode:"Automático", provider:"Automático", model:"Automático", effort:"Automático"}; }
      catch (error) { return showFailure(error); }
      quick.sending = request; quick.retryId = null; $("corner-answer").hidden = true; hint(""); render();
      try {
        let approval = {};
        const plan = await api("/api/chat/plan", request);
        if (plan?.decision === "confirmation_required" && plan.confirmation_token) {
          if (!await decide(plan)) { hint("No se envió. Tu mensaje sigue en el cuadro."); return; }
          approval = {confirmation_token:plan.confirmation_token};
        }
        const result = await api("/api/chat", {...request, ...approval});
        $("corner-input").value = "";
        showAnswer(result);
        api("/api/activity/seen", {ids:[request.id]}).catch(() => {});  // Read here: not «listo» in the bubble.
        if (readAloud) say(result.answer);
      } catch (error) {
        // An answer that may have arrived (the network failed): the same id lets DOBBY return it without asking again.
        if (error instanceof TypeError) quick.retryId = request.id;
        showFailure(error);
        if (!(error instanceof TypeError)) api("/api/activity/seen", {ids:[request.id]}).catch(() => {});  // Seen here already.
      } finally { quick.sending = null; render(); }
    }
    function showAnswer(result) {
      $("corner-answer").classList.remove("failed");
      $("corner-answer-who").textContent = (result.provider || "Dobby") + (result.model ? " · " + result.model : "");
      $("corner-answer-text").textContent = plainAnswer(result.answer);
      $("corner-answer").hidden = false; quick.lastAnswer = result; relayout();
    }
    function showFailure(error) {
      const failure = describeFailure(error);
      $("corner-answer").classList.add("failed");
      $("corner-answer-who").textContent = failure.title;
      $("corner-answer-text").textContent = [failure.detail, failure.action, error.taskId ? "Tarea " + String(error.taskId).slice(0, 8) + " · detalle en logs/tareas.log" : ""].filter(Boolean).join("\n");
      $("corner-answer").hidden = false; quick.lastAnswer = null; relayout();
    }
    $("corner-answer-close").onclick = () => { $("corner-answer").hidden = true; globalThis.speechSynthesis?.cancel?.(); relayout(); };
    $("corner-open").onclick = () => openDobby(quick.lastAnswer ? {project_id:quick.project, conversation_id:quick.conversation} : null);
    $("corner-say").onclick = () => say($("corner-answer-text").textContent);

    // Voice. Hearing Dobby: the voices of Windows (speechSynthesis), only if you turn it on.
    function say(text) {
      const synth = globalThis.speechSynthesis, words = speakable(text);
      if (!synth || !words) return;
      synth.cancel();
      const utterance = new SpeechSynthesisUtterance(words);
      const voices = synth.getVoices?.() || [];
      utterance.voice = voices.find(voice => /^es-MX/i.test(voice.lang)) || voices.find(voice => /^es/i.test(voice.lang)) || null;
      utterance.lang = utterance.voice?.lang || "es-MX";
      synth.speak(utterance);
    }
    function showRead() { $("corner-read").setAttribute("aria-pressed", String(readAloud)); }
    $("corner-read").onclick = () => { readAloud = !readAloud; remember("dobby.corner.read", readAloud ? "1" : "0"); showRead(); if (!readAloud) globalThis.speechSynthesis?.cancel?.(); };
    showRead();

    // Speaking to Dobby. In his little window: Windows' speech recognition, right here, with no panel of its own
    // (workbench/dictado.ps1); what you say is written in the box and you send it with Enter. In a browser:
    // its own speech recognition, if it has one. Windows + H stays as a way out if dictation cannot start.
    let voice = {on:false, heard:false, failed:false}, listening = null;
    function voiceButton(on) { voice.on = on; $("corner-voice").classList.toggle("listening", on); $("corner-voice").setAttribute("aria-pressed", String(on)); }
    globalThis.cornerVoice = event => {
      // News from the dictation when nobody is listening (it got ready, or closed after a while unused): nothing to say.
      if (!event || !voice.on) return;
      if (event.listening) voiceButton(true);
      if (event.text) {
        const box = $("corner-input");
        box.value = (box.value.trim() ? box.value.trimEnd() + " " : "") + event.text;
        voice.heard = true;
      }
      if (event.error) { voice.failed = true; voiceButton(false); $("corner-voice-windows").hidden = false; }
      if (event.done) voiceButton(false);
      if (event.ready) return;
      if (!(event.done && voice.failed)) hint(voiceHint(event, voice.heard));
      if (event.done && voice.heard) $("corner-input").focus();
    };
    $("corner-voice").addEventListener("pointerenter", () => host()?.warm?.());  // Ready before the click.
    $("corner-voice").onclick = async () => {
      showForm();
      const windows = host();
      if (windows?.listen) {
        if (voice.on) { windows.stop_listening(); return; }
        voice = {on:false, heard:false, failed:false}; $("corner-voice-windows").hidden = true;
        voiceButton(true); hint("Preparando el micrófono…");
        if (!await windows.listen()) globalThis.cornerVoice({error:"start", code:"other"});
        return;
      }
      const Recognition = globalThis.SpeechRecognition || globalThis.webkitSpeechRecognition;
      if (!Recognition) return hint("Para dictar, pulsa Windows + H con el cursor en el cuadro.");
      if (listening) { listening.stop(); return; }
      listening = new Recognition(); listening.lang = "es-MX"; listening.interimResults = true;
      const before = $("corner-input").value;
      voiceButton(true); hint("Te escucho… habla y espera un momento.");
      listening.onresult = event => { $("corner-input").value = (before ? before + " " : "") + [...event.results].map(item => item[0].transcript).join(""); };
      listening.onerror = event => hint(event.error === "not-allowed" ? "No hay permiso para el micrófono." : "No te entendí. Prueba otra vez o escribe.");
      listening.onend = () => { voiceButton(false); listening = null; if ($("corner-input").value.trim() !== before.trim()) hint("Revisa el texto y pulsa Enter para enviarlo."); };
      listening.start();
    };
    $("corner-voice-windows").onclick = async () => {
      // The way out: Windows' own voice typing, with its panel.
      $("corner-input").focus();
      if (host()?.voice_typing) { await host().voice_typing(); hint("Habla: el dictado de Windows escribe aquí. Pulsa Enter para enviarlo."); }
    };

    // Mini, the menu of the right click, and opening DOBBY with a double click on Dobby.
    function setMini(on) { document.body.classList.toggle("mini", on); $("corner-mini").setAttribute("aria-pressed", String(on)); remember("dobby.corner.mini", on ? "1" : "0"); relayout(); }
    setMini(remember("dobby.corner.mini") === "1");
    $("corner-mini").onclick = () => setMini(!document.body.classList.contains("mini"));
    $("corner-pet").addEventListener("dblclick", () => openDobby(null));
    $("corner-pet").addEventListener("contextmenu", event => { event.preventDefault(); $("corner-menu").hidden = false; relayout(); });
    document.addEventListener("contextmenu", event => event.preventDefault());
    document.addEventListener("pointerdown", event => { if (!$("corner-menu").hidden && !$("corner-menu").contains(event.target)) { $("corner-menu").hidden = true; relayout(); } });
    for (const item of document.querySelectorAll("#corner-menu [data-act]")) item.onclick = () => {
      $("corner-menu").hidden = true; relayout();
      ({open:() => openDobby(null), mini:() => setMini(true), hide:() => host()?.hide ? host().hide() : hint("Ocultar funciona en la ventanita de Windows."),
        chat:backToChat, quit:closeDobby})[item.dataset.act]();
    };
    async function closeDobby() {
      // All of DOBBY closes, this corner too. If an AI waits for the owner, Windows asks him first.
      try { await api("/api/desktop/close", {}); hint("Cerrando DOBBY… Si una IA espera tu respuesta, primero te pregunta."); }
      catch (error) { hint(error?.message || describeFailure(error).title); }
    }

    poll();
  }

  return {bubbleFor, celebration, speakable, describeFailure, threadText, plainAnswer, frameOf, silhouettes, voiceHint, VANISH, start};
});
