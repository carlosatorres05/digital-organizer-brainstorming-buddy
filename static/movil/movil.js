// DOBBY en el celular (0.1.63): Racha y monedas, Vacantes, Registrar CV y Estilo. Desde 0.1.64, un chat con DOBBY:
// lo sencillo lo contesta Gemini gratis aquí mismo; lo pesado va como recado a tu PC, que contesta con tus planes.
// Corre dentro de la app web de Google Apps Script (static/movil/Code.gs): lee lo que dejó la PC (datos/pc.json) y lo que
// ya hiciste aquí (datos/celular.json), y guarda cada cambio en celular.json. La PC lo aplica cuando está prendida.
// La cuenta del juego es la de juego.js, la misma que la PC: con la PC apagada la racha y las monedas siguen bien.
// 0.1.73: también es tu propia app (GitHub Pages, con el logo de Dobby): fuera de Google habla con el mismo código de
// Google (versión 3) por internet, con una llave que solo tienen tu cuenta de Google y este celular. Se actualiza sin la PC.
(function (root) {
  "use strict";
  var J = root.DobbyJuego;
  var STATE_NAMES = {nueva: "Nueva", interesa: "Me interesa", preparada: "Candidatura preparada", enviada: "Enviada",
    seguimiento: "En seguimiento", descartada: "Descartada", caducada: "Caducada"};
  var NEXT = {nueva: ["interesa", "preparada", "enviada", "descartada"], interesa: ["preparada", "enviada", "descartada"],
    preparada: ["enviada", "descartada"], enviada: ["seguimiento", "interesa", "descartada"], seguimiento: ["descartada"], descartada: ["interesa"]};
  var BUTTON = {interesa: "Me interesa", preparada: "Preparada", enviada: "Enviada", seguimiento: "Seguimiento", descartada: "Descartar"};
  var SECTIONS = {mesa: "Chat y mesa", history: "Chats", memory: "Memoria", jobs: "Empleo", game: "Racha y monedas", connections: "Conexiones", settings: "Ajustes y Ayuda"};
  var SCOPES = {"": "Igual que DOBBY", "dark-green": "Oscuro · verde", "dark-blue": "Oscuro · azul", "dark-gray": "Oscuro · gris",
    "light-green": "Claro · verde", "light-blue": "Claro · azul", "light-gray": "Claro · gris"};
  var WEEK_NAMES = {cumplida: "cumplida", protegida: "protegida", fallida: "sin cumplir", en_curso: "en curso"};

  // Piezas sin pantalla (tests/test_frontend.cjs las prueba con Node).
  function emptyMine(device) {
    return {format: "dobby-celular-1", device: device, events: [], vacancy_changes: [], applications: [], job_requests: [], elf_answers: [], restart_requests: [], rewards: [], rules: [], tasks: [],
      sections: [], messages: [], region: null, appearance: null, started_week: null, saved_at: null};
  }
  function newest(a, b) { return String((b && b.updated_at) || "") >= String((a && a.updated_at) || "") ? b : a; }
  function union(lists, key) {
    var found = {}, order = [];
    lists.forEach(function (list) {
      (list || []).forEach(function (item) {
        var name = item && item[key];
        if (name === undefined || name === null) return;
        if (!(name in found)) { found[name] = item; order.push(name); } else found[name] = newest(found[name], item);
      });
    });
    return order.map(function (name) { return found[name]; });
  }
  function gameData(pc, mine, today) {
    var game = (pc && pc.game) || {};
    var started = [game.started_week, mine.started_week, J.monday(today)].filter(Boolean).sort()[0];
    var tasks = union([game.tasks, mine.tasks], "id");
    return {goals: Object.fromEntries(tasks.map(function (task) { return [task.id, task.times || 1]; })), events: union([game.events, mine.events], "id"),
      rewards: union([game.rewards, mine.rewards], "id").filter(function (item) { return !item.deleted_at; })
        .map(function (item) { return {id: item.id, name: item.name, price: item.price}; })
        .sort(function (a, b) { return a.price - b.price || (a.name < b.name ? -1 : a.name > b.name ? 1 : 0); }),
      versions: union([game.rules, mine.rules], "from_week"), started: started,
      // 0.1.72: tasks that give coins travel like the rewards; the newest change of each wins. 0.1.80: their sections too.
      tasks: tasks.filter(function (item) { return !item.deleted_at; })
        .map(function (item) { return {id: item.id, name: item.name, coins: item.coins, every: item.every, section: item.section || "",
          times: item.times || 1, extra: Boolean(item.extra), days: item.days || ""}; }),
      sections: union([game.sections, mine.sections], "id").filter(function (item) { return !item.deleted_at; })
        .map(function (item) { return {id: item.id, name: item.name, icon: item.icon || "", position: item.position || 0}; })};
  }
  function play(pc, mine, today) {
    var data = gameData(pc, mine, today), result = J.compute(data.events, data.versions, data.started, today, data.goals);
    var rules = J.rulesFor(data.versions, J.monday(today));
    return {result: result, rules: rules, rewards: data.rewards, tasks: data.tasks, sections: data.sections, today: today,
      view: J.present(result, rules, data.rewards, today, data.tasks, data.sections)};
  }
  // 0.1.80: a new task or section made on the phone, checked like job_game.py does on the PC.
  function newTask(data, sections, now) {
    var name = String(data.name || "").replace(/\s+/g, " ").trim().slice(0, 80), coins = Number(data.coins);
    var times = data.times === undefined || data.times === "" ? 1 : Number(data.times), every = data.every;
    if (!name) return {error: "Ponle nombre a la tarea."};
    if (!Number.isInteger(coins)) return {error: "Las monedas de la tarea son un número entero, sin decimales."};
    if (coins < 1 || coins > 10000) return {error: "Una tarea da de 1 a 10,000 monedas."};
    if (J.EVERY.indexOf(every) < 0) return {error: "Elige cada cuánto es la tarea."};
    if (!Number.isInteger(times)) return {error: "Las veces son un número entero."};
    if (times < 1 || times > J.MAX_TIMES) return {error: "Las veces van de 1 a " + J.MAX_TIMES + "."};
    var days = every === "dias" ? J.parseDays(data.days) : [];
    if (every === "dias" && !days.length) return {error: "Elige qué días toca la tarea."};
    var section = String(data.section || "");
    if (section && !(sections || []).some(function (item) { return item.id === section; })) return {error: "Esa sección ya no existe: elige otra."};
    return {task: {id: J.newId(), name: name, coins: coins, every: every, section: section, times: every === "una" ? 1 : times,
      extra: every !== "una" && Boolean(data.extra), days: days.join(","), created_at: now, updated_at: now, deleted_at: null}};
  }
  function newSection(data, sections, now) {
    var name = String(data.name || "").replace(/\s+/g, " ").trim().slice(0, 30), icon = String(data.icon || "").replace(/\s+/g, "").slice(0, 8);
    if (!name) return {error: "Ponle nombre a la sección."};
    if ((sections || []).some(function (item) { return item.name.toLowerCase() === name.toLowerCase(); })) return {error: "Ya tienes una sección «" + name + "»."};
    if ((sections || []).length >= 20) return {error: "Ya tienes 20 secciones: junta o quita alguna antes (desde la PC)."};
    var position = Math.max.apply(null, [-1].concat((sections || []).map(function (item) { return Number(item.position) || 0; }))) + 1;
    return {section: {id: J.newId(), name: name, icon: icon, position: position, created_at: now, updated_at: now, deleted_at: null}};
  }
  function vacancies(pc, mine) {
    var applied = {}, list = [], byId = {};
    ((pc && pc.applied) || []).forEach(function (id) { applied[id] = true; });
    ((pc && pc.vacancies) || []).forEach(function (item) { var copy = Object.assign({}, item); list.push(copy); byId[copy.id] = copy; });
    var byTime = function (a, b) { return String(a.at) < String(b.at) ? -1 : String(a.at) > String(b.at) ? 1 : 0; };
    mine.applications.slice().sort(byTime).forEach(function (item) {
      if (applied[item.id] || byId[item.id]) return;
      var copy = {id: item.id, title: item.title, employer: item.employer, url: item.url || null, state: "enviada", notes: item.note,
        sources: ["Registrada en el celular"], pending: true};
      list.unshift(copy); byId[copy.id] = copy;
    });
    mine.vacancy_changes.slice().sort(byTime).forEach(function (change) {
      var item = byId[change.vacancy];
      if (applied[change.id] || !item) return;
      item.state = change.state; item.pending = true;
      if (change.note) item.notes = change.note;
    });
    return list;
  }
  function appearanceOf(pc, mine) {
    var copy = newest(pc && pc.appearance, mine.appearance) || {};
    return {theme: copy.theme || "auto", accent: copy.accent || "green", sections: copy.sections || {}, updated_at: copy.updated_at || ""};
  }
  function closingText(closing, today, fromAd) {
    if (!closing) return null;
    var day = String(closing).slice(0, 10), text = "Cierra " + closing;
    if (/^\d{4}-\d{2}-\d{2}$/.test(day)) {
      var days = Math.round((Date.parse(day + "T00:00:00Z") - Date.parse(today + "T00:00:00Z")) / 86400000);
      text = days < 0 ? "Cerró el " + day : days === 0 ? "Cierra hoy" : days === 1 ? "Cierra mañana" : days <= 7 ? "Cierra en " + days + " días" : "Cierra " + day;
    }
    return text + (fromAd ? " · según el anuncio" : "");
  }
  function waiting(pc, mine) {
    var applied = {}, known = {};
    ((pc && pc.applied) || []).forEach(function (id) { applied[id] = true; });
    (((pc && pc.game) || {}).events || []).forEach(function (event) { known[event.id] = true; });
    // A CV marked here is one change, though it brings its coins: purchases and cash-outs count on their own.
    return mine.vacancy_changes.concat(mine.applications).filter(function (item) { return !applied[item.id]; }).length
      + mine.events.filter(function (event) {
        return !known[event.id] && ((event.kind !== "earn" && ["cv_sent", "prepared", "follow_up"].indexOf(event.reason) < 0) || event.reason === "task");
      }).length;
  }
  function coinText(value) {
    var number = Math.round(Number(value) || 0);
    return (number < 0 ? "-" : "") + String(Math.abs(number)).replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  }
  function ago(stamp, now) {
    if (!stamp) return null;
    var minutes = Math.max(0, Math.round((now - Date.parse(stamp)) / 60000));
    return minutes < 1 ? "hace un momento" : minutes < 60 ? "hace " + minutes + " min" : minutes < 1440 ? "hace " + Math.round(minutes / 60) + " h"
      : "hace " + Math.round(minutes / 1440) + (Math.round(minutes / 1440) === 1 ? " día" : " días");
  }
  // Chat (0.1.64-0.1.65). Auto: these reasons go straight to the PC, without spending a question of Gemini; the rest asks
  // Gemini, which answers, or says it needs the PC ([[PC]]) or the internet ([[WEB]]), and then it goes to the PC too.
  var CODE_VERSION = 3;  // static/movil/Code.gs: the phone asks the PC's Google code to be pasted again if it is older.
  var CV_CODE = 4;  // 0.1.92: «Tus CV» on the phone (cvPdf, subirCv) needs version 4; the chat still works with 3.
  // Tu propia app (0.1.73): where the Google code is and its key. Only in this phone, never in Drive or the PC.
  var LINK = "dobby.conexion.v1", LAST = "dobby.ultimo.v1";
  var EXEC = /^https:\/\/script\.google\.com\/(?:a\/[^\/\s]+\/)?macros\/s\/[A-Za-z0-9_-]+\/(?:exec|dev)$/;
  function connectFrom(hash) {  // «#conectar=<address>&llave=<key>», the link that crearLlave sends by e-mail.
    var text = String(hash || "").replace(/^#/, ""), parts = {};
    text.split("&").forEach(function (pair) {
      var at = pair.indexOf("="); if (at < 0) return;
      try { parts[pair.slice(0, at)] = decodeURIComponent(pair.slice(at + 1)); } catch (error) { /* A broken part is left out. */ }
    });
    if (!("conectar" in parts) && !("llave" in parts)) return null;
    return {url: EXEC.test(parts.conectar || "") ? parts.conectar : "", key: /^[a-f0-9]{64}$/.test(parts.llave || "") ? parts.llave : ""};
  }
  // One request to the Google code (version 3). Plain text, so Google answers without asking first (no CORS preflight);
  // the answer comes after a redirect that fetch follows by itself.
  function request(fetcher, saved, name, args) {
    return fetcher(saved.url, {method: "POST", redirect: "follow", headers: {"Content-Type": "text/plain;charset=utf-8"},
      body: JSON.stringify({fn: name, args: args || [], llave: saved.key})})
      .then(function (response) {
        if (!response.ok) throw new Error("Google contestó " + response.status + ". ¿La implementación es «Cualquier persona»?");
        return response.text();
      })
      .then(function (text) {
        var answer;
        try { answer = JSON.parse(text); } catch (error) { throw new Error("Google no contestó como DOBBY: revisa que pegaste el código versión 4 y la dirección /exec."); }
        if (answer && answer.ok) return answer.valor;
        throw new Error(answer && answer.error === "llave" ? "La llave no coincide: vuelve a conectar la app (crearLlave)." : (answer && answer.error) || "Google no dijo qué pasó.");
      });
  }
  var GEMINI_MODELS = ["gemini-3.8-flash", "gemini-3.5-flash-lite"];  // Free tier; the second when the first runs out.
  var HEAVY = [
    [/\b(c[oó]digo|programa(r|ción)?|script|funci[oó]n|repositorio|github|depura|traceback|compila)/i, "habla de programar"],
    [/\b(archivo|archivos|carpeta|carpetas|documento adjunto|mi (pc|compu|computadora|laptop))\b/i, "necesita tu PC o tus archivos"],
    [/\bdobby\b.*\b(cambi|mejor|arregl|actualiz|agreg|añad|quit|program)/i, "es un cambio a DOBBY"],
    [/\b(elfo|instala|ejecuta|corre el|corre la)\b/i, "necesita hacer algo en tu PC"],
    [/\b(recuerda que|mis notas|mis memorias|mi memoria|mis vacantes|vacantes guardadas|mi linkedin|mi cv|mis chats)\b/i, "usa lo que DOBBY sabe de ti"],
    [/\b(busca(r|me)? en (internet|la web|google)|investiga|noticias|precio de|cotizaci[oó]n|resultado del)\b/i, "necesita buscar en internet", true]];
  var GEMINI_SYSTEM = "Eres DOBBY, el asistente de {{owner}}. Contestas desde su celular con el nivel gratuito de Gemini: respuestas claras, breves " +
    "y en español, salvo que te escriba en otro idioma. Si para contestar bien hace falta información actual de internet (noticias, precios, " +
    "un juego, producto o lanzamiento reciente, algo que pudo cambiar), no lo intentes de memoria: responde solo una línea que empiece por " +
    "[[WEB]] seguida de un motivo corto. Si hace falta su computadora (sus archivos o programas, escribir y probar código largo, cambiar " +
    "DOBBY), lo que DOBBY guarda de él (memorias, vacantes, su CV) o un trabajo largo, responde solo una línea que empiece por [[PC]] " +
    "seguida de un motivo corto.";
  function routeFor(text) {
    var value = String(text || "");
    if (value.length > 1500) return {route: "pc", reason: "es largo"};
    for (var index = 0; index < HEAVY.length; index++) {
      if (HEAVY[index][0].test(value)) return HEAVY[index][2] ? {route: "pc", reason: HEAVY[index][1], web: true} : {route: "pc", reason: HEAVY[index][1]};
    }
    return {route: "gemini"};
  }
  function byTime(a, b) { return String(a.at) < String(b.at) ? -1 : String(a.at) > String(b.at) ? 1 : 0; }
  function threadMessages(pc, mine, thread) {
    var answers = (pc && pc.answers) || {};
    return union([mine.messages || []], "id").filter(function (message) { return message.thread === thread; }).sort(byTime)
      .map(function (message) {
        var copy = Object.assign({}, message);
        if (copy.route === "pc") copy.answer = answers[copy.id] ? Object.assign({source: "pc"}, answers[copy.id]) : null;
        else if (copy.answer) copy.answer = Object.assign({source: "gemini", status: "ok"}, copy.answer);
        return copy;
      });
  }
  function answerItem(message, thinking) {  // The bubble that answers one phone message.
    var answer = message.answer;
    if (message.route === "gemini") {
      if (thinking && thinking[message.id]) return {role: "it", who: "Gemini gratis", state: "thinking"};
      if (!answer) return {role: "it", who: "Gemini gratis", text: "Sin respuesta.", state: "problem"};
      return {role: "it", who: "Gemini gratis" + (answer.model ? " · " + answer.model : ""), why: answer.note || "", text: answer.text,
        state: answer.status === "error" ? "problem" : "ok"};
    }
    var why = (message.elfo ? "En tu PC · te pregunta antes de cada acción" : "Fue a tu PC") + (message.reason && !message.elfo ? ": " + message.reason : "") + (message.web && !/internet/.test(message.reason || "") ? " · con búsqueda en internet" : "");
    if (!answer) return {role: "it", who: message.elfo ? "🤖 {{free_mode}}" : "Recado para tu PC", why: why, state: "wait", id: message.id};
    if (answer.status !== "ok") return {role: "it", who: "Tu PC", why: why, text: answer.text, state: "problem"};
    return {role: "it", who: "Tu PC" + (answer.provider ? " · " + answer.provider : "") + (answer.model ? " · " + answer.model : "")
      + (answer.searched ? " · 🌐 buscó en internet" : ""), why: why, text: answer.text, state: "ok"};
  }
  function chatOf(pc, key) {
    return ((pc && pc.chats) || []).filter(function (chat) { return chat.thread === key || "pc:" + chat.id === key; })[0] || null;
  }
  // One conversation as bubbles: what the PC keeps (also turns added on the PC) and what this phone has not seen there yet.
  function conversationView(pc, mine, key, thinking) {
    var chat = chatOf(pc, key), local = threadMessages(pc, mine, key), byId = {}, used = {}, items = [];
    local.forEach(function (message) { byId[String(message.id).toLowerCase()] = message; });
    (chat ? chat.messages || [] : []).forEach(function (message) {
      var id = String(message.request || "").toLowerCase(), match = byId[id];
      if (match) {
        if (!used[id]) {
          used[id] = match.answer ? "phone" : "pc";  // The phone's copy says more (why it went, if it searched).
          if (used[id] === "phone") items.push({role: "me", text: match.text}, answerItem(match, thinking));
        }
        if (used[id] === "phone") return;
      }
      items.push(message.role === "user" ? {role: "me", text: message.text} : {role: "it", who: message.who || "DOBBY", text: message.text, state: "ok"});
    });
    local.forEach(function (message) {
      if (!used[String(message.id).toLowerCase()]) items.push({role: "me", text: message.text}, answerItem(message, thinking));
    });
    return items;
  }
  // Every chat: the topics of this phone and the PC's newest chats, a phone topic and its PC conversation as one.
  function chatList(pc, mine) {
    var entries = {}, order = [];
    function entry(key) { if (!entries[key]) { entries[key] = {key: key, title: "", project: null, at: "", phone: !/^pc:/.test(key), words: []}; order.push(key); } return entries[key]; }
    var answers = (pc && pc.answers) || {};
    union([mine.messages || []], "id").sort(byTime).forEach(function (message) {
      var item = entry(message.thread);
      item.words.push(String(message.text || ""), String((answers[message.id] || {}).text || ""));  // 0.1.97: what was said, to search it.
      if (!item.title) item.title = /^pc:/.test(message.thread) ? "Chat de tu PC" : String(message.text);
      if (String(message.at) > item.at) item.at = String(message.at);
    });
    ((pc && pc.chats) || []).forEach(function (chat) {
      var item = entry(chat.thread || "pc:" + chat.id);
      if (!chat.thread || !item.title) item.title = String(chat.title || "Chat").replace(/^📱\s*/, "");
      item.project = chat.project || null;
      (chat.messages || []).forEach(function (message) { item.words.push(String(message.text || "")); });
      if (String(chat.updated_at || "") > item.at) item.at = String(chat.updated_at);
    });
    return order.map(function (key) { var item = entries[key]; item.title = item.title.replace(/\s+/g, " ").slice(0, 90); return item; })
      .sort(function (a, b) { return a.at < b.at ? 1 : a.at > b.at ? -1 : 0; });
  }
  function geminiRequest(items, text) {
    var contents = [], pairs = [];
    for (var index = 0; index + 1 < items.length; index++) {  // Only finished turns, in order.
      if (items[index].role === "me" && items[index + 1].role === "it" && items[index + 1].state === "ok" && items[index + 1].text)
        pairs.push([items[index].text, items[index + 1].text]);
    }
    pairs.slice(-8).forEach(function (pair) {
      contents.push({role: "user", parts: [{text: String(pair[0])}]}, {role: "model", parts: [{text: String(pair[1])}]});
    });
    contents.push({role: "user", parts: [{text: String(text)}]});
    return {systemInstruction: {parts: [{text: GEMINI_SYSTEM}]}, contents: contents};
  }
  function readGemini(reply) {
    if (!reply || reply.error === "sin_clave") return {missingKey: true};
    if (reply.status === 429 || reply.status === 404 || reply.status >= 500 || reply.status === 0) return {retry: true, status: reply.status};
    var data;
    try { data = JSON.parse(reply.body || "{}"); } catch (error) { return {retry: true, status: reply.status}; }
    if (reply.status !== 200) return {error: (data.error && data.error.message) || "Gemini contestó con un error " + reply.status + "."};
    var parts = (((data.candidates || [])[0] || {}).content || {}).parts || [];
    var text = parts.filter(function (part) { return !part.thought && typeof part.text === "string"; }).map(function (part) { return part.text; }).join("").trim();
    if (!text) return {retry: true, status: reply.status};
    var heavy = text.match(/^\s*\[\[(PC|WEB)\]\]\s*(.*)$/);
    if (!heavy) return {text: text};
    return heavy[1] === "WEB" ? {escalate: heavy[2].trim() || "necesita información actual", web: true} : {escalate: heavy[2].trim() || "Gemini dice que es pesado"};
  }
  // Answers come with Markdown (**bold**, lists, `code`): read here as plain pieces, drawn without HTML.
  function shortUrl(url) {  // A bare address, shown short: the site and the start of the path.
    var text = url.replace(/^https?:\/\/(www\.)?/, "").replace(/\/$/, "");
    return text.length > 42 ? text.slice(0, 41) + "…" : text;
  }
  function inlineParts(line) {
    // [title](https://…) and bare https:// addresses become links (0.1.67); only http and https, never other schemes.
    var parts = [], last = 0, match;
    var pattern = /\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)|\*\*([^*\n]+?)\*\*|__([^_\n]+?)__|`([^`\n]+)`|(https?:\/\/[^\s<>()\[\]]*[^\s<>()\[\].,;:!?'"])/g;
    while ((match = pattern.exec(line))) {
      if (match.index > last) parts.push({text: line.slice(last, match.index)});
      if (match[2]) parts.push({text: match[1].replace(/\*\*|__/g, ""), href: match[2]});
      else if (match[6]) parts.push({text: shortUrl(match[6]), href: match[6]});
      else if (match[5] !== undefined) parts.push({text: match[5], code: true});
      else parts.push({text: match[3] || match[4], strong: true});
      last = pattern.lastIndex;
    }
    if (last < line.length) parts.push({text: line.slice(last)});
    return parts;
  }
  function blocks(text) {
    var result = [], fence = null;
    String(text || "").replace(/\r\n?/g, "\n").split("\n").forEach(function (line) {
      if (/^\s*```/.test(line)) {
        if (fence) { result.push({kind: "code", text: fence.join("\n")}); fence = null; } else fence = [];
        return;
      }
      if (fence) { fence.push(line); return; }
      var heading = line.match(/^\s{0,3}#{1,6}\s+(.*)$/), bullet = line.match(/^\s*[-*•]\s+(.*)$/), number = line.match(/^\s*(\d{1,3})[.)]\s+(.*)$/);
      if (!line.trim()) { if (result.length && result[result.length - 1].kind !== "gap") result.push({kind: "gap"}); }
      else if (heading) result.push({kind: "heading", parts: inlineParts(heading[1].replace(/\*\*/g, ""))});
      else if (bullet) result.push({kind: "item", mark: "•", parts: inlineParts(bullet[1])});
      else if (number) result.push({kind: "item", mark: number[1] + ".", parts: inlineParts(number[2])});
      else if (/^\s*(-{3,}|\*{3,})\s*$/.test(line)) result.push({kind: "gap"});
      else result.push({kind: "line", parts: inlineParts(line)});
    });
    if (fence) result.push({kind: "code", text: fence.join("\n")});
    while (result.length && result[result.length - 1].kind === "gap") result.pop();
    return result;
  }
  // 0.1.66: a newer DOBBY saved on the PC is not running until it is restarted there; until then recados use the old one.
  function restartNotice(pc, alive) {
    var saved = (alive && alive.restart) || (pc && pc.restart);
    if (!saved) return "";
    var running = (alive && alive.version) || (pc && pc.version) || "la anterior";
    return "En tu PC está guardada la versión " + saved + ", pero DOBBY sigue abierto con la " + running + ". Reinícialo en la PC (doble clic en " +
      "reiniciar-dobby.cmd, o «Reabrir ahora» en DOBBY) para que funcione lo nuevo, también en los recados.";
  }
  function greeting(hour) {
    return (hour < 5 ? "Buenas noches" : hour < 12 ? "Buenos días" : hour < 20 ? "Buenas tardes" : "Buenas noches") + ", {{owner}}";
  }
  function pcOnline(alive, now) {
    var at = alive && Date.parse(alive.at);
    return {online: Boolean(at) && now - at < 6 * 60000, at: alive && alive.at || null};
  }
  var pure = {emptyMine: emptyMine, union: union, gameData: gameData, play: play, vacancies: vacancies, appearanceOf: appearanceOf,
    closingText: closingText, waiting: waiting, coinText: coinText, ago: ago, routeFor: routeFor, threadMessages: threadMessages,
    conversationView: conversationView, chatList: chatList, geminiRequest: geminiRequest, readGemini: readGemini, blocks: blocks,
    pcOnline: pcOnline, restartNotice: restartNotice, greeting: greeting, GEMINI_MODELS: GEMINI_MODELS, CODE_VERSION: CODE_VERSION,
    connectFrom: connectFrom, request: request, newTask: newTask, newSection: newSection};
  root.DobbyMovil = pure;
  if (typeof module !== "undefined" && module.exports) { module.exports = pure; return; }

  // La pantalla
  var $ = function (id) { return document.getElementById(id); };
  function el(tag, text, className) {
    var node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = text;
    if (className) node.className = className;
    return node;
  }
  function button(text, onClick, className) {
    var node = el("button", text, className); node.type = "button"; node.addEventListener("click", onClick); return node;
  }
  var app = {pc: null, mine: null, alive: null, tab: "chat", gamePage: "streak", jobsFilter: null, saving: false, again: false, mode: "auto", thread: null,
    thinking: {}, hasKey: null, code: null, timer: null, web: false};
  var PENDING = "dobby.celular.pendiente";
  function today() { return J.londonDay(new Date()); }
  function context() { return {now: new Date(), device: app.mine.device}; }
  function toast(text) {
    var box = $("m-toast"); box.textContent = text; box.hidden = false;
    clearTimeout(toast.timer); toast.timer = setTimeout(function () { box.hidden = true; }, 4200);
  }
  function inGoogle() { return Boolean(root.google && root.google.script && root.google.script.run); }
  // Inside Google's page the version 2 code is enough (it serves that page); your own app needs version 3 (the key).
  function neededCode() { return inGoogle() ? 2 : CODE_VERSION; }
  function savedLink() { try { var saved = JSON.parse(root.localStorage.getItem(LINK) || "null"); return saved && saved.url && saved.key ? saved : null; } catch (error) { return null; } }
  function call(name) {
    var args = Array.prototype.slice.call(arguments, 1);
    if (!inGoogle()) {  // Tu propia app (0.1.73): the same functions, through the internet, with the key.
      var saved = savedLink();
      if (!saved) return Promise.reject(new Error("Conecta esta app con tus datos (falta la llave)."));
      return request(root.fetch.bind(root), saved, name, args);
    }
    return new Promise(function (resolve, reject) {
      var runner = root.google.script.run.withSuccessHandler(resolve).withFailureHandler(function (error) { reject(error instanceof Error ? error : new Error(String(error))); });
      if (typeof runner[name] !== "function") return reject(new Error("El código de Google no tiene «" + name + "»."));
      runner[name].apply(runner, args);
    });
  }
  function parse(text) { try { return text ? JSON.parse(text) : null; } catch (error) { return null; } }
  function cached() { try { return JSON.parse(root.localStorage.getItem(LAST) || "null"); } catch (error) { return null; } }
  function keepCopy(data, at) { try { root.localStorage.setItem(LAST, JSON.stringify({at: at || new Date().toISOString(), data: data})); } catch (error) { /* Only a copy for when there is no signal. */ } }
  function remember() { try { root.localStorage.setItem(PENDING, JSON.stringify(app.mine)); } catch (error) { /* Without storage it waits in memory. */ } }
  function stored() { try { return parse(root.localStorage.getItem(PENDING)); } catch (error) { return null; } }

  function timedRead(promise) {
    var timer;
    var timeout = new Promise(function (_, reject) {
      timer = setTimeout(function () { reject(new Error("Google Drive tardó demasiado en responder.")); }, 45000);
    });
    return Promise.race([promise, timeout]).finally(function () { clearTimeout(timer); });
  }
  function showReadStatus(message, retry) {
    document.querySelector("main").hidden = !app.mine;
    ["m-new", "m-menu", "m-title-box", "m-shop-button"].forEach(function (id) { $(id).disabled = !app.mine; });
    $("m-load").hidden = !message;
    $("m-load-text").textContent = message || "";
    $("m-load-retry").hidden = !retry;
    $("m-load-connect").hidden = !retry || inGoogle();
  }
  function load(verifiedVersion) {
    if (app.reading) return app.reading;
    var notice = "Leyendo tus datos de Google Drive…";
    showReadStatus(notice, false);
    $("m-sync").textContent = notice; $("m-sync").classList.remove("error");
    if (verifiedVersion) app.code = Number(verifiedVersion);
    else call("version").then(function (number) { app.code = Number(number) || 1; }, function () { app.code = 1; }).then(renderChat);
    call("geminiTieneClave").then(function (has) { app.hasKey = Boolean(has); }, function () { app.hasKey = false; }).then(renderChat);
    app.reading = timedRead(call("datos")).then(function (data) {
      applyCopy(data);
      keepCopy(data);
      showReadStatus("", false);
      return true;
    }).catch(function (error) {
      var copy = !app.mine && cached();
      var problem = "No pude abrir tus datos. " + error.message;
      if (/Falta la carpeta|No encontré la carpeta/i.test(error.message)) {
        problem += " En DOBBY de tu PC, pulsa Ajustes → Celular → Sincronizar ahora. En Drive comprueba que la carpeta DOBBY-celular que usa la PC contiene datos.";
      }
      if (copy && copy.data) {
        try { applyCopy(copy.data); problem += " Estás usando la copia de " + ago(copy.at, Date.now()) + "."; }
        catch (copyError) { problem += " La copia de este celular tampoco se pudo abrir."; }
      }
      showReadStatus(problem, true);
      $("m-sync").textContent = problem; $("m-sync").classList.add("error");
      return false;
    }).finally(function () { app.reading = null; });
    return app.reading;
  }
  function applyCopy(data) {
    if (!data || typeof data !== "object" || !("pc" in data)) throw new Error("Google devolvió una copia que DOBBY no reconoce.");
    var previous = {pc: app.pc, alive: app.alive, mine: app.mine, thread: app.thread};
    try { use(data); }
    catch (error) { Object.assign(app, previous); throw error; }
  }
  function use(data) {
    function readFile(name, filename) {
      if (data[name] == null) return null;
      var copy = parse(data[name]);
      if (!copy || typeof copy !== "object" || Array.isArray(copy)) throw new Error("No pude leer " + filename + " de tu Drive.");
      return copy;
    }
    app.pc = readFile("pc", "pc.json");
    app.alive = parse(data.vivo);
    var saved = readFile("celular", "celular.json"), local = stored();
    var device = (saved && saved.device) || (local && local.device) || "celular-" + J.newId().slice(0, 8);
    app.mine = Object.assign(emptyMine(device), saved || {});
    // What did not reach Drive last time (no signal) is joined back and saved now.
    if (local && local.format === "dobby-celular-1") {
      ["events", "vacancy_changes", "applications"].forEach(function (key) { app.mine[key] = union([app.mine[key], local[key]], "id"); });
      app.mine.rewards = union([app.mine.rewards, local.rewards], "id");
      app.mine.tasks = union([app.mine.tasks, local.tasks], "id");
      app.mine.sections = union([app.mine.sections, local.sections], "id");
      app.mine.rules = union([app.mine.rules, local.rules], "from_week");
      app.mine.region = newest(app.mine.region, local.region);
      app.mine.appearance = newest(app.mine.appearance, local.appearance);
      app.mine.messages = union([app.mine.messages, local.messages], "id");
      app.mine.job_requests = union([app.mine.job_requests, local.job_requests], "id");
      app.mine.elf_answers = union([app.mine.elf_answers, local.elf_answers], "id");
      app.mine.restart_requests = union([app.mine.restart_requests, local.restart_requests], "id");
    }
    if (!app.thread) app.thread = app.mine.thread || J.newId();
    root.DobbyRegion.adopt(newest(app.pc && app.pc.region, app.mine.region));
    if (!app.mine.started_week) app.mine.started_week = J.monday(today());
    render();
    if (local && JSON.stringify(local) !== JSON.stringify(saved)) save();
  }
  function save(message) {
    app.mine.saved_at = J.stamp(new Date());
    remember();
    if (app.saving) { app.again = true; return Promise.resolve(); }
    app.saving = true;
    var sent = JSON.stringify(app.mine);
    return call("guardar", sent).then(function (text) {
      // Another tap or message arrived while Google was saving. Send the newer copy next.
      if (app.again || JSON.stringify(app.mine) !== sent) { app.again = true; remember(); return; }
      var merged = parse(text);
      if (!merged || merged.format !== "dobby-celular-1") throw new Error("Google no confirmó la copia guardada.");
      app.mine = Object.assign(emptyMine(app.mine.device), merged);
      var copy = cached();
      if (copy && copy.data) { copy.data.celular = text; keepCopy(copy.data, copy.at); }
      try { root.localStorage.removeItem(PENDING); } catch (error) { /* Nothing to clear. */ }
      if (message) toast(message);
    }).catch(function (error) {
      toast("No se guardó en tu Drive (" + error.message + "). Queda en este celular y se guarda al volver a abrir.");
    }).then(function () {
      app.saving = false; render();
      if (app.again) { app.again = false; return save(); }
    });
  }
  function celebrate(before, after, extra) {
    var gained = after.view.balance - before.view.balance, goal = false, streak = false;
    var old = {};
    before.result.derived.forEach(function (item) { old[item.id] = true; });
    after.result.derived.forEach(function (item) {
      if (!old[item.id] && item.reason === "weekly_goal") goal = true;
      if (!old[item.id] && item.reason === "streak_bonus") streak = true;
    });
    if (after.view.album.ready.some(function (day) { return !before.view.album.ready.includes(day); })) extra = (extra ? extra + " " : "") + "¡Ganaste un sobre!";
    if (!gained && !extra) return null;
    return (gained ? (gained > 0 ? "+" : "") + coinText(gained) + " monedas" : "") + (goal ? " · ¡Meta de la semana cumplida!" : "")
      + (streak ? " · ¡Bono de racha!" : "") + (extra ? (gained ? " · " : "") + extra : "") + " · Tienes 🪙 " + coinText(after.view.balance) + ".";
  }
  function act(change, message) {  // Run a change, save it and say what it did.
    var before = play(app.pc, app.mine, today());
    var problem = change(before);
    if (problem) { toast(problem); return; }
    var after = play(app.pc, app.mine, today());
    render();
    save(celebrate(before, after, message) || message || "Guardado en tu Drive.");
  }

  function setState(item, state, note) {
    act(function (game) {
      app.mine.events = app.mine.events.concat(J.onState(game.result, game.rules, item, state, context()));
      app.mine.vacancy_changes = app.mine.vacancy_changes.concat([{id: J.newId(), vacancy: item.id, state: state, note: note || "", at: J.stamp(new Date())}]);
    }, STATE_NAMES[state] + ": " + item.title);
  }
  function askNote(item) {
    var box = $("m-ask"), note = $("m-ask-note");
    note.value = ""; box.hidden = false; setTimeout(function () { note.focus(); }, 50);
    $("m-ask-ok").onclick = function () {
      if (!note.value.trim()) { toast("Escribe cómo la enviaste: enlace, correo o fecha."); return; }
      box.hidden = true; setState(item, "enviada", note.value.trim());
    };
    $("m-ask-cancel").onclick = function () { box.hidden = true; };
  }

  // Chat con DOBBY
  function online() { return pcOnline(app.alive, Date.now()); }
  function formatted(text) {  // Bold, lists, headings, code and links from the answer's Markdown, with text nodes only.
    var box = document.createDocumentFragment();
    function pieces(parts, into) {
      parts.forEach(function (part) {
        if (part.href) {
          var link = el("a", part.text); link.href = part.href; link.target = "_blank"; link.rel = "noopener noreferrer";
          into.appendChild(link);
        } else into.appendChild(part.strong ? el("b", part.text) : part.code ? el("code", part.text) : document.createTextNode(part.text));
      });
      return into;
    }
    blocks(text).forEach(function (block) {
      if (block.kind === "gap") box.appendChild(el("div", null, "m-gap"));
      else if (block.kind === "code") box.appendChild(el("pre", block.text));
      else if (block.kind === "item") { var row = el("div", null, "m-li"); row.appendChild(el("span", block.mark, "m-mark-li")); row.appendChild(pieces(block.parts, el("span"))); box.appendChild(row); }
      else box.appendChild(pieces(block.parts, el("div", null, block.kind === "heading" ? "m-h" : "m-line")));
    });
    return box;
  }
  function dots(label) {
    var span = el("span", null, "m-dots"); span.setAttribute("aria-hidden", "true");
    for (var index = 0; index < 3; index++) span.appendChild(el("i"));
    var box = document.createDocumentFragment(); box.appendChild(document.createTextNode(label)); box.appendChild(span);
    return box;
  }
  function showLast(node) {  // The newest message in sight, above the box where he types (also on iPhone).
    var form = $("m-chat-form"), rect = node.getBoundingClientRect(), view = root.innerHeight || document.documentElement.clientHeight;
    var limit = view - $("m-dock").offsetHeight - (form.hidden ? 0 : form.offsetHeight) - 12, top = 70;
    if (rect.height > limit - top) root.scrollBy(0, rect.top - top);  // A long answer: from its beginning.
    else if (rect.bottom > limit) root.scrollBy(0, rect.bottom - limit);
  }
  function pcLine(state) {
    return state.online ? "Tu PC está prendida: un recado se contesta en 1–2 min."
      : state.at ? "Tu PC está apagada (última vez " + ago(state.at, Date.now()) + "): los recados se contestan al prenderla." : "Tu PC todavía no ha dado señales.";
  }
  function localHour() { return Number(root.DobbyRegion.parts(new Date()).hour); }
  var MODE_NAMES = {auto: "Auto", gemini: "Gemini gratis", pc: "Mi PC", elfo: "{{free_mode}}"};
  var TAB_NAMES = {game: "Racha y monedas", jobs: "Vacantes", apply: "Registrar CV", style: "Estilo"};
  function renderTop() {
    var state = online(), title = TAB_NAMES[app.tab];
    if (!title) {
      var entry = app.mine && chatList(app.pc, app.mine).filter(function (item) { return item.key === app.thread; })[0];
      title = entry ? entry.title : "DOBBY";
    }
    var game = app.tab === "game", shop = game && app.gamePage === "shop", tasks = game && app.gamePage === "tasks";
    var album = game && app.gamePage === "album";
    if (album) title = "Mi álbum";
    if (shop || tasks) title = shop ? "Tienda" : "Mis tareas";
    $("m-title").textContent = title;
    $("m-new").hidden = game;
    $("m-shop-button").hidden = !game || shop;
    $("m-progress-button").hidden = !shop && !album;
    $("m-shop-button").setAttribute("aria-pressed", String(shop));
    $("m-shop").hidden = !shop;
    $("m-game-progress").hidden = shop;
    var current = game ? "game" : app.tab === "jobs" ? "jobs" : app.tab === "chat" ? (app.mode === "elfo" ? "elfo" : "chat") : "";
    var notes = notifications(), important = notes.some(function (note) { return note.important; });
    // Something important (restart DOBBY, old Google code): the bell turns orange and shows even on the Racha.
    $("m-bell").hidden = !notes.length || (game && !important); $("m-bell-count").textContent = notes.length > 9 ? "9+" : String(notes.length);
    $("m-bell").classList.toggle("important", important);
    $("m-bell").setAttribute("aria-label", "Notificaciones: " + notes.length);
    document.querySelectorAll("[data-dock]").forEach(function (item) {
      if (item.getAttribute("data-dock") === current) item.setAttribute("aria-current", "page");
      else item.removeAttribute("aria-current");
    });
    $("m-pc").className = "m-dot" + (state.online ? " on" : "");
    $("m-title-box").setAttribute("aria-label", title + ". " + pcLine(state));
    document.querySelectorAll(".m-nav[data-tab]").forEach(function (item) {
      if (item.getAttribute("data-tab") === app.tab) item.setAttribute("aria-current", "page"); else item.removeAttribute("aria-current");
    });
  }
  function renderChat() {
    if (!app.mine || app.tab !== "chat") return;
    var state = online(), key = app.thread, onPc = /^pc:/.test(key);
    var code = $("m-code");
    code.hidden = !(app.code && app.code < neededCode()) || !onScreenOnce("sys:code:" + neededCode());
    code.textContent = inGoogle() ? "Actualiza el código de Google para usar Gemini: en tu PC, DOBBY → Ajustes → Celular → Copiar el código, pégalo en tu proyecto de script.google.com y Implementar → Gestionar implementaciones → Editar → Nueva versión."
      : "Tu código de Google es viejo: en tu PC, DOBBY → Ajustes → Celular → Tu propia app, y sigue los pasos para la versión " + CODE_VERSION + ".";
    var items = conversationView(app.pc, app.mine, key, app.thinking), list = $("m-chat-list"), nodes = [];
    var entry = chatList(app.pc, app.mine).filter(function (item) { return item.key === key; })[0];
    $("m-hello").hidden = items.length > 0;
    $("m-hello-text").textContent = greeting(localHour());
    var view = play(app.pc, app.mine, today()).view;
    var daily = view.tasks.filter(function (task) { return task.today; });
    var next = daily.find(function (task) { return !task.done; });
    $("m-idea-tasks").textContent = next ? next.name : daily.length ? "Todas completas por hoy" : "Ver mis tareas";
    $("m-idea-streak").textContent = view.days.current + (view.days.current === 1 ? " día seguido" : " días seguidos");
    $("m-hello-pc").textContent = "¿Qué tienes en mente?";
    $("m-key").hidden = onPc || app.hasKey !== false || app.mode !== "gemini";
    $("m-mode").hidden = onPc;
    $("m-mode-name").textContent = MODE_NAMES[app.mode];
    $("m-chat-web").setAttribute("aria-pressed", String(app.web));
    var elfo = !onPc && app.mode === "elfo";
    $("m-chat-note").hidden = !onPc && !app.web && !elfo;
    $("m-chat-note").textContent = onPc ? "💻 Chat de tu PC" + (entry && entry.project ? " · " + entry.project : "") + ": lo que escribas va como recado a esta conversación."
      : elfo ? "🤖 {{free_mode}}: tu PC hace cosas por ti (archivos, comandos, apps). Antes de cada acción te pregunta aquí; tarda 1–3 min en ir y volver por Drive."
      : "🌐 El próximo mensaje va a tu PC y busca en internet.";
    items.forEach(function (item) {
      if (item.role === "me") { nodes.push(el("div", item.text, "m-msg me")); return; }
      var bubble = el("div", null, "m-msg it" + (item.state === "ok" ? "" : item.state === "problem" ? " problem" : " wait"));
      bubble.appendChild(el("span", item.who, "m-who"));
      if (item.why) bubble.appendChild(el("span", item.why, "m-why"));
      if (item.state === "thinking") bubble.appendChild(dots("Pensando"));
      else if (item.state === "wait" && elfQuestion(item.id)) bubble.appendChild(elfCard(item.id));
      else if (item.state === "wait") bubble.appendChild(dots(state.online ? "Esperando a tu PC, que está prendida" : "Esperando a que prendas tu PC"));
      else bubble.appendChild(formatted(item.text));
      nodes.push(bubble);
    });
    list.replaceChildren.apply(list, nodes);
    // Something new (a message, an answer, «Pensando…»): down to it.
    var seen = key + ":" + items.length + ":" + items.map(function (item) { return item.state || ""; }).join(",");
    if (seen !== app.seen && items.length && list.lastChild) showLast(list.lastChild);
    app.seen = seen;
    watch();
  }
  function open(key) {
    app.thread = key; app.tab = "chat"; app.seen = null;
    // Opening the chat reads what your PC answered there: its notifications go away.
    if (app.mine) (app.mine.messages || []).forEach(function (message) { if (message.thread === key && ((app.pc && app.pc.answers) || {})[message.id]) dismiss("pc:" + message.id); });
    var mineHere = app.mine ? (app.mine.messages || []).filter(function (message) { return message.thread === key; }) : [];
    if (mineHere.length) app.mode = mineHere[mineHere.length - 1].elfo ? "elfo" : app.mode === "elfo" ? "auto" : app.mode;  // An free mode chat continues in free mode.
    if (app.mine) app.mine.thread = key;
    closeDrawer(); render(); root.scrollTo(0, 0);
  }
  function renderChatList() {
    var box = $("m-chats-list"), now = Date.now(), nodes = [];
    var all = chatList(app.pc, app.mine), query = $("m-chats-search").value.trim().toLowerCase();
    // 0.1.96: los 4 más recientes; los demás, buscándolos o con «Ver todos tus chats» (0.1.97). La búsqueda también lee lo que se dijo.
    function said(entry) {
      var hit = (entry.words || []).filter(function (text) { return text.toLowerCase().indexOf(query) >= 0; })[0];
      if (!hit) return null;
      var at = hit.toLowerCase().indexOf(query);
      return (at > 30 ? "…" : "") + hit.slice(Math.max(0, at - 30), at + query.length + 50).replace(/\s+/g, " ") + "…";
    }
    var entries = query ? all.filter(function (entry) { return (String(entry.title || "") + " " + String(entry.project || "")).toLowerCase().indexOf(query) >= 0 || said(entry); })
      : app.allChats ? all : all.slice(0, 4);
    $("m-chats-label").textContent = app.allChats && !query ? "Todos tus chats · " + all.length : "Recientes";
    var count = notifications().length;
    $("m-notes-count").textContent = count ? " · " + count : "";
    if (!app.pc || !Array.isArray(app.pc.chats)) nodes.push(el("p", "Los chats de tu PC aparecen aquí cuando tu PC tenga DOBBY 0.1.65 o más nuevo prendido (o si en Ajustes → Celular están apagados).", "m-fine m-drawer-label"));
    if (!entries.length) nodes.push(el("p", "Todavía no hay chats.", "m-fine m-drawer-label"));
    entries.forEach(function (entry) {
      var item = button("", function () { open(entry.key); }, "m-chat-item");
      item.appendChild(el("strong", entry.title || "Chat"));
      item.appendChild(el("span", (entry.phone ? "📱 Celular" : "💻 PC") + (entry.project ? " · " + entry.project : "") + (entry.at ? " · " + ago(entry.at, now) : ""), "m-fine"));
      var snippet = query && (String(entry.title || "").toLowerCase().indexOf(query) < 0) && said(entry);
      if (snippet) item.appendChild(el("span", "«" + snippet + "»", "m-fine m-chat-snippet"));
      if (app.tab === "chat" && entry.key === app.thread) item.setAttribute("aria-current", "true");
      nodes.push(item);
    });
    if (!query && all.length > 4)
      nodes.push(button(app.allChats ? "Ver solo los recientes" : "Ver todos tus chats (" + all.length + ")", function () { app.allChats = !app.allChats; renderChatList(); }, "m-link m-all-chats"));
    if (query && !entries.length) nodes.push(el("p", "Ningún chat dice «" + query + "».", "m-fine m-drawer-label"));
    box.replaceChildren.apply(box, nodes);
  }
  // free mode desde el celular (0.1.96): la pregunta de tu PC y tu «Sí» o «No», que vuelve por Drive.
  function elfQuestion(id) {
    var question = id && ((app.pc && app.pc.elf_questions) || {})[id];
    if (!question) return null;
    var answered = (app.mine.elf_answers || []).some(function (item) { return item.permission === question.id; });
    return answered ? Object.assign({answered: true}, question) : question;
  }
  function elfCard(id) {
    var question = elfQuestion(id), box = el("div", null, "m-elf");
    box.appendChild(el("strong", "🤖 " + (question.title || "Tu PC pide permiso") + (question.provider ? " · " + question.provider : "")));
    if (question.target) box.appendChild(el("code", question.target, "m-elf-target"));
    if (question.note) box.appendChild(el("span", question.note, "m-fine"));
    if (question.diff && question.diff.length) { var diff = el("pre", question.diff.join("\n"), "m-elf-diff"); box.appendChild(diff); }
    if (question.warning) box.appendChild(el("span", "⚠️ " + question.warning, "m-fine"));
    if (question.answered) { box.appendChild(dots("Respuesta enviada; tu PC sigue en 1–2 min")); return box; }
    var row = el("div", null, "m-actions");
    function choose(choice, label, kind) {
      row.appendChild(button(label, function () {
        app.mine.elf_answers = union([app.mine.elf_answers, [{id: J.newId(), request: question.request, permission: question.id, choice: choice, at: J.stamp(new Date())}]], "id");
        render(); save("Respuesta enviada: tu PC sigue en 1–2 min.");
      }, kind));
    }
    if (question.options && question.options.length) question.options.forEach(function (option, index) { choose(option.id, option.label, index ? "" : "m-primary"); });
    else choose("allow", "Sí, hazlo", "m-primary");
    choose("deny", "No");
    choose("stop", "No, y detener");
    box.appendChild(row);
    box.appendChild(el("span", "Si no contestas en 15 min cuenta como «No».", "m-fine"));
    return box;
  }
  // Notificaciones (0.1.96): lo que tu PC terminó, en un solo lugar; las quitas y no vuelven en este celular.
  var SEEN_NOTES = "dobby.avisos.quitados";
  function dismissed() { try { return parse(root.localStorage.getItem(SEEN_NOTES)) || {}; } catch (error) { return {}; } }
  function dismiss(id) {
    var gone = dismissed(); gone[id] = Date.now();
    var keys = Object.keys(gone).sort(function (a, b) { return gone[b] - gone[a]; }).slice(0, 300), kept = {};
    keys.forEach(function (key) { kept[key] = gone[key]; });
    try { root.localStorage.setItem(SEEN_NOTES, JSON.stringify(kept)); } catch (error) { /* It shows again next time. */ }
  }
  var ON_SCREEN = "dobby.avisos.en-pantalla";
  function onScreenOnce(id) {  // True during the first 12 s this notice is ever shown on this phone.
    var shown = {};
    try { shown = parse(root.localStorage.getItem(ON_SCREEN)) || {}; } catch (error) { shown = {}; }
    if (!shown[id]) {
      shown[id] = Date.now();
      try { root.localStorage.setItem(ON_SCREEN, JSON.stringify(shown)); } catch (error) { /* Then it may show once more. */ }
      setTimeout(render, 12500);
    }
    return Date.now() - shown[id] < 12000;
  }
  function hideOnScreen(id) {
    var shown = {};
    try { shown = parse(root.localStorage.getItem(ON_SCREEN)) || {}; } catch (error) { shown = {}; }
    shown[id] = 1;
    try { root.localStorage.setItem(ON_SCREEN, JSON.stringify(shown)); } catch (error) { /* Hidden for now anyway. */ }
  }
  function restartId() { return "sys:restart:" + ((app.alive && app.alive.restart) || (app.pc && app.pc.restart) || ""); }
  function systemNotes() {
    var notes = [], restart = restartNotice(app.pc, app.alive);
    if (restart) {
      // 0.1.98: «Reiniciar DOBBY» from here; if not, the PC restarts by itself 2 h after saving the new version.
      var saved = (app.alive && app.alive.restart) || (app.pc && app.pc.restart), when = (app.alive && app.alive.restart_at) || (app.pc && app.pc.restart_at);
      var asked = (app.mine.restart_requests || []).some(function (item) { return item.version === saved; });
      var text = asked ? "Pediste reiniciarlo: tu PC lo hace en 1–2 min, cuando termine lo que esté haciendo."
        : "Tu PC tiene guardada la " + saved + " pero sigue con la anterior." + (when ? " Se reinicia sola a eso de las " + Number(root.DobbyRegion.parts(new Date(when)).hour) + " h si no la estás usando." : "");
      notes.push({id: restartId(), icon: "⚠️", important: true, title: "Reinicia DOBBY en tu PC", text: text, at: (app.alive && app.alive.at) || null, go: function () {},
        action: asked ? null : {label: "Reiniciar DOBBY", run: function () {
          app.mine.restart_requests = union([app.mine.restart_requests, [{id: J.newId(), version: saved, at: J.stamp(new Date())}]], "id");
          render(); renderNotes(); save("Tu PC se reinicia en 1–2 min, cuando termine lo que esté haciendo.");
        }}});
    }
    if (app.code && app.code < neededCode())
      notes.push({id: "sys:code:" + neededCode(), icon: "⚠️", important: true, title: "Actualiza el código de Google", text: $("m-code").textContent || "Tu código de Google es viejo: en tu PC, Ajustes → Celular → Tu propia app.", go: function () {}});
    return notes;
  }
  function notifications() {
    if (!app.mine) return [];
    var gone = dismissed(), notes = systemNotes(), answers = (app.pc && app.pc.answers) || {}, questions = (app.pc && app.pc.elf_questions) || {};
    (app.mine.messages || []).forEach(function (message) {
      if (message.route !== "pc") return;
      if (questions[message.id] && !elfQuestion(message.id).answered)
        notes.push({id: "elf:" + questions[message.id].id, icon: "🤖", title: "{{free_mode}} pide permiso", text: questions[message.id].title + ": " + String(questions[message.id].target || "").slice(0, 80), at: message.at, go: function () { open(message.thread); }});
      var answer = answers[message.id];
      if (answer && !(app.tab === "chat" && app.thread === message.thread) && Date.now() - Date.parse(answer.at || message.at) < 3 * 86400000)
        notes.push({id: "pc:" + message.id, icon: answer.status === "ok" ? "💻" : "⚠️", title: answer.status === "ok" ? "Tu PC contestó" : "Tu PC no pudo contestar",
          text: "«" + String(message.text).slice(0, 60) + "»", at: answer.at || message.at, go: function () { open(message.thread); }});
    });
    jobAsked().forEach(function (request) {
      var answer = jobAnswers()[request.id];
      if (!answer) return;
      var linkedin = /^li_/.test(request.kind);
      var text = answer.error ? answer.error : linkedin ? (answer.done || "Post nuevo: «" + (answer.title || "") + "»") : request.kind === "rate" ? (VERDICTS[answer.verdict] || "") + " · " + (answer.title || "")
        : request.kind === "cv" ? (answer.action === "reused" ? "Te sirve tu CV «" : "CV nuevo: «") + ((answer.cv || {}).title || "") + "»" : "Agregado a Tus CV: «" + ((answer.cv || {}).title || "") + "»";
      notes.push({id: "job:" + request.id, icon: answer.error ? "⚠️" : linkedin ? "💼" : request.kind === "rate" ? "✨" : "📄", text: text, at: answer.at || request.at, request: request,
        title: linkedin ? liLabel(request) : request.kind === "rate" ? "Plaza calificada" : request.kind === "cv" ? "CV listo" : "CV agregado",
        go: function () { if (linkedin) app.liTool = true; navigate("jobs"); }});
    });
    return notes.filter(function (note) { return !gone[note.id]; }).sort(function (a, b) {
      return (b.important ? 1 : 0) - (a.important ? 1 : 0) || (String(b.at) < String(a.at) ? -1 : 1);  // Important first.
    });
  }
  function renderNotes() {
    var list = $("m-notes-list"), notes = notifications();
    if (!notes.length) { list.replaceChildren(el("p", "No tienes notificaciones.", "m-fine")); return; }
    list.replaceChildren.apply(list, notes.map(function (note) {
      var row = el("div", null, "m-note" + (note.important ? " important" : "")), body = button("", function () { $("m-notes").hidden = true; note.go(); }, "m-note-body");
      body.appendChild(el("span", note.icon, "m-note-icon"));
      var words = el("span", null, "m-note-words"); words.appendChild(el("strong", note.title)); words.appendChild(el("span", note.text, "m-fine"));
      if (note.at) words.appendChild(el("span", ago(note.at, Date.now()), "m-fine"));
      body.appendChild(words); row.appendChild(body);
      if (note.request && note.request.kind === "cv" && !jobAnswers()[note.request.id].error && (jobAnswers()[note.request.id].cv || {}).pdf)
        row.appendChild(button("Bajar", function () { downloadCv(jobAnswers()[note.request.id].cv); }));
      if (note.action) row.appendChild(button(note.action.label, note.action.run, "m-primary"));
      var close = button("✕", function () { dismiss(note.id); renderNotes(); render(); }, "m-note-close"); close.setAttribute("aria-label", "Quitar: " + note.title);
      row.appendChild(close);
      return row;
    }));
  }
  function openNotes() { renderNotes(); $("m-notes").hidden = false; }
  function openDrawer() {
    if (app.mine) renderChatList();
    $("m-drawer").hidden = false; $("m-menu").setAttribute("aria-expanded", "true");
    refresh();
  }
  function closeDrawer() { $("m-drawer").hidden = true; $("m-menu").setAttribute("aria-expanded", "false"); }
  function openModes() {
    document.querySelectorAll(".m-option[data-mode]").forEach(function (option) { option.setAttribute("aria-pressed", String(option.getAttribute("data-mode") === app.mode)); });
    $("m-modes").hidden = false;
  }
  function fit() {  // The box grows with the text, up to a few lines; «Enviar» only with something to send.
    var text = $("m-chat-text");
    text.style.height = "auto"; text.style.height = Math.min(text.scrollHeight, 168) + "px";
    $("m-chat-send").disabled = !text.value.trim();
  }
  function watch() {  // While a recado waits and the app is open, read Drive every 30 s to bring its answer.
    var pending = (app.mine.messages || []).some(function (message) { return message.route === "pc" && !((app.pc && app.pc.answers) || {})[message.id]; })
      || (app.mine.job_requests || []).some(function (request) { return !jobAnswers()[request.id]; });
    // 0.1.96: with free mode waiting on you, every 15 s; otherwise every 20 s (before, 30 s).
    var every = pending && Object.keys((app.pc && app.pc.elf_questions) || {}).length ? 15000 : 20000;
    if (app.timer && (!pending || app.every !== every)) { clearInterval(app.timer); app.timer = null; }
    if (pending && !app.timer) { app.every = every; app.timer = setInterval(function () { if (!document.hidden) refresh(); }, every); }
  }
  function refresh() {
    return call("datos").then(function (data) {
      app.pc = parse(data && data.pc) || app.pc; app.alive = parse(data && data.vivo) || app.alive;
      render();
    }).catch(function () { /* Next time. */ });
  }
  function keep(message) {
    app.mine.messages = union([app.mine.messages, [message]], "id");
    app.mine.thread = app.thread;
  }
  function toPc(message, reason, web) {
    var copy = Object.assign({}, message, {route: "pc", reason: reason || message.reason || "", web: Boolean(web || message.web), updated_at: J.stamp(new Date())});
    if (message.elfo) copy.elfo = true;
    delete copy.answer;
    keep(copy); render();
    save(online().online ? "Recado enviado: tu PC está prendida y contesta en 1–2 min." : "Recado guardado: tu PC lo contesta cuando la prendas.");
  }
  // A model that ran out of free quota rests 15 minutes, so the next question does not wait for it.
  var REST = "dobby.celular.gemini";
  function resting() { try { return parse(root.localStorage.getItem(REST)) || {}; } catch (error) { return {}; } }
  function rest(model) {
    var saved = resting(); saved[model] = Date.now() + 15 * 60000;
    try { root.localStorage.setItem(REST, JSON.stringify(saved)); } catch (error) { /* It just asks it again next time. */ }
  }
  function askGemini(message, history, index, notes) {
    notes = notes || [];
    var saved = resting();
    while (index < GEMINI_MODELS.length && saved[GEMINI_MODELS[index]] > Date.now() && index < GEMINI_MODELS.length - 1) {
      notes.push(GEMINI_MODELS[index] + " descansa (sin cuota)"); index++;
    }
    if (index >= GEMINI_MODELS.length) {
      delete app.thinking[message.id];
      if (app.mode === "gemini") {
        message.answer = {text: "Gemini no pudo contestar ahora (se acabó la cuota del día o no hay conexión). Prueba con «Mi PC».", model: null,
          note: notes.join(" · "), at: J.stamp(new Date()), status: "error"};
        keep(message); render(); return save();
      }
      return toPc(message, "Gemini no pudo ahora (" + notes.join(" · ") + ")");
    }
    var model = GEMINI_MODELS[index];
    call("gemini", model, geminiRequest(history, message.text)).then(function (reply) {
      var result = readGemini(reply);
      if (result.retry) {
        if (result.status === 429) rest(model);
        notes.push(model + " no respondió (" + (result.status || "sin conexión") + ")");
        return askGemini(message, history, index + 1, notes);
      }
      delete app.thinking[message.id];
      if (result.missingKey) {
        app.hasKey = false;
        if (app.mode !== "gemini") return toPc(message, "falta la clave de Gemini");
        message.answer = {text: "Falta tu clave de Gemini: pégala arriba y vuelve a preguntar.", model: null, at: J.stamp(new Date()), status: "error"};
        keep(message); render(); return save();
      }
      if (result.escalate) return toPc(message, "Gemini dice: " + result.escalate, result.web);
      message.answer = result.error ? {text: result.error, model: model, at: J.stamp(new Date()), status: "error"} : {text: result.text, model: model, at: J.stamp(new Date())};
      if (notes.length) message.answer.note = notes.join(" · ");
      message.updated_at = J.stamp(new Date());
      keep(message); render(); save();
    }, function (error) {
      if (/no tiene «gemini»/.test(error.message)) { delete app.thinking[message.id]; app.code = 1; return toPc(message, "falta actualizar el código de Google"); }
      notes.push(model + " no respondió (" + error.message + ")");
      return askGemini(message, history, index + 1, notes);
    });
  }
  function send(text) {
    var key = app.thread, onPc = /^pc:/.test(key);
    var decision = onPc ? {route: "pc", reason: "sigue un chat de tu PC"} : app.mode === "pc" ? {route: "pc", reason: "elegiste Mi PC"}
      : app.mode === "gemini" ? {route: "gemini"} : routeFor(text);
    if (app.web) decision = {route: "pc", reason: decision.route === "pc" && decision.reason ? decision.reason : "pediste buscar en internet", web: true};
    if (decision.route === "gemini" && app.mode === "auto" && (app.hasKey === false || (app.code && app.code < neededCode())))
      decision = {route: "pc", reason: app.hasKey === false ? "falta la clave de Gemini" : "falta actualizar el código de Google"};
    var history = conversationView(app.pc, app.mine, key, app.thinking), now = J.stamp(new Date());
    if (!onPc && app.mode === "elfo") decision = {route: "pc", reason: "{{free_mode}}"};  // 0.1.96: tu PC actúa, pidiéndote permiso aquí.
    var message = {id: J.newId(), thread: key, at: now, updated_at: now, text: text, route: decision.route, reason: decision.reason || ""};
    if (!onPc && app.mode === "elfo") message.elfo = true;
    if (onPc) message.conversation = key.slice(3);
    app.web = false;
    if (decision.route === "pc") return toPc(message, decision.reason, decision.web);
    app.thinking[message.id] = true; keep(message); render();
    askGemini(message, history, 0);
  }

  // Racha y monedas
  function card(title, big, small, className) {
    var box = el("div", null, "m-card " + (className || ""));
    box.appendChild(el("span", title, "m-fine")); box.appendChild(el("strong", big)); box.appendChild(el("span", small, "m-fine"));
    return box;
  }
  function weeksText(value) { return value + (value === 1 ? " semana" : " semanas"); }
  // Racha y monedas con estilo de juego (0.1.73): llamas, días de la semana, botones gorditos y colores vivos.
  // Siempre oscuro y con sus propios colores (body.m-duo-on en movil.css), aunque Estilo diga claro.
  var DAY_LETTERS = ["L", "M", "X", "J", "V", "S", "D"];
  function svgFlame(className) {
    var ns = "http://www.w3.org/2000/svg", svg = document.createElementNS(ns, "svg"), path = document.createElementNS(ns, "path"), core = document.createElementNS(ns, "path");
    svg.setAttribute("viewBox", "0 0 48 60"); svg.setAttribute("class", className || "d-flame"); svg.setAttribute("aria-hidden", "true");
    path.setAttribute("d", "M24 2c3 9 15 15 15 31 0 11-7 20-15 20S9 44 9 33c0-7 3-12 7-15 0 6 3 9 6 9-2-8 0-17 2-25Z"); path.setAttribute("class", "d-flame-out");
    core.setAttribute("d", "M24 30c2 5 8 7 8 14 0 5-4 9-8 9s-8-4-8-9c0-4 2-6 4-8 0 3 1 4 3 4-1-4 0-7 1-10Z"); core.setAttribute("class", "d-flame-in");
    svg.appendChild(path); svg.appendChild(core);
    return svg;
  }
  function chunky(text, onClick, color) { return button(text, onClick, "d-btn" + (color ? " " + color : "")); }
  function duoBar(percent, color) {
    var bar = el("div", null, "d-bar" + (color ? " " + color : "")), fill = el("span");
    percent = Math.max(0, Math.min(100, Number(percent) || 0));
    fill.style.width = (percent > 0 ? Math.max(6, percent) : 0) + "%"; bar.appendChild(fill);
    return bar;
  }
  function navigate(destination) {
    app.gamePage = ["tasks", "shop", "album"].includes(destination) ? destination : "streak";
    app.tab = app.gamePage === "streak" ? destination : "game";
    closeDrawer();
    render();
    root.scrollTo(0, 0);
  }
  function renderGame(game) {
    var view = game.view, week = view.week, streak = view.streak, section = $("m-game-progress"), day = today();
    var days = view.days || {current: 0, best: 0, today: false, week: []};
    $("m-balance").textContent = coinText(view.balance);
    $("m-shop-button").setAttribute("aria-label", "Abrir tienda · " + coinText(view.balance) + " monedas");
    if (app.gamePage === "shop") { renderShop(view); return; }
    if (app.gamePage === "album") {
      section.replaceChildren(root.DobbyAlbum.albumPage(view.album, app.revealedPack, function (day) { changeAlbum("open", day); }));
      return;
    }
    var tasks = renderTasks(view, app.gamePage === "tasks");
    if (app.gamePage === "tasks") { section.replaceChildren(tasks); return; }
    var missing = Math.max(0, week.goal - week.count), left = week.days_left, needPost = week.needs_post && !week.posts;
    var lacking = [missing ? (missing === 1 ? "1 CV" : missing + " CVs") : "", needPost ? "1 post de LinkedIn" : ""].filter(Boolean).join(" y ");
    // Los días seguidos, con su llama y su calendario de lunes a domingo.
    var hero = el("div", null, "d-hero" + (days.today ? " lit" : ""));
    hero.dataset.pose = days.today ? (days.current % 7 === 0 ? "semana" : "celebra") : (days.current ? "cuida" : "espera");
    var top = el("div", null, "d-hero-top");
    var heading = el("h2", days.current + (days.current === 1 ? " día seguido" : " días seguidos"), "d-count");
    heading.appendChild(svgFlame("d-flame" + (days.current ? "" : " off")));
    top.appendChild(heading);
    top.appendChild(el("p", days.today ? "Hoy ya cuenta · Récord de " + days.best : days.current ? "Una tarea hoy mantiene tu llama" : "Tu racha empieza con una tarea, un CV o un post", "d-sub"));
    hero.appendChild(top);
    var calendar = el("div", null, "d-week"), monday = J.monday(day);
    for (var index = 0; index < 7; index++) {
      var date = addDaysText(monday, index), cell = el("div", null, "d-day" + (days.week[index] ? " on" : "") + (date === day ? " now" : "") + (date > day ? " later" : ""));
      cell.appendChild(el("span", DAY_LETTERS[index], "d-day-letter"));
      var dot = el("span", null, "d-dot");
      cell.setAttribute("aria-label", DAY_FULL[index] + (date === day ? ", hoy" : "") + (days.week[index] ? ", cumplido" : ", sin actividad"));
      if (days.week[index] && date === day) dot.appendChild(svgFlame("d-mini"));
      else if (days.week[index]) dot.textContent = "✓";
      cell.appendChild(dot); calendar.appendChild(cell);
    }
    hero.appendChild(calendar);
    // Tres fichas: la racha de Empleo (semanas), las monedas y los protectores.
    var stats = el("div", null, "d-stats");
    [["🏆", weeksText(streak.current), "racha de CVs", streak.alive ? "" : "dim"], ["🪙", coinText(view.balance), "≈ " + root.DobbyRegion.money(view.pounds), "gold"],
     ["🛡️", String(view.shields), view.shields === 1 ? "protector" : "protectores", ""]].forEach(function (item) {
      var chip = el("div", null, "d-stat " + item[3]); chip.appendChild(el("span", item[0], "d-stat-icon"));
      var text = el("div"); text.appendChild(el("strong", item[1])); text.appendChild(el("span", item[2], "d-sub")); chip.appendChild(text);
      stats.appendChild(chip);
    });
    // La meta de la semana.
    var goal = el("div", null, "d-card d-goal" + (week.met ? " met" : streak.at_risk ? " risk" : ""));
    var goalHead = el("div", null, "d-head"); goalHead.appendChild(el("h3", "Meta de la semana")); goalHead.appendChild(el("span", "hasta el domingo " + J.dayText(week.end), "d-sub"));
    goal.appendChild(goalHead);
    goal.appendChild(el("strong", week.count + " / " + week.goal + (week.goal === 1 ? " CV" : " CVs"), "d-goal-count"));
    goal.appendChild(duoBar(100 * week.count / Math.max(1, week.goal), week.met ? "" : streak.at_risk ? "orange" : ""));
    goal.appendChild(el("p", week.met ? "¡Meta cumplida! 🎉 Lo que mandes de más también suma." : (missing + (needPost ? 1 : 0) > 1 ? "Te faltan " : "Te falta ") + lacking + " · "
      + (left === 0 ? "termina hoy" : left === 1 ? "queda 1 día" : "quedan " + left + " días") + (streak.at_risk && streak.current ? " · ¡tu racha está en riesgo!" : ""), "d-text"));
    if (week.needs_post) goal.appendChild(el("p", week.posts ? "✓ Post de LinkedIn de la semana hecho." : "💼 Con temas pendientes de LinkedIn, esta semana cuenta también 1 post (se publica desde la PC).", "d-sub"));
    goal.appendChild(el("p", week.goal_rises_in ? "La meta sube a " + week.next_goal + " en " + weeksText(week.goal_rises_in) + " si no fallas." : "Ya estás en la meta máxima.", "d-sub"));
    // Las últimas semanas y los movimientos.
    var history = el("div", null, "d-card"); history.appendChild(el("h3", "Tus semanas"));
    var weeks = el("div", null, "d-weeks");
    view.weeks.forEach(function (item) {
      var cellWeek = el("span", item.status === "protegida" ? "🛡️" : String(item.count), "d-wk " + item.status);
      cellWeek.title = "Semana del " + J.dayText(item.start) + " · " + WEEK_NAMES[item.status] + " · " + item.count + " de " + item.goal;
      cellWeek.setAttribute("aria-label", cellWeek.title); weeks.appendChild(cellWeek);
    });
    history.appendChild(weeks);
    var moves = el("details", null, "d-card d-moves"); moves.appendChild(el("summary", "Movimientos"));
    if (!view.history.length) moves.appendChild(el("p", "Todavía no hay movimientos. Marca una tarea o un CV enviado.", "d-sub"));
    view.history.forEach(function (item) {
      var row = el("div", null, "d-move" + (item.undone ? " undone" : ""));
      var info = el("div", null, "d-task-info");
      info.appendChild(el("span", item.reason === "cash" ? root.DobbyRegion.movement(item.label) : item.label));
      info.appendChild(el("span", new Date(item.at).toLocaleString("es-MX", {timeZone: root.DobbyRegion.zone(), day: "numeric", month: "short", hour: "2-digit", minute: "2-digit"}), "d-sub"));
      row.appendChild(info);
      row.appendChild(el("span", item.coins ? (item.coins > 0 ? "+" : "") + coinText(item.coins) : "", "d-coins" + (item.coins > 0 ? " plus" : "")));
      if (item.kind === "spend" && !item.undone) row.appendChild(button("Deshacer", function () { undoSpend(item.id); }, "d-link"));
      moves.appendChild(row);
    });
    section.replaceChildren(hero, root.DobbyAlbum.packStatus(view.album, function () { navigate("album"); }), tasks, stats, goal, history, moves);
  }
  function rotating(list, hour, size) {  // A window of «size» that moves each hour, so all of them show up during the day.
    if (list.length <= size) return list;
    var start = (hour * size) % list.length, out = [];
    for (var index = 0; index < size; index++) out.push(list[(start + index) % list.length]);
    return out;
  }
  function renderTasks(view, allTasks) {
    // Las tareas que dan monedas.
    // 0.1.80: por secciones (Salud, Trabajo, Emocional o las tuyas), con veces por día o semana y días fijos.
    var tasks = el("div", null, "d-card"); tasks.id = "m-tasks";
    var taskHead = el("div", null, "d-head"); taskHead.appendChild(el("h3", allTasks ? "Todas mis tareas" : "Mis tareas de hoy"));
    var daily = view.tasks.filter(function (task) { return task.today; });
    if (daily.length) taskHead.appendChild(el("span", daily.filter(function (task) { return task.done; }).length + " de " + daily.length + " hoy", "d-pill"));
    tasks.appendChild(taskHead);
    if (!allTasks && !daily.length) tasks.appendChild(el("p", "Hoy no tienes tareas programadas.", "d-sub"));
    if (allTasks && !view.tasks.length) tasks.appendChild(el("p", "Aún no tienes tareas. Añade algo que quieras hacer seguido: ir al gym, estudiar inglés…", "d-sub"));
    if (!allTasks) {
      // 0.1.96: con muchas tareas, aquí salen 4 pendientes que rotan cada hora; todas están en «Tareas».
      var open = daily.filter(function (task) { return !task.done; }), shown = rotating(open, localHour(), 4);
      shown.forEach(function (task) { tasks.appendChild(taskRow(task)); });
      if (daily.length && !open.length) tasks.appendChild(el("p", "¡Todas las de hoy hechas! 🎉", "d-sub"));
      else if (open.length > shown.length) tasks.appendChild(el("p", "Ahora: " + shown.length + " de " + open.length + " pendientes · cambian cada hora", "d-sub"));
      tasks.appendChild(button("📋 Tareas · ver todas" + (view.tasks.length ? " (" + view.tasks.length + ")" : ""), function () { navigate("tasks"); }, "d-link"));
      return tasks;
    }
    var groups = (view.sections || []).map(function (section) { return [section, view.tasks.filter(function (task) { return task.section === section.id; })]; })
      .filter(function (group) { return group[1].length; });
    var loose = view.tasks.filter(function (task) { return !(view.sections || []).some(function (section) { return section.id === task.section; }); });
    if (loose.length) groups.push([{id: "", name: "Sin sección", icon: "📌"}, loose]);
    groups.forEach(function (group) {
      var section = group[0], today = group[1].filter(function (task) { return task.today; });
      var head = el("div", null, "d-section"); head.appendChild(el("span", section.icon || "📁", "d-section-icon")); head.appendChild(el("strong", section.name));
      if (today.length) head.appendChild(el("span", today.filter(function (task) { return task.done; }).length + " de " + today.length + " hoy", "d-sub"));
      tasks.appendChild(head);
      group[1].forEach(function (task) { tasks.appendChild(taskRow(task)); });
    });
    var addTaskBox = el("details", null, "d-more"), addTaskSummary = el("summary", "＋ Nueva tarea");
    var taskForm = el("div", null, "d-form"), taskName = el("input"), taskCoins = el("input"), taskTimes = el("input"), taskEvery = el("select"), taskSection = el("select");
    taskName.placeholder = "Ej.: Ir al gym"; taskName.maxLength = 80; taskCoins.type = "number"; taskCoins.inputMode = "numeric"; taskCoins.placeholder = "Monedas cada vez (ej. 30)"; taskCoins.min = "1"; taskCoins.step = "1";
    taskTimes.type = "number"; taskTimes.inputMode = "numeric"; taskTimes.min = "1"; taskTimes.max = String(J.MAX_TIMES); taskTimes.step = "1"; taskTimes.value = "1";
    taskTimes.setAttribute("aria-label", "Veces");
    Object.keys(TASK_EVERY).forEach(function (key) { var option = el("option", TASK_EVERY[key]); option.value = key; taskEvery.appendChild(option); });
    var noSection = el("option", "Sin sección"); noSection.value = ""; taskSection.appendChild(noSection);
    (view.sections || []).forEach(function (section) { var option = el("option", ((section.icon || "") + " " + section.name).trim()); option.value = section.id; taskSection.appendChild(option); });
    taskSection.value = app.lastSection && (view.sections || []).some(function (section) { return section.id === app.lastSection; }) ? app.lastSection : "";
    var timesRow = el("label", null, "d-inline"); timesRow.appendChild(taskTimes); timesRow.appendChild(el("span", "veces"));
    var days = el("div", null, "d-days"), dayBoxes = [];
    DAY_LETTERS.forEach(function (letter, index) {
      var chip = el("label", null, "d-day-chip"), box = el("input"); box.type = "checkbox"; box.value = String(index); box.setAttribute("aria-label", DAY_FULL[index]);
      chip.appendChild(box); chip.appendChild(el("span", letter)); days.appendChild(chip); dayBoxes.push(box);
    });
    var extraRow = el("label", null, "d-inline"), extra = el("input"); extra.type = "checkbox";
    extraRow.appendChild(extra); extraRow.appendChild(el("span", "Si la repites, también da monedas"));
    var refresh = function () { days.hidden = taskEvery.value !== "dias"; timesRow.hidden = extraRow.hidden = taskEvery.value === "una"; };
    taskEvery.addEventListener("change", refresh); refresh();
    [taskName, taskCoins, el("span", "Cada", "d-sub"), taskEvery, days, timesRow, el("span", "Sección", "d-sub"), taskSection, extraRow].forEach(function (item) { taskForm.appendChild(item); });
    taskForm.appendChild(chunky("Añadir tarea", function () {
      addTask({name: taskName.value, coins: taskCoins.value, times: taskTimes.value, every: taskEvery.value, section: taskSection.value, extra: extra.checked,
        days: dayBoxes.filter(function (box) { return box.checked; }).map(function (box) { return box.value; })});
    }, "blue"));
    addTaskBox.appendChild(addTaskSummary); addTaskBox.appendChild(taskForm); tasks.appendChild(addTaskBox);
    var addSectionBox = el("details", null, "d-more"), sectionForm = el("div", null, "d-form row"), sectionIcon = el("input"), sectionName = el("input");
    addSectionBox.appendChild(el("summary", "＋ Nueva sección"));
    sectionIcon.placeholder = "📚"; sectionIcon.maxLength = 8; sectionIcon.className = "d-icon-input"; sectionIcon.setAttribute("aria-label", "Ícono");
    sectionName.placeholder = "Ej.: Estudio"; sectionName.maxLength = 30; sectionName.setAttribute("aria-label", "Nombre de la sección");
    sectionForm.appendChild(sectionIcon); sectionForm.appendChild(sectionName);
    sectionForm.appendChild(chunky("Crear", function () { addSection(sectionName.value, sectionIcon.value); }, "blue"));
    addSectionBox.appendChild(sectionForm);
    tasks.appendChild(addSectionBox);
    return tasks;
  }
  function renderShop(view) {
    // La tienda: lo que te ganas, con lo que te falta.
    var sign = el("header", null, "m-market-sign");
    sign.appendChild(el("h3", "Callejón de la Llama"));
    sign.appendChild(el("span", "🪙 " + coinText(view.balance) + " monedas", "m-market-balance"));
    var shop = el("div", null, "d-card");
    shop.appendChild(el("h3", "Premios y protectores"));
    var shield = el("div", null, "d-item");
    var shieldInfo = el("div", null, "d-task-info"); shieldInfo.appendChild(el("strong", "🛡️ Protector de racha")); shieldInfo.appendChild(el("span", "Salva una semana sin cumplir" + (view.shields ? " · tienes " + view.shields : ""), "d-sub"));
    shield.appendChild(shieldInfo);
    var buyShield = chunky("🪙 " + coinText(view.rules.shield_price), function () { redeem({shield: true}, "Protector comprado: cuida una semana de tu racha."); }, "gold");
    buyShield.disabled = view.balance < view.rules.shield_price; shield.appendChild(buyShield); shop.appendChild(shield);
    view.rewards.forEach(function (reward) {
      var row = el("div", null, "d-item"), info = el("div", null, "d-task-info");
      info.appendChild(el("strong", reward.name));
      info.appendChild(duoBar(100 * Math.max(0, view.balance) / reward.price, "gold"));
      var lack = reward.price - view.balance, cvs = view.rules.cv_sent ? Math.ceil(lack / view.rules.cv_sent) : 0;
      info.appendChild(el("span", lack <= 0 ? "¡Ya te lo ganaste!" : "Te faltan 🪙 " + coinText(lack) + (cvs ? " · ≈ " + cvs + (cvs === 1 ? " CV" : " CVs") : ""), "d-sub"));
      row.appendChild(info);
      var side = el("div", null, "d-side");
      var buy = chunky("🪙 " + coinText(reward.price), function () { redeem({reward_id: reward.id}, "Canjeado: " + reward.name + ". ¡Te lo ganaste!"); }, "gold");
      buy.disabled = view.balance < reward.price; side.appendChild(buy);
      var remove = button("Quitar", function () { removeReward(reward); }, "d-link"); remove.setAttribute("aria-label", "Quitar " + reward.name); side.appendChild(remove);
      row.appendChild(side); shop.appendChild(row);
    });
    var addRewardBox = el("details", null, "d-more"), rewardForm = el("div", null, "d-form"), name = el("input"), price = el("input");
    addRewardBox.appendChild(el("summary", "＋ Algo que quieres ganarte"));
    name.placeholder = "Ej.: Tenis nuevos"; name.maxLength = 80; price.type = "number"; price.inputMode = "numeric"; price.placeholder = "Precio en monedas"; price.min = "1";
    rewardForm.appendChild(name); rewardForm.appendChild(price);
    rewardForm.appendChild(chunky("Añadir a la tienda", function () { addReward(name.value, price.value); }, "blue"));
    addRewardBox.appendChild(rewardForm); shop.appendChild(addRewardBox);
    // Canjear por dinero.
    var cash = el("div", null, "d-card"); cash.appendChild(el("h3", "Canjear por dinero"));
    cash.appendChild(el("p", "🪙 " + coinText(view.rules.coins_per_pound) + " = " + root.DobbyRegion.money(1) + ". DOBBY no mueve dinero: lleva la cuenta y tú te lo das.", "d-sub"));
    var cashRow = el("div", null, "d-form row"), pounds = el("input");
    pounds.type = "number"; pounds.inputMode = "decimal"; pounds.step = "0.01"; pounds.placeholder = root.DobbyRegion.current().currency === "MXN" ? "Pesos (MXN)" : "Libras";
    cashRow.appendChild(pounds);
    cashRow.appendChild(chunky("Canjear", function () { var base = root.DobbyRegion.pounds(pounds.value);
      if (!base) { toast("Escribe un importe que equivalga al menos a un penique."); return; }
      redeem({pounds: base}, "Te ganaste " + root.DobbyRegion.money(base) + " para gastar en lo que quieras."); }));
    cash.appendChild(cashRow);
    $("m-shop").replaceChildren(sign, root.DobbyAlbum.shop(view.album, function (copy) { changeAlbum("sell", copy); }), shop, cash);
  }
  function changeAlbum(action, ref) {
    act(function (game) {
      var answer = J.albumAction(game.view.album, action, ref, context());
      if (answer.error) return answer.error;
      if (answer.fact) app.mine.events = app.mine.events.concat(answer.fact);
      if (action === "open") app.revealedPack = root.DobbyAlbum.opening(game.view.album, ref);
    }, action === "open" ? "Abriste tu sobre del Callejón." : "Vendiste una carta repetida.");
  }
  function addDaysText(day, count) { var date = new Date(day + "T00:00:00Z"); date.setUTCDate(date.getUTCDate() + count); return date.toISOString().slice(0, 10); }
  var TASK_EVERY = {dia: "cada día", dias: "días fijos (ej. domingos)", semana: "cada semana", una: "una vez"};
  var DAY_FULL = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"];
  function taskProgress(task) {  // «1 de 3 hoy», «toca el domingo 29 nov»… (the same words as the PC).
    var when = task.every === "semana" ? "esta semana" : "hoy";
    if (task.every === "una") return "";
    if (task.every === "dias" && !task.today) return task.next ? "toca el " + DAY_FULL[J.weekday(task.next)] + " " + J.dayText(task.next) : "";
    if (task.times > 1 || task.count > 1) return task.count > task.times ? task.count + " veces " + when : task.count + " de " + task.times + " " + when;
    return "";
  }
  function taskRow(task) {
    var later = task.every === "dias" && !task.today;
    var row = el("div", null, "d-task" + (task.done ? " done" : "") + (later ? " later" : ""));

    var info = el("div", null, "d-task-info");
    info.appendChild(el("strong", task.name));
    var progress = taskProgress(task);
    var detail = task.done ? ["¡Listo!", progress].filter(Boolean).join(" · ") : progress || task.when || TASK_EVERY[task.every];
    info.appendChild(el("span", detail + " · +" + coinText(task.coins) + " 🪙", "d-sub"));
    if (task.times > 1) info.appendChild(duoBar(100 * task.count / task.times));
    if (app.gamePage === "tasks" && (task.streak || task.extra))
      info.appendChild(el("span", [task.streak ? "Racha de " + task.streak : "", task.extra ? "Repetirla da más monedas" : ""].filter(Boolean).join(" · "), "d-sub"));
    row.appendChild(info);
    var side = el("div", null, "d-done");
    if (task.can) {
      var repeat = task.done || task.times > 1;
      var go = chunky(repeat ? "+1" : "Completar", function () { doTask(task); }, repeat ? "round" : "complete");
      if (!repeat) row.classList.add("single");
      go.setAttribute("aria-label", task.done ? "Marcar «" + task.name + "» otra vez" : "Marcar «" + task.name + "» como hecha");
      side.appendChild(go);
    } else if (task.done) side.appendChild(el("span", "✓", "d-check"));
    else side.appendChild(el("span", "Hoy no", "d-pill"));
    if (task.fact) side.appendChild(button("Deshacer", function () { undoTask(task); }, "d-link"));
    row.appendChild(side);
    return row;
  }
  function doTask(task) {
    var number = task.count + 1, several = task.times > 1 || number > 1;
    act(function (game) {
      var answer = J.doTask(game.result, game.tasks, task.id, context(), game.today);
      if (answer.error) return answer.error;
      app.mine.events = app.mine.events.concat([answer.fact]);
    }, "«" + task.name + "» hecha" + (several ? " (" + number + (number <= task.times ? " de " + task.times : " veces") + (task.every === "semana" ? " esta semana" : " hoy") + ")" : "")
      + ": +" + coinText(task.coins) + " monedas.");
  }
  function undoTask(task) {
    act(function (game) {
      var answer = J.undo(game.result, task.fact, context());
      if (answer.error) return answer.error;
      app.mine.events = app.mine.events.concat([answer.fact]);
    }, "Deshecho: «" + task.name + "» ya no cuenta.");
  }
  function addTask(data) {
    var answer = newTask(data, play(app.pc, app.mine, today()).sections, J.stamp(new Date()));
    if (answer.error) return toast(answer.error);
    app.lastSection = answer.task.section;
    app.mine.tasks = (app.mine.tasks || []).concat([answer.task]);
    render(); save("Tarea añadida: márcala cuando la hagas.");
  }
  function addSection(name, icon) {
    var answer = newSection({name: name, icon: icon}, play(app.pc, app.mine, today()).sections, J.stamp(new Date()));
    if (answer.error) return toast(answer.error);
    app.lastSection = answer.section.id;
    app.mine.sections = (app.mine.sections || []).concat([answer.section]);
    render(); save("Sección «" + answer.section.name + "» creada: elígela al añadir una tarea.");
  }
  function redeem(choice, message) {
    act(function (game) {
      var answer = J.redeem(game.result, game.rules, game.rewards, choice, context());
      if (answer.error) return answer.error;
      app.mine.events = app.mine.events.concat([answer.fact]);
    }, message + " Si fue sin querer, se deshace en Movimientos.");
  }
  function undoSpend(identifier) {
    act(function (game) {
      var answer = J.undo(game.result, identifier, context());
      if (answer.error) return answer.error;
      app.mine.events = app.mine.events.concat([answer.fact]);
    }, "Deshecho: las monedas volvieron.");
  }
  function addReward(name, price) {
    name = String(name || "").replace(/\s+/g, " ").trim().slice(0, 80);
    var number = Number(price);
    if (!name) return toast("Ponle nombre al premio.");
    if (!Number.isInteger(number) || number < 1 || number > 1000000) return toast("El precio va de 1 a 1.000.000 monedas.");
    var now = J.stamp(new Date());
    app.mine.rewards = app.mine.rewards.concat([{id: J.newId(), name: name, price: number, created_at: now, updated_at: now, deleted_at: null}]);
    render(); save("Premio añadido a la tienda.");
  }
  function removeReward(reward) {
    var now = J.stamp(new Date());
    app.mine.rewards = app.mine.rewards.concat([{id: reward.id, name: reward.name, price: reward.price, created_at: now, updated_at: now, deleted_at: now}]);
    render(); save("Quitado de la tienda.");
  }

  // Vacantes
  // Empleo (0.1.92): stars and «¿te conviene?» as on the PC, «¿Me conviene esta plaza?», «CV para esta plaza» and Tus CV.
  // What needs an AI is a request in celular.json (job_requests); the PC answers it and its answer comes in pc.json.
  var VERDICTS = {si: "Sí te conviene", tal_vez: "Tal vez", no: "No te conviene"};
  var LI_ACTIONS = {li_post: "Escribir un post", li_save: "Guardar texto", li_publish: "Publicar", li_schedule: "Programar", li_cancel: "Cancelar programación"};
  function liLabel(request) {
    return (LI_ACTIONS[request.kind] || "LinkedIn") + " · «" + String(request.title || "").replace(/^Post de LinkedIn · /, "").slice(0, 40) + "»";
  }
  function jobAnswers() { return (app.pc && app.pc.job_answers) || {}; }
  function jobAsked() { return (app.mine.job_requests || []).slice().sort(function (x, y) { return String(y.at) < String(x.at) ? -1 : 1; }); }
  function askPc(request, what) {
    var item = Object.assign({id: J.newId(), at: J.stamp(new Date())}, request);
    app.mine.job_requests = union([app.mine.job_requests, [item]], "id");
    render();
    save(what + (online().online ? ": tu PC lo hace en 1–2 min." : ": tu PC lo hace cuando la prendas."));
    return item;
  }
  function starLine(rating) {
    var line = el("div", null, "m-job-line");
    if (!rating) return line;
    var stars = el("span", "★★★★★".slice(0, rating.stars) + "☆☆☆☆☆".slice(0, 5 - rating.stars), "m-stars");
    stars.setAttribute("aria-label", rating.stars + " de 5 estrellas");
    line.appendChild(stars);
    line.appendChild(el("span", VERDICTS[rating.verdict] || "", "m-verdict " + rating.verdict));
    return line;
  }
  function list(title, items) {
    if (!items || !items.length) return null;
    var box = el("div", null, "m-list"); box.appendChild(el("strong", title));
    var ul = el("ul"); items.forEach(function (text) { ul.appendChild(el("li", text)); }); box.appendChild(ul);
    return box;
  }
  function pdfName(cv) { return ("CV " + (cv.vacancy_title || cv.title || cv.focus || "")).replace(/[^\w .\-áéíóúñüÁÉÍÓÚÑÜ]/g, " ").replace(/\s+/g, " ").trim().slice(0, 80) + ".pdf"; }
  function downloadCv(cv) {
    if (app.code && app.code < CV_CODE) { toast("Para bajar tus CV al celular, pega el código de Google versión " + CV_CODE + ": en tu PC, Ajustes → Celular → Tu propia app."); return; }
    toast("Bajando «" + cv.title + "»…");
    call("cvPdf", cv.id).then(function (base64) {
      var bytes = Uint8Array.from(root.atob(String(base64)), function (char) { return char.charCodeAt(0); });
      var blob = new Blob([bytes], {type: "application/pdf"}), name = pdfName(cv);
      var file = root.File ? new File([blob], name, {type: "application/pdf"}) : null;
      // On the iPhone «Compartir» lets you keep it in Archivos or send it; elsewhere it downloads.
      if (file && root.navigator.canShare && root.navigator.canShare({files: [file]})) return root.navigator.share({files: [file], title: name}).catch(function () {});
      var link = el("a"); link.href = URL.createObjectURL(blob); link.download = name; document.body.appendChild(link); link.click(); link.remove();
    }).catch(function (error) {
      toast(/no sabe hacer/.test(error.message) ? "Tu código de Google es viejo: pega la versión " + CV_CODE + " (en tu PC, Ajustes → Celular)." : "No se pudo bajar: " + error.message);
    });
  }
  function cvButton(item) {
    var asked = jobAsked().filter(function (request) { return request.kind === "cv" && request.vacancy === item.id && !jobAnswers()[request.id]; })[0];
    if (asked) { var wait = button("⏳ CV pedido a tu PC", function () {}); wait.disabled = true; return wait; }
    if (item.cv) return button("📄 Descargar CV", function () { downloadCv(item.cv); }, "m-primary");
    return button("📄 CV para esta plaza", function () { askPc({kind: "cv", vacancy: item.id, title: item.title}, "CV pedido"); }, "m-primary");
  }
  function answerView(request) {
    var answer = jobAnswers()[request.id], box = el("div", null, "m-asked");
    var label = request.kind === "rate" ? "¿Me conviene? «" + (request.title || String(request.text || request.url || "").slice(0, 40)) + "»"
      : request.kind === "cv" ? "CV para «" + (request.title || "la plaza") + "»" : /^li_/.test(request.kind) ? liLabel(request) : "Agregar «" + (request.name || "CV") + "»";
    if (!answer) {
      box.appendChild(el("span", "⏳ " + label, "m-asked-title"));
      box.appendChild(el("span", online().online ? "Tu PC está prendida: listo en 1–2 min." : "Se hace cuando prendas tu PC.", "m-fine"));
      return box;
    }
    if (answer.error) { box.appendChild(el("span", "⚠️ " + label, "m-asked-title")); box.appendChild(el("span", answer.error, "m-fine")); return box; }
    if (/^li_/.test(request.kind)) {
      box.appendChild(el("span", "💼 " + (answer.done || (request.kind === "li_post" ? "Post nuevo listo: «" + (answer.title || "") + "»" : label)), "m-asked-title"));
    } else if (request.kind === "rate") {
      box.appendChild(el("span", answer.title || label, "m-asked-title"));
      box.appendChild(starLine(answer.rating));
      if (answer.rating && answer.rating.why) box.appendChild(el("span", answer.rating.why, "m-fine"));
      box.appendChild(el("span", "Quedó en tus vacantes" + (answer.by_ai ? "." : " (sin IA: " + (answer.note || "no respondió") + ")."), "m-fine"));
    } else if (request.kind === "cv") {
      box.appendChild(el("span", (answer.action === "reused" ? "Te sirve: «" : "CV nuevo: «") + answer.cv.title + "»", "m-asked-title"));
      if (answer.why) box.appendChild(el("span", answer.why, "m-fine"));
      [list("Revisa antes de enviarlo", answer.confirm), list("Si quieres, cámbiale", answer.tips)].forEach(function (node) { if (node) box.appendChild(node); });
      if (answer.cv.pdf) box.appendChild(button("📄 Descargar", function () { downloadCv(answer.cv); }, "m-primary"));
    } else {
      box.appendChild(el("span", "Agregado a Tus CV: «" + answer.cv.title + "»", "m-asked-title"));
    }
    return box;
  }
  function rateTool() {
    var tool = el("details", null, "m-tool"), body = el("div", null, "m-form");
    tool.appendChild(el("summary", "✨ ¿Me conviene esta plaza?"));
    body.appendChild(el("span", "Pega el anuncio de una vacante que encontraste. Tu PC la califica (sí, tal vez o no) y la guarda en tus vacantes.", "m-fine"));
    var text = el("textarea"); text.rows = 5; text.maxLength = 20000; text.placeholder = "Copia aquí el anuncio: puesto, requisitos, horario…";
    var url = el("input"); url.maxLength = 500; url.setAttribute("inputmode", "url"); url.placeholder = "Enlace (opcional)";
    body.appendChild(text); body.appendChild(url);
    body.appendChild(button("Calificar", function () {
      var link = url.value.trim();
      if (text.value.trim().length < 60 && !/^https?:\/\/\S+$/.test(link)) { toast("Pega un poco más del anuncio (puesto, requisitos, horario…)."); return; }
      askPc({kind: "rate", text: text.value.trim(), url: link || null}, "Plaza enviada");
      text.value = ""; url.value = "";
    }, "m-primary"));
    tool.appendChild(body);
    return tool;
  }
  function cvTool() {
    var cvs = (app.pc && app.pc.cvs) || [], tool = el("details", null, "m-tool"), body = el("div", null, "m-form");
    tool.appendChild(el("summary", "📄 Tus CV · " + cvs.length));
    if (!cvs.length) body.appendChild(el("span", "Aún no hay. Toca «CV para esta plaza» en una vacante o agrega uno que ya tengas.", "m-fine"));
    cvs.forEach(function (cv) {
      var row = el("div", null, "m-cv");
      var info = el("div"); info.appendChild(el("strong", cv.title));
      info.appendChild(el("span", [cv.focus, cv.language === "es" ? "Español" : "Inglés", cv.pages ? cv.pages + " pág." : null].filter(Boolean).join(" · "), "m-fine"));
      row.appendChild(info);
      if (cv.pdf) row.appendChild(button("Bajar", function () { downloadCv(cv); }));
      body.appendChild(row);
    });
    var add = el("details", null, "m-tool-add"), form = el("div", null, "m-form");
    add.appendChild(el("summary", "Agregar un CV que ya tienes"));
    var file = el("input"); file.type = "file"; file.accept = "application/pdf,.pdf";
    var focus = el("input"); focus.maxLength = 80; focus.placeholder = "¿A qué va dirigido? Ej.: Programación";
    var language = el("select");
    [["en", "Inglés"], ["es", "Español"]].forEach(function (pair) { var option = el("option", pair[1]); option.value = pair[0]; language.appendChild(option); });
    form.appendChild(file); form.appendChild(focus); form.appendChild(language);
    form.appendChild(button("Agregar", function () {
      var chosen = file.files && file.files[0];
      if (!chosen || !/\.pdf$/i.test(chosen.name)) { toast("Elige el CV en PDF."); return; }
      if (!focus.value.trim()) { toast("Escribe a qué va dirigido."); return; }
      if (app.code && app.code < CV_CODE) { toast("Para subir CV pega el código de Google versión " + CV_CODE + " (en tu PC, Ajustes → Celular)."); return; }
      var reader = new FileReader(), id = J.newId();
      reader.onload = function () {
        toast("Subiendo «" + chosen.name + "»…");
        call("subirCv", id, String(reader.result).split(",")[1]).then(function () {
          askPc({kind: "cv_add", file: id, name: chosen.name, focus: focus.value.trim(), language: language.value}, "CV subido");
        }).catch(function (error) { toast("No se pudo subir: " + error.message); });
      };
      reader.readAsDataURL(chosen);
    }));
    add.appendChild(form); body.appendChild(add);
    tool.appendChild(body);
    return tool;
  }
  // LinkedIn (0.1.104): your posts from the PC — drafts, scheduled and published — and what you can ask your PC to do with them.
  // Publishing and scheduling always ask «¿Seguro?» here first, and the PC checks that the text is still the one you saw.
  var LI_STATUS = {draft: "Borrador", scheduled: "Programado", busy: "Publicándose", published: "Publicado"};
  function liAsked(draft) {
    return jobAsked().filter(function (request) { return /^li_/.test(request.kind) && request.draft === draft && !jobAnswers()[request.id]; })[0];
  }
  function liWhen(stamp) {
    return new Date(stamp).toLocaleString("es-MX", {timeZone: root.DobbyRegion.zone(), weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit"});
  }
  function liCopy(text) {
    var done = function () { toast("Texto copiado: pégalo en LinkedIn."); };
    if (root.navigator.clipboard && root.navigator.clipboard.writeText) root.navigator.clipboard.writeText(text).then(done).catch(function () { toast("No se pudo copiar."); });
    else toast("Tu navegador no deja copiar desde aquí.");
  }
  function liPost(post, linkedin) {
    var box = el("article", null, "m-li-post " + post.status), head = el("div", null, "m-li-head");
    head.appendChild(el("strong", String(post.title || "Post").replace(/^Post de LinkedIn · /, "")));
    head.appendChild(el("span", LI_STATUS[post.status] || post.status, "m-li-chip " + post.status));
    box.appendChild(head);
    var facts = [];
    if (post.status === "scheduled" && post.scheduled_at) facts.push("🗓 " + liWhen(post.scheduled_at));
    if (post.status === "published" && post.published_at) facts.push("Publicado " + ago(post.published_at, Date.now()));
    if (post.photos) facts.push("📷 " + post.photos + (post.photos === 1 ? " foto" : " fotos"));
    if (post.provider && post.status === "draft") facts.push("Lo escribió " + post.provider);
    if (facts.length) box.appendChild(el("span", facts.join(" · "), "m-fine"));
    post.warnings.forEach(function (warning) { box.appendChild(el("span", "⚠️ " + warning, "m-li-warn")); });
    var asked = liAsked(post.id);
    var editing = app.liEdit && app.liEdit.id === post.id;
    if (editing) {
      var area = el("textarea"); area.rows = 9; area.maxLength = 3000; area.value = app.liEdit.text;
      area.addEventListener("input", function () { app.liEdit.text = area.value; count.textContent = area.value.length + " / 3000"; });
      var count = el("span", area.value.length + " / 3000", "m-fine");
      box.appendChild(area); box.appendChild(count);
      var row = el("div", null, "m-li-actions");
      row.appendChild(button("Guardar en tu PC", function () {
        if (!app.liEdit.text.trim()) { toast("El post no puede quedar vacío."); return; }
        askPc({kind: "li_save", draft: post.id, rev: post.rev, text: app.liEdit.text.trim(), title: post.title}, "Texto enviado");
        app.liEdit = null; render();
      }, "m-primary"));
      row.appendChild(button("Cancelar", function () { app.liEdit = null; render(); }));
      box.appendChild(row);
      return box;
    }
    var text = el("p", post.text, "m-li-text" + (app.liOpen === post.id ? " open" : ""));
    text.addEventListener("click", function () { app.liOpen = app.liOpen === post.id ? null : post.id; render(); });
    box.appendChild(text);
    if (asked) { box.appendChild(el("span", "⏳ Tu PC lo está haciendo" + (online().online ? " (1–2 min)." : " cuando la prendas."), "m-fine")); return box; }
    var confirm = app.liConfirm && app.liConfirm.id === post.id ? app.liConfirm : null;
    if (confirm) {
      var sure = el("div", null, "m-li-confirm");
      sure.appendChild(el("strong", confirm.action === "li_publish" ? "¿Publicar ahora en LinkedIn?" : "¿Programar para " + liWhen(confirm.when) + "?"));
      sure.appendChild(el("span", "Sale tal cual el texto de arriba" + (post.photos ? " con " + post.photos + (post.photos === 1 ? " foto" : " fotos") : "") +
        ", en la cuenta " + (linkedin.name || "conectada en tu PC") + ". Lo hace tu PC; si el texto cambió allá, no publica nada.", "m-fine"));
      var yes = el("div", null, "m-li-actions");
      yes.appendChild(button(confirm.action === "li_publish" ? "Sí, publicar" : "Sí, programar", function () {
        var request = {kind: confirm.action, draft: post.id, rev: post.rev, confirmed: true, title: post.title};
        if (confirm.action === "li_schedule") request.when = confirm.when;
        askPc(request, confirm.action === "li_publish" ? "Publicación enviada" : "Programación enviada");
        app.liConfirm = null; render();
      }, "m-primary"));
      yes.appendChild(button("Cancelar", function () { app.liConfirm = null; render(); }));
      sure.appendChild(yes); box.appendChild(sure);
      return box;
    }
    var actions = el("div", null, "m-li-actions");
    actions.appendChild(button("📋 Copiar", function () { liCopy(post.text); }));
    if (post.status === "draft") {
      actions.appendChild(button("✏️ Editar", function () { app.liEdit = {id: post.id, text: post.text}; app.liConfirm = null; render(); }));
      if (linkedin.connected) {
        actions.appendChild(button("🚀 Publicar", function () { app.liConfirm = {id: post.id, action: "li_publish"}; render(); }, "m-primary"));
        var when = el("input"); when.type = "datetime-local"; when.setAttribute("aria-label", "Fecha y hora para programar");
        var plan = el("div", null, "m-li-plan"); plan.appendChild(when);
        plan.appendChild(button("🗓 Programar", function () {
          if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(when.value)) { toast("Elige el día y la hora."); return; }
          app.liConfirm = {id: post.id, action: "li_schedule", when: when.value}; render();
        }));
        box.appendChild(actions); box.appendChild(plan);
        return box;
      }
    }
    if (post.status === "scheduled" && post.schedule)
      actions.appendChild(button("Cancelar programación", function () { askPc({kind: "li_cancel", draft: post.id, schedule: post.schedule, title: post.title}, "Cancelación enviada"); }));
    box.appendChild(actions);
    return box;
  }
  function linkedinTool() {
    var linkedin = (app.pc && app.pc.linkedin) || {posts: [], topics: []}, posts = linkedin.posts || [];
    var tool = el("details", null, "m-tool m-li"), body = el("div", null, "m-form");
    var drafts = posts.filter(function (post) { return post.status !== "published"; });
    tool.appendChild(el("summary", "💼 LinkedIn · " + drafts.length + (drafts.length === 1 ? " por publicar" : " por publicar")));
    tool.open = app.liTool === true;
    tool.addEventListener("toggle", function () { app.liTool = tool.open; });
    var account = el("div", null, "m-li-account");
    account.appendChild(el("span", linkedin.connected ? "Conectado como " + (linkedin.name || "tu cuenta") : "LinkedIn no está conectado en tu PC: puedes ver, editar y copiar; para publicar, conéctalo en DOBBY en la PC.", "m-fine"));
    var open = el("a", "Abrir LinkedIn ↗", "m-link"); open.href = linkedin.profile_url || "https://www.linkedin.com/feed/"; open.target = "_blank"; open.rel = "noopener";
    account.appendChild(open); body.appendChild(account);
    var write = el("details", null, "m-tool-add"), form = el("div", null, "m-form");
    write.appendChild(el("summary", "✍️ Post nuevo sobre un proyecto"));
    var topic = el("select"); topic.setAttribute("aria-label", "Proyecto del post");
    (linkedin.topics || []).forEach(function (item) { var option = el("option", item.title); option.value = item.id; topic.appendChild(option); });
    if (!(linkedin.topics || []).length) form.appendChild(el("span", "No quedan proyectos sin post en tu perfil.", "m-fine"));
    else {
      topic.value = linkedin.topics[0].id;
      form.appendChild(topic);
      form.appendChild(button("Escribir con IA en mi PC", function () {
        var chosen = (linkedin.topics || []).filter(function (item) { return item.id === topic.value; })[0];
        askPc({kind: "li_post", project: topic.value, title: chosen ? chosen.title : ""}, "Post pedido");
      }, "m-primary"));
    }
    write.appendChild(form); body.appendChild(write);
    var groups = [["Por publicar", drafts], ["Publicados", posts.filter(function (post) { return post.status === "published"; })]];
    groups.forEach(function (group) {
      if (!group[1].length) return;
      body.appendChild(el("h4", group[0] + " · " + group[1].length, "m-li-group"));
      group[1].forEach(function (post) { body.appendChild(liPost(post, linkedin)); });
    });
    if (!posts.length) body.appendChild(el("span", "Aún no hay posts. Pide uno arriba o hazlo en Empleo en tu PC.", "m-fine"));
    tool.appendChild(body);
    return tool;
  }
  function jobCard(item, day) {
    var box = el("article", null, "m-job"), title = el("h3");
    if (item.url) { var link = el("a", item.title); link.href = item.url; link.target = "_blank"; link.rel = "noopener"; title.appendChild(link); }
    else title.textContent = item.title;
    box.appendChild(title);
    box.appendChild(el("span", [item.employer, item.location].filter(Boolean).join(" · "), "m-fine"));
    var line = starLine(item.rating);
    line.appendChild(el("span", STATE_NAMES[item.state] + (item.pending ? " · esperando a la PC" : ""), "m-chip " + item.state));
    box.appendChild(line);
    var closing = closingText(item.closing, day, item.closing_from_ad);
    if (closing) box.appendChild(el("span", closing, "m-fine"));
    var next = NEXT[item.state] || [], actions = el("div", null, "m-actions");
    function stateButton(state) {
      var label = item.state === "enviada" && state === "interesa" ? "No la envié" : BUTTON[state];
      return button(label, function () { if (state === "enviada") askNote(item); else setState(item, state, ""); });
    }
    if (item.state !== "enviada" && item.state !== "seguimiento") actions.appendChild(cvButton(item));
    if (next[0]) actions.appendChild(stateButton(next[0]));
    box.appendChild(actions);
    // The rest, folded: on a phone a card shows only what you need to decide.
    var more = el("details", null, "m-more"), inside = el("div", null, "m-more-body");
    more.appendChild(el("summary", "Más"));
    var rating = item.rating || {};
    if (rating.why) inside.appendChild(el("p", rating.why + (rating.who ? " (" + rating.who + ")" : "")));
    if (rating.role) inside.appendChild(el("p", rating.role, "m-fine"));
    [list("A favor", rating.pros && rating.pros.length ? rating.pros : item.fits), list("En contra", rating.cons && rating.cons.length ? rating.cons : item.gaps),
     list("Pregunta o revisa", rating.check && rating.check.length ? rating.check : item.confirm)].forEach(function (node) { if (node) inside.appendChild(node); });
    var facts = [item.mode, item.hours, item.salary].filter(Boolean);
    if (facts.length) inside.appendChild(el("p", facts.join(" · "), "m-fine"));
    if (item.notes) inside.appendChild(el("p", "Nota: " + item.notes, "m-fine"));
    var others = el("div", null, "m-actions");
    next.slice(1).forEach(function (state) { others.appendChild(stateButton(state)); });
    if (item.cv && item.state !== "enviada") others.appendChild(button("Pedir otro CV", function () { askPc({kind: "cv", vacancy: item.id, title: item.title, "new": true}, "CV nuevo pedido"); }));
    if (others.children.length) inside.appendChild(others);
    more.appendChild(inside);
    if (inside.children.length) box.appendChild(more);
    return box;
  }
  function renderJobs() {
    var all = vacancies(app.pc, app.mine), featured = {}, section = $("m-jobs"), day = today();
    ((app.pc && app.pc.featured) || []).forEach(function (id) { featured[id] = true; });
    var filters = {featured: ["Destacadas", function (item) { return featured[item.id] && ["nueva", "interesa", "preparada"].indexOf(item.state) >= 0; }],
      todo: ["Por enviar", function (item) { return ["nueva", "interesa", "preparada"].indexOf(item.state) >= 0; }],
      sent: ["Enviadas", function (item) { return ["enviada", "seguimiento"].indexOf(item.state) >= 0; }],
      all: ["Todas", function () { return true; }]};
    // Destacadas first; with none, what is still to send.
    if (!app.jobsFilter) app.jobsFilter = all.filter(filters.featured[1]).length ? "featured" : "todo";
    var nodes = [];
    if (app.pc) {
      var tools = el("div", null, "m-job-tools"); tools.appendChild(rateTool()); tools.appendChild(cvTool()); tools.appendChild(linkedinTool()); nodes.push(tools);
      // 0.1.96: lo que tu PC ya contestó va a Notificaciones (🔔); aquí solo lo que espera.
      var waitingJobs = jobAsked().filter(function (request) { return !jobAnswers()[request.id]; }).slice(0, 4);
      if (waitingJobs.length) { var asked = el("div", null, "m-asked-list"); waitingJobs.forEach(function (request) { asked.appendChild(answerView(request)); }); nodes.push(asked); }
      var ready = notifications().filter(function (note) { return /^job:/.test(note.id); }).length;
      if (ready) nodes.push(button("🔔 " + ready + (ready === 1 ? " respuesta de tu PC" : " respuestas de tu PC"), openNotes, "m-note-link"));
    }
    var bar = el("div", null, "m-filters");
    Object.keys(filters).forEach(function (key) {
      var chip = button(filters[key][0] + " · " + all.filter(filters[key][1]).length, function () { app.jobsFilter = key; render(); });
      chip.setAttribute("aria-pressed", String(app.jobsFilter === key)); bar.appendChild(chip);
    });
    nodes.push(bar);
    var shown = all.filter(filters[app.jobsFilter][1]);
    if (!app.pc) nodes.push(el("p", "Todavía no llegan las vacantes de tu PC. Ábrela con DOBBY y espera a que Google Drive suba los datos.", "m-empty"));
    else if (!shown.length) nodes.push(el("p", "No hay vacantes aquí.", "m-empty"));
    shown.slice(0, 80).forEach(function (item) { nodes.push(jobCard(item, day)); });
    // Open folds stay open after a refresh.
    var open = [].map.call(section.querySelectorAll("details[open]") || [], function (node) { return node.children[0] && node.children[0].textContent; });
    section.replaceChildren.apply(section, nodes);
    [].forEach.call(section.querySelectorAll("details") || [], function (node) { if (node.children[0] && open.indexOf(node.children[0].textContent) >= 0) node.open = true; });
    watch();
  }

  // Estilo
  function setAppearance(change) {
    var current = appearanceOf(app.pc, app.mine);
    app.mine.appearance = Object.assign({}, current, change, {updated_at: J.stamp(new Date())});
    render(); save("Estilo guardado: tu PC lo usa al abrir DOBBY.");
  }
  function renderStyle() {
    var look = appearanceOf(app.pc, app.mine), section = $("m-style"), nodes = [];
    nodes.push(el("p", "El mismo estilo de DOBBY en tu PC: lo que cambies aquí llega a la PC y al revés.", "m-fine"));
    var basics = el("div", null, "m-box"), theme = el("select"), accent = el("select");
    [["auto", "Auto"], ["dark", "Oscuro"], ["light", "Claro"]].forEach(function (pair) { var option = el("option", pair[1]); option.value = pair[0]; theme.appendChild(option); });
    [["green", "Verde"], ["blue", "Azul"], ["gray", "Gris"]].forEach(function (pair) { var option = el("option", pair[1]); option.value = pair[0]; accent.appendChild(option); });
    theme.value = look.theme; accent.value = look.accent;
    theme.onchange = function () { setAppearance({theme: theme.value}); };
    accent.onchange = function () { setAppearance({accent: accent.value}); };
    var themeLabel = el("label", "Tema"), accentLabel = el("label", "Color");
    themeLabel.appendChild(theme); accentLabel.appendChild(accent);
    basics.appendChild(el("h3", "DOBBY")); basics.appendChild(themeLabel); basics.appendChild(accentLabel);
    nodes.push(basics);
    var regionBox = el("div", null, "m-box");
    regionBox.appendChild(el("h3", "Hora y moneda"));
    regionBox.appendChild(root.DobbyRegion.controls(function (value) {
      root.DobbyRegion.adopt(value);
      app.mine.region = value; save("Hora y moneda guardadas.");
    }));
    nodes.push(regionBox);
    var parts = el("div", null, "m-box"); parts.appendChild(el("h3", "Por sección"));
    parts.appendChild(el("p", "En el celular se ven Empleo y Racha y monedas; las demás se aplican en la PC.", "m-fine"));
    Object.keys(SECTIONS).forEach(function (key) {
      var label = el("label", SECTIONS[key]), select = el("select");
      Object.keys(SCOPES).forEach(function (value) { var option = el("option", SCOPES[value]); option.value = value; select.appendChild(option); });
      select.value = look.sections[key] || "";
      select.onchange = function () {
        var sections = Object.assign({}, look.sections);
        if (select.value) sections[key] = select.value; else delete sections[key];
        setAppearance({sections: sections});
      };
      label.appendChild(select); parts.appendChild(label);
    });
    parts.appendChild(button("Todo con el mismo estilo", function () { setAppearance({sections: {}}); }));
    nodes.push(parts);
    section.replaceChildren.apply(section, nodes);
  }
  function applyAppearance() {
    var look = appearanceOf(app.pc, app.mine), html = document.documentElement;
    var light = root.matchMedia && root.matchMedia("(prefers-color-scheme: light)").matches;
    html.setAttribute("data-theme", look.theme === "auto" ? (light ? "light" : "dark") : look.theme);
    if (look.accent === "green") html.removeAttribute("data-accent"); else html.setAttribute("data-accent", look.accent);
    var section = app.tab === "chat" ? "mesa" : app.tab === "game" ? "game" : "jobs";
    var scope = look.sections[section];
    if (scope) document.body.setAttribute("data-scope", scope); else document.body.removeAttribute("data-scope");
    // 0.1.73: Racha y monedas always has its game look (movil.css, html.m-duo), whatever the style says.
    html.classList.toggle("m-duo", app.tab === "game");
    // The phone's top strip takes the page's colour (your own app; Google's page cannot change it).
    var bar = document.querySelector('meta[name="theme-color"]');
    if (bar && root.getComputedStyle) { var color = root.getComputedStyle(document.body).backgroundColor; if (color) bar.setAttribute("content", color); }
  }

  function render() {
    if (!app.mine) return;
    root.DobbyRegion.adopt(newest(app.pc && app.pc.region, app.mine.region));
    applyAppearance();
    var game = play(app.pc, app.mine, today()), now = Date.now(), pending = waiting(app.pc, app.mine);
    $("m-version").textContent = root.DOBBY_APP_VERSION || "";
    var line = app.pc ? "Tu PC mandó datos " + ago(app.pc.exported_at, now) + "." : "Todavía no hay datos de tu PC.";
    if (pending) line += " " + pending + (pending === 1 ? " cambio espera" : " cambios esperan") + " a que la PC esté prendida.";
    $("m-sync").textContent = line;
    // 0.1.97: system notices live in 🔔; on the screen only the first time (12 s, or until you tap them).
    var restart = restartNotice(app.pc, app.alive);
    $("m-restart").hidden = !restart || !onScreenOnce(restartId()); $("m-restart").textContent = restart;
    var pcVersion = app.pc && app.pc.version;
    $("m-foot").textContent = "DOBBY " + (root.DOBBY_APP_VERSION || "") + (pcVersion && pcVersion !== root.DOBBY_APP_VERSION
      ? " · tu PC tiene la " + pcVersion + ": esta app se pone al día cuando la PC la suba a tu Drive." : " · la misma versión que tu PC.");
    ["chat", "game", "jobs", "apply", "style"].forEach(function (tab) { $("m-" + tab).hidden = tab !== app.tab; });
    renderTop();
    if (!$("m-drawer").hidden) renderChatList();
    if (app.tab === "chat") renderChat();
    if (app.tab === "game") renderGame(game);
    if (app.tab === "jobs") renderJobs();
    if (app.tab === "style") renderStyle();
  }
  function appParam(callback) {
    try { var direct = new URLSearchParams(root.location.search).get("app"); if (direct) return callback(direct); } catch (error) {}
    try {  // Inside Google's app the address is not ours: Apps Script gives its parameters to the page.
      if (root.google && root.google.script && root.google.script.url) root.google.script.url.getLocation(function (location) { callback(((location || {}).parameter || {}).app); });
    } catch (error) {}
  }
  function start() {
    $("m-progress-button").addEventListener("click", function () { navigate("game"); });
    $("m-shop-button").addEventListener("click", function () { navigate("shop"); });
    document.querySelectorAll("[data-dock]").forEach(function (item) {
      item.addEventListener("click", function () {
        var destination = item.getAttribute("data-dock");
        if (destination === "elfo") { app.mode = "elfo"; open(J.newId()); return; }  // 0.1.96: free mode con tu PC.
        if (destination === "chat" && app.mode === "elfo") app.mode = "auto";
        navigate(destination);
      });
    });
    document.querySelectorAll(".m-nav[data-tab]").forEach(function (item) {
      item.addEventListener("click", function () { navigate(item.getAttribute("data-tab")); });
    });
    $("m-tools").addEventListener("click", function () {
      var options = $("m-composer-options");
      options.hidden = !options.hidden;
      $("m-tools").setAttribute("aria-expanded", String(!options.hidden));
    });
    document.querySelector(".m-nav[data-new]").addEventListener("click", function () { open(J.newId()); $("m-chat-text").focus(); });
    $("m-new").addEventListener("click", function () { open(J.newId()); $("m-chat-text").focus(); });
    $("m-menu").addEventListener("click", openDrawer);
    $("m-bell").addEventListener("click", openNotes);
    $("m-notes-open").addEventListener("click", function () { closeDrawer(); openNotes(); });
    $("m-notes-close").addEventListener("click", function () { $("m-notes").hidden = true; });
    $("m-notes-clear").addEventListener("click", function () { notifications().forEach(function (note) { dismiss(note.id); }); renderNotes(); render(); });
    $("m-chats-search").addEventListener("input", renderChatList);
    $("m-restart").addEventListener("click", function () { hideOnScreen(restartId()); $("m-restart").hidden = true; });
    $("m-code").addEventListener("click", function () { hideOnScreen("sys:code:" + neededCode()); $("m-code").hidden = true; });
    document.querySelector("[data-close]").addEventListener("click", closeDrawer);
    $("m-title-box").addEventListener("click", function () { toast(pcLine(online())); });
    $("m-refresh").addEventListener("click", function () { closeDrawer(); load(); });
    $("m-load-retry").addEventListener("click", function () { load(); });
    $("m-load-connect").addEventListener("click", function () { showConnect(savedLink() || {}); });
    $("m-mode").addEventListener("click", openModes);
    $("m-modes").addEventListener("click", function (event) { if (event.target === $("m-modes")) $("m-modes").hidden = true; });
    document.querySelectorAll(".m-option[data-mode]").forEach(function (option) {
      option.addEventListener("click", function () {
        app.mode = option.getAttribute("data-mode"); $("m-modes").hidden = true; renderChat();
        var keySettings = $("m-key");
        keySettings.open = app.mode === "gemini" && !keySettings.hidden;
        if (keySettings.open) keySettings.querySelector("summary").focus();
        else $("m-mode").focus();
      });
    });
    document.querySelectorAll("[data-idea]").forEach(function (idea) {
      idea.addEventListener("click", function () {
        var which = idea.getAttribute("data-idea");
        if (which === "web") { app.web = true; renderChat(); $("m-chat-text").focus(); return; }
        navigate(which);
      });
    });
    // 0.1.72: «…/exec?app=racha» opens that app straight away (its own icon on the home screen).
    appParam(function (name) {
      var tab = {empleo: "jobs", racha: "game", tareas: "tasks"}[name];
      if (!tab) return;
      navigate(tab);
    });
    document.addEventListener("keydown", function (event) { if (event.key === "Escape") { closeDrawer(); $("m-modes").hidden = true; } });
    $("m-chat-text").addEventListener("input", fit);
    $("m-chat-form").addEventListener("submit", function (event) {
      event.preventDefault();
      var text = $("m-chat-text").value.trim();
      if (!text || !app.mine) return;
      $("m-chat-text").value = ""; fit(); send(text);
    });
    $("m-chat-web").addEventListener("click", function () { app.web = !app.web; renderChat(); });
    $("m-key-save").addEventListener("click", function () {
      call("geminiGuardarClave", $("m-key-input").value).then(function () {
        app.hasKey = true; $("m-key-input").value = ""; renderChat(); toast("Clave guardada en tu cuenta de Google.");
      }, function (error) { toast(error.message); });
    });
    $("m-apply-form").addEventListener("submit", function (event) {
      event.preventDefault();
      var title = $("m-apply-title").value.trim(), employer = $("m-apply-employer").value.trim(), note = $("m-apply-note").value.trim();
      var url = $("m-apply-url").value.trim();
      if (!title || !employer || !note) return toast("Escribe el puesto, la empresa y cómo la enviaste.");
      if (url && !/^https?:\/\//.test(url)) return toast("El enlace tiene que empezar por http:// o https://.");
      act(function (game) {
        var item = {id: J.newId(), title: title, employer: employer, url: url || null, note: note, at: J.stamp(new Date())};
        app.mine.applications = app.mine.applications.concat([item]);
        app.mine.events = app.mine.events.concat(J.onState(game.result, game.rules, item, "enviada", context()));
      }, "CV registrado: " + title);
      ["m-apply-title", "m-apply-employer", "m-apply-url", "m-apply-note"].forEach(function (id) { $(id).value = ""; });
    });
    if (root.matchMedia) {
      var media = root.matchMedia("(prefers-color-scheme: light)");
      if (media.addEventListener) media.addEventListener("change", applyAppearance);
    }
    var lastDay = today();
    setInterval(function () {
      if (!document.hidden && app.mine && today() !== lastDay) { lastDay = today(); render(); }
    }, 15000);
    document.addEventListener("visibilitychange", function () { if (!document.hidden && app.mine) render(); });
    // Tu propia app (0.1.73): connect it once (the e-mailed link or the two fields), then it opens straight away.
    $("m-connect-go").addEventListener("click", function () { tryConnect($("m-connect-url").value, $("m-connect-key").value); });
    $("m-reconnect").addEventListener("click", function () { closeDrawer(); showConnect(savedLink() || {}); });
    $("m-reconnect").hidden = inGoogle();
    if (!inGoogle() && root.navigator && root.navigator.serviceWorker && root.location.protocol === "https:") {
      root.navigator.serviceWorker.register("sw.js").catch(function () { /* Without it the app still works, only not offline. */ });
    }
    var fromLink = inGoogle() ? null : connectFrom(root.location.hash);
    if (fromLink) {
      try { root.history.replaceState(null, "", root.location.pathname + root.location.search); } catch (error) { /* The link stays in the address. */ }
      if (fromLink.url && fromLink.key) return tryConnect(fromLink.url, fromLink.key);
      return showConnect(fromLink);
    }
    if (!inGoogle() && !savedLink()) return showConnect({});
    load();
  }
  function showConnect(values, problem) {
    $("m-connect").hidden = false;
    if (values.url !== undefined) $("m-connect-url").value = values.url || "";
    if (values.key !== undefined) $("m-connect-key").value = values.key || "";
    $("m-connect-error").hidden = !problem; $("m-connect-error").textContent = problem || "";
  }
  function tryConnect(url, key) {
    url = String(url || "").trim(); key = String(key || "").trim().toLowerCase();
    if (!EXEC.test(url) || /\/dev$/.test(url)) return showConnect({url: url, key: key}, "La dirección es la de tu implementación de Google y termina en /exec.");
    if (!/^[a-f0-9]{64}$/.test(key)) return showConnect({url: url, key: key}, "La llave son 64 letras y números (la del correo o del registro de crearLlave).");
    var saved = {url: url, key: key};
    if ($("m-connect").hidden) showReadStatus("Verificando la conexión con Google…", false);
    $("m-connect-go").disabled = true; $("m-connect-go").textContent = "Conectando…";
    return timedRead(request(root.fetch.bind(root), saved, "version", [])).then(function (number) {
      if (Number(number) < CODE_VERSION) throw new Error("Ese código de Google es la versión " + number + ": pega el de la versión " + CODE_VERSION + " y haz una implementación nueva.");
      try { root.localStorage.setItem(LINK, JSON.stringify(saved)); } catch (error) { throw new Error("Este celular no deja guardar la conexión (modo privado de Safari?)."); }
      $("m-connect").hidden = true;
      return load(number).then(function (ready) { if (ready) toast("¡Conectada! Tus datos están listos."); });
    }).catch(function (error) {
      showConnect(saved, error.message);
    }).then(function () { $("m-connect-go").disabled = false; $("m-connect-go").textContent = "Conectar"; });
  }
  start();
})(typeof globalThis !== "undefined" ? globalThis : this);
