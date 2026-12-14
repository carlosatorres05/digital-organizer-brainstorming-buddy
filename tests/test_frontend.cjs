"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const {randomUUID} = require("node:crypto");

const staticDir = path.join(__dirname, "..", "static");
const source = fs.readFileSync(path.join(staticDir, "app.js"), "utf8");
const html = fs.readFileSync(path.join(staticDir, "index.html"), "utf8");

class Element {
  constructor(tag = "div", id = "") {
    Object.assign(this, {tagName:tag.toUpperCase(), id, value:"", _text:"", className:"", hidden:false,
    disabled:false, dataset:{}, children:[], attributes:{}, listeners:{}, style:{}, scrollHeight:42,scrollTop:0,clientHeight:0,
      open:false, focusCount:0});
    this.style.setProperty=(name,value)=>{this.style[name]=String(value);};
    this.style.getPropertyValue=name=>this.style[name] || "";
    const changeClass = (name, add) => {
      const classes = new Set(this.className.split(/\s+/).filter(Boolean));
      if (add) classes.add(name); else classes.delete(name);
      this.className = [...classes].join(" ");
      return add;
    };
    this.classList = {
      add:name => changeClass(name, true), remove:name => changeClass(name, false),
      contains:name => this.className.split(/\s+/).includes(name),
      toggle:(name, enabled) => changeClass(name, enabled ?? !this.classList.contains(name))
    };
  }
  get textContent() { return this._text + this.children.map(child => child.textContent).join(""); }
  set textContent(value) { this.replaceChildren(); this._text = String(value); }
  append(...children) {
    for (const child of children) {
      if (child.parentElement) {
        const previous=child.parentElement.children, index=previous.indexOf(child);
        if(index>=0) previous.splice(index,1);
      }
      child.parentElement=this; this.children.push(child);
    }
  }
  replaceChildren(...children) {
    for (const child of this.children) child.parentElement = null;
    this.children = []; this._text = ""; this.append(...children);
  }
  appendChild(child) { this.append(child); return child; }
  get options() { return this.children.filter(child => child.tagName === "OPTION"); }
  get lastElementChild() { return this.children.at(-1); }
  addEventListener(type, listener) { (this.listeners[type] ||= []).push(listener); }
  dispatchEvent(event) {
    event.target ||= this;
    for (const listener of this.listeners[event.type] || []) listener(event);
    this["on" + event.type]?.(event);
  }
  setAttribute(name, value) {
    this.attributes[name] = String(value);
    if (name === "class") this.className = String(value);
    if (name === "id") this.id = String(value);
    if (name === "value") this.value = String(value);
    if (["hidden", "disabled", "open"].includes(name)) this[name] = true;
    if (name.startsWith("data-")) this.dataset[name.slice(5).replace(/-([a-z])/g, (_, char) => char.toUpperCase())] = String(value);
  }
  getAttribute(name) { return this.attributes[name] ?? null; }
  removeAttribute(name) { delete this.attributes[name]; }
  hasAttribute(name) { return Object.hasOwn(this.attributes, name); }
  matches(selector) {
    return selector.split(",").some(part => {
      const match = part.trim().match(/^([^\[]*)(?:\[([\w-]+)(?:="([^"]*)")?\])?$/);
      if (!match) return false;
      const [, base, attribute, value] = match;
      if (base.startsWith(".") && !base.slice(1).split(".").every(name => this.classList.contains(name))) return false;
      if (base.startsWith("#") && this.id !== base.slice(1)) return false;
      if (base && !/^[.#]/.test(base) && this.tagName !== base.toUpperCase()) return false;
      return !attribute || this.hasAttribute(attribute) && (value === undefined || this.attributes[attribute] === value);
    });
  }
  contains(node) {
    for (let current = node; current; current = current.parentElement) if (current === this) return true;
    return false;
  }
  closest(selector) {
    for (let current = this; current; current = current.parentElement) if (current.matches(selector)) return current;
    return null;
  }
  querySelectorAll(selector) {
    return this.children.flatMap(child => [...(child.matches(selector) ? [child] : []), ...child.querySelectorAll(selector)]);
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
  focus() {
    if (this.ownerDocument?.activeElement) this.ownerDocument.activeElement.focused = false;
    this.focused = true; this.focusCount++;
    if (this.ownerDocument) this.ownerDocument.activeElement = this;
  }
  showModal() { this.setAttribute("open", ""); }
  close() { this.open = false; delete this.attributes.open; }
  click() { if (!this.disabled) return this.onclick?.({target:this}); }
  scrollIntoView() {}
  setPointerCapture(id) { this.capturedPointer=id; }
  releasePointerCapture(id) { if(this.capturedPointer===id) this.capturedPointer=null; }
}

function deferred() {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return {promise, resolve, reject};
}

function pageDocument(markup) {
  const nodes = new Map(), documentListeners = {};
  const root = new Element("document");
  const document = {
    body:null, activeElement:null,
    getElementById:id => nodes.get(id) || null,
    createElement(tag) { const node = new Element(tag); node.ownerDocument = document; return node; },
    createElementNS(namespace, tag) { const node = new Element(tag); node.namespaceURI = namespace; node.ownerDocument = document; return node; },
    addEventListener(type, listener) { (documentListeners[type] ||= []).push(listener); },
    dispatchEvent(event) { for (const listener of documentListeners[event.type] || []) listener(event); },
    querySelector(selector) {
      if (selector === 'meta[name="workbench-token"]') return {content:"test-token"};
      return root.querySelector(selector);
    },
    querySelectorAll:selector => root.querySelectorAll(selector)
  };
  // Build the DOM used in the test from the real page markup.
  const stack = [root], voidTags = new Set(["meta", "link", "input", "br", "hr", "img"]);
  for (const token of markup.matchAll(/<!--[\s\S]*?-->|<![^>]*>|<\/?([a-z][\w:-]*)\b([^>]*?)>|([^<]+)/gi)) {
    const [raw, tag, attributes, text] = token;
    if (text !== undefined) {
      if (text.trim()) { const node = document.createElement("#text"); node.textContent = text; stack.at(-1).append(node); }
      continue;
    }
    if (!tag) continue;
    if (raw.startsWith("</")) { stack.pop(); continue; }
    const node = document.createElement(tag);
    for (const attribute of attributes.matchAll(/([\w:-]+)(?:="([^"]*)")?/g)) node.setAttribute(attribute[1], attribute[2] ?? "");
    stack.at(-1).append(node);
    if (node.id) nodes.set(node.id, node);
    if (tag.toLowerCase() === "body") document.body = node;
    if (tag.toLowerCase() === "html") document.documentElement = node;
    if (!raw.endsWith("/>") && !voidTags.has(tag.toLowerCase())) stack.push(node);
  }
  for (const select of document.querySelectorAll("select")) {
    select.value = select.options.find(option => option.hasAttribute("selected"))?.value || select.options[0]?.value || "";
  }
  document.activeElement = document.body;
  return {nodes, document};
}

function harness(pageBuild = "a".repeat(64), storedPanelWidths = null) {
  const {nodes, document} = pageDocument(html);
  const fetchCalls = [], apiCalls = [], timers = [], windowListeners = {}, storage = new Map();
  if(storedPanelWidths!==null) storage.set("dobby.panel-widths.v1",storedPanelWidths);
  const context = vm.createContext({
    document, crypto:{randomUUID}, URLSearchParams, URL, Blob,btoa:value=>Buffer.from(value,"binary").toString("base64"),
    innerWidth:1280,innerHeight:800,
    getComputedStyle:()=>({getPropertyValue:name=>name==="--rail"?(context.innerWidth<=560?"54px":"70px"):""}),
    localStorage:{getItem:key=>storage.get(key)??null,setItem:(key,value)=>storage.set(key,value),removeItem:key=>storage.delete(key)},
    addEventListener:(name,handler)=>(windowListeners[name] ||= []).push(handler),
    navigator:{clipboard:{writeText:async () => {}}},
    // The app's initial load remains pending; no test can make a network request.
    fetch:(...args) => { fetchCalls.push(args); return new Promise(() => {}); },
    setTimeout:(fn,delay) => { const timer = {fn,delay,cancelled:false}; timers.push(timer); return timer; },
    clearTimeout(timer) { if (timer) timer.cancelled=true; }, confirm:() => true,
  });
  nodes.get("dobby-ui-build").setAttribute("content", pageBuild);
  vm.runInContext(fs.readFileSync(path.join(staticDir, "region.js"), "utf8"), context);
  vm.runInContext(fs.readFileSync(path.join(staticDir, "album.js"), "utf8"), context);
  vm.runInContext(source.replaceAll("__DOBBY_VERSION__", "0.1.0").replaceAll("__DOBBY_UI_BUILD__", "a".repeat(64)), context, {filename:"static/app.js"});
  // The mascot's «appearing» on opening leaves one timer; the tests that count timers start without it.
  timers.length = 0;
  const run = script => vm.runInContext(script, context);
  run(`projectId=1; conversationId="original"; messages=[]; selected=new Set(); notes=[];
       state={diagnostics:{providers:[]}};
       chatConfig={available:true,provider:"ChatGPT",auth_type:"chatgpt",message:"Conectado",default_model:"gpt-6.1-sol",
         models:[{id:"gpt-6.1-sol",name:"GPT-6.1 Sol",default_effort:"low",efforts:["low","max"]}]};
       $("mode").value="Automático"; $("provider").value="Automático";
       $("model").value="Automático"; $("effort").value="Automático";`);
  return {
    nodes, run, document, fetchCalls, apiCalls, timers, storage,
    dispatchWindow(event) { for(const handler of windowListeners[event.type] || []) handler(event); },
    read:script => JSON.parse(JSON.stringify(run(script))),
    api(fn) { context.mockApi = (...args) => { apiCalls.push(args); return fn(...args); }; run("api=(...args)=>globalThis.mockApi(...args)"); },
    error:message => run(`new TypeError(${JSON.stringify(message)})`),
  };
}

function history(id) {
  return {conversation_id:id, items:[{id:id + ":user",role:"user",content:"Mensaje de " + id}]};
}

function phoneBrowser(replies, storage = new Map()) {
  const phoneDir = path.join(staticDir, "movil");
  const {nodes, document} = pageDocument(fs.readFileSync(path.join(phoneDir, "movil.html"), "utf8"));
  document.createDocumentFragment = () => new Element("fragment");
  document.createTextNode = text => { const node = new Element("#text"); node.textContent = text; return node; };
  const timers = new Map();
  const context = vm.createContext({document, URLSearchParams, crypto:{randomUUID}, scrollTo(){},
    location:{hash:"#conectar=" + encodeURIComponent("https://script.google.com/macros/s/test/exec") + "&llave=" + "ff".repeat(32)},
    localStorage:{getItem:k => storage.get(k) ?? null, setItem:(k,v) => storage.set(k,v), removeItem:k => storage.delete(k)},
    setInterval(){return 1;}, clearInterval(){},
    setTimeout(fn,ms){timers.set(fn,ms); return fn;}, clearTimeout(fn){timers.delete(fn);},
    async fetch(url, options) {
      const {fn, args} = JSON.parse(options.body);
      const answer = await (replies[fn] || (() => fn === "version" ? 3 : false))(...args);
      return {ok:true, text:async () => JSON.stringify({ok:true, valor:answer})};
    }
  });
  vm.runInContext(fs.readFileSync(path.join(staticDir, "region.js"), "utf8"), context);
  vm.runInContext(fs.readFileSync(path.join(staticDir, "album.js"), "utf8"), context);
  for (const file of ["juego.js", "movil.js"]) vm.runInContext(fs.readFileSync(path.join(phoneDir, file), "utf8"), context);
  return {nodes, document, timers, storage};
}

test("phone waits for actual Drive data, offers retry and then opens Racha", async () => {
  const first = deferred();
  let reads = 0;
  const h = phoneBrowser({datos:() => ++reads === 1 ? first.promise : {pc:"{}", celular:null, vivo:null}});
  assert.equal(h.document.querySelector("main").hidden, true);
  assert.match(h.nodes.get("m-load-text").textContent, /Verificando/);
  await tick();
  assert.equal(h.document.querySelector("main").hidden, true);
  assert.equal(h.nodes.get("m-load").hidden, false);
  assert.equal(h.nodes.get("m-toast").hidden, true);
  first.reject(new Error("Falta la carpeta datos dentro de DOBBY-celular."));
  await tick();
  assert.match(h.nodes.get("m-load-text").textContent, /Falta la carpeta datos.*Sincronizar ahora/);
  assert.equal(h.nodes.get("m-load-retry").hidden, false);
  h.nodes.get("m-chat-text").value = "Mi borrador";
  h.nodes.get("m-load-retry").dispatchEvent({type:"click"});
  h.nodes.get("m-load-retry").dispatchEvent({type:"click"});
  await tick();
  assert.equal(reads, 2);
  assert.equal(h.document.querySelector("main").hidden, false);
  assert.equal(h.nodes.get("m-load").hidden, true);
  assert.equal(h.nodes.get("m-chat-text").value, "Mi borrador");
  h.document.querySelector('[data-idea="game"]').dispatchEvent({type:"click"});
  assert.equal(h.nodes.get("m-game").hidden, false);
  assert.match(h.nodes.get("m-game-progress").textContent, /días seguidos/);
  assert.equal(h.nodes.get("m-shop").hidden, true);
  h.nodes.get("m-shop-button").dispatchEvent({type:"click"});
  assert.equal(h.nodes.get("m-shop").hidden, false);
  assert.equal(h.nodes.get("m-game-progress").hidden, true);
  assert.equal(h.nodes.get("m-shop-button").getAttribute("aria-pressed"), "true");
  assert.match(h.nodes.get("m-shop").textContent, /Callejón de la Llama.*0 monedas.*Protector de racha/);
  h.nodes.get("m-progress-button").dispatchEvent({type:"click"});
  assert.equal(h.nodes.get("m-game-progress").hidden, false);
  assert.equal(h.nodes.get("m-shop").hidden, true);
});

test("phone dock keeps the daily list, full task list and shop separate", async () => {
  const tasks = [
    {id:"walk", name:"Caminar", every:"dia", times:1, coins:10},
    {id:"weekly", name:"Planear mi semana", every:"semana", times:2, coins:15},
  ];
  const h = phoneBrowser({datos:() => ({pc:JSON.stringify({game:{tasks}}), celular:null, vivo:null})});
  await tick();
  const dock = key => h.document.querySelector('[data-dock="' + key + '"]');
  const tap = node => node.dispatchEvent({type:"click"});
  const progress = h.nodes.get("m-game-progress");
  tap(dock("game"));
  assert.match(progress.textContent, /Mis tareas de hoy.*Caminar/);
  assert.doesNotMatch(progress.textContent, /Planear mi semana/);
  // 0.1.96: no «Tareas» in the dock; they open from the Racha with «📋 Tareas».
  assert.equal(dock("tasks"), null);
  tap(progress.querySelectorAll("button").find(node => /📋 Tareas/.test(node.textContent)));
  assert.match(progress.textContent, /Todas mis tareas/);
  assert.match(progress.textContent, /Planear mi semana/);
  assert.equal(dock("game").getAttribute("aria-current"), "page");
  tap(h.nodes.get("m-shop-button"));
  assert.equal(h.nodes.get("m-title").textContent, "Tienda");
  assert.equal(dock("game").getAttribute("aria-current"), "page");
  tap(h.nodes.get("m-progress-button"));
  assert.match(progress.textContent, /Mis tareas de hoy/);
  tap(dock("chat"));
  tap(h.nodes.get("m-tools"));
  assert.equal(h.nodes.get("m-composer-options").hidden, false);
  assert.equal(h.nodes.get("m-tools").getAttribute("aria-expanded"), "true");
  assert.equal(h.nodes.get("m-idea-tasks").textContent, "Caminar");
});

test("phone opens a pending pack into three cards and keeps the collection on navigation", async () => {
  const now = new Date().toISOString();
  const events = ["walk","study","write"].map((id,i) => ({
    id:"mark-"+i, created_at:now, device:"pc", kind:"earn", reason:"task", coins:1,
    ref:id+"|dia", week:now.slice(0,10), detail:{goal:1,local_day:new Intl.DateTimeFormat("en-CA").format(new Date(now))}
  }));
  const h = phoneBrowser({datos:() => ({pc:JSON.stringify({game:{events}}),celular:null,vivo:null}), guardar:text=>text});
  await tick();
  const tap = node => node.dispatchEvent({type:"click"});
  tap(h.document.querySelector('[data-dock="game"]'));
  const progress = h.nodes.get("m-game-progress");
  tap(progress.querySelector(".album-action"));
  assert.match(progress.textContent, /Álbum del Callejón/);
  tap(progress.querySelector(".album-action"));
  assert.equal(progress.querySelector(".album-reveal").querySelectorAll(".album-card").length, 3);
  assert.match(progress.textContent, /Nueva en tu álbum/);
  tap(h.nodes.get("m-shop-button"));
  assert.match(h.nodes.get("m-shop").textContent, /Vender repetidas/);
  tap(h.nodes.get("m-progress-button"));
  assert.match(progress.textContent, /Ya abriste el sobre de hoy/);
});

test("album sets show both prints and the shop sells only a spare of the chosen finish", async () => {
  const dates = ["2026-01-01","2026-01-04","2026-05-27","2026-06-17"];
  const events = dates.map(day => ({id:day,created_at:day+"T11:00:00Z",device:"test",kind:"mark",
    reason:"pack_open",ref:day,detail:{edition:2},coins:0,week:day}));
  const h = phoneBrowser({datos:()=>({pc:JSON.stringify({game:{events}}),celular:null,vivo:null}),guardar:text=>text});
  await tick();
  const tap = element => element.dispatchEvent({type:"click"});
  tap(h.document.querySelector('[data-dock="game"]'));
  const progress = h.nodes.get("m-game-progress");
  tap(progress.querySelector(".album-action"));
  const menu = progress.querySelector("select");
  assert.equal(menu.querySelectorAll("option").length, 4);
  assert.equal(progress.querySelectorAll(".album-card").length, 5);
  assert.match(progress.querySelector(".album-card").textContent,/Vela de regreso/);
  tap(progress.querySelector(".album-finishes").querySelectorAll("button")[1]);
  assert.match(progress.querySelector(".album-card").textContent,/Cromática.*Rara.*×2/);
  assert.match(progress.querySelector(".album-card").querySelector("img").src,/01-cromatica.webp/);
  menu.value = "3"; menu.dispatchEvent({type:"change"});
  assert.match(progress.querySelector(".album-grid").getAttribute("aria-label"),/Función de medianoche/);
  tap(h.nodes.get("m-shop-button"));
  const sales = h.nodes.get("m-shop").querySelector(".album-sales");
  const offer = (box, suffix) => box.querySelectorAll(".album-sale").find(row => row.textContent.includes("Vela de regreso · " + suffix));
  assert.match(offer(sales,"Normal").textContent,/Vender · 5/);
  assert.match(offer(sales,"Cromática").textContent,/Vender · 15/);
  tap(offer(sales,"Cromática").querySelector("button"));
  const after = h.nodes.get("m-shop").querySelector(".album-sales");
  assert.equal(offer(after,"Cromática"),undefined);
  assert.ok(offer(after,"Normal"));
});

test("phone retains two messages sent while the first save is pending", async () => {
  const ack = deferred(), writes = [];
  const h = phoneBrowser({datos:() => ({pc:"{}", celular:null, vivo:null}),
    guardar:text => { writes.push(JSON.parse(text)); return writes.length === 1 ? ack.promise : text; }});
  await tick();
  for (const message of ["Hola uno","Hola dos"]) {
    h.nodes.get("m-chat-text").value = message;
    h.nodes.get("m-chat-form").dispatchEvent({type:"submit", preventDefault(){}});
  }
  assert.equal(writes.length, 1);
  ack.resolve(JSON.stringify(writes[0]));
  await tick();
  assert.deepEqual(writes[1].messages.map(message => message.text), ["Hola uno", "Hola dos"]);
  assert.match(h.nodes.get("m-chat-list").textContent, /Hola uno.*Hola dos/);
  const cache = JSON.parse(h.storage.get("dobby.ultimo.v1"));
  assert.deepEqual(JSON.parse(cache.data.celular).messages.map(message => message.text), ["Hola uno", "Hola dos"]);
  h.document.querySelector('[data-mode="gemini"]').dispatchEvent({type:"click"});
  assert.equal(h.nodes.get("m-key").open, true);
  assert.equal(h.document.activeElement.tagName, "SUMMARY");
});

test("a stalled Drive read opens the last good copy and a late response cannot replace it", async () => {
  const stalled = deferred(), cacheKey = "dobby.ultimo.v1";
  const storedCopy = JSON.stringify({at:new Date().toISOString(), data:{pc:"{}", celular:null, vivo:null}});
  const h = phoneBrowser({datos:() => stalled.promise}, new Map([[cacheKey, storedCopy]]));
  await tick();
  const [expire] = Array.from(h.timers).find(([,ms]) => ms === 45000);
  expire();
  await tick();
  assert.match(h.nodes.get("m-load-text").textContent, /tardó demasiado.*usando la copia/);
  assert.equal(h.document.querySelector("main").hidden, false);
  assert.equal(h.nodes.get("m-load-retry").hidden, false);
  stalled.resolve({pc:"invalid", celular:null, vivo:null});
  await tick();
  assert.equal(h.storage.get(cacheKey), storedCopy);
});

test("conversation loads A/B arriving out of order keep the latest selection B", async () => {
  const h = harness(), a = deferred(), b = deferred();
  h.api(url => url.includes("conversation_id=A") ? a.promise : b.promise);
  const first = h.run("loadConversation('A')"), second = h.run("loadConversation('B')");
  b.resolve(history("B"));
  assert.equal(await second, true);
  a.resolve(history("A"));
  assert.equal(await first, false);
  assert.equal(h.run("conversationId"), "B");
  assert.equal(h.run("messages[0].content"), "Mensaje de B");
  assert.equal(h.run("loadingConversation"), false);
});

test("New conversation invalidates an outstanding conversation load", async () => {
  const h = harness(), pending = deferred();
  h.api(() => pending.promise);
  const loading = h.run("loadConversation('old')");
  h.nodes.get("new-chat").onclick();
  const freshId = h.run("conversationId");
  pending.resolve(history("old"));
  assert.equal(await loading, false);
  assert.equal(h.run("conversationId"), freshId);
  assert.notEqual(freshId, "old");
  assert.deepEqual(h.read("messages"), []);
  assert.equal(h.run("loadingConversation"), false);
});

test("a failed History conversation request preserves the current draft and selected notes", async () => {
  const h = harness();
  h.nodes.get("task").value = "Mi borrador sin enviar";
  h.nodes.get("details").value = "Mi material de referencia";
  h.run("selected=new Set([42])");
  h.api(async url => {
    if (url.startsWith("/api/history?")) return {items:[]};
    if (url.startsWith("/api/chat/conversations?")) return {items:[{id:"old",title:"Conversación anterior",updated_at:"2026-10-28T12:00:00Z"}]};
    throw new Error("No se pudo cargar el historial");
  });
  await h.run("loadHistory()");
  const open = h.nodes.get("history-list").querySelector(".conversation-card");
  await open.onclick();
  assert.equal(h.nodes.get("task").value, "Mi borrador sin enviar");
  assert.equal(h.nodes.get("details").value, "Mi material de referencia");
  assert.deepEqual(h.read("[...selected]"), [42]);
  assert.equal(h.run("conversationId"), "original");
});

test("checking connection retains the idempotency id after an ambiguous send failure", async () => {
  const h = harness();
  h.nodes.get("task").value = "Un mensaje cuyo resultado es incierto";
  h.api(async url => {
    if (url === "/api/chat/plan") return {decision:"ready"};
    throw h.error("Network connection lost");
  });
  await h.run("sendMessage()");
  const pending = h.read("pendingChat");
  assert.ok(pending?.id);
  h.api(async url => {
    assert.equal(url, "/api/chat/config");
    return {available:true, provider:"ChatGPT", auth_type:"chatgpt", message:"Conectado", default_model:"gpt-6.1-sol",
      models:[{id:"gpt-6.1-sol",name:"GPT-6.1 Sol",default_effort:"low",efforts:["low","max"]}]};
  });
  await h.nodes.get("refresh-chat").onclick();
  assert.deepEqual(h.read("pendingChat"), pending);
  assert.equal(h.nodes.get("task").value, "Un mensaje cuyo resultado es incierto");
});

test("a failed send restores the task without overwriting reference material typed while waiting", async () => {
  const h = harness(), pending = deferred();
  h.nodes.get("task").value = "Mensaje original";
  h.nodes.get("details").value = "Referencia original";
  h.api(url => url === "/api/chat/plan" ? Promise.resolve({decision:"ready"}) : pending.promise);
  const sending = h.run("sendMessage()");
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(h.nodes.get("task").value, "");
  h.nodes.get("details").value = "Nueva referencia escrita durante la espera";
  pending.reject(h.error("Network connection lost"));
  await sending;
  assert.equal(h.nodes.get("task").value, "Mensaje original");
  assert.equal(h.nodes.get("details").value, "Nueva referencia escrita durante la espera");
  assert.equal(h.run("busy"), false);
});

test("a real answer remains successful when refreshing its saved history fails", async () => {
  const h = harness();
  h.nodes.get("task").value = "La tarea enviada";
  h.api(async url => {
    if (url === "/api/chat/plan") return {decision:"ready"};
    if (url === "/api/chat") return {conversation_id:"original",answer:"La respuesta recibida",model:"gpt-6.1-sol",effort:"low"};
    throw new Error("History request failed");
  });
  await h.run("sendMessage()");
  assert.deepEqual(h.read("messages.map(m=>m.role)"), ["user", "assistant"]);
  assert.equal(h.run("messages[1].content"), "La respuesta recibida");
  assert.equal(h.nodes.get("chat-status").textContent, "");
  assert.equal(h.run("pendingChat"), null);
});

function definitionValues(node) {
  const result = {};
  for (const list of node.querySelectorAll("dl")) {
    for (let index = 0; index < list.children.length; index += 2) {
      result[list.children[index].textContent] = list.children[index + 1].textContent;
    }
  }
  return result;
}

function savedAnswer(extra = {}) {
  return {id:"saved-answer",role:"assistant",content:"Respuesta ya guardada",model:"gpt-6.1-sol",effort:"max",
    configuration:{requested_model:"Automático",auto_model:true,requested_effort:"max",auto_effort:false,
      reason:"Criterio conservado con la consulta original."},
    routing:{provider:"ChatGPT",mode:"General",auto_mode:true,reason:"Conexión elegida al enviar."},
    usage:{totalTokens:32,inputTokens:20,outputTokens:12},...extra};
}

const tick = () => new Promise(resolve => setImmediate(resolve));
function claudeCatalog(extra = {}) {
  return {provider:"Claude",available:true,installed:true,auth_type:"claude_subscription",message:"Sesión de Claude comprobada",
    default_model:"claude-test",models:[{id:"claude-test",name:"Claude de prueba",default_effort:"medium",efforts:["low","medium","high"],input_modalities:["text"]}],...extra};
}
function lowQuotaPlan(remaining = 9) {
  return {decision:"confirmation_required",provider:"ChatGPT",model:"gpt-6.1-sol",effort:"low",
    confirmation_token:"one-message-consent",quality_note:"Solo ChatGPT está conectado; la calidad de otras conexiones no está evaluada.",
    quota:{remaining_percent:remaining,reason_code:remaining === null ? "quota_unknown" : "quota_low",
      windows:[{remaining_percent:remaining,window_minutes:10080,resets_at:1793700000}]}};
}
function successfulChatApi(url) {
  if (url === "/api/chat") return {conversation_id:"original",answer:"Respuesta de prueba",model:"gpt-6.1-sol",effort:"low"};
  if (url.startsWith("/api/chat/history?")) return {conversation_id:"original",items:[{role:"user",content:"Mi tarea"},{role:"assistant",content:"Respuesta de prueba"}]};
  if (url === "/api/chat/usage") return {app:null,connections:[]};
  return {items:[]};
}

for (const dismiss of ["button", "escape", "close"]) {
  test(`low quota ${dismiss} cancellation keeps draft and notes, sends no chat, and defaults focus to cancel`, async () => {
    const h = harness();
    h.nodes.get("task").value = "Mi tarea";
    h.nodes.get("details").value = "Referencia personal";
    h.run("selected=new Set([42])");
    h.api(async url => { assert.equal(url, "/api/chat/plan"); return lowQuotaPlan(); });
    const sending = h.run("sendMessage()");
    await tick();
    assert.equal(h.nodes.get("quota-dialog").open, true);
    assert.equal(h.document.activeElement, h.nodes.get("quota-cancel"));
    assert.match(h.nodes.get("quota-summary").textContent, /queda 9 %/);
    assert.equal(h.nodes.get("task").value, "Mi tarea");
    assert.deepEqual(h.read("messages"), []);
    await h.run("sendMessage()"); // Repeat Enter cannot create another plan/send.
    assert.equal(h.apiCalls.length, 1);
    if (dismiss === "button") h.nodes.get("quota-cancel").click();
    if (dismiss === "escape") {
      let prevented = false;
      h.nodes.get("quota-dialog").dispatchEvent({type:"cancel",preventDefault(){prevented=true;}});
      assert.equal(prevented, true);
    }
    if (dismiss === "close") {
      h.nodes.get("quota-dialog").close();
      h.nodes.get("quota-dialog").dispatchEvent({type:"close"});
    }
    await sending;
    assert.equal(h.nodes.get("quota-dialog").open, false);
    assert.equal(h.nodes.get("task").value, "Mi tarea");
    assert.equal(h.nodes.get("details").value, "Referencia personal");
    assert.deepEqual(h.read("[...selected]"), [42]);
    assert.equal(h.run("pendingChat"), null);
    assert.equal(h.run("busy"), false);
    assert.equal(h.apiCalls.length, 1);
  });
}

test("accepting a quota warning sends the exact planned request once with its single-message token", async () => {
  const h = harness();
  h.nodes.get("task").value = "Mi tarea";
  h.api(async url => url === "/api/chat/plan" ? lowQuotaPlan() : successfulChatApi(url));
  const sending = h.run("sendMessage()"); await tick();
  h.nodes.get("quota-confirm").click(); h.nodes.get("quota-confirm").click();
  await sending;
  const plan = h.apiCalls.find(([url]) => url === "/api/chat/plan")[1];
  const chats = h.apiCalls.filter(([url]) => url === "/api/chat");
  assert.equal(chats.length, 1);
  assert.deepEqual(JSON.parse(JSON.stringify(chats[0][1])), {...JSON.parse(JSON.stringify(plan)),confirmation_token:"one-message-consent"});
  assert.equal(h.run("pendingChat"), null);
  assert.equal(h.nodes.get("task").value, "");
  assert.match(h.run("messages[1].content"), /Respuesta de prueba/);
});

test("unknown quota asks explicitly and reported zero remains a real zero", async () => {
  for (const remaining of [null, 0]) {
    const h = harness(); h.nodes.get("task").value = "Mi tarea";
    h.api(async () => lowQuotaPlan(remaining));
    const sending = h.run("sendMessage()"); await tick();
    if (remaining === null) {
      assert.match(h.nodes.get("quota-title").textContent, /No se pudo comprobar/);
      assert.match(h.nodes.get("quota-summary").textContent, /no hay un dato fiable/);
      assert.doesNotMatch(h.nodes.get("quota-summary").textContent, /queda 0/);
    } else assert.match(h.nodes.get("quota-summary").textContent, /queda 0 %/);
    h.nodes.get("quota-cancel").click(); await sending;
    assert.equal(h.apiCalls.filter(([url]) => url === "/api/chat").length, 0);
  }
});

test("quota labels do not round a value below 10 up to 10 or a positive value down to zero", () => {
  const h = harness();
  assert.equal(h.run("percentText(9.999)"), "9.99");
  assert.equal(h.run("percentText(0.001)"), "<0.01");
  assert.equal(h.run("percentText(0)"), "0");
  assert.equal(h.run("percentText(10)"), "10");
});

test("a draft edited while quota is checked is never sent using the old plan", async () => {
  const h = harness(), plan = deferred();
  h.nodes.get("task").value = "Texto original";
  h.api(() => plan.promise);
  const sending = h.run("sendMessage()");
  await tick();
  assert.equal(h.apiCalls[0]?.[0], "/api/chat/plan", "Edit only after the quota check actually started");
  h.nodes.get("task").value = "Texto modificado";
  h.nodes.get("details").value = "Nueva referencia";
  plan.resolve({decision:"ready"}); await sending;
  assert.equal(h.apiCalls.length, 1);
  assert.equal(h.nodes.get("task").value, "Texto modificado");
  assert.equal(h.nodes.get("details").value, "Nueva referencia");
  assert.match(h.nodes.get("chat-status").textContent, /borrador cambió/);
  assert.equal(h.run("busy"), false);
});

test("a failed preflight leaves the draft unchanged without creating a pending inference", async () => {
  const h = harness(); h.nodes.get("task").value = "Mi tarea";
  h.api(async () => { throw h.error("Network connection lost"); });
  await h.run("sendMessage()");
  assert.equal(h.apiCalls.length, 1);
  assert.equal(h.nodes.get("task").value, "Mi tarea");
  assert.equal(h.run("pendingChat"), null);
  assert.deepEqual(h.read("messages"), []);
});

test("a quota drop after a ready plan asks again; cancel sends no retry and restores the draft", async () => {
  const h = harness(); h.nodes.get("task").value = "Mi tarea";
  h.nodes.get("details").value = "Referencia";
  h.api(async url => {
    if (url === "/api/chat/plan") return {decision:"ready"};
    const error = new Error("La cuota cambió");
    error.status = 409; error.code = "quota_confirmation_required"; error.plan = lowQuotaPlan(); throw error;
  });
  const sending = h.run("sendMessage()"); await tick();
  assert.equal(h.nodes.get("quota-dialog").open, true);
  h.nodes.get("quota-cancel").click(); await sending;
  assert.equal(h.apiCalls.filter(([url]) => url === "/api/chat").length, 1);
  assert.equal(h.nodes.get("task").value, "Mi tarea");
  assert.equal(h.nodes.get("details").value, "Referencia");
  assert.deepEqual(h.read("messages"), []);
  assert.equal(h.run("pendingChat"), null);
});

test("a ready manual destination retains every manual choice and does not show the quota dialog", async () => {
  const h = harness(); h.nodes.get("task").value = "Mi tarea";
  h.run('$("provider").value="ChatGPT";$("model").value="gpt-6.1-sol";$("effort").value="max"');
  h.api(async url => url === "/api/chat/plan" ? {decision:"ready"} : successfulChatApi(url));
  await h.run("sendMessage()");
  assert.equal(h.nodes.get("quota-dialog").open, false);
  const request = h.apiCalls.find(([url]) => url === "/api/chat")[1];
  assert.equal(request.provider, "ChatGPT"); assert.equal(request.model, "gpt-6.1-sol"); assert.equal(request.effort, "max");
  assert.equal(request.confirmation_token, undefined);
});

test("HTTP quota errors retain their structured plan for the send-time guard", async () => {
  const h = harness(), plan = lowQuotaPlan();
  h.run('fetch=async()=>({ok:false,status:409,json:async()=>(' + JSON.stringify({error:"Confirmar cuota",code:"quota_confirmation_required",plan}) + ')})');
  await assert.rejects(h.run("api('/api/chat', {})"), error => {
    assert.equal(error.status, 409); assert.equal(error.code, "quota_confirmation_required");
    assert.deepEqual(JSON.parse(JSON.stringify(error.plan)), plan); return true;
  });
});

test("holding Enter cannot reopen a cancelled quota decision without a new key press", async () => {
  const h = harness(); h.nodes.get("task").value = "Mi tarea";
  h.api(async () => lowQuotaPlan());
  const sending = h.run("sendMessage()"); await tick();
  h.nodes.get("quota-cancel").click(); await sending;
  let prevented = false;
  h.nodes.get("task").dispatchEvent({type:"keydown",key:"Enter",repeat:true,preventDefault(){prevented=true;}});
  await tick();
  assert.equal(prevented, true);
  assert.equal(h.apiCalls.length, 1);
  assert.equal(h.nodes.get("quota-dialog").open, false);
});

test("cancelling after a quota race preserves a new draft without injecting the old reference", async () => {
  const h = harness(), send = deferred();
  h.nodes.get("task").value = "Mi tarea original";
  h.nodes.get("details").value = "Referencia de la tarea original";
  h.api(async url => url === "/api/chat/plan" ? {decision:"ready"} : send.promise);
  const sending = h.run("sendMessage()"); await tick();
  h.nodes.get("task").value = "Una tarea distinta";
  const error = new Error("Cuota cambió"); error.status=409; error.code="quota_confirmation_required"; error.plan=lowQuotaPlan();
  send.reject(error); await tick();
  h.nodes.get("quota-cancel").click(); await sending;
  assert.equal(h.nodes.get("task").value, "Una tarea distinta");
  assert.equal(h.nodes.get("details").value, "");
  assert.equal(h.run("messages[0].unsent"), true);
  assert.equal(h.run("messages[0].content"), "Mi tarea original");
  assert.match(h.nodes.get("conversation").textContent, /Tú · No enviado/);
});

test("a queued close from an earlier approval does not cancel a newly opened quota decision", async () => {
  const h = harness(); h.nodes.get("task").value = "Mi tarea";
  let calls = 0;
  h.api(async url => {
    if (url === "/api/chat/plan") return lowQuotaPlan();
    if (url === "/api/chat" && ++calls === 1) {
      const error = new Error("Plan cambió"); error.status=409; error.code="quota_confirmation_required";
      error.plan={...lowQuotaPlan(),confirmation_token:"new-message-consent"}; throw error;
    }
    return successfulChatApi(url);
  });
  const sending = h.run("sendMessage()"); await tick();
  h.nodes.get("quota-confirm").click(); await tick();
  assert.equal(h.nodes.get("quota-dialog").open, true);
  h.nodes.get("quota-dialog").dispatchEvent({type:"close"}); await tick();
  assert.equal(h.nodes.get("quota-dialog").open, true);
  assert.equal(h.run("busy"), true);
  h.nodes.get("quota-confirm").click(); await sending;
  assert.equal(calls, 2);
  assert.equal(h.apiCalls.filter(([url]) => url === "/api/chat")[1][1].confirmation_token, "new-message-consent");
});

test("saved message metadata opens its configuration dialog without an API call or send", async () => {
  const h = harness(), message = savedAnswer();
  h.nodes.get("task").value = "Un borrador que no se debe enviar";
  h.nodes.get("model").value = "gpt-6-sol";
  h.nodes.get("effort").value = "low";
  h.api(async () => { throw new Error("Opening saved metadata must not call an API"); });
  h.run("messages=" + JSON.stringify([message]) + ";renderConversation()");
  const requestsBefore = h.fetchCalls.length;
  const button = h.nodes.get("conversation").querySelector(".message-config");
  assert.equal(button.tagName, "BUTTON");
  assert.equal(button.textContent, "GPT-6.1 Sol · Max");
  assert.equal(button.attributes["aria-controls"], "message-info");
  await button.click();

  assert.equal(h.nodes.get("message-info").open, true);
  const values = definitionValues(h.nodes.get("message-info-content"));
  assert.equal(values["Modelo usado"], "GPT-6.1 Sol");
  assert.equal(values["Elección de modelo"], "Auto");
  assert.equal(values["Esfuerzo usado"], "Max");
  assert.equal(values["Elección de esfuerzo"], "Max");
  assert.equal(values["Total reportado"], "32");
  assert.match(h.nodes.get("message-info-content").textContent, /Criterio conservado con la consulta original/);
  assert.equal(h.apiCalls.length, 0);
  assert.equal(h.fetchCalls.length, requestsBefore);
  assert.equal(h.nodes.get("task").value, "Un borrador que no se debe enviar");
  assert.deepEqual(h.read("messages"), [message]);
  assert.equal(h.run("busy"), false);
  assert.equal(h.run("pendingChat"), null);

  // A broader explanation only adds a draft; sending still needs a user action.
  const addQuestion = h.nodes.get("message-info-content").querySelector("button");
  await addQuestion.click();
  assert.ok(h.nodes.get("task").value.startsWith("Un borrador que no se debe enviar\n\n"));
  assert.match(h.nodes.get("task").value, /Modelo usado: GPT-6\.1 Sol/);
  assert.match(h.nodes.get("task").value, /Criterio conservado con la consulta original/);
  assert.equal(h.nodes.get("message-info").open, false);
  assert.equal(h.document.activeElement, h.nodes.get("task"));
  assert.equal(h.apiCalls.length, 0);
  assert.equal(h.fetchCalls.length, requestsBefore);
  assert.deepEqual(h.read("messages"), [message]);
});

test("message token display preserves a reported zero and distinguishes unavailable values", async () => {
  const h = harness();
  const zero = savedAnswer({usage:{totalTokens:0,inputTokens:0,outputTokens:0,reasoningOutputTokens:0,
    cachedInputTokens:null,cacheWriteInputTokens:null}});
  const unavailable = savedAnswer({id:"unknown-usage",usage:{totalTokens:null,inputTokens:null,
    outputTokens:null,reasoningOutputTokens:null,cachedInputTokens:null,cacheWriteInputTokens:null}});
  h.run("messages=" + JSON.stringify([zero,unavailable]) + ";renderConversation()");
  const lines = h.nodes.get("conversation").querySelectorAll(".message-usage");
  assert.equal(lines[0].textContent, "0 tokens · entrada 0 · salida 0");
  assert.equal(lines[1].textContent, "Tokens no disponibles");

  const buttons = h.nodes.get("conversation").querySelectorAll(".message-config");
  await buttons[0].click();
  let values = definitionValues(h.nodes.get("message-info-content"));
  for (const label of ["Total reportado", "Entrada, incluido contexto", "Salida", "Razonamiento reportado"]) {
    assert.equal(values[label], "0", label);
  }
  assert.equal(values["Entrada recuperada de caché"], "No disponible");
  assert.equal(values["Entrada escrita en caché"], "No disponible");
  h.nodes.get("message-info").close();
  await buttons[1].click();
  values = definitionValues(h.nodes.get("message-info-content"));
  for (const label of ["Total reportado", "Entrada, incluido contexto", "Salida", "Razonamiento reportado"]) {
    assert.equal(values[label], "No disponible", label);
  }
});

test("all selectors display Auto while retaining the backend value Automático", async () => {
  const h = harness();
  const config = {available:true,provider:"ChatGPT",auth_type:"chatgpt",message:"Conectado",
    default_model:"gpt-6.1-sol",models:[{id:"gpt-6.1-sol",name:"GPT-6.1 Sol",default_effort:"low",efforts:["low","max"]}]};
  h.api(async url => { assert.equal(url, "/api/chat/config"); return config; });
  h.run('populate("mode", ["Automático","General","Estudio"]);populate("provider", ["Automático","ChatGPT"])');
  await h.run("refreshChatConfig()");
  for (const id of ["mode", "provider", "model", "effort"]) {
    const select = h.nodes.get(id);
    assert.equal(select.options[0].textContent, "Auto", id);
    assert.equal(select.options[0].value, "Automático", id);
    assert.equal(select.value, "Automático", id);
  }
  const maximum = h.nodes.get("effort").options.find(option => option.value === "max");
  assert.equal(maximum.textContent, "Max");
});

test("pointerdown outside a panel closes it without clearing the draft or restoring rail focus", () => {
  const h = harness(), task = h.nodes.get("task");
  task.value = "El borrador debe seguir aquí";
  h.nodes.get("details").value = "Material conservado";
  h.run("selected=new Set([42]);tab('memory')");
  const opener = h.document.querySelector('.nav[data-tab="memory"]');
  const openerFocuses = opener.focusCount;
  task.focus();
  const taskFocuses = task.focusCount;
  h.document.dispatchEvent({type:"pointerdown",target:task});
  assert.equal(h.nodes.get("utility-panel").hidden, true);
  assert.equal(task.value, "El borrador debe seguir aquí");
  assert.equal(h.nodes.get("details").value, "Material conservado");
  assert.deepEqual(h.read("[...selected]"), [42]);
  assert.equal(h.document.activeElement, task);
  assert.equal(task.focusCount, taskFocuses);
  assert.equal(opener.focusCount, openerFocuses);
  assert.equal(h.document.body.classList.contains("panel-open"), false);
});

test("pointerdown inside a panel or its rail does not dismiss it", () => {
  const h = harness();
  h.nodes.get("task").value = "Borrador intacto";
  h.run("tab('memory')");
  for (const target of [h.nodes.get("add-note"), h.document.querySelector('.nav[data-tab="help"]')]) {
    h.document.dispatchEvent({type:"pointerdown",target});
    assert.equal(h.nodes.get("utility-panel").hidden, false);
    assert.equal(h.nodes.get("utility-panel").dataset.tab, "memory");
    assert.equal(h.nodes.get("task").value, "Borrador intacto");
  }
  h.nodes.get("message-info").showModal();
  h.document.dispatchEvent({type:"pointerdown",target:h.nodes.get("task")});
  assert.equal(h.nodes.get("utility-panel").hidden, false, "An open dialog keeps its underlying panel in place");
});

test("task input grows from 42 px to content, caps at 180 px, and shrinks after clearing", () => {
  const h = harness(), task = h.nodes.get("task");
  const input = (value, scrollHeight) => {
    task.value = value; task.scrollHeight = scrollHeight; task.dispatchEvent({type:"input"});
  };
  input("", 36);
  assert.equal(task.style.height, "42px");
  assert.equal(task.style.overflowY, "hidden");
  input("Primera línea\nSegunda línea\nTercera línea", 116);
  assert.equal(task.style.height, "116px");
  assert.equal(task.style.overflowY, "hidden");
  input("Línea larga\n".repeat(30), 800);
  assert.equal(task.style.height, "180px");
  assert.equal(task.style.overflowY, "auto");
  input("", 36);
  assert.equal(task.style.height, "42px");
  assert.equal(task.style.overflowY, "hidden");
  assert.equal(h.nodes.get("send").disabled, true);
});

test("DOBBY usage and unknown provider quota remain unavailable rather than becoming zero", async () => {
  const h = harness();
  h.run('state.diagnostics.providers=[{name:"ChatGPT"}]');
  const snapshot = {
    app:{completed_requests:2,messages:4,tokens:{input:null,output:null,total:null,reasoning:null,cached_input:null},
      known_tokens:{total:null},unknown:{total:2}},
    connections:[{provider:"ChatGPT",limits:{available:true,buckets:[{id:"codex",primary:{remaining_percent:null,
      window_minutes:300,resets_at:null},secondary:null}]}}]
  };
  h.api(async url => { assert.equal(url, "/api/chat/usage"); return snapshot; });
  await h.run("refreshUsage()");
  const app = h.nodes.get("app-usage"), connection = h.nodes.get("connection-list");
  assert.match(app.querySelector("h3").textContent, /^DOBBY/);
  assert.match(app.textContent, /Total de tokens no disponible/);
  assert.doesNotMatch(app.textContent, /\b0 tokens/);
  assert.match(connection.textContent, /restante no disponible/);
  assert.doesNotMatch(connection.textContent, /\b0\s*%/);
  assert.equal(connection.querySelectorAll("meter").length, 0);
  assert.equal(definitionValues(app)["Entrada"], "No disponible");
});

test("reported zero usage and zero remaining quota are shown as actual zeros", async () => {
  const h = harness();
  h.run('state.diagnostics.providers=[{name:"ChatGPT"}]');
  const snapshot = {
    app:{completed_requests:1,messages:2,tokens:{input:0,output:0,total:0,reasoning:0,cached_input:0},
      known_tokens:{total:0},unknown:{total:0}},
    connections:[{provider:"ChatGPT",limits:{available:true,buckets:[{id:"codex",primary:{remaining_percent:0,
      window_minutes:300,resets_at:null},secondary:null}]}}]
  };
  h.api(async url => { assert.equal(url, "/api/chat/usage"); return snapshot; });
  await h.run("refreshUsage()");
  const app = h.nodes.get("app-usage"), connection = h.nodes.get("connection-list");
  assert.match(app.textContent, /0 tokens reportados/);
  assert.equal(definitionValues(app)["Entrada"], "0");
  assert.equal(definitionValues(app)["Salida"], "0");
  assert.match(connection.textContent, /queda 0 %/);
  const meters = connection.querySelectorAll("meter");
  assert.equal(meters.length, 1);
  assert.equal(meters[0].value, 0);
});

function savedQuota(extra = {}) {
  const window = {bucket_id:"codex",window:"primary",used_percent:21,remaining_percent:79,window_minutes:10080,resets_at:1793804377};
  return {provider:"ChatGPT",scope:"account",display_source:"after",used_percent:21,remaining_percent:79,
    checked_at:"2026-10-28T20:00:00+00:00",windows:[window],after_pending:false,
    before:{checked_at:"2026-10-28T19:59:00+00:00",windows:[{...window,used_percent:20,remaining_percent:80}]},
    after:{checked_at:"2026-10-28T20:00:00+00:00",windows:[window]},
    observed_delta:{comparable:true,used_percentage_points:1},...extra};
}

test("a saved answer shows its observed quota change beside tokens and ignores current totals", () => {
  const h = harness(), message = savedAnswer({quota_usage:savedQuota()});
  h.run("messages=" + JSON.stringify([message]) + ";renderConversation()");
  const quota = h.nodes.get("conversation").querySelector(".message-quota");
  assert.equal(quota.textContent, "Esta acción · ≈1 % de cuota (7 días)");
  assert.doesNotMatch(quota.textContent, /21|79|usado|disponible/);
  assert.equal(h.nodes.get("conversation").querySelector(".message-usage").textContent, "32 tokens · entrada 20 · salida 12");
  h.run('usageState={connections:[{provider:"ChatGPT",limits:{buckets:[{id:"codex",primary:{used_percent:90,remaining_percent:10,window_minutes:10080}}]}}]};renderConnections()');
  assert.equal(quota.textContent, h.nodes.get("conversation").querySelector(".message-quota").textContent);
  assert.equal(h.nodes.has("current-quota"), false);
});

test("old answers remain unmeasured and never show a current account total as their consumption", () => {
  const h = harness(), message = savedAnswer();
  h.run('messages=' + JSON.stringify([message]) + ';usageState={connections:[{provider:"ChatGPT",limits:{checked_at:"2026-10-28T20:00:00Z",buckets:[{id:"codex",primary:{used_percent:30,remaining_percent:70,window_minutes:10080},secondary:null}]}}]};renderConversation()');
  assert.equal(h.nodes.get("conversation").querySelector(".message-quota").textContent, "Esta acción · porcentaje de cuota no medido");
  assert.equal(h.nodes.has("current-quota"), false);
  assert.doesNotMatch(h.nodes.get("conversation").textContent, /30 %|70 %|última lectura/);
  assert.deepEqual(h.read("messages"), [message]);
});

test("pending, unmeasurable and unknown action percentages never become zero cost or account totals", () => {
  const h = harness();
  const zero = savedQuota({display_source:"before",after_pending:true,after:null,
    before:{windows:[{used_percent:0,remaining_percent:100,window_minutes:300}]}});
  assert.equal(h.run("messageQuotaLine(" + JSON.stringify(zero) + ")"), "Esta acción · midiendo porcentaje de cuota…");
  const unchanged = savedQuota({observed_delta:{comparable:true,used_percentage_points:0}});
  const unchangedLine = h.run("messageQuotaLine(" + JSON.stringify(unchanged) + ")");
  assert.match(unchangedLine, /cambio de cuota no detectable/); assert.doesNotMatch(unchangedLine, /0 %/);
  const unknown = savedQuota({display_source:null,before:null,after:null,windows:[],used_percent:null,remaining_percent:null,
    observed_delta:{comparable:false,used_percentage_points:null}});
  const line = h.run("messageQuotaLine(" + JSON.stringify(unknown) + ")");
  assert.match(line, /porcentaje de cuota no disponible/); assert.doesNotMatch(line, /\b0 %/);
  for (const delta of [{comparable:false,used_percentage_points:2}, {comparable:true,used_percentage_points:null}]) {
    assert.match(h.run("messageQuotaLine(" + JSON.stringify(savedQuota({observed_delta:delta})) + ")"), /no disponible/);
  }
});

test("each quota window shows its own change even when the most used window did not move", () => {
  const h = harness(), quota = savedQuota({
    selected_window:{used_percent:80,window_minutes:10080},
    observed_delta:{comparable:true,used_percentage_points:0,windows:[
      {window_minutes:10080,used_percent_before:80,used_percent_after:80,used_percentage_points:0},
      {window_minutes:300,used_percent_before:5,used_percent_after:7,used_percentage_points:2}
    ]}
  });
  const line = h.run("messageQuotaLine(" + JSON.stringify(quota) + ")");
  assert.equal(line, "Esta acción · cambio de cuota no detectable (7 días) · ≈2 % de cuota (5 horas)");
  assert.doesNotMatch(line, /80 %|7 %|5 %|sumado/);
  h.run("openMessageInfo(" + JSON.stringify(savedAnswer({quota_usage:quota})) + ")");
  const text = h.nodes.get("message-info-content").textContent;
  assert.match(text, /contador de 7 días marcó lo mismo/);
  assert.match(text, /5 horas\): \+2 puntos porcentuales/);
});

test("account quota details show reported periods and observed percentage points without claiming exact cost", () => {
  const h = harness(), message = savedAnswer({quota_usage:savedQuota()});
  h.api(() => { throw new Error("Opening saved quota must not call any service"); });
  h.run("openMessageInfo(" + JSON.stringify(message) + ")");
  const text = h.nodes.get("message-info-content").textContent;
  assert.match(text, /Cambio observado durante la consulta \(7 días\): \+1 punto porcentual/);
  assert.match(text, /Lecturas de la cuenta antes y después/);
  assert.match(text, /20 % usado.*21 % usado/);
  assert.match(text, /no equivale al porcentaje exacto gastado por este mensaje/);
  assert.match(text, /Se renueva/);
  assert.equal(h.apiCalls.length, 0);
  const zero = savedAnswer({quota_usage:savedQuota({observed_delta:{comparable:true,used_percentage_points:0}})});
  h.run("openMessageInfo(" + JSON.stringify(zero) + ")");
  assert.match(h.nodes.get("message-info-content").textContent, /marcó lo mismo antes y después/);
  assert.match(h.nodes.get("message-info-content").textContent, /No significa que esta acción haya consumido cero cuota/);
  assert.doesNotMatch(h.nodes.get("message-info-content").textContent, /gastó 0/);
  h.run("openMessageInfo(" + JSON.stringify(savedAnswer({quota_usage:savedQuota({observed_delta:{comparable:false,used_percentage_points:null}})})) + ")");
  assert.match(h.nodes.get("message-info-content").textContent, /No hay dos lecturas comparables/);
});

test("a pending quota refresh merges only saved metadata and preserves a new draft and pending message", async () => {
  const h = harness(), before = savedQuota({display_source:"before",after:null,after_pending:true});
  h.nodes.get("task").value = "Siguiente tarea sin enviar";
  h.nodes.get("details").value = "Referencia de la siguiente tarea";
  h.run("messages=" + JSON.stringify([savedAnswer({quota_usage:before}),{id:"pending-next",role:"user",content:"Siguiente envío"}]) + ";selected=new Set([42]);scheduleQuotaRefresh()");
  h.api(async url => {
    assert.match(url, /^\/api\/chat\/history\?/);
    return {conversation_id:"original",items:[savedAnswer({content:"Do not replace message content",quota_usage:savedQuota()})]};
  });
  assert.equal(h.timers.at(-1).delay, 2000);
  await h.timers.at(-1).fn();
  assert.equal(h.run("messages[0].quota_usage.after_pending"), false);
  assert.equal(h.run("messages[0].content"), "Respuesta ya guardada");
  assert.equal(h.run("messages[1].id"), "pending-next");
  assert.equal(h.nodes.get("task").value, "Siguiente tarea sin enviar");
  assert.equal(h.nodes.get("details").value, "Referencia de la siguiente tarea");
  assert.deepEqual(h.read("[...selected]"), [42]);
  assert.equal(h.timers.length, 1, "No further refresh is scheduled once after is known");
});

test("an old quota refresh cannot overwrite a different conversation and retries are bounded", async () => {
  const h = harness(), pending = deferred();
  h.run("messages=" + JSON.stringify([savedAnswer({quota_usage:savedQuota({after_pending:true})})]) + ";scheduleQuotaRefresh()");
  h.api(() => pending.promise);
  const refreshing = h.timers.at(-1).fn();
  h.run('conversationId="another";messages=[{id:"another-answer",role:"assistant",content:"Otra conversación"}]');
  pending.resolve({conversation_id:"original",items:[savedAnswer({quota_usage:savedQuota()})]}); await refreshing;
  assert.equal(h.run("messages[0].content"), "Otra conversación");
  assert.equal(h.run("messages[0].quota_usage"), undefined);
  const retry = harness();
  retry.run("messages=" + JSON.stringify([savedAnswer({quota_usage:savedQuota({after_pending:true})})]) + ";scheduleQuotaRefresh()");
  retry.api(async () => { throw new Error("Metadata unavailable"); });
  for (let index=0;index<4;index++) await retry.timers.at(-1).fn();
  assert.equal(retry.apiCalls.length, 4);
  assert.deepEqual(retry.timers.map(timer => timer.delay), [2000,4000,9000,20000]);
  assert.equal(retry.run("messages[0].content"), "Respuesta ya guardada");
  assert.match(retry.nodes.get("conversation").textContent, /porcentaje pendiente de actualizar/);
  assert.doesNotMatch(retry.nodes.get("conversation").textContent, /midiendo porcentaje/);
  retry.nodes.get("conversation").querySelector(".quota-refresh").click();
  assert.equal(retry.timers.length, 5);
  assert.equal(retry.timers.at(-1).delay, 2000);
  assert.equal(retry.run("quotaRefreshPaused"), false);
});

test("a successful answer keeps quota snapshots when its saved history cannot be refreshed", async () => {
  const h = harness(), quota = savedQuota(); h.nodes.get("task").value = "Mi tarea";
  h.api(async url => {
    if (url === "/api/chat/plan") return {decision:"ready"};
    if (url === "/api/chat") return {id:"saved-id",conversation_id:"original",answer:"Respuesta recibida",model:"gpt-6.1-sol",quota_usage:quota};
    throw new Error("History unavailable");
  });
  await h.run("sendMessage()");
  assert.deepEqual(h.read("messages[1].quota_usage"), quota);
  assert.equal(h.run("messages[1].id"), "saved-id:assistant");
  assert.match(h.nodes.get("conversation").querySelector(".message-quota").textContent, /≈1 % de cuota/);
});

const uploadedImage = {id:"file-image",name:"captura.png",mime_type:"image/png",size:3,kind:"image",content_url:"/api/attachments/file-image/content?project_id=1"};
function localFile(name="nota.txt", size=3) {
  return {name,type:name.endsWith(".png") ? "image/png" : "text/plain",size,
    arrayBuffer:async()=>new Uint8Array([65,66,67]).buffer};
}

test("uploading only stores a local attachment, disables sending until complete, and preserves the draft", async () => {
  const h = harness(), pending = deferred(); h.nodes.get("task").value = "Explica esta imagen";
  h.api(async (url, data) => {
    assert.equal(url, "/api/attachments"); assert.equal(data.data_base64,"QUJD"); return pending.promise;
  });
  h.run("globalThis.chosenFile=" + JSON.stringify({name:"captura.png",type:"image/png",size:3}));
  h.run("chosenFile.arrayBuffer=async()=>new Uint8Array([65,66,67]).buffer");
  const upload = h.run("uploadFiles([chosenFile])"); await tick();
  assert.equal(h.nodes.get("send").disabled, true);
  assert.equal(h.nodes.get("task").value, "Explica esta imagen");
  pending.resolve({item:uploadedImage}); await upload;
  assert.equal(h.run("attachments.length"),1);
  assert.deepEqual(h.read("currentSpec().attachment_ids"),["file-image"]);
  assert.equal(h.nodes.get("attachment-list").querySelector("img").src,uploadedImage.content_url);
  assert.equal(h.nodes.get("send").disabled,false);
  assert.deepEqual(h.apiCalls.map(([url])=>url),["/api/attachments"]);
  h.nodes.get("attachment-list").querySelector("button").click();
  assert.equal(h.run("attachments.length"),0);
  assert.equal(h.run("currentSpec().attachment_ids"),undefined,"Empty attachments keep the original idempotency shape");
});

test("oversized files are rejected before reading or uploading any bytes", async () => {
  const h = harness();
  h.run("globalThis.bigFile={name:'enorme.png',size:8*1024*1024+1,arrayBuffer(){throw new Error('Must not read')}}");
  h.api(() => {throw new Error("Must not upload");});
  await h.run("uploadFiles([bigFile])");
  assert.equal(h.apiCalls.length,0); assert.equal(h.run("attachments.length"),0);
  assert.match(h.nodes.get("chat-status").textContent,/8 MB/);
});

test("a completed upload cannot leak into a different project or erase its draft", async () => {
  const h = harness(), pending = deferred();
  h.run("globalThis.smallFile={name:'nota.txt',type:'text/plain',size:3,arrayBuffer:async()=>new Uint8Array([65,66,67]).buffer}");
  h.api(() => pending.promise);
  const upload = h.run("uploadFiles([smallFile])"); await tick();
  h.run("projectId=2;++attachmentVersion;attachments=[];$(\"task\").value='Borrador del otro proyecto'");
  pending.resolve({item:uploadedImage}); await upload;
  assert.equal(h.run("attachments.length"),0);
  assert.equal(h.nodes.get("task").value,"Borrador del otro proyecto");
});

test("file-only send plans a visible review instruction and quota cancellation retains all attachments", async () => {
  const h = harness();
  h.run("attachments="+JSON.stringify([uploadedImage])+";renderAttachments()");
  h.api(async (url,data) => {
    assert.equal(url,"/api/chat/plan"); assert.equal(data.task,"Revisa los archivos adjuntos.");
    assert.deepEqual(JSON.parse(JSON.stringify(data.attachment_ids)),["file-image"]); return lowQuotaPlan();
  });
  assert.equal(h.nodes.get("send").disabled,false);
  const sending = h.run("sendMessage()"); await tick();
  h.nodes.get("quota-cancel").click(); await sending;
  assert.deepEqual(h.read("attachments"),[uploadedImage]);
  assert.equal(h.nodes.get("task").value,"");
  assert.equal(h.apiCalls.length,1);
});

test("a failed send restores its attachments without mixing them into a different new draft", async () => {
  for (const nextDraft of ["", "Una tarea nueva"]) {
    const h = harness(), pending = deferred(); h.nodes.get("task").value = "Tarea original";
    h.run("attachments="+JSON.stringify([uploadedImage])+";renderAttachments()");
    h.api(async url => url === "/api/chat/plan" ? {decision:"ready"} : pending.promise);
    const sending = h.run("sendMessage()"); await tick();
    assert.equal(h.run("attachments.length"),0);
    h.nodes.get("task").value=nextDraft;
    pending.reject(h.error("Network failure")); await sending;
    assert.equal(h.run("attachments.length"),nextDraft ? 0 : 1);
    assert.equal(h.nodes.get("task").value,nextDraft || "Tarea original");
  }
});

test("chat rerenders preserve a reader's scroll position and follow only when already near the bottom", () => {
  const h = harness(), viewport=h.nodes.get("chat-scroll");
  viewport.scrollHeight=2000; viewport.clientHeight=500; viewport.scrollTop=240;
  h.run("messages="+JSON.stringify([savedAnswer()])+";renderConversation()");
  assert.equal(viewport.scrollTop,240);
  viewport.scrollTop=1480;
  h.run("renderConversation()");
  assert.equal(viewport.scrollTop,2000);
  assert.equal(h.nodes.get("task").value,"");
});

test("a viewport-constrained textarea scrolls internally even below the desktop height limit", () => {
  const h = harness(), task=h.nodes.get("task");
  task.value="Texto largo"; task.scrollHeight=170; task.clientHeight=110;
  h.run("resizeTask()");
  assert.equal(task.style.overflowY,"auto");
});

test("context toggle opens the scrolling context area and leaves the composer draft untouched", () => {
  const h=harness(); h.nodes.get("task").value="Mi mensaje";
  h.nodes.get("chat-scroll").scrollHeight=1000;
  h.nodes.get("context-toggle").click();
  assert.equal(h.nodes.get("context-options").open,true);
  assert.equal(h.nodes.get("context-toggle").attributes["aria-expanded"],"true");
  assert.equal(h.nodes.get("chat-scroll").scrollTop,1000);
  assert.equal(h.nodes.get("task").value,"Mi mensaje");
});

test("sending closes context and a delayed history refresh respects a reader who scrolled up", async () => {
  const h=harness(), historyPending=deferred(), viewport=h.nodes.get("chat-scroll");
  viewport.scrollHeight=2000;viewport.clientHeight=500;viewport.scrollTop=1500;
  h.nodes.get("task").value="Mi mensaje"; h.nodes.get("context-options").open=true;
  h.api(async url=> {
    if(url==="/api/chat/plan") return {decision:"ready"};
    if(url==="/api/chat") return {conversation_id:"original",answer:"Respuesta nueva"};
    if(url.startsWith("/api/chat/history?")) return historyPending.promise;
    return successfulChatApi(url);
  });
  const sending=h.run("sendMessage()");await tick();
  assert.equal(h.nodes.get("context-options").open,false);
  assert.equal(h.nodes.get("context-toggle").attributes["aria-expanded"],"false");
  viewport.scrollTop=200;
  historyPending.resolve({conversation_id:"original",items:[savedAnswer({content:"Respuesta nueva"})]});
  await sending;
  assert.equal(viewport.scrollTop,200);
});

test("changing project clears a previous upload status while the old attachment is still ignored", async () => {
  const h=harness(); h.nodes.get("project").value="2";
  h.nodes.get("chat-status").textContent="Añadiendo archivos…";
  h.nodes.get("chat-status").dataset.status="loading";
  h.api(async url=> url.startsWith("/api/chat/history?") ? {conversation_id:null,items:[]} : {items:[]});
  await h.run("loadProject()");
  assert.equal(h.nodes.get("chat-status").textContent,"");
  assert.equal(h.nodes.get("chat-status").dataset.status,"");
});

test("configuration dialog closes only on a plain outside click, preserving inside clicks and drags", () => {
  const h=harness(), dialog=h.nodes.get("message-info");
  dialog.getBoundingClientRect=()=>({left:100,right:600,top:80,bottom:550});
  assert.equal(dialog.querySelector('[data-close="message-info"]'),null);
  const down=(x,y,extra={})=>dialog.dispatchEvent({type:"pointerdown",clientX:x,clientY:y,button:0,isPrimary:true,...extra});
  const click=(x,y,extra={})=>dialog.dispatchEvent({type:"click",clientX:x,clientY:y,...extra});
  for (const [x,y] of [[110,90],[597,300]]) {
    dialog.showModal();down(x,y);click(x,y);assert.equal(dialog.open,true,"Padding and scrollbar are inside");
  }
  down(200,200);click(20,20);assert.equal(dialog.open,true,"A drag from inside does not dismiss");
  down(20,20);click(60,60);assert.equal(dialog.open,true,"A drag outside does not dismiss");
  down(20,20,{button:2});click(20,20);assert.equal(dialog.open,true,"Right click does not dismiss");
  down(20,20);dialog.dispatchEvent({type:"pointercancel"});click(20,20);assert.equal(dialog.open,true);
  down(20,20);click(21,20);assert.equal(dialog.open,false);
  assert.equal(h.apiCalls.length,0);
});

test("one Auto button opens all configuration fields without sending or changing the draft", () => {
  const h=harness(); h.nodes.get("task").value="Mi borrador"; h.nodes.get("details").value="Referencia";
  h.run("pendingChat={id:'retry-id',fingerprint:'same-request'};renderConfiguration()");
  assert.equal(h.nodes.get("configuration-summary").textContent,"Auto");
  assert.equal(h.document.querySelector(".composer").querySelectorAll("select").length,2);  // 0.1.104: Modo de DOBBY and Tu modo.
  assert.ok(h.document.querySelector(".composer").contains(h.nodes.get("persona")));
  assert.equal(h.nodes.get("provider").hidden,true);assert.equal(h.nodes.get("model").hidden,true);
  assert.equal(h.nodes.get("destination-model").tagName,"BUTTON");
  h.nodes.get("configuration-button").click();
  assert.equal(h.nodes.get("configuration-dialog").open,true);
  assert.match(h.nodes.get("configuration-description").textContent,/Destino: Auto/);
  assert.match(h.nodes.get("configuration-description").textContent,/menos del 10/);
  h.nodes.get("configuration-done").click();
  assert.equal(h.nodes.get("configuration-dialog").open,false);
  assert.equal(h.nodes.get("task").value,"Mi borrador"); assert.equal(h.nodes.get("details").value,"Referencia");
  assert.equal(h.run("pendingChat.id"),"retry-id"); assert.equal(h.apiCalls.length,0);
});

test("configuration summary distinguishes provider, specific model, and any manual mode or effort", () => {
  const h=harness();
  h.run('$("provider").value="ChatGPT";updateSendState()');
  assert.equal(h.nodes.get("configuration-summary").textContent,"ChatGPT");
  h.run('$("model").value="gpt-6.1-sol";$("effort").value="max";$("mode").value="Escritura";updateSendState()');
  assert.equal(h.nodes.get("configuration-summary").textContent,"GPT-6.1 Sol · Escritura · Max");
  h.run('$("provider").value="Claude";updateSendState()');
  assert.equal(h.nodes.get("configuration-summary").textContent,"Claude · Escritura");
  assert.equal(h.nodes.get("model").disabled,true);
  assert.match(h.nodes.get("configuration-notice").textContent,/conexión todavía no está disponible/);
  h.run('$("provider").value="Automático";$("model").value="Automático";$("mode").value="Automático";updateSendState()');
  assert.equal(h.nodes.get("configuration-summary").textContent,"Auto · Max","Manual effort cannot be mistaken for all-Auto");
  h.run('$("effort").value="Automático";updateSendState()');
  assert.equal(h.nodes.get("configuration-summary").textContent,"Auto");
});

test("a model chosen under Auto keeps the connection that owns it", () => {
  const h=harness();
  h.run('$("model").value="gpt-6.1-sol";updateSendState()');
  assert.match(h.nodes.get("configuration-description").textContent,/ChatGPT, la conexión del modelo que elegiste/);
  assert.match(h.nodes.get("configuration-description").textContent,/GPT-6.1 Sol, elegido por ti/);
});

test("Auto answers through Claude when ChatGPT cannot, and returns when it can", async () => {
  const h=harness();
  const down={provider:"ChatGPT",available:false,models:[],message:"Sin sesión"};
  const up={available:true,provider:"ChatGPT",auth_type:"chatgpt",message:"Conectado",default_model:"gpt-6.1-sol",models:[{id:"gpt-6.1-sol",name:"GPT-6.1 Sol",default_effort:"low",efforts:["low"]}]};
  const claude=claudeCatalog();
  h.api(async url=>{assert.equal(url,"/api/chat/config");return {...down,connections:[down,claude]};});
  await h.run("refreshChatConfig()");
  assert.equal(h.run("selectedConnection()"),"Claude");
  assert.equal(h.run("chatConfig.provider"),"Claude");
  assert.equal(h.run("chatReady()"),true);
  h.api(async url=>{assert.equal(url,"/api/chat/config?provider=Claude");return {...claude,connections:[up,claude]};});
  await h.run("refreshChatConfig()");
  assert.equal(h.run("selectedConnection()"),"ChatGPT");
  assert.equal(h.run("chatConfig.provider"),"ChatGPT");
  assert.equal(h.run("chatReady()"),true);
});

function fableCatalog() {
  return claudeCatalog({default_model:"claude-test",models:[{id:"claude-test",name:"Claude de prueba",default_effort:"default",efforts:["default","low"],input_modalities:["text"]},
    {id:"claude-fable-5-1",name:"Fable 5.1",default_effort:"default",efforts:["default","low"],input_modalities:["text"],needs_credits:true}]});
}
async function withFable() {
  const h=harness(); h.nodes.get("provider").value="Claude";
  h.api(async url=>{assert.equal(url,"/api/chat/config?provider=Claude");return fableCatalog();});
  await h.run('refreshChatConfig("Claude")');
  return h;
}
function chooseFable(h) { h.nodes.get("model").value="claude-fable-5-1"; h.nodes.get("model").dispatchEvent({type:"change"}); }

test("a model that needs credits stays listed and explains how to get them", async () => {
  const h=await withFable();
  assert.ok(h.nodes.get("model").options.some(option=>option.textContent==="Fable 5.1 · requiere créditos"));
  chooseFable(h);
  assert.equal(h.nodes.get("credits-dialog").open,true);
  assert.equal(h.nodes.get("credits-title").textContent,"Fable 5.1 requiere créditos");
  assert.match(h.nodes.get("credits-summary").textContent,/se pagan aparte/);
  assert.match(html,/id="credits-buy"[^>]*href="https:\/\/claude\.ai\/settings\/usage"[^>]*target="_blank"/);
  assert.equal(h.apiCalls.filter(([url])=>url==="/api/chat").length,0);
});

test("leaving the credits notice returns to the previous model and keeps the draft", async () => {
  const h=await withFable(); h.nodes.get("task").value="Mi borrador";
  chooseFable(h);
  h.nodes.get("credits-cancel").click();
  assert.equal(h.nodes.get("credits-dialog").open,false);
  assert.equal(h.nodes.get("model").value,"Automático");
  assert.equal(h.nodes.get("task").value,"Mi borrador");
  chooseFable(h);
  h.nodes.get("credits-dialog").dispatchEvent({type:"cancel",preventDefault(){}});
  assert.equal(h.nodes.get("model").value,"Automático");
});

test("someone with credits can keep the model", async () => {
  const h=await withFable();
  chooseFable(h);
  h.nodes.get("credits-keep").click();
  assert.equal(h.nodes.get("credits-dialog").open,false);
  assert.equal(h.nodes.get("model").value,"claude-fable-5-1");
  h.nodes.get("model").value="claude-test"; h.nodes.get("model").dispatchEvent({type:"change"});
  assert.equal(h.nodes.get("credits-dialog").open,false);
});

test("a refusal from Claude Code opens the same notice and restores the draft", async () => {
  const h=await withFable(); h.nodes.get("task").value="Mensaje para Fable";
  chooseFable(h); h.nodes.get("credits-keep").click();
  h.api(async url=>{
    if(url==="/api/chat/plan") return {decision:"ready"};
    if(url.startsWith("/api/chat/config")) return fableCatalog();
    if(url==="/api/chat"){const error=new Error("Fable 5.1 necesita créditos de uso");error.status=400;error.code="claude_model_needs_credits";throw error;}
    return {items:[]};
  });
  await h.run("sendMessage()");
  assert.equal(h.nodes.get("credits-dialog").open,true);
  assert.equal(h.nodes.get("task").value,"Mensaje para Fable");
});

test("Connections names a model outside the plan", async () => {
  const h=await withFable();
  h.run(`state.diagnostics.providers=[{name:"Claude"}];renderConnections()`);
  assert.match(h.nodes.get("connection-list").textContent,/Fable 5.1: no incluido en tu plan/);
});

test("while a message is sent the status shows what the server reports", async () => {
  const h=harness(); const reads=[];
  h.api(async url=>{reads.push(url);return {status:"Claude está pensando: Comparando opciones"};});
  h.run('stopWatching=watchProgress("id con espacio")');
  await h.timers.at(-1).fn();
  assert.equal(reads[0],"/api/chat/progress?id=id%20con%20espacio");
  assert.equal(h.nodes.get("chat-status").textContent,"Claude está pensando: Comparando opciones");
  assert.equal(h.nodes.get("chat-status").dataset.status,"loading");
  h.run("stopWatching()");
  h.nodes.get("chat-status").textContent="";
  await h.timers.at(-1).fn();
  assert.equal(reads.length,1);
});

test("writing warms the local model once a minute and only when something is on Auto", () => {
  const h=harness(); const before=h.fetchCalls.length;
  h.nodes.get("provider").value="Automático";
  const warmed=()=>h.fetchCalls.slice(before).filter(([url])=>url==="/api/local/warm");
  const type=text=>{h.nodes.get("task").value=text;h.nodes.get("task").dispatchEvent({type:"input"});};
  type("ho"); type("hola"); type("hola que");
  assert.equal(warmed().length,1);
  assert.equal(warmed()[0][1].method,"POST");
  assert.equal(warmed()[0][1].headers["X-Workbench-Token"],"test-token");
  assert.equal(h.apiCalls.length,0);
  h.run("localWarmAt=-Infinity");
  for (const id of ["mode","provider","model","effort"]) h.nodes.get(id).value="Fijo";
  type("hola otra vez");
  assert.equal(warmed().length,1);
});

test("while waiting, the chat shows what the AI is doing and keeps its thinking open as it grows", async () => {
  const h=harness();
  h.run(`messages=[{id:"pending-x",role:"user",content:"Hola"},{id:"thinking-x",role:"pending",status:"Enviando…",thought:"",seconds:0}];renderConversation()`);
  const article=h.nodes.get("conversation").children[1];
  assert.equal(article.dataset.pending,"x");
  assert.equal(article.querySelector(".message-thought").hidden,true);
  article.querySelector(".message-thought").open=true;
  h.run(`updatePending("x",{status:"Claude está pensando: Comparar",thought:"Comparar opciones",seconds:4})`);
  assert.equal(article.querySelector(".pending-status").textContent,"Claude está pensando: Comparar");
  assert.equal(article.querySelector(".pending-time").textContent,"4 s");
  assert.equal(article.querySelector(".message-thought").hidden,false);
  assert.equal(article.querySelector(".message-thought").open,true);
  assert.equal(article.querySelector(".thought-content").textContent,"Comparar opciones");
});

test("a saved answer keeps its thinking folded above the text", () => {
  const h=harness();
  h.run(`messages=[{role:"assistant",content:"Listo",model:"claude-test",provider:"Claude",thought:"Revisé dos caminos",response_seconds:12},{role:"assistant",content:"Sin pensar",model:"claude-test",provider:"Claude"}];renderConversation()`);
  const [first,second]=h.nodes.get("conversation").children;
  const thought=first.querySelector(".message-thought");
  assert.equal(thought.open,false);
  assert.equal(thought.querySelector("summary").textContent,"Pensamiento · 12 s");
  assert.equal(thought.querySelector(".thought-content").textContent,"Revisé dos caminos");
  assert.equal(second.querySelector(".message-thought"),null);
});

test("a failed status reading does not interrupt the message", async () => {
  const h=harness();
  h.api(async ()=>{throw new Error("sin conexión");});
  h.run('stopWatching=watchProgress("uno")');
  await h.timers.at(-1).fn();
  h.run("stopWatching()");
});

test("choices made in the configuration popup are preserved in the next actual request", async () => {
  const h=harness();h.nodes.get("task").value="Mi tarea";
  h.nodes.get("configuration-button").click();
  h.nodes.get("provider").value="ChatGPT"; h.nodes.get("provider").dispatchEvent({type:"change"});
  h.nodes.get("model").value="gpt-6.1-sol"; h.nodes.get("model").dispatchEvent({type:"change"});
  h.nodes.get("effort").value="max"; h.nodes.get("effort").dispatchEvent({type:"input"});
  h.nodes.get("configuration-done").click();
  assert.equal(h.apiCalls.length,0);
  h.api(async url=>url==="/api/chat/plan"?{decision:"ready"}:successfulChatApi(url));
  await h.run("sendMessage()");
  const request=h.apiCalls.find(([url])=>url==="/api/chat")[1];
  assert.equal(request.provider,"ChatGPT");assert.equal(request.model,"gpt-6.1-sol");assert.equal(request.effort,"max");
  h.run("setBusy(true)"); h.nodes.get("configuration-button").click();
  assert.equal(h.nodes.get("configuration-dialog").open,false);
});

const memorySuggestion = (extra={}) => ({suggested:true,source:"explicit_request",project_id:1,title:"Preferencia de idioma",body:"Prefiero respuestas en español.",local_only:true,...extra});
function savedMemoryNote(scope="project") {
  return {id:42,project_id:scope==="global"?null:1,title:"Preferencia de idioma",body:"Prefiero respuestas en español.",approved:true};
}

for (const dismiss of ["button","escape","backdrop"]) {
  test(`memory ${dismiss} cancellation never saves or generates and preserves draft and attachments`, async () => {
    const h=harness(); h.nodes.get("task").value="Recuerda que prefiero respuestas en español.";
    h.nodes.get("details").value="Referencia que no se copia";
    h.run("attachments="+JSON.stringify([uploadedImage])+";selected=new Set([7])");
    h.api(async url=>{assert.equal(url,"/api/memory/suggest");return memorySuggestion();});
    const sending=h.run("sendMessage()"); await tick();
    const dialog=h.nodes.get("memory-intent-dialog");
    assert.equal(dialog.open,true); assert.equal(h.nodes.get("memory-intent-scope").value,"project");
    assert.equal(h.nodes.get("memory-intent-body").value,"Prefiero respuestas en español.");
    assert.equal(h.nodes.get("memory-intent-body").value.includes("Referencia"),false);
    assert.equal(h.apiCalls.length,1);
    if(dismiss==="button") h.nodes.get("memory-intent-cancel").click();
    if(dismiss==="escape") dialog.dispatchEvent({type:"cancel",preventDefault(){}});
    if(dismiss==="backdrop") {
      dialog.getBoundingClientRect=()=>({left:100,right:600,top:80,bottom:550});
      dialog.dispatchEvent({type:"pointerdown",button:0,isPrimary:true,clientX:10,clientY:10});
      dialog.dispatchEvent({type:"click",clientX:10,clientY:10});
    }
    await sending;
    assert.equal(dialog.open,false);assert.equal(h.run("busy"),false);
    assert.equal(h.nodes.get("task").value,"Recuerda que prefiero respuestas en español.");
    assert.deepEqual(h.read("attachments"),[uploadedImage]);assert.deepEqual(h.read("[...selected]"),[7]);
    assert.deepEqual(h.read("messages"),[]);assert.equal(h.apiCalls.length,1);
  });
}

test("confirmed project/global memory saves locally even offline and never auto-selects it for the model", async () => {
  for(const scope of ["project","global"]) {
    const h=harness();h.nodes.get("task").value=scope==="project"?"Recuerda que prefiero respuestas en español.":"Save this in memory: I prefer Spanish replies.";
    h.run('chatConfig.available=false;chatConfig.message="Sin conexión";updateSendState()');
    assert.equal(h.nodes.get("send").disabled,false);
    h.api(async (url,data)=> {
      if(url==="/api/memory/suggest") return memorySuggestion();
      if(url==="/api/memory/save") {assert.equal(data.scope,scope);return {id:42,scope,project_id:scope==="global"?null:1,approved:true};}
      if(url.startsWith("/api/notes?")) return {items:[savedMemoryNote(scope)]};
      throw new Error("Memory alone must not call chat or quota");
    });
    const sending=h.run("sendMessage()");await tick();
    h.nodes.get("memory-intent-scope").value=scope;
    await h.nodes.get("memory-intent-save").click();await sending;
    assert.equal(h.nodes.get("task").value,"");assert.equal(h.run("notes[0].approved"),true);
    assert.deepEqual(h.read("[...selected]"),[]);assert.deepEqual(h.read("messages"),[]);
    assert.match(h.nodes.get("chat-status").textContent,/Memoria .*guardada/);
    assert.equal(h.apiCalls.filter(([url])=>url.startsWith("/api/chat")).length,0);
    h.nodes.get("task").value="Recuerda esto";
    const again=h.run("sendMessage()");await tick();
    assert.equal(h.nodes.get("memory-intent-scope").value,"project","Each new review starts scoped to the current project");
    h.nodes.get("memory-intent-cancel").click();await again;
  }
});

test("bare remember asks for content and double-clicks cannot duplicate a save", async () => {
  const h=harness(), save=deferred();h.nodes.get("task").value="Recuerda esto";
  h.api(async url=> {
    if(url==="/api/memory/suggest")return memorySuggestion({body:"",title:"Nueva memoria"});
    if(url==="/api/memory/save")return save.promise;
    return {items:[]};
  });
  const sending=h.run("sendMessage()");await tick();
  await h.nodes.get("memory-intent-save").click();
  assert.equal(h.apiCalls.length,1);assert.equal(h.nodes.get("memory-intent-dialog").open,true);
  h.nodes.get("memory-intent-body").value="Un dato revisado";
  const saving=h.nodes.get("memory-intent-save").click();await tick();
  await h.run("saveReviewedMemory()");
  h.nodes.get("memory-intent-dialog").dispatchEvent({type:"cancel",preventDefault(){}});
  assert.equal(h.nodes.get("memory-intent-dialog").open,true,"Do not pretend a committed write was cancelled while its receipt is pending");
  assert.equal(h.apiCalls.filter(([url])=>url==="/api/memory/save").length,1);
  save.resolve({id:42,scope:"project",project_id:1,approved:true});await saving;await sending;
});

test("an ambiguous memory save retries with the same id without generating a response", async () => {
  const h=harness();h.nodes.get("task").value="Recuerda que prefiero respuestas en español.";let attempts=0;
  h.api(async url=> {
    if(url==="/api/memory/suggest")return memorySuggestion();
    if(url==="/api/memory/save") {if(++attempts===1)throw h.error("Network lost");return {id:42,scope:"project",project_id:1,approved:true};}
    return {items:[]};
  });
  const sending=h.run("sendMessage()");await tick();
  await h.nodes.get("memory-intent-save").click();
  assert.equal(h.nodes.get("memory-intent-dialog").open,true);
  assert.match(h.nodes.get("memory-intent-status").textContent,/no se duplicará/);
  await h.nodes.get("memory-intent-save").click();await sending;
  const writes=h.apiCalls.filter(([url])=>url==="/api/memory/save");
  assert.equal(writes.length,2);assert.equal(writes[0][1].id,writes[1][1].id);
  assert.equal(h.apiCalls.filter(([url])=>url.startsWith("/api/chat")).length,0);
});

test("editing the draft during memory detection never prompts or stores stale content", async () => {
  for(const suggested of [true,false]) {
    const h=harness(), suggestion=deferred();h.nodes.get("task").value=suggested?"Recuerda que prefiero español":"Explica la memoria RAM";
    h.api(()=>suggestion.promise);
    const sending=h.run("sendMessage()");h.nodes.get("task").value="Recuerda que mi nombre es otro";
    suggestion.resolve(memorySuggestion({suggested}));await sending;
    assert.equal(h.nodes.get("memory-intent-dialog").open,false);assert.equal(h.apiCalls.length,1);
    assert.equal(h.nodes.get("task").value,"Recuerda que mi nombre es otro");
  }
});

test("an ordinary reference to memory follows normal chat when the detector rejects the command", async () => {
  const h=harness();h.nodes.get("task").value="Explica la memoria RAM";
  h.api(async url=>url==="/api/memory/suggest"?{suggested:false}:url==="/api/chat/plan"?{decision:"ready"}:successfulChatApi(url));
  await h.run("sendMessage()");
  assert.equal(h.nodes.get("memory-intent-dialog").open,false);
  assert.equal(h.apiCalls.filter(([url])=>url==="/api/chat").length,1);
  assert.equal(h.apiCalls.filter(([url])=>url==="/api/memory/save").length,0);
});

test("opening memory fetches current notes and ignores results from a previous project", async () => {
  const h=harness(), pending=deferred();
  h.api(async url=>url==="/api/memory/review" ? {frequency:"monthly",items:[]} : pending.promise);
  h.run("tab('memory')");assert.equal(h.apiCalls.length,2);
  h.run("projectId=2;++viewVersion;notes=[{id:99,project_id:2,title:'Nota del proyecto actual',body:'Actual',approved:true}]");
  pending.resolve({items:[savedMemoryNote("global")]});await tick();
  assert.equal(h.run("notes[0].id"),99);
});

test("a confirmed memory in a mixed request is not saved twice when the model reconnects", async () => {
  const h=harness();h.nodes.get("task").value="Recuerda que prefiero español y dime hola";
  h.run('chatConfig.available=false;chatConfig.message="Modelo sin conexión"');
  h.api(async url=> {
    if(url==="/api/memory/suggest")return memorySuggestion({local_only:false});
    if(url==="/api/memory/save")return {id:42,scope:"project",project_id:1,approved:true};
    if(url.startsWith("/api/notes?"))return {items:[savedMemoryNote()]};
    if(url==="/api/chat/plan")return {decision:"ready"};
    return successfulChatApi(url);
  });
  const first=h.run("sendMessage()");await tick();await h.nodes.get("memory-intent-save").click();await first;
  assert.match(h.nodes.get("chat-status").textContent,/guardada.*sin conexión/);
  h.run("chatConfig.available=true");await h.run("sendMessage()");
  assert.equal(h.apiCalls.filter(([url])=>url==="/api/memory/suggest").length,1);
  assert.equal(h.apiCalls.filter(([url])=>url==="/api/memory/save").length,1);
  assert.equal(h.apiCalls.filter(([url])=>url==="/api/chat").length,1);
});

const cleanupOriginal = "Bueno, por favor, explica cómo dividir una tarea en tres pasos sin cambiar los requisitos.";
const cleanupProposed = "Explica cómo dividir una tarea en tres pasos sin cambiar los requisitos.";
function cleanupReply(original = cleanupOriginal, cleaned = cleanupProposed, extra = {}) {
  return {original,cleaned,changed:true,reasons:["Muletillas iniciales."],...extra};
}

for (const dismiss of ["button","escape","backdrop"]) {
  test(`cleanup ${dismiss} cancellation keeps the original and context without planning or sending`, async () => {
    const h=harness(); h.nodes.get("task").value=cleanupOriginal;
    h.nodes.get("details").value="Referencia literal: x = 42";
    h.run("attachments="+JSON.stringify([uploadedImage])+";selected=new Set([7]);renderAttachments()");
    assert.equal(h.nodes.get("message-cleanup").value,"review","The real markup enables review by default");
    h.api(async (url,data)=> {
      assert.equal(url,"/api/message/clean");assert.equal(data.task,cleanupOriginal);
      return cleanupReply();
    });
    const sending=h.run("sendMessage()");await tick();
    const dialog=h.nodes.get("cleanup-dialog");
    assert.equal(dialog.open,true);assert.equal(h.run("busy"),true);
    assert.equal(h.nodes.get("cleanup-cancel").focused,true);
    assert.equal(h.nodes.get("cleanup-original").value,cleanupOriginal);
    assert.equal(h.nodes.get("cleanup-proposed").value,cleanupProposed);
    assert.equal(h.nodes.get("cleanup-original").hasAttribute("readonly"),true);
    assert.equal(h.nodes.get("cleanup-proposed").hasAttribute("readonly"),true);
    assert.match(h.nodes.get("cleanup-stats").textContent,/caracteres/);
    assert.doesNotMatch(h.nodes.get("cleanup-stats").textContent,/%|tokens/i);
    await h.run("sendMessage()");
    assert.equal(h.apiCalls.length,1,"A repeated send while reviewing cannot start another operation");
    if(dismiss==="button") h.nodes.get("cleanup-cancel").click();
    if(dismiss==="escape") dialog.dispatchEvent({type:"cancel",preventDefault(){}});
    if(dismiss==="backdrop") {
      dialog.getBoundingClientRect=()=>({left:100,right:600,top:80,bottom:550});
      dialog.dispatchEvent({type:"pointerdown",button:0,isPrimary:true,clientX:10,clientY:10});
      dialog.dispatchEvent({type:"click",clientX:10,clientY:10});
    }
    await sending;
    assert.equal(dialog.open,false);assert.equal(h.run("busy"),false);
    assert.equal(h.nodes.get("task").value,cleanupOriginal);
    assert.equal(h.nodes.get("details").value,"Referencia literal: x = 42");
    assert.deepEqual(h.read("attachments"),[uploadedImage]);assert.deepEqual(h.read("[...selected]"),[7]);
    assert.deepEqual(h.read("messages"),[]);assert.equal(h.run("pendingChat"),null);
    assert.equal(h.apiCalls.length,1);assert.equal(h.nodes.get("task").focused,true);
  });
}

for (const choice of ["original","proposed"]) {
  test(`cleanup ${choice} choice is the exact payload approved by quota and sent with its attachments`, async () => {
    const h=harness(), expected=choice==="proposed"?cleanupProposed:cleanupOriginal;
    h.nodes.get("task").value=cleanupOriginal;h.nodes.get("details").value="Datos intactos: 25 kg, no 20 kg.";
    h.run("attachments="+JSON.stringify([uploadedImage])+";selected=new Set([9,3]);renderAttachments()");
    h.api(async url=>url==="/api/message/clean"?cleanupReply():url==="/api/chat/plan"?lowQuotaPlan():successfulChatApi(url));
    const sending=h.run("sendMessage()");await tick();
    h.nodes.get("cleanup-use-"+choice).click();await tick();
    assert.equal(h.nodes.get("cleanup-dialog").open,false);
    assert.equal(h.nodes.get("quota-dialog").open,true);
    assert.equal(h.nodes.get("task").value,cleanupOriginal,"Review must not replace the original draft before sending");
    assert.equal(h.apiCalls.filter(([url])=>url==="/api/chat").length,0);
    const planned=h.apiCalls.find(([url])=>url==="/api/chat/plan")[1];
    assert.equal(planned.task,expected);
    assert.equal(planned.original_task,choice==="proposed"?cleanupOriginal:undefined);
    assert.equal(planned.details,"Datos intactos: 25 kg, no 20 kg.");
    assert.deepEqual(Array.from(planned.attachment_ids),[uploadedImage.id]);
    assert.deepEqual(Array.from(planned.note_ids),[3,9]);
    assert.match(h.nodes.get("quota-details").textContent,new RegExp(expected.replace(/[.*+?^${}()|[\]\\]/g,"\\$&")));
    h.nodes.get("quota-confirm").click();await sending;
    const sent=h.apiCalls.filter(([url])=>url==="/api/chat");assert.equal(sent.length,1);
    assert.deepEqual(JSON.parse(JSON.stringify(sent[0][1])),{...JSON.parse(JSON.stringify(planned)),confirmation_token:"one-message-consent"});
    assert.equal(h.apiCalls.filter(([url])=>url==="/api/message/clean").length,1);
  });
}

for (const phase of ["request","dialog"]) {
  test(`a draft changed during cleanup ${phase} is preserved and never sent using the old proposal`, async () => {
    const h=harness(), cleaning=deferred();h.nodes.get("task").value=cleanupOriginal;
    h.api(url=> {assert.equal(url,"/api/message/clean");return phase==="request"?cleaning.promise:Promise.resolve(cleanupReply());});
    const sending=h.run("sendMessage()");
    if(phase==="dialog") {await tick();assert.equal(h.nodes.get("cleanup-dialog").open,true);}
    h.nodes.get("task").value="Una tarea nueva que aún no envié";
    h.nodes.get("details").value="Referencia nueva";h.nodes.get("task").dispatchEvent({type:"input"});
    if(phase==="request") cleaning.resolve(cleanupReply());
    else h.nodes.get("cleanup-use-proposed").click();
    await sending;
    assert.equal(h.nodes.get("task").value,"Una tarea nueva que aún no envié");
    assert.equal(h.nodes.get("details").value,"Referencia nueva");
    assert.equal(h.nodes.get("cleanup-dialog").open,false);
    assert.equal(h.apiCalls.length,1);assert.deepEqual(h.read("messages"),[]);
    assert.equal(h.run("cleanupReviewed"),null);assert.equal(h.run("busy"),false);
    assert.match(h.nodes.get("chat-status").textContent,/borrador cambió/);
  });
}

test("an ambiguous cleaned send restores the original and retries the same final payload id without reviewing again", async () => {
  const h=harness();h.nodes.get("task").value=cleanupOriginal;h.nodes.get("details").value="Referencia conservada";
  h.run("attachments="+JSON.stringify([uploadedImage])+";selected=new Set([7]);renderAttachments()");
  let attempts=0;
  h.api(async url=> {
    if(url==="/api/message/clean")return cleanupReply();
    if(url==="/api/chat/plan")return {decision:"ready"};
    if(url==="/api/chat" && ++attempts===1)throw h.error("Network connection lost after sending");
    return successfulChatApi(url);
  });
  const first=h.run("sendMessage()");await tick();h.nodes.get("cleanup-use-proposed").click();await first;
  const pending=h.read("pendingChat");assert.ok(pending?.id);
  assert.equal(h.nodes.get("task").value,cleanupOriginal,"A failed cleaned send restores what the user originally wrote");
  assert.equal(h.nodes.get("details").value,"Referencia conservada");
  assert.deepEqual(h.read("attachments"),[uploadedImage]);assert.deepEqual(h.read("[...selected]"),[7]);
  await h.run("sendMessage()");
  const sent=h.apiCalls.filter(([url])=>url==="/api/chat");assert.equal(sent.length,2);
  assert.equal(sent[0][1].id,pending.id);assert.equal(sent[1][1].id,pending.id);
  assert.deepEqual(JSON.parse(JSON.stringify(sent[1][1])),JSON.parse(JSON.stringify(sent[0][1])));
  assert.equal(sent[1][1].task,cleanupProposed);assert.equal(sent[1][1].original_task,cleanupOriginal);
  assert.equal(h.apiCalls.filter(([url])=>url==="/api/message/clean").length,1);
  assert.equal(h.nodes.get("cleanup-dialog").open,false);assert.equal(h.run("pendingChat"),null);
});

test("disabling cleanup bypasses local review for a long filler-prefixed message and sends the original", async () => {
  const h=harness(), original="Bueno, "+"mantén todos los datos y requisitos. ".repeat(12);
  h.nodes.get("task").value=original;h.nodes.get("message-cleanup").value="off";
  h.api(async url=> {
    assert.notEqual(url,"/api/message/clean");
    return url==="/api/chat/plan"?{decision:"ready"}:successfulChatApi(url);
  });
  await h.run("sendMessage()");
  const sent=h.apiCalls.find(([url])=>url==="/api/chat")[1];
  assert.equal(sent.task,original);assert.equal(sent.original_task,undefined);
  assert.equal(h.nodes.get("cleanup-dialog").open,false);
});

test("a protected long message with no proposed change proceeds without opening a cleanup dialog", async () => {
  const h=harness(), original="```txt\n"+"Datos literales: no cambiar 25 kg por 20 kg.\n".repeat(8)+"```";
  h.nodes.get("task").value=original;
  h.api(async url=>url==="/api/message/clean"?cleanupReply(original,original,{changed:false,reasons:[]}):url==="/api/chat/plan"?{decision:"ready"}:successfulChatApi(url));
  await h.run("sendMessage()");
  assert.equal(h.nodes.get("cleanup-dialog").open,false);
  assert.equal(h.apiCalls.find(([url])=>url==="/api/chat")[1].task,original);
  assert.equal(h.apiCalls.filter(([url])=>url==="/api/message/clean").length,1);
});

test("saved cleaned messages expose the exact original as inert text in chat history", async () => {
  const h=harness(), original='<script>globalThis.cleanupExecuted=true</script>\n<img src=x onerror="cleanupExecuted=true">\nNo cambies 25 kg.';
  const cleaned="No cambies 25 kg.";
  h.api(async url=> {
    assert.match(url,/^\/api\/chat\/history\?/);
    return {conversation_id:"original",items:[{id:"cleaned-user",role:"user",content:cleaned,original_task:original}]};
  });
  await h.run("loadConversation('original')");
  const article=h.nodes.get("conversation").children[0], disclosure=article.querySelector(".message-original");
  assert.ok(disclosure);assert.match(disclosure.querySelector("summary").textContent,/ver original/);
  assert.equal(article.querySelector(".message-content").textContent,cleaned);
  assert.equal(disclosure.querySelector(".original-content").textContent,original);
  assert.equal(disclosure.querySelector("script"),null);assert.equal(disclosure.querySelector("img"),null);
  assert.equal(h.run("globalThis.cleanupExecuted"),undefined);
  assert.equal(h.apiCalls.length,1);
});

test("cleanup preview treats reasons and both versions as data and rejects an invalid proposal without sending", async () => {
  const h=harness(), reason='<img src=x onerror="previewExecuted=true">';h.nodes.get("task").value=cleanupOriginal;
  h.api(async url=> {assert.equal(url,"/api/message/clean");return cleanupReply(cleanupOriginal,cleanupProposed,{reasons:[reason]});});
  const sending=h.run("sendMessage()");await tick();
  assert.equal(h.nodes.get("cleanup-reasons").textContent,reason);
  assert.equal(h.nodes.get("cleanup-reasons").querySelector("img"),null);
  h.nodes.get("cleanup-cancel").click();await sending;
  for(const reply of [cleanupReply(cleanupOriginal,""),cleanupReply("another original",cleanupProposed)]) {
    const invalid=harness();invalid.nodes.get("task").value=cleanupOriginal;
    invalid.api(async url=> {assert.equal(url,"/api/message/clean");return reply;});
    await invalid.run("sendMessage()");
    assert.equal(invalid.nodes.get("task").value,cleanupOriginal);
    assert.equal(invalid.nodes.get("cleanup-dialog").open,false);assert.equal(invalid.apiCalls.length,1);
    assert.equal(invalid.nodes.get("chat-status").dataset.status,"error");
    assert.deepEqual(invalid.read("messages"),[]);
  }
});

test("selecting Claude disables sending until its own catalog arrives and preserves the draft and context", async () => {
  const h=harness(), pending=deferred();
  h.nodes.get("task").value="Mi tarea";h.nodes.get("details").value="Referencia";
  h.nodes.get("model").value="gpt-6.1-sol";h.nodes.get("effort").value="max";
  h.run("selected=new Set([42]);attachments=["+JSON.stringify(uploadedImage)+"]");
  h.api(url=> {assert.equal(url,"/api/chat/config?provider=Claude");return pending.promise;});
  h.nodes.get("provider").value="Claude";h.nodes.get("provider").dispatchEvent({type:"change"});
  assert.equal(h.nodes.get("send").disabled,true);assert.equal(h.nodes.get("model").disabled,true);
  assert.equal(h.nodes.get("model").value,"Automático");assert.equal(h.nodes.get("effort").value,"Automático");
  assert.equal(h.nodes.get("configuration-summary").textContent,"Claude");
  await h.run("sendMessage()");assert.equal(h.apiCalls.length,1,"No plan or chat may use the previous provider catalog");
  pending.resolve(claudeCatalog());await tick();
  assert.equal(h.run("chatConfig.provider"),"Claude");assert.equal(h.run("configLoading"),false);
  assert.deepEqual(h.nodes.get("model").options.map(option=>option.value),["Automático","claude-test"]);
  assert.deepEqual(h.nodes.get("effort").options.map(option=>option.value),["Automático","low","medium","high"]);
  assert.equal(h.nodes.get("send").disabled,false);
  assert.match(h.nodes.get("configuration-description").textContent,/Destino: Claude/);
  assert.equal(h.nodes.get("task").value,"Mi tarea");assert.equal(h.nodes.get("details").value,"Referencia");
  assert.deepEqual(h.read("[...selected]"),[42]);assert.deepEqual(h.read("attachments"),[uploadedImage]);
});

test("a late Claude catalog cannot replace a newer Auto ChatGPT selection", async () => {
  const h=harness(), claude=deferred(), gpt=deferred(), original=h.read("chatConfig");
  h.nodes.get("task").value="Mi tarea";
  h.api(url=>url.includes("provider=Claude")?claude.promise:gpt.promise);
  h.nodes.get("provider").value="Claude";h.nodes.get("provider").dispatchEvent({type:"change"});
  h.nodes.get("provider").value="Automático";h.nodes.get("provider").dispatchEvent({type:"change"});
  gpt.resolve(original);await tick();
  assert.equal(h.run("chatConfig.provider"),"ChatGPT");assert.equal(h.nodes.get("send").disabled,false);
  claude.resolve(claudeCatalog());await tick();
  assert.equal(h.run("chatConfig.provider"),"ChatGPT");assert.equal(h.run("configLoading"),false);
  assert.deepEqual(h.nodes.get("model").options.map(option=>option.value),["Automático","gpt-6.1-sol"]);
  assert.equal(h.nodes.get("configuration-summary").textContent,"Auto");
  assert.equal(h.run("providerConfigs.Claude.provider"),"Claude","A background result may update its own connection card");
  assert.equal(h.apiCalls.length,2);
});

test("Claude rejects a ChatGPT or unidentified catalog from an old server without sending", async () => {
  for(const wrongProvider of ["ChatGPT",undefined]) {
    const h=harness(), response=h.read("chatConfig");
    if(wrongProvider===undefined) delete response.provider;
    h.nodes.get("task").value="Mi tarea";h.nodes.get("provider").value="Claude";
    h.api(async url=> {assert.equal(url,"/api/chat/config?provider=Claude");return response;});
    await h.run("refreshChatConfig()");await h.run("sendMessage()");
    assert.equal(h.run("chatReady()"),false);assert.equal(h.run("chatConfig.available"),false);
    assert.deepEqual(h.nodes.get("model").options.map(option=>option.value),["Automático"]);
    assert.equal(h.nodes.get("send").disabled,true);assert.equal(h.apiCalls.length,1);
    assert.equal(h.nodes.get("task").value,"Mi tarea");assert.deepEqual(h.read("messages"),[]);
  }
});

test("a manual Claude send keeps its real model and effort and its fallback answer identifies Claude", async () => {
  const h=harness();h.nodes.get("task").value="Mi tarea";h.nodes.get("provider").value="Claude";
  h.api(async url=> {assert.equal(url,"/api/chat/config?provider=Claude");return claudeCatalog();});
  await h.run("refreshChatConfig()");h.nodes.get("model").value="claude-test";h.nodes.get("effort").value="high";
  h.api(async url=> {
    if(url==="/api/chat/plan") return {decision:"ready",provider:"Claude",model:"claude-test",effort:"high"};
    if(url==="/api/chat") return {id:"claude-reply",conversation_id:"original",provider:"Claude",answer:"Respuesta de Claude",model:"claude-test",effort:"high"};
    if(url.startsWith("/api/chat/history?")) throw new Error("History unavailable");
    return successfulChatApi(url);
  });
  await h.run("sendMessage()");
  const plan=h.apiCalls.find(([url])=>url==="/api/chat/plan")[1],sent=h.apiCalls.find(([url])=>url==="/api/chat")[1];
  assert.equal(sent.provider,"Claude");assert.equal(sent.model,"claude-test");assert.equal(sent.effort,"high");
  assert.equal(plan.provider,sent.provider);assert.equal(plan.model,sent.model);assert.equal(plan.effort,sent.effort);
  assert.equal(h.nodes.get("quota-dialog").open,false);assert.equal(h.run("messages[1].provider"),"Claude");
  assert.match(h.nodes.get("conversation").textContent,/Claude de prueba/);
});

test("historical model names and default explanations use the message provider rather than the current selection", () => {
  const h=harness();
  h.run('providerConfigs.ChatGPT={provider:"ChatGPT",available:true,default_model:"shared",models:[{id:"shared",name:"GPT guardado",default_effort:"low"}]};chatConfig={provider:"Claude",available:true,default_model:"shared",models:[{id:"shared",name:"Claude actual",default_effort:"high"}]};$("provider").value="Claude"');
  const gpt=savedAnswer({model:"shared",configuration:{},routing:{provider:"ChatGPT"}});
  const claude=savedAnswer({id:"claude",model:"shared",configuration:{},routing:{provider:"Claude"}});
  h.api(()=> {throw new Error("Reading history metadata must not call providers");});
  h.run("messages="+JSON.stringify([gpt,claude])+";renderConversation()");
  const names=h.nodes.get("conversation").querySelectorAll(".message-config").map(node=>node.textContent);
  assert.match(names[0],/GPT guardado/);assert.match(names[1],/Claude actual/);
  h.run("openMessageInfo("+JSON.stringify(gpt)+")");
  const text=h.nodes.get("message-info-content").textContent;
  assert.match(text,/referencia actual para ChatGPT/);assert.match(text,/GPT guardado/);assert.doesNotMatch(text,/Claude actual/);
  assert.equal(h.apiCalls.length,0);
});

test("checking Claude from Connections updates only its card and keeps Auto and the active model unchanged", async () => {
  const h=harness();h.nodes.get("task").value="Mi tarea";h.nodes.get("model").value="gpt-6.1-sol";
  h.run('state.diagnostics.providers=[{name:"ChatGPT"},{name:"Claude"}];renderConnections()');
  h.api(async url=> {
    if(url==="/api/chat/config?provider=Claude") return claudeCatalog();
    assert.equal(url,"/api/chat/usage");return {app:null,connections:[{provider:"Claude",connected:true,limits:{available:false,buckets:[]}}]};
  });
  await h.nodes.get("connection-list").children[1].querySelector(".connection-check").click();
  assert.equal(h.run("chatConfig.provider"),"ChatGPT");assert.equal(h.nodes.get("provider").value,"Automático");
  assert.equal(h.nodes.get("model").value,"gpt-6.1-sol");assert.equal(h.nodes.get("task").value,"Mi tarea");
  const cards=h.nodes.get("connection-list").children;
  assert.match(cards[0].textContent,/CHAT DISPONIBLE/);assert.match(cards[1].textContent,/CHAT DISPONIBLE.*Claude/);
  assert.match(cards[1].textContent,/Cuota restante no disponible/);assert.equal(cards[1].querySelectorAll("meter").length,0);
  assert.deepEqual(h.apiCalls.map(([url])=>url).sort(),["/api/chat/config?provider=Claude","/api/chat/usage"].sort());
});

test("Claude without a session offers Iniciar sesión, says what each check found and notices the sign-in by itself", async () => {
  const h=harness(), posts=[];
  let signedIn=false;
  const noSession=()=>claudeCatalog({available:false,installed:true,needs_login:true,models:[],message:"Inicia sesión con «claude auth login» en tu cuenta de Claude."});
  h.api(async (url,data)=>{
    if(url==="/api/claude/login"){posts.push(data);return {opened:true};}
    if(url==="/api/chat/config?provider=Claude") return signedIn?claudeCatalog():noSession();
    if(url==="/api/chat/usage") return {app:null,connections:[]};
    throw new Error("Llamada inesperada: "+url);
  });
  h.run('state.diagnostics.providers=[{name:"Claude"}]');
  await h.run('refreshChatConfig("Claude")');
  const card=()=>h.nodes.get("connection-list").children[0];
  assert.match(card().textContent,/INICIA SESIÓN/);
  // A check always says what it found, so a press never looks like nothing happened.
  await card().querySelector(".connection-check").click();
  assert.match(card().querySelector(".connection-checked").textContent,/Comprobado a las .*todavía sin sesión/);
  await card().querySelector(".connection-login").click();
  assert.equal(JSON.stringify(posts),JSON.stringify([{}]));
  assert.equal(card().querySelector(".connection-login").textContent,"Esperando tu inicio de sesión…");
  assert.equal(card().querySelector(".connection-login").disabled,true);
  assert.match(card().textContent,/Se abrió una ventana/);
  // While he signs in, DOBBY checks every few seconds; once the program reports the session, the card updates.
  await h.timers.filter(timer=>timer.delay===5000).at(-1).fn();
  assert.match(card().textContent,/INICIA SESIÓN/);
  signedIn=true;
  await h.timers.filter(timer=>timer.delay===5000).at(-1).fn();
  assert.match(card().textContent,/CHAT DISPONIBLE/);
  assert.equal(card().querySelector(".connection-login"),null);
  assert.equal(h.nodes.get("toast").textContent,"Claude conectado.");
});

test("ChatGPT can be checked like Claude and Gemini, and each check says what it found", async () => {
  const h=harness(), gpt=h.read("chatConfig");
  h.run('state.diagnostics.providers=[{name:"ChatGPT"},{name:"Claude"},{name:"Gemini"}];renderConnections()');
  const cards=()=>h.nodes.get("connection-list").children;
  assert.deepEqual(cards().map(card=>card.querySelector(".connection-check")?.textContent),["Comprobar ChatGPT","Comprobar Claude","Comprobar Gemini"]);
  h.api(async url=>{
    if(url==="/api/chat/config") return gpt;
    assert.equal(url,"/api/chat/usage");return {app:null,connections:[]};
  });
  await cards()[0].querySelector(".connection-check").click();
  assert.match(cards()[0].querySelector(".connection-checked").textContent,/^Comprobado a las .*: conectado\.$/);
  assert.equal(cards()[1].querySelector(".connection-checked"),null);
  assert.deepEqual(h.apiCalls.map(([url])=>url).sort(),["/api/chat/config","/api/chat/usage"]);
});

test("the Gemini card opens Antigravity's own quota panel and every card shows what DOBBY spent this week", async () => {
  const h=harness(), posts=[];
  h.run(`providerConfigs.Gemini={provider:"Gemini",available:true,auth_type:"google_ai_subscription",models:[{id:"gemini-3.8-flash",name:"Gemini 3.8 Flash"}]};
    usageState={app:{by_provider:{Gemini:{requests:3,total_tokens:21000,unknown:0},ChatGPT:{requests:1,total_tokens:0,unknown:1}}},connections:[]};
    state.diagnostics.providers=[{name:"ChatGPT"},{name:"Gemini"}];renderConnections()`);
  const cards=()=>h.nodes.get("connection-list").children;
  assert.match(cards()[1].querySelector(".connection-spent").textContent,/^Uso de DOBBY con Gemini · últimos 7 días: 3 respuestas · 21.000 tokens\.$/);
  assert.match(cards()[0].querySelector(".connection-spent").textContent,/1 respuesta · tokens sin dato/);
  assert.match(cards()[1].textContent,/Auto lo usa para Estudio y Escritura/);
  h.api(async (url,data)=>{posts.push([url,data]);return {opened:true};});
  const button=cards()[1].querySelectorAll("button").find(item=>item.textContent==="Ver cuota en Antigravity");
  await button.click();
  assert.equal(JSON.stringify(posts),JSON.stringify([["/api/gemini/usage",{}]]));
  assert.match(cards()[1].querySelector(".connection-checked").textContent,/escribe \/usage/);
});

test("DOBBY opens on a new chat with a greeting; choosing a project still opens its latest chat", async () => {
  const h=harness(), urls=[];
  h.api(async url=>{urls.push(url);
    if(url.startsWith("/api/notes")) return {items:[]};
    if(url.startsWith("/api/history")) return {items:[]};
    if(url.startsWith("/api/chat/conversations")) return {items:[]};
    if(url.startsWith("/api/chat/history")) return history("anterior");
    return {items:[]};
  });
  h.run('state={...state,projects:[{id:1,name:"DOBBY"}]};$("project").value="1"');
  await h.run("loadProject(false)");
  assert.equal(urls.some(url=>url.startsWith("/api/chat/history")),false);
  assert.equal(h.run("messages.length"),0);
  const welcome=h.nodes.get("conversation").querySelector(".chat-welcome");
  assert.equal(welcome.querySelector(".chat-welcome-title").textContent,"Hola, {{owner}}. ¿En qué trabajamos hoy?");
  assert.match(welcome.textContent,/Proyecto DOBBY/);
  await h.run("loadProject()");
  assert.equal(h.run("messages[0].content"),"Mensaje de anterior");
  assert.equal(h.nodes.get("conversation").querySelector(".chat-welcome"),null);
});

test("provider config metadata populates both connection cards and preserves a truthful missing-installation state", async () => {
  const h=harness(), gpt=h.read("chatConfig"), missing=claudeCatalog({available:false,installed:false,needs_login:true,models:[],message:"Claude Code no está instalado"});
  h.run('state.diagnostics.providers=[{name:"ChatGPT"},{name:"Claude"}]');
  h.api(async url=> {assert.equal(url,"/api/chat/config");return {...gpt,connections:[gpt,missing]};});
  await h.run("refreshChatConfig()");
  const cards=h.nodes.get("connection-list").children;
  assert.match(cards[0].textContent,/CHAT DISPONIBLE/);assert.match(cards[1].textContent,/FALTA INSTALAR/);
  assert.match(cards[1].textContent,/claude auth login/);assert.doesNotMatch(cards[1].textContent,/CHAT DISPONIBLE/);
  assert.equal(cards[1].querySelector("a").href,"https://code.claude.com/docs/en/setup");
  assert.equal(h.apiCalls.length,1);assert.equal(h.run("chatReady()"),true);
});

test("returning to Auto during Claude loading restores the existing ChatGPT model and effort choices", async () => {
  const h=harness(), pending=deferred(), gpt=h.read("chatConfig");
  h.nodes.get("model").value="gpt-6.1-sol";h.nodes.get("effort").value="max";
  h.api(url=>url.includes("provider=Claude")?pending.promise:Promise.resolve(gpt));
  h.nodes.get("provider").value="Claude";h.nodes.get("provider").dispatchEvent({type:"change"});
  h.nodes.get("provider").value="Automático";h.nodes.get("provider").dispatchEvent({type:"change"});
  await tick();
  assert.equal(h.nodes.get("model").value,"gpt-6.1-sol");assert.equal(h.nodes.get("effort").value,"max");
  pending.resolve(claudeCatalog());await tick();
  assert.equal(h.nodes.get("model").value,"gpt-6.1-sol");assert.equal(h.nodes.get("effort").value,"max");
  assert.equal(h.run("chatConfig.provider"),"ChatGPT");assert.equal(h.run("configLoading"),false);
});

function geminiByHand(h, task) {
  h.nodes.get("task").value = task;
  h.run('$("provider").value="Gemini";chatConfig={...chatConfig,provider:"Gemini",auth_type:"google_ai_subscription"}');
  h.api(async (url, data) => {
    if (url === "/api/chat/plan") return {decision:"ready"};
    if (url === "/api/chat" && data.provider === "Gemini") {
      const error = new Error("Llegaste al límite de Gemini en tu plan.");
      error.status = 429; error.code = "gemini_limit_reached";
      error.retry = {from:"Gemini", provider:"ChatGPT", model:"gpt-6.1-sol", model_name:"GPT-6.1 Sol", effort:"low", remaining_percent:80};
      throw error;
    }
    return successfulChatApi(url);
  });
}

test("when Gemini chosen by hand fails, DOBBY names the other AI and tries it only after yes", async () => {
  const h = harness(); geminiByHand(h, "Explícame la fotosíntesis");
  const sending = h.run("sendMessage()"); for (let i = 0; i < 6; i++) await tick();
  assert.equal(h.nodes.get("retry-dialog").open, true);
  assert.match(h.nodes.get("retry-question").textContent, /¿Lo intento con ChatGPT \(GPT-6\.1 Sol\)\? Le queda 80 %/);
  assert.equal(h.apiCalls.filter(([url]) => url === "/api/chat").length, 1);
  h.nodes.get("retry-confirm").click(); await sending;
  const sends = h.apiCalls.filter(([url]) => url === "/api/chat").map(([, data]) => data);
  assert.equal(sends.length, 2);
  assert.deepEqual([sends[1].provider, sends[1].model, sends[1].effort, sends[1].task], ["ChatGPT", "Automático", "Automático", "Explícame la fotosíntesis"]);
  assert.notEqual(sends[1].id, sends[0].id);
  assert.equal(h.nodes.get("provider").value, "Gemini");
  assert.equal(h.run("sendOverride"), null);
});

test("saying no to the retry sends nothing else and keeps the draft", async () => {
  const h = harness(); geminiByHand(h, "Explícame la fotosíntesis");
  const sending = h.run("sendMessage()"); for (let i = 0; i < 6; i++) await tick();
  h.nodes.get("retry-cancel").click(); await sending;
  assert.equal(h.apiCalls.filter(([url]) => url === "/api/chat").length, 1);
  assert.equal(h.nodes.get("task").value, "Explícame la fotosíntesis");
  assert.match(h.nodes.get("chat-status").textContent, /No se reintentó/);
});

function jobsState(extra = {}) {
  return {profile:{available:true, name:"{{owner}}", summary:"Estudiante", missing:["Horario de clases"], projects:[{id:"plc", title:"PLC"}]},
    running:false, progress:"", keys:{adzuna_app_id:true, adzuna_app_key:true, reed_key:false, linkedin_client_id:false, linkedin_client_secret:false},
    linkedin:{connected:false}, search_model:{provider:"ChatGPT", model:"gpt-6.1-sol", effort:"high"}, next_run:"2026-11-16T09:00+00:00",
    runs:[{id:"r1", started_at:"2026-11-09T09:00:00+00:00", found:3, new:2,
           sources:[{name:"Adzuna", ok:true, count:2, skipped:1}, {name:"Reed", ok:false, count:0, error:"Falta tu clave."}],
           report:{summary:"2 vacantes nuevas y 0 que ya conocías.", ai_summary:null, top:["v1"], new:["v1"]}}],
    vacancies:[{id:"v1", title:"Automation Technician", employer:"Hull Robotics", location:"Hull", url:"https://example.com/1",
                sources:["Adzuna", "Reed"], state:"nueva", score:60, fits:["En Hull."], gaps:["Pide 37.5 h por semana."],
                confirm:["Horas y turnos."], link_text:null, first_run:"r1", reported_in:"r1", notes:null}],
    counts:{nueva:1}, drafts:[], states:{}, ...extra};
}

test("Empleo shows why each vacancy fits, what it misses and what to confirm", async () => {
  const h = harness();
  h.api(async url => url.startsWith("/api/jobs/state") ? jobsState() : {items:[]});
  await h.run("refreshJobs()");
  const text = h.nodes.get("jobs-list").textContent;
  assert.match(text, /Por qué se parece a lo que buscas/);
  assert.match(text, /Qué no cumple/);
  assert.match(text, /Qué falta confirmar/);
  assert.match(text, /Automation Technician/);
  assert.match(h.nodes.get("jobs-sources").textContent, /Reed: Falta tu clave/);
  assert.match(h.nodes.get("jobs-keys-status").textContent, /Reed: sin configurar/);
  assert.match(h.nodes.get("jobs-keys-status").textContent, /Adzuna: guardadas/);
  assert.equal(h.nodes.get("jobs-last-search").open, false);
  assert.match(h.nodes.get("jobs-report").textContent, /2 vacantes nuevas/);
});

test("Empleo counts the deadline from today in London and says when it comes from the advert", async () => {
  const h = harness();
  const base = jobsState().vacancies[0];
  const vacancies = [["v1","2026-11-26",false],["v2","2026-11-27",true],["v3","2026-11-30",false],["v4","2026-12-20",false],["v5",null,false]]
    .map(([id,closing,closing_from_ad]) => ({...base, id, title:"Puesto " + id, closing, closing_from_ad}));
  h.api(async url => url.startsWith("/api/jobs/state") ? jobsState({vacancies, post_scheduler:{timezone:"Europe/London", local_now:"2026-11-26T23:30"}}) : {items:[]});
  await h.run("refreshJobs()");
  await h.nodes.get("jobs-filters").children.find(button => button.dataset.filter === "todas").click();
  const facts = [...h.nodes.get("jobs-list").children].map(card => card.querySelector(".job-facts")?.textContent || "");
  assert.ok(facts.includes("Cierra hoy (2026-11-26)"), facts.join(" | "));
  assert.ok(facts.includes("Cierra mañana (2026-11-27) · según el anuncio"), facts.join(" | "));
  assert.ok(facts.includes("Cierra en 4 días (2026-11-30)"));
  assert.ok(facts.includes("Cierra 2026-12-20"));
  assert.equal(h.run("jobClosingText({closing:'2026-11-25'})"), "Cerró el 2026-11-25");
  assert.equal(h.run("jobClosingText({closing:null})"), null);
});

test("Empleo says when the last search was cut short by closing DOBBY", async () => {
  const h = harness();
  const cut = {id:"r2", status:"interrumpida", started_at:"2026-11-09T09:00:00+00:00", found:null, new:null, sources:[], report:null};
  h.api(async url => url.startsWith("/api/jobs/state") ? jobsState({runs:[cut]}) : {items:[]});
  await h.run("refreshJobs()");
  assert.match(h.nodes.get("jobs-status").textContent, /se interrumpió al cerrar DOBBY/);
  assert.doesNotMatch(h.nodes.get("jobs-status").textContent, /null/);
});

test("a vacancy is marked as sent only with how it was sent", async () => {
  const h = harness();
  h.api(async url => url.startsWith("/api/jobs/state") ? jobsState() : {ok:true});
  await h.run("refreshJobs()");
  let asking = h.run('setJobState({id:"v1", notes:null}, "enviada")'); await tick();
  assert.equal(h.nodes.get("jobs-dialog").open, true);
  h.nodes.get("jobs-dialog-cancel").click();
  assert.equal(await asking, false);
  assert.equal(h.apiCalls.filter(([url]) => url === "/api/jobs/vacancy").length, 0);
  asking = h.run('setJobState({id:"v1", notes:null}, "enviada")'); await tick();
  h.nodes.get("jobs-dialog-input").value = "Enviada por Reed el 9 nov";
  h.nodes.get("jobs-dialog-confirm").click();
  assert.equal(await asking, true);
  const sent = h.apiCalls.find(([url]) => url === "/api/jobs/vacancy")[1];
  assert.deepEqual([sent.id, sent.state, sent.note], ["v1", "enviada", "Enviada por Reed el 9 nov"]);
});

function gameState(extra = {}) {
  return {balance:250, pounds:"2.50", cash_total:"0.00", earned:250, cvs:2,
    streak:{current:3, best:5, alive:true, at_risk:true},
    week:{start:"2026-11-23", end:"2026-11-29", status:"en_curso", count:1, goal:2, days_left:2, met:false, goal_rises_in:2, next_goal:3},
    weeks:[{start:"2026-11-09", status:"fallida", count:0, goal:1, streak:0}, {start:"2026-11-16", status:"protegida", count:0, goal:1, streak:0},
           {start:"2026-11-23", status:"en_curso", count:1, goal:2, streak:0}],
    shields:0, rewards:[{id:"r1", name:"Cena fuera", price:200}, {id:"r2", name:"Juego nuevo", price:2000}],
    rules:{cv_sent:100, prepared:20, follow_up:30, weekly_goal:50, streak_bonus:200, coins_per_pound:100, shield_price:300, goal_start:1, goal_step_weeks:4, goal_max:5},
    history:[{id:"e2", at:"2026-11-24T10:00:00+00:00", kind:"spend", reason:"cash", coins:-100, label:"Dinero para gastar · £1.00", undone:false},
             {id:"e1", at:"2026-11-23T10:00:00+00:00", kind:"earn", reason:"cv_sent", coins:100, label:"CV enviado · PLC · Hull Robotics", undone:false}], ...extra};
}

test("Racha y monedas shows the streak, this week's goal, the shop and what each thing costs", async () => {
  const h = harness();
  h.api(async url => url === "/api/game/state" ? gameState() : url.startsWith("/api/jobs/state") ? jobsState({game:gameState()}) : {items:[]});
  await h.run("refreshJobs()");
  const strip = h.nodes.get("jobs-game-strip");
  assert.equal(strip.hidden, false);
  assert.equal(strip.textContent, "🔥 3 semanas · Esta semana 1 de 2 · 🪙 250 (≈ £2.50)");
  assert.ok(strip.classList.contains("risk"));
  assert.equal(h.nodes.get("game-shop-balance").textContent, "🪙 250 monedas");
  await strip.click();
  assert.equal(h.nodes.get("game").hidden, false); assert.equal(h.nodes.get("jobs").hidden, true);
  assert.ok(h.nodes.get("jobs-tab-vacancies").contains(h.nodes.get("game-apply-form")));
  assert.ok(h.nodes.get("game").contains(h.nodes.get("game-shop-view")));
  assert.equal(h.nodes.get("game-shop-view").hidden, true);
  await h.nodes.get("game-shop-button").click();
  assert.equal(h.nodes.get("game-shop-view").hidden, false);
  assert.equal(h.nodes.get("game-progress-view").hidden, true);
  const summary = h.nodes.get("game-summary").textContent;
  assert.match(summary, /Te falta 1 CV · quedan 2 días · tu racha está en riesgo/);
  assert.match(summary, /La meta sube a 3 en 2 semanas si no fallas\./);
  assert.match(summary, /Mejor racha: 5 semanas/);
  const weeks = h.nodes.get("game-weeks").children;
  assert.deepEqual(weeks.map(cell => cell.className), ["game-week fallida", "game-week protegida", "game-week en_curso"]);
  assert.match(weeks[1].title, /Semana del 16 nov · protegida/);
  const shop = h.nodes.get("game-shop").children;
  assert.equal(shop.length, 3);
  const buttons = shop.map(row => row.children.find(child => child.tagName === "BUTTON"));
  assert.deepEqual(buttons.map(button => [button.textContent, button.disabled]), [["Comprar · 🪙 300", true], ["Canjear · 🪙 200", false], ["Canjear · 🪙 2,000", true]]);
  const history = h.nodes.get("game-history").children;
  assert.equal(history[0].children.at(-1).textContent, "Deshacer");
  assert.equal(history[1].children.some(child => child.textContent === "Deshacer"), false);  // Earned coins follow the vacancies.
});

test("the streak illustration follows actual progress, including a week completed today", () => {
  const h = harness();
  for (const [days, today, pose] of [[0,false,"espera"],[3,false,"cuida"],[1,true,"celebra"],[7,true,"semana"],[8,true,"celebra"],[14,true,"semana"]]) {
    const streak = {current:days, best:days, today, week:[]};
    assert.equal(h.run(`duoHero(${JSON.stringify(streak)}, "2026-12-10").dataset.pose`), pose);
  }
});

test("the Racha rail opens the shop without loading Empleo and keeps its balance after a late read", async () => {
  const h = harness(), pending = deferred();
  let reads = 0;
  h.api(async url => {
    if (url === "/api/game/state") return ++reads === 1 ? gameState() : pending.promise;
    if (url === "/api/game/redeem") return gameState({balance:50, pounds:"0.50"});
    throw new Error("Unexpected request " + url);
  });
  await h.document.querySelector('.nav[data-tab="game"]').click(); await tick();
  assert.equal(h.nodes.get("game-content").hidden, false);
  await h.run('goNotice({action:{place:"game"}})');
  assert.equal(h.nodes.get("game-shop-view").hidden, false);
  await h.nodes.get("game-shop").children[1].querySelector("button").click();
  pending.resolve(gameState()); await tick();
  assert.equal(h.nodes.get("game-shop-balance").textContent, "🪙 50 monedas");
  await h.nodes.get("game-progress-button").click();
  assert.match(h.nodes.get("game-summary").textContent, /🪙 50/);
  assert.equal(h.nodes.get("game-shop-view").hidden, true);
  assert.equal(h.apiCalls.some(([url]) => url.startsWith("/api/jobs/")), false);
});

test("canjear asks the server, never spends what is not there, and celebrates a CV sent", async () => {
  const h = harness();
  let game = gameState();
  h.api(async (url, data) => url.startsWith("/api/jobs/state") ? jobsState({game}) : url === "/api/game/redeem" ? (game = gameState({balance:50, pounds:"0.50"})) :
    url === "/api/jobs/vacancy" ? {ok:true, game:{balance:400, changes:[{reason:"cv_sent", coins:100}, {reason:"weekly_goal", coins:50}]}} : {items:[]});
  await h.run("refreshJobs()");
  const pounds = h.nodes.get("game-cash-pounds");
  pounds.value = "5"; pounds.listeners.input?.forEach(listener => listener());
  assert.equal(h.nodes.get("game-cash-price").textContent, "Cuesta 🪙 500 · te faltan 250");
  assert.equal(h.nodes.get("game-cash-save").disabled, true);
  pounds.value = "2"; pounds.listeners.input?.forEach(listener => listener());
  assert.equal(h.nodes.get("game-cash-save").disabled, false);
  await h.nodes.get("game-cash-form").onsubmit({preventDefault(){}});
  assert.equal(JSON.stringify(h.apiCalls.find(([url]) => url === "/api/game/redeem")[1]), JSON.stringify({pounds:"2"}));
  assert.match(h.nodes.get("toast").textContent, /Te ganaste £2\.00 para gastar.*se deshace en Movimientos/);
  assert.equal(h.nodes.get("game-shop-balance").textContent, "🪙 50 monedas");
  const asking = h.run('setJobState({id:"v1", notes:null}, "enviada")'); await tick();
  h.nodes.get("jobs-dialog-input").value = "Por correo"; h.nodes.get("jobs-dialog-confirm").click();
  await asking;
  assert.equal(h.nodes.get("toast").textContent, "+150 monedas · ¡Meta de la semana cumplida! · Tienes 🪙 400.");
});

test("a CV sent outside DOBBY needs the job, the company and how it was sent", async () => {
  const h = harness();
  h.api(async url => url.startsWith("/api/jobs/state") ? jobsState({game:gameState()}) : url === "/api/jobs/application" ? {id:"m1", ok:true, game:{balance:350, changes:[{reason:"cv_sent", coins:100}]}} : {items:[]});
  await h.run("refreshJobs()");
  const form = h.nodes.get("game-apply-form");
  h.nodes.get("game-apply-title").value = "Junior Developer"; h.nodes.get("game-apply-employer").value = "Remote Co";
  await form.onsubmit({preventDefault(){}});
  assert.equal(h.apiCalls.some(([url]) => url === "/api/jobs/application"), false);
  assert.match(h.nodes.get("toast").textContent, /cómo la enviaste/);
  h.nodes.get("game-apply-note").value = "LinkedIn Easy Apply";
  await form.onsubmit({preventDefault(){}});
  assert.equal(JSON.stringify(h.apiCalls.find(([url]) => url === "/api/jobs/application")[1]),
    JSON.stringify({title:"Junior Developer", employer:"Remote Co", url:"", note:"LinkedIn Easy Apply"}));
  assert.equal(h.nodes.get("game-apply-title").value, "");
  assert.equal(h.nodes.get("toast").textContent, "+100 monedas · Tienes 🪙 350.");
});

test("Empleo works without game data and Racha explains a failed read", async () => {
  const h = harness();
  h.api(async url => url.startsWith("/api/jobs/state") ? jobsState({game:null}) : {items:[]});
  await h.run("refreshJobs()");
  assert.equal(h.nodes.get("jobs-game-strip").hidden, true);
  await h.run("tab('game')");
  assert.equal(h.nodes.get("game-content").hidden, true);
  assert.match(h.nodes.get("game-status").textContent, /No se pudo actualizar tu racha/);
  assert.equal(h.nodes.get("jobs-list").children.length, 1);
});

test("saved keys leave the form empty and only say whether each one exists", async () => {
  const h = harness();
  h.api(async url => url.startsWith("/api/jobs/state") ? jobsState() : url === "/api/jobs/keys" ? jobsState({keys:{adzuna_app_id:true, adzuna_app_key:true, reed_key:true}}) : {items:[]});
  await h.run("refreshJobs()");
  h.nodes.get("key-reed_key").value = "SECRETO";
  await h.nodes.get("jobs-save-keys").onclick();
  const saved = h.apiCalls.find(([url]) => url === "/api/jobs/keys")[1];
  assert.deepEqual(JSON.parse(JSON.stringify(saved)), {reed_key:"SECRETO"});
  assert.equal(h.nodes.get("key-reed_key").value, "");
  assert.match(h.nodes.get("jobs-keys-status").textContent, /Reed: guardada/);
  assert.doesNotMatch(h.nodes.get("jobs-keys-status").textContent, /SECRETO/);
  assert.match(h.nodes.get("jobs-current-sources").textContent, /Reed: clave guardada/);
  assert.equal(h.nodes.get("jobs-config-notice").hidden, false);
  assert.equal(h.apiCalls.filter(([url]) => url === "/api/jobs/run").length, 0);
});


const linkedinDraft = () => ({id:"d1", kind:"linkedin_post", title:"Post · PLC", content:"English first\n\nEspañol después",
  provider:"Gemini", model:"gemini-test", created_at:"2026-11-09T10:00:00Z", project_id:"plc", published_at:null,
  images:[{id:"photo1", draft_id:"d1", name:"tractor.png", content_url:"/api/jobs/photos/photo1", size:100}]});

test("LinkedIn shows English before Spanish, a validated profile link and pending projects", async () => {
  const h = harness();
  h.api(async () => jobsState({linkedin:{connected:true, profile_url:"https://www.linkedin.com/in/carlos-prueba/"},
    profile:{available:true, name:"{{owner}}", projects:[{id:"plc", title:"PLC"}], posted_projects:[]}}));
  await h.run("refreshJobs()");
  assert.match(h.nodes.get("draft-linkedin-post").textContent, /EN \/ ES/);
  const link = h.nodes.get("linkedin-profile-link");
  assert.equal(link.hidden, false);
  assert.equal(link.href, "https://www.linkedin.com/in/carlos-prueba/");
  assert.equal(h.nodes.get("jobs-project").options[0].value, "plc");
  h.api(async () => jobsState({linkedin:{connected:true, profile_url:"javascript:alert(1)"}}));
  await h.run("refreshJobs()");
  assert.equal(link.hidden, true);
  assert.equal(link.href, "");
});

test("cancel publication shows exact local photos and sends nothing to LinkedIn", async () => {
  const h = harness();
  h.api(async () => jobsState());
  const pending = h.run(`publishDraft(${JSON.stringify(linkedinDraft())})`); await tick();
  assert.equal(h.nodes.get("jobs-dialog-images").hidden, false);
  const image = h.nodes.get("jobs-dialog-images").querySelector("img");
  assert.equal(image.src, "/api/jobs/photos/photo1");
  assert.equal(image.alt, "tractor.png");
  h.nodes.get("jobs-dialog-cancel").click(); await pending;
  assert.equal(h.apiCalls.length, 0);
});

test("confirm publication sends reviewed text and the original preview photo ids once", async () => {
  const h = harness();
  h.api(async url => url === "/api/linkedin/publish" ? {published:true} : jobsState());
  h.run(`globalThis.testDraft = ${JSON.stringify(linkedinDraft())}`);
  const pending = h.run("publishDraft(globalThis.testDraft)"); await tick();
  h.run('globalThis.testDraft.images.push({id:"unreviewed-photo"})');
  h.nodes.get("jobs-dialog-input").value = "My reviewed text";
  h.nodes.get("jobs-dialog-confirm").click(); await pending;
  const calls = h.apiCalls.filter(([url]) => url === "/api/linkedin/publish");
  assert.equal(calls.length, 1);
  assert.deepEqual(JSON.parse(JSON.stringify(calls[0][1])), {draft_id:"d1", text:"My reviewed text", confirmed:true, image_ids:["photo1"], account_revision:""});
});

test("adding photos only calls local photo upload, not a writer or publishing", async () => {
  const h = harness();
  h.api(async url => url === "/api/jobs/photos" ? {image:{id:"local1"}} : jobsState());
  await h.run(`addJobPhotos(${JSON.stringify({...linkedinDraft(), images:[]})}, [{name:"foto.png", size:3, arrayBuffer:async () => new Uint8Array([1,2,3]).buffer}])`);
  const calls = h.apiCalls.filter(([url]) => url !== "/api/jobs/state");
  assert.equal(calls.length, 1);
  assert.equal(calls[0][0], "/api/jobs/photos");
  assert.deepEqual(JSON.parse(JSON.stringify(calls[0][1])), {draft_id:"d1", name:"foto.png", data_base64:"AQID"});
});

test("a draft's box can be written in, saved, discarded, kept across refreshes, changed by the AI with a comment and undone", async () => {
  const h = harness();
  let answer; const asked = new Promise(resolve => { answer = resolve; });
  let draft = {...linkedinDraft(), last_change:null};
  h.api(async (url, data) => {
    if (url === "/api/jobs/draft/text") { draft = {...draft, content:data.text.trim(), last_change:{change:"manual", at:"2026-11-09T11:00:00Z"}}; return {id:"d1", content:draft.content, changed:true}; }
    if (url === "/api/jobs/draft/ask") { await asked; draft = {...draft, content:"Mi texto, más corto.", last_change:{change:"ia", provider:"Gemini", instruction:data.instruction, at:"2026-11-09T11:05:00Z", before:"Mi texto nuevo, con una línea más"}}; return {id:"d1", content:draft.content, changed:true, provider:"Gemini"}; }
    if (url === "/api/jobs/draft/undo") { draft = {...draft, content:"English first\n\nEspañol después", last_change:null}; return {id:"d1", content:draft.content}; }
    return url.startsWith("/api/jobs/state") ? jobsState({drafts:[draft]}) : {items:[]};
  });
  await h.run("tab('jobs')"); await tick(); await tick();
  const box = () => h.nodes.get("jobs-drafts").querySelector(".draft-edit"), buttons = () => h.nodes.get("jobs-drafts").querySelectorAll("button");
  const button = label => buttons().find(item => item.textContent === label);
  assert.equal(box().tagName, "TEXTAREA"); assert.equal(box().value, "English first\n\nEspañol después"); assert.equal(box().maxLength, 3000);
  assert.match(h.nodes.get("jobs-drafts").querySelector(".draft-count").textContent, /^30 \/ 3,000 caracteres$/);
  assert.equal(button("Guardar cambios").hidden, true);
  // Writing: «sin guardar», and a refresh of Empleo (during a search) keeps what is written.
  box().value = "Mi texto nuevo"; box().dispatchEvent({type:"input"});
  assert.equal(button("Guardar cambios").hidden, false); assert.match(h.nodes.get("jobs-drafts").querySelector(".draft-count").textContent, /sin guardar/);
  await h.run("refreshJobs()"); assert.equal(box().value, "Mi texto nuevo");
  button("Descartar").click(); assert.equal(box().value, "English first\n\nEspañol después"); assert.equal(button("Guardar cambios").hidden, true);
  box().value = "Mi texto nuevo"; box().dispatchEvent({type:"input"});
  await button("Guardar cambios").onclick(); await tick();
  assert.deepEqual(JSON.parse(JSON.stringify(h.apiCalls.find(([url]) => url === "/api/jobs/draft/text")[1])), {id:"d1", text:"Mi texto nuevo"});
  assert.equal(box().value, "Mi texto nuevo"); assert.match(h.nodes.get("jobs-drafts").textContent, /Último cambio: tú, a mano/);
  // A comment to the AI goes with the text as it is in the box (even unsaved).
  box().value = "Mi texto nuevo, con una línea más"; box().dispatchEvent({type:"input"});
  const ask = h.nodes.get("jobs-drafts").querySelector(".draft-ask-inline"), comment = ask.querySelector("textarea");
  assert.match(ask.textContent, /Pídele un cambio a la IA/);
  comment.value = "Hazlo más corto"; comment.dispatchEvent({type:"input"});
  const going = ask.querySelectorAll("button").find(item => item.textContent === "Hacer el cambio").onclick(); await tick();
  // 0.1.78: while it writes, a line with the seconds, and the button says so (also after Empleo refreshes).
  const workingLine = () => h.nodes.get("jobs-drafts").querySelector(".draft-working");
  assert.equal(workingLine().hidden, false); assert.match(workingLine().textContent, /⏳ Escribiendo tu cambio… \d+ s/);
  await h.run("refreshJobs()");
  assert.equal(workingLine().hidden, false); assert.ok(h.nodes.get("jobs-drafts").querySelectorAll("button").some(item => item.textContent === "Cambiando…" && item.disabled));
  answer(); await going; await tick();
  assert.deepEqual(JSON.parse(JSON.stringify(h.apiCalls.find(([url]) => url === "/api/jobs/draft/ask")[1])), {id:"d1", instruction:"Hazlo más corto", text:"Mi texto nuevo, con una línea más"});
  assert.equal(h.apiCalls.find(([url]) => url === "/api/jobs/draft/ask")[2]["X-Dobby-Task"].startsWith("tarea-"), true, "Dobby works while it writes");
  assert.equal(box().value, "Mi texto, más corto."); assert.match(h.nodes.get("jobs-drafts").textContent, /Último cambio: Gemini según «Hazlo más corto»/);
  assert.equal(workingLine().hidden, true);
  assert.match(h.nodes.get("toast").textContent, /✅ Listo: Gemini cambió tu post\. Lo nuevo está subrayado en el borrador\./);
  // A «Listo» that stays, and what changed marked word by word.
  const done = h.nodes.get("jobs-drafts").querySelector(".draft-done");
  assert.match(done.textContent, /✅ Listo: Gemini cambió tu post\./);
  const diff = h.nodes.get("jobs-drafts").querySelector(".draft-diff-box");
  assert.equal(diff.open, true);
  // «Mi texto nuevo, con una línea más» → «Mi texto, más corto.»: the rewritten stretch whole, old struck and new underlined.
  assert.deepEqual(diff.querySelectorAll("del").map(item => item.textContent), ["texto nuevo, con una línea más"]);
  assert.deepEqual(diff.querySelectorAll("ins").map(item => item.textContent), ["texto, más corto."]);
  assert.equal(diff.querySelector("summary").textContent, "Ver qué cambió · 1 parte");
  done.querySelectorAll("button").find(item => item.textContent === "Entendido").click();
  await h.run("refreshJobs()");
  assert.equal(h.nodes.get("jobs-drafts").querySelector(".draft-done"), null);
  assert.equal(h.nodes.get("jobs-drafts").querySelector(".draft-diff-box").open, false, "Seen: the changes stay one click away");
  // Undo, and Copy takes what is in the box.
  await buttons().find(item => item.textContent === "Deshacer").onclick(); await tick();
  assert.equal(box().value, "English first\n\nEspañol después");
  h.run("globalThis.copiedForTest=[];navigator.clipboard.writeText=async text=>{copiedForTest.push(text);}");
  box().value = "Para copiar"; box().dispatchEvent({type:"input"});
  await button("Copiar").onclick(); assert.equal(h.read("copiedForTest[0]"), "Para copiar");
});

test("«Mejorar el post» keeps the material, the photos and the change box together", async () => {
  const h = harness();
  let draft = {...linkedinDraft(), images:[{id:"i1", name:"Certificado.png", content_url:"/api/jobs/photos/i1", size:1}],
    material_items:[{id:"m1", name:"Presentacion Green Belt.pdf", has_text:true}, {id:"m2", name:"tablero.png", has_text:false}], material_count:2};
  h.api(async (url, data) => {
    if (url === "/api/jobs/materials/remove") { draft = {...draft, material_items:draft.material_items.filter(item => item.id !== data.material_id)}; return {ok:true}; }
    if (url === "/api/jobs/materials/upload") { draft = {...draft, material_items:[...draft.material_items, {id:"m3", name:data.name, has_text:true}]}; return {ok:true}; }
    if (url === "/api/jobs/draft/ask") return {id:"d1", content:"Con DMAIC y SIPOC.", changed:true, provider:"Gemini", material_read:["Presentacion Green Belt.pdf"], material_unreadable:["tablero.png"]};
    if (url.startsWith("/api/jobs/materials?")) return {draft_id:"d1", title:draft.title, content:draft.content, revision:"r", items:[], review:null, notice:""};
    return url.startsWith("/api/jobs/state") ? jobsState({drafts:[draft]}) : {items:[]};
  });
  await h.run("tab('jobs')"); await tick(); await tick();
  const panel = () => h.nodes.get("jobs-drafts").querySelector(".draft-workshop");
  assert.ok(panel(), "An editable post has «Mejorar el post»");
  const text = panel().textContent;
  assert.match(text, /✨ Mejorar el post/); assert.match(text, /Material de apoyo · 2/); assert.match(text, /📄 Presentacion Green Belt\.pdf/); assert.match(text, /🖼️ tablero\.png/);
  assert.match(text, /Fotos del post · 1 de 4/); assert.match(text, /Certificado\.png/); assert.match(text, /Pídele un cambio a la IA/);
  // 0.1.78: what the AI reads, said plainly; and the whole-new-post button, since there is material with text.
  assert.match(text, /La IA lee: el texto del cuadro · tu comentario · tu perfil · «Presentacion Green Belt\.pdf»\./);
  assert.doesNotMatch(text, /«tablero\.png»\./, "An image-only file is not read");
  const redo = panel().querySelectorAll("button").find(button => button.textContent === "Rehacer el post con todo el material");
  assert.equal(redo.disabled, false);
  const actions = h.nodes.get("jobs-drafts").querySelector(".jobs-actions").querySelectorAll("button").map(button => button.textContent);
  assert.equal(actions.some(label => /Material de apoyo|Añadir fotos/.test(label)), false, "No longer separate buttons at the bottom");
  // Remove and add material right there.
  await panel().querySelectorAll("button").find(button => button.getAttribute("aria-label") === "Quitar material tablero.png").onclick(); await tick();
  assert.doesNotMatch(panel().textContent, /tablero\.png/);
  const picker = panel().querySelectorAll("input").find(input => input.getAttribute("aria-label")?.startsWith("Material de apoyo"));
  picker.files = [{name:"Notas.txt", size:5, arrayBuffer:async () => new Uint8Array([1, 2, 3, 4, 5]).buffer}];
  await picker.onchange(); await tick();
  assert.equal(h.apiCalls.find(([url]) => url === "/api/jobs/materials/upload")[1].name, "Notas.txt");
  assert.match(panel().textContent, /Notas\.txt/);
  picker.files = [{name:"virus.exe", size:5}];
  await picker.onchange(); assert.match(h.nodes.get("toast").textContent, /Usa hasta 6 materiales/);
  // «Rehacer el post con todo el material» needs no comment; what is written goes as extra wishes.
  await panel().querySelectorAll("button").find(button => button.textContent === "Rehacer el post con todo el material").onclick(); await tick();
  assert.deepEqual(JSON.parse(JSON.stringify(h.apiCalls.filter(([url]) => url === "/api/jobs/draft/ask").pop()[1])), {id:"d1", instruction:"", fresh:true});
  // The change says what material it read and what it could not.
  const ask = panel().querySelector(".draft-ask-inline"); ask.querySelector("textarea").value = "Menciona los temas de la presentación";
  await ask.querySelectorAll("button").find(button => button.textContent === "Hacer el cambio").onclick(); await tick();
  assert.match(h.nodes.get("toast").textContent, /✅ Listo: Gemini cambió tu post\. Lo nuevo está subrayado en el borrador\. No pudo leer «tablero\.png» \(no tiene texto\)\./);
  assert.match(panel().parentElement ? h.nodes.get("jobs-drafts").querySelector(".draft-done").textContent : "", /Leyó tu material: Presentacion Green Belt\.pdf\..*No pudo leer «tablero\.png»/);
  // The full review is still one click away.
  await panel().querySelectorAll("button").find(button => button.textContent === "Revisar material e imágenes…").onclick(); await tick();
  assert.equal(h.nodes.get("post-materials-dialog").open, true);
});

test("rewriting with all the material waits for material; the image review joins what the AI reads", () => {
  const h = harness();
  const none = h.run(`draftWorkshop({...${JSON.stringify(linkedinDraft())}, material_items:[{id:"m", name:"foto.png", has_text:false}], material_reviewed:false})`);
  const button = none.querySelectorAll("button").find(item => item.textContent === "Rehacer el post con todo el material");
  assert.equal(button.disabled, true); assert.match(button.title, /Primero añade material con texto/);
  const reviewed = h.run(`draftWorkshop({...${JSON.stringify(linkedinDraft())}, material_items:[{id:"m", name:"foto.png", has_text:false}], material_reviewed:true})`);
  assert.equal(reviewed.querySelectorAll("button").find(item => item.textContent === "Rehacer el post con todo el material").disabled, false);
  assert.match(reviewed.querySelector(".draft-context").textContent, /tu perfil · lo que vio «Revisar material e imágenes»\./);
});

test("a scheduled or published draft shows its text without a box; publishing saves the box first", async () => {
  const h = harness();
  let draft = {...linkedinDraft()};
  const scheduled = {...linkedinDraft(), id:"d2", publish_state:"scheduled", schedule:{id:"s1", status:"scheduled", scheduled_at:"2026-11-10T09:00:00Z"}};
  h.api(async (url, data) => {
    if (url === "/api/jobs/draft/text") { draft = {...draft, content:data.text}; return {id:"d1", content:data.text, changed:true}; }
    return url.startsWith("/api/jobs/state") ? jobsState({drafts:[draft, scheduled], linkedin:{connected:true, name:"{{owner}}"}}) : {items:[]};
  });
  await h.run("tab('jobs')"); await tick(); await tick();
  const cards = h.nodes.get("jobs-drafts").querySelectorAll(".job-draft");
  assert.equal(cards[1].querySelector(".draft-edit"), null); assert.match(cards[1].textContent, /cancela la programación/);
  assert.equal(cards[1].querySelector(".draft-workshop"), null);
  cards[0].querySelector(".draft-edit").value = "Texto final"; cards[0].querySelector(".draft-edit").dispatchEvent({type:"input"});
  cards[0].querySelectorAll("button").find(item => item.textContent === "Publicar en LinkedIn").onclick(); for (let i = 0; i < 4; i++) await tick();
  assert.deepEqual(JSON.parse(JSON.stringify(h.apiCalls.find(([url]) => url === "/api/jobs/draft/text")[1])), {id:"d1", text:"Texto final"});
  assert.equal(h.nodes.get("jobs-dialog-input").value, "Texto final", "The publish dialog starts from the saved text");
});

test("a PDF becomes photos: one page goes straight in, several pages let you pick within the 4-photo room", async () => {
  const h = harness();
  h.api(async (url, data) => url === "/api/jobs/photos" ? {image:{id:"p-" + data.name}} : jobsState());
  // A fake PDF.js: the real one runs in the browser (checked by hand); here only the flow.
  h.run(`globalThis.dobbyPdfjs={getDocument:({data})=>({promise:Promise.resolve({numPages:data.length,getPage:async()=>({}),destroy(){}})})};
    pdfPageImage=async(doc,number,name)=>({name:name.replace(/\\.pdf$/,"")+(doc.numPages>1?"-pagina-"+number:"")+".png",size:3,arrayBuffer:async()=>new Uint8Array([1,2,3]).buffer});`);
  const pdf = pages => `{name:"Certificado.pdf",type:"application/pdf",size:${pages},arrayBuffer:async()=>new Uint8Array(${pages}).buffer}`;
  await h.run(`addJobPhotos(${JSON.stringify({...linkedinDraft(), images:[]})}, [${pdf(1)}])`);
  const uploads = () => h.apiCalls.filter(([url]) => url === "/api/jobs/photos").map(([, data]) => data.name);
  assert.deepEqual(uploads(), ["Certificado.png"]);
  // Three pages and room for 2 more (the draft already has 2 photos): the dialog lets you tick at most 2.
  const two = {...linkedinDraft(), images:[{id:"a", size:1}, {id:"b", size:1}]};
  const adding = h.run(`addJobPhotos(${JSON.stringify(two)}, [${pdf(3)}])`); for (let i = 0; i < 4; i++) await tick();
  assert.equal(h.nodes.get("pdf-pages-dialog").open, true);
  assert.match(h.nodes.get("pdf-pages-text").textContent, /Tiene 3 páginas\. Elige hasta 2 \(caben 2 fotos más en el post\)\./);
  const checks = h.nodes.get("pdf-pages-list").querySelectorAll("input");
  assert.deepEqual(checks.map(box => box.checked), [true, false, false]);
  checks[2].checked = true; checks[2].dispatchEvent({type:"change"});
  assert.equal(checks[1].disabled, true, "No room for a third page");
  assert.equal(h.nodes.get("pdf-pages-confirm").textContent, "Añadir 2 páginas como fotos");
  h.nodes.get("pdf-pages-form").onsubmit({preventDefault(){}}); await adding;
  assert.deepEqual(uploads().slice(1), ["Certificado-pagina-1.png", "Certificado-pagina-3.png"]);
  // Cancelling adds nothing; a full post does not even open the PDF.
  const cancelled = h.run(`addJobPhotos(${JSON.stringify(two)}, [${pdf(3)}])`); for (let i = 0; i < 4; i++) await tick();
  h.nodes.get("pdf-pages-cancel").onclick(); await cancelled;
  assert.equal(uploads().length, 3);
  const full = {...linkedinDraft(), images:[1, 2, 3, 4].map(n => ({id:"f" + n, size:1}))};
  await assert.rejects(h.run(`addJobPhotos(${JSON.stringify(full)}, [${pdf(1)}])`), /Ya no caben más fotos/);
});

test("invalid photo batches are rejected before any request", async () => {
  const h = harness(); h.api(async () => jobsState());
  for (const files of [[{name:"fake.svg",size:5}], [{name:"big.png",size:9*1024*1024}],
    Array.from({length:5}, () => ({name:"photo.png",size:1}))]) {
    await assert.rejects(h.run(`addJobPhotos(${JSON.stringify({...linkedinDraft(),images:[]})}, ${JSON.stringify(files)})`));
  }
  assert.equal(h.apiCalls.length, 0);
});

test("published project can be retired and restored without deleting its drafts", async () => {
  const h = harness(), retired = {available:true, name:"{{owner}}", projects:[], posted_projects:[{id:"plc",title:"PLC"}]};
  const draft = {...linkedinDraft(), published_at:"2026-11-09T11:00:00Z", project_archived:false};
  h.api(async url => url.startsWith("/api/jobs/state") ? jobsState({profile:retired, drafts:[draft]}) : {archived:true});
  await h.run("refreshJobs()");
  assert.equal(h.nodes.get("draft-linkedin-post").disabled, true);
  assert.equal(h.nodes.get("jobs-posted-box").hidden, false);
  // 0.1.79: a published post lives in «Publicados», not in Borradores.
  assert.equal(h.nodes.get("jobs-published-box").hidden, false); assert.equal(h.nodes.get("jobs-published-count").textContent, "1");
  assert.match(h.nodes.get("jobs-drafts").textContent, /No hay borradores pendientes\. Lo que ya salió está en Publicados\./);
  const done = h.nodes.get("jobs-published").querySelectorAll("button").find(button => button.textContent === "Quitar proyecto de pendientes");
  await done.onclick();
  const archive = h.apiCalls.find(([url]) => url === "/api/jobs/project/archive")[1];
  assert.deepEqual(JSON.parse(JSON.stringify(archive)), {project_id:"plc",archived:true});
  await h.nodes.get("jobs-posted-projects").querySelector("button").onclick();
  const restore = h.apiCalls.filter(([url]) => url === "/api/jobs/project/archive").at(-1)[1];
  assert.equal(restore.archived, false);
  assert.match(h.nodes.get("jobs-published").textContent, /English first/);
  assert.doesNotMatch(h.nodes.get("jobs-published").textContent, /Fotos o PDF|Publicar en LinkedIn/);
});

test("profile link is saved only after the user confirms and without opening LinkedIn", async () => {
  const h = harness(); h.api(async () => jobsState());
  await h.run("refreshJobs()");
  const pending = h.nodes.get("linkedin-profile-edit").onclick(); await tick();
  h.nodes.get("jobs-dialog-input").value = "https://www.linkedin.com/in/carlos-prueba/";
  h.nodes.get("jobs-dialog-confirm").click(); await pending;
  const saved = h.apiCalls.find(([url]) => url === "/api/linkedin/profile")[1];
  assert.equal(saved.url, "https://www.linkedin.com/in/carlos-prueba/");
});


test("current Reed setup replaces the old missing-key message while history stays dated and collapsed", async () => {
  const h = harness();
  const old = {id:"r-old", started_at:"2026-11-08T20:28:00Z", status:"done", found:0, new:0,
    sources:[{name:"Adzuna",ok:false,count:0,error:"Sin usar: su API cuesta £8 al mes."},
      {name:"Reed",ok:false,count:0,error:"Falta tu clave."}],
    report:{summary:"No apareció ninguna vacante esa vez.", ai_summary:"No pude usar la herramienta web en esa sesión."}};
  h.api(async () => jobsState({keys:{reed_key:true,linkedin_client_id:true,linkedin_client_secret:true}, runs:[old]}));
  await h.run("refreshJobs()");
  const current = h.nodes.get("jobs-current-sources").textContent;
  assert.match(current, /Reed: clave guardada/);
  assert.match(current, /Adzuna: opcional · sin usar/);
  assert.doesNotMatch(current, /Falta tu clave|£8|No pude|conectad|verificad/i);
  assert.equal(h.nodes.get("jobs-last-search").open, false);
  assert.equal(h.nodes.get("jobs-last-search").contains(h.nodes.get("jobs-sources")), true);
  assert.equal(h.nodes.get("jobs-last-search").contains(h.nodes.get("jobs-report")), true);
  assert.match(h.nodes.get("jobs-sources").textContent, /Falta tu clave/);
  assert.match(h.nodes.get("jobs-report").textContent, /No pude usar la herramienta web/);
  assert.match(h.nodes.get("jobs-last-search-label").textContent, /08-nov/);
  assert.match(h.nodes.get("jobs-config-notice").textContent, /última búsqueda no la usó/);
  assert.equal(h.nodes.get("jobs-config-notice").hidden, false);
});

test("unused optional Adzuna never appears as a missing requirement or a search failure", async () => {
  const h = harness();
  const run = {...jobsState().runs[0], sources:[{name:"Adzuna",ok:false,count:0,error:"Sin usar: su API cuesta £8 al mes."}, {name:"Reed",ok:true,count:3}]};
  h.api(async () => jobsState({keys:{reed_key:true}, runs:[run]}));
  await h.run("refreshJobs()");
  assert.match(h.nodes.get("jobs-keys-status").textContent, /Adzuna: sin usar \(opcional\)/);
  assert.doesNotMatch(h.nodes.get("jobs-keys-status").textContent, /Adzuna: falta/);
  assert.equal(h.nodes.get("jobs-last-search").classList.contains("has-errors"), false);
  assert.equal(h.nodes.get("jobs-config-notice").hidden, true);
});

test("a failed search does not claim it found no available jobs", async () => {
  const h = harness();
  const failed = {id:"bad", status:"failed", started_at:"2026-11-09T09:00Z", found:0,new:0,
    sources:[{name:"ChatGPT",ok:false,count:0,error:"La búsqueda web no está disponible."}],
    report:{summary:"No apareció ninguna vacante esta vez."}};
  h.api(async () => jobsState({runs:[failed],vacancies:[]}));
  await h.run("refreshJobs()");
  assert.match(h.nodes.get("jobs-status").textContent, /no se pudo completar/);
  assert.doesNotMatch(h.nodes.get("jobs-status").textContent, /0 encontradas|0 nuevas/);
  assert.match(h.nodes.get("jobs-report").textContent, /No se pudieron comprobar/);
  assert.doesNotMatch(h.nodes.get("jobs-report").textContent, /No apareció ninguna vacante/);
  assert.match(h.nodes.get("jobs-list").textContent, /no se pudo completar/);
  assert.match(h.nodes.get("jobs-last-search-label").textContent, /falló/);
  assert.equal(h.nodes.get("jobs-last-search").classList.contains("has-errors"), true);
});

test("real source failures remain visible in the historical summary and opened details survive refresh", async () => {
  const h = harness();
  const partial = {...jobsState().runs[0], status:"done", sources:[{name:"Reed",ok:false,count:0,error:"Código 401: comprueba tu clave."}, {name:"ChatGPT",ok:true,count:1}]};
  h.api(async () => jobsState({keys:{reed_key:true},runs:[partial]}));
  await h.run("refreshJobs()");
  assert.match(h.nodes.get("jobs-last-search-label").textContent, /con errores/);
  assert.match(h.nodes.get("jobs-sources").textContent, /401/);
  h.nodes.get("jobs-last-search").open = true;
  await h.run("refreshJobs()");
  assert.equal(h.nodes.get("jobs-last-search").open, true);
  assert.equal(h.apiCalls.filter(([url]) => url === "/api/jobs/run").length, 0);
});

test("an in-progress run shows progress while history refers to the last completed run", async () => {
  const h = harness();
  const prior = jobsState().runs[0];
  const current = {id:"running",status:"running",started_at:"2026-11-10T10:00Z",sources:[],report:null};
  h.api(async () => jobsState({running:true,progress:"Consultando Reed…",runs:[current,prior],keys:{reed_key:true}}));
  await h.run("refreshJobs()");
  assert.equal(h.nodes.get("jobs-run").disabled, true);
  assert.equal(h.nodes.get("jobs-status").textContent, "Consultando Reed…");
  assert.match(h.nodes.get("jobs-last-search-label").textContent, /09-nov/);
  assert.equal(h.nodes.get("jobs-config-notice").hidden, true);
});

test("without a previous search only current configuration is shown", async () => {
  const h = harness(); h.api(async () => jobsState({runs:[],keys:{reed_key:true},vacancies:[]}));
  await h.run("refreshJobs()");
  assert.equal(h.nodes.get("jobs-last-search").hidden, true);
  assert.equal(h.nodes.get("jobs-report").hidden, true);
  assert.match(h.nodes.get("jobs-current-sources").textContent, /Reed: clave guardada/);
  assert.match(h.nodes.get("jobs-status").textContent, /Todavía no hay búsquedas/);
  assert.equal(h.apiCalls.length, 1);
});


test("a failed run without per-source results preserves its only error explanation", async () => {
  const h = harness();
  const failed = {id:"failed-early",status:"failed",started_at:"2026-11-09T09:00Z",found:0,new:0,sources:[],
    report:{summary:"La búsqueda falló: sin conexión con el servicio.",ai_summary:null}};
  h.api(async () => jobsState({runs:[failed],vacancies:[]}));
  await h.run("refreshJobs()");
  assert.match(h.nodes.get("jobs-report").textContent, /No se pudieron comprobar vacantes/);
  assert.match(h.nodes.get("jobs-report").textContent, /La búsqueda falló: sin conexión con el servicio/);
  assert.equal(h.nodes.get("jobs-last-search").classList.contains("has-errors"), true);
});


function appVersion(extra = {}) {
  const build = {version:"0.1.0",backend_build:"b".repeat(64),ui_build:"a".repeat(64)};
  return {scope:"local",running:{...build},installed:{...build},server_current:true,checked_at:"2026-11-08T23:00Z",
    releases:[{version:"0.1.0",date:"2026-11-08",title:"Primera versión numerada",changes:["Versión visible."]}], ...extra};
}

test("DOBBY displays its number and current local version with release notes", async () => {
  const h = harness(); h.api(async () => appVersion());
  await h.run("openAppVersion()");
  assert.equal(h.nodes.get("app-version-number").textContent,"v0.1.0");
  assert.equal(h.nodes.get("app-version-state").textContent,"Al día");
  assert.equal(h.nodes.get("version-dialog").open,true);
  assert.match(h.nodes.get("version-status").textContent,/esta carpeta/);
  assert.match(h.nodes.get("version-releases").textContent,/Primera versión numerada/);
  assert.match(h.nodes.get("version-releases").textContent,/Versión visible/);
  assert.equal(h.apiCalls.length,1);
  assert.equal(h.apiCalls[0][0],"/api/version");
  assert.equal(h.timers.find(timer => timer.delay === 60000).cancelled,false);
});

test("changed Python with the same version number asks to reopen without altering the draft", async () => {
  const h = harness(), info = appVersion();
  info.installed.backend_build="c".repeat(64); info.server_current=false;
  h.api(async () => info);
  h.nodes.get("task").value="My unsent task";
  h.run('attachments=[{id:"saved-photo",name:"photo.png"}]; selected=new Set([10]); messages=[{role:"user",content:"Earlier"}]');
  await h.run("refreshAppVersion()");
  assert.equal(h.nodes.get("app-version-state").textContent,"Reabrir DOBBY");
  assert.match(h.nodes.get("version-action").textContent,/Reabrir ahora: DOBBY se cierra/);
  assert.equal(h.nodes.get("task").value,"My unsent task");
  assert.deepEqual(h.read("attachments.map(item=>item.id)"),["saved-photo"]);
  assert.deepEqual(h.read("[...selected]"),[10]);
  assert.equal(h.read("messages.length"),1);
});

test("an old interface with current Python asks for a page reload", async () => {
  const h = harness(), info=appVersion(); info.installed.ui_build="c".repeat(64);
  h.api(async () => info); await h.run("refreshAppVersion()");
  assert.equal(h.nodes.get("app-version-state").textContent,"Recargar página");
  assert.match(h.nodes.get("version-status").textContent,/interfaz/);
  assert.equal(h.nodes.get("app-version-number").textContent,"v0.1.0");
});

test("mixed HTML and JavaScript builds cannot be called up to date", async () => {
  const h = harness("c".repeat(64)); h.api(async () => appVersion());
  await h.run("refreshAppVersion()");
  assert.equal(h.nodes.get("app-version-state").textContent,"Recargar página");
});

test("the available release never replaces the number of the screen being used", async () => {
  const h=harness(), info=appVersion(); info.installed.version="0.1.1";
  h.api(async () => info); await h.run("refreshAppVersion()");
  assert.equal(h.nodes.get("app-version-number").textContent,"v0.1.0");
  assert.match(h.nodes.get("version-installed").textContent,/v0.1.1/);
  assert.match(h.nodes.get("version-running").textContent,/v0.1.0/);
  assert.equal(h.nodes.get("app-version-state").textContent,"Reabrir DOBBY");
});

test("a missing or malformed version API does not claim the app is current", async () => {
  const h = harness(); h.api(async () => appVersion()); await h.run("refreshAppVersion()");
  h.api(async () => {throw new Error("404");}); await h.run("refreshAppVersion()");
  assert.equal(h.nodes.get("app-version-state").textContent,"Sin comprobar");
  assert.equal(h.nodes.get("app-version-number").textContent,"v0.1.0");
  assert.match(h.nodes.get("version-checked").textContent,/no se pudo actualizar/);
  h.api(async () => ({scope:"local",server_current:true})); await h.run("refreshAppVersion()");
  assert.equal(h.nodes.get("app-version-state").textContent,"Sin comprobar");
});

test("version checking times out and a late response cannot overwrite a newer check", async () => {
  const h=harness(), pending=deferred(); h.api(() => pending.promise);
  const check=h.run("refreshAppVersion()"); await tick();
  h.timers.find(timer => timer.delay === 8000 && !timer.cancelled).fn(); await check;
  assert.equal(h.nodes.get("app-version-state").textContent,"Sin comprobar");
  const newer=appVersion(); newer.server_current=false;
  h.api(async () => newer); await h.run("refreshAppVersion()");
  pending.resolve(appVersion()); await tick();
  assert.equal(h.nodes.get("app-version-state").textContent,"Reabrir DOBBY");
});

test("simultaneous version checks share a request and pause polling in a hidden tab", async () => {
  const h=harness(), pending=deferred(); h.api(() => pending.promise);
  const a=h.run("refreshAppVersion()"), b=h.run("refreshAppVersion()");
  assert.equal(h.apiCalls.length,1);
  h.document.hidden=true; pending.resolve(appVersion()); await Promise.all([a,b]);
  assert.equal(h.timers.filter(timer => timer.delay === 60000 && !timer.cancelled).length,0);
  h.api(async () => appVersion()); h.document.hidden=false;
  h.document.dispatchEvent({type:"visibilitychange"}); await tick();
  assert.equal(h.apiCalls.filter(([url])=>url==="/api/version").length,2);
  assert.equal(h.apiCalls.filter(([url])=>url==="/api/jobs/state").length,1);
  assert.equal(h.timers.filter(timer => timer.delay === 60000 && !timer.cancelled).length,2);
});

test("automatic version checks use only the local endpoint and do not start a model", async () => {
  const h=harness(); h.api(async () => appVersion());
  h.document.dispatchEvent({type:"DOMContentLoaded"}); await tick();
  assert.equal(h.nodes.get("app-version-state").textContent,"Al día");
  const timer=h.run("versionTimer");
  await timer.fn();
  assert.equal(h.apiCalls.filter(([url])=>url==="/api/version").length,2);
  assert.ok(h.apiCalls.every(([url]) => ["/api/version","/api/jobs/state"].includes(url)));
});

test("release notes remain inert text", async () => {
  const h=harness(), info=appVersion();
  info.releases=[{version:"0.1.0",title:'<img src=x onerror="send()">',changes:['<script>send()</script>']}];
  h.api(async () => info); await h.run("refreshAppVersion()");
  assert.match(h.nodes.get("version-releases").textContent,/<img/);
  assert.equal(h.nodes.get("version-releases").querySelector("img"),null);
  assert.equal(h.nodes.get("version-releases").querySelector("script"),null);
});


test("drafts start as compact closed cards with a separate delete button", async () => {
  const h=harness(); h.api(async () => jobsState({drafts:[linkedinDraft()]})); await h.run("refreshJobs()");
  const card=h.nodes.get("jobs-drafts").querySelector(".job-draft");
  const toggle=card.querySelector(".job-draft-toggle"), remove=card.querySelector(".job-draft-delete"), body=card.querySelector(".job-draft-body");
  assert.equal(toggle.getAttribute("aria-expanded"),"false");
  assert.equal(body.hidden,true);
  assert.equal(toggle.contains(remove),false);
  assert.equal(remove.textContent,"×");
  toggle.click(); assert.equal(body.hidden,false); assert.equal(toggle.getAttribute("aria-expanded"),"true");
  toggle.click(); assert.equal(body.hidden,true);
});

test("the chosen open draft stays open after refresh and photo removal", async () => {
  const h=harness();
  const first=linkedinDraft(), second={...linkedinDraft(),id:"d2",title:"Other post"};
  let state=jobsState({drafts:[first,second]});
  h.api(async url => {
    if(url === "/api/jobs/photos/remove") { state=jobsState({drafts:[{...first,images:[]},second]}); return {ok:true}; }
    return state;
  });
  await h.run("refreshJobs()");
  h.nodes.get("jobs-drafts").querySelectorAll(".job-draft-toggle")[0].click();
  await h.run("refreshJobs()");
  let bodies=h.nodes.get("jobs-drafts").querySelectorAll(".job-draft-body");
  assert.deepEqual(bodies.map(body => body.hidden),[false,true]);
  await h.run(`removeJobPhoto(${JSON.stringify(first)}, ${JSON.stringify(first.images[0])})`);
  bodies=h.nodes.get("jobs-drafts").querySelectorAll(".job-draft-body");
  assert.deepEqual(bodies.map(body => body.hidden),[false,true]);
  assert.equal(bodies[0].querySelectorAll("img").length,0);
});

test("the x removes only its local draft without opening it or publishing", async () => {
  const h=harness(), draft=linkedinDraft(), other={...linkedinDraft(),id:"d2",title:"Keep me"};
  let deleted=false;
  h.api(async url => {
    if(url === "/api/jobs/draft/delete") { deleted=true; return {ok:true}; }
    return jobsState({drafts:deleted?[other]:[draft,other],deleted_drafts:deleted?[draft]:[]});
  });
  await h.run("refreshJobs()");
  const card=h.nodes.get("jobs-drafts").querySelector(".job-draft");
  await card.querySelector(".job-draft-delete").click();
  assert.equal(card.querySelector(".job-draft-body").hidden,true);
  assert.deepEqual(h.read("[...openDrafts]"),[]);
  assert.equal(h.nodes.get("jobs-drafts").querySelectorAll(".job-draft").length,1);
  assert.match(h.nodes.get("jobs-drafts").textContent,/Keep me/);
  assert.equal(h.nodes.get("jobs-deleted-box").hidden,false);
  assert.equal(h.nodes.get("jobs-deleted-box").open,false);
  const calls=h.apiCalls.filter(([url])=>!url.startsWith("/api/jobs/state"));
  assert.deepEqual(calls.map(([url])=>url),["/api/jobs/draft/delete"]);
  assert.deepEqual(JSON.parse(JSON.stringify(calls[0][1])),{id:"d1"});
});

test("published posts leave Borradores for «Publicados», newest first, with a link to LinkedIn", async () => {
  const h = harness();
  const pending = {...linkedinDraft(), id:"p1", title:"Post pendiente"};
  const old = {...linkedinDraft(), id:"o1", title:"Post viejo", published_at:"2026-11-20T10:00:00Z", publish_ref:"urn:li:share:7123"};
  const recent = {...linkedinDraft(), id:"r1", title:"Post reciente", published_at:"2026-12-01T10:00:00Z", publish_ref:"javascript:alert(1)"};
  h.api(async url => url.startsWith("/api/jobs/state") ? jobsState({drafts:[old, pending, recent]}) : {items:[]});
  await h.run("refreshJobs()");
  const titles = id => h.nodes.get(id).querySelectorAll(".job-draft-title").map(node => node.textContent);
  assert.deepEqual(titles("jobs-drafts"), ["Post pendiente"]);
  assert.deepEqual(titles("jobs-published"), ["Post reciente", "Post viejo"]);
  assert.equal(h.nodes.get("jobs-published-box").hidden, false); assert.equal(h.nodes.get("jobs-published-count").textContent, "2");
  assert.match(h.nodes.get("jobs-published").querySelector(".job-draft-meta").textContent, /Publicado: /);
  const links = h.nodes.get("jobs-published").querySelectorAll("a").map(link => link.href);
  assert.deepEqual(links, ["https://www.linkedin.com/feed/update/urn:li:share:7123/"], "Only a real LinkedIn reference becomes a link");
  // Nothing published: no «Publicados».
  const h2 = harness();
  h2.api(async url => url.startsWith("/api/jobs/state") ? jobsState({drafts:[pending]}) : {items:[]});
  await h2.run("refreshJobs()");
  assert.equal(h2.nodes.get("jobs-published-box").hidden, true);
});

test("restored published drafts remain closed and never gain a publish button", async () => {
  const h=harness(), draft={...linkedinDraft(),published_at:"2026-11-09T11:00Z"};
  let restored=false;
  h.api(async url => {
    if(url === "/api/jobs/draft/restore") {restored=true; return {ok:true};}
    return jobsState({linkedin:{connected:true},drafts:restored?[draft]:[],deleted_drafts:restored?[]:[draft]});
  });
  await h.run("refreshJobs()");
  await h.nodes.get("jobs-deleted-drafts").querySelector("button").click();
  assert.equal(h.nodes.get("jobs-drafts").querySelector(".job-draft"),null,"A restored published post goes back to Publicados");
  const card=h.nodes.get("jobs-published").querySelector(".job-draft");
  assert.equal(card.querySelector(".job-draft-body").hidden,true);
  assert.match(card.querySelector(".job-draft-toggle").textContent,/Publicado/);
  assert.ok(!card.querySelectorAll("button").some(button => button.textContent === "Publicar en LinkedIn"));
  assert.equal(h.nodes.get("jobs-deleted-box").hidden,true);
});

test("failed deletion leaves the draft and its open state intact", async () => {
  const h=harness(); h.api(async url => {if(url === "/api/jobs/draft/delete")throw new Error("No se pudo eliminar");return jobsState({drafts:[linkedinDraft()]});});
  await h.run("refreshJobs()");
  const card=h.nodes.get("jobs-drafts").querySelector(".job-draft");
  card.querySelector(".job-draft-toggle").click();
  await card.querySelector(".job-draft-delete").click();
  assert.equal(card.querySelector(".job-draft-body").hidden,false);
  assert.equal(card.querySelector(".job-draft-delete").disabled,false);
  assert.deepEqual(h.read("[...openDrafts]"),["d1"]);
  assert.match(h.nodes.get("toast").textContent,/No se pudo eliminar/);
});

test("a publishing draft cannot be removed from its card", async () => {
  const h=harness(); h.api(async () => jobsState({drafts:[{...linkedinDraft(),publish_state:"publishing"}]}));
  await h.run("refreshJobs()");
  const remove=h.nodes.get("jobs-drafts").querySelector(".job-draft-delete");
  assert.equal(remove.disabled,true); await remove.click();
  assert.equal(h.apiCalls.filter(([url])=>url === "/api/jobs/draft/delete").length,0);
});

test("a newly generated draft remains closed until the user chooses to open it", async () => {
  const h=harness(); h.api(async url => url === "/api/jobs/draft" ? {draft:linkedinDraft()} : jobsState({drafts:[linkedinDraft()]}));
  await h.run('makeDraft("linkedin_post",{project_id:"plc"},$("draft-linkedin-post"))');
  assert.equal(h.nodes.get("jobs-drafts-box").open,true);
  assert.equal(h.nodes.get("jobs-drafts").querySelector(".job-draft-body").hidden,true);
  assert.match(h.nodes.get("toast").textContent,/Púlsalo/);
});


test("a late old refresh cannot reinsert a draft after deletion succeeded", async () => {
  const h=harness(), draft=linkedinDraft(), old=deferred();
  h.api(async () => jobsState({drafts:[draft]})); await h.run("refreshJobs()");
  let deleted=false, oldRequested=false;
  h.api(url => {
    if(url === "/api/jobs/draft/delete") {deleted=true;return Promise.resolve({ok:true});}
    if(!oldRequested) {oldRequested=true;return old.promise;}
    return Promise.resolve(jobsState({drafts:deleted?[]:[draft],deleted_drafts:deleted?[draft]:[]}));
  });
  const polling=h.run("refreshJobs()");
  await h.run(`setDraftDeleted(${JSON.stringify(draft)},true)`);
  old.resolve(jobsState({drafts:[draft]})); await polling;
  assert.equal(h.nodes.get("jobs-drafts").querySelectorAll(".job-draft").length,0);
  assert.equal(h.nodes.get("jobs-deleted-box").hidden,false);
});


function postScheduleReply(request) {
  return {approval:"TEST-APPROVAL", plan:{owner:"urn:li:person:test",owner_name:"{{owner}} de prueba",timezone:"Europe/London",missed_policy:"hold",warnings:[],
    items:request.items.map((item,index)=>({...item,title:"Post " + item.draft_id,at:`2026-11-${10+index*3}T10:00:00+00:00`}))}};
}
function chooseSchedulePosts(h, indices) {
  const checkboxes=h.nodes.get("post-schedule-items").querySelectorAll("input");
  for(const index of indices) {checkboxes[index].checked=true;checkboxes[index].onchange();}
}

test("scheduling a post opens a review dialog and sends nothing before approval", async () => {
  const h=harness(); h.api(async()=>jobsState({drafts:[linkedinDraft()],linkedin:{connected:true}}));
  await h.run("refreshJobs()"); h.apiCalls.splice(0);
  h.run('openPostSchedule("d1")');
  assert.equal(h.nodes.get("post-schedule-dialog").open,true);
  assert.equal(h.nodes.get("post-schedule-confirm").disabled,true);
  assert.equal(h.nodes.get("post-schedule-interval-row").hidden,true);
  assert.match(h.nodes.get("post-schedule-items").querySelector("textarea").value,/English first/);
  assert.equal(h.nodes.get("post-schedule-items").querySelector("img").src,"/api/jobs/photos/photo1");
  assert.equal(h.apiCalls.length,0);
});

test("a queue follows the chosen order and shows every proposed time before confirmation", async () => {
  const h=harness(), other={...linkedinDraft(),id:"d2",title:"Second post"};
  h.api(async url=>jobsState({drafts:[linkedinDraft(),other],linkedin:{connected:true}})); await h.run("refreshJobs()");
  assert.equal(h.nodes.get("post-schedule-queue").hidden,false);
  h.run("openPostSchedule()"); chooseSchedulePosts(h,[1,0]);
  h.nodes.get("post-schedule-start").value="2026-11-10T10:00";
  h.api(async(url,payload)=>url === "/api/linkedin/schedule/preview" ? postScheduleReply(payload) : jobsState());
  await h.run("previewPostSchedule()");
  const payload=h.apiCalls.find(([url])=>url === "/api/linkedin/schedule/preview")[1];
  assert.deepEqual(JSON.parse(JSON.stringify(payload.items.map(item=>item.draft_id))),["d2","d1"]);
  assert.deepEqual([payload.interval,payload.unit,payload.start_local],[3,"days","2026-11-10T10:00"]);
  assert.match(h.nodes.get("post-schedule-account").textContent,/{{owner}} de prueba/);
  assert.match(h.nodes.get("post-schedule-dates").textContent,/10-nov/);
  assert.match(h.nodes.get("post-schedule-dates").textContent,/13-nov/);
  assert.equal(h.nodes.get("post-schedule-confirm").disabled,false);
  assert.equal(h.nodes.get("post-schedule-items").hidden,true);
  assert.equal(h.nodes.get("post-schedule-edit").hidden,false);
  h.nodes.get("post-schedule-edit").click();
  assert.equal(h.nodes.get("post-schedule-items").hidden,false);
  assert.equal(h.nodes.get("post-schedule-confirm").disabled,true);
  assert.deepEqual(h.read("[...scheduleSelected]"),["d2","d1"]);
  assert.equal(h.apiCalls.filter(([url])=>url === "/api/linkedin/schedule").length,0);
});

test("confirming a schedule submits only the reviewed plan and never publishes immediately", async () => {
  const h=harness(); h.api(async()=>jobsState({drafts:[linkedinDraft()],linkedin:{connected:true}})); await h.run("refreshJobs()");
  h.run('openPostSchedule("d1")'); h.nodes.get("post-schedule-start").value="2026-11-10T10:00";
  h.nodes.get("post-schedule-items").querySelector("textarea").value="Reviewed English\n\nEspañol revisado";
  h.api(async(url,payload)=>url === "/api/linkedin/schedule/preview" ? postScheduleReply(payload) : url === "/api/linkedin/schedule" ? {scheduled:1} : jobsState());
  await h.run("previewPostSchedule()"); await h.run("confirmPostSchedule()");
  const payload=h.apiCalls.find(([url])=>url === "/api/linkedin/schedule")[1];
  assert.equal(payload.confirmed,true); assert.equal(payload.approval,"TEST-APPROVAL");
  assert.equal(payload.plan.items[0].text,"Reviewed English\n\nEspañol revisado");
  assert.deepEqual(JSON.parse(JSON.stringify(payload.plan.items[0].image_ids)),["photo1"]);
  assert.equal(h.nodes.get("post-schedule-dialog").open,false);
  assert.equal(h.apiCalls.filter(([url])=>url === "/api/linkedin/publish").length,0);
});

test("editing the date without an input event still requires another schedule review", async () => {
  const h=harness(); h.api(async()=>jobsState({drafts:[linkedinDraft()],linkedin:{connected:true}})); await h.run("refreshJobs()");
  h.run('openPostSchedule("d1")'); h.nodes.get("post-schedule-start").value="2026-11-10T10:00";
  h.api(async(url,payload)=>postScheduleReply(payload)); await h.run("previewPostSchedule()");
  h.nodes.get("post-schedule-start").value="2026-11-11T10:00";
  await assert.rejects(h.run("confirmPostSchedule()"),/Revisa/);
  assert.equal(h.nodes.get("post-schedule-confirm").disabled,true);
  assert.equal(h.apiCalls.filter(([url])=>url === "/api/linkedin/schedule").length,0);
});

test("a late schedule preview cannot approve edited inputs", async () => {
  const h=harness(), reply=deferred(); h.api(async()=>jobsState({drafts:[linkedinDraft()],linkedin:{connected:true}})); await h.run("refreshJobs()");
  h.run('openPostSchedule("d1")'); h.nodes.get("post-schedule-start").value="2026-11-10T10:00";
  h.api(()=>reply.promise); const preview=h.run("previewPostSchedule()"); await tick();
  h.nodes.get("post-schedule-start").value="2026-11-12T10:00"; h.nodes.get("post-schedule-start").dispatchEvent({type:"input"});
  reply.resolve(postScheduleReply({items:[{draft_id:"d1",text:"Old",image_ids:[]}]})); await preview;
  assert.equal(h.nodes.get("post-schedule-confirm").disabled,true);
  assert.equal(h.nodes.get("post-schedule-review").hidden,true);
});

test("cancelling the schedule dialog leaves the message and posts unprogrammed", async () => {
  const h=harness(); h.api(async()=>jobsState({drafts:[linkedinDraft()],linkedin:{connected:true}})); await h.run("refreshJobs()");
  h.nodes.get("task").value="My unsent task"; h.apiCalls.splice(0);
  h.run('openPostSchedule("d1")'); h.nodes.get("post-schedule-close").click();
  assert.equal(h.nodes.get("post-schedule-dialog").open,false);
  assert.equal(h.nodes.get("task").value,"My unsent task");
  assert.equal(h.apiCalls.length,0);
});

test("a scheduled card shows its time and cancellation while locking send and photo edits", async () => {
  const h=harness(), scheduled={...linkedinDraft(),publish_state:"scheduled",schedule:{id:"s1",status:"scheduled",scheduled_at:"2026-11-10T10:00Z",owner_name:"{{owner}}"}};
  h.api(async url=>url === "/api/linkedin/schedule/cancel" ? {cancelled:true} : jobsState({drafts:[scheduled],linkedin:{connected:true}}));
  await h.run("refreshJobs()");
  const card=h.nodes.get("jobs-drafts").querySelector(".job-draft");
  assert.match(card.querySelector(".job-draft-toggle").textContent,/Programado:.*10-nov/);
  const buttons=card.querySelectorAll("button");
  assert.ok(!buttons.some(button=>["Publicar en LinkedIn","Añadir fotos","Programar"].includes(button.textContent)));
  await buttons.find(button=>button.textContent === "Cancelar programación").click();
  assert.equal(h.apiCalls.find(([url])=>url === "/api/linkedin/schedule/cancel")[1].id,"s1");
});

test("a missed schedule stays a reviewable draft that can be programmed again", async () => {
  const h=harness(), missed={...linkedinDraft(),schedule:{id:"s1",status:"missed",scheduled_at:"2026-11-10T10:00Z",error:"DOBBY estaba cerrado. Elige otro horario."}};
  h.api(async()=>jobsState({drafts:[missed],linkedin:{connected:true}})); await h.run("refreshJobs()");
  const card=h.nodes.get("jobs-drafts").querySelector(".job-draft");
  assert.match(card.textContent,/DOBBY estaba cerrado/);
  assert.match(card.querySelector(".job-draft-toggle").textContent,/Por revisar/);
  assert.ok(card.querySelectorAll("button").some(button=>button.textContent === "Programar"));
});

test("double confirmation shares one request and locks edits until programming finishes", async () => {
  const h=harness(), saving=deferred(); h.api(async()=>jobsState({drafts:[linkedinDraft()],linkedin:{connected:true}})); await h.run("refreshJobs()");
  h.run('openPostSchedule("d1")'); h.nodes.get("post-schedule-start").value="2026-11-10T10:00";
  h.api(async(url,payload)=>url === "/api/linkedin/schedule/preview" ? postScheduleReply(payload) : url === "/api/linkedin/schedule" ? saving.promise : jobsState());
  await h.run("previewPostSchedule()"); const first=h.run("confirmPostSchedule()"); await tick();
  await h.run("confirmPostSchedule()"); h.run("closePostSchedule()");
  assert.equal(h.nodes.get("post-schedule-dialog").open,true);
  assert.equal(h.nodes.get("post-schedule-start").disabled,true);
  assert.equal(h.nodes.get("post-schedule-items").querySelector("textarea").disabled,true);
  assert.equal(h.apiCalls.filter(([url])=>url === "/api/linkedin/schedule").length,1);
  saving.resolve({scheduled:1}); await first;
  assert.equal(h.nodes.get("post-schedule-start").disabled,false);
});


function monthlyState(extra={}) { return {enabled:true,month:"2026-11",notes:"",running:false,progress:"",review:null,answers:[],budget:"Una consulta breve por IA y mes",...extra}; }

test("professional context keeps unsaved edits on refresh and saves without consulting a model", async()=>{
  const h=harness();
  const state=jobsState({profile:{available:true,name:"{{owner}}",projects:[{id:"plc",title:"PLC"}],posted_projects:[{id:"old",title:"Older project"}]},project_contexts:{plc:{event_date:"2026-11-08",previous_id:"old",learning:"An earlier technique."}}});
  h.api(async url=>url === "/api/jobs/project/context" ? {ok:true} : state); await h.run("refreshJobs()");
  h.nodes.get("jobs-project").value="plc";h.nodes.get("jobs-project").dispatchEvent({type:"change"});
  assert.equal(h.nodes.get("post-event-date").value,"2026-11-08");
  assert.ok(h.nodes.get("post-previous-project").options.some(option=>option.value === "old"));
  h.nodes.get("post-learning").value="Confirmed learning transfer";h.nodes.get("post-learning").dispatchEvent({type:"input"});
  await h.run("refreshJobs()"); assert.equal(h.nodes.get("post-learning").value,"Confirmed learning transfer");
  await h.nodes.get("post-context-save").click();
  const payload=h.apiCalls.find(([url])=>url === "/api/jobs/project/context")[1];
  assert.deepEqual(JSON.parse(JSON.stringify(payload)),{project_id:"plc",event_date:"2026-11-08",previous_id:"old",learning:"Confirmed learning transfer"});
  assert.equal(h.apiCalls.filter(([url])=>url === "/api/jobs/draft").length,0);
});

test("a new professional project is registered from real newlines without an AI call",async()=>{
  const h=harness();h.api(async url=>url === "/api/jobs/project/add" ? {id:"new"} : jobsState({profile:{available:true,name:"{{owner}}",projects:[{id:"plc",title:"PLC"},{id:"new",title:"New project"}]}}));
  await h.run("refreshJobs()");const pending=h.nodes.get("post-project-add").click();await tick();
  h.nodes.get("jobs-dialog-input").value="New project\nWe built a team prototype.\nMy task was testing.";
  h.nodes.get("jobs-dialog-confirm").click();await pending;
  const payload=h.apiCalls.find(([url])=>url === "/api/jobs/project/add")[1];
  assert.equal(payload.title,"New project");
  assert.equal(payload.summary,"We built a team prototype.\nMy task was testing.");
  assert.equal(h.nodes.get("jobs-project").value,"new");
});

test("monthly notes are explicit shared context and saving them does not start the review",async()=>{
  const h=harness();h.api(async url=>url === "/api/jobs/monthly/settings" ? {ok:true} : jobsState({monthly:monthlyState()}));
  await h.run("refreshJobs()");h.nodes.get("monthly-notes").value="A public project milestone.";h.nodes.get("monthly-notes").dispatchEvent({type:"input"});
  await h.run("refreshJobs()");assert.equal(h.nodes.get("monthly-notes").value,"A public project milestone.");
  h.nodes.get("monthly-enabled").checked=false;await h.nodes.get("monthly-save").click();
  const payload=h.apiCalls.find(([url])=>url === "/api/jobs/monthly/settings")[1];
  assert.deepEqual(JSON.parse(JSON.stringify(payload)),{enabled:false,notes:"A public project milestone."});
  assert.equal(h.apiCalls.filter(([url])=>url === "/api/jobs/monthly/review").length,0);
});

test("saved monthly proposals render as inert text and do not ask the providers again",async()=>{
  const h=harness(), monthly=monthlyState({review:{month:"2026-11",status:"done",evidence:{scope:"Professional evidence only",projects:[{title:"Robot",event_date:null}],notes_shared_by_carlos:"A verified milestone."}},
    answers:[{provider:"Gemini",status:"ok",text:'<script>notExecuted()</script>',usage:{totalTokens:50}},{provider:"Claude",status:"error",text:"Not retried"},{provider:"ChatGPT",status:"ok",text:"A proposal."}]});
  h.api(async()=>jobsState({monthly}));await h.run("refreshJobs()");
  assert.equal(h.nodes.get("monthly-run").disabled,true);
  assert.match(h.nodes.get("monthly-answers").textContent,/50 tokens/);
  assert.equal(h.nodes.get("monthly-answers").querySelector("script"),null);
  assert.match(h.nodes.get("monthly-evidence").textContent,/Robot.*fecha por confirmar/);
  assert.equal(h.apiCalls.length,1);
});

test("the publish review includes photo advice without an additional model request",async()=>{
  const h=harness(), draft={...linkedinDraft(),editorial:{photo:{message:"A real prototype photo is useful."},timeline:[]}};
  h.api(async()=>jobsState());const pending=h.run(`publishDraft(${JSON.stringify(draft)})`);await tick();
  assert.equal(h.nodes.get("jobs-dialog-advice").hidden,false);
  assert.match(h.nodes.get("jobs-dialog-advice").textContent,/prototype photo/);
  assert.match(h.nodes.get("jobs-dialog-advice").textContent,/sin consultas IA/);
  h.nodes.get("jobs-dialog-cancel").click();await pending;
  assert.equal(h.apiCalls.length,0);
});

test("correcting an outdated event phrase rechecks locally before publishing the edited text",async()=>{
  const h=harness(), draft={...linkedinDraft(),editorial:{photo:{message:"Photo optional"},timeline:[{blocking:true,message:"The date does not match."}]}};
  h.api(async url=>url === "/api/linkedin/review" ? {photo:{message:"Photo optional"},timeline:[]} : url === "/api/linkedin/publish" ? {published:true} : jobsState());
  const pending=h.run(`publishDraft(${JSON.stringify(draft)})`);await tick();
  assert.equal(h.nodes.get("jobs-dialog-confirm").disabled,true);
  h.nodes.get("jobs-dialog-input").value="During the project we built a prototype.";h.nodes.get("jobs-dialog-input").dispatchEvent({type:"input"});
  await h.timers.find(timer=>timer.delay === 300 && !timer.cancelled).fn();
  assert.equal(h.nodes.get("jobs-dialog-confirm").disabled,false);
  h.nodes.get("jobs-dialog-confirm").click();await pending;
  assert.equal(h.apiCalls.find(([url])=>url === "/api/linkedin/publish")[1].text,"During the project we built a prototype.");
  assert.equal(h.apiCalls.filter(([url])=>url === "/api/jobs/draft").length,0);
});

test("a schedule whose event wording contradicts its future date cannot be confirmed",async()=>{
  const h=harness();h.api(async()=>jobsState({drafts:[linkedinDraft()],linkedin:{connected:true}}));await h.run("refreshJobs()");
  h.run('openPostSchedule("d1")');h.nodes.get("post-schedule-start").value="2026-12-10T10:00";
  h.api(async(url,payload)=>{const result=postScheduleReply(payload);result.plan.items[0].advice={photo:{message:"Consider a real photo."},timeline:[{blocking:true,message:"Remove last weekend for this date."}]};return result;});
  await h.run("previewPostSchedule()");assert.equal(h.nodes.get("post-schedule-confirm").disabled,true);
  assert.match(h.nodes.get("post-schedule-dates").textContent,/Remove last weekend/);
  assert.match(h.nodes.get("post-schedule-dates").textContent,/real photo/);
  await assert.rejects(h.run("confirmPostSchedule()"),/referencias temporales/);
  assert.equal(h.apiCalls.filter(([url])=>url === "/api/linkedin/schedule").length,0);
});

test("the monthly button requests only the local review job and shows its progress",async()=>{
  const h=harness();let running=false;
  h.api(async url=>{if(url === "/api/jobs/monthly/review"){running=true;return {started:true};}return jobsState({monthly:monthlyState({running,progress:running?"Consultando Gemini una vez":""})});});
  await h.run("refreshJobs()");await h.nodes.get("monthly-run").click();
  assert.equal(h.nodes.get("monthly-run").disabled,true);
  assert.match(h.nodes.get("monthly-status").textContent,/Gemini una vez/);
  assert.equal(h.apiCalls.filter(([url])=>url === "/api/jobs/monthly/review").length,1);
  assert.equal(h.apiCalls.filter(([url])=>url === "/api/chat" || url === "/api/jobs/draft").length,0);
});


test("contextual help removes introductory clutter but retains readable descriptions and real states", () => {
  const h=harness();
  assert.equal(h.nodes.get("contextual-help").hidden,true);
  for(const id of ["linkedin-help","editorial-help","monthly-help","monthly-budget","keys-help","connections-help","mode-description","provider-description","model-description","effort-description","cleanup-help","post-photos-help"]) assert.equal(h.nodes.get(id).hidden,true,id);
  for(const trigger of h.document.querySelectorAll("[data-help]")) {
    for(const id of trigger.dataset.help.split(/\s+/)) assert.ok(h.nodes.get(id),"Missing help source: "+id);
  }
  assert.equal(h.nodes.get("jobs-config-notice").getAttribute("data-help"),null);
  assert.equal(h.nodes.get("monthly-status").hidden,false);
  assert.equal(h.nodes.get("post-schedule-warnings").getAttribute("data-help"),null);
  assert.ok(h.document.querySelector(".help-page").textContent.includes("Cómo funciona DOBBY"));
});

test("help ignores hover and focus, opens on a name click and remains readable", () => {
  const h=harness(),anchor=h.nodes.get("linkedin-help-trigger").querySelector(".help-dot"),tip=h.nodes.get("contextual-help");
  h.run("tab('jobs')");
  for(const type of ["pointerover","focusin"])h.document.dispatchEvent({type,target:anchor,pointerType:"mouse"});
  assert.equal(tip.hidden,true);
  h.document.dispatchEvent({type:"click",target:anchor});
  assert.equal(tip.hidden,false);assert.match(tip.textContent,/inglés primero/);
  h.document.dispatchEvent({type:"pointerout",target:anchor,relatedTarget:h.document.body});
  assert.equal(tip.hidden,false);
  h.document.dispatchEvent({type:"pointerdown",target:tip});
  assert.equal(h.nodes.get("utility-panel").hidden,false);
  h.document.dispatchEvent({type:"click",target:anchor});assert.equal(tip.hidden,true);
  assert.equal(h.apiCalls.length,0);
});

test("keyboard help dismisses with Escape before the panel or modal closes", () => {
  const h=harness(),tip=h.nodes.get("contextual-help"),modal=h.nodes.get("configuration-dialog");
  modal.showModal();const label=modal.querySelector('label[for="mode"]');
  h.document.dispatchEvent({type:"keydown",key:"Enter",target:label,preventDefault(){}});
  assert.equal(tip.hidden,false);assert.ok(tip.parentElement===modal);
  let prevented=false;h.document.dispatchEvent({type:"keydown",key:"Escape",preventDefault(){prevented=true;}});
  assert.equal(prevented,true);assert.equal(tip.hidden,true);assert.equal(modal.open,true);
  h.document.dispatchEvent({type:"focusin",target:h.nodes.get("mode")});assert.equal(tip.hidden,true);
  h.document.dispatchEvent({type:"click",target:h.nodes.get("mode")});assert.equal(tip.hidden,true);
});

test("touch clicks preserve summary actions and outside taps or scrolling dismiss help", () => {
  const h=harness(),summary=h.nodes.get("linkedin-help-trigger"),anchor=summary.querySelector(".help-dot"),tip=h.nodes.get("contextual-help");
  h.nodes.get("task").value="Borrador conservado";
  // Tapping the section title only opens or closes it: no explanation pops up.
  let prevented=false;h.document.dispatchEvent({type:"click",target:summary,preventDefault(){prevented=true;}});
  assert.equal(tip.hidden,true);assert.equal(prevented,false);
  h.document.dispatchEvent({type:"pointerdown",target:anchor,pointerType:"touch"});assert.equal(tip.hidden,true);
  // The ? shows it and does not toggle the section.
  h.document.dispatchEvent({type:"click",target:anchor,preventDefault(){prevented=true;}});
  assert.equal(tip.hidden,false);assert.equal(prevented,true);
  h.document.dispatchEvent({type:"pointerdown",target:h.nodes.get("task"),pointerType:"touch"});
  assert.equal(tip.hidden,true);assert.equal(h.nodes.get("task").value,"Borrador conservado");
  h.document.dispatchEvent({type:"click",target:anchor});
  h.document.dispatchEvent({type:"scroll",target:h.nodes.get("utility-panel")});
  assert.equal(tip.hidden,true);assert.equal(h.apiCalls.length,0);
});

test("help positions above a low anchor and stays inside a narrow viewport", () => {
  const h=harness(),anchor=h.nodes.get("linkedin-help-trigger").querySelector(".help-dot"),tip=h.nodes.get("contextual-help");
  anchor.getBoundingClientRect=()=>({left:300,top:610,bottom:630});tip.getBoundingClientRect=()=>({width:280,height:110});
  h.run("globalThis.innerWidth=320;globalThis.innerHeight=640");h.document.dispatchEvent({type:"click",target:anchor});
  assert.ok(parseFloat(tip.style.left)>=12);assert.ok(parseFloat(tip.style.left)+280<=308);assert.ok(parseFloat(tip.style.top)+110<610);
});

test("configuration explanations require a name click and connection errors remain visible", () => {
  const h=harness();h.run("renderConfiguration()");
  assert.equal(h.nodes.get("configuration-description").hidden,true);
  const label=h.nodes.get("configuration-dialog").querySelector('label[for="destination-model"]');
  h.document.dispatchEvent({type:"click",target:label,preventDefault(){}});
  assert.match(h.nodes.get("contextual-help").textContent,/tus conexiones/);
  h.run("chatConfig.available=false;chatConfig.message='Sesión no disponible';renderConfiguration()");
  assert.equal(h.nodes.get("configuration-description").hidden,true);
  assert.equal(h.nodes.get("configuration-notice").hidden,false);assert.match(h.nodes.get("configuration-notice").textContent,/Sesión no disponible/);
});

test("help stays in the active modal tree and returns to the page for nonmodal help", () => {
  const h=harness(),tip=h.nodes.get("contextual-help"),modal=h.nodes.get("configuration-dialog");
  modal.showModal();h.document.dispatchEvent({type:"click",target:modal.querySelector('label[for="mode"]'),preventDefault(){}});
  assert.ok(tip.parentElement===modal);assert.equal(tip.hidden,false);
  modal.close();h.document.dispatchEvent({type:"close",target:modal});assert.equal(tip.hidden,true);
  h.document.dispatchEvent({type:"click",target:h.nodes.get("linkedin-help-trigger").querySelector(".help-dot"),preventDefault(){}});
  assert.ok(tip.parentElement===h.document.body);assert.equal(h.document.querySelectorAll("#contextual-help").length,1);
});

const missedDraft = (id="d1",extra={}) => ({...linkedinDraft(),id,title:"Post pendiente "+id,
  schedule:{id:"schedule-"+id,status:"missed",scheduled_at:"2026-11-08T10:00:00Z",owner_name:"Cuenta anterior",error:"Se perdió el horario."},...extra});

test("startup in Mesa shows each pending post without waiting for model connections or publishing", async () => {
  const h=harness();h.api(async url=>url==="/api/version"?appVersion():jobsState({drafts:[missedDraft(),missedDraft("d2")],linkedin:{connected:true,name:"{{owner}} actual"}}));
  h.document.dispatchEvent({type:"DOMContentLoaded"});await tick();
  assert.equal(h.nodes.get("post-alerts-dialog").open,true);
  assert.equal(h.nodes.get("post-alerts-list").children.length,2);
  assert.equal(h.nodes.get("utility-panel").hidden,true);
  assert.match(h.nodes.get("post-alerts-list").textContent,/Cuenta anterior/);
  assert.match(h.nodes.get("post-alerts-list").textContent,/{{owner}} actual/);
  assert.ok(h.apiCalls.every(([url])=>["/api/version","/api/jobs/state"].includes(url)));
});

test("post alerts stay dismissed during polling but remain accessible and new schedules alert again", async () => {
  const h=harness();let draft=missedDraft();
  h.api(async()=>jobsState({drafts:[draft],linkedin:{connected:true,name:"{{owner}}"}}));
  await h.run("refreshJobs()");h.nodes.get("post-alerts-later").click();await h.run("refreshJobs()");
  assert.equal(h.nodes.get("post-alerts-dialog").open,false);
  assert.equal(h.nodes.get("post-alerts-open").hidden,false);
  h.nodes.get("post-alerts-open").click();assert.equal(h.nodes.get("post-alerts-dialog").open,true);
  h.nodes.get("post-alerts-later").click();
  draft={...draft,schedule:{...draft.schedule,id:"a-new-reviewed-schedule"}};
  await h.run("refreshJobs()");assert.equal(h.nodes.get("post-alerts-dialog").open,true);
});

test("post alerts wait for another review dialog and do not mark unseen posts before display", async () => {
  const h=harness();h.nodes.get("configuration-dialog").showModal();
  h.api(async()=>jobsState({drafts:[missedDraft()],linkedin:{connected:true}}));await h.run("refreshJobs()");
  assert.equal(h.nodes.get("post-alerts-dialog").open,false);
  assert.equal(h.run("postAlertSeen.size"),0);
  h.nodes.get("configuration-dialog").close();h.document.dispatchEvent({type:"close",target:h.nodes.get("configuration-dialog")});
  h.timers.at(-1).fn();assert.equal(h.nodes.get("post-alerts-dialog").open,true);
});

test("publish now from an alert still requires final review and cancellation sends nothing", async () => {
  const h=harness();h.api(async()=>jobsState({drafts:[missedDraft()],linkedin:{connected:true,name:"{{owner}} actual"}}));
  await h.run("refreshJobs()");
  const button=h.nodes.get("post-alerts-list").querySelector('button[data-post-action="publish"]');
  const pending=button.onclick();await tick();
  assert.equal(h.nodes.get("post-alerts-dialog").open,false);
  assert.equal(h.nodes.get("jobs-dialog").open,true);
  assert.match(h.nodes.get("jobs-dialog-text").textContent,/{{owner}} actual/);
  h.nodes.get("jobs-dialog-cancel").click();await pending;
  assert.equal(h.apiCalls.filter(([url])=>url==="/api/linkedin/publish").length,0);
});

test("changing a pending post date selects only that draft and needs a new reviewed schedule", async () => {
  const h=harness();h.api(async()=>jobsState({drafts:[missedDraft(),missedDraft("d2")],linkedin:{connected:true}}));
  await h.run("refreshJobs()");
  await h.nodes.get("post-alerts-list").querySelectorAll('button[data-post-action="schedule"]')[1].onclick();
  assert.equal(h.nodes.get("post-alerts-dialog").open,false);
  assert.equal(h.nodes.get("post-schedule-dialog").open,true);
  assert.deepEqual(h.read("[...scheduleSelected]"),["d2"]);
  assert.equal(h.nodes.get("post-schedule-confirm").disabled,true);
  assert.equal(h.apiCalls.filter(([url])=>url==="/api/linkedin/schedule").length,0);
});

test("a pending post changed in another window cannot be sent from the stale alert", async () => {
  const h=harness();let current=missedDraft();
  h.api(async()=>jobsState({drafts:[current],linkedin:{connected:true}}));await h.run("refreshJobs()");
  const button=h.nodes.get("post-alerts-list").querySelector('button[data-post-action="publish"]');
  current={...current,published_at:"2026-11-09T12:00:00Z"};
  await button.onclick();
  assert.equal(h.nodes.get("jobs-dialog").open,false);
  assert.equal(h.nodes.get("post-alerts-open").hidden,true);
  assert.equal(h.apiCalls.filter(([url])=>url==="/api/linkedin/publish").length,0);
});

test("an uncertain publication is shown for checking without enabling another send or schedule", async () => {
  const h=harness(), draft=missedDraft("d1",{publish_state:"uncertain",schedule:{id:"s1",status:"needs_review",scheduled_at:"2026-11-08T10:00:00Z"}});
  h.api(async()=>jobsState({drafts:[draft],linkedin:{connected:true,profile_url:"https://www.linkedin.com/in/carlos/"}}));await h.run("refreshJobs()");
  const list=h.nodes.get("post-alerts-list");
  assert.ok(list.querySelectorAll("button").every(button=>button.disabled));
  assert.match(list.textContent,/pudo haberse completado/);
  assert.ok(list.querySelector("a"));
});

test("calendar reminder download uses a local read and never publishes or contacts a model", async () => {
  const h=harness();h.run("globalThis.URL={createObjectURL:()=> 'blob:fixture',revokeObjectURL:()=>{}}");
  h.api(async()=>({filename:"dobby-recordatorio.ics",calendar:"BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n"}));
  await h.run('downloadPostReminder("schedule d1")');
  assert.equal(h.apiCalls.length,1);
  assert.equal(h.apiCalls[0][0],"/api/linkedin/schedule/calendar?id=schedule%20d1");
  assert.match(h.nodes.get("toast").textContent,/calendario de tu celular/);
});

test("manual publish binds the account shown before another window changes the connection", async () => {
  const h=harness();h.api(async()=>jobsState({drafts:[linkedinDraft()],linkedin:{connected:true,name:"Account A",account_revision:"owner-a"}}));
  await h.run("refreshJobs()");
  h.api(async(url)=>url==="/api/linkedin/review"?{timeline:[]}:jobsState());
  const pending=h.run("publishDraft(jobs.drafts[0])");
  h.run('jobs.linkedin={connected:true,name:"Account B",account_revision:"owner-b"}');
  h.nodes.get("jobs-dialog-confirm").click();await pending;
  const request=h.apiCalls.find(([url])=>url==="/api/linkedin/publish")[1];
  assert.equal(request.account_revision,"owner-a");
});

test("panel drag clamps its width, tracks one pointer and preserves the chat draft", () => {
  const h=harness(), handle=h.nodes.get("panel-resizer");h.run("tab('help')");
  h.nodes.get("task").value="Borrador sin enviar";h.run("selected=new Set([7])");
  h.document.dispatchEvent({type:"pointerdown",target:handle,button:0,pointerId:1});
  handle.dispatchEvent({type:"pointerdown",button:0,pointerId:1,clientX:470,preventDefault(){}});
  handle.dispatchEvent({type:"pointerdown",button:0,pointerId:2,clientX:470,preventDefault(){throw Error('Second pointer')}});
  handle.dispatchEvent({type:"pointermove",pointerId:2,clientX:900});
  assert.equal(handle.getAttribute("aria-valuenow"),"400");
  handle.dispatchEvent({type:"pointermove",pointerId:1,clientX:9000});
  assert.equal(handle.getAttribute("aria-valuenow"),handle.getAttribute("aria-valuemax"));
  handle.dispatchEvent({type:"pointermove",pointerId:1,clientX:-9000});
  assert.equal(handle.getAttribute("aria-valuenow"),"340");
  handle.dispatchEvent({type:"pointerup",pointerId:1});
  assert.equal(h.nodes.get("utility-panel").hidden,false);assert.equal(handle.capturedPointer,null);
  assert.equal(h.nodes.get("task").value,"Borrador sin enviar");assert.deepEqual(h.read("[...selected]"),[7]);
  assert.equal(JSON.parse(h.storage.get("dobby.panel-widths.v1")).help,340);
  assert.equal(h.apiCalls.length,0);
});

test("cancelled panel drags release capture and restore the previous size", () => {
  for(const action of ["cancel","escape","blur","lost","close"]) {
    const h=harness(),handle=h.nodes.get("panel-resizer");h.run("tab('help')");
    handle.dispatchEvent({type:"pointerdown",button:0,pointerId:4,clientX:470,preventDefault(){}});
    handle.dispatchEvent({type:"pointermove",pointerId:4,clientX:750});
    if(action==="cancel") handle.dispatchEvent({type:"pointercancel",pointerId:4});
    if(action==="escape") h.document.dispatchEvent({type:"keydown",key:"Escape",preventDefault(){}});
    if(action==="blur") h.dispatchWindow({type:"blur"});
    if(action==="lost") handle.dispatchEvent({type:"lostpointercapture",pointerId:4});
    if(action==="close") h.run("tab('desk')");
    assert.equal(h.run("panelDrag"),null,action);assert.equal(h.document.body.classList.contains("panel-resizing"),false,action);
    assert.equal(handle.getAttribute("aria-valuenow"),"400",action);
    assert.equal(h.nodes.get("utility-panel").hidden,action==="close",action);
    assert.equal(h.storage.has("dobby.panel-widths.v1"),false,action);
  }
});

test("panel keyboard controls save separate sizes and reset without API calls", () => {
  const h=harness(),handle=h.nodes.get("panel-resizer");h.run("tab('help')");
  for(const event of [{key:"ArrowRight"},{key:"ArrowRight",shiftKey:true}])handle.dispatchEvent({type:"keydown",...event,preventDefault(){}});
  assert.equal(handle.getAttribute("aria-valuenow"),"500");
  h.run("tab('desk');tab('help')");assert.equal(handle.getAttribute("aria-valuenow"),"500");
  handle.dispatchEvent({type:"keydown",key:"Home",preventDefault(){}});assert.equal(handle.getAttribute("aria-valuenow"),"340");
  handle.dispatchEvent({type:"keydown",key:"End",preventDefault(){}});assert.equal(handle.getAttribute("aria-valuenow"),handle.getAttribute("aria-valuemax"));
  handle.dispatchEvent({type:"dblclick"});assert.equal(handle.getAttribute("aria-valuenow"),"400");
  assert.deepEqual(JSON.parse(h.storage.get("dobby.panel-widths.v1")),{});
  assert.equal(h.apiCalls.length,0);
});

test("a preferred panel width survives narrow windows and docking uses the same real width", () => {
  const h=harness("a".repeat(64),JSON.stringify({help:1200})), handle=h.nodes.get("panel-resizer");
  h.run("globalThis.innerWidth=1920;tab('help')");
  assert.equal(h.document.body.style.getPropertyValue("--panel"),"1200px");assert.equal(h.document.body.classList.contains("panel-docked"),true);
  h.run("globalThis.innerWidth=700");h.dispatchWindow({type:"resize"});
  assert.equal(handle.getAttribute("aria-valuenow"),"618");assert.equal(h.document.body.classList.contains("panel-docked"),false);
  assert.equal(h.run("panelWidths.help"),1200);
  h.run("globalThis.innerWidth=1920");h.dispatchWindow({type:"resize"});assert.equal(handle.getAttribute("aria-valuenow"),"1200");
  h.run("setPanelWidth(1802)");assert.equal(h.document.body.classList.contains("panel-docked"),false);
  h.run("globalThis.innerWidth=300");h.dispatchWindow({type:"resize"});assert.equal(handle.getAttribute("aria-valuenow"),"234");
});

test("invalid or unavailable preference storage cannot break panel controls", () => {
  const h=harness("a".repeat(64),'{"help":-1,"jobs":"900","history":600}');
  assert.deepEqual(h.read("panelWidths"),{history:600});
  h.run("globalThis.localStorage={getItem(){throw Error('blocked')},setItem(){throw Error('blocked')}};panelWidths=readPanelWidths();tab('help');setPanelWidth(500)");
  assert.equal(h.nodes.get("panel-resizer").getAttribute("aria-valuenow"),"500");
  const again=harness("a".repeat(64),'{broken');assert.deepEqual(again.read("panelWidths"),{});
});

test("help expands with its panel then wraps within a narrower panel or dialog", () => {
  const h=harness(), panel=h.nodes.get("utility-panel"),anchor=h.nodes.get("linkedin-help-trigger"),tip=h.nodes.get("contextual-help");
  panel.getBoundingClientRect=()=>({left:70,width:Number(h.document.body.style.getPropertyValue("--panel").replace("px",""))});
  anchor.getBoundingClientRect=()=>({left:100,top:300,bottom:325});
  tip.getBoundingClientRect=()=>({width:Math.min(700,parseFloat(tip.style.maxWidth)),height:90});
  h.run('$("utility-panel").hidden=false;$("utility-panel").dataset.tab="jobs";applyPanelLayout();showContextualHelp($("linkedin-help-trigger"))');
  assert.equal(tip.style.maxWidth,"896px");
  h.run('setPanelWidth(340);showContextualHelp($("linkedin-help-trigger"))');
  assert.equal(tip.style.maxWidth,"316px");assert.equal(tip.style.left,"82px");
  const dialog=h.nodes.get("configuration-dialog");dialog.getBoundingClientRect=()=>({left:260,width:600});dialog.showModal();
  h.run('showContextualHelp($("configuration-dialog").querySelector(\'label[for="destination-model"]\'))');assert.equal(tip.style.maxWidth,"576px");assert.ok(tip.parentElement===dialog);
});

function selectedJobsFixture() {
  const base=jobsState().vacancies[0];
  const vacancies=Array.from({length:14},(_,index)=>({...base,id:"s"+index,title:"PLC role "+index,score:100-index,requirements:{items:[
    {requirement:"PLC knowledge",offer_evidence:"Knowledge of PLC required.",status:"cumple",profile_evidence:"Academic PLC practice.",importance:"Obligatorio"},
    {requirement:"UK licence",offer_evidence:"Licence required.",status:"por_confirmar",profile_evidence:"Not recorded.",importance:"Obligatorio"},
    {requirement:"40 h",offer_evidence:"40 hours per week.",status:"no_cumple",profile_evidence:"Maximum20.",importance:"Condición"}],note:"Resumen; revisa oferta completa."}}));
  const picks=[...vacancies].reverse().map((item,index)=>({id:item.id,origin:index<3?"ChatGPT":"local",reason:"Reason "+item.id}));
  return jobsState({vacancies,featured:{items:picks,ai_count:99,api_total:135,api_reviewed:30,web_reviewed:4,note:"Saved selection"},search_plan:[{name:"Reed",terms:["engineering","CAD"],where:"Hull",filters:"radio5"}]});
}

test("featured jobs follow validated selection order, deduplicate and stop at ten",async()=>{
  const h=harness(), data=selectedJobsFixture();
  data.featured.items.unshift({id:"absent",origin:"ChatGPT"},data.featured.items[0]);
  data.vacancies.find(item=>item.id==="s12").state="caducada";
  h.api(async()=>data);await h.run("refreshJobs()");
  const cards=h.nodes.get("jobs-list").children;
  assert.equal(cards.length,10);assert.equal(cards[0].dataset.id,"s13");assert.equal(cards[1].dataset.id,"s11");
  assert.equal(new Set(cards.map(card=>card.dataset.id)).size,10);
  assert.match(cards[0].textContent,/#1 · Elegida por ChatGPT/);
  assert.match(cards.at(-1).textContent,/Preselección local/);
  assert.match(h.nodes.get("jobs-featured-status").textContent,/2 elegidas por ChatGPT · 8 locales/);
  assert.match(h.nodes.get("jobs-featured-status").textContent,/30 de 135/);
  assert.equal(h.nodes.get("jobs-featured-filter").textContent,"Destacadas · 10");
});

test("choosing another jobs filter survives selection refresh and does not rerun a search",async()=>{
  const h=harness(),data=selectedJobsFixture();h.api(async()=>data);await h.run("refreshJobs()");
  const all=h.nodes.get("jobs-filters").children.find(button=>button.dataset.filter==="todas");await all.click();
  assert.equal(h.nodes.get("jobs-list").children.length,14);
  data.featured.items.reverse();await h.run("refreshJobs()");
  assert.equal(h.run("jobsFilter"),"todas");assert.equal(h.nodes.get("jobs-list").children.length,14);
  assert.ok(h.apiCalls.every(([url])=>url.startsWith("/api/jobs/state")));
});

test("requirements are folded, evidence and unknown differ, and expanded state survives refresh",async()=>{
  const h=harness(),data=selectedJobsFixture();
  data.vacancies[13].requirements.items[1].requirement='<img src=x onerror=alert(1)>';
  h.api(async()=>data);await h.run("refreshJobs()");
  let detail=h.nodes.get("jobs-list").children[0].querySelector(".job-requirements");
  assert.equal(detail.open,false);assert.match(detail.textContent,/Cumples · con evidencia/);
  assert.match(detail.textContent,/Falta confirmar/);assert.match(detail.textContent,/No cumple con tu perfil o disponibilidad/);
  assert.match(detail.textContent,/Academic PLC practice/);assert.equal(detail.querySelectorAll("img").length,0);
  detail.open=true;detail.dispatchEvent({type:"toggle"});await h.run("refreshJobs()");
  detail=h.nodes.get("jobs-list").children[0].querySelector(".job-requirements");assert.equal(detail.open,true);
  assert.equal(detail.children[0].getAttribute("data-help"),"job-requirements-help");
});

test("configured search terms and executed query history remain separate and folded",async()=>{
  const h=harness(),data=selectedJobsFixture();
  data.runs[0].sources=[{name:"Reed",ok:true,count:14,queries:[{terms:"engineering actual",where:"Hull",filters:{distance_miles:5},status:"respondió"}]},
    {name:"ChatGPT",ok:false,count:0,error:"Poca cuota"}];
  h.api(async()=>data);await h.run("refreshJobs()");
  assert.match(h.nodes.get("jobs-search-plan-body").textContent,/engineering · CAD/);
  assert.match(h.nodes.get("jobs-search-queries").textContent,/engineering actual.*Hull.*radio \(millas\): 5.*respondió/);
  assert.doesNotMatch(h.nodes.get("jobs-search-queries").textContent,/CAD/);
  assert.match(h.nodes.get("jobs-search-queries").textContent,/Poca cuota/);
  assert.equal(h.nodes.get("jobs-search-plan").open,false);assert.equal(h.nodes.get("jobs-query-details").open,false);
});

test("legacy top is labelled local, does not claim AI review, and old notes get cleared",async()=>{
  const h=harness();let data=selectedJobsFixture();h.api(async()=>data);await h.run("refreshJobs()");
  assert.equal(h.nodes.get("jobs-featured-status").title,"Saved selection");
  data=jobsState();await h.run("refreshJobs()");
  assert.match(h.nodes.get("jobs-list").textContent,/Preselección local/);
  assert.doesNotMatch(h.nodes.get("jobs-list").textContent,/Elegida por ChatGPT/);
  assert.equal(h.nodes.get("jobs-featured-status").title,"");
});

const usedMemory={mode:"auto",automatic_characters:100,items:[{id:7,title:"Identidad",body:"Nombre revisado; referencia Hull.",source:"Conversación confirmada",project_id:null,selection:"base",reason:"Contexto básico."}],omitted:[]};
test("memory mode is independent, persisted, and off clears only the outgoing note ids",()=>{
  const h=harness();h.nodes.get("task").value="Mi borrador";h.nodes.get("details").value="Mis datos";h.run("selected=new Set([7])");
  h.run("updateNoteCount()");assert.equal(h.nodes.get("selected-count").textContent,"Auto +1");
  h.nodes.get("memory-mode").value="off";h.nodes.get("memory-mode").onchange();
  assert.equal(h.run("currentSpec().memory_mode"),"off");assert.deepEqual(h.read("currentSpec().note_ids"),[]);
  assert.deepEqual(h.read("[...selected]"),[7]);assert.equal(h.nodes.get("task").value,"Mi borrador");assert.equal(h.nodes.get("details").value,"Mis datos");
  assert.equal(h.storage.get("dobby.memory-mode.v1"),"off");
  h.nodes.get("memory-mode").value="manual";h.nodes.get("memory-mode").onchange();assert.deepEqual(h.read("currentSpec().note_ids"),[7]);
});
test("memory controls stay locked while a request or quota approval is active",()=>{
  const h=harness();h.run('notes=[{id:7,title:"Nota",body:"Dato",approved:true,project_id:null}];renderNotes();setBusy(true)');
  assert.equal(h.nodes.get("memory-mode").disabled,true);assert.equal(h.nodes.get("note-choices").querySelector("input").disabled,true);
  h.run("setBusy(false)");assert.equal(h.nodes.get("memory-mode").disabled,false);assert.equal(h.nodes.get("note-choices").querySelector("input").disabled,false);
});
test("message info uses its saved memory snapshot and keeps text inert",()=>{
  const h=harness(), snapshot=JSON.parse(JSON.stringify(usedMemory));snapshot.items[0].body='<img src=x onerror=alert(1)>';
  h.run('notes=[{id:7,title:"Edited",body:"Changed"}]');h.run("openMessageInfo("+JSON.stringify({model:"gpt-6.1-sol",memory:snapshot})+")");
  const box=h.nodes.get("message-info-content").querySelector(".message-memory");
  assert.equal(box.open,false);assert.match(box.textContent,/Memoria usada · 1/);assert.match(box.textContent,/Conversación confirmada/);
  assert.doesNotMatch(box.textContent,/Changed/);assert.equal(box.querySelectorAll("img").length,0);
  h.run('openMessageInfo({model:"gpt-6.1-sol"})');assert.match(h.nodes.get("message-info-content").textContent,/Memoria usada · no registrada/);
});
test("a successful response retains memory snapshot when history refresh fails",async()=>{
  const h=harness();h.nodes.get("task").value="Quién soy y dónde estoy";
  h.api(async url=>{if(url==="/api/chat/plan")return {decision:"ready"};if(url==="/api/chat")return {conversation_id:"original",answer:"Respuesta",model:"gpt-6.1-sol",memory:usedMemory};throw new Error("History offline");});
  await h.run("sendMessage()");assert.deepEqual(h.read("messages[1].memory"),usedMemory);
});
test("memory preview includes conversation and discards a result if its mode changes",async()=>{
  const h=harness(),pending=deferred();h.nodes.get("task").value="y eso?";
  h.api(async(url,data)=>{assert.equal(url,"/api/prepare");assert.equal(data.conversation_id,"original");assert.equal(data.memory_mode,"auto");return pending.promise;});
  const preview=h.nodes.get("prepare").onclick();await tick();h.nodes.get("memory-mode").value="off";h.nodes.get("memory-mode").onchange();
  pending.resolve({note_ids:[7],mode:"General",provider:"ChatGPT",prompt:"STALE_AUTO",reason:"",missing:[],characters:10,estimated_tokens:3});await preview;
  assert.equal(h.run("prepared"),null);assert.notEqual(h.nodes.get("prompt").value,"STALE_AUTO");assert.equal(h.nodes.get("task").value,"y eso?");
});

function searchPreferencesState(extra={}) {
  const preferences={country:"Reino Unido",city:"Hull",ideal_min:8,ideal_max:15,max_hours:20,leave_by:"2027-07",work_modes:["onsite","hybrid","remote"],areas:["Automation"],adjacent:["Software"],keywords:["engineering"],sites:["Indeed UK"],excluded:["Freelance"],notes:"Con clases",exclude_senior:true};
  return jobsState({search_preferences:{preferences,revision:"rev-1",custom:false,changed_since_search:false},...extra});
}

test("job-search editor preserves unsaved input through polling and reloads only on request",async()=>{
  const h=harness();let state=searchPreferencesState();h.api(async()=>state);await h.run("refreshJobs()");
  assert.equal(h.nodes.get("jobs-search-preferences").open,false);
  assert.match(h.nodes.get("jobs-preferences-summary").textContent,/Hull.*20 h/);
  h.nodes.get("search-city").value="Leeds";h.nodes.get("search-city").dispatchEvent({type:"input"});
  state=searchPreferencesState({search_preferences:{...state.search_preferences,revision:"rev-2",preferences:{...state.search_preferences.preferences,city:"York"}}});
  await h.run("refreshJobs()");assert.equal(h.nodes.get("search-city").value,"Leeds");
  assert.equal(h.run("searchPreferencesRevision"),"rev-1");
  await h.nodes.get("search-preferences-reload").click();
  assert.equal(h.nodes.get("search-city").value,"York");assert.equal(h.run("searchPreferencesRevision"),"rev-2");
  assert.ok(h.apiCalls.every(([url])=>url.startsWith("/api/jobs/state")));
});

test("saving search preferences locks the editor and sends no vacancy search",async()=>{
  const h=harness(),pending=deferred();let state=searchPreferencesState();
  h.api(async(url,data)=>url==="/api/jobs/search/preferences" ? pending.promise : state);await h.run("refreshJobs()");
  h.nodes.get("search-max-hours").value="40";h.nodes.get("search-max-hours").dispatchEvent({type:"input"});
  const saving=h.nodes.get("search-preferences-save").click();await tick();
  assert.equal(h.nodes.get("search-city").disabled,true);assert.equal(h.nodes.get("jobs-run").disabled,true);
  const payload=h.apiCalls.find(([url])=>url==="/api/jobs/search/preferences")[1];
  assert.equal(payload.revision,"rev-1");assert.equal(payload.preferences.max_hours,40);
  assert.deepEqual([...payload.preferences.work_modes],["onsite","hybrid","remote"]);
  const response={revision:"rev-new",preferences:payload.preferences};state=searchPreferencesState({search_preferences:response});pending.resolve(response);await saving;
  assert.equal(h.nodes.get("search-city").disabled,false);assert.equal(h.run("searchPreferencesDirty"),false);
  assert.ok(h.apiCalls.every(([url])=>url.startsWith("/api/jobs/state") || url==="/api/jobs/search/preferences"));
});

test("failed preference save preserves the draft and unlocks all controls",async()=>{
  const h=harness();h.api(async(url)=>{if(url==="/api/jobs/search/preferences")throw new Error("Cambiaron en otra ventana");return searchPreferencesState();});await h.run("refreshJobs()");
  h.nodes.get("search-city").value="Monterrey";h.nodes.get("search-city").dispatchEvent({type:"input"});
  await h.nodes.get("search-preferences-save").click();
  assert.equal(h.nodes.get("search-city").value,"Monterrey");assert.equal(h.run("searchPreferencesDirty"),true);
  assert.equal(h.nodes.get("search-city").disabled,false);assert.equal(h.nodes.get("search-preferences-save").disabled,false);
});

test("changing country clears untouched UK context and labels current source coverage safely",async()=>{
  const h=harness();let state=searchPreferencesState();h.api(async()=>state);await h.run("refreshJobs()");
  h.nodes.get("search-country").value="México";h.nodes.get("search-country").dispatchEvent({type:"input"});h.nodes.get("search-country").dispatchEvent({type:"change"});
  assert.equal(h.nodes.get("search-city").value,"");assert.equal(h.nodes.get("search-leave-by").value,"");assert.doesNotMatch(h.nodes.get("search-sites").value,/UK/);
  state=searchPreferencesState({search_preferences:{...state.search_preferences,changed_since_search:true,preferences:{...state.search_preferences.preferences,country:"México",city:"Monterrey",notes:"<img src=x>"}},running:true});await h.run("refreshJobs()");
  assert.match(h.nodes.get("jobs-current-sources").textContent,/sin usar en este país/);
  assert.equal(h.nodes.get("search-max-hours").disabled,true);assert.match(h.nodes.get("jobs-preferences-notice").textContent,/reevaluadas localmente/);
  assert.equal(h.nodes.get("search-country").value,"México");assert.equal(h.nodes.get("search-city").value,"");
});

// Compact view of what the renderer built: tags for elements, bare text for text pieces.
function outline(node) {
  if (node.tagName === "SPAN" && !node.className) return node.textContent;
  const tag = node.tagName.toLowerCase(), inner = node._text + node.children.map(outline).join("");
  if (tag === "br" || tag === "hr") return "<" + tag + ">";
  const href = node.getAttribute("href");
  return "<" + tag + (href ? " href=" + href : "") + ">" + inner + "</" + tag + ">";
}
function rendered(h, text, role = "assistant") {
  h.run(`messages=[{id:"m1",role:${JSON.stringify(role)},content:${JSON.stringify(text)},model:"gpt-6.1-sol"}]; renderConversation()`);
  const content = h.nodes.get("conversation").querySelector(".message-content");
  return {content, html:content.children.map(outline).join("")};
}

test("answers show headings, bold, italics, code and lists instead of raw Markdown marks", () => {
  const h = harness();
  const {content, html} = rendered(h, "Claro, **{{owner}}**. Usa *Forge* o `mods`:\n\n### 1. Revisa el cargador\n\nLos mods requieren **Forge, NeoForge, Fabric o Quilt**.\nSegunda línea.\n\n- uno\n- dos con ~~error~~\n\n1. primero\n2. segundo");
  assert.equal(content.classList.contains("rich"), true);
  assert.equal(html, "<p>Claro, <strong>{{owner}}</strong>. Usa <em>Forge</em> o <code>mods</code>:</p>" +
    "<h5>1. Revisa el cargador</h5><p>Los mods requieren <strong>Forge, NeoForge, Fabric o Quilt</strong>.<br>Segunda línea.</p>" +
    "<ul><li>uno</li><li>dos con <del>error</del></li></ul><ol><li>primero</li><li>segundo</li></ol>");
  assert.equal(content.textContent.includes("**"), false);
  assert.equal(content.textContent.includes("###"), false);
});

test("nested lists, loose items, numbering that continues, quotes, rules and task lists keep their structure", () => {
  const h = harness();
  assert.equal(rendered(h, "1. Paso uno\n   - detalle a\n   - detalle b\n\n2. Paso dos\n\n   Segundo párrafo.").html,
    "<ol><li>Paso uno<ul><li>detalle a</li><li>detalle b</li></ul></li><li>Paso dos<p>Segundo párrafo.</p></li></ol>");
  assert.equal(rendered(h, "3. tres\n4. cuatro").content.children[0].getAttribute("start"), "3");
  assert.equal(rendered(h, "> Nota **importante**\n> sigue\n\n---\n\n- [x] hecho\n- [ ] falta").html,
    "<blockquote><p>Nota <strong>importante</strong><br>sigue</p></blockquote><hr><ul><li><span>☑ </span>hecho</li><li><span>☐ </span>falta</li></ul>");
  assert.equal(rendered(h, "# Uno\n## Dos\n###### Seis").html, "<h3>Uno</h3><h4>Dos</h4><h6>Seis</h6>");
});

test("code blocks keep their text exactly and tables become real tables", () => {
  const h = harness();
  const code = rendered(h, "Antes\n```python\nif a < b:\n    print('**no es negrita**')\n```\nDespués");
  assert.equal(code.html, "<p>Antes</p><pre><code>if a < b:\n    print('**no es negrita**')</code></pre><p>Después</p>");
  assert.equal(code.content.children[1].dataset.language, "python");
  assert.equal(rendered(h, "```\nsin cerrar\n# no es título").html, "<pre><code>sin cerrar\n# no es título</code></pre>");
  const table = rendered(h, "| Mod | Versión |\n|:--|--:|\n| **Sodium** | 1.20.1 |\n| `Iris` \\| shaders | 1.20 |");
  assert.equal(table.html, "<div><table><thead><tr><th>Mod</th><th>Versión</th></tr></thead><tbody>" +
    "<tr><td><strong>Sodium</strong></td><td>1.20.1</td></tr><tr><td><code>Iris</code> | shaders</td><td>1.20</td></tr></tbody></table></div>");
  assert.equal(table.content.querySelector("td").style.textAlign, undefined);
  assert.equal(table.content.querySelectorAll("td")[1].style.textAlign, "right");
});

test("links open only http, https and mailto; anything else and all HTML stay inert text", () => {
  const h = harness();
  assert.equal(rendered(h, "Mira [la guía](https://example.com/a_b) y https://example.org/x(1). Fin.").html,
    "<p>Mira <a href=https://example.com/a_b>la guía</a> y <a href=https://example.org/x(1)>https://example.org/x(1)</a>. Fin.</p>");
  const link = rendered(h, "[x](https://example.com)").content.querySelector("a");
  assert.equal(link.getAttribute("target"), "_blank");
  assert.equal(link.getAttribute("rel"), "noopener noreferrer");
  const unsafe = rendered(h, "[clic](javascript:alert(1)) <img src=x onerror=alert(1)> <script>alert(1)</script> [d](data:text/html,x)");
  assert.equal(unsafe.content.querySelectorAll("a").length, 0);
  assert.equal(unsafe.content.querySelectorAll("img").length, 0);
  assert.equal(unsafe.content.querySelectorAll("script").length, 0);
  assert.equal(unsafe.content.textContent, "[clic](javascript:alert(1)) <img src=x onerror=alert(1)> <script>alert(1)</script> [d](data:text/html,x)");
});

test("ordinary text is not mistaken for formatting", () => {
  const h = harness();
  assert.equal(rendered(h, "2 * 3 * 4 = 24, mi_variable_larga y a_b_c; 5*6 no cierra. \\*literal\\*").html,
    "<p>2 * 3 * 4 = 24, mi_variable_larga y a_b_c; 5*6 no cierra. *literal*</p>");
  assert.equal(rendered(h, "**sin cerrar y `tampoco").html, "<p>**sin cerrar y `tampoco</p>");
  assert.equal(rendered(h, "Precio | total\nsin tabla").html, "<p>Precio | total<br>sin tabla</p>");
  const long = "a".repeat(20001) + " **x**";
  assert.equal(rendered(h, long).html, "<p>" + long + "</p>");
});

test("Windows paths keep their backslashes and Python names are not bold", () => {
  const h = harness();
  assert.equal(rendered(h, "Abre C:\\Users\\ana\\*.jar o %appdata%\\.minecraft y luego .\\.venv").html,
    "<p>Abre C:\\Users\\ana\\*.jar o %appdata%\\.minecraft y luego .\\.venv</p>");
  assert.equal(rendered(h, "**%appdata%\\.minecraft\\mods**").html, "<p><strong>%appdata%\\.minecraft\\mods</strong></p>");
  // Outside a path the same marks are still escapes.
  assert.equal(rendered(h, "mi\\_variable y \\*nota\\* y 1\\. uno").html, "<p>mi_variable y *nota* y 1. uno</p>");
  assert.equal(rendered(h, "workbench/__init__.py, __pycache__ y __name__; __Importante__ y __dos palabras__").html,
    "<p>workbench/__init__.py, __pycache__ y __name__; <strong>Importante</strong> y <strong>dos palabras</strong></p>");
  assert.equal(rendered(h, "![captura del menú](https://example.com/a.png)").html,
    "<p><a href=https://example.com/a.png>captura del menú</a></p>");
  const hostile = "\\*".repeat(9000);
  const started = Date.now(); rendered(h, hostile);
  assert.ok(Date.now() - started < 1500);
});

test("your own messages and errors are shown exactly as written, without formatting", () => {
  const h = harness();
  const mine = rendered(h, "**no** cambies # esto\n- tal cual", "user");
  assert.equal(mine.content.classList.contains("rich"), false);
  assert.equal(mine.content.textContent, "**no** cambies # esto\n- tal cual");
  assert.equal(mine.content.querySelectorAll("strong").length, 0);
  assert.equal(rendered(h, "**fallo**", "error").content.textContent, "**fallo**");
});

function planWithOptions(extra = {}) {
  return {...lowQuotaPlan(3), alternatives:[
    {provider:"Claude",model:"claude-sonnet-5-5",model_name:"Sonnet 5.5",effort:"default",remaining_percent:62,quota_reported:true},
    {provider:"Gemini",model:"gemini-3.8-flash",model_name:"Gemini 3.8 Flash",effort:"low",remaining_percent:null,quota_reported:false}],
    unavailable:[], ...extra};
}

test("the low quota notice offers a second option and sends only that message there", async () => {
  const h = harness(), sent = [];
  h.nodes.get("task").value = "Mi tarea"; h.nodes.get("details").value = "Referencia";
  h.run('$("model").value="gpt-6.1-sol"');
  h.api(async (url, data) => {
    if (url === "/api/chat/plan") { sent.push(["plan", data]); return data.provider === "Automático" ? planWithOptions() : {decision:"ready"}; }
    if (url === "/api/chat") { sent.push(["chat", data]); return {conversation_id:"original",answer:"Respuesta de prueba",provider:"Claude",model:"claude-sonnet-5-5",effort:"default"}; }
    return successfulChatApi(url);
  });
  const sending = h.run("sendMessage()");
  await tick();
  const options = h.nodes.get("quota-alternatives");
  assert.equal(h.nodes.get("quota-dialog").open, true);
  assert.equal(options.children[0].textContent, "Otras opciones para este mensaje");
  const buttons = options.querySelectorAll("button");
  assert.deepEqual(buttons.map(button => button.textContent), ["Usar Claude · Sonnet 5.5queda 62 %", "Usar Gemini · Gemini 3.8 Flashno informa su cuota"]);
  assert.equal(h.nodes.get("quota-confirm").textContent, "Usar ChatGPT de todos modos");
  buttons[0].click();
  await sending;
  assert.equal(h.nodes.get("quota-dialog").open, false);
  assert.deepEqual(sent.map(([kind, data]) => [kind, data.provider, data.model, data.effort]),
    [["plan","Automático","gpt-6.1-sol","Automático"], ["plan","Claude","Automático","Automático"], ["chat","Claude","Automático","Automático"]]);
  assert.equal(sent[2][1].task, "Mi tarea"); assert.equal(sent[2][1].details, "Referencia");
  assert.equal(sent[2][1].confirmation_token, undefined);
  // The choice was for one message: the selectors keep what the owner had.
  assert.equal(h.nodes.get("provider").value, "Automático"); assert.equal(h.nodes.get("model").value, "gpt-6.1-sol");
  assert.equal(h.run("sendOverride"), null); assert.equal(h.nodes.get("task").value, "");
});

test("without another usable connection the notice says so and explains each one", async () => {
  const h = harness();
  h.nodes.get("task").value = "Mi tarea";
  h.api(async url => url === "/api/chat/plan" ? planWithOptions({alternatives:[], unavailable:[{provider:"Claude",reason:"Claude no admite imágenes en esta conexión."},{provider:"Gemini",reason:"Gemini no está disponible."}]}) : successfulChatApi(url));
  const sending = h.run("sendMessage()");
  await tick();
  const options = h.nodes.get("quota-alternatives");
  assert.equal(options.querySelectorAll("button").length, 0);
  assert.deepEqual(options.children.map(node => node.textContent), ["Claude no admite imágenes en esta conexión.", "Gemini no está disponible.", "No hay otra conexión que pueda atender este mensaje ahora."]);
  h.nodes.get("quota-cancel").click();
  await sending;
  assert.equal(h.nodes.get("task").value, "Mi tarea");
  assert.equal(h.apiCalls.filter(([url]) => url === "/api/chat").length, 0);
});

test("an unknown destination in the options is never offered and a reviewed text is not reviewed twice", async () => {
  const h = harness(), sent = [];
  const long = "Bueno, o sea, " + "necesito un resumen claro de este tema. ".repeat(8);
  h.nodes.get("task").value = long;
  h.api(async (url, data) => {
    if (url === "/api/message/clean") { sent.push("clean"); return {original:long, cleaned:"Necesito un resumen claro.", changed:true, reasons:["muletillas"]}; }
    if (url === "/api/chat/plan") return data.provider === "Automático" ? planWithOptions({alternatives:[{provider:"Grok",model:"x"},{provider:"ChatGPT",model:"same"},{provider:"Claude",model:"claude-test"}]}) : {decision:"ready"};
    if (url === "/api/chat") { sent.push(data); return {conversation_id:"original",answer:"Respuesta de prueba",model:"claude-test",effort:"low"}; }
    return successfulChatApi(url);
  });
  const sending = h.run("sendMessage()");
  await tick();
  h.nodes.get("cleanup-use-proposed").click();
  await tick();
  const buttons = h.nodes.get("quota-alternatives").querySelectorAll("button");
  assert.deepEqual(buttons.map(button => button.textContent), ["Usar Claude · claude-testcuota sin comprobar"]);
  buttons[0].click();
  await sending;
  assert.equal(h.nodes.get("cleanup-dialog").open, false);
  assert.deepEqual(sent.map(item => typeof item === "string" ? item : [item.provider, item.task, item.original_task]), ["clean", ["Claude", "Necesito un resumen claro.", long]]);
});

test("{{free_mode}} is off by default, travels only when chosen and is shown on its answers", async () => {
  const h = harness(), sent = [];
  h.api(async (url, data) => {
    if (url === "/api/chat/plan") return {decision:"ready"};
    if (url === "/api/chat") { sent.push(data); return {conversation_id:"original",answer:"Respuesta de prueba",model:"gpt-6.1-sol",effort:"low"}; }
    if (url === "/api/elf/activate") return {proof:"local-test-grant",policy:"local-v1"};
    if (url.startsWith("/api/self")) return {name:"{{free_mode}}",stage:2,card:"# Quién eres\nVersión: 0.1.12."};
    if (url.startsWith("/api/chat/history?")) return {conversation_id:"original",items:[{role:"user",content:"Hola"},{id:"a1",role:"assistant",content:"Soy **DOBBY**",model:"gpt-6.1-sol",effort:"low",persona:sent.at(-1)?.persona || null}]};
    return successfulChatApi(url);
  });
  assert.equal(h.nodes.get("persona").value, "normal");
  assert.equal(h.nodes.get("self-card").hidden, true);
  h.nodes.get("task").value = "Hola"; await h.run("sendMessage()");
  assert.equal("persona" in sent[0], false);
  assert.equal(h.nodes.get("conversation").querySelector(".message-config").textContent, "GPT-6.1 Sol · Bajo");
  h.nodes.get("persona").value = "elfo"; h.nodes.get("persona").dispatchEvent({type:"change"});
  assert.equal(h.nodes.get("configuration-summary").textContent, "Auto");
  assert.equal(h.nodes.get("self-card").hidden, false);
  assert.equal(h.apiCalls.some(([url]) => url.startsWith("/api/self")), false); // The card is read only when opened.
  h.nodes.get("self-card").open = true; h.nodes.get("self-card").dispatchEvent({type:"toggle"}); await tick();
  assert.equal(h.nodes.get("self-card-text").textContent, "# Quién eres\nVersión: 0.1.12.");
  h.run("renderConfiguration()");
  assert.match(h.nodes.get("configuration-description").textContent, /ChatGPT puede consultar carpetas/);
  assert.equal(h.nodes.get("elf-activation").open,true);
  await h.nodes.get("elf-activation-confirm").click();
  h.nodes.get("task").value = "¿Qué versión eres?"; await h.run("sendMessage()");
  assert.equal(sent[1].persona, "elfo");
  assert.equal(sent[1].elf_access,"local-test-grant");
  assert.equal(h.nodes.get("conversation").querySelector(".message-config").textContent, "GPT-6.1 Sol · Bajo · {{free_mode}}");
  h.nodes.get("persona").value = "normal"; h.nodes.get("persona").dispatchEvent({type:"change"});
  assert.equal(h.nodes.get("configuration-summary").textContent, "Auto");
  assert.equal(h.nodes.get("self-card").hidden, true);
});

test("{{free_mode}} asks in the chat before an action and sends back exactly the pressed choice", async () => {
  const h = harness(), posts = [];
  h.api(async (url, data) => {
    if (url === "/api/elf/decision") { posts.push([url, data]); return {accepted:true}; }
    if (url === "/api/chat/stop") { posts.push([url, data]); return {stopping:true}; }
    return successfulChatApi(url);
  });
  h.run(`messages=[{id:"thinking-r1",role:"pending",status:"Enviando…",thought:"",seconds:0}];renderConversation()`);
  const article = h.nodes.get("conversation").querySelector(".pending");
  const question = article.querySelector(".elf-question"), stop = article.querySelector(".elf-stop");
  assert.equal(question.hidden, true);
  assert.equal(stop.hidden, false); // since 0.1.53 any answer can be stopped
  const change = {id:"p1", kind:"write", tool:"Edit", provider:"Claude", title:"Cambiar un archivo", target:"C:\\Users\\ana\\Projects\\ai-workbench\\<b>app</b>.py",
    inside:true, note:null, folder:null, warning:null, diff_cut:false,
    diff:[{mark:"@",text:"@@ -1,2 +1,2 @@"},{mark:"-",text:"print('hola')"},{mark:"+",text:"print('<i>adiós</i>')"},{mark:" ",text:"x = 1"}]};
  h.run(`updatePending("r1", ${JSON.stringify({status:"Esperando tu aprobación…", seconds:4, elf:{permission:change, actions:1, stopping:false}})})`);
  assert.equal(question.hidden, false);
  assert.equal(stop.hidden, false);
  assert.equal(question.querySelector(".elf-title").textContent, "Claude quiere: Cambiar un archivo");
  // A path or a file's content is shown as text, never read as HTML.
  assert.equal(question.querySelector(".elf-target").textContent, "C:\\Users\\ana\\Projects\\ai-workbench\\<b>app</b>.py");
  assert.deepEqual(question.querySelectorAll(".elf-line").map(line => [line.className.replace("elf-line ", ""), line.textContent]),
    [["hunk", "@@ -1,2 +1,2 @@"], ["removed", "- print('hola')"], ["added", "+ print('<i>adiós</i>')"], ["same", "  x = 1"]]);
  let buttons = question.querySelectorAll("button");
  assert.deepEqual(buttons.map(button => button.textContent), ["Permitir", "No", "No, y detener"]);
  // The same question arriving again is not redrawn, so a press is never lost.
  h.run(`updatePending("r1", ${JSON.stringify({status:"Esperando tu aprobación…", seconds:5, elf:{permission:change, actions:1, stopping:false}})})`);
  assert.equal(question.querySelectorAll("button")[0], buttons[0]);
  buttons[0].click(); await tick();
  assert.equal(JSON.stringify(posts[0]), JSON.stringify(["/api/elf/decision", {request_id:"r1", permission_id:"p1", choice:"allow"}]));
  assert.equal(question.hidden, true);
  // Reading another folder offers the standing permission for this conversation; a command shows its exact text.
  const read = {id:"p2", kind:"read", tool:"Read", provider:"Claude", title:"Leer un archivo fuera de la carpeta de DOBBY", target:"C:\\Users\\ana\\Documents\\nota.txt", folder:"C:\\Users\\ana\\Documents"};
  h.run(`updatePending("r1", ${JSON.stringify({status:"Esperando tu aprobación…", seconds:9, elf:{permission:read, actions:2, stopping:false}})})`);
  buttons = question.querySelectorAll("button");
  assert.deepEqual(buttons.map(button => button.textContent), ["Permitir", "Permitir leer esta carpeta en esta conversación", "No", "No, y detener"]);
  buttons[1].click(); await tick();
  assert.equal(JSON.stringify(posts[1][1]), JSON.stringify({request_id:"r1", permission_id:"p2", choice:"allow_folder"}));
  const command = {id:"p3", kind:"command", tool:"Bash", provider:"Claude", title:"Ejecutar un comando", target:"", command:"python -m unittest -q", warning:"Lo que haga un comando no se puede deshacer desde DOBBY."};
  h.run(`updatePending("r1", ${JSON.stringify({status:"Esperando tu aprobación…", seconds:12, elf:{permission:command, actions:3, stopping:false}})})`);
  assert.equal(question.querySelector(".elf-command").textContent, "python -m unittest -q");
  assert.equal(question.querySelector(".elf-warning").textContent, "Lo que haga un comando no se puede deshacer desde DOBBY.");
  question.querySelectorAll("button").at(-1).click(); await tick();
  assert.equal(posts[2][1].choice, "stop");
  // With no question waiting the card is gone; «Detener» stays while the answer works.
  h.run(`updatePending("r1", ${JSON.stringify({status:"Claude · leyendo app.py", seconds:14, elf:{permission:null, actions:3, stopping:false}})})`);
  assert.equal(question.hidden, true);
  stop.click(); await tick();
  assert.equal(JSON.stringify(posts[3]), JSON.stringify(["/api/chat/stop", {request_id:"r1"}]));
  assert.equal(stop.disabled, true);
});

test("an answer of {{free_mode}} lists what was done and can undo its file changes", async () => {
  const h = harness(), posts = [];
  let undone = false;
  const answer = () => ({id:"r9:assistant", role:"assistant", content:"Cambié el saludo.", model:"claude-opus-5-5", provider:"Claude", persona:"elfo",
    actions:[{kind:"read", tool:"Read", target:"C:\\dobby\\app.py", outcome:"allowed", ok:true}, {kind:"write", tool:"Edit", target:"C:\\dobby\\app.py", outcome:"approved", ok:true},
             {kind:"command", tool:"Bash", target:"git push", outcome:"declined", ok:null}, {kind:"read", tool:"Read", target:"C:\\dobby\\data\\x", outcome:"protected", ok:null}],
    undo: undone ? {available:false, done:true, restored:1, skipped:[]} : {available:true, done:false, restored:null, skipped:[]}});
  h.api(async (url, data) => {
    if (url === "/api/elf/undo") { posts.push(data); undone = true; return {restored:["C:\\dobby\\app.py"], skipped:[], message:null}; }
    if (url.startsWith("/api/chat/history?")) return {conversation_id:"original", items:[{role:"user", content:"Cambia el saludo"}, answer()]};
    return successfulChatApi(url);
  });
  await h.run("loadConversation()");
  const record = h.nodes.get("conversation").querySelector(".elf-record");
  assert.equal(record.querySelector("summary").textContent, "Acciones · 4 · 2 no hechas");
  assert.deepEqual(record.querySelectorAll(".elf-row").map(row => [row.querySelector(".elf-kind").textContent, row.querySelector(".elf-outcome").textContent]),
    [["Leer", "lectura libre"], ["Cambiar", "aprobado por ti"], ["Comando", "dijiste que no"], ["Leer", "protegido: no se permite"]]);
  record.querySelector(".elf-undo").click(); await tick(); await tick();
  assert.equal(JSON.stringify(posts), JSON.stringify([{request_id:"r9"}]));
  const after = h.nodes.get("conversation").querySelector(".elf-record");
  assert.equal(after.querySelector(".elf-undo"), null);
  assert.equal(after.querySelector(".elf-undone").textContent, "Cambios deshechos: 1 archivo(s).");
  // An ordinary answer shows no record at all.
  h.run(`messages=[{id:"n1",role:"assistant",content:"Hola",model:"gpt-6.1-sol"}];renderConversation()`);
  assert.equal(h.nodes.get("conversation").querySelector(".elf-record"), null);
});

test("Acciones de DOBBY show as cards with the real state and send exactly the pressed choice", async () => {
  const h = harness(), posts = [];
  let state = "proposed";
  const answer = () => ({id:"r7:assistant", role:"assistant", content:"Le pedí a DOBBY que lo añada.", model:"gemini-3.8-flash", provider:"Gemini", persona:"elfo",
    dobby_actions:[{id:"1", kind:"pendiente_linkedin", label:"Pendientes de posts de LinkedIn", title:"Certificado Green Belt", body:"Lean Six Sigma Green Belt.", status:state, auto:false, message:null},
                   {id:"2", kind:"invalida", label:"Acción no válida", status:"invalid", auto:false, message:"DOBBY no tiene esa acción."}]});
  h.api(async (url, data) => {
    if (url === "/api/dobby/action") { posts.push(data); state = data.choice === "do" ? "done" : data.choice === "undo" ? "undone" : "declined"; return {actions:answer().dobby_actions}; }
    if (url.startsWith("/api/chat/history?")) return {conversation_id:"original", items:[{role:"user", content:"Agrégalo a pendientes"}, answer()]};
    return successfulChatApi(url);
  });
  await h.run("loadConversation()");
  const cards = () => h.nodes.get("conversation").querySelectorAll(".dobby-action");
  assert.equal(cards().length, 2);
  assert.equal(cards()[0].querySelector(".dobby-action-title").textContent, "Certificado Green Belt");
  assert.equal(cards()[0].querySelector(".dobby-action-state").textContent, "Esperando tu respuesta");
  assert.deepEqual(cards()[0].querySelectorAll("button").map(button => button.textContent), ["Añadir a pendientes", "No"]);
  // A request DOBBY does not understand says so and offers no button.
  assert.equal(cards()[1].querySelectorAll("button").length, 0);
  assert.match(cards()[1].textContent, /no entiende.*DOBBY no tiene esa acción/);
  cards()[0].querySelector("button").click(); await tick(); await tick();
  assert.equal(JSON.stringify(posts), JSON.stringify([{request_id:"r7", action_id:"1", choice:"do"}]));
  assert.equal(cards()[0].querySelector(".dobby-action-state").textContent, "Añadido a tus pendientes de LinkedIn");
  assert.deepEqual(cards()[0].querySelectorAll("button").map(button => button.textContent), ["Deshacer"]);
  cards()[0].querySelector("button").click(); await tick(); await tick();
  assert.equal(posts[1].choice, "undo");
  assert.equal(cards()[0].querySelector(".dobby-action-state").textContent, "Quitado de tus pendientes");
  // An ordinary answer carries no cards.
  h.run(`messages=[{id:"n1",role:"assistant",content:"Hola",model:"gpt-6.1-sol"}];renderConversation()`);
  assert.equal(h.nodes.get("conversation").querySelector(".dobby-actions"), null);
});

test("an attached file shows a small icon with its type, and an image keeps its thumbnail", () => {
  const h = harness();
  h.run(`messages=[{id:"u1",role:"user",content:"Mira esto",attachments:[
    {id:"a1",name:"Ana_Perez.pdf",mime_type:"application/pdf",kind:"text",size:993280},
    {id:"a2",name:"notas.md",mime_type:"text/markdown",kind:"text",size:900},
    {id:"a3",name:"captura.png",mime_type:"image/png",kind:"image",size:2048,content_url:"/api/attachments/a3/content?project_id=1"},
    {id:"a4",name:"raro.bin",mime_type:"application/octet-stream",kind:"text",size:10}]}];renderConversation()`);
  const chips = h.nodes.get("conversation").querySelectorAll(".message-attachment");
  assert.deepEqual(chips.map(chip => chip.querySelector(".file-icon")?.className || "imagen"),
    ["file-icon file-pdf", "file-icon file-text", "imagen", "file-icon file-other"]);
  assert.equal(chips[0].querySelector(".file-icon-label").textContent, "PDF");
  assert.equal(chips[0].querySelector(".file-icon").getAttribute("aria-hidden"), "true");
  assert.equal(chips[0].querySelector("small").textContent, "Documento PDF · 970 KB");
  assert.ok(chips[2].querySelector(".attachment-thumb"));
  assert.equal(chips[3].querySelector(".file-icon-label").textContent, "BIN");
});

function searchProposalFixture(payload,extra={}) {
  return {id:payload.id,base:payload.preferences,revision:payload.revision,preferences:{...payload.preferences,profile_description:"Ingeniería mecatrónica; máster en IA en curso."},changes:[{field:"profile_description",label:"Mi perfil para esta búsqueda",before:"",after:"Ingeniería mecatrónica; máster en IA en curso."}],provider:"ChatGPT",model:"modelo-ficticio",usage:{totalTokens:215},question:"",...extra};
}
function prepareSearchMessage(h) {
  h.nodes.get("utility-panel").dataset.tab="jobs";
  h.nodes.get("search-ai-provider").value="Automático";
  h.nodes.get("search-ai-message").value="Pon mi perfil de mecatrónica y máster en IA.";
  h.nodes.get("search-ai-message").dispatchEvent({type:"input"});
}

test("vacancies keep their own position on refresh and reset only for another filter",async()=>{
  const h=harness(),base=jobsState().vacancies[0];
  h.api(async()=>jobsState({vacancies:Array.from({length:135},(_,i)=>({...base,id:"v"+i,title:"Oferta "+i}))}));
  h.run('jobsFilter="todas"');await h.run("refreshJobs()");
  const list=h.nodes.get("jobs-list");assert.equal(list.children.length,135);list.scrollTop=650;
  h.nodes.get("utility-panel").scrollTop=39;await h.run("refreshJobs()");
  assert.equal(list.scrollTop,650);assert.equal(h.nodes.get("utility-panel").scrollTop,39);
  assert.equal(list.contains(h.nodes.get("jobs-linkedin-box")),false);
  assert.equal(list.contains(h.nodes.get("jobs-drafts-box")),false);
  assert.equal(list.getAttribute("role"),"region");assert.equal(list.getAttribute("tabindex"),"0");
  h.run('jobsFilter="nueva"');await h.run("refreshJobs()");assert.equal(list.scrollTop,0);
});

test("Empleo tabs switch between vacancies, LinkedIn and projects without a request or losing the chat draft",async()=>{
  const h=harness();h.nodes.get("task").value="Borrador sin enviar";h.nodes.get("jobs-list").scrollTop=500;
  assert.equal(h.nodes.get("jobs-tab-vacancies").hidden,false);assert.equal(h.nodes.get("jobs-tab-linkedin").hidden,true);
  await h.nodes.get("jobs-tab-btn-linkedin").click();
  assert.equal(h.nodes.get("jobs-tab-linkedin").hidden,false);assert.equal(h.nodes.get("jobs-tab-vacancies").hidden,true);
  assert.equal(h.nodes.get("jobs-tab-btn-linkedin").getAttribute("aria-selected"),"true");
  assert.ok(h.nodes.get("jobs-tab-linkedin").contains(h.nodes.get("jobs-drafts-box")));
  await h.nodes.get("jobs-tab-btn-projects").click();
  assert.ok(h.nodes.get("jobs-tab-projects").contains(h.nodes.get("monthly-box")));
  assert.ok(h.nodes.get("jobs-tab-projects").contains(h.nodes.get("jobs-profile")));
  await h.nodes.get("jobs-tab-btn-vacancies").click();
  assert.equal(h.nodes.get("jobs-list").scrollTop,500);assert.equal(h.nodes.get("task").value,"Borrador sin enviar");assert.equal(h.apiCalls.length,0);
});

test("the keys live in Ajustes and the Empleo shortcut opens them",async()=>{
  const h=harness();h.api(async()=>jobsState());
  assert.ok(h.nodes.get("settings").contains(h.nodes.get("jobs-keys-box")));
  assert.equal(h.nodes.get("jobs").contains(h.nodes.get("jobs-keys-box")),false);
  await h.run("tab('jobs')");await tick();
  h.nodes.get("jobs-open-keys").click();await tick();
  assert.equal(h.nodes.get("settings").hidden,false);assert.equal(h.nodes.get("jobs-keys-box").open,true);
  assert.match(h.nodes.get("jobs-keys-status").textContent,/Adzuna: guardadas/);
});

test("each vacancy shows its stars, says whose they are and keeps the AI summary and company after reopening",async()=>{
  const base=jobsState().vacancies[0];
  const vacancy={...base,employer:"LEGO Group",company_key:"lego",stars:{stars:3,fit:"medio",chance:"medias",why:"falta confirmar algún requisito",source:"DOBBY"}};
  const h=harness();let state=jobsState({vacancies:[vacancy]});
  h.api(async(url,data)=>{
    if(url==="/api/jobs/insight")return {insights:{v1:{stars:4,role:"Programarías robots de la línea.",use:"Te da experiencia industrial.",fit:"alto",chance:"medias",why:"Buen encaje",provider:"Claude",model:"haiku"}},provider:"Claude",model:"haiku",missing:[]};
    if(url==="/api/jobs/company")return {key:"lego",company:{about:"Fabricante danés de juguetes de construcción.",agency:false,provider:"ChatGPT",model:"mini",web:true,at:"2026-11-21T20:00:00Z",sources:["https://www.lego.com/"]}};
    return state;
  });
  h.run('jobsFilter="todas"');await h.run("refreshJobs()");
  let card=h.nodes.get("jobs-list").querySelector(".job-card");
  assert.equal(card.querySelector(".job-stars").textContent,"★★★☆☆");
  assert.match(card.textContent,/estimación de DOBBY, sin IA/);
  await card.querySelector(".job-insight").querySelector("button").onclick();
  card=h.nodes.get("jobs-list").querySelector(".job-card");
  assert.equal(card.querySelector(".job-stars").textContent,"★★★★☆");
  assert.match(card.textContent,/Programarías robots/);assert.match(card.textContent,/según Claude/);
  await card.querySelector(".job-company-name").onclick();
  card=h.nodes.get("jobs-list").querySelector(".job-card");
  assert.match(card.querySelector(".job-company").textContent,/Fabricante danés/);
  assert.match(card.querySelector(".job-company").textContent,/con búsqueda web/);
  // Closing and opening again shows what was saved without another consult.
  const calls=h.apiCalls.filter(([url])=>url==="/api/jobs/company").length;
  await card.querySelector(".job-company-name").onclick();
  assert.equal(h.nodes.get("jobs-list").querySelector(".job-company"),null);
  await h.nodes.get("jobs-list").querySelector(".job-company-name").onclick();
  assert.ok(h.nodes.get("jobs-list").querySelector(".job-company"));
  assert.equal(h.apiCalls.filter(([url])=>url==="/api/jobs/company").length,calls);
});

test("AI editor uses one explicit proposal and saves only after the reviewed confirmation",async()=>{
  const h=harness(),pending=deferred();let state=searchPreferencesState(),payload;
  h.api(async(url,data)=>{
    if(url==="/api/jobs/search/propose"){payload=data;return pending.promise;}
    if(url==="/api/jobs/search/preferences"){state=searchPreferencesState({search_preferences:{preferences:data.preferences,revision:"rev-2"}});return state.search_preferences;}
    return state;
  });await h.run("refreshJobs()");prepareSearchMessage(h);assert.ok(h.apiCalls.every(([url])=>url.startsWith("/api/jobs/state")));
  const asking=h.nodes.get("search-ai-propose").click();await tick();assert.equal(h.nodes.get("search-city").disabled,true);
  pending.resolve(searchProposalFixture(payload));await asking;
  assert.equal(h.nodes.get("search-ai-review").open,true);assert.equal(h.nodes.get("search-profile-description").value,"");
  assert.equal(h.apiCalls.filter(([url])=>url==="/api/jobs/search/preferences").length,0);
  await h.nodes.get("search-ai-review-save").click();
  assert.equal(h.nodes.get("search-ai-review").open,false);assert.match(h.nodes.get("search-profile-description").value,/mecatrónica/);
  assert.equal(h.apiCalls.filter(([url])=>url==="/api/jobs/search/propose").length,1);
  assert.equal(h.apiCalls.filter(([url])=>url==="/api/jobs/search/preferences").length,1);
  assert.ok(!h.apiCalls.some(([url])=>url==="/api/jobs/run"));
});

test("cancel keeps the manual draft and reopening the same proposal reuses its ID",async()=>{
  const h=harness(),ids=[];h.api(async(url,data)=>{if(url==="/api/jobs/search/propose"){ids.push(data.id);return searchProposalFixture(data,{cached:ids.length>1});}return searchPreferencesState();});
  await h.run("refreshJobs()");prepareSearchMessage(h);
  h.nodes.get("search-city").value="Leeds";h.nodes.get("search-city").dispatchEvent({type:"input"});
  await h.nodes.get("search-ai-propose").click();await h.nodes.get("search-ai-review-cancel").click();
  assert.equal(h.nodes.get("search-city").value,"Leeds");assert.equal(h.run("searchPreferencesDirty"),true);
  await h.nodes.get("search-ai-propose").click();assert.equal(ids[0],ids[1]);
  assert.match(h.nodes.get("search-ai-review-source").textContent,/sin consulta adicional/);
  assert.ok(!h.apiCalls.some(([url])=>url==="/api/jobs/search/preferences"));
});

test("a late proposal does not reopen another screen or overwrite a new revision",async()=>{
  const h=harness(),pending=deferred();let payload,state=searchPreferencesState();
  h.api(async(url,data)=>{if(url==="/api/jobs/search/propose"){payload=data;return pending.promise;}return state;});await h.run("refreshJobs()");prepareSearchMessage(h);
  const asking=h.nodes.get("search-ai-propose").click();await tick();
  state=searchPreferencesState({search_preferences:{...state.search_preferences,revision:"changed"}});await h.run("refreshJobs()");
  pending.resolve(searchProposalFixture(payload));await asking;
  assert.equal(h.nodes.get("search-ai-review").open,false);assert.match(h.nodes.get("search-ai-status").textContent,/No se aplicó/);
  assert.equal(h.nodes.get("search-ai-message").disabled,false);assert.equal(h.nodes.get("search-profile-description").value,"");
});

test("proposal text stays inert and a rejected save leaves the review and input intact",async()=>{
  const h=harness();h.api(async(url,data)=>{
    if(url==="/api/jobs/search/propose")return searchProposalFixture(data,{changes:[{label:"<img src=x>",before:"<script>x</script>",after:"<img src=x>"}],question:"<b>Pregunta</b>"});
    if(url==="/api/jobs/search/preferences"){const e=new Error("Otra ventana cambió los criterios");e.status=400;throw e;}
    return searchPreferencesState();
  });await h.run("refreshJobs()");prepareSearchMessage(h);await h.nodes.get("search-ai-propose").click();
  assert.equal(h.nodes.get("search-ai-review-changes").querySelectorAll("img,script").length,0);
  assert.match(h.nodes.get("search-ai-review-changes").textContent,/<img/);
  await h.nodes.get("search-ai-review-save").click();assert.equal(h.nodes.get("search-ai-review").open,true);
  assert.match(h.nodes.get("search-ai-review-error").textContent,/Otra ventana/);assert.equal(h.nodes.get("search-profile-description").value,"");
  assert.equal(h.nodes.get("search-ai-review-save").disabled,false);
});

test("normalized server fields do not hide a proposal or prevent its confirmation",async()=>{
  const h=harness();let state=searchPreferencesState();
  h.api(async(url,data)=>{
    if(url==="/api/jobs/search/propose")return searchProposalFixture(data,{base:{...data.preferences,city:"Hull",notes:"texto",areas:["Robótica"]}});
    if(url==="/api/jobs/search/preferences"){state=searchPreferencesState({search_preferences:{preferences:data.preferences,revision:"rev-2"}});return state.search_preferences;}
    return state;
  });await h.run("refreshJobs()");prepareSearchMessage(h);
  for(const [id,value] of [["search-city"," Hull "],["search-notes"," texto "],["search-areas","Robótica\nRobótica"]]){
    h.nodes.get(id).value=value;h.nodes.get(id).dispatchEvent({type:"input"});
  }
  await h.nodes.get("search-ai-propose").click();assert.equal(h.nodes.get("search-ai-review").open,true);
  await h.nodes.get("search-ai-review-save").click();assert.equal(h.nodes.get("search-ai-review").open,false);
  assert.equal(h.apiCalls.filter(([url])=>url==="/api/jobs/search/preferences").length,1);
});

test("network loss followed by a pending response keeps the same proposal ID",async()=>{
  const h=harness(),ids=[];
  h.api(async(url,data)=>{
    if(url!=="/api/jobs/search/propose")return searchPreferencesState();
    ids.push(data.id);
    if(ids.length===1)throw new Error("Conexión interrumpida");
    if(ids.length===2){const error=new Error("La propuesta sigue en curso");error.status=409;error.code="proposal_pending";throw error;}
    return searchProposalFixture(data,{cached:true});
  });await h.run("refreshJobs()");prepareSearchMessage(h);
  for(let i=0;i<3;i++)await h.nodes.get("search-ai-propose").click();
  assert.equal(new Set(ids).size,1);assert.equal(h.nodes.get("search-ai-review").open,true);
  assert.match(h.nodes.get("search-ai-review-source").textContent,/sin consulta adicional/);
});

for(const method of ["button","escape","backdrop"])test(`cancel {{free_mode}} activation with ${method} keeps Normal and the draft`,async()=>{
  const h=harness();h.nodes.get("task").value="Revisa mi carpeta";
  h.nodes.get("persona").value="elfo";h.nodes.get("persona").dispatchEvent({type:"change"});
  const dialog=h.nodes.get("elf-activation");dialog.getBoundingClientRect=()=>({left:10,top:10,right:500,bottom:400});assert.equal(dialog.open,true);
  if(method==="button")await h.nodes.get("elf-activation-cancel").click();
  else if(method==="escape")dialog.dispatchEvent({type:"cancel",preventDefault(){}});
  else {dialog.dispatchEvent({type:"pointerdown",target:dialog,button:0,clientX:-1,clientY:-1});dialog.dispatchEvent({type:"click",target:dialog,clientX:-1,clientY:-1});}
  assert.equal(dialog.open,false);assert.equal(h.nodes.get("persona").value,"normal");assert.equal(h.nodes.get("task").value,"Revisa mi carpeta");
  assert.ok(!h.apiCalls.some(([url])=>url==="/api/elf/activate" || url==="/api/chat"));
});

test("{{free_mode}} activation is reused only in this chat and new chat hides the old self card",async()=>{
  const h=harness(),sent=[];
  h.api(async(url,data)=>{
    if(url==="/api/chat/plan")return {decision:"ready"};
    if(url==="/api/elf/activate")return {proof:"local-proof",policy:"local-v1"};
    if(url==="/api/chat"){sent.push(data);return {conversation_id:"original",id:data.id,answer:"Revisado",model:"gpt-6.1-sol",effort:"low"};}
    return successfulChatApi(url);
  });
  h.nodes.get("persona").value="elfo";h.nodes.get("persona").dispatchEvent({type:"change"});await h.nodes.get("elf-activation-confirm").click();
  for(const message of ["Revisa un archivo","Ahora otro"]){h.nodes.get("task").value=message;await h.run("sendMessage()");}
  assert.equal(sent.length,2);assert.ok(sent.every(request=>request.elf_access==="local-proof"));
  assert.equal(h.apiCalls.filter(([url])=>url==="/api/elf/activate").length,1);
  h.nodes.get("self-card").hidden=false;h.nodes.get("self-card").open=true;await h.nodes.get("new-chat").click();
  assert.equal(h.nodes.get("persona").value,"normal");assert.equal(h.nodes.get("self-card").hidden,true);assert.equal(h.run("elfGrant"),null);
});

test("a late activation cannot grant another chat and double confirm does not duplicate",async()=>{
  const h=harness(),pending=deferred();h.api(async(url)=>url==="/api/elf/activate" ? pending.promise : successfulChatApi(url));
  h.nodes.get("persona").value="elfo";h.nodes.get("persona").dispatchEvent({type:"change"});
  const activating=h.nodes.get("elf-activation-confirm").click();await tick();await h.nodes.get("elf-activation-confirm").click();
  h.run('conversationId="other";resetElfMode()');pending.resolve({proof:"old",policy:"local-v1"});await activating;
  assert.equal(h.run("elfGrant"),null);assert.equal(h.nodes.get("persona").value,"normal");
  assert.equal(h.apiCalls.filter(([url])=>url==="/api/elf/activate").length,1);
});

test("fallback answer keeps {{free_mode}} actions and undo when history cannot load",async()=>{
  const h=harness();
  h.api(async(url,data)=>{
    if(url==="/api/chat/plan")return {decision:"ready"};
    if(url==="/api/elf/activate")return {proof:"local",policy:"local-v1"};
    if(url==="/api/chat")return {id:data.id,conversation_id:"original",answer:"Archivo editado",model:"gpt-6.1-sol",persona:"elfo",actions:[{kind:"write",tool:"Archivos locales",target:"fixture.txt",outcome:"allowed",ok:true}],undo:{available:true}};
    if(url.startsWith("/api/chat/history?"))throw new Error("history offline");
    return successfulChatApi(url);
  });h.nodes.get("persona").value="elfo";h.nodes.get("persona").dispatchEvent({type:"change"});await h.nodes.get("elf-activation-confirm").click();
  h.nodes.get("task").value="Edita el archivo";await h.run("sendMessage()");
  const record=h.nodes.get("conversation").querySelector(".elf-record");assert.ok(record);assert.ok(record.querySelector(".elf-undo"));assert.match(record.textContent,/cambio reversible permitido/);
});


test("destination first shows only providers and reveals only the clicked provider models",async()=>{
  const h=harness();h.nodes.get("task").value="Borrador intacto";
  h.api(async()=>claudeCatalog());h.nodes.get("destination-model").click();
  assert.deepEqual(h.nodes.get("destination-choices").children.map(b=>b.textContent),["Auto","ChatGPT  ›","Claude  ›","Gemini  ›"]);
  assert.equal(h.apiCalls.length,0);assert.doesNotMatch(h.nodes.get("destination-choices").textContent,/GPT-6/);
  await h.nodes.get("destination-choices").children[2].click();
  assert.match(h.nodes.get("destination-choices").textContent,/Claude de prueba/);assert.doesNotMatch(h.nodes.get("destination-choices").textContent,/GPT-6/);
  assert.equal(h.nodes.get("provider").value,"Automático");
  h.nodes.get("destination-cancel").click();assert.equal(h.nodes.get("provider").value,"Automático");
  assert.equal(h.nodes.get("task").value,"Borrador intacto");assert.equal(h.apiCalls.filter(([u])=>u==="/api/chat").length,0);
});

test("a late provider catalog cannot reopen the model stage after Back or Cancel",async()=>{
  const h=harness(),pending=deferred();h.api(async()=>pending.promise);h.nodes.get("destination-model").click();
  const loading=h.nodes.get("destination-choices").children[2].click();h.nodes.get("destination-back").click();
  pending.resolve(claudeCatalog());await loading;
  assert.equal(h.nodes.get("destination-picker-title").textContent,"Destino");assert.equal(h.nodes.get("destination-choices").children.length,4);
  h.nodes.get("destination-cancel").click();assert.equal(h.nodes.get("destination-picker").open,false);
});

test("provider model and Auto choices commit together without sending and reject credits",async()=>{
  const h=harness();h.api(async()=>fableCatalog());h.nodes.get("destination-model").click();
  await h.nodes.get("destination-choices").children[2].click();
  assert.equal(h.nodes.get("destination-choices").children[2].disabled,true);
  await h.nodes.get("destination-choices").children[1].click();
  assert.equal(h.nodes.get("provider").value,"Claude");assert.equal(h.nodes.get("model").value,"claude-test");
  assert.equal(h.nodes.get("destination-picker").open,false);
  h.nodes.get("destination-model").click();await h.nodes.get("destination-choices").children[0].click();
  assert.equal(h.nodes.get("provider").value,"Automático");assert.equal(h.nodes.get("model").value,"Automático");
  assert.equal(h.apiCalls.filter(([u])=>u==="/api/chat").length,0);
});

test("Chats plus creates a new Normal chat and invalidates an outstanding history load",()=>{
  const h=harness();h.run(`tab('history');conversationId='old';messages=[{role:'user',content:'old'}];elfGrant={proof:'old'};$("persona").value='elfo'`);
  assert.equal(h.nodes.get("panel-new-chat").hidden,false);h.nodes.get("panel-new-chat").click();
  assert.notEqual(h.run("conversationId"),"old");assert.equal(h.run("messages.length"),0);assert.equal(h.nodes.get("persona").value,"normal");
  assert.equal(h.nodes.get("utility-panel").hidden,true);assert.equal(h.nodes.get("panel-new-chat").hidden,true);
});

test("memory groups keep hidden pinned notes and categories do not change memory mode",()=>{
  const h=harness();h.run(`notes=[{id:7,project_id:null,title:'Trabajo',body:'CV',approved:true,category:'trabajo'},{id:8,project_id:1,title:'Estudio',body:'Python',approved:true,category:'escuela'}];selected=new Set([7]);renderNotes();renderMemory()`);
  assert.equal(h.nodes.get("memory-list").children.length,5);assert.ok(h.nodes.get("memory-list").children.every(g=>!g.open));
  assert.deepEqual(h.read("[...selected]"),[7]);assert.equal(h.nodes.get("memory-mode").value,"auto");
  const checks=h.nodes.get("note-choices").querySelectorAll("input");assert.equal(checks[0].checked,true);
  h.run("openNote(notes[0])");assert.equal(h.nodes.get("note-category").value,"trabajo");
});

test("local memory review displays literal proposals, saves chosen category and never generates",async()=>{
  const h=harness();let saved=false;
  const proposal={id:5,body:'Prefiero ejemplos <script>x()</script>',source_date:'2026-11-12T12:00:00Z',conversation_id:'local-chat'};
  h.api(async(url,data)=>{if(url==='/api/memory/review')return {frequency:'monthly',items:saved?[]:[proposal]};if(url==='/api/memory/save'){assert.equal(data.candidate_id,5);assert.equal(data.category,'escuela');saved=true;return {id:42,approved:true,scope:'global'};}return {items:[]};});
  await h.run("refreshMemoryReview()");const list=h.nodes.get("memory-review-list");assert.equal(list.querySelector("script"),null);
  const pending=list.querySelector("button").click();await tick();h.nodes.get("memory-intent-category").value='escuela';h.nodes.get("memory-intent-scope").value='global';
  await h.nodes.get("memory-intent-save").click();await pending;
  assert.equal(saved,true);assert.equal(h.apiCalls.filter(([u])=>u.startsWith('/api/chat')).length,0);
});

test("old memory review responses never replace the current project's proposals",async()=>{
  const h=harness(),pending=deferred();h.api(async()=>pending.promise);const loading=h.run("refreshMemoryReview()");
  h.run("projectId=2;++memoryReviewRevision");h.nodes.get("memory-review-status").textContent='Proyecto dos';
  pending.resolve({frequency:'weekly',items:[{id:2,body:'Old'}]});await loading;
  assert.equal(h.nodes.get("memory-review-status").textContent,'Proyecto dos');assert.equal(h.nodes.get("memory-review-list").children.length,0);
});

test("action rows are folded, compact and show recorded failures only when opened",()=>{
  const h=harness(),answer={role:'assistant',content:'Respuesta',actions:[{kind:'read',tool:'dobby_read_file',target:'C:\\documents\\FinalAssessment.pdf',outcome:'allowed',ok:false,error:'Falta el lector PDF'}]};h.run('messages='+JSON.stringify([answer])+';renderConversation()');
  const row=h.nodes.get("conversation").querySelector('.elf-action-detail');assert.equal(row.open,false);
  assert.match(row.querySelector('summary').textContent,/FinalAssessment.pdf/);assert.doesNotMatch(row.querySelector('summary').textContent,/documents/);
  assert.match(row.querySelector('.elf-action-error').textContent,/Falta el lector PDF/);
});

test("memory categories contain folded subgroups and keep pinned notes reachable",()=>{
  const h=harness();h.run(`notes=[{id:1,title:'Uno',body:'Texto',approved:true,category:'escuela',subgroup:'Tec'},{id:2,title:'Dos',body:'Texto',approved:true,category:'escuela',subgroup:'TEC'},{id:3,title:'Tres',body:'Texto',approved:true,category:'escuela',subgroup:'Hull'}];selected=new Set([3]);renderMemory();renderNotes()`);
  const groups=h.nodes.get('memory-list').querySelectorAll('.memory-subgroup');
  assert.equal(groups.length,2);assert.ok(groups.every(g=>!g.open));
  assert.ok(groups.some(g=>g.querySelector('summary').textContent==='Tec · 2'));
  const pinned=h.nodes.get('note-choices').querySelectorAll('.note-subgroup').find(g=>g.textContent.includes('Hull'));
  assert.equal(pinned.open,true);assert.equal(pinned.querySelector('input').checked,true);
  assert.deepEqual(h.read('[...selected]'),[3]);
});

test("editing a memory saves subgroup and project priorities without generating",async()=>{
  const h=harness();h.api(async()=>({items:[]}));
  h.run(`state.projects=[{id:1,name:'DOBBY'},{id:2,name:'Rhythm Runner'}];openNote({id:7,title:'Estudios',body:'Texto aprobado',approved:true,project_id:null,category:'escuela',subgroup:'Hull',project_relevance:{'1':'low'}})`);
  assert.equal(h.nodes.get('note-subgroup').value,'Hull');
  const select=h.nodes.get('note-relevance').querySelectorAll('select').find(s=>s.dataset.projectId==='1');
  assert.equal(select.value,'low');select.value='off';
  await h.nodes.get('note-form').onsubmit({preventDefault(){}});
  const saved=h.apiCalls.find(([url])=>url==='/api/notes')[1];
  assert.equal(saved.subgroup,'Hull');assert.deepEqual(JSON.parse(JSON.stringify(saved.project_relevance)),{'1':'off'});
  assert.equal(h.apiCalls.filter(([url])=>url.startsWith('/api/chat')).length,0);
});

test("review saves lock organization fields and preserve metadata on the idempotent request",async()=>{
  const h=harness(),pending=deferred();h.api(async()=>pending.promise);
  const waiting=h.run(`state.projects=[{id:1,name:'DOBBY'}];reviewMemory({title:'Prueba',body:'Dato literal',category:'proyectos',subgroup:'DOBBY',project_relevance:{'1':'high'}},{project_id:1})`);
  const saving=h.nodes.get('memory-intent-save').click();await tick();
  assert.equal(h.nodes.get('memory-intent-subgroup').disabled,true);
  assert.ok(h.nodes.get('memory-intent-relevance').querySelectorAll('select').every(s=>s.disabled));
  const payload=h.apiCalls[0][1];assert.equal(payload.subgroup,'DOBBY');assert.equal(payload.project_relevance['1'],'high');
  pending.resolve({id:22,approved:true,scope:'project'});await saving;await waiting;
  assert.equal(h.nodes.get('memory-intent-subgroup').disabled,false);
});

test("monthly memory schedule is displayed and manual review remains a local explicit action",async()=>{
  const h=harness();h.api(async()=>({frequency:'monthly',next_run:'2026-11-30T18:00:00Z',items:[]}));
  await h.run('refreshMemoryReview(false)');
  assert.match(h.nodes.get('memory-review-next').textContent,/30-nov/);
  assert.match(h.nodes.get('memory-review-next').textContent,/Próxima revisión|Revisión pendiente/);
  assert.deepEqual(h.nodes.get('memory-review-frequency').options.map(o=>o.value),['monthly','off']);
  await h.nodes.get('memory-review-now').click();
  assert.equal(h.apiCalls.at(-1)[1].force,true);
  assert.ok(h.apiCalls.every(([url])=>url==='/api/memory/review'));
});

test("a full monthly inbox explains its pending slot without opening every proposal",async()=>{
  const h=harness();h.api(async()=>({frequency:'monthly',due_at:'2026-11-30T18:00:00Z',paused:true,more:true,items:Array.from({length:20},(_,id)=>({id,body:'Prefiero ejemplo '+id,source_date:'2026-11-30T18:00:00Z',conversation_id:'chat-local'}))}));
  await h.run('refreshMemoryReview()');assert.match(h.nodes.get('memory-review-next').textContent,/pendiente.*Revisa las propuestas/);
  assert.equal(h.nodes.get('memory-review-list').querySelectorAll('details').length,20);
  assert.ok(h.nodes.get('memory-review-list').querySelectorAll('details').every(d=>!d.open));
});

function materialFixture(id="post-a") {
  return {draft_id:id,title:"Post · "+id,content:"Original",revision:"revision-"+id,review:null,items:[{id:"source-"+id,name:"Proyecto.pdf",kind:"pdf",size:1200,warnings:[],pages:[{page:3,text:"Diseño CAD documentado"}],images:[{id:"image-"+id,page:3,position:1,name:"Proyecto.pdf · pág. 3",content_url:"/api/jobs/materials/image/image-"+id}]}]};
}
function materialReview(data) {
  return {id:"review-1",draft_id:data.draft_id,revision:data.revision,summary:"<script>Inerte</script>",provider:"ChatGPT",model:"simulado",usage:{totalTokens:321},before:"Original",post:"English proposed.\n\nEspañol propuesto.",findings:[{source:data.items[0].id,page:3,detail:"CAD comprobable"}],questions:["Confirmar ensayo físico"],images:[],stale:false};
}
test("supporting material opens locally and image review does not select a publishing photo",async()=>{
  const h=harness(), data=materialFixture();h.api(async()=>data);
  await h.run("openPostMaterials({id:'post-a',title:'Mi post'})");
  assert.ok(h.nodes.get("post-materials-dialog").open);
  assert.equal(h.nodes.get("post-materials-images-title").textContent,"Imágenes encontradas · 1 · revisión Auto");
  const check=h.nodes.get("post-materials-images").querySelector("input");assert.equal(check.checked,true);assert.equal(check.disabled,true);
  assert.deepEqual(h.read("[...materialEditor.selected]"),[]);
  assert.equal(h.apiCalls.length,1);assert.equal(h.nodes.get("post-materials-result").hidden,true);
});
test("material review sends only chosen images once and applying text is a separate confirmation",async()=>{
  const h=harness(),data=materialFixture(),pending=deferred();let result;
  h.run("refreshJobs=async()=>{}");
  h.api(async(url,payload)=>{
    if(url.includes("/review")){result=materialReview(data);await pending.promise;data.review=result;return result;}
    if(url.includes("/apply")){assert.equal(payload.confirmed,true);data.content=payload.text;data.review.applied_at="now";return {ok:true};}
    return data;
  });
  await h.run("openPostMaterials({id:'post-a',title:'Mi post'})");h.run("materialEditor.imageMode='manual';materialEditor.selected.add('image-post-a')");
  const first=h.nodes.get("post-materials-review").click();await tick();await h.nodes.get("post-materials-review").click();
  assert.equal(h.apiCalls.filter(([u])=>u.endsWith("/review")).length,1);
  assert.deepEqual(Array.from(h.apiCalls.find(([u])=>u.endsWith("/review"))[1].image_ids),["image-post-a"]);
  pending.resolve();await first;
  assert.match(h.nodes.get("post-materials-review-source").textContent,/321 tokens/);
  assert.equal(h.nodes.get("post-materials-summary").textContent,"<script>Inerte</script>");
  assert.equal(data.content,"Original");assert.equal(h.apiCalls.filter(([u])=>u.endsWith("/apply")).length,0);
  h.nodes.get("post-materials-proposed").value="Mi edición revisada";
  await h.nodes.get("post-materials-apply").click();assert.equal(data.content,"Mi edición revisada");
});
test("a late material load cannot replace a different draft",async()=>{
  const h=harness(),a=deferred(),b=deferred();h.api(url=>url.endsWith("post-a")?a.promise:b.promise);
  const first=h.run("openPostMaterials({id:'post-a',title:'A'})"),second=h.run("openPostMaterials({id:'post-b',title:'B'})");
  b.resolve(materialFixture("post-b"));await second;a.resolve(materialFixture("post-a"));await first;
  assert.equal(h.run("materialEditor.data.draft_id"),"post-b");assert.equal(h.nodes.get("post-materials-draft").textContent,"B");
});
test("material review retries preserve the request ID after ambiguous network loss",async()=>{
  const h=harness(),data=materialFixture();let attempts=0;h.api(async(url)=>{
    if(url.endsWith("/review")){if(++attempts===1)throw h.error("Conexión perdida");data.review=materialReview(data);return data.review;}return data;
  });
  await h.run("openPostMaterials({id:'post-a',title:'A'})");
  await h.nodes.get("post-materials-review").click();await h.nodes.get("post-materials-review").click();
  const calls=h.apiCalls.filter(([u])=>u.endsWith("/review"));assert.equal(calls.length,2);assert.equal(calls[0][1].id,calls[1][1].id);
});
test("unsaved material notes block inference and a stale review cannot be applied",async()=>{
  const h=harness(),data=materialFixture();data.review={...materialReview(data),stale:true};h.api(async()=>data);
  await h.run("openPostMaterials({id:'post-a',title:'A'})");h.nodes.get("post-materials-note").value="No perder este dato";
  await h.nodes.get("post-materials-review").click();await h.nodes.get("post-materials-apply").click();
  assert.equal(h.apiCalls.length,1);assert.equal(h.nodes.get("post-materials-apply").disabled,true);
  assert.equal(h.nodes.get("post-materials-note").value,"No perder este dato");
});
test("adding a candidate photo never requests an AI review or publication",async()=>{
  const h=harness(),data=materialFixture();h.run("refreshJobs=async()=>{}");h.api(async()=>data);
  await h.run("openPostMaterials({id:'post-a',title:'A'})");
  await h.nodes.get("post-materials-images").querySelector("button").click();
  assert.equal(h.apiCalls.length,3);assert.equal(h.apiCalls[1][0],"/api/jobs/materials/photo");
  assert.equal(h.apiCalls[1][1].draft_id,"post-a");assert.equal(h.apiCalls[1][1].image_id,"image-post-a");
});
test("a recovered material review shows that exact result and preserves its applied status",async()=>{
  const h=harness(),data=materialFixture(),cached={...materialReview(data),id:"older-result",summary:"Respuesta recuperada",applied_at:"2026-11-16T20:00:00Z"};
  data.review={...materialReview(data),id:"latest-result",summary:"Otra respuesta"};
  h.api(async url=>url.endsWith("/review")?cached:data);
  await h.run("openPostMaterials({id:'post-a',title:'A'})");await h.nodes.get("post-materials-review").click();
  assert.equal(h.nodes.get("post-materials-summary").textContent,"Respuesta recuperada");
  assert.equal(h.run("materialEditor.data.review.id"),"older-result");assert.equal(h.nodes.get("post-materials-apply").disabled,true);
});
test("drafts credit an applied material review separately from the original author",()=>{
  const h=harness();h.run("jobs={linkedin:{connected:false}};");
  const card=h.run("draftCard({id:'post-a',kind:'linkedin_post',title:'Ejemplo',content:'Texto',provider:'Gemini',created_at:'2026-11-16T19:00:00Z',material_review:{provider:'ChatGPT',model:'modelo-prueba',applied_at:'2026-11-16T20:00:00Z'}})");
  assert.match(card.textContent,/Escrito por Gemini/);assert.match(card.textContent,/Revisión de apoyo aplicada · ChatGPT · modelo-prueba/);
});
test("Auto requests visual comparison without manual marks and proposes photos for confirmation",async()=>{
  const h=harness(),data=materialFixture(),result={...materialReview(data),selected_image_ids:['image-post-a'],visual:{mode:'auto',reviewed:1,available:1,sheets:1}};h.run("refreshJobs=async()=>{}");
  h.api(async(url,payload)=>{
    if(url.endsWith('/review')){assert.equal(payload.image_mode,'auto');assert.deepEqual(Array.from(payload.image_ids),[]);data.review=result;return result;}
    if(url.endsWith('/apply')){assert.deepEqual(Array.from(payload.image_ids),['image-post-a']);data.review.applied_at='now';return {ok:true};}return data;
  });
  await h.run("openPostMaterials({id:'post-a',title:'A'})");await h.nodes.get('post-materials-review').click();
  assert.equal(h.nodes.get('post-materials-recommended').querySelectorAll('img').length,1);
  assert.equal(h.nodes.get('post-materials-recommended').querySelector('input').checked,true);
  assert.match(h.nodes.get('post-materials-visual-status').textContent,/1 de 1 imágenes/);
  assert.match(h.nodes.get('post-materials-apply').textContent,/texto y 1 foto/);
  assert.equal(h.apiCalls.filter(([u])=>u.endsWith('/apply')).length,0);
  await h.nodes.get('post-materials-apply').click();
});
test("manual image mode is optional and changing it preserves edits and photo deselection",async()=>{
  const h=harness(),data=materialFixture();data.review={...materialReview(data),selected_image_ids:['image-post-a']};h.api(async()=>data);
  await h.run("openPostMaterials({id:'post-a',title:'A'})");
  const chosen=h.nodes.get('post-materials-recommended').querySelector('input');chosen.checked=false;chosen.onchange();
  h.nodes.get('post-materials-proposed').value='Mi edición';h.nodes.get('post-materials-image-mode').value='manual';h.nodes.get('post-materials-image-mode').onchange();
  assert.equal(h.nodes.get('post-materials-proposed').value,'Mi edición');
  assert.equal(h.nodes.get('post-materials-recommended').querySelector('input').checked,false);
  assert.equal(h.nodes.get('post-materials-images').querySelector('input').disabled,false);
});
test("Ajustes shows Tema and Color and changes them at once",()=>{
  const h=harness();h.run("tab('settings')");
  const body=h.nodes.get("settings-body"),choices=()=>body.querySelectorAll(".setting-choice");
  assert.equal(h.nodes.get("settings").hidden,false);
  // Apariencia, and (0.1.54) where Dobby lives.
  assert.deepEqual(choices().map(button=>button.textContent),["Auto","Claro","Oscuro","Verde","Azul","Gris","Español (Latinoamérica)","English","Italiano","Türkçe","En el chat","En la esquina","Oculto"]);
  assert.deepEqual(choices().filter(button=>button.classList.contains("active")).map(button=>button.textContent),["Oscuro","Verde","Español (Latinoamérica)","En el chat"]);
  choices()[1].click();choices()[4].click();
  assert.deepEqual(h.read("(({theme,accent,resolved})=>({theme,accent,resolved}))(appearance().current())"),{theme:"light",accent:"blue",resolved:"light"});
  assert.deepEqual(choices().filter(button=>button.getAttribute("aria-checked")==="true").map(button=>button.textContent),["Claro","Azul","Español (Latinoamérica)","En el chat"]);
});
test("each section can have its own whole style and the rail button joins its panel", async ()=>{
  const h=harness();
  const sent=[];h.api(async (url,data)=>{if(url==="/api/appearance"&&data)sent.push(data);return url==="/api/appearance"?{}:{items:[]};});
  h.run("appearance().setSection('jobs','light-blue');appearance().setSection('game','dark-gray');appearance().setSection('mesa','dark-blue')");
  const panel=h.nodes.get("utility-panel"),nav=name=>h.nodes.get("utility-panel")&&[...h.document.querySelectorAll(".nav")].find(item=>item.dataset.tab===name);
  assert.equal(h.nodes.get("main-workspace").dataset.scope,"dark-blue");
  h.run("tab('jobs')");
  assert.equal(panel.dataset.scope,"light-blue");
  assert.equal(nav("jobs").dataset.scope,"light-blue");assert.equal(nav("memory").dataset.scope,undefined);
  h.run("tab('game')");
  assert.equal(panel.dataset.scope,"dark-gray");
  assert.equal(nav("game").dataset.scope,"dark-gray");
  h.run("tab('jobs')");assert.equal(panel.dataset.scope,"light-blue");
  h.run("tab('memory')");
  assert.equal(panel.dataset.scope,undefined);assert.equal(nav("jobs").dataset.scope,undefined);
  h.run("tab('settings')");
  const selects=h.nodes.get("settings-body").querySelector(".section-styles").querySelectorAll("select");
  assert.equal(selects.length,6);  // 0.1.89: Conexiones lives in Ajustes and takes its style.
  assert.equal(JSON.stringify(selects.map(select=>select.value)),JSON.stringify(["dark-blue","","","light-blue","dark-gray",""]));
  assert.equal(selects[0].children.length,7);
  selects[2].value="light-green";selects[2].onchange();
  assert.equal(h.read("appearance().scope('memory')"),"light-green");
  await tick();
  assert.equal(JSON.stringify(sent.at(-1).sections),JSON.stringify({jobs:"light-blue",game:"dark-gray",mesa:"dark-blue",memory:"light-green"}));
  h.nodes.get("settings-body").querySelectorAll("button").find(button=>button.textContent==="Todo con el mismo estilo").click();
  assert.equal(JSON.stringify(h.read("appearance().current().sections")),"{}");
  assert.equal(h.nodes.get("main-workspace").dataset.scope,undefined);
});
test("a newer style from the phone is adopted and an older one is ignored", async ()=>{
  const h=harness();
  h.run("appearance().set({theme:'dark'}, '2026-11-27T10:00:00+00:00')");
  assert.equal(h.read("appearance().adopt({theme:'light',accent:'blue',sections:{jobs:'light-blue'},updated_at:'2026-11-27T09:00:00+00:00'})"),false);
  assert.equal(h.read("appearance().adopt({theme:'light',accent:'blue',sections:{jobs:'light-blue'},updated_at:'2026-11-27T11:00:00+00:00'})"),true);
  assert.equal(h.read("appearance().current().theme"),"light");assert.equal(h.read("appearance().scope('jobs')"),"light-blue");
});
test("Ajustes · Celular turns the phone on and walks through Google Apps Script", async ()=>{
  const h=harness();
  let status={active:false,suggested:"G:\\Mi unidad\\Proyectos\\DOBBY-celular",script:"function guardar(){}",version:"0.1.63"};
  h.run("globalThis.copiedForTest=[];navigator.clipboard.writeText=async text=>{copiedForTest.push(text);}");
  const copied=()=>h.read("copiedForTest");
  h.api(async (url,data)=>{
    if(url==="/api/mobile/status")return status;
    if(url==="/api/mobile/activate"){status={...status,active:true,found:true,folder:data.folder,last_export:"2026-11-27T10:00:00+00:00",applied:0,url:null};return status;}
    if(url==="/api/mobile/url"){status={...status,url:data.url};return status;}
    if(url==="/api/mobile/chats"){status={...status,share_chats:data.on};return status;}
    return {items:[]};
  });
  h.run("tab('settings')");await tick();await tick();
  const body=h.nodes.get("settings-body"),button=label=>body.querySelectorAll("button").find(item=>item.textContent===label);
  assert.match(body.textContent,/Celular/);assert.match(body.textContent,/aunque la PC esté apagada/);
  await button("Activar").click();await tick();
  assert.equal(JSON.stringify(h.apiCalls.find(([url])=>url==="/api/mobile/activate")[1]),JSON.stringify({folder:"G:\\Mi unidad\\Proyectos\\DOBBY-celular"}));
  assert.match(body.textContent,/La PC dejó sus datos/);assert.match(body.textContent,/Solo yo/);
  await button("Copiar el código").click();await tick();
  assert.equal(JSON.stringify(copied()),JSON.stringify(["function guardar(){}"]));
  const url=body.querySelectorAll("input").find(input=>(input.placeholder||"").includes("script.google.com"));
  url.value="https://script.google.com/macros/s/AKfy/exec";await button("Guardar dirección").click();await tick();
  assert.equal(body.querySelectorAll("a").some(link=>link.href==="https://script.google.com/macros/s/AKfy/exec"),true);
  assert.match(body.textContent,/aistudio\.google\.com/);assert.match(body.textContent,/conectarse a un servicio externo/);
  assert.match(body.textContent,/Todavía no llegan recados/);
  status={...status,restart:"0.1.99",recados:{pending:2,answered:3,last:"2026-11-27T10:05:00+00:00"}};
  h.run("tab('mesa')");h.run("tab('settings')");await tick();await tick();
  assert.match(h.nodes.get("settings-body").textContent,/2 recados del celular esperando respuesta/);
  assert.match(h.nodes.get("settings-body").textContent,/la 0\.1\.99 ya está guardada: reinicia DOBBY/);
  const share=h.nodes.get("settings-body").querySelectorAll("input").find(input=>input.type==="checkbox");
  assert.equal(share.checked,true);
  share.checked=false;await share.onchange();await tick();
  assert.equal(JSON.stringify(h.apiCalls.find(([url])=>url==="/api/mobile/chats")[1]),JSON.stringify({on:false}));
});
test("Ajustes · Celular walks through your own app: files for GitHub, its address and the Google code version 3", async ()=>{
  const h=harness();
  let status={active:true,found:true,folder:"G:\\Mi unidad\\DOBBY-celular",script:"var APP_WEB = '';",version:"0.1.73",applied:0,url:null,own_app:null};
  h.run("globalThis.copiedForTest=[];navigator.clipboard.writeText=async text=>{copiedForTest.push(text);}");
  h.api(async (url,data)=>{
    if(url==="/api/mobile/status")return status;
    if(url==="/api/mobile/own-app/build")return {folder:"C:\\Users\\ana\\Projects\\dobby-celular-web",files:["index.html","sw.js"],version:"0.1.73"};
    if(url==="/api/mobile/own-app"){status={...status,own_app:data.url,script:"var APP_WEB = '"+data.url+"';"};return status;}
    return {items:[]};
  });
  h.run("tab('settings')");await tick();await tick();
  const body=h.nodes.get("settings-body"),button=label=>body.querySelectorAll("button").find(item=>item.textContent===label);
  assert.match(body.textContent,/Tu propia app \(recomendada\)/);assert.match(body.textContent,/Cualquier persona/);assert.match(body.textContent,/crearLlave/);
  await button("Preparar los archivos").click();await tick();
  assert.match(body.textContent,/Archivos de la versión 0\.1\.73 en: C:\\Users\\ana\\Projects\\dobby-celular-web/);
  const url=body.querySelectorAll("input").find(input=>(input.placeholder||"").includes("github.io"));
  url.value="https://carlos.github.io/dobby-celular/";await button("Guardar dirección de tu app").click();await tick();
  assert.equal(JSON.stringify(h.apiCalls.find(([url])=>url==="/api/mobile/own-app")[1]),JSON.stringify({url:"https://carlos.github.io/dobby-celular/"}));
  const fresh=h.nodes.get("settings-body");
  assert.equal(fresh.querySelectorAll("a").some(link=>link.href==="https://carlos.github.io/dobby-celular/"),true);
  await fresh.querySelectorAll("button").find(item=>item.textContent==="Copiar el código (versión 4)").click();await tick();
  assert.equal(JSON.stringify(h.read("copiedForTest")),JSON.stringify(["var APP_WEB = 'https://carlos.github.io/dobby-celular/';"]));
});
test("Ajustes comes in tabs, remembers the last one and searches all of them at once", async ()=>{
  const h=harness();
  h.api(async url=>url==="/api/mobile/status"?{active:true,found:true,folder:"G:\\Mi unidad\\DOBBY-celular",script:"var APP_WEB = '';",version:"0.1.74",applied:0,url:null,own_app:null,muse:{on:true}}:{items:[]});
  h.run("tab('settings')");await tick();await tick();
  const panel=name=>h.nodes.get("settings-tab-btn-"+name)&&h.document.querySelectorAll(".settings-panel").find(item=>item.dataset.settingsPanel===name);
  const shown=()=>["look","phone","notices","dobby","jobs"].filter(name=>!panel(name).hidden);
  const tabButton=name=>h.nodes.get("settings-tab-btn-"+name);
  assert.deepEqual(shown(),["look"]);
  assert.match(panel("look").textContent,/Apariencia/);assert.match(panel("phone").textContent,/Tu propia app/);
  assert.match(panel("notices").textContent,/Muse y WhatsApp/);assert.match(panel("dobby").textContent,/Dónde está Dobby.*Ventana/s);
  assert.match(panel("jobs").textContent,/claves de Adzuna, Reed y LinkedIn/);
  // A tab, the arrows, and it is remembered for next time.
  tabButton("phone").click();
  assert.deepEqual(shown(),["phone"]);assert.equal(tabButton("phone").getAttribute("aria-selected"),"true");assert.equal(tabButton("look").getAttribute("aria-selected"),"false");
  tabButton("phone").dispatchEvent({type:"keydown",key:"ArrowRight",preventDefault(){}});
  assert.deepEqual(shown(),["notices"]);assert.equal(h.storage.get("dobby.ajustes.tab"),"notices");
  h.run("renderSettings()");assert.deepEqual(shown(),["notices"],"Drawing Ajustes again keeps the tab");
  // The search looks in every tab; accents and capitals do not matter; the tabs without it fade.
  const search=h.nodes.get("settings-search"),type=text=>{search.value=text;search.dispatchEvent({type:"input"});};
  type("WHATSAPP");assert.deepEqual(shown(),["notices"]);
  type("crearllave");assert.deepEqual(shown(),["phone"]);
  assert.equal(tabButton("look").className.includes("dim"),true);assert.equal(tabButton("phone").className.includes("dim"),false);
  type("linkedin client");assert.deepEqual(shown(),["jobs"]);assert.equal(h.nodes.get("jobs-keys-box").open,true);
  type("tema color");assert.deepEqual(shown(),["look"]);
  type("dónde");assert.deepEqual(shown(),["dobby"]);
  type("zzzz");assert.deepEqual(shown(),[]);
  assert.equal(h.nodes.get("settings-search-empty").hidden,false);assert.match(h.nodes.get("settings-search-empty").textContent,/Nada en Ajustes dice «zzzz»/);
  let stopped=false;search.dispatchEvent({type:"keydown",key:"Escape",preventDefault(){},stopPropagation(){stopped=true;}});
  assert.equal(stopped,true);assert.equal(search.value,"");assert.deepEqual(shown(),["notices"]);assert.equal(h.nodes.get("settings-search-empty").hidden,true);
  assert.equal(tabButton("look").className.includes("dim"),false);
  // Buttons elsewhere open the right tab: Empleo's keys and Avisos → WhatsApp.
  type("tema");h.nodes.get("jobs-open-keys").click();
  assert.deepEqual(shown(),["jobs"]);assert.equal(search.value,"");assert.equal(h.nodes.get("jobs-keys-box").open,true);
  h.nodes.get("notices-whatsapp").click();await tick();await tick();
  assert.deepEqual(shown(),["notices"]);
});
test("theme.js applies the saved choice before the page and follows Windows in Auto",()=>{
  const attributes={},storage=new Map([["dobby.theme","auto"],["dobby.accent","gray"]]),changes=[];
  const media={matches:true,listeners:[],addEventListener(type,fn){this.listeners.push(fn);}};
  const root={setAttribute:(name,value)=>{attributes[name]=value;},removeAttribute:name=>{delete attributes[name];}};
  const bar={content:"",setAttribute(name,value){this[name]=value;}};
  const context=vm.createContext({document:{documentElement:root,getElementById:id=>id==="theme-color"?bar:null},localStorage:{getItem:key=>storage.get(key)??null,setItem:(key,value)=>storage.set(key,value)},matchMedia:()=>media});
  context.window=context;
  vm.runInContext(fs.readFileSync(path.join(staticDir,"theme.js"),"utf8"),context);
  assert.deepEqual({...attributes},{"data-theme":"light","data-accent":"gray"});
  assert.equal(bar.content,"#f7f8f8");  // The window's title bar follows the page.
  media.matches=false;media.listeners[0]();
  assert.equal(attributes["data-theme"],"dark");assert.equal(bar.content,"#141516");
  context.dobbyTheme.onChange(choice=>changes.push(choice.accent));
  context.dobbyTheme.set({theme:"light",accent:"green"});
  assert.deepEqual({...attributes},{"data-theme":"light"});assert.deepEqual(changes,["green"]);
  assert.equal(storage.get("dobby.theme"),"light");
  context.dobbyTheme.set({theme:"rosa"});assert.equal(storage.get("dobby.theme"),"light");
});

test("ChatGPT y Claude in Chats: reminder, search, review proposals and their own action route", async () => {
  const h = harness();
  const review = {id:"rev-1", status:"done", provider:"Claude", model:"claude-sonnet", chats:2, created_at:"2026-11-26T18:00:00Z", summary:"Habló de Rhythm Runner.",
    message:null, usage:{totalTokens:7300}, actions:[{id:"1", kind:"nota_proyecto", label:"Nota de proyecto", status:"proposed", auto:false, title:"Combo musical",
      body:"Cuatro carriles.", project:"Rhythm Runner", source:"ChatGPT · Juego de ritmo · 2026-11-16"}]};
  const state = {counts:{ChatGPT:2, Claude:1}, files:[{name:"chatgpt.zip", provider:"ChatGPT", status:"ok", added:2, changed:0, total:2}], pending:{chats:0, messages:0},
    folder:"C:\\Users\\ana\\Downloads", watch:true, folder_found:true, scanning:false, reviewing:false, progress:"",
    reminder:{providers:[{name:"Claude", link:"https://claude.ai/settings", steps:"Ajustes → Privacidad → Exportar datos"}]},
    links:[], budget:"Una revisión automática al mes.", review};
  h.api(async (url, payload) => {
    if (url === "/api/imports") return state;
    if (url.startsWith("/api/imports/search")) return {items:[{provider:"Claude", id:"cl-1", title:"Código de DOBBY", date:"2026-11-17", matched:2, words:2, who:"{{owner}}", snippet:"modo claro"}]};
    if (url === "/api/imports/action") { assert.deepEqual(JSON.parse(JSON.stringify(payload)), {review_id:"rev-1", action_id:"1", choice:"do"}); return {review:{...review, actions:[{...review.actions[0], status:"done"}]}}; }
    if (url === "/api/imports/review") { assert.deepEqual(JSON.parse(JSON.stringify(payload.chats)), [["Claude", "cl-1"]]); return {started:true}; }
    throw new Error("inesperado " + url);
  });
  await h.run("refreshImports()");
  const body = h.nodes.get("imports-body");
  assert.equal(h.nodes.get("imports-reminder-open").hidden, false);
  assert.match(h.nodes.get("imports-summary").textContent, /3 chats · 1 propuesta · toca exportar/);
  assert.match(body.textContent, /Toca exportar tus chats de este mes/);
  assert.equal(body.querySelector("a").href, "https://claude.ai/settings");
  assert.match(body.textContent, /Última revisión: .* · lista · Claude · claude-sonnet · 2 chats · 7,300 tokens/);
  assert.match(body.textContent, /De: ChatGPT · Juego de ritmo · 2026-11-16/);
  assert.match(body.textContent, /Proyecto: Rhythm Runner/);
  await body.querySelector(".dobby-action-buttons").querySelector("button").click();
  await new Promise(resolve => setImmediate(resolve));
  assert.match(h.nodes.get("imports-body").textContent, /Guardada en el proyecto/);
  const form = h.nodes.get("imports-body").querySelector("form"); form.querySelector("input").value = "codigo";
  await form.onsubmit({preventDefault() {}});
  const hit = h.nodes.get("imports-body").querySelector(".imports-hit");
  assert.match(hit.textContent, /Claude · Código de DOBBY · 2026-11-17 · 2 de 2 palabras/);
  const choose = hit.querySelector("input"); choose.checked = true; choose.onchange();
  const button = h.nodes.get("imports-body").querySelectorAll("button").find(item => /Revisar los elegidos/.test(item.textContent));
  assert.equal(button.textContent, "Revisar los elegidos con IA (1)");
  await button.click();
  assert.equal(h.apiCalls.filter(([url]) => url === "/api/imports/review").length, 1);
});
test("an answer that used the imported chats says which ones", () => {
  const h = harness();
  h.run(`openMessageInfo({model:"gpt-6.1-sol", imported_chats:[{provider:"ChatGPT", title:"Juego de ritmo", date:"2026-11-15"}]})`);
  const text = h.nodes.get("message-info-content").textContent;
  assert.match(text, /Tus chats de ChatGPT y Claude · 1/);
  assert.match(text, /ChatGPT · Juego de ritmo · 2026-11-15/);
});

test("the memory tree starts close up with the main branches and opens side by side", () => {
  const h = harness();
  h.run(`notes=[{id:1,title:'Uno',body:'Texto',approved:true,category:'proyectos',subgroup:'DOBBY'},{id:2,title:'Dos',body:'Rhythm',approved:false,category:'proyectos',subgroup:'Juegos'},{id:3,title:'Tres',body:'CV',approved:true,category:'trabajo'}];renderMemory()`);
  h.nodes.get("memory-view-tree").onclick();
  assert.equal(h.nodes.get("memory-tree-dialog").open, true);
  const shown = () => JSON.parse(h.run(`JSON.stringify([...tree.elements.keys()])`));
  assert.deepEqual(shown(), ["root", "c:trabajo", "c:escuela", "c:vida_personal", "c:proyectos", "c:otros"], "Only the centre and the five branches at first");
  h.run(`treeActivate("c:proyectos")`);
  assert.deepEqual(shown().filter(key => key.startsWith("g:")), ["g:proyectos:dobby", "g:proyectos:juegos"]);
  h.run(`treeActivate("g:proyectos:juegos")`);
  assert.ok(shown().includes("n:2"));
  assert.match(h.run(`tree.elements.get("n:2").getAttribute ? tree.elements.get("n:2").attributes.class : ""`), /tree-draft/, "A draft is a hollow leaf");
  h.run(`treeActivate("n:2")`);
  assert.equal(h.nodes.get("note-dialog").open, true, "A leaf opens its memory");
  h.run(`treeActivate("c:proyectos")`);
  assert.equal(shown().some(key => key.startsWith("g:proyectos") || key === "n:2"), false, "Closing a branch closes what hangs from it");
  h.nodes.get("memory-tree-search").value = "rhythm"; h.nodes.get("memory-tree-search").oninput();
  assert.ok(shown().includes("n:2"), "The search opens the way to what it finds");
});
test("a circle of the memory tree can be dragged and the place is kept", () => {
  const h = harness();
  h.run(`notes=[{id:1,title:'Uno',body:'Texto',approved:true,category:'proyectos',subgroup:'DOBBY'}];renderMemory()`);
  h.nodes.get("memory-view-tree").onclick();
  const before = JSON.parse(h.run(`JSON.stringify(tree.points.get("c:proyectos"))`));
  h.run(`startTreeGesture({button:0,clientX:100,clientY:100,stopPropagation(){}}, "c:proyectos"); moveTreeGesture({clientX:180,clientY:140}); endTreeGesture()`);
  const after = JSON.parse(h.run(`JSON.stringify(tree.points.get("c:proyectos"))`)), k = h.run(`tree.view.k`);
  assert.ok(Math.abs(after.x - before.x - 80 / k) < 0.5 && Math.abs(after.y - before.y - 40 / k) < 0.5);
  assert.match(h.storage.get("dobby.memory-tree.v1"), /c:proyectos/);
  assert.equal(h.nodes.get("note-dialog").open, false, "Dragging is not a click");
  h.nodes.get("memory-tree-reset").onclick();
  assert.deepEqual(JSON.parse(h.run(`JSON.stringify(tree.points.get("c:proyectos"))`)), before);
  h.run(`const k0 = tree.view.k; zoomTree(2); globalThis.zoomed = tree.view.k / k0`);
  assert.ok(Math.abs(h.run(`zoomed`) - 2) < 1e-6);
});
test("an answer that searched the internet says why and what it searched", () => {
  const h = harness();
  h.run(`openMessageInfo({model:"gpt-6.1-sol", web:{reason:"lo pediste", searches:2, queries:["Meta Muse"], missing:null}})`);
  const text = h.nodes.get("message-info-content").textContent;
  assert.match(text, /Búsqueda en internet · 2/);
  assert.match(text, /Necesitaba internet porque lo pediste\./);
  assert.match(text, /Buscó: Meta Muse/);
  h.run(`openMessageInfo({model:"claude", web:{reason:"lo pediste", searches:0, queries:[], missing:"a ChatGPT le queda menos del 10 %"}})`);
  assert.match(h.nodes.get("message-info-content").textContent, /Internet · sin búsqueda.*No se buscó: a ChatGPT le queda menos del 10 %/s);
});
test("an image ChatGPT made shows under its answer and its details say so", () => {
  const h = harness();
  h.run(`openMessageInfo({model:"gpt-6.1-sol", image:{made:1, revised_prompt:"Un elfo con laptop", missing:null}})`);
  assert.match(h.nodes.get("message-info-content").textContent, /Imagen creada · 1.*Un elfo con laptop/s);
  h.run(`openMessageInfo({model:"claude", image:{made:0, revised_prompt:null, missing:"a ChatGPT le queda menos del 10 %"}})`);
  assert.match(h.nodes.get("message-info-content").textContent, /Imagen · no se creó.*menos del 10 %/s);
});
test("Conexiones lists each connection's tools with switches and the ones for later", async () => {
  const h = harness();
  const board = {connections: [{provider: "ChatGPT", program: "Codex", features: [
    {id: "web_chat", name: "Buscar en internet", where: "chat", state: "switch", on: true, default: true, changed: false, program: "web_search"},
    {id: "apps", name: "Apps y plugins", where: "chat", state: "later", on: false, default: false, changed: false, later: "Falta conectarlos a DOBBY."}]},
    {provider: "DOBBY", program: "Auto", features: [{id: "auto_web", name: "Detectar cuándo hace falta internet", where: "auto", state: "switch", on: true, default: true, changed: false}]}]};
  h.api(async (url, data) => {
    if (url === "/api/connections/tools" && data) { board.connections[0].features[0] = {...board.connections[0].features[0], on: data.enabled, changed: true}; return board; }
    return board;
  });
  h.run(`state.diagnostics = {...(state.diagnostics || {}), providers: [{name: "ChatGPT"}]}`);
  await h.run(`loadToolBoard()`);
  const text = h.nodes.get("connection-list").textContent;
  assert.match(text, /Herramientas · 1 encendida/);
  assert.match(text, /Todavía no: Falta conectarlos a DOBBY\./);
  assert.match(text, /Decisiones de Auto · 1 encendida/);
  const all = node => [node, ...node.children.flatMap(all)];
  const toggle = all(h.nodes.get("connection-list")).find(node => node.attributes.role === "switch");
  toggle.checked = false; await toggle.onchange();
  assert.deepEqual(JSON.parse(JSON.stringify(h.apiCalls.at(-1))), ["/api/connections/tools", {provider: "ChatGPT", feature: "web_chat", enabled: false}]);
  assert.match(h.nodes.get("connection-list").textContent, /1 cambiada por ti.*Volver a lo predeterminado/s);
});
test("an answer can be rated with one tap and say where it should have gone", async () => {
  const h = harness();
  h.run(`projectId = 1`);
  h.api(async (url, data) => ({message_id: data.message_id, rating: data.rating ? {value: data.rating, should_be: data.should_be} : null}));
  const row = h.run(`globalThis.rated = {id: "m1", role: "assistant", rating: null}; ratingRow(globalThis.rated)`);
  const holder = h.run(`document.createElement("div")`); holder.append(row);
  await row.children[1].onclick();
  assert.deepEqual(JSON.parse(JSON.stringify(h.apiCalls.at(-1))), ["/api/chat/rating", {project_id: 1, message_id: "m1", rating: "down", should_be: null}]);
  assert.equal(h.run(`globalThis.rated.rating.value`), "down");
  const again = h.run(`ratingRow(globalThis.rated)`);
  assert.match(again.textContent, /¿Debió ir a…\?ChatGPTClaudeGeminiDaba igual/);
});
test("the quota cap of one message goes with the draft and shows on the settings button", () => {
  const h = harness();
  assert.equal(h.run(`"budget_percent" in draftForSend()`), false, "No cap by default");
  h.nodes.get("budget").value = "10"; h.nodes.get("budget").oninput();
  assert.equal(h.nodes.get("budget-value").textContent, "10 %");
  assert.equal(h.run(`draftForSend().budget_percent`), 10);
  assert.match(h.nodes.get("configuration-summary").textContent, /tope 10 %/);
});

test("Ajustes offers to install DOBBY as an app, by the browser's own prompt or a normal browser tab",async()=>{
  const h=harness();h.api(async url=>url==="/api/desktop/open-in-browser"?{opened:true}:jobsState());
  await h.run("tab('settings')");
  const body=h.nodes.get("settings-body");
  assert.match(body.textContent,/Ventana/);assert.match(body.textContent,/como app de Chrome o Edge/);
  const open=body.querySelectorAll("button").find(button=>button.textContent==="Abrir en el navegador para instalar");
  await open.onclick();
  assert.ok(h.apiCalls.some(([url])=>url==="/api/desktop/open-in-browser"));
  assert.match(body.textContent,/Se abrió DOBBY en tu navegador/);
  let prompted=0;
  h.dispatchWindow({type:"beforeinstallprompt",preventDefault(){},prompt:async()=>{prompted++;},userChoice:Promise.resolve({outcome:"accepted"})});
  const install=body.querySelectorAll("button").find(button=>button.textContent==="Instalar DOBBY como app");
  await install.onclick();
  assert.equal(prompted,1);assert.match(body.textContent,/Instalado/);
});

test("the old app window is not mistaken for an installed DOBBY",async()=>{
  const h=harness();h.api(async()=>jobsState());
  h.run('globalThis.matchMedia=query=>({matches:query==="(display-mode: standalone)"})');
  await h.run("tab('settings')");
  const body=h.nodes.get("settings-body");
  assert.doesNotMatch(body.textContent,/está instalado como app/);
  assert.ok(body.querySelectorAll("button").some(button=>button.textContent==="Abrir en el navegador para instalar"));
  h.run('globalThis.matchMedia=query=>({matches:query==="(display-mode: window-controls-overlay)"})');
  await h.run("renderSettings()");
  assert.match(body.textContent,/está instalado como app/);
});

test("Reabrir ahora restarts DOBBY without another window and reloads when the new one answers",async()=>{
  const h=harness();let restarted=false;
  h.api(async url=>{
    if(url==="/api/desktop/reopen"){restarted=true;return {reopening:true};}
    return appVersion(restarted?{}:{server_current:false,installed:{version:"0.1.0",backend_build:"c".repeat(64),ui_build:"a".repeat(64)}});
  });
  h.run('globalThis.location={search:"",reload(){globalThis.reloaded=true;}}');
  await h.run("openAppVersion()");await tick();
  const button=h.nodes.get("version-reopen");
  assert.equal(button.hidden,false);assert.equal(h.nodes.get("app-version-state").textContent,"Reabrir DOBBY");
  const done=button.onclick();await tick();
  assert.ok(h.apiCalls.some(([url])=>url==="/api/desktop/reopen"));
  assert.match(h.nodes.get("version-action").textContent,/Reabriendo/);assert.equal(button.disabled,true);
  h.timers.filter(timer=>timer.delay===1500).at(-1).fn();await done;
  assert.equal(h.read("globalThis.reloaded"),true);
});

test("inside its own window Ajustes says so; outside it offers to install the own window first",async()=>{
  const h=harness();h.api(async url=>url==="/api/desktop/install-window"?{opened:true}:jobsState());
  await h.run("tab('settings')");
  const body=h.nodes.get("settings-body"),buttons=()=>body.querySelectorAll("button").map(button=>button.textContent);
  assert.equal(buttons()[buttons().indexOf("Instalar ventana propia")],"Instalar ventana propia");
  await body.querySelectorAll("button").find(button=>button.textContent==="Instalar ventana propia").onclick();
  assert.ok(h.apiCalls.some(([url])=>url==="/api/desktop/install-window"));assert.match(body.textContent,/ventana negra/);
  h.run("globalThis.pywebview={api:{}}");await h.run("renderSettings()");
  assert.match(body.textContent,/su propia ventana de Windows/);assert.equal(buttons().includes("Instalar ventana propia"),false);
  await body.querySelectorAll("button").find(button=>button.textContent==="Abrir en Chrome").onclick();
  const browser=h.apiCalls.filter(([url])=>url==="/api/desktop/open-in-browser").at(-1);
  assert.deepEqual(JSON.parse(JSON.stringify(browser[1])),{});  // Just DOBBY in the browser, not the install page.
  await body.querySelectorAll("button").find(button=>button.textContent==="Poner el icono de DOBBY en el escritorio").onclick();
  assert.ok(h.apiCalls.some(([url])=>url==="/api/desktop/shortcut"));assert.match(body.textContent,/abre esta ventana/);
});

test("when the own window is installed Ajustes opens it, and says why if it cannot",async()=>{
  const h=harness();let fail=false;
  h.api(async url=>{
    if(url==="/api/desktop/window")return {windows:true,installed:true,open:false};
    if(url==="/api/desktop/open-window"){if(fail)throw new Error("La ventana propia no se pudo abrir. Falta WebView2.");return {opened:true};}
    return jobsState();
  });
  await h.run("tab('settings')");await tick();await tick();
  const body=h.nodes.get("settings-body"),find=label=>body.querySelectorAll("button").find(button=>button.textContent===label);
  assert.match(body.textContent,/Ventana propia: instalada/);
  await find("Abrir ventana propia").onclick();
  assert.match(body.textContent,/se abrió la ventana propia/);
  fail=true;await find("Abrir ventana propia").onclick();
  assert.match(body.textContent,/Falta WebView2/);
});

test("in its own window DOBBY draws its title bar: menu, side bar, back/forward, where you are, Nueva and window buttons",async()=>{
  const h=harness(),calls=[];h.api(async()=>jobsState());
  h.run(`globalThis.pywebview={api:{minimize(){globalThis.windowCalls.push("min")},toggle_maximize(){globalThis.windowCalls.push("max");return true},close(){globalThis.windowCalls.push("close")},maximized(){return false},resize_to(w,h,e){globalThis.windowCalls.push("resize:"+e)}}};globalThis.windowCalls=[];setupOwnWindow()`);
  const bar=h.nodes.get("window-bar");
  assert.equal(bar.hidden,false);assert.ok(h.document.body.classList.contains("own-window"));
  assert.ok(bar.contains(h.nodes.get("new-chat")));assert.ok(bar.contains(h.nodes.get("project")));
  assert.match(bar.querySelector("#window-conversation").textContent,/Nueva conversación/);
  bar.querySelector("#window-minimize").click();await bar.querySelector("#window-maximize").onclick();bar.querySelector("#window-close").click();
  assert.deepEqual(h.read("globalThis.windowCalls"),["min","max","close"]);assert.equal(bar.querySelector("#window-maximize").title,"Restaurar");
  // Side bar
  bar.querySelector("#window-rail").click();assert.ok(h.document.body.classList.contains("rail-hidden"));
  bar.querySelector("#window-rail").click();assert.equal(h.document.body.classList.contains("rail-hidden"),false);
  // Back and forward between panels
  assert.equal(bar.querySelector("#window-back").disabled,true);
  h.run("tab('memory')");h.run("tab('settings')");
  await bar.querySelector("#window-back").onclick();assert.equal(h.nodes.get("utility-panel").dataset.tab,"memory");
  await bar.querySelector("#window-forward").onclick();assert.equal(h.nodes.get("utility-panel").dataset.tab,"settings");
  // Menu: Ayuda → Ayuda de DOBBY
  bar.querySelector("#window-menu-button").click();
  const menu=h.nodes.get("window-menu");assert.equal(menu.hidden,false);assert.match(menu.textContent,/Archivo.*Editar.*Ver.*Ayuda/);
  await menu.querySelectorAll("button").find(item=>item.textContent==="Ayuda de DOBBY").onclick();
  assert.equal(menu.hidden,true);assert.equal(h.nodes.get("utility-panel").dataset.tab,"help");
});

test("outside its own window there is no custom title bar",()=>{
  const h=harness();h.run("setupOwnWindow()");
  assert.equal(h.nodes.get("window-bar").hidden,true);assert.equal(h.document.body.classList.contains("own-window"),false);
});

test("projects inside projects: only the top ones on the home page, the classes inside the master's page, a dialog that puts a new one inside",async()=>{
  const h=harness();
  const projects=[{id:4,name:"Sin proyecto",kind:"general",pinned:0,path:"Sin proyecto",depth:0},
    {id:5,name:"Maestría",goal:"Terminar la maestría.",kind:"",pinned:0,parent_id:null,path:"Maestría",depth:0,default_mode:"mode:1",start_mode:"mode:1"},
    {id:6,name:"Estadística",goal:"Aprobar Estadística.",kind:"",pinned:1,parent_id:5,path:"Maestría › Estadística",depth:1,default_mode:"",start_mode:"mode:1"},
    {id:7,name:"Finanzas",goal:"Aprobar Finanzas.",kind:"",pinned:0,parent_id:5,path:"Maestría › Finanzas",depth:1,default_mode:"mode:2",start_mode:"mode:2"},
    {id:8,name:"Regresión",goal:"Tema 3.",kind:"",pinned:0,parent_id:6,path:"Maestría › Estadística › Regresión",depth:2,default_mode:"",start_mode:"mode:1"}];
  const modes=[{id:1,name:"Aprender",icon:"📚",rules:"Solo pistas."},{id:2,name:"Harto",icon:"😤",rules:"Dámelo de una."}];
  h.api(async(url,data)=>{
    if(url.startsWith("/api/chat/conversations"))return {items:[]};
    if(url.startsWith("/api/chat/history"))return {conversation_id:null,items:[]};
    if(url==="/api/projects")return {id:9};
    if(url==="/api/state")return {projects,custom_modes:modes,modes:["Automático"],providers:["Automático"]};
    return {items:[]};
  });
  h.run(`state={projects:${JSON.stringify(projects)},custom_modes:${JSON.stringify(modes)}};renderPersonaOptions();populateProjects(4)`);
  const select=h.nodes.get("project");
  assert.ok(select.children.some(option=>option.textContent==="★ Maestría › Estadística"),"A starred class shows where it is");
  await h.run("tab('history')");await tick();
  const list=h.nodes.get("history-list"),names=()=>list.querySelectorAll(".chats-project-name").map(node=>node.textContent);
  assert.deepEqual(names(),["Maestría"]);assert.match(list.querySelector(".chats-project").textContent,/Maestría2 dentroTerminar la maestría\./);
  await list.querySelector(".chats-project-open").onclick();
  assert.deepEqual(names(),["Estadística","Finanzas"],"The master's page lists its classes, starred first");
  assert.match(list.textContent,/Dentro de Maestría/);
  assert.match(list.querySelector(".chats-project").textContent,/Estadística1 dentro/);
  const startsIn=list.querySelector(".project-mode").querySelector("select");
  assert.deepEqual(startsIn.children.map(option=>option.textContent),["Normal","📚 Aprender","😤 Harto"]);assert.equal(startsIn.value,"mode:1");
  // A class's page: back to the master, where it is, and «same as the master» as its start.
  await list.querySelectorAll(".chats-project-open").find(button=>button.textContent.includes("Estadística")).onclick();
  assert.match(list.querySelector(".chats-back").textContent,/‹ Maestría/);
  assert.match(list.querySelector(".project-head-path").textContent,/^Maestría ›$/);
  assert.equal(list.querySelector(".project-mode").querySelector("select").children[0].textContent,"Igual que «Maestría» (📚 Aprender)");
  assert.equal(list.querySelector(".project-mode").querySelector("select").value,"");
  // «＋ Proyecto dentro» opens the dialog with the class as the place; a third level has no room for a fourth.
  list.querySelectorAll("button").find(button=>button.textContent==="＋ Proyecto dentro").click();
  assert.equal(h.nodes.get("new-parent").value,"6");assert.match(h.nodes.get("project-heading").textContent,/dentro de «Estadística»/);
  const places=h.nodes.get("new-parent").children.map(option=>option.textContent);
  assert.deepEqual(places,["Arriba de todo (no va dentro de otro)","Maestría","Maestría › Estadística","Maestría › Finanzas"],"Regresión is already 3 levels deep");
  h.nodes.get("new-name").value="Muestreo";h.nodes.get("new-goal").value="Tema 4.";
  await h.nodes.get("project-form").onsubmit({preventDefault(){}});
  assert.equal(JSON.stringify(h.apiCalls.find(([url])=>url==="/api/projects")[1]),JSON.stringify({name:"Muestreo",goal:"Tema 4.",parent_id:6}));
  await h.run("openProjectPage(8)");await tick();
  assert.equal(list.querySelectorAll("button").some(button=>button.textContent==="＋ Proyecto dentro"),false);
  // Moving Maestría: never inside itself or its own, and only where its 3 levels fit.
  h.run("parentOptions($('knowledge-project-parent'),null,5)");
  assert.deepEqual(h.nodes.get("knowledge-project-parent").children.map(option=>option.textContent),["Arriba de todo (no va dentro de otro)"]);
});
test("your modes: in Tu modo (beside Normal / {{free_mode}}), sent with the message, chosen by the project on entering, and made in Ajustes → Modos",async()=>{
  const h=harness();
  const projects=[{id:4,name:"Sin proyecto",kind:"general",pinned:0,path:"Sin proyecto",depth:0,start_mode:""},
    {id:5,name:"Maestría",goal:"Terminar la maestría.",kind:"",pinned:1,parent_id:null,path:"Maestría",depth:0,default_mode:"mode:1",start_mode:"mode:1"}];
  let modes=[{id:1,name:"Aprender",icon:"📚",rules:"Solo pistas."},{id:2,name:"Harto",icon:"😤",rules:"Dámelo de una."}];
  h.api(async(url,data)=>{
    if(url.startsWith("/api/notes")||url.startsWith("/api/history"))return {items:[]};
    if(url.startsWith("/api/chat/conversations"))return {items:[]};
    if(url.startsWith("/api/chat/history"))return {conversation_id:null,items:[]};
    if(url==="/api/modes"){modes=[...modes,{id:3,name:data.name,icon:data.icon,rules:data.rules}];return modes[2];}
    if(url==="/api/modes/delete"){modes=modes.filter(mode=>mode.id!==data.id);return {id:data.id,deleted:true,projects:0};}
    if(url==="/api/state")return {projects,custom_modes:modes,modes:["Automático"],providers:["Automático"]};
    if(url==="/api/mobile/status")return {active:false};
    return {items:[]};
  });
  h.run(`state={projects:${JSON.stringify(projects)},custom_modes:${JSON.stringify(modes)}};renderPersonaOptions();populateProjects(4)`);
  const persona=h.nodes.get("persona"),study=h.nodes.get("study-mode"),labels=()=>study.children.map(option=>option.textContent);
  // 0.1.104: two selectors. Modo de DOBBY is Normal or free mode; Tu modo is none or one of yours.
  assert.deepEqual(persona.children.map(option=>option.textContent),["Normal","{{free_mode}}"]);
  assert.deepEqual(labels(),["Sin modo","📚 Aprender","😤 Harto","＋ Tus modos…"]);
  await h.run("loadProject(false)");assert.equal(persona.value,"normal");assert.equal(study.value,"");
  // Entering Maestría: it starts in Aprender. «Ya me harté»: Harto, and it goes with the message.
  h.nodes.get("project").value="5";await h.nodes.get("project").onchange();
  assert.equal(study.value,"mode:1");assert.equal(h.read("draftForSend().custom_mode"),1);
  study.value="mode:2";study.dispatchEvent({type:"change"});
  assert.equal(study.value,"mode:2");assert.equal(h.read("draftForSend().custom_mode"),2);assert.equal(h.read("draftForSend().persona===undefined"),true);
  // A new chat in the same project keeps Harto; «Sin modo» sends no mode at all.
  await h.run("loadConversation()");assert.equal(study.value,"mode:2");
  study.value="";study.dispatchEvent({type:"change"});assert.equal(h.read("'custom_mode' in draftForSend()"),false);
  // Back to «Sin proyecto»: no mode.
  study.value="mode:2";study.dispatchEvent({type:"change"});
  h.nodes.get("project").value="4";await h.nodes.get("project").onchange();assert.equal(study.value,"");assert.equal(persona.value,"normal");
  // An answer says which mode it used.
  h.run(`messages=[{role:"user",content:"Hola"},{role:"assistant",content:"Pista: mira la derivada.",provider:"ChatGPT",custom_mode:{id:1,name:"Aprender",icon:"📚"}}];renderConversation()`);
  assert.match(h.nodes.get("conversation").textContent,/· 📚 Aprender/);
  // «＋ Tus modos…» opens Ajustes → Modos and keeps the mode as it was.
  study.value="__modes__";study.dispatchEvent({type:"change"});await tick();await tick();
  assert.equal(study.value,"");assert.equal(h.read("settingsTab"),"modes");
  const panel=h.document.querySelectorAll(".settings-panel").find(item=>item.dataset.settingsPanel==="modes");
  assert.equal(panel.hidden,false);assert.match(panel.textContent,/Tus modos/);assert.match(panel.textContent,/📚Aprender/);
  const add=panel.querySelector(".mode-new");
  add.querySelector(".mode-icon-input").value="📝";add.querySelectorAll("input")[1].value="Examen";add.querySelector("textarea").value="Cinco preguntas tipo examen.";
  await add.querySelectorAll("button").find(button=>button.textContent==="Crear modo").onclick();await tick();
  assert.equal(JSON.stringify(h.apiCalls.find(([url])=>url==="/api/modes")[1]),JSON.stringify({name:"Examen",icon:"📝",rules:"Cinco preguntas tipo examen."}));
  assert.ok(labels().includes("📝 Examen"),"A new mode is in the selector at once");
  h.run("globalThis.confirm=()=>true");
  const fresh=h.document.querySelectorAll(".settings-panel").find(item=>item.dataset.settingsPanel==="modes");
  const card=fresh.querySelectorAll(".mode-card").find(item=>item.textContent.includes("Examen"));
  await card.querySelectorAll("button").find(button=>button.textContent==="Borrar").onclick();await tick();
  assert.equal(labels().includes("📝 Examen"),false);
});
test("the top selector starts without project; Chats y proyectos shows the projects first, then the chats without one",async()=>{
  const h=harness();const projects=[{id:4,name:"Sin proyecto",kind:"general",pinned:0},{id:1,name:"DOBBY",goal:"Un cerebro personal.",kind:"",pinned:1},{id:2,name:"Rhythm Runner",goal:"Juego de ritmo.",kind:"",pinned:0},{id:3,name:"History City",kind:"",pinned:0}];
  h.api(async(url,data)=>{
    if(url.startsWith("/api/notes"))return {items:[]};
    if(url.startsWith("/api/history"))return {items:[]};
    if(url==="/api/chat/conversations?project_id=4")return {items:[{id:"c0",title:"Ideas sueltas",updated_at:"2026-11-22T10:00:00Z"}]};
    if(url==="/api/chat/conversations?project_id=2")return {items:[{id:"c2",title:"Combo musical",updated_at:"2026-11-20T10:00:00Z"}]};
    if(url.startsWith("/api/chat/conversations"))return {items:[{id:"c1",title:"Ventana propia",updated_at:"2026-11-21T10:00:00Z"}]};
    if(url.startsWith("/api/chat/history"))return {conversation_id:"c2",items:[]};
    if(url==="/api/projects/pin")return {id:data.id,pinned:data.pinned};
    return {items:[]};
  });
  h.run(`state={projects:${JSON.stringify(projects)}};populateProjects(4)`);
  const select=h.nodes.get("project"),labels=()=>select.children.map(option=>option.textContent);
  assert.deepEqual(labels(),["Sin proyecto","★ DOBBY","──────────","Ver todos los proyectos…","＋ Nuevo proyecto…"]);
  assert.equal(select.value,"4");
  await h.run("loadProject(false)");
  select.value="1";await select.onchange();
  assert.equal(h.read("projectId"),1);assert.equal(h.read("messages.length"),0);  // A new chat linked to DOBBY, not its last one.
  assert.equal(h.apiCalls.some(([url])=>url.startsWith("/api/chat/history")),false);
  await h.run("tab('history')");await tick();
  assert.equal(h.nodes.get("panel-title").textContent,"Chats y proyectos");
  const list=h.nodes.get("history-list");
  const names=list.querySelectorAll(".chats-project-name").map(node=>node.textContent);
  assert.deepEqual(names,["DOBBY","Rhythm Runner","History City"],"Starred first; «Sin proyecto» is not a project");
  assert.match(list.querySelector(".chats-project.current").textContent,/DOBBYEn usoUn cerebro personal\./);
  assert.match(list.textContent,/Chats sin proyecto/);assert.match(list.textContent,/Ideas sueltas/);
  assert.equal(h.nodes.get("imports").hidden,false);
  // Starring Rhythm Runner puts it in the top selector.
  const star=list.querySelectorAll(".chats-project-star").find(button=>button.parentElement.textContent.includes("Rhythm Runner"));
  await star.onclick();assert.ok(labels().includes("★ Rhythm Runner"));
  // Its page: its chats, and a chat of it opens in that project.
  await list.querySelectorAll(".chats-project-open").find(button=>button.textContent.includes("Rhythm Runner")).onclick();
  assert.match(list.textContent,/‹ Proyectos y chats/);assert.match(list.textContent,/Juego de ritmo\./);assert.match(list.textContent,/Combo musical/);
  assert.equal(h.nodes.get("imports").hidden,true);
  await list.querySelector(".conversation-card").onclick();
  assert.equal(h.read("projectId"),2);assert.equal(h.read("conversationId"),"c2");
  // «Ver todos los proyectos…» goes back to the projects; «Nuevo proyecto…» opens the dialog and keeps the project in use.
  select.value="__all__";await select.onchange();await tick();
  assert.equal(h.read("chatsView"),"home");
  select.value="__new__";await select.onchange();
  assert.equal(h.nodes.get("project-dialog").open,true);assert.equal(select.value,"2");
});

test("a project's page starts a new chat there, the way to join a project",async()=>{
  const h=harness();
  h.run(`state={projects:[{id:4,name:"Sin proyecto",kind:"general"},{id:2,name:"Rhythm Runner",goal:"Juego.",kind:""}]};projectId=4;conversationId="old";messages=[]`);
  h.api(async url=>url.startsWith("/api/chat/conversations")||url.startsWith("/api/history")||url.startsWith("/api/notes")?{items:[]}:{items:[]});
  await h.run("openProjectPage(2)");await tick();
  const list=h.nodes.get("history-list");
  assert.match(list.textContent,/Este proyecto todavía no tiene chats/);
  await list.querySelector(".project-new-chat").onclick();
  assert.equal(h.read("projectId"),2);
  assert.equal(h.nodes.get("utility-panel").hidden,true,"Back to the chat to write");
  assert.match(h.nodes.get("toast").textContent,/Chat nuevo en «Rhythm Runner»/);
});

test("the memory tree has a visible Cerrar button",()=>{
  const h=harness(),dialog=h.nodes.get("memory-tree-dialog");dialog.showModal();
  h.nodes.get("memory-tree-close").click();assert.equal(dialog.open,false);
});

// Mascota (0.1.52): its state follows the AI tasks in progress; failures say what failed and what to do.
const mascotOf = h => h.nodes.get("mascot").getAttribute("state");
function chatWith(h, answer) {
  // /api/chat waits for the test; the rest answers like a saved conversation.
  h.api(url => url === "/api/chat/plan" ? Promise.resolve({decision:"ready"}) : url === "/api/chat" ? answer.promise : Promise.resolve(successfulChatApi(url)));
}
function serverError(h, message, extra) {
  return h.run(`Object.assign(new Error(${JSON.stringify(message)}), ${JSON.stringify(extra)})`);
}

test("the mascot appears on opening and, without its images or script, shows the state as text", () => {
  const h = harness();
  assert.equal(mascotOf(h), "appearing");
  assert.equal(h.nodes.get("mascot-dock").classList.contains("text-only"), true, "this test page has no custom elements");
  assert.equal(h.nodes.get("mascot-text").textContent, "Dobby · Apareciendo…");
  h.run("passMascot('appearing')"); h.timers.at(-1).fn();
  assert.equal(mascotOf(h), "idle");
  assert.equal(h.nodes.get("mascot-text").textContent, "Dobby · Esperando instrucciones");
  // With the component but a sprite sheet that does not load, it also falls back to text.
  h.run(`mascot.textOnly=false; $("mascot-dock").classList.remove("text-only");
         globalThis.customElements={get:()=>function DobbyMascota(){}};
         globalThis.Image=class { set src(value) { this.onerror?.(); } };
         initMascot();`);
  assert.equal(h.nodes.get("mascot-dock").classList.contains("text-only"), true);
});

test("a successful task works, celebrates once and goes back to waiting", async () => {
  const h = harness(), answer = deferred(); h.run("stopPassing(); showMascot()");
  chatWith(h, answer); h.nodes.get("task").value = "Mi tarea";
  const sending = h.run("sendMessage()"); await tick();
  assert.equal(mascotOf(h), "working");
  assert.equal(h.nodes.get("mascot-text").textContent, "Dobby · Trabajando…");
  answer.resolve(successfulChatApi("/api/chat")); await sending;
  assert.equal(mascotOf(h), "success");
  const id = h.read("[...mascot.tasks.keys()]");
  assert.deepEqual(id, [], "the task was freed");
  h.timers.filter(timer => timer.delay === 1550 && !timer.cancelled).at(-1).fn();
  assert.equal(mascotOf(h), "idle");
  assert.equal(h.run("taskEnded('ya-terminada','ok')"), null, "an ended task cannot celebrate again");
  assert.equal(mascotOf(h), "idle");
});

test("a failed provider says what failed, what to do and the task id, and frees the task", async () => {
  const h = harness(), answer = deferred(); h.run("stopPassing(); showMascot()");
  chatWith(h, answer); h.nodes.get("task").value = "Programa el juego";
  const sending = h.run("sendMessage()"); await tick();
  answer.reject(serverError(h, "Claude no completó la respuesta. Comprueba tu sesión y los límites de tu plan; no se ha repetido la consulta.",
    {status:503, kind:"provider", provider:"Claude", taskId:"4f9c2a11-0000-4000-8000-000000000000"}));
  await sending;
  assert.equal(mascotOf(h), "idle", "no celebration after a failure");
  assert.equal(h.run("mascot.tasks.size"), 0);
  const card = h.nodes.get("conversation").querySelector(".chat-message.error");
  assert.equal(card.querySelector(".message-meta").textContent, "Claude no pudo completar la tarea.");
  assert.match(card.querySelector(".message-content").textContent, /Claude no completó la respuesta/);
  assert.match(card.querySelector(".failure-action").textContent, /Revisa Claude en Conexiones o elige otra IA/);
  assert.equal(card.querySelector(".failure-task").textContent, "Tarea 4f9c2a11 · la causa técnica quedó en logs/tareas.log");
  assert.equal(h.nodes.get("chat-status").dataset.status, "error");
  assert.equal(h.nodes.get("task").value, "Programa el juego", "the draft comes back");
});

test("timeouts, lost connections and a closed DOBBY each get their own advice", () => {
  const h = harness();
  const line = (message, extra) => h.run(`failureLine(Object.assign(new Error(${JSON.stringify(message)}), ${JSON.stringify(extra)}))`);
  assert.match(line("Codex no respondió a tiempo.", {status:504, kind:"timeout", provider:"ChatGPT"}), /^ChatGPT tardó demasiado y se agotó el tiempo de espera\..*divídela/);
  assert.match(line("Se cerró la conexión con Antigravity CLI.", {status:503, kind:"connection", provider:"Gemini"}), /^Se perdió la conexión con Gemini\..*sesión iniciada/);
  assert.match(line("Claude intentó usar una herramienta distinta de la búsqueda web.", {status:503, kind:"tool", provider:"Claude"}), /^Falló una herramienta de Claude\..*apágala en Conexiones/);
  assert.match(line("Llegaste al límite.", {status:429, kind:"provider", provider:"Gemini"}), /espera a que se reinicie o elige otra IA/);
  assert.match(h.run(`failureLine(new TypeError("Failed to fetch"))`), /^Se perdió la conexión con DOBBY\..*ábrelo desde su icono/);
});

test("a task the user cancels is shown as cancelled, never as a failure or a success", async () => {
  // free mode: «Detener» makes the provider stop with an error.
  const h = harness(), answer = deferred(); h.run("stopPassing(); showMascot()");
  chatWith(h, answer); h.nodes.get("task").value = "Cambia el saludo";
  const sending = h.run("sendMessage()"); await tick();
  answer.reject(serverError(h, "{{owner}} detuvo esta respuesta de {{free_mode}}.", {status:503, kind:"cancelled", provider:"ChatGPT", taskId:"aa"}));
  await sending;
  const card = h.nodes.get("conversation").querySelector(".chat-message.error");
  assert.equal(card.classList.contains("cancelled"), true);
  assert.equal(card.querySelector(".message-meta").textContent, "Tarea cancelada.");
  assert.notEqual(h.nodes.get("chat-status").dataset.status, "error");
  assert.equal(mascotOf(h), "idle");
  // Claude answers a summary after «Detener»: the answer is kept, the task is still cancelled.
  const late = harness(), summary = deferred(); late.run("stopPassing(); showMascot()");
  chatWith(late, summary); late.nodes.get("task").value = "Cambia el saludo";
  const lateSending = late.run("sendMessage()"); await tick();
  const id = late.read("[...mascot.tasks.keys()][0]");
  late.api(async url => { assert.equal(url, "/api/chat/stop"); return {stopping:true}; });
  await late.run(`stopChat(${JSON.stringify(id)}, {disabled:false})`);
  chatWith(late, summary);
  summary.resolve(successfulChatApi("/api/chat")); await lateSending;
  assert.equal(mascotOf(late), "idle", "no celebration for a cancelled task");
  assert.match(late.nodes.get("chat-status").textContent, /^Tarea cancelada: lo que alcanzó a hacer/);
});

test("declining a changed quota while sending cancels the task and frees the mascot", async () => {
  const h = harness(); h.run("stopPassing(); showMascot()");
  h.nodes.get("task").value = "Mi tarea";
  h.api(async url => {
    if (url === "/api/chat/plan") return {decision:"ready"};
    throw serverError(h, "Queda poca cuota.", {status:409, code:"quota_confirmation_required", plan:lowQuotaPlan()});
  });
  const sending = h.run("sendMessage()"); for (let i = 0; i < 4; i++) await tick();
  assert.equal(mascotOf(h), "working");
  h.nodes.get("quota-cancel").click(); await sending;
  assert.match(h.nodes.get("chat-status").textContent, /^Tarea cancelada: no se envió este intento/);
  assert.equal(h.run("mascot.tasks.size"), 0);
  assert.equal(mascotOf(h), "idle");
});

test("two tasks at once: one fails while the other keeps the mascot working until it ends well", async () => {
  const h = harness(), answer = deferred(), insight = deferred(); h.run("stopPassing(); showMascot()");
  h.api(url => url === "/api/chat/plan" ? Promise.resolve({decision:"ready"}) : url === "/api/chat" ? answer.promise :
    url === "/api/jobs/insight" ? insight.promise : Promise.resolve(successfulChatApi(url)));
  h.nodes.get("task").value = "Mi tarea";
  const sending = h.run("sendMessage()"); await tick();
  const asking = h.run(`askJobInsight(["v1"])`); await tick();
  assert.equal(h.run("mascot.tasks.size"), 2);
  insight.reject(serverError(h, "Codex no respondió a tiempo.", {status:504}));
  await asking;
  assert.equal(mascotOf(h), "working", "the chat is still at work");
  assert.equal(h.run("mascot.tasks.size"), 1);
  assert.match(h.nodes.get("jobs-insight-status").textContent, /^La IA tardó demasiado y se agotó el tiempo de espera\. Codex no respondió a tiempo\. Vuelve a enviarla/);
  answer.resolve(successfulChatApi("/api/chat")); await sending;
  assert.equal(mascotOf(h), "success");
  assert.equal(h.run("mascot.tasks.size"), 0);
});

test("two tasks that end well celebrate once, when the last one ends", async () => {
  const h = harness(); h.run("stopPassing(); showMascot()");
  const changes = [];
  h.run("taskStarted('a'); taskStarted('b')");
  h.nodes.get("mascot").setAttribute = (name, value) => { changes.push(value); h.nodes.get("mascot").attributes[name] = value; };
  h.run("taskEnded('a','ok')"); assert.equal(mascotOf(h), "working");
  h.run("taskEnded('b','ok')");
  assert.deepEqual(changes, ["success"]);
});

// 0.1.53: Detener en cualquier respuesta, Dobby en la esquina y el id de tarea de Empleo.
test("any ordinary answer can be stopped and ends as a cancelled task", async () => {
  const h = harness(), answer = deferred(), posts = []; h.run("stopPassing(); showMascot()");
  h.api((url, data) => {
    if (url === "/api/chat/stop") { posts.push(data); return Promise.resolve({stopping:true}); }
    return url === "/api/chat/plan" ? Promise.resolve({decision:"ready"}) : url === "/api/chat" ? answer.promise : Promise.resolve(successfulChatApi(url));
  });
  h.nodes.get("task").value = "Una pregunta normal";
  const sending = h.run("sendMessage()"); await tick();
  const stop = h.nodes.get("conversation").querySelector(".pending").querySelector(".elf-stop");
  assert.equal(stop.hidden, false);
  stop.click(); await tick();
  assert.equal(posts[0].request_id, h.read("[...mascot.tasks.keys()][0]"));
  assert.equal(stop.disabled, true);
  answer.reject(serverError(h, "{{owner}} detuvo esta respuesta. No se ha repetido la consulta.", {status:503, kind:"cancelled", provider:"ChatGPT", taskId:posts[0].request_id}));
  await sending;
  assert.equal(h.nodes.get("conversation").querySelector(".chat-message.error").classList.contains("cancelled"), true);
  assert.equal(h.nodes.get("task").value, "Una pregunta normal");
  assert.equal(mascotOf(h), "idle");
});

test("/dobby puts Dobby in the corner instead of sending a message", async () => {
  const h = harness();
  h.api(async (url, data) => { if (url === "/api/desktop/corner") return {place:"corner", open:false, starting:true}; throw new Error("No debe enviar: " + url); });
  h.nodes.get("task").value = "/dobby";
  await h.run("sendMessage()");
  assert.deepEqual(JSON.parse(JSON.stringify(h.apiCalls.map(([url, data]) => [url, data]))), [["/api/desktop/corner", {action:"place", place:"corner"}]]);
  assert.equal(h.nodes.get("task").value, "");
});

// 0.1.54: one Dobby. He lives in the chat, in the corner or nowhere; moving, he says goodbye in one place first.
function cornerServer(h, start = {place:"chat", chosen:false}) {
  const server = {place:start.place, chosen:start.chosen, open:false, starting:false, posts:[]};
  h.api(async (url, data) => {
    if (url !== "/api/desktop/corner") return successfulChatApi(url);
    if (!data) { const status = {place:server.place, chosen:server.chosen, open:server.open, starting:server.starting}; if (server.closingTicks && !--server.closingTicks) server.open = false; return status; }
    server.posts.push(data);
    if (server.fail && data.place === "corner") throw new Error(server.fail);
    const closing = data.action !== "left" && data.place !== "corner" && server.open;
    Object.assign(server, {place:data.place, chosen:true, starting:data.place === "corner" && !server.open});
    if (closing) server.closingTicks = 2;
    return {place:server.place, open:server.open, starting:server.starting, closing};
  });
  return server;
}
// While he waits on the chat (0.1.59, the owner's sheet): he walks, sits, sleeps, and anything you do wakes him.
function waitingDobby(h) {
  h.run(`mascot.textOnly=false; $("mascot-dock").classList.remove("text-only"); $("mascot-dock").hidden=false;
         stopPassing(); mascot.shown=null; showMascot();`);
}
const poseOf = h => h.nodes.get("mascot-dock").classList.contains("waiting") ? h.nodes.get("mascot-waiting").getAttribute("aria-label") : null;

test("what Dobby does while he waits: a walk first, then he sits, then he sleeps", () => {
  const h = harness(), step = (idle, done, walk) => JSON.parse(JSON.stringify(h.run(`waitingStep(${idle}, ${JSON.stringify(done)}, ${walk})`)));
  assert.deepEqual(step(10000, [], true), {action:null, wait:20000});
  assert.deepEqual(step(31000, [], true), {action:"stroll", wait:44000});
  assert.deepEqual(step(31000, ["stroll"], true), {action:null, wait:44000});
  assert.deepEqual(step(31000, [], false), {action:null, wait:44000}, "no room to walk: the next thing is sitting");
  assert.deepEqual(step(80000, ["stroll"], true), {action:"sit", wait:130000});
  assert.deepEqual(step(300000, [], true), {action:"sleep", wait:null}, "back after long: straight to sleep");
  assert.deepEqual(step(300000, ["stroll", "sit", "sleep"], true), {action:null, wait:null});
});

test("on the chat he sits and sleeps when nothing happens, and typing, a click or an AI wakes him", () => {
  const h = harness(); waitingDobby(h);
  assert.equal(poseOf(h), null);
  h.run("waiting.since = Date.now() - 80000; scheduleWaiting()");
  assert.equal(poseOf(h), "Dobby · Esperando sentado");
  h.document.dispatchEvent({type:"pointerdown"});
  assert.equal(poseOf(h), null, "a click: he stands up");
  assert.equal(mascotOf(h), "idle");
  h.run("waiting.since = Date.now() - 300000; scheduleWaiting()");
  assert.equal(poseOf(h), "Dobby · Dormido");
  h.document.dispatchEvent({type:"keydown"});
  assert.equal(poseOf(h), "Dobby · Curioseando", "woken by typing he jumps, surprised");
  h.document.dispatchEvent({type:"keydown"});
  assert.equal(poseOf(h), "Dobby · Curioseando", "typing on lets him finish looking");
  h.run("waiting.since = Date.now() - 300000; scheduleWaiting()");
  assert.equal(poseOf(h), "Dobby · Dormido");
  h.run("taskStarted('x')");
  assert.equal(poseOf(h), null, "an AI at work wakes him");
  assert.equal(mascotOf(h), "working");
  h.run("waiting.since = Date.now() - 300000; scheduleWaiting()");
  assert.equal(poseOf(h), null, "never while an AI works");
  // As text (no images) or in the corner he just waits.
  const plain = harness();
  plain.run(`$("mascot-dock").hidden=false; waiting.since = Date.now() - 300000; scheduleWaiting()`);
  assert.equal(poseOf(plain), null);
  waitingDobby(plain); plain.run(`$("mascot-dock").hidden=true; waiting.since = Date.now() - 300000; scheduleWaiting()`);
  assert.equal(poseOf(plain), null);
});

test("with room on the box he walks along it, looks around and peeks over its edge back home", () => {
  const h = harness(); waitingDobby(h);
  h.run(`$("mascot-dock").parentElement.clientWidth = 700; $("mascot-dock").offsetWidth = 72; Math.random = () => 1;`);
  const dock = h.nodes.get("mascot-dock"), pose = h.nodes.get("mascot-waiting");
  const after = delay => { const timer = h.timers.filter(item => !item.cancelled && item.delay === delay).at(-1); timer.cancelled = true; timer.fn(); };
  h.run("waiting.since = Date.now() - 31000; scheduleWaiting()");
  assert.equal(poseOf(h), "Dobby · Paseando");
  assert.deepEqual([dock.style["--dobby-x"], dock.style["--dobby-walk"], pose.style["--dobby-face"]], ["-240px", "4.80s", "-1"]);
  after(4800);
  assert.equal(poseOf(h), null, "there he looks around, standing");
  after(1800);
  assert.deepEqual([poseOf(h), dock.style["--dobby-x"], pose.style["--dobby-face"]], ["Dobby · Paseando", "0px", "1"]);
  after(4800);
  assert.equal(poseOf(h), "Dobby · Curioseando", "back home he peeks over the edge");
  // A click halfway sends him home quickly; leaving the chat, at once.
  h.run("waiting.since = Date.now() - 31000; waiting.done = []; scheduleWaiting()");
  assert.equal(dock.style["--dobby-x"], "-240px");
  h.document.dispatchEvent({type:"pointerdown"});
  assert.deepEqual([poseOf(h), dock.style["--dobby-x"], dock.style["--dobby-walk"]], [null, "0px", ".35s"]);
  h.run("waiting.since = Date.now() - 31000; waiting.done = []; scheduleWaiting(); vanishMascot(true)");
  assert.deepEqual([poseOf(h), dock.style["--dobby-x"], dock.style["--dobby-walk"], dock.hidden], [null, "0px", "0s", true]);
  // Without motion (or a narrow box) he does not walk.
  h.run(`$("mascot-dock").hidden=false; globalThis.matchMedia = () => ({matches:true})`);
  assert.equal(h.run(`strollRoom($("mascot-dock"))`), 0);
});

const dockHidden = h => h.nodes.get("mascot-dock").hidden;
async function settle(h, rounds = 8) {
  // Run the timers the page left (goodbye frames and the checks while the corner says goodbye) and let promises settle.
  for (let round = 0; round < rounds; round++) {
    await tick();
    const due = h.timers.splice(0);
    for (const timer of due) if (!timer.cancelled && timer.delay < 1000) timer.fn();
    await tick();
  }
}

test("Dobby is in the chat by default, standing on the box to write", async () => {
  const h = harness(); cornerServer(h);
  assert.equal(dockHidden(h), true, "hidden until DOBBY knows where he lives");
  await h.run("refreshDobbyHome(true)"); await settle(h);
  assert.equal(dockHidden(h), false);
  assert.equal(h.nodes.get("mascot-dock").parentElement.className, "composer");
  assert.equal(mascotOf(h), "appearing");
});

test("to the corner and back: one Dobby, never two, and the box to write follows", async () => {
  const h = harness(), server = cornerServer(h);
  await h.run("refreshDobbyHome(true)"); await settle(h);
  await h.run("setDobbyPlace('corner')"); await settle(h);
  assert.equal(dockHidden(h), true, "in the corner he is not in the chat");
  assert.deepEqual(JSON.parse(JSON.stringify(server.posts)), [{action:"place", place:"corner"}]);
  server.open = true; server.starting = false;
  await h.run("refreshDobbyHome()"); await settle(h);
  assert.equal(dockHidden(h), true);
  const back = h.run("setDobbyPlace('chat')"); await settle(h, 12); await back;
  assert.equal(server.open, false, "the corner said goodbye before he came back");
  assert.equal(dockHidden(h), false);
  assert.equal(mascotOf(h), "appearing");
  await h.run("setDobbyPlace('off')"); await settle(h);
  assert.equal(dockHidden(h), true);
});

test("«Volver al chat» from the corner brings him back, and a corner that never opened leaves him here", async () => {
  const h = harness(), server = cornerServer(h, {place:"corner", chosen:true});
  server.open = true;
  await h.run("refreshDobbyHome(true)"); await settle(h);
  assert.equal(dockHidden(h), true);
  server.place = "chat"; server.open = false;  // The corner sent him back and closed.
  await h.run("refreshDobbyHome()"); await settle(h);
  assert.equal(dockHidden(h), false);
  const other = harness(), failing = cornerServer(other);
  failing.fail = "Dobby en la esquina es para Windows, con la ventana propia instalada.";
  await other.run("refreshDobbyHome(true)"); await settle(other);
  await other.run("setDobbyPlace('corner')"); await settle(other);
  assert.equal(dockHidden(other), false, "where the corner cannot open he stays in the chat");
  assert.equal(other.nodes.get("toast").textContent, failing.fail);
});

test("the old box «ponerlo en la esquina al abrir DOBBY» becomes his place", async () => {
  const h = harness(); h.storage.set("dobby.corner.auto", "1");
  const server = cornerServer(h);
  await h.run("refreshDobbyHome(true)"); await settle(h);
  assert.deepEqual(JSON.parse(JSON.stringify(server.posts)), [{action:"place", place:"corner"}]);
  assert.equal(h.storage.has("dobby.corner.auto"), false);
});

test("«Abrir en DOBBY» from the corner opens that conversation when the window comes to the front", async () => {
  const h = harness();
  h.api(async url => {
    if (url === "/api/desktop/take-open") return {open:{project_id:1, conversation_id:"desde-la-esquina"}};
    if (url.startsWith("/api/chat/history?")) { assert.match(url, /conversation_id=desde-la-esquina/); return history("desde-la-esquina"); }
    return {ok:true};
  });
  await h.run("takePendingOpen()");
  assert.equal(h.run("conversationId"), "desde-la-esquina");
  assert.ok(h.apiCalls.some(([url, data]) => url === "/api/activity/seen" && data.conversation_id === "desde-la-esquina"));
});

test("an Empleo job sends its task id, so the server logs it with the same number", async () => {
  const h = harness(); h.run("stopPassing(); showMascot()");
  h.api(async (url, data, headers) => ({provider:"ChatGPT", model:"gpt", insights:{}, headers}));
  await h.run(`askJobInsight(["v1"])`);
  const [url, data, headers] = h.apiCalls.find(([url]) => url === "/api/jobs/insight");
  assert.match(headers["X-Dobby-Task"], /^tarea-[0-9a-f-]{36}$/);
  assert.ok(h.apiCalls.some(([seen, body]) => seen === "/api/activity/seen" && body.ids[0] === headers["X-Dobby-Task"]));
});

test("Dobby in the corner: the bubble shows the most important task, as ChatGPT's pets do", () => {
  const corner = require(path.join(staticDir, "esquina.js"));
  const view = {tasks:[{id:"a", state:"needs_input", label:"Cambia app.py", question:"Claude quiere: Cambiar app.py", source:"chat"},
    {id:"b", state:"running", label:"Busca", source:"chat", seconds:3}]};
  assert.deepEqual([corner.bubbleFor(view).text, corner.bubbleFor(view).canStop], ["Te necesita · Claude quiere: Cambiar app.py", false]);
  const running = corner.bubbleFor({tasks:[{id:"b", state:"running", label:"Busca", source:"chat", seconds:3, status:"ChatGPT está pensando…"}]});
  assert.deepEqual([running.text, running.canStop, running.canDismiss], ["ChatGPT está pensando… · 3 s", true, false]);
  assert.equal(corner.bubbleFor({tasks:[{id:"e", state:"running", label:"Empleo · qué harías", source:"empleo", seconds:1}]}).canStop, false);
  assert.deepEqual([corner.bubbleFor({tasks:[{id:"c", state:"blocked", label:"Hola", message:"Gemini no respondió"}]}).text,
    corner.bubbleFor({tasks:[{id:"c", state:"blocked", label:"Hola"}]}).canDismiss], ["Falló · Hola: Gemini no respondió", true]);
  assert.equal(corner.bubbleFor({tasks:[]}), null);
  assert.equal(corner.bubbleFor({tasks:[]}, {sending:{}}).state, "running");
});

test("Dobby in the corner celebrates once, only when the last task ended well and nothing else works", () => {
  const corner = require(path.join(staticDir, "esquina.js"));
  let step = corner.celebration(null, {last:{serial:4, outcome:"ok"}, working:false});
  assert.deepEqual(step, {seen:4, celebrate:false}, "what ended before the corner opened is not celebrated");
  step = corner.celebration(step.seen, {last:{serial:6, outcome:"ok"}, working:true});
  assert.equal(step.celebrate, false, "another AI is still working");
  assert.equal(corner.celebration(6, {last:{serial:7, outcome:"error"}, working:false}).celebrate, false);
  step = corner.celebration(7, {last:{serial:9, outcome:"ok"}, working:false});
  assert.deepEqual(step, {seen:9, celebrate:true});
  assert.equal(corner.celebration(9, {last:{serial:9, outcome:"ok"}, working:false}).celebrate, false, "only once");
});

test("Dobby reads aloud the answer without Markdown or code, and failures say what to do", () => {
  const corner = require(path.join(staticDir, "esquina.js"));
  assert.equal(corner.speakable("## Hola\n**{{owner}}**, usa `pip`:\n```\npip install x\n```\n- [guía](https://x.test)"),
    "Hola {{owner}}, usa pip: (hay código en la respuesta) guía");
  assert.match(corner.speakable("Frase uno. ".repeat(100), 120), /\. El resto está en DOBBY\.$/);
  assert.equal(corner.plainAnswer("Respuesta de **ChatGPT**\n### Paso"), "Respuesta de ChatGPT\nPaso");
  assert.equal(corner.describeFailure(Object.assign(new Error("x"), {kind:"timeout", provider:"Claude"})).title, "Claude tardó demasiado.");
  assert.equal(corner.describeFailure(new TypeError("Failed to fetch")).title, "DOBBY no responde.");
  assert.equal(corner.threadText({state:"running", label:"Hola", seconds:4}), "Trabajando · Hola · 4 s");
});

test("the corner knows which picture Dobby shows and his outline in each one", () => {
  const corner = require(path.join(staticDir, "esquina.js"));
  assert.equal(corner.frameOf("0% 0%"), 0);
  assert.equal(corner.frameOf("100% 33.3333%"), 11);   // Last picture of «trabajando».
  assert.equal(corner.frameOf("20% 100%"), 19);
  assert.equal(corner.frameOf(""), null);
  assert.equal(corner.frameOf("140% 0%"), null);
  // A sheet of 6 × 4 pictures of 3 × 3 pixels: picture 0 has a bar on its middle row, picture 7 one dot.
  const size = 3, width = size * 6, pixels = new Uint8ClampedArray(width * size * 4 * 4);
  const paint = (x, y, alpha) => { pixels[(y * width + x) * 4 + 3] = alpha; };
  paint(0, 1, 255); paint(1, 1, 200); paint(2, 1, 30);   // The last one is too faint: not part of him.
  paint(size + 1, size + 2, 255);                          // Picture 7 (row 1, column 1).
  const frames = corner.silhouettes(pixels, size);
  assert.equal(frames.length, 24);
  assert.deepEqual(frames[0], [[1, 0, 2]]);
  assert.deepEqual(frames[7], [[2, 1, 2]]);
  assert.deepEqual(frames[1], []);
  // Goodbye: «apareciendo» backwards, from the wave to the burst of stars.
  assert.deepEqual(corner.VANISH.frames, [5, 4, 3, 2, 1, 0]);
});

test("dictation in the corner says what happens and how to fix what Windows blocks", () => {
  const corner = require(path.join(staticDir, "esquina.js"));
  assert.match(corner.voiceHint({listening:true}), /^Te escucho/);
  assert.match(corner.voiceHint({error:"start", code:"privacy"}), /Reconocimiento de voz en línea.*Windows \+ H\.$/);
  assert.match(corner.voiceHint({error:"listen", code:"microphone"}), /aplicaciones de escritorio/);
  assert.match(corner.voiceHint({error:"start", code:"other"}), /^No pude usar el dictado de Windows aquí\./);
  assert.equal(corner.voiceHint({done:true}, true), "Revisa el texto y pulsa Enter para enviarlo.");
  assert.equal(corner.voiceHint({done:true}, false), "No te oí. Pulsa el micrófono y habla.");
});

// 0.1.68 · Otro chat como referencia, mover chats y el panel Proyecto.
// Values made inside the page's context have other prototypes: compare them as plain data.
const same = (actual, expected, message) => assert.deepEqual(JSON.parse(JSON.stringify(actual)), expected, message);
const referenceOutline = {conversation:{id:"chat-a",title:"Cómo guardar la configuración",updated_at:"2026-11-20T10:00:00Z",project_id:2,project_name:"Rhythm Runner",project_kind:""},
  omitted:0, messages:[
    {id:"11111111-1111-4111-8111-111111111111:user",role:"user",who:"{{owner}}",created_at:"2026-11-20T10:00:00Z",paragraphs:["¿Cómo guardo la configuración?"]},
    {id:"11111111-1111-4111-8111-111111111111:assistant",role:"assistant",who:"ChatGPT",created_at:"2026-11-20T10:00:05Z",paragraphs:["Primero.","Segundo con el dato.","Tercero."]}]};
function chatsApi(extra = () => undefined) {
  return async (url, data) => {
    const answer = extra(url, data);
    if (answer !== undefined) return answer;
    if (url === "/api/chat/conversations?project_id=0") return {items:[{id:"chat-a",title:"Cómo guardar la configuración",updated_at:"2026-11-20T10:00:00Z",project_id:2,project_name:"Rhythm Runner",project_kind:""},
      {id:"chat-b",title:"Ideas sueltas",updated_at:"2026-11-19T10:00:00Z",project_id:9,project_name:"Sin proyecto",project_kind:"general"}]};
    if (url.startsWith("/api/chat/reference?")) return referenceOutline;
    throw new Error("Unexpected " + url);
  };
}

test("another chat's chosen paragraphs become a reference chip and travel as ids, never as text", async () => {
  const h = harness();
  h.api(chatsApi());
  await h.run("openReferenceDialog()");
  assert.equal(h.nodes.get("reference-dialog").open, true);
  const chats = h.nodes.get("reference-chats").querySelectorAll(".reference-chat");
  assert.equal(chats.length, 2);
  h.nodes.get("reference-search").value = "sin proyecto"; h.nodes.get("reference-search").oninput();
  assert.equal(h.nodes.get("reference-chats").querySelectorAll(".reference-chat").length, 1);
  h.nodes.get("reference-search").value = ""; h.nodes.get("reference-search").oninput();
  await h.nodes.get("reference-chats").querySelector(".reference-chat").onclick();
  assert.equal(h.nodes.get("reference-title").textContent, "Cómo guardar la configuración");
  assert.equal(h.nodes.get("reference-add").disabled, true);
  // The answer has three paragraphs: pick only the second one.
  const answer = h.nodes.get("reference-parts").querySelectorAll(".reference-message")[1];
  const second = answer.querySelectorAll(".reference-paragraph")[1].querySelector("input");
  second.checked = true; second.onchange();
  assert.match(h.nodes.get("reference-count").textContent, /1 mensaje · 1 párrafo/);
  h.nodes.get("reference-add").onclick();
  assert.equal(h.nodes.get("reference-dialog").open, false);
  assert.equal(h.nodes.get("reference-list").hidden, false);
  assert.match(h.nodes.get("reference-list").textContent, /«Cómo guardar la configuración».*Rhythm Runner · 1 párrafo/);
  assert.deepEqual(h.read("currentSpec().references"), [{conversation_id:"chat-a",
    messages:[{id:"11111111-1111-4111-8111-111111111111:assistant", paragraphs:[1]}]}]);
  assert.equal(h.read("currentSpec().task"), "Revisa la referencia de otro chat.");
  // A new chat keeps it: pick it in one chat, use it in another.
  h.nodes.get("new-chat").onclick();
  assert.equal(h.run("references.length"), 1);
  h.nodes.get("reference-list").querySelector("button").click();
  assert.equal(h.run("references.length"), 0);
  assert.equal(h.run("currentSpec().references"), undefined, "No references keep the old request shape");
});

test("choosing the whole chat or every paragraph sends the chat without message ids", async () => {
  const h = harness();
  h.api(chatsApi());
  await h.run("openReferenceDialog({conversation:'chat-a'})");
  h.nodes.get("reference-whole").onclick();
  assert.deepEqual(h.read("currentSpec().references"), [{conversation_id:"chat-a"}]);
  assert.match(h.nodes.get("reference-list").textContent, /todo el chat/);
  // «Citar en otro chat» on a message preselects all of it; ticking the rest makes it the whole chat again.
  await h.run("openReferenceDialog({conversation:'chat-a', message:'11111111-1111-4111-8111-111111111111:assistant'})");
  assert.match(h.nodes.get("reference-count").textContent, /1 mensaje · 3 párrafos/);
  h.nodes.get("reference-add").onclick();
  assert.deepEqual(h.read("currentSpec().references"), [{conversation_id:"chat-a", messages:[{id:"11111111-1111-4111-8111-111111111111:assistant"}]}]);
  assert.equal(h.run("references.length"), 1, "The same chat replaces its earlier reference");
});

test("a message with only a reference can be sent and its chip shows on the sent message", async () => {
  const h = harness();
  h.run(`references=[{conversation_id:"chat-a",title:"Cómo guardar",project:"Rhythm Runner",whole:true,parts:null,messages:2}];renderReferences()`);
  assert.equal(h.nodes.get("send").disabled, false);
  let sent = null;
  h.api(async (url, data) => {
    if (url === "/api/chat/plan") return {decision:"ready"};
    if (url === "/api/chat") { sent = data; return {conversation_id:"original",answer:"Lo revisé.",model:"gpt-6.1-sol",effort:"low"}; }
    if (url.startsWith("/api/chat/history?")) return {conversation_id:"original",items:[
      {id:"22222222-2222-4222-8222-222222222222:user",role:"user",content:"Revisa la referencia de otro chat.",references:[{conversation_id:"chat-a",title:"Cómo guardar",project:"Rhythm Runner",whole:true,messages:2}]},
      {id:"22222222-2222-4222-8222-222222222222:assistant",role:"assistant",content:"Lo revisé.",knowledge:{instructions:true,mode:"partes",files:[{path:"Docs/guia.md",whole:false,parts:2}],left_out:1}}]};
    return {items:[]};
  });
  await h.run("sendMessage()");
  same(sent.references, [{conversation_id:"chat-a"}]);
  assert.equal(h.run("references.length"), 0);
  const conversation = h.nodes.get("conversation");
  assert.match(conversation.querySelector(".message-references").textContent, /«Cómo guardar».*todo el chat/);
  assert.match(conversation.querySelector(".message-knowledge").textContent, /Proyecto: instrucciones y 1 archivo.*Docs\/guia\.md · 2 partes.*1 archivo no cupo/);
  assert.equal(conversation.querySelectorAll(".message-cite").length, 2);
  assert.equal(h.nodes.get("move-current-chat").hidden, false);
});

test("a chat from Chats moves to another project, or to a new one, from its card", async () => {
  const h = harness();
  h.run(`state={...state,projects:[{id:9,name:"Sin proyecto",kind:"general"},{id:1,name:"DOBBY",kind:""},{id:2,name:"Rhythm Runner",kind:""}]};projectId=9`);
  const calls = [];
  h.api(async (url, data) => {
    calls.push([url, data]);
    if (url.startsWith("/api/history?")) return {items:[]};
    if (url.startsWith("/api/chat/conversations?")) return {items:[{id:"chat-x",title:"Plan del juego",updated_at:"2026-11-20T10:00:00Z"}]};
    if (url === "/api/projects") return {id:3};
    if (url === "/api/state") return {projects:[{id:9,name:"Sin proyecto",kind:"general"},{id:1,name:"DOBBY",kind:""},{id:2,name:"Rhythm Runner",kind:""},{id:3,name:"Juego nuevo",kind:""}]};
    if (url === "/api/chat/move") return {moved:true,project_id:data.project_id,project_name:data.project_id === 3 ? "Juego nuevo" : "Rhythm Runner",general:false,attachments:0};
    throw new Error("Unexpected " + url);
  });
  await h.run("loadHistory()");
  const move = h.nodes.get("history-list").querySelector(".conversation-move");
  move.onclick();
  assert.equal(h.nodes.get("move-chat-dialog").open, true);
  const options = h.nodes.get("move-chat-project").options.map(option => option.textContent);
  same(options, ["DOBBY", "Rhythm Runner", "＋ Proyecto nuevo…"], "Its own project is not offered");
  h.nodes.get("move-chat-project").value = "2";
  await h.nodes.get("move-chat-form").onsubmit({preventDefault(){}});
  same(calls.find(([url]) => url === "/api/chat/move")[1], {conversation_id:"chat-x", project_id:2, draft_attachment_ids:[]});
  assert.equal(h.nodes.get("move-chat-dialog").open, false);
  assert.match(h.nodes.get("toast").textContent, /Chat movido a «Rhythm Runner»/);
  // To a new project: it is created first, then the chat goes there.
  h.nodes.get("history-list").querySelector(".conversation-move").onclick();
  h.nodes.get("move-chat-project").value = "__new__"; h.nodes.get("move-chat-project").onchange();
  assert.equal(h.nodes.get("move-chat-new").hidden, false);
  h.nodes.get("move-chat-name").value = "Juego nuevo"; h.nodes.get("move-chat-goal").value = "Un juego de ritmo.";
  await h.nodes.get("move-chat-form").onsubmit({preventDefault(){}});
  same(calls.filter(([url]) => url === "/api/projects").map(([, data]) => data), [{name:"Juego nuevo", goal:"Un juego de ritmo."}]);
  assert.equal(calls.filter(([url]) => url === "/api/chat/move").at(-1)[1].project_id, 3);
});

test("moving the open chat goes with it to the new project and keeps what you were writing", async () => {
  const h = harness();
  h.run(`state={...state,projects:[{id:9,name:"Sin proyecto",kind:"general"},{id:2,name:"Rhythm Runner",kind:""}]};projectId=9;
         conversationId="chat-open";messages=[{id:"33333333-3333-4333-8333-333333333333:user",role:"user",content:"Hagamos el juego"}];renderConversation()`);
  h.nodes.get("task").value = "Mi borrador"; h.nodes.get("details").value = "Mis datos";
  h.api(async (url, data) => {
    if (url === "/api/chat/move") { same(data, {conversation_id:"chat-open", project_id:2, draft_attachment_ids:[]}); return {moved:true,project_id:2,project_name:"Rhythm Runner",attachments:0}; }
    if (url.startsWith("/api/notes?")) return {items:[]};
    if (url.startsWith("/api/history?") || url.startsWith("/api/chat/conversations?")) return {items:[]};
    if (url.startsWith("/api/chat/history?")) { assert.match(url, /project_id=2.*conversation_id=chat-open/); return {conversation_id:"chat-open",items:[{id:"33333333-3333-4333-8333-333333333333:user",role:"user",content:"Hagamos el juego"}]}; }
    throw new Error("Unexpected " + url);
  });
  assert.equal(h.nodes.get("move-current-chat").hidden, false);
  h.nodes.get("move-current-chat").onclick();
  h.nodes.get("move-chat-project").value = "2";
  await h.nodes.get("move-chat-form").onsubmit({preventDefault(){}});
  assert.equal(h.run("projectId"), 2);
  assert.equal(h.run("conversationId"), "chat-open");
  assert.equal(h.nodes.get("task").value, "Mi borrador");
  assert.equal(h.nodes.get("details").value, "Mis datos");
});

test("a new project can take the open chat along", async () => {
  const h = harness();
  h.run(`state={...state,projects:[{id:9,name:"Sin proyecto",kind:"general"}]};projectId=9;
         conversationId="chat-open";messages=[{id:"33333333-3333-4333-8333-333333333333:user",role:"user",content:"Idea"}];renderConversation()`);
  const calls = [];
  h.api(async (url, data) => {
    calls.push(url);
    if (url === "/api/projects") return {id:4};
    if (url === "/api/state") return {projects:[{id:9,name:"Sin proyecto",kind:"general"},{id:4,name:"Juego",kind:""}]};
    if (url === "/api/chat/move") { assert.equal(data.project_id, 4); return {moved:true,project_id:4,project_name:"Juego",attachments:0}; }
    if (url.startsWith("/api/chat/history?")) return {conversation_id:"chat-open",items:[]};
    return {items:[]};
  });
  h.nodes.get("new-project").onclick();
  assert.equal(h.nodes.get("new-project-move-row").hidden, false);
  assert.equal(h.nodes.get("new-project-move").checked, true, "From «Sin proyecto» the chat goes along by default");
  h.nodes.get("new-name").value = "Juego"; h.nodes.get("new-goal").value = "Hacer el juego.";
  h.nodes.get("project-form").reset = () => {};
  await h.nodes.get("project-form").onsubmit({preventDefault(){}});
  same(calls.slice(0, 3), ["/api/projects", "/api/state", "/api/chat/move"]);
  assert.equal(h.run("projectId"), 4);
  assert.equal(h.run("conversationId"), "chat-open");
});

const knowledgeData = {project:{id:1,name:"DOBBY",goal:"Un cerebro personal.",kind:""},general:false,instructions:"Sé breve.",instructions_updated_at:null,
  files:[{id:"f1",folder:"",name:"README.md",kind:"archivo",extraction:"text",characters:1200,enabled:true},
    {id:"f2",folder:"Diseño",name:"pantallas.pdf",kind:"archivo",extraction:"pdf_text",characters:30000,enabled:false},
    {id:"f3",folder:"Diseño",name:"Ideas",kind:"nota",extraction:"nota",characters:50,enabled:true}],
  folders:["Diseño"],totals:{files:3,enabled:2,characters:1250,whole:true,sent_characters:1259,sent_tokens:315},
  limits:{budget:24000,instructions:8000,text:64000,files:300}};

test("a project's page shows its instructions, folders and what each message carries", async () => {
  const h = harness();
  h.run(`state={...state,projects:[{id:9,name:"Sin proyecto",kind:"general"},{id:1,name:"DOBBY",goal:"Un cerebro personal.",kind:""}]};projectId=9`);
  const calls = [];
  h.api(async (url, data) => {
    calls.push([url, data]);
    if (url === "/api/project/knowledge?project_id=1") return knowledgeData;
    if (url === "/api/project/instructions") return {project_id:1, characters:data.text.length};
    if (url === "/api/project/files/update") return {item:{}};
    return {items:[]};
  });
  // The page of DOBBY while «Sin proyecto» is in use: it edits DOBBY's files, not the project in use.
  await h.run("openProjectPage(1, 'knowledge')"); await tick(); await tick();
  assert.equal(h.nodes.get("panel-title").textContent, "Chats y proyectos");
  assert.equal(h.nodes.get("knowledge-view").hidden, false);
  const segments = h.nodes.get("history-list").querySelectorAll(".project-segment");
  same(segments.map(button => [button.textContent, button.getAttribute("aria-pressed")]), [["Chats", "false"], ["Instrucciones y archivos", "true"]]);
  assert.equal(h.nodes.get("knowledge-instructions").value, "Sé breve.");
  assert.equal(h.nodes.get("knowledge-instructions-save").disabled, true);
  assert.match(h.nodes.get("knowledge-budget").textContent, /2 archivos en uso · 1,250 caracteres\. Van completos/);
  const folders = h.nodes.get("knowledge-files").querySelectorAll(".knowledge-folder");
  same(folders.map(folder => folder.dataset.folder), ["", "Diseño"]);
  assert.match(folders[1].textContent, /pantallas\.pdfPDF · 30,000 caracteres/);
  assert.equal(folders[1].querySelectorAll(".knowledge-file")[0].className.includes("off"), true);
  h.nodes.get("knowledge-instructions").value = "Sé breve y explica.";
  h.nodes.get("knowledge-instructions").listeners.input[0]();
  assert.equal(h.nodes.get("knowledge-instructions-save").disabled, false);
  await h.nodes.get("knowledge-instructions-save").onclick();
  same(calls.find(([url]) => url === "/api/project/instructions")[1], {project_id:1, text:"Sé breve y explica."});
  const use = folders[1].querySelectorAll(".knowledge-file")[0].querySelector("input");
  use.checked = true; await use.onchange();
  same(calls.find(([url]) => url === "/api/project/files/update")[1], {project_id:1, id:"f2", enabled:true});
  assert.equal(h.run("projectId"), 9, "Looking at a project does not change the one in use");
  // Back to its chats.
  await segments[0].onclick();
  assert.equal(h.nodes.get("knowledge-view").hidden, true);
});

test("from «Sin proyecto» the old Proyecto shortcut opens the projects, where one can be created", async () => {
  const h = harness();
  h.run(`state={...state,projects:[{id:9,name:"Sin proyecto",kind:"general"},{id:1,name:"DOBBY",kind:""}]};projectId=9`);
  h.api(async () => ({items:[]}));
  h.run("tab('knowledge')"); await tick(); await tick();
  assert.equal(h.read("chatsView"), "home");
  assert.equal(h.nodes.get("knowledge-view").hidden, true);
  const create = h.nodes.get("history-list").querySelector(".chats-new-project");
  create.onclick();
  assert.equal(h.nodes.get("project-dialog").open, true);
});

test("uploading a folder keeps its subfolders and skips tool folders and unsupported files", async () => {
  const h = harness();
  const sent = [];
  h.api(async (url, data) => {
    if (url === "/api/project/files") { sent.push({folder:data.folder, name:data.name}); return {status:data.name === "a.md" ? "replaced" : "added", item:{}}; }
    if (url.startsWith("/api/project/knowledge")) return knowledgeData;
    throw new Error("Unexpected " + url);
  });
  const file = (path, size = 3) => ({name:path.split("/").at(-1), webkitRelativePath:path, size, arrayBuffer:async()=>new Uint8Array([65,66,67]).buffer});
  h.context = h.run("globalThis");
  h.run("globalThis.folderFiles=[]");
  for (const item of [file("juego/a.md"), file("juego/src/main.py"), file("juego/node_modules/x/index.js"), file("juego/.git/config.txt"),
    file("juego/arte/logo.png"), file("juego/src/grande.txt", 9 * 1024 * 1024)]) {
    h.run(`folderFiles.push(${JSON.stringify(item)});folderFiles.at(-1).arrayBuffer=async()=>new Uint8Array([65,66,67]).buffer`);
  }
  h.nodes.get("knowledge-target-folder").value = "Código";
  await h.run("uploadKnowledge(folderFiles, true)");
  same(sent, [{folder:"Código/juego", name:"a.md"}, {folder:"Código/juego/src", name:"main.py"}]);
  const status = h.nodes.get("knowledge-status").textContent;
  assert.match(status, /Listo: 1 nuevo, 1 actualizado\./);
  assert.match(status, /1 sin formato compatible \(por ejemplo logo\.png\)/);
  assert.match(status, /grande\.txt: supera 8 MB/);
});

// 0.1.69 · Aviso de versión nueva, volver donde estabas, chats recientes y buscar en Chats.
function newerVersion(extra = {}) {
  return appVersion({server_current:false, installed:{version:"0.1.1", backend_build:"c".repeat(64), ui_build:"a".repeat(64)},
    releases:[{version:"0.1.1", date:"2026-12-03", title:"Aviso de versión nueva", changes:["Te avisa dentro de DOBBY."]}], ...extra});
}

test("a new version shows a notice inside DOBBY that reopens, explains what changed or waits for later", async () => {
  const h = harness();
  h.api(async url => url === "/api/version" ? newerVersion() : {reopening:true});
  assert.equal(h.nodes.get("update-notice").hidden, true);
  await h.run("refreshAppVersion()");
  const notice = h.nodes.get("update-notice");
  assert.equal(notice.hidden, false);
  assert.equal(h.nodes.get("update-notice-title").textContent, "Hay una versión nueva de DOBBY · v0.1.1");
  assert.match(h.nodes.get("update-notice-sub").textContent, /^Aviso de versión nueva\. Tarda unos segundos y vuelves aquí con lo que estabas escribiendo\.$/);
  assert.equal(h.nodes.get("update-notice-go").textContent, "Reabrir ahora");
  // While an answer is coming, it waits.
  h.run("setBusy(true)");
  assert.equal(h.nodes.get("update-notice-go").disabled, true);
  assert.match(h.nodes.get("update-notice-sub").textContent, /Cuando termine la respuesta/);
  h.run("setBusy(false)");
  assert.equal(h.nodes.get("update-notice-go").disabled, false);
  await h.nodes.get("update-notice-changes").onclick();
  assert.equal(h.nodes.get("version-dialog").open, true);
  // «Más tarde» hides it for this version; the header still says Reabrir DOBBY.
  h.nodes.get("update-notice-later").onclick();
  assert.equal(notice.hidden, true);
  assert.equal(h.nodes.get("app-version-state").textContent, "Reabrir DOBBY");
  assert.match(h.storage.get("dobby.update-later.v1"), /0\.1\.1/);
  await h.run("refreshAppVersion()");
  assert.equal(notice.hidden, true);
  // A newer build than the one put off shows again.
  h.api(async () => newerVersion({installed:{version:"0.1.2", backend_build:"d".repeat(64), ui_build:"a".repeat(64)}}));
  await h.run("refreshAppVersion()");
  assert.equal(notice.hidden, false);
  assert.match(h.nodes.get("update-notice-title").textContent, /v0\.1\.2/);
});

test("Reabrir ahora from the notice saves the open chat and draft and they come back after the restart", async () => {
  const h = harness();
  h.run(`state={...state,projects:[{id:9,name:"Sin proyecto",kind:"general"},{id:2,name:"Juego",kind:""}]};projectId=2;conversationId="chat-open";
         messages=[{id:"44444444-4444-4444-8444-444444444444:user",role:"user",content:"Plan"}];
         references=[{conversation_id:"chat-a",title:"Otro",whole:true,parts:null,messages:2}];globalThis.location={search:"",reload(){globalThis.reloaded=true;}}`);
  h.nodes.get("task").value = "Lo que estaba escribiendo";
  let restarted = false;
  h.api(async url => {
    if (url === "/api/desktop/reopen") { restarted = true; return {reopening:true}; }
    if (url === "/api/version") return restarted ? appVersion() : newerVersion();
    return {items:[]};
  });
  await h.run("refreshAppVersion()");
  const done = h.nodes.get("update-notice-go").onclick(); await tick();
  const saved = JSON.parse(h.storage.get("dobby.resume.v1"));
  assert.equal(saved.project, 2); assert.equal(saved.conversation, "chat-open"); assert.equal(saved.task, "Lo que estaba escribiendo");
  assert.equal(saved.references[0].conversation_id, "chat-a");
  assert.equal(h.nodes.get("update-notice").hidden, true, "While reopening the notice steps aside");
  h.timers.filter(timer => timer.delay === 1500).at(-1).fn(); await done;
  assert.equal(h.read("globalThis.reloaded"), true);
  // The new page: same project, same chat, the draft and the reference back.
  const fresh = harness();
  fresh.storage.set("dobby.resume.v1", JSON.stringify(saved));
  fresh.run(`state={...state,projects:[{id:9,name:"Sin proyecto",kind:"general"},{id:2,name:"Juego",kind:""}]};projectId=9`);
  fresh.api(async url => {
    if (url.startsWith("/api/chat/history?")) { assert.match(url, /project_id=2.*conversation_id=chat-open/); return {conversation_id:"chat-open", items:[{id:"44444444-4444-4444-8444-444444444444:user",role:"user",content:"Plan"}]}; }
    return {items:[]};
  });
  assert.equal(await fresh.run("resumeAfterRestart()"), true);
  assert.equal(fresh.run("projectId"), 2);
  assert.equal(fresh.run("conversationId"), "chat-open");
  assert.equal(fresh.nodes.get("task").value, "Lo que estaba escribiendo");
  assert.equal(fresh.run("references.length"), 1);
  assert.equal(fresh.storage.has("dobby.resume.v1"), false, "Used once");
  // An old note (more than 10 minutes) is ignored.
  fresh.storage.set("dobby.resume.v1", JSON.stringify({...saved, at:Date.now() - 11 * 60 * 1000}));
  assert.equal(await fresh.run("resumeAfterRestart()"), false);
});

test("changed code with the same number does not borrow the current release's title", async () => {
  const h = harness(), info = appVersion(); info.installed.backend_build = "c".repeat(64); info.server_current = false;
  h.api(async () => info); await h.run("refreshAppVersion()");
  assert.equal(h.nodes.get("update-notice-title").textContent, "Hay una versión nueva de DOBBY");
  assert.match(h.nodes.get("update-notice-sub").textContent, /^Hay cambios guardados que se cargan al reabrir\./);
});

test("an interface-only change offers to reload and keeps the draft", async () => {
  const h = harness(), info = appVersion(); info.installed.ui_build = "c".repeat(64);
  h.api(async () => info);
  h.run('globalThis.location={search:"",reload(){globalThis.reloaded=true;}}');
  h.nodes.get("task").value = "Borrador";
  await h.run("refreshAppVersion()");
  assert.equal(h.nodes.get("update-notice-go").textContent, "Recargar");
  assert.equal(h.nodes.get("update-notice-changes").hidden, true);
  h.nodes.get("update-notice-go").onclick(); await tick();
  assert.equal(h.read("globalThis.reloaded"), true);
  assert.equal(JSON.parse(h.storage.get("dobby.resume.v1")).task, "Borrador");
});

test("opening a newer version than last time says what changed, once", async () => {
  const h = harness();
  h.storage.set("dobby.seen-version.v1", "0.0.9");
  h.api(async () => appVersion());
  await h.run("refreshAppVersion()");
  h.run("noticeNewVersion()");
  assert.equal(h.nodes.get("update-notice").hidden, false);
  assert.equal(h.nodes.get("update-notice-title").textContent, "DOBBY se actualizó a v0.1.0");
  assert.equal(h.nodes.get("update-notice-sub").textContent, "Primera versión numerada");
  assert.equal(h.nodes.get("update-notice-go").hidden, true);
  assert.equal(h.nodes.get("update-notice-later").textContent, "Listo");
  assert.equal(h.storage.get("dobby.seen-version.v1"), "0.1.0");
  h.nodes.get("update-notice-later").onclick();
  assert.equal(h.nodes.get("update-notice").hidden, true);
  h.run("noticeNewVersion()");
  assert.equal(h.nodes.get("update-notice").hidden, true, "Same version: no notice again");
  const first = harness(); first.run("noticeNewVersion()");
  assert.equal(first.nodes.get("update-notice").hidden, true, "The first time there is nothing to compare with");
});

test("the empty chat offers the latest chats of every project and opens one in its project", async () => {
  const h = harness();
  h.run(`state={...state,projects:[{id:9,name:"Sin proyecto",kind:"general"},{id:2,name:"Juego",kind:""}]};projectId=9;recentReady=true`);
  h.api(async url => {
    if (url === "/api/chat/conversations?project_id=0") return {items:[
      {id:"c1",title:"Plan del juego",updated_at:new Date(Date.now() - 5 * 60000).toISOString(),project_id:2,project_name:"Juego",project_kind:""},
      {id:"c2",title:"Ideas",updated_at:new Date(Date.now() - 3 * 3600000).toISOString(),project_id:9,project_name:"Sin proyecto",project_kind:"general"},
      {id:"c3",title:"CV",updated_at:"2026-11-01T10:00:00Z",project_id:9,project_name:"Sin proyecto",project_kind:"general"},
      {id:"c4",title:"Otro",updated_at:"2026-10-01T10:00:00Z",project_id:9,project_name:"Sin proyecto",project_kind:"general"}]};
    if (url.startsWith("/api/notes?")) return {items:[]};
    if (url.startsWith("/api/chat/history?")) return {conversation_id:"c1", items:[{id:"55555555-5555-4555-8555-555555555555:user",role:"user",content:"Plan del juego"}]};
    return {items:[]};
  });
  await h.run("refreshRecentChats(true)");
  h.run("renderConversation()");
  const recent = h.nodes.get("conversation").querySelector(".chat-welcome-recent");
  assert.equal(recent.hidden, false);
  const chats = recent.querySelectorAll(".chat-welcome-chat");
  assert.equal(chats.length, 3);
  assert.match(chats[0].textContent, /Plan del juegoJuego · hace 5 min/);
  assert.match(chats[1].textContent, /Ideas.*Sin proyecto · hace 3 h/);
  await chats[0].onclick();
  assert.equal(h.run("projectId"), 2);
  assert.equal(h.run("conversationId"), "c1");
  assert.equal(h.nodes.get("breadcrumb").textContent, "Plan del juego");
});

test("Chats finds chats of every project by title or project name", async () => {
  const h = harness();
  h.run(`state={...state,projects:[{id:9,name:"Sin proyecto",kind:"general"},{id:2,name:"Rhythm Runner",kind:""}]};projectId=9`);
  const calls = [];
  h.api(async url => {
    calls.push(url);
    if (url === "/api/chat/conversations?project_id=0") return {items:[
      {id:"c1",title:"Combo y carriles",updated_at:"2026-12-01T10:00:00Z",project_id:2,project_name:"Rhythm Runner",project_kind:""},
      {id:"c2",title:"Cómo guardar la configuración",updated_at:"2026-12-02T10:00:00Z",project_id:9,project_name:"Sin proyecto",project_kind:"general"}]};
    return {items:[]};
  });
  h.nodes.get("history-search").value = "rhythm";
  await h.run("searchChats()");
  const list = h.nodes.get("history-list");
  assert.match(list.textContent, /^1 chat encontrado/);
  assert.equal(list.querySelectorAll(".conversation-card").length, 1);
  assert.match(list.querySelector(".conversation-card").textContent, /Combo y carrilesRhythm Runner/);
  h.nodes.get("history-search").value = "como configuracion";
  await h.run("searchChats()");
  assert.match(list.querySelector(".conversation-card").textContent, /Cómo guardar la configuración/);
  assert.equal(calls.filter(url => url === "/api/chat/conversations?project_id=0").length, 1, "One read while searching");
  h.nodes.get("history-search").value = "nada parecido";
  await h.run("searchChats()");
  assert.match(list.textContent, /Ningún chat coincide/);
  // Empty search: back to the project's chats.
  h.nodes.get("history-search").value = "";
  await h.run("searchChats()");
  assert.match(list.textContent, /Chats sin proyecto/);
});

// 0.1.71 · Avisos (workbench/notices.py), the LinkedIn post of the week and Muse.
function noticesState(extra = {}) {
  return {at:"2026-12-03T10:00:00+00:00", counts:{urgente:1, importante:1, info:4}, items:[
    {id:"vence:a", kind:"vence", level:"urgente", icon:"⏳", title:"«Controls Intern» cierra mañana", text:"Te interesa. Manda tu CV antes de que cierre.",
     action:{label:"Ver vacantes", place:"jobs"}, rank:1, since:"2026-12-03T10:00:00+00:00"},
    {id:"racha:2026-11-30:importante:post", kind:"racha", level:"importante", icon:"🔥", title:"Tu racha de 3 semanas está en riesgo",
     text:"Te falta 1 post de LinkedIn · quedan 3 días.", action:{label:"Ir a LinkedIn", place:"jobs-linkedin"}, rank:3, since:"2026-12-03T10:00:00+00:00"},
    ...["a", "b", "c", "d"].map((key, index) => ({id:"info:" + key, kind:"premio", level:"info", icon:"🎁", title:"Aviso " + key, text:"Para saber.",
     action:{label:"Abrir tienda", place:"game"}, rank:60 + index, since:"2026-12-03T10:00:00+00:00"}))], ...extra};
}

test("the bell counts what matters, opens by itself once and lists notices most urgent first", async () => {
  const h = harness();
  let data = noticesState();
  h.api(async url => url === "/api/notices" ? data : url.startsWith("/api/jobs/state") ? jobsState({game:gameState()}) : {items:[]});
  await h.run("refreshNotices(true)");
  const panel = h.nodes.get("notices-panel"), count = h.nodes.get("notices-count");
  assert.equal(count.hidden, false); assert.equal(count.textContent, "2"); assert.equal(count.classList.contains("urgent"), true);
  assert.equal(panel.hidden, false, "Something urgent and new: the panel opens by itself");
  const rows = h.nodes.get("notices-list").children;
  assert.equal(rows.length, 5, "Four notices and «Ver 2 más»");
  assert.match(rows[0].textContent, /«Controls Intern» cierra mañana.*Urgente/);
  assert.equal(rows[0].className, "notice urgente");
  assert.equal(rows[4].textContent, "Ver 2 más");
  rows[4].click();
  assert.equal(h.nodes.get("notices-list").children.length, 7);
  assert.equal(h.nodes.get("notices-list").children.at(-1).textContent, "Ver menos");
  // Opening the action goes to the right place and closes the panel.
  await h.nodes.get("notices-list").children[1].querySelectorAll("button")[0].click(); await tick();
  assert.equal(panel.hidden, true);
  assert.equal(h.nodes.get("jobs-tab-linkedin").hidden, false);
  // Already shown today: it does not open again by itself, the bell keeps the count.
  await h.run("refreshNotices(true)");
  assert.equal(panel.hidden, true);
  // A new important notice opens it again.
  data = noticesState({items:[{id:"buscar:x", kind:"buscar", level:"importante", icon:"🔎", title:"Ya toca buscar empleos nuevos", text:"La última búsqueda fue hace 9 días.",
    action:{label:"Ir a Empleo", place:"jobs"}, rank:10}, ...noticesState().items]});
  await h.run("refreshNotices(true)");
  assert.equal(panel.hidden, false);
  assert.equal(h.nodes.get("notices-count").textContent, "3");
});

test("hiding a notice keeps it away until tomorrow and only info makes a quiet dot", async () => {
  const h = harness();
  h.api(async url => url === "/api/notices" ? noticesState() : {items:[]});
  await h.run("refreshNotices()");
  assert.equal(h.nodes.get("notices-panel").hidden, true, "Without auto it waits for the bell");
  h.nodes.get("notices-open").click();
  assert.equal(h.nodes.get("notices-panel").hidden, false);
  assert.equal(h.nodes.get("notices-open").getAttribute("aria-expanded"), "true");
  for (const id of ["vence:a", "racha:2026-11-30:importante:post"]) h.run(`hideNotice(${JSON.stringify(id)})`);
  const hidden = JSON.parse(h.storage.get("dobby.notices-hidden.v1"));
  assert.deepEqual(Object.keys(hidden), ["vence:a", "racha:2026-11-30:importante:post"]);
  assert.equal(h.nodes.get("notices-count").classList.contains("quiet"), true);
  assert.equal(h.nodes.get("notices-count").textContent, "");
  assert.match(h.nodes.get("notices-sub").textContent, /Nada urgente/);
  // A day later they are back.
  h.storage.set("dobby.notices-hidden.v1", JSON.stringify({"vence:a":"2000-01-01"}));
  h.run("renderNotices()");
  assert.equal(h.nodes.get("notices-count").textContent, "2");
  h.nodes.get("notices-close").click();
  assert.equal(h.nodes.get("notices-panel").hidden, true);
});

test("a waiting version also shows in Avisos, and an empty list says all is well", async () => {
  const h = harness();
  h.api(async url => url === "/api/version" ? newerVersion() : url === "/api/notices" ? {items:[], counts:{}, at:""} : {reopening:true});
  await h.run("refreshNotices()");
  h.nodes.get("notices-open").click();
  assert.match(h.nodes.get("notices-list").textContent, /Todo en orden/);
  await h.run("refreshAppVersion()");
  assert.equal(h.nodes.get("notices-count").textContent, "1");
  assert.match(h.nodes.get("notices-list").textContent, /Hay una versión nueva de DOBBY/);
  assert.match(h.nodes.get("notices-list").textContent, /Reabrir ahora/);
});

test("weeks with LinkedIn topics pending ask for a post in the game card", async () => {
  const h = harness();
  h.api(async url => url.startsWith("/api/jobs/state") ? jobsState({game:gameState({week:{...gameState().week, count:2, needs_post:true, posts:0}})}) : {items:[]});
  await h.run("refreshJobs()");
  assert.match(h.nodes.get("jobs-game-strip").textContent, /Esta semana 2 de 2 · falta 1 post/);
  const summary = h.nodes.get("game-summary").textContent;
  assert.match(summary, /Te falta 1 post de LinkedIn · quedan 2 días/);
  assert.match(summary, /esta semana cuenta también 1 post/);
  assert.equal(h.run("weekMissing({goal:2,count:0,needs_post:true,posts:0})"), "Te faltan 2 CVs y 1 post de LinkedIn");
  assert.equal(h.run("weekMissing({goal:1,count:0})"), "Te falta 1 CV");
});

test("Ya lo publiqué shows the coins of the post", async () => {
  const h = harness();
  h.api(async url => url === "/api/jobs/project/archive" ? {archived:true, game:{balance:300, changes:[{reason:"linkedin_post", coins:50}, {reason:"weekly_goal", coins:50}]}}
    : url.startsWith("/api/jobs/state") ? jobsState({game:gameState()}) : url === "/api/notices" ? {items:[]} : {items:[]});
  await h.run('archiveJobProject("plc", true)');
  assert.equal(h.nodes.get("toast").textContent, "Proyecto retirado de pendientes. Su información y sus borradores se conservan. +100 monedas · ¡Meta de la semana cumplida! · Tienes 🪙 300.");
  assert.ok(h.apiCalls.some(([url]) => url === "/api/notices"), "Avisos refresh after it");
});

test("Ajustes explains how Muse sends the notices to WhatsApp and copies its task", async () => {
  const h = harness();
  let status = {active:true, found:true, folder:"G:\\Mi unidad\\DOBBY-celular", last_export:"2026-12-03T10:00:00+00:00", applied:0, script:"x", version:"0.1.71",
    muse:{on:true, available:true, file:"G:\\Mi unidad\\DOBBY-celular\\Avisos de DOBBY.txt", written:"2026-12-03T10:01:00+00:00", prompt:"Todos los días a las 9:00 abre «Avisos de DOBBY»."}};
  h.run("globalThis.copiedForTest=[];navigator.clipboard.writeText=async text=>{copiedForTest.push(text);}");
  h.api(async (url, data) => {
    if (url === "/api/mobile/status") return status;
    if (url === "/api/mobile/muse") { status = {...status, muse:{...status.muse, on:data.on}}; return status; }
    return {items:[]};
  });
  h.nodes.get("notices-whatsapp").click(); await tick(); await tick();
  const body = h.nodes.get("settings-body");
  assert.equal(h.nodes.get("settings").hidden, false);
  assert.match(body.textContent, /Muse y WhatsApp/);
  assert.match(body.textContent, /Avisos de DOBBY\.txt · actualizado/);
  assert.match(body.textContent, /Conecta mi Google Drive/);
  assert.match(body.textContent, /Muse Code, que se paga aparte/);
  await body.querySelectorAll("button").find(button => button.textContent === "Copiar el texto para Muse").click(); await tick();
  same(h.read("copiedForTest"), ["Todos los días a las 9:00 abre «Avisos de DOBBY»."]);
  const toggle = body.querySelectorAll("input").filter(input => input.type === "checkbox").at(-1);
  toggle.checked = false; await toggle.onchange(); await tick();
  same(h.apiCalls.find(([url]) => url === "/api/mobile/muse")[1], {on:false});
  assert.doesNotMatch(h.nodes.get("settings-body").textContent, /Copiar el texto para Muse/);
});

// 0.1.72 · DOBBY como centro de apps, tareas que dan monedas y compras que te ganas.
test("the empty desk shows DOBBY's apps with their line, opens one and opens it alone", async () => {
  const h = harness();
  h.run("recentReady=true;globalThis.opened=[];globalThis.open=(url)=>{globalThis.opened.push(url);}");
  h.api(async (url, data) => {
    if (url === "/api/apps") return {lines:{empleo:"Esta semana 1 de 2 CVs", racha:"🔥 3 semanas · 🪙 250", tareas:"1 de 2 de hoy · ⚡ 4 días"}};
    if (url === "/api/apps/open") return {opened:false, url:"http://127.0.0.1:8765/?app=" + data.app};
    if (url === "/api/game/state") return gameState();
    if (url.startsWith("/api/jobs/state")) return jobsState({game:gameState()});
    return {items:[]};
  });
  h.run("renderConversation()");
  await h.run("refreshAppLines(true)");
  const tiles = h.nodes.get("conversation").querySelectorAll(".app-tile");
  assert.equal(tiles.length, 7);
  assert.match(tiles[2].textContent, /Tareas1 de 2 de hoy · ⚡ 4 días/);
  assert.match(tiles[5].textContent, /Finanzas.*En camino/);
  assert.equal(tiles[5].querySelector(".app-open").disabled, true);
  assert.equal(tiles[5].querySelector(".app-alone"), null, "What is still to come cannot open alone");
  await tiles[2].querySelector(".app-open").onclick(); await tick();
  assert.equal(h.nodes.get("utility-panel").hidden, false);
  assert.equal(h.nodes.get("game").hidden, false);
  assert.equal(h.nodes.get("game-tasks-box").open, true);
  await tiles[0].querySelector(".app-alone").onclick(); await tick();
  same(h.apiCalls.find(([url]) => url === "/api/apps/open")[1], {app:"empleo"});
  same(h.read("globalThis.opened"), ["http://127.0.0.1:8765/?app=empleo"]);
});

test("an app alone fills the window, makes its Desktop icon and becomes the whole DOBBY if the chat is needed", async () => {
  const h = harness();
  h.api(async (url, data) => url === "/api/apps/shortcut" ? {path:"C:\\Users\\ana\\Desktop\\DOBBY Racha y monedas.lnk", name:"DOBBY Racha y monedas.lnk"}
    : url === "/api/game/state" ? gameState() : url.startsWith("/api/jobs/state") ? jobsState({game:gameState()}) : {items:[]});
  h.run("soloApp='racha';startSolo()"); await tick();
  assert.equal(h.read("document.body.classList.contains('solo-app')"), true);
  assert.equal(h.nodes.get("solo-bar").hidden, false);
  assert.equal(h.nodes.get("solo-name").textContent, "🔥 Racha y monedas");
  assert.equal(h.nodes.get("game").hidden, false);
  await h.nodes.get("solo-shortcut").onclick(); await tick();
  same(h.apiCalls.find(([url]) => url === "/api/apps/shortcut")[1], {app:"racha"});
  assert.match(h.nodes.get("toast").textContent, /«DOBBY Racha y monedas» está en tu Escritorio/);
  h.run("tab('desk')");
  assert.equal(h.read("document.body.classList.contains('solo-app')"), false);
  assert.equal(h.nodes.get("solo-bar").hidden, true);
});

test("tasks give coins once per period, keep the days going, and rewards say what is missing", async () => {
  const h = harness();
  const tasks = [{id:"t1", name:"Gym", coins:30, every:"dia", done:false, fact:null, streak:3},
                 {id:"t2", name:"Leer", coins:20, every:"semana", done:true, fact:"f2", streak:1}];
  let game = gameState({tasks, days:{current:4, best:6, today:false, week:[true, true, false, false, false, false, false]}, rules:{...gameState().rules, cv_sent:100}});
  h.api(async (url, data) => {
    if (url.startsWith("/api/jobs/state")) return jobsState({game});
    if (url === "/api/game/task/done") { game = {...game, balance:280, days:{current:5, best:6, today:true, week:[true, true, true, false, false, false, false]}, tasks:[{...tasks[0], done:true, fact:"f1", streak:4}, tasks[1]]};
      return {changes:[{reason:"task", coins:30}], balance:280, state:game}; }
    if (url === "/api/game/undo") return {...game, tasks};
    if (url === "/api/game/task") return {...game, tasks:[...tasks, {id:"t3", name:data.name, coins:data.coins, every:data.every, done:false, fact:null, streak:0}]};
    if (url === "/api/game/reward") return {...game, rewards:[...game.rewards, {id:"r3", name:data.name, price:data.price}]};
    return {items:[]};
  });
  await h.run("refreshJobs()");
  // 0.1.73: the big flame with the days in a row, and the week in dots (racha.css).
  const hero = () => h.nodes.get("game-hero").children[0];
  assert.match(hero().textContent, /^4días seguidosHaz algo hoy para no perderla.*LMXJVSD$/);
  assert.equal(hero().className.includes("lit"), false);
  assert.equal(hero().querySelectorAll(".duo-day").filter(day => day.className.includes(" on")).length, 2);
  const rows = h.nodes.get("game-tasks").querySelectorAll(".game-task");  // 0.1.80: inside «Sin sección» (this game has no sections).
  assert.equal(rows.length, 2);
  assert.match(h.nodes.get("game-tasks").children[0].textContent, /^📌Sin sección0 de 1 hoy＋ Añadir aquí/);
  assert.match(rows[0].textContent, /Gymcada día · 🪙 30 · 🔥 3 días/);
  assert.match(rows[1].textContent, /Leercada semana · 🪙 20 · 🔥 1 semana/);
  assert.equal(rows[1].querySelector(".game-check").disabled, true);
  await rows[0].querySelector(".game-check").onclick(); await tick();
  same(h.apiCalls.find(([url]) => url === "/api/game/task/done")[1], {id:"t1"});
  assert.match(h.nodes.get("toast").textContent, /«Gym» hecha\. \+30 monedas/);
  assert.match(hero().textContent, /^5días seguidos¡Hoy ya cuenta! Mejor racha: 6/);
  assert.equal(hero().className.includes("lit"), true);
  assert.equal(hero().querySelectorAll(".duo-day").filter(day => day.className.includes(" on")).length, 3);
  const undo = h.nodes.get("game-tasks").querySelectorAll(".game-task")[1].querySelectorAll("button").find(button => button.textContent === "Deshacer");
  await undo.onclick(); await tick();
  same(h.apiCalls.find(([url]) => url === "/api/game/undo")[1], {id:"f2"});
  h.nodes.get("game-task-name").value = "Estudiar inglés"; h.nodes.get("game-task-coins").value = "40"; h.nodes.get("game-task-every").value = "dia";
  await h.nodes.get("game-task-form").onsubmit({preventDefault(){}}); await tick();
  same(h.apiCalls.find(([url]) => url === "/api/game/task")[1], {name:"Estudiar inglés", coins:40, every:"dia", times:1, section:"", extra:false});
  // The shop: what each thing still needs, and a price in pounds becomes coins.
  const shop = h.nodes.get("game-shop").textContent;
  assert.match(shop, /Cena fuera.*¡Ya te lo ganaste!/);
  assert.match(shop, /Juego nuevo.*Te faltan 🪙 1,720 · ≈ 18 CVs o 43 tareas/);
  h.nodes.get("game-reward-name").value = "Tenis"; h.nodes.get("game-reward-price").value = "£15";
  await h.nodes.get("game-reward-form").onsubmit({preventDefault(){}}); await tick();
  same(h.apiCalls.find(([url]) => url === "/api/game/reward")[1], {name:"Tenis", price:1500});
});

test("0.1.80: tasks by section, several times a day or week, fixed days, editing a task and the sections", async () => {
  const h = harness();
  const base = {extra:false, days:[], next:null, fact:null, count:0, done:false, can:true, today:true, streak:0, times:1};
  const tasks = [
    {...base, id:"t1", name:"Lavarse los dientes", coins:3, every:"dia", section:"salud", times:3, when:"3 veces al día", count:1, fact:"f1", streak:2},
    {...base, id:"t2", name:"Gym", coins:30, every:"dia", section:"salud", extra:true, when:"cada día", count:1, done:true, fact:"f2", streak:5},
    {...base, id:"t3", name:"Correr", coins:40, every:"semana", section:"salud", times:2, when:"2 veces por semana", count:2, done:true, fact:"f3", can:false, today:false, streak:1},
    {...base, id:"t4", name:"Misa", coins:50, every:"dias", section:"emocional", days:[6], when:"los domingos", can:false, today:false, next:"2026-11-29", streak:3},
    {...base, id:"t5", name:"Hacer el CV", coins:200, every:"una", section:"", when:"una vez", today:false}];
  const sections = [{id:"salud", name:"Salud", icon:"💪", tasks:3, today:2, done:1}, {id:"trabajo", name:"Trabajo", icon:"💼", tasks:0, today:0, done:0},
    {id:"emocional", name:"Emocional", icon:"💛", tasks:1, today:0, done:0}];
  let game = gameState({tasks, sections});
  h.api(async (url, data) => {
    if (url.startsWith("/api/jobs/state")) return jobsState({game});
    if (url === "/api/game/task/done") { game = {...game, tasks:[{...tasks[0], count:2}, ...tasks.slice(1)]}; return {changes:[{reason:"task", coins:3}], balance:253, state:game}; }
    if (url === "/api/game/task" || url === "/api/game/section" || url === "/api/game/section/delete") return game;
    return {items:[]};
  });
  await h.run("refreshJobs()");
  const groups = h.nodes.get("game-tasks").children, row = name => h.nodes.get("game-tasks").querySelectorAll(".game-task").find(item => item.textContent.startsWith(name) || item.querySelector(".game-item-name").textContent === name);
  assert.deepEqual(groups.map(group => group.children[0].querySelector("strong").textContent), ["Salud", "Trabajo", "Emocional", "Sin sección"]);
  assert.match(groups[0].children[0].textContent, /^💪Salud1 de 2 hoy＋ Añadir aquí$/);
  assert.match(groups[1].textContent, /Aún sin tareas/);
  const teeth = row("Lavarse los dientes"), gym = row("Gym"), run = row("Correr"), mass = row("Misa");
  assert.equal(teeth.querySelector(".game-check").textContent, "1");
  assert.equal(teeth.querySelector(".game-check").className, "game-check partial");
  assert.match(teeth.textContent, /3 veces al día · 🪙 3 cada vez · 1 de 3 hoy · 🔥 2 días/);
  assert.equal(gym.querySelector(".game-check").textContent, "+1");
  assert.equal(gym.querySelector(".game-check").disabled, false);
  assert.match(gym.textContent, /cada día · 🪙 30 cada vez · 🔥 5 días · repetirla da más/);
  assert.equal(run.querySelector(".game-check").disabled, true);
  assert.match(run.textContent, /2 veces por semana · 🪙 40 cada vez · 2 de 2 esta semana · 🔥 1 semana/);
  assert.equal(mass.className.includes("later"), true);
  assert.equal(mass.querySelector(".game-check").disabled, true);
  assert.match(mass.textContent, /los domingos · 🪙 50 · toca el domingo 29 nov.* · 🔥 3 domingos/);
  await teeth.querySelector(".game-check").onclick(); await tick();
  same(h.apiCalls.find(([url]) => url === "/api/game/task/done")[1], {id:"t1"});
  assert.match(h.nodes.get("toast").textContent, /«Lavarse los dientes» hecha \(2 de 3 hoy\)\. \+3 monedas/);
  // The form: «＋ Añadir aquí» picks the section; fixed days show the days; «Así queda» says it in words.
  assert.deepEqual(h.nodes.get("game-task-section").options.map(option => option.textContent), ["Sin sección", "💪 Salud", "💼 Trabajo", "💛 Emocional"]);
  h.nodes.get("game-tasks").children[1].children[0].querySelectorAll("button")[0].onclick();
  assert.equal(h.nodes.get("game-task-section").value, "trabajo");
  h.nodes.get("game-task-every").value = "dias"; h.run("updateTaskForm()");
  assert.equal(h.nodes.get("game-task-days").hidden, false);
  assert.equal(h.nodes.get("game-task-preview").textContent, "Elige qué días toca.");
  h.nodes.get("game-task-days").querySelectorAll("[data-day]").filter(box => ["0", "2", "4"].includes(box.dataset.day)).forEach(box => { box.checked = true; });
  h.nodes.get("game-task-times").value = "2"; h.nodes.get("game-task-coins").value = "20"; h.run("updateTaskForm()");
  assert.equal(h.nodes.get("game-task-preview").textContent, "Así queda: 2 veces los lunes, miércoles y viernes · 🪙 20 cada vez");
  h.nodes.get("game-task-coins").value = "3.3"; h.run("updateTaskForm()");
  assert.match(h.nodes.get("game-task-preview").textContent, /^Las monedas van sin decimales \(3 o 4\)\. Si la haces varias veces, usa «Veces»\./);
  h.nodes.get("game-task-every").value = "una"; h.run("updateTaskForm()");
  assert.equal(h.nodes.get("game-task-times").disabled, true);
  // «Editar» fills the form; saving sends the same task with its id.
  row("Misa").querySelectorAll("button").find(button => button.textContent === "Editar").onclick();
  assert.equal(h.nodes.get("game-task-save").textContent, "Guardar cambios");
  assert.equal(h.nodes.get("game-task-cancel").hidden, false);
  h.nodes.get("game-task-name").value = "Misa del domingo";
  await h.nodes.get("game-task-form").onsubmit({preventDefault(){}}); await tick();
  same(h.apiCalls.find(([url]) => url === "/api/game/task")[1], {name:"Misa del domingo", coins:50, every:"dias", times:1, section:"emocional", extra:false, days:[6], id:"t4"});
  assert.equal(h.nodes.get("game-task-save").textContent, "Añadir tarea");
  assert.match(h.nodes.get("toast").textContent, /^Tarea guardada\./);
  // Tus secciones: rename, take one off, make a new one.
  const sectionRows = h.nodes.get("game-sections").children;
  assert.equal(sectionRows.length, 3);
  sectionRows[1].children[1].value = "Trabajo y estudio";
  await sectionRows[1].onsubmit({preventDefault(){}}); await tick();
  same(h.apiCalls.find(([url]) => url === "/api/game/section")[1], {id:"trabajo", name:"Trabajo y estudio", icon:"💼"});
  await h.nodes.get("game-sections").children[2].querySelector(".icon-button").onclick(); await tick();
  same(h.apiCalls.find(([url]) => url === "/api/game/section/delete")[1], {id:"emocional"});
  assert.match(h.nodes.get("toast").textContent, /Quité «Emocional»: sus tareas quedaron en «Sin sección»/);
  h.nodes.get("game-section-name").value = "Estudio"; h.nodes.get("game-section-icon").value = "📚";
  await h.nodes.get("game-section-form").onsubmit({preventDefault(){}}); await tick();
  same(h.apiCalls.filter(([url]) => url === "/api/game/section").at(-1)[1], {name:"Estudio", icon:"📚"});
});

test("0.1.82: a card hands the job to another AI with one click, with the files; outside DOBBY it is copied", async () => {
  const h = harness();
  const card = {id:"1", kind:"pasar_a", label:"Pasar a otra IA", status:"proposed", auto:false, message:null, title:"Para Gemini", body:"Describe los ejercicios de las fotos.",
    to:"Gemini", why:"Gemini ve mejor las fotos.", where:"dobby", note:null, sent:null};
  const outside = {id:"1", kind:"pasar_a", label:"Pasar a otra IA", status:"proposed", auto:false, message:null, title:"Para ChatGPT", body:"Activa GitHub Pages en dobby-celular.",
    to:"ChatGPT", why:"El agente de ChatGPT puede usar tu navegador.", where:"app", note:null, sent:null, app:"https://chatgpt.com/"};
  h.run(`projectId=4;conversationId="c1";messages=[{id:"r1:user",role:"user",content:"Mira mis fotos del gym.",attachments:[{id:"a1",name:"rutina.png",kind:"image",size:10}]},
    {id:"r1:assistant",role:"assistant",content:"Esto lo ve mejor Gemini.",provider:"ChatGPT",dobby_actions:[${JSON.stringify(card)}]},
    {id:"r2:user",role:"user",content:"Y lo de GitHub?"},{id:"r2:assistant",role:"assistant",content:"Eso lo hace mejor el agente de ChatGPT.",provider:"Claude",dobby_actions:[${JSON.stringify(outside)}]}];renderConversation()`);
  const cards = h.nodes.get("conversation").querySelectorAll(".dobby-action");
  assert.match(cards[0].textContent, /^Pasar a GeminiEsperando tu permisoGemini ve mejor las fotos\.Van también tu archivo: rutina\.png/);
  assert.match(cards[1].textContent, /^Para la app de ChatGPTEsperando tu permiso/);
  let sent = null;
  h.api(async (url, data) => {
    if (url === "/api/chat/plan") { sent = data; return {decision:"ready"}; }
    if (url === "/api/chat") return {id:data.id, conversation_id:"c1", answer:"Veo tres ejercicios.", provider:"Gemini"};
    if (url.startsWith("/api/chat/history")) return {conversation_id:"c1", items:[
      {id:"r1:user",role:"user",content:"Mira mis fotos del gym."},{id:"r1:assistant",role:"assistant",content:"Esto lo ve mejor Gemini.",provider:"ChatGPT",dobby_actions:[{...card,status:"done",sent:"x"}]},
      {id:"x:user",role:"user",content:card.body,handoff:{from:"ChatGPT",to:"Gemini",why:card.why}},{id:"x:assistant",role:"assistant",content:"Veo tres ejercicios.",provider:"Gemini"}]};
    return {items:[]};
  });
  await cards[0].querySelectorAll("button").find(button => button.textContent === "Mandar a Gemini").onclick(); await tick(); await tick();
  assert.equal(sent.provider, "Gemini"); assert.equal(sent.task, card.body);
  same(sent.handoff, {request_id:"r1", action_id:"1"}); same(sent.attachment_ids, ["a1"]);
  assert.equal(h.apiCalls.filter(([url]) => url === "/api/chat").length, 1);
  const text = h.nodes.get("conversation").textContent;
  assert.match(text, /↪ ChatGPT → Gemini · con tu permiso/);
  assert.match(text, /Mandado: su respuesta está abajo/);
  assert.match(text, /Veo tres ejercicios\./);
  // Outside DOBBY: copy the message, open the app; the card says «Copiado».
  h.run(`globalThis.copiedForTest=[];navigator.clipboard.writeText=async text=>{copiedForTest.push(text);};messages=[{id:"r2:user",role:"user",content:"Y lo de GitHub?"},
    {id:"r2:assistant",role:"assistant",content:"Eso lo hace mejor el agente de ChatGPT.",provider:"Claude",dobby_actions:[${JSON.stringify(outside)}]}];renderConversation()`);
  h.api(async (url, data) => url === "/api/dobby/action" ? {actions:[{...outside,status:"done"}]} : {items:[]});
  const box = h.nodes.get("conversation").querySelector(".dobby-action");
  const link = box.querySelectorAll("a").find(item => item.textContent === "Abrir ChatGPT ↗");
  assert.equal(link.href, "https://chatgpt.com/");
  await box.querySelectorAll("button").find(button => button.textContent === "Copiar mensaje").onclick(); await tick(); await tick();
  same(h.read("copiedForTest"), [outside.body]);
  same(h.apiCalls.find(([url]) => url === "/api/dobby/action")[1], {request_id:"r2", action_id:"1", choice:"do"});
  assert.match(h.nodes.get("conversation").textContent, /Para la app de ChatGPTCopiado/);
});

test("0.1.82: modes in groups, like Grok: the bar shows Estudio and its dots switch between Aprender and Harto", async () => {
  const h = harness();
  const modes = [{id:1,name:"Aprender",icon:"📚",rules:"Solo pistas."},{id:2,name:"Harto",icon:"😤",rules:"Todo de una vez."},{id:3,name:"Examen",icon:"📝",rules:"Preguntas."}];
  let groups = [{id:1,name:"Estudio",icon:"📚",modes:[1,2]}];
  h.run(`state={projects:[],custom_modes:${JSON.stringify(modes)},mode_groups:${JSON.stringify(groups)}};renderPersonaOptions()`);
  const persona = h.nodes.get("study-mode"), dots = h.nodes.get("persona-dots");
  const labels = () => persona.children.map(option => option.textContent);
  same(labels(), ["Sin modo", "📚 Estudio", "📝 Examen", "＋ Tus modos…"]);
  assert.equal(dots.hidden, true);
  persona.value = "mode:1"; persona.dispatchEvent({type:"change"});
  assert.equal(dots.hidden, false);
  same(dots.children.map(dot => [dot.textContent, dot.getAttribute("aria-pressed")]), [["📚 Aprender", "true"], ["😤 Harto", "false"]]);
  dots.children[1].onclick();
  assert.equal(persona.value, "mode:2");
  assert.equal(h.run("draftForSend().custom_mode"), 2);
  same(dots.children.map(dot => dot.getAttribute("aria-pressed")), ["false", "true"]);
  assert.equal(h.run("modeLabel('mode:2')"), "😤 Estudio · Harto");
  // Leaving and coming back to Estudio keeps Harto, the one chosen last.
  persona.value = ""; persona.dispatchEvent({type:"change"});
  assert.equal(dots.hidden, true);
  assert.equal(persona.children[1].value, "mode:2");
  persona.value = "mode:3"; persona.dispatchEvent({type:"change"});
  assert.equal(dots.hidden, true);  // A mode without a group has no dots.
  // 0.1.104: free mode and Estudio go together: the message carries both, and turning free mode off keeps the mode.
  persona.value = "mode:1"; persona.dispatchEvent({type:"change"});
  h.run('$("persona").value="elfo";lastPersona="elfo"');
  same([h.run("draftForSend().persona"), h.run("draftForSend().custom_mode")], ["elfo", 1]);
  h.run("resetElfMode()");
  same([h.nodes.get("persona").value, persona.value], ["normal", "mode:1"]);
  // Ajustes → Modos: groups, and the group of each mode.
  h.api(async (url, data) => {
    if (url === "/api/modes/group") { groups = [...groups, {id:2, name:data.name, icon:data.icon, modes:[]}]; return groups[1]; }
    if (url === "/api/modes") return {id:4, name:data.name, icon:data.icon, rules:data.rules, group_id:data.group_id};
    if (url === "/api/state") return {projects:[], custom_modes:modes, mode_groups:groups, modes:["Automático"], providers:["Automático"]};
    return {items:[]};
  });
  persona.value = "__modes__"; persona.dispatchEvent({type:"change"}); await tick(); await tick();
  let panel = h.document.querySelectorAll(".settings-panel").find(item => item.dataset.settingsPanel === "modes");
  assert.match(panel.textContent, /Grupos/);
  same(panel.querySelectorAll(".mode-group-title").map(item => item.textContent), ["📚 Estudio", "Sin grupo"]);
  const fresh = panel.querySelectorAll(".mode-group-row").find(row => row.className.includes("new"));
  fresh.querySelectorAll("input")[0].value = "💪"; fresh.querySelectorAll("input")[1].value = "Fitness/Salud";
  await fresh.querySelectorAll("button").find(button => button.textContent === "Crear grupo").onclick(); await tick(); await tick();
  same(h.apiCalls.find(([url]) => url === "/api/modes/group")[1], {name:"Fitness/Salud", icon:"💪"});
  panel = h.document.querySelectorAll(".settings-panel").find(item => item.dataset.settingsPanel === "modes");
  const add = panel.querySelector(".mode-new");
  add.querySelectorAll("input")[1].value = "Entrenador"; add.querySelector("textarea").value = "Rutinas de 30 minutos.";
  const place = add.querySelector("select");
  same(place.children.map(option => option.textContent), ["Sin grupo", "📚 Estudio", "💪 Fitness/Salud"]);
  place.value = "2";
  await add.querySelectorAll("button").find(button => button.textContent === "Crear modo").onclick(); await tick();
  same(h.apiCalls.find(([url]) => url === "/api/modes")[1], {name:"Entrenador", icon:"", rules:"Rutinas de 30 minutos.", group_id:2});
});

test("0.1.83: Computer Use asks with its own options in the chat, lists each step, and Conexiones can check it", async () => {
  const h = harness(), posts = [];
  h.api(async (url, data) => {
    if (url === "/api/elf/decision") { posts.push(data); return {accepted:true}; }
    if (url === "/api/connections/computer") return {ready:false, message:"Para que ChatGPT use tu computadora, enciende Computer Use una vez en la app de Codex."};
    return successfulChatApi(url);
  });
  h.run(`messages=[{id:"thinking-r1",role:"pending",status:"Enviando…",thought:"",seconds:0}];renderConversation()`);
  const question = h.nodes.get("conversation").querySelector(".pending").querySelector(".elf-question");
  const ask = {id:"p9", kind:"computer", tool:"computer-use", provider:"ChatGPT", title:"ChatGPT quiere usar tu computadora (open_app)", target:"Allow Codex to use Google Chrome?",
    note:"computer-use", folder:null, warning:"En Windows, mientras trabaja toma el mouse y el teclado. «No, y detener» lo para.",
    options:[{id:"o0", label:"Permitir"}, {id:"o1", label:"Permitir en esta tarea"}]};
  h.run(`updatePending("r1", ${JSON.stringify({status:"Esperando tu permiso para usar la computadora…", seconds:3, elf:{permission:ask, actions:1, stopping:false}})})`);
  assert.equal(question.querySelector(".elf-title").textContent, "🖱️ ChatGPT quiere usar tu computadora (open_app)");
  assert.equal(question.querySelector(".elf-target").textContent, "Allow Codex to use Google Chrome?");
  assert.match(question.textContent, /toma el mouse y el teclado/);
  const buttons = question.querySelectorAll("button");
  assert.deepEqual(buttons.map(button => button.textContent), ["Permitir", "Permitir en esta tarea", "No", "No, y detener"]);
  buttons[1].click(); await tick();
  same(posts[0], {request_id:"r1", permission_id:"p9", choice:"o1"});
  // The steps it did are listed under the answer.
  h.run(`messages=[{role:"user",content:"Abre Chrome"},{id:"r1:assistant",role:"assistant",content:"Listo, abrí GitHub.",provider:"ChatGPT",persona:"elfo",
    actions:[{kind:"computer",tool:"computer-use",target:"Allow Codex to use Google Chrome? → Permitir en esta tarea",outcome:"approved",ok:true},
             {kind:"computer",tool:"click",target:"click · app: Google Chrome, x: 10, y: 20",outcome:"computer",ok:true}]}];renderConversation()`);
  const text = h.nodes.get("conversation").textContent;
  assert.match(text, /Tu compu/); assert.match(text, /click · app: Google Chrome/); assert.match(text, /en tu computadora/);
  // Conexiones: «Comprobar» asks the Codex app whether Computer Use is on.
  const board = {connections:[{provider:"ChatGPT", program:"Codex", features:[{id:"computer", name:"Usar tu computadora (Computer Use)", where:"elfo", state:"switch",
    on:true, default:true, changed:false, program:"computer_use (plugin de la app de Codex)", what:"Solo en {{free_mode}}."}]}]};
  h.api(async (url) => url === "/api/connections/computer" ? {ready:false, message:"Enciende Computer Use en la app de Codex."} : board);
  h.run(`state.diagnostics = {...(state.diagnostics || {}), providers: [{name: "ChatGPT"}]}`);
  await h.run(`loadToolBoard()`);
  const all = node => [node, ...node.children.flatMap(all)];
  const check = all(h.nodes.get("connection-list")).find(node => node.tagName === "BUTTON" && node.textContent === "Comprobar");
  await check.onclick(); await tick();
  assert.match(h.nodes.get("connection-list").textContent, /⚠️ Enciende Computer Use en la app de Codex\./);
});

test("0.1.84: {{owner}} pastes a plaza, DOBBY says sí / tal vez / no with its reasons and keeps it in Vacantes", async () => {
  const base = jobsState().vacancies[0], h = harness(); let state = jobsState({vacancies:[base]});
  const pasted = {...base, id:"p1", title:"Automation Developer Intern", employer:"Acme Metals Vision Ltd", sources:["Puesta por ti"], state:"nueva",
    stars:{stars:3, fit:"medio", chance:"medias", why:"falta confirmar", source:"DOBBY"},
    insight:{stars:5, verdict:"si", why:"Pide Python y automatización.", pros:["Python y APIs"], cons:["Es remoto"], check:["Si acepta máster"],
             role:"Harías herramientas en Python.", fit:"alto", chance:"medias", provider:"ChatGPT", model:"mini", pasted:true}};
  h.api(async (url, data) => {
    if (url === "/api/jobs/rate") return {vacancy:pasted, verdict:"si", by_ai:true, error:null, existing:false, read_from:null, provider:"ChatGPT", model:"mini"};
    return state;
  });
  h.run('jobsFilter="todas"'); await h.run("refreshJobs()");
  const go = h.nodes.get("jobs-rate-go");
  assert.equal(go.disabled, true);
  h.nodes.get("jobs-rate-text").value = "Intern";
  h.nodes.get("jobs-rate-text").dispatchEvent({type:"input"});
  assert.equal(go.disabled, true); assert.match(h.nodes.get("jobs-rate-status").textContent, /Pega un poco más/);
  h.nodes.get("jobs-rate-text").value = "Automation Developer Intern. Part-time, 20 hours. Python tools, APIs and tests for factory vision.";
  h.nodes.get("jobs-rate-text").dispatchEvent({type:"input"});
  assert.equal(go.disabled, false); assert.equal(h.nodes.get("jobs-rate-status").textContent, "");
  await go.onclick(); await tick();
  const sent = h.apiCalls.find(([url]) => url === "/api/jobs/rate")[1];
  assert.match(sent.text, /Automation Developer/); assert.equal(sent.provider, "Automático");
  const result = h.nodes.get("jobs-rate-result");
  assert.equal(result.hidden, false);
  assert.equal(result.querySelector(".rate-verdict").querySelector("strong").textContent, "Sí te conviene");
  assert.match(result.textContent, /A favor.*Python y APIs/s); assert.match(result.textContent, /En contra.*Es remoto/s);
  assert.match(result.textContent, /Quedó en tus Vacantes/);
  assert.equal(h.nodes.get("jobs-rate-text").value, "");
  assert.match(h.nodes.get("jobs-rate-status").textContent, /Calificada por ChatGPT · mini/);
  // It is also in the list, with the verdict as a chip.
  const cards = h.nodes.get("jobs-list").querySelectorAll(".job-card");
  const card = cards.find(node => node.dataset.id === "p1");
  assert.ok(card); assert.match(card.querySelector(".job-insight").textContent, /Sí te conviene/);
});

test("0.1.88: «CV para esta plaza» gives a CV he already has or a new one, and Tus CV lists them with their focus", async () => {
  const base = jobsState().vacancies[0], h = harness();
  const mine = {id:"cv1", title:"CV software", focus:"Programación", language:"en", source:"subido", pdf:true, html:false, pages:1, used:[], text_chars:900,
                created_at:"2026-12-10T18:00:00Z"};
  const made = {id:"cv2", title:"Automation Developer Intern · Acme Metals", focus:"Programación y automatización de software", language:"en", source:"dobby",
                provider:"Gemini", vacancy_id:"v1", vacancy_title:"Automation Developer Intern", pdf:true, html:true, pages:1, used:["v1"], text_chars:1500,
                created_at:"2026-12-10T18:10:00Z"};
  let cvs = {items:[mine], removed:[], focus_hints:["Programación y software", "Manufactura y procesos"]};
  h.api(async (url, data) => {
    if (url === "/api/jobs/cv/for") {
      if (!data.new) { mine.used = ["v1"]; return {action:"reused", cv:mine, why:"Ya destaca Python y pruebas.", tips:["Pon CityHack arriba"], checked:1, provider:"ChatGPT", model:"mini"}; }
      cvs = {...cvs, items:[made, mine]};
      return {action:"made", cv:made, why:"Prioricé DOBBY y CityHack.", confirm:["Fechas del máster"], pages:1, printed:true, provider:"Gemini", model:"flash", checked:0};
    }
    if (url === "/api/jobs/cvs/add") return {cv:{...mine, id:"cv3", title:"CV manufactura", focus:data.focus}, readable:Boolean(data.text)};
    if (url === "/api/jobs/cvs/update") { cvs = {...cvs, items:cvs.items.map(cv => cv.id === data.id ? {...cv, focus:data.focus} : cv)}; return {cv:{}}; }
    return jobsState({vacancies:[base], cvs});
  });
  h.run('jobsFilter="todas"'); await h.run("refreshJobs()");
  assert.match(h.nodes.get("jobs-cvs-count").textContent, /· 1/);
  assert.match(h.nodes.get("jobs-cvs-list").textContent, /CV software.*Programación.*Inglés.*1 página.*Subido por ti/s);
  const card = () => h.nodes.get("jobs-list").querySelectorAll(".job-card")[0];
  const button = card().querySelector(".jobs-actions").querySelectorAll("button").find(node => node.textContent === "CV para esta plaza");
  await button.onclick(); await tick();
  assert.deepEqual(JSON.parse(JSON.stringify(h.apiCalls.find(([url]) => url === "/api/jobs/cv/for")[1])), {vacancy_id:"v1", new:false});
  let box = card().querySelector(".job-cv");
  assert.match(box.textContent, /Te sirve un CV que ya tienes/); assert.match(box.textContent, /«CV software»/);
  assert.match(box.textContent, /Pon CityHack arriba/);
  const download = box.querySelectorAll("a").find(node => node.textContent === "Descargar PDF");
  assert.equal(download.href, "/api/jobs/cv/file?id=cv1"); assert.equal(download.getAttribute("download"), "");
  // He wants a fresh one anyway.
  await box.querySelectorAll("button").find(node => node.textContent === "Hacer uno nuevo de todos modos").onclick(); await tick();
  assert.equal(h.apiCalls.filter(([url]) => url === "/api/jobs/cv/for").pop()[1].new, true);
  box = card().querySelector(".job-cv");
  assert.match(box.textContent, /CV nuevo para esta plaza/); assert.match(box.textContent, /Fechas del máster/);
  assert.match(box.textContent, /Lo escribió Gemini · flash/);
  assert.match(h.nodes.get("jobs-cvs-list").textContent, /Hecho por DOBBY con Gemini/);
  // Change a CV's focus right in the list.
  const row = h.nodes.get("jobs-cvs-list").querySelectorAll(".cv-row").find(node => node.dataset.id === "cv1");
  row.querySelectorAll("button").find(node => node.textContent === "Cambiar enfoque").onclick();
  const editing = h.nodes.get("jobs-cvs-list").querySelectorAll(".cv-row").find(node => node.dataset.id === "cv1");
  editing.querySelectorAll("input")[0].value = "Programación y software";
  await editing.querySelectorAll("button").find(node => node.textContent === "Guardar").onclick(); await tick();
  assert.equal(h.apiCalls.find(([url]) => url === "/api/jobs/cvs/update")[1].focus, "Programación y software");
  // Add a CV he already has: PDF.js reads its text here, without AI.
  h.run(`globalThis.dobbyPdfjs={getDocument:()=>({promise:Promise.resolve({numPages:1,destroy(){},getPage:async()=>({getTextContent:async()=>({items:[{str:"PLC and Lean",hasEOL:true},{str:"Six Sigma"}]})})})})};`);
  assert.equal(h.nodes.get("cv-add").disabled, true);
  h.nodes.get("cv-file").files = [{name:"CV manufactura.pdf", type:"application/pdf", size:4, arrayBuffer:async () => new Uint8Array([37, 80, 68, 70]).buffer}];
  h.nodes.get("cv-focus").value = "Manufactura";
  h.nodes.get("cv-focus").dispatchEvent({type:"input"});
  assert.equal(h.nodes.get("cv-add").disabled, false);
  await h.nodes.get("cv-add").onclick(); await tick();
  const sent = h.apiCalls.find(([url]) => url === "/api/jobs/cvs/add")[1];
  assert.equal(sent.text, "PLC and Lean\nSix Sigma"); assert.equal(sent.focus, "Manufactura"); assert.equal(sent.data_base64, "JVBERg==");
  assert.match(h.nodes.get("cv-add-status").textContent, /Agregado: «CV manufactura»/);
});

test("0.1.104: «Elegir viñetas»: bullets are chips you switch on and off, ✨ IA marks the AI's picks, and the PDF is made again", async () => {
  const h = harness();
  const made = {id:"cv2", title:"Automation Developer Intern · Acme Metals", focus:"Programación", language:"en", source:"dobby", provider:"Gemini",
                pdf:true, html:true, pages:1, used:[], text_chars:1500, editable:true, created_at:"2026-12-10T18:10:00Z"};
  const mine = {id:"cv1", title:"CV software", focus:"Programación", language:"en", source:"subido", pdf:true, html:false, pages:1, used:[], text_chars:900,
                editable:false, created_at:"2026-12-10T18:00:00Z"};
  const parts = {education:[{title:"MSc AI (in progress)", place:"Hull", dates:"2026", on:true, ai:true, points:[]}],
                 experience:[{title:"DOBBY", place:"Personal project", dates:"2026", on:true, ai:true,
                              points:[{text:"Defined requirements and tests.", on:true, ai:true}, {text:"Wrote 1,000+ automated tests.", on:false, ai:false}]},
                             {title:"Rhythm Runner", place:"Personal game", dates:"", on:false, ai:false, points:[{text:"Designed the levels.", on:false, ai:false}]}]};
  h.api(async (url, data) => {
    if (url === "/api/jobs/cvs/bullets") return {id:data.id, words:300, ...JSON.parse(JSON.stringify(parts))};
    if (url === "/api/jobs/cvs/choose") {
      const back = JSON.parse(JSON.stringify(parts));
      ["education", "experience"].forEach(key => back[key].forEach((row, index) => { row.on = data[key][index].on; row.points.forEach((point, n) => { point.on = data[key][index].points[n]; }); }));
      return {cv:made, pages:1, printed:true, words:320, ...back};
    }
    return jobsState({vacancies:[], cvs:{items:[made, mine], removed:[], focus_hints:[]}});
  });
  await h.run("refreshJobs()");
  const row = id => h.nodes.get("jobs-cvs-list").querySelectorAll(".cv-row").find(node => node.dataset.id === id);
  assert.equal(row("cv1").querySelectorAll("button").some(node => node.textContent === "✏️ Elegir viñetas"), false);  // A PDF of his: nothing to choose.
  await row("cv2").querySelectorAll("button").find(node => node.textContent === "✏️ Elegir viñetas").onclick(); await tick();
  let panel = row("cv2").querySelector(".cv-pick");
  assert.match(panel.textContent, /Formación.*MSc AI.*Proyectos y experiencia.*DOBBY.*Rhythm Runner/s);
  let chips = panel.querySelectorAll(".cv-point");
  same(chips.map(chip => [chip.getAttribute("aria-pressed"), chip.textContent.includes("✨ IA")]), [["true", true], ["false", false], ["false", false]]);
  assert.equal(chips[2].disabled, true);  // Rhythm Runner is off: its bullets wait.
  const save = () => row("cv2").querySelector(".cv-pick").querySelectorAll("button").find(node => /Guardar y rehacer PDF|Rehaciendo/.test(node.textContent));
  assert.equal(save().disabled, true);  // Nothing changed yet.
  chips[1].onclick();
  const entries = row("cv2").querySelector(".cv-pick").querySelectorAll(".cv-pick-entry");
  entries[2].querySelector("input").checked = true; entries[2].querySelector("input").onchange();
  panel = row("cv2").querySelector(".cv-pick");
  assert.match(panel.querySelector(".cv-pick-words").textContent, /≈ 3\d\d palabras · cabe en una página/);
  assert.equal(save().disabled, false);
  await save().onclick(); await tick();
  same(h.apiCalls.find(([url]) => url === "/api/jobs/cvs/choose")[1], {id:"cv2", education:[{on:true, points:[]}],
       experience:[{on:true, points:[true, true]}, {on:true, points:[false]}]});
  assert.match(row("cv2").querySelector(".cv-pick").textContent, /Listo: el PDF se rehízo en 1 página/);
  // «Volver a lo de la IA» puts back what the AI chose.
  row("cv2").querySelector(".cv-pick").querySelectorAll("button").find(node => node.textContent === "Volver a lo de la IA").onclick();
  same(row("cv2").querySelector(".cv-pick").querySelectorAll(".cv-point").map(chip => chip.getAttribute("aria-pressed")), ["true", "false", "false"]);
});

test("0.1.89: Conexiones is a tab of Ajustes; the rail has no Conexiones button and old links still get there", async () => {
  const h = harness();
  h.api(async url => {
    if (url === "/api/chat/usage") return {app:null, connections:[]};
    if (url === "/api/connections/tools") return {connections:[]};
    return successfulChatApi(url);
  });
  assert.equal([...h.document.querySelectorAll(".nav")].some(item => item.dataset.tab === "connections"), false);
  assert.ok(h.nodes.get("settings").contains(h.nodes.get("connection-list")));
  h.run("tab('connections')"); await tick();
  assert.equal(h.nodes.get("utility-panel").dataset.tab, "settings");
  assert.equal(h.nodes.get("settings-panel-connections").hidden, false);
  const look = () => h.nodes.get("settings-body").querySelectorAll(".settings-panel").find(panel => panel.dataset.settingsPanel === "look");
  assert.equal(look().hidden, true);
  assert.equal(h.nodes.get("settings-tab-btn-connections").getAttribute("aria-selected"), "true");
  assert.ok(h.apiCalls.some(([url]) => url === "/api/chat/usage")); assert.ok(h.apiCalls.some(([url]) => url === "/api/connections/tools"));
  // Another tab and back: it reads the accounts again.
  h.nodes.get("settings-tab-btn-look").onclick();
  assert.equal(h.nodes.get("settings-panel-connections").hidden, true);
  const before = h.apiCalls.filter(([url]) => url === "/api/connections/tools").length;
  h.nodes.get("settings-tab-btn-connections").onclick(); await tick();
  assert.equal(h.apiCalls.filter(([url]) => url === "/api/connections/tools").length, before + 1);
  // The search of Ajustes finds it too.
  h.nodes.get("settings-search").value = "conexión"; h.nodes.get("settings-search").dispatchEvent({type:"input"});
  assert.equal(h.nodes.get("settings-panel-connections").hidden, false);
});

test("0.1.90: Ajustes changes DOBBY's language and it is remembered", async () => {
  const h = harness(); h.api(async url => successfulChatApi(url));
  h.run("tab('settings')"); h.run("showSettingsTab('look')");
  const pick = h.nodes.get("settings-body").querySelectorAll("button").find(node => node.textContent === "English");
  pick.onclick();
  const nav = [...h.document.querySelectorAll(".nav")].find(item => item.dataset.tab === "jobs");
  assert.equal(nav.getAttribute("title"), "Jobs");
  assert.equal(h.nodes.get("panel-title").textContent, "Settings");
  assert.equal(h.nodes.get("task").getAttribute("placeholder"), "Write what you need to do.");
  assert.equal(h.read("localStorage.getItem('dobby.idioma')"), "en");
  h.nodes.get("settings-body").querySelectorAll("button").find(node => node.textContent === "Español (Latinoamérica)").onclick();
  assert.equal(nav.getAttribute("title"), "Empleo");
});

test("0.1.92: phone Empleo shows stars and the verdict, folds the rest and asks the PC for a CV or a rating", async () => {
  const writes = [];
  const pc = {format:"dobby-pc-1", applied:[], game:{events:[]}, featured:[],
    vacancies:[{id:"v1", title:"PLC Technician", employer:"Hull Robotics", location:"Hull", state:"nueva", stars:4,
                rating:{stars:4, verdict:"si", why:"Pide PLC y medio tiempo.", who:"según ChatGPT", pros:["PLC"], cons:["Turnos"], check:[]}, cv:null},
               {id:"v2", title:"Controls Intern", employer:"Acme", state:"interesa", stars:2, rating:{stars:2, verdict:"no", why:"Pide 40 h."},
                cv:{id:"11111111-2222-4333-8444-555555555555", title:"Controls Intern", focus:"Automatización", pdf:true}}],
    cvs:[{id:"11111111-2222-4333-8444-555555555555", title:"Controls Intern", focus:"Automatización", language:"en", pages:1, pdf:true}],
    job_answers:{}};
  const h = phoneBrowser({datos:() => ({pc:JSON.stringify(pc), celular:null, vivo:null}), guardar:text => { writes.push(JSON.parse(text)); return text; }});
  await tick();
  h.document.querySelector('.m-nav[data-tab="jobs"]').dispatchEvent({type:"click"});
  const jobs = h.nodes.get("m-jobs"), cards = () => jobs.querySelectorAll(".m-job");
  const first = cards().find(card => /PLC Technician/.test(card.textContent));
  assert.match(first.textContent, /★★★★☆/); assert.match(first.textContent, /Sí te conviene/);
  assert.match(first.querySelector(".m-more").textContent, /Pide PLC.*A favor.*PLC.*En contra.*Turnos/s);
  const second = cards().find(card => /Controls Intern/.test(card.textContent));
  assert.ok(second.querySelectorAll("button").some(node => node.textContent === "📄 Descargar CV"));
  assert.match(jobs.textContent, /Tus CV · 1/);
  first.querySelectorAll("button").find(node => node.textContent === "📄 CV para esta plaza").dispatchEvent({type:"click"});
  await tick();
  const asked = writes.at(-1).job_requests;
  assert.equal(asked.length, 1); assert.equal(asked[0].kind, "cv"); assert.equal(asked[0].vacancy, "v1");
  const again = cards().find(card => /PLC Technician/.test(card.textContent));
  assert.ok(again.querySelectorAll("button").some(node => node.textContent === "⏳ CV pedido a tu PC" && node.disabled));
  assert.match(jobs.textContent, /⏳ CV para «PLC Technician»/);
  // Rate a plaza he found.
  const tool = jobs.querySelectorAll(".m-tool")[0];
  tool.querySelectorAll("textarea")[0].value = "Automation intern, part time, Python and PLC, 20 hours a week, students welcome in Hull.";
  tool.querySelectorAll("button").find(node => node.textContent === "Calificar").dispatchEvent({type:"click"});
  await tick();
  assert.deepEqual(writes.at(-1).job_requests.map(item => item.kind).sort(), ["cv", "rate"]);
});

test("0.1.104: phone LinkedIn shows drafts, scheduled and published posts and asks the PC to write, edit, publish and schedule, with «¿Seguro?» first", async () => {
  const writes = [];
  const pc = {format:"dobby-pc-1", applied:[], game:{events:[]}, featured:[], vacancies:[], cvs:[], job_answers:{},
    linkedin:{connected:true, name:"Ana Prueba", profile_url:"https://www.linkedin.com/in/carlos/", topics:[{id:"brazo", title:"Brazo robótico"}],
      posts:[{id:"d1", title:"Post de LinkedIn · Brazo", text:"Terminé mi brazo robótico.", rev:"r1", status:"draft", photos:2, provider:"Gemini", warnings:[]},
             {id:"d2", title:"Post de LinkedIn · Visión", text:"Clasificador con OpenCV.", rev:"r2", status:"scheduled", scheduled_at:"2026-12-20T09:30:00+00:00", schedule:"s2", photos:0, warnings:[]},
             {id:"d0", title:"Post de LinkedIn · Hackathon", text:"Ganamos.", rev:"r0", status:"published", published_at:"2026-12-01T10:00:00+00:00", photos:0, warnings:[]}]}};
  const h = phoneBrowser({datos:() => ({pc:JSON.stringify(pc), celular:null, vivo:null}), guardar:text => { writes.push(JSON.parse(text)); return text; }});
  await tick();
  h.document.querySelector('.m-nav[data-tab="jobs"]').dispatchEvent({type:"click"});
  const tool = () => h.nodes.get("m-jobs").querySelectorAll(".m-li")[0];
  const post = id => tool().querySelectorAll(".m-li-post").find(card => card.textContent.includes(id));
  const press = (card, label) => card.querySelectorAll("button").find(node => node.textContent === label).dispatchEvent({type:"click"});
  assert.match(tool().textContent, /LinkedIn · 2 por publicar/);
  assert.match(tool().textContent, /Conectado como Ana Prueba/);
  assert.match(tool().textContent, /Por publicar · 2.*Brazo.*Borrador.*📷 2 fotos.*Visión.*Programado.*Publicados · 1.*Hackathon.*Publicado/s);
  // «Publicar» asks first; only «Sí, publicar» sends the request, confirmed, with the text revision he saw.
  press(post("Brazo"), "🚀 Publicar");
  assert.match(post("Brazo").textContent, /¿Publicar ahora en LinkedIn\?.*con 2 fotos.*Ana Prueba/s);
  assert.equal(writes.length, 0);
  press(post("Brazo"), "Sí, publicar"); await tick();
  same(writes.at(-1).job_requests.map(item => [item.kind, item.draft, item.rev, item.confirmed]), [["li_publish", "d1", "r1", true]]);
  assert.match(post("Brazo").textContent, /⏳ Tu PC lo está haciendo/);
  // Cancel the scheduled one, and ask for a new post about a project.
  press(post("Visión"), "Cancelar programación"); await tick();
  assert.deepEqual(writes.at(-1).job_requests.map(item => item.kind).sort(), ["li_cancel", "li_publish"]);
  press(tool(), "Escribir con IA en mi PC"); await tick();
  const written = writes.at(-1).job_requests.find(item => item.kind === "li_post");
  assert.equal(written.project, "brazo");
});

test("Mexico Thursday and London Friday use the same instant and convert 274 coins for display", () => {
  const h = harness();
  const result = h.read(`(() => {
    const when = "2026-12-11T02:28:00Z", region = DobbyRegion;
    region.adopt({zone:"America/Mexico_City",currency:"MXN",rate:20,updated_at:"2026-12-11T03:00:00.000Z"});
    return [region.day(when), region.day(when,"Europe/London"), region.parts(when).hour, region.money("2.74"),
      region.pounds("54.80"), rewardPrice("MX$54.80",{coins_per_pound:100}), region.movement("Canje · £2.74")];
  })()`);
  assert.deepEqual(result, ["2026-12-10","2026-12-11","20","MX$54.80","2.74",274,"Canje · MX$54.80"]);
});

test("phone saves manual region to Drive, then reads it on another device", async () => {
  let remote;
  const reply = {datos:()=>({pc:"{}",celular:remote||null,vivo:null}), guardar:text=>remote=text};
  const phone = phoneBrowser(reply); await tick();
  phone.document.querySelector('[data-tab="style"]').dispatchEvent({type:"click"});
  const box = phone.nodes.get("m-style").querySelectorAll(".m-box").find(x=>x.textContent.includes("Hora y moneda"));
  const [zone,currency] = box.querySelectorAll("select");
  zone.value="America/Tijuana"; currency.value="MXN"; box.querySelector("input").value="21";
  box.querySelector("button").dispatchEvent({type:"click"}); await tick(); await tick();
  assert.equal(JSON.parse(remote).region.zone,"America/Tijuana");
  const other = phoneBrowser(reply); await tick();
  const stored = JSON.parse(other.storage.get("dobby.region.v1"));
  assert.equal(stored.currency,"MXN"); assert.equal(stored.rate,21);
});

test("0.1.96: phone dock has {{free_mode}} and Vacantes; {{free_mode}} asks permission on the phone; notifications; 4 recent chats; rotating tasks", async () => {
  const writes = [];
  const now = new Date().toISOString();
  const tasks = ["Uno","Dos","Tres","Cuatro","Cinco","Seis"].map((name, index) => ({id:"t" + index, name, every:"dia", times:1, coins:1}));
  const chats = ["Alfa","Beta","Gamma","Delta","Épsilon","Zeta"].map((title, index) => ({id:"00000000-0000-4000-8000-00000000000" + index, title, at:now,
    messages:index === 2 ? [{role:"user", text:"¿Qué onda con el permiso de conducir en Reino Unido?"}] : []}));
  const pc = {format:"dobby-pc-1", game:{tasks}, chats, vacancies:[], cvs:[],
    job_answers:{r1:{kind:"cv", at:now, action:"made", cv:{id:"11111111-2222-4333-8444-555555555555", title:"CV PLC", pdf:true}}},
    answers:{}, elf_questions:{}};
  const mine = {format:"dobby-celular-1", device:"x", messages:[], job_requests:[{id:"r1", kind:"cv", vacancy:"v1", title:"PLC", at:now}]};
  const h = phoneBrowser({datos:() => ({pc:JSON.stringify(pc), celular:JSON.stringify(mine), vivo:null}), guardar:text => { writes.push(JSON.parse(text)); return text; }});
  await tick();
  const dock = key => h.document.querySelector('[data-dock="' + key + '"]');
  assert.ok(dock("elfo")); assert.ok(dock("jobs")); assert.equal(dock("more"), null);
  // Rotating tasks: 4 of 6 on the Racha.
  dock("game").dispatchEvent({type:"click"});
  const progress = h.nodes.get("m-game-progress");
  assert.match(progress.textContent, /Ahora: 4 de 6 pendientes · cambian cada hora/);
  // Notifications: the CV is ready.
  dock("jobs").dispatchEvent({type:"click"});
  assert.equal(h.nodes.get("m-bell").hidden, false);
  assert.equal(h.nodes.get("m-bell-count").textContent, "1");
  h.nodes.get("m-bell").dispatchEvent({type:"click"});
  assert.match(h.nodes.get("m-notes-list").textContent, /CV listo.*CV nuevo: «CV PLC»/);
  h.nodes.get("m-notes-list").querySelectorAll("button").find(node => node.textContent === "✕").dispatchEvent({type:"click"});
  assert.match(h.nodes.get("m-notes-list").textContent, /No tienes notificaciones/);
  assert.equal(h.nodes.get("m-bell").hidden, true);
  // Recent chats: 4, the rest by searching.
  h.nodes.get("m-menu").dispatchEvent({type:"click"});
  assert.equal(h.nodes.get("m-chats-list").querySelectorAll(".m-chat-item").length, 4);
  assert.match(h.nodes.get("m-chats-list").textContent, /Ver todos tus chats \(6\)/);
  h.nodes.get("m-chats-list").querySelectorAll("button").find(node => /Ver todos tus chats/.test(node.textContent)).dispatchEvent({type:"click"});
  assert.equal(h.nodes.get("m-chats-list").querySelectorAll(".m-chat-item").length, 6);
  assert.match(h.nodes.get("m-chats-label").textContent, /Todos tus chats · 6/);
  h.nodes.get("m-chats-search").value = "zeta"; h.nodes.get("m-chats-search").dispatchEvent({type:"input"});
  assert.deepEqual(h.nodes.get("m-chats-list").querySelectorAll(".m-chat-item").map(node => node.querySelector("strong").textContent), ["Zeta"]);
  // He does not remember the title, only what he asked: the search reads the messages too.
  h.nodes.get("m-chats-search").value = "permiso de conducir"; h.nodes.get("m-chats-search").dispatchEvent({type:"input"});
  const found = h.nodes.get("m-chats-list").querySelectorAll(".m-chat-item");
  assert.deepEqual(found.map(node => node.querySelector("strong").textContent), ["Gamma"]);
  assert.match(found[0].textContent, /permiso de conducir en Reino Unido/);
  // free mode: the message goes to the PC marked elfo.
  dock("elfo").dispatchEvent({type:"click"});
  assert.equal(dock("elfo").getAttribute("aria-current"), "page");
  assert.match(h.nodes.get("m-chat-note").textContent, /{{free_mode}}/);
  h.nodes.get("m-chat-text").value = "Ordena mi carpeta de descargas";
  h.nodes.get("m-chat-form").dispatchEvent({type:"submit", preventDefault(){}});
  await tick();
  const sent = writes.at(-1).messages.at(-1);
  assert.equal(sent.route, "pc"); assert.equal(sent.elfo, true);
  // The PC asks; the card shows in the chat and the «Sí» goes back in celular.json.
  pc.elf_questions = {[sent.id]:{request:sent.id, id:"p1", kind:"command", title:"Usar la terminal", target:"dir Downloads", provider:"ChatGPT", options:[]}};
  h.nodes.get("m-menu").dispatchEvent({type:"click"}); await tick();
  h.document.querySelector("[data-close]").dispatchEvent({type:"click"});
  const list = h.nodes.get("m-chat-list");
  assert.match(list.textContent, /Usar la terminal.*dir Downloads/);
  list.querySelectorAll("button").find(node => node.textContent === "Sí, hazlo").dispatchEvent({type:"click"});
  await tick();
  assert.deepEqual(writes.at(-1).elf_answers.map(item => [item.request, item.permission, item.choice]), [[sent.id, "p1", "allow"]]);
  assert.match(h.nodes.get("m-chat-list").textContent, /Respuesta enviada/);
});

test("0.1.97: «reinicia DOBBY» shows on screen only the first time, then lives in 🔔 and turns it orange", async () => {
  const pc = {format:"dobby-pc-1", game:{tasks:[]}, chats:[], vacancies:[], version:"0.1.95", restart:"0.1.96"};
  const storage = new Map();
  const writes = [];
  let h = phoneBrowser({datos:() => ({pc:JSON.stringify(pc), celular:null, vivo:null}), guardar:text => { writes.push(JSON.parse(text)); return text; }}, storage);
  await tick();
  assert.equal(h.nodes.get("m-restart").hidden, false);
  assert.equal(h.nodes.get("m-bell").hidden, false); assert.ok(h.nodes.get("m-bell").classList.contains("important"));
  h.nodes.get("m-restart").dispatchEvent({type:"click"});
  assert.equal(h.nodes.get("m-restart").hidden, true);
  h.nodes.get("m-bell").dispatchEvent({type:"click"});
  assert.match(h.nodes.get("m-notes-list").textContent, /Reinicia DOBBY en tu PC/);
  // 0.1.98: the button asks the PC to restart.
  h.nodes.get("m-notes-list").querySelectorAll("button").find(node => node.textContent === "Reiniciar DOBBY").dispatchEvent({type:"click"});
  await tick();
  assert.match(h.nodes.get("m-notes-list").textContent, /Pediste reiniciarlo/);
  assert.equal(writes.at(-1).restart_requests[0].version, "0.1.96");
  assert.equal(h.nodes.get("m-notes-list").querySelectorAll("button").some(node => node.textContent === "Reiniciar DOBBY"), false);
  // Next time the app opens: not on the screen, still in 🔔.
  h = phoneBrowser({datos:() => ({pc:JSON.stringify(pc), celular:null, vivo:null})}, storage);
  await tick();
  assert.equal(h.nodes.get("m-restart").hidden, true);
  assert.ok(h.nodes.get("m-bell").classList.contains("important"));
});

test("0.1.100: first-run setup asks the name, the names and the AIs; a key is saved only after its test works", async () => {
  const h = harness();
  const connections = ["ChatGPT", "Claude", "Gemini"].map(provider => ({provider, method:"login", key_saved:false, key_hint:null,
    company:{ChatGPT:"OpenAI", Claude:"Anthropic", Gemini:"Google"}[provider], paid:provider !== "Gemini", get_key:"https://example.test/" + provider,
    login:{program:"Prog", how:"Entra con tu cuenta.", url:"https://example.test/login"}, connected:true}));
  let identity = {owner:"", assistant:"DOBBY", free_mode:"Modo libre", language:"es", setup_done:false};
  h.api((url, data) => {
    if (url === "/api/setup") return Promise.resolve({identity, connections});
    if (url === "/api/setup/identity") { identity = {...identity, ...data}; delete identity.finish; return Promise.resolve({identity}); }
    if (url === "/api/setup/key/test") return data.key === "AIzaBuena" ? Promise.resolve({ok:true, message:"Funciona: 3 modelos"}) : Promise.reject(new Error("La clave no es válida."));
    if (url === "/api/setup/key") { connections[2] = {...connections[2], method:"api_key", key_saved:true, key_hint:"…uena"}; return Promise.resolve({connections}); }
    if (url.startsWith("/api/chat/config")) return Promise.resolve({available:false});
    return Promise.resolve({});
  });
  await h.run("refreshSetup()"); h.run("openSetup()");
  const layer = h.nodes.get("setup-screen"), button = text => layer.querySelectorAll("button").find(node => node.textContent === text);
  assert.equal(layer.hidden, false);
  assert.match(layer.textContent, /¿Cómo te llamas\?/);
  await button("Siguiente").onclick(); await tick();
  assert.equal(h.apiCalls.some(([url]) => url === "/api/setup/identity"), false);  // No name: it does not go on.
  const name = layer.querySelectorAll("input").find(node => node.id === "setup-owner");
  name.value = "Ana"; name.oninput();
  await button("Siguiente").onclick(); await tick();
  assert.equal(identity.owner, "Ana");
  assert.match(layer.textContent, /Nombre del modo libre/);
  const mode = layer.querySelectorAll("input").find(node => node.id === "setup-free_mode");
  mode.value = "Taller"; mode.oninput();
  await button("Siguiente").onclick(); await tick();
  assert.equal(identity.free_mode, "Taller");
  assert.match(layer.textContent, /Conecta tus IA/);
  // Gemini with a key: «Guardar» waits for a test that works with that same key.
  const gemini = layer.querySelectorAll(".connection-method").find(node => node.dataset.provider === "Gemini");
  await gemini.querySelectorAll("button").find(node => node.dataset.method === "api_key").onclick(); await tick();
  const fresh = () => layer.querySelectorAll(".connection-method").find(node => node.dataset.provider === "Gemini");
  assert.match(fresh().textContent, /gratis/);
  let input = fresh().querySelectorAll("input").find(node => node.id === "setup-key-gemini");
  assert.equal(input.getAttribute("type"), "password");
  input.value = "AIzaMala"; input.oninput();
  const save = () => fresh().querySelectorAll("button").find(node => node.textContent === "Guardar y usar");
  assert.equal(save().disabled, true);
  await fresh().querySelectorAll("button").find(node => node.textContent === "Probar conexión").onclick(); await tick();
  assert.match(fresh().textContent, /no es válida/); assert.equal(save().disabled, true);
  input = fresh().querySelectorAll("input").find(node => node.id === "setup-key-gemini");
  input.value = "AIzaBuena"; input.oninput();
  await fresh().querySelectorAll("button").find(node => node.textContent === "Probar conexión").onclick(); await tick();
  assert.match(fresh().textContent, /Funciona/); assert.equal(save().disabled, false);
  await save().onclick(); await tick();
  assert.deepEqual(JSON.parse(JSON.stringify(h.apiCalls.find(([url]) => url === "/api/setup/key")[1])), {provider:"Gemini", key:"AIzaBuena"});
  assert.match(fresh().textContent, /Clave guardada en esta computadora \(…uena\)/);
  assert.doesNotMatch(fresh().textContent, /AIzaBuena/);
  // ChatGPT says it is paid before a key is pasted.
  await layer.querySelectorAll(".connection-method").find(node => node.dataset.provider === "ChatGPT").querySelectorAll("button").find(node => node.dataset.method === "api_key").onclick(); await tick();
  assert.match(layer.querySelectorAll(".connection-method").find(node => node.dataset.provider === "ChatGPT").textContent, /cobra cada mensaje/);
  await button("Siguiente").onclick(); await tick();
  assert.match(layer.textContent, /Listo, Ana/);
});
test("0.1.102: Empleo at a glance: four numbers, the funnel by stage, tools as buttons; a stage shows its vacancies", async () => {
  const h = harness();
  const vacancies = [
    {id:"a", title:"Soon", employer:"E", state:"nueva", score:90, closing:"2026-11-28", fits:[], gaps:[], confirm:[], sources:[]},
    {id:"b", title:"Sent one", employer:"E", state:"enviada", score:70, closing:"2026-12-20", fits:[], gaps:[], confirm:[], sources:[]},
    {id:"c", title:"Ready", employer:"E", state:"preparada", score:40, closing:null, fits:[], gaps:[], confirm:[], sources:[]}];
  h.api(async url => url.startsWith("/api/jobs/state") ? jobsState({vacancies, counts:{nueva:1, enviada:1, preparada:1}, game:gameState(),
    post_scheduler:{timezone:"Europe/London", local_now:"2026-11-26T10:00"}, states:{nueva:"Nueva", enviada:"Enviada", preparada:"Candidatura preparada"}}) : {items:[]});
  await h.run("refreshJobs()");
  const kpis = h.nodes.get("jobs-kpis");
  assert.equal(kpis.querySelectorAll(".jobs-kpi").length, 4);
  assert.match(kpis.textContent, /1\/2/); assert.match(kpis.textContent, /CVs esta semana/);
  assert.match(kpis.textContent, /🔥 3/); assert.match(kpis.textContent, /⏳ 1/); assert.match(kpis.textContent, /la primera en 2 días/);
  const stages = h.nodes.get("jobs-funnel").querySelectorAll(".jobs-stage");
  assert.deepEqual(stages.map(stage => stage.dataset.stage), ["nueva","interesa","preparada","enviada","seguimiento"]);
  await stages.find(stage => stage.dataset.stage === "enviada").onclick();
  assert.match(h.nodes.get("jobs-list").textContent, /Sent one/);
  assert.doesNotMatch(h.nodes.get("jobs-list").textContent, /Soon/);
  assert.equal(h.nodes.get("jobs-list-label").textContent, "Enviadas");
  await kpis.querySelectorAll(".jobs-kpi").find(card => card.dataset.kpi.startsWith("soon")).onclick();
  assert.match(h.nodes.get("jobs-list").textContent, /Soon/);
  const card = h.nodes.get("jobs-list").querySelectorAll(".job-card")[0];
  assert.ok(card.classList.contains("state-nueva"));
  assert.match(card.textContent, /⏳ 2 días/);
  const tool = h.nodes.get("jobs-tools").querySelectorAll(".jobs-tool").find(button => button.getAttribute("aria-controls") === "jobs-search-preferences");
  assert.equal(h.nodes.get("jobs-search-preferences").open, false);
  tool.onclick();
  assert.equal(h.nodes.get("jobs-search-preferences").open, true);
  assert.equal(h.nodes.get("jobs-start").hidden, true);  // Already searching: no first question.
});

test("0.1.102: a new search starts by telling the AI what you look for; the profile is made with an AI and saved only when you say", async () => {
  const h = harness();
  let saved = null;
  h.api(async (url, data) => url.startsWith("/api/jobs/state") ? jobsState({vacancies:[], counts:{}, runs:[], profile:{available:!!saved, message:"Falta"},
      search_preferences:{needs_setup:true, revision:"r", custom:false, preferences:{country:"", city:"", ideal_min:8, ideal_max:15, max_hours:20, leave_by:"", work_modes:["onsite"], areas:["x"], adjacent:[], excluded:[], sites:["s"], keywords:["k"], notes:"", profile_description:"", exclude_senior:true}}})
    : url === "/api/jobs/profile/propose" ? {provider:"Gemini", model:"m", profile:{person:{full_name:"Ana Ruiz"}},
        card:{available:true, name:"Ana Ruiz", summary:"Estudiante", education:[{program:"Mecatrónica", institution:"Uni", status:"in_progress"}],
        languages:[], skills:[{area:"PLC", items:[{name:"TIA"}]}], certificates:[], experience:[], project_cards:[{title:"Brazo", technologies:["Arduino"]}], missing:["Horario"]}}
    : url === "/api/jobs/profile/save" ? (saved = data, {saved:true}) : {items:[]});
  await h.run("refreshJobs()");
  assert.equal(h.nodes.get("jobs-start").hidden, false);
  assert.equal(h.nodes.get("jobs-kpis").hidden, true);
  assert.equal(h.nodes.get("jobs-start-go").disabled, true);
  h.nodes.get("jobs-start-message").value = "Busco prácticas en Monterrey";
  h.run("renderJobsBoard()");
  assert.equal(h.nodes.get("jobs-start-go").disabled, false);
  const box = h.nodes.get("jobs-profile");
  const text = box.querySelectorAll("textarea")[0];
  text.value = "Soy Ana, estudio Mecatrónica y sé programar PLC con TIA Portal."; text.oninput();
  await box.querySelectorAll("button").find(button => button.textContent === "Armar mi perfil con IA").onclick(); await tick();
  assert.match(box.textContent, /Ana Ruiz/); assert.match(box.textContent, /Mecatrónica/); assert.match(box.textContent, /Horario/);
  assert.equal(saved, null);  // Nothing saved until the person says so.
  await box.querySelectorAll("button").find(button => button.textContent === "Guardar mi perfil").onclick(); await tick();
  assert.equal(saved.profile.person.full_name, "Ana Ruiz");
});

test("0.1.102: each part of Ajustes says its state in the menu", async () => {
  const h = harness();
  h.api(async url => url === "/api/setup" ? {identity:{owner:"Ana", assistant:"Nube", free_mode:"Taller", setup_done:true},
    connections:[{provider:"ChatGPT", method:"login"}, {provider:"Claude", method:"off"}, {provider:"Gemini", method:"api_key", key_saved:true}]} : {items:[]});
  await h.run("refreshSetup()"); h.run("renderSettingsStatus()");
  const status = id => h.nodes.get(id).querySelectorAll(".settings-tab-status")[0].textContent;
  assert.equal(status("settings-tab-btn-dobby"), "Ana · Nube");
  assert.match(status("settings-tab-btn-connections"), /^\d de 2 listas$/);  // Claude is off: it does not count.
  assert.match(status("settings-tab-btn-look"), /·/);
});

test("0.1.103: each chip of the profile opens its information; a language or a course without a dated certificate is orange", async () => {
  const h = harness();
  const profile = {available:true, name:"Ana", summary:"", projects:[], missing:[], education:[], experience:[], project_cards:[],
    skills:[{area:"Diseño", evidence:"Proyectos", items:[{name:"SOLIDWORKS", certificate:"SOLIDWORKS certification", recommend:true}, {name:"Fusion", certificate:null, recommend:false}]}],
    languages:[{language:"Español", level:"Nativo", native:true, proofs:[], recommend:false},
               {language:"Inglés", level:"B2", native:false, proofs:[{name:"IELTS", score:6.5, date:null}], checked:false, note:"Confirmar la fecha.", recommend:true}],
    certificates:[{title:"Yellow Belt", issuer:"Escuela", date:"2026-05-10", status:"Certificado revisado", recommend:false}]};
  h.api(async url => url.startsWith("/api/jobs/state") ? jobsState({profile}) : {items:[]});
  await h.run("refreshJobs()");
  const box = h.nodes.get("jobs-profile"), chip = label => box.querySelectorAll(".chip-btn").find(node => node.textContent === label);
  assert.ok(chip("Inglés · B2").classList.contains("chip-warn"));
  assert.ok(!chip("Español · Nativo").classList.contains("chip-warn"));
  assert.ok(chip("SOLIDWORKS").classList.contains("chip-warn"));
  assert.ok(!chip("Yellow Belt").classList.contains("chip-warn"));
  chip("Inglés · B2").onclick();
  const detail = chip("Inglés · B2").parentElement.parentElement.querySelectorAll(".profile-detail")[0];
  assert.equal(detail.hidden, false);
  assert.match(detail.textContent, /IELTS · 6.5 · sin fecha/); assert.match(detail.textContent, /IELTS, TOEFL o Cambridge/);
  chip("Inglés · B2").onclick();
  assert.equal(detail.hidden, true);  // The same chip closes it.
  chip("Yellow Belt").onclick();
  assert.match(box.textContent, /Emitido por Escuela/); assert.match(box.textContent, /Fecha: 2026-05-10/);
  assert.match(box.textContent, /Naranja: te conviene tener ese certificado/);
});
