"use strict";
const $ = id => document.getElementById(id);
const token = document.querySelector('meta[name="workbench-token"]').content;
let state, projectId, notes = [], selected = new Set(), prepared = null, spec = null, editing = null;
const memoryCategories={trabajo:"Trabajo",escuela:"Escuela",vida_personal:"Vida personal",proyectos:"Proyectos",otros:"Otros"};
let memoryReviewRevision=0;
let chatConfig = {provider:"ChatGPT", available:false, models:[], message:"Comprobando conexión…"};
let providerConfigs = {}, providerSelections = {}, chatConfigRevision = 0, configLoading = false;
let configReadSerial = 0, providerConfigSerials = {}, chosenModel = "Automático";
let conversationId = null, messages = [], busy = false, pendingChat = null, viewVersion = 0;
let conversationVersion = 0, loadingConversation = false;
let elfGrant=null, elfActivating=false, elfActivationTarget=null;
let usageState = null, usagePromise = null, usageFetchedAt = 0;
let quotaDecision = null;
let quotaRefreshTimer = null, quotaRefreshRevision = 0, quotaRefreshPaused = false;
let attachments = [], uploading = 0, attachmentVersion = 0;
// 0.1.68: other chats (or some paragraphs of them) chosen as reference for the next message. They stay when you
// open another chat or start a new one, so you can pick them in one chat and send them in another.
let references = [];
let knowledgeState = null, knowledgeRevision = 0, knowledgeUploading = false;
let memoryDecision = null, memoryContext = null, memorySaving = false, memoryPending = null, memoryHandled = null;
let cleanupDecision = null, cleanupSource = null, cleanupReviewed = null;
const attachmentLimits = {count:6, file:8 * 1024 * 1024, total:16 * 1024 * 1024};
const effortNames = {default:"Predeterminado", none:"Sin razonamiento", minimal:"Mínimo", low:"Bajo", medium:"Medio", high:"Alto", xhigh:"Muy alto", max:"Max", ultra:"Ultra"};
let toastTimer;
async function api(path, data, headers = {}) {
  const response = await fetch(path, data === undefined ? {} : {
    method: "POST", headers: {"Content-Type": "application/json", "X-Workbench-Token": token, ...headers},
    body: JSON.stringify(data)
  });
  const result = await response.json();
  if (!response.ok) {
    const error = new Error(result.error || "No se pudo completar la operación.");
    error.status = response.status; error.code = result.code; error.plan = result.plan; error.retry = result.retry;
    // What failed (0.1.52): the kind, the connection and the task id that logs/tareas.log uses.
    error.kind = result.kind; error.provider = result.provider; error.taskId = result.task_id; throw error;
  }
  return result;
}
function toast(message) {
  $("toast").textContent = message; $("toast").hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => $("toast").hidden = true, 6000);
}
function guard(fn) { return async (...args) => { try { await fn(...args); } catch (error) { toast(error.message); } }; }
function el(tag, text, className) {
  const item = document.createElement(tag);
  if (text !== undefined) item.textContent = text;
  if (className) item.className = className;
  return item;
}

// Mascota (0.1.52): <dobby-mascota> (static/dobby-mascota.js) shows what DOBBY is doing. Its state is not a switch:
// DOBBY keeps the list of AI tasks in progress and works the state out from that list, so with two AIs at work
// one failing leaves the other one «working».
//   tasks in progress → working · the last one ended well → success, once · just opened → appearing · else → idle
// Without its script or its images the same state is shown as text, and the chat keeps working.
const MASCOT_TEXT = {appearing:"Apareciendo…", working:"Trabajando…", success:"¡Listo!", idle:"Esperando instrucciones"};
// The component plays appearing and success once and then goes back to idle by itself (the sum of its frame
// times is 1.3 and 1.4 s). These timers, a little longer, only matter in the text mode.
const MASCOT_ONCE = {appearing:1450, success:1550};
var mascot = {tasks:new Map(), passing:null, timer:null, shown:null, textOnly:false, stopping:new Set(), awaySince:0, leaving:false};
function mascotState() { return mascot.tasks.size ? "working" : mascot.passing || "idle"; }
function showMascot() {
  const state = mascotState(), dock = $("mascot-dock"), figure = $("mascot");
  if (!dock || mascot.leaving || state === mascot.shown) return;
  mascot.shown = state; dock.dataset.state = state;
  // Writing the same value again would restart the animation from its first frame.
  if (figure && figure.getAttribute("state") !== state) figure.setAttribute("state", state);
  $("mascot-text").textContent = "Dobby · " + MASCOT_TEXT[state];
  // Calm starts when he is back to waiting; anything else (an AI at work, a celebration) stops his pastimes.
  if (state === "idle") { calmFrom(); scheduleWaiting(); } else stopWaiting();
}
function stopPassing() { clearTimeout(mascot.timer); mascot.timer = null; mascot.passing = null; }
function passMascot(state) {
  stopPassing(); mascot.passing = state;
  mascot.timer = setTimeout(() => { mascot.timer = null; mascot.passing = null; showMascot(); }, MASCOT_ONCE[state]);
  showMascot();
}
function mascotAppear() {
  if (mascot.tasks.size) return false;  // Coming back while an AI works keeps «working».
  passMascot("appearing"); return true;
}
// An AI starts answering or acting. A retry can reuse the id of its send (idempotent sends).
function taskStarted(id, label = "") {
  if (!id || mascot.tasks.has(id)) return false;
  stopPassing(); mascot.tasks.set(id, {label, since:Date.now()}); showMascot(); return true;
}
// Frees a task: "ok", "error", "cancelled" or "handoff" (sent again elsewhere; nothing to show). Returns how it
// really ended, or null if it was no longer in progress: a late answer after «Detener» is never a success,
// and success cannot play twice for the same task.
function taskEnded(id, outcome) {
  if (!mascot.tasks.delete(id)) return null;
  const ended = mascot.stopping.delete(id) && outcome !== "handoff" ? "cancelled" : outcome;
  if (ended === "ok" && !mascot.tasks.size) passMascot("success"); else showMascot();
  return ended;
}
// An AI task outside the chat (Empleo, LinkedIn): the mascot works while it runs and the error keeps its kind.
async function trackedTask(label, work) {
  // The server uses this same id (X-Dobby-Task), so the error card, logs/tareas.log and Dobby in the corner agree.
  const id = "tarea-" + crypto.randomUUID(); taskStarted(id, label);
  try { const result = await work(id); taskEnded(id, "ok"); markSeen({ids:[id]}); return result; }
  catch (error) {
    error.taskId ||= id;
    taskEnded(id, describeFailure(error).kind === "cancelled" ? "cancelled" : "error");
    globalThis.console?.warn?.("DOBBY · falló la tarea", error.taskId, label, error);
    throw error;
  }
}
// While he waits on the chat (0.1.59, the owner's sheet static/dobby-espera.png): after a while he walks along the top
// of the box to write and peeks over its edge, later he sits down, bored, and if nothing happens he falls asleep.
// Typing, a click or an AI starting to work wakes him. Only in the chat and only with his images (never as text).
// The component (dobby-mascota.js, as the owner delivered it) is not touched: these frames are shown over it.
const WAITING_POSES = {
  walking:{row:0, label:"Paseando", frames:[0, 1, 2, 3, 4, 5], delays:[120, 120, 120, 120, 120, 120], loop:0},
  // He sits down (two frames) and then, cross-legged, looks, blinks, gets bored and sighs.
  sitting:{row:1, label:"Esperando sentado", frames:[0, 1, 3, 2, 3, 4, 3, 5], delays:[420, 520, 1800, 160, 2200, 1500, 1700, 900], loop:2},
  sleeping:{row:2, label:"Dormido", frames:[0, 1, 2, 3, 4, 5], delays:[700, 700, 750, 750, 750, 900], loop:0},
  // Once: he leans to look at the edge, points at it and jumps back, surprised.
  curious:{row:3, label:"Curioseando", frames:[0, 1, 2, 3, 4, 5], delays:[450, 450, 650, 1000, 380, 900]},
};
const WAITING = {stroll:30000, sit:75000, sleep:210000, speed:50, look:1800};  // ms of calm; px per second; ms
const WAITING_ORDER = ["stroll", "sit", "sleep"];
var waiting = {since:Date.now(), done:[], timer:null, frame:null, steps:null, pose:null, x:0, off:false};
// What he does after `idle` ms of calm. The latest step already due wins: back after a long time, he goes straight
// to sleep without walking first. `wait` is the time until the next step (null when there is none left).
function waitingStep(idle, done, canWalk) {
  const steps = WAITING_ORDER.map(name => [name, WAITING[name]]).filter(([name]) => !done.includes(name) && (name !== "stroll" || canWalk));
  const due = steps.filter(([, at]) => idle >= at).at(-1), next = steps.find(([, at]) => idle < at);
  return {action:due ? due[0] : null, wait:next ? next[1] - idle : null};
}
function waitingParts() {
  const dock = $("mascot-dock"), pose = $("mascot-waiting");
  const ready = dock && pose && !dock.hidden && !waiting.off && !mascot.textOnly && !mascot.leaving && mascot.shown === "idle" && !mascot.tasks.size;
  return ready ? {dock, pose} : null;
}
// Room to walk on the box to write, left of his place; none if motion is reduced or the box is narrow.
function strollRoom(dock) {
  if (globalThis.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return 0;
  const room = (dock.parentElement?.clientWidth || 0) - (dock.offsetWidth || 0) - 60;
  return room >= 80 ? Math.min(room, 240) : 0;
}
function playPose(name) {
  const parts = waitingParts();
  if (!parts) return false;
  const {dock, pose} = parts, definition = WAITING_POSES[name];
  clearTimeout(waiting.frame); waiting.pose = name;
  dock.classList.add("waiting"); pose.setAttribute("aria-label", "Dobby · " + definition.label);
  let step = 0;
  const show = () => {
    pose.style.backgroundPosition = definition.frames[step] * 20 + "% " + definition.row * 100 / 3 + "%";
    waiting.frame = setTimeout(() => {
      if (++step === definition.frames.length) {
        if (definition.loop === undefined) return endPose();
        step = definition.loop;
      }
      show();
    }, definition.delays[step]);
  };
  show();
  return true;
}
// Back to the component, which kept its «idle» going underneath.
function endPose() {
  clearTimeout(waiting.frame); waiting.frame = null; waiting.pose = null;
  $("mascot-dock")?.classList.remove("waiting");
}
function walkTo(x, then) {
  const parts = waitingParts();
  if (!parts) return;
  const seconds = Math.abs(x - waiting.x) / WAITING.speed;
  parts.pose.style.setProperty("--dobby-face", x < waiting.x ? "-1" : "1");  // The sheet walks to the right.
  parts.dock.style.setProperty("--dobby-walk", seconds.toFixed(2) + "s");
  parts.dock.style.setProperty("--dobby-x", x + "px");
  waiting.x = x;
  playPose("walking");
  waiting.steps = setTimeout(then, Math.round(seconds * 1000));
}
// There and back along the top of the box, a look around, and back home he peeks over its edge.
function stroll(dock) {
  const distance = Math.round(strollRoom(dock) * (0.55 + Math.random() * 0.45));
  walkTo(-distance, () => {
    endPose();
    waiting.steps = setTimeout(() => walkTo(0, () => {
      waiting.steps = null;
      $("mascot-waiting")?.style.setProperty("--dobby-face", "1");
      playPose("curious");
    }), WAITING.look);
  });
}
function calmFrom(now = Date.now()) { waiting.since = now; waiting.done = []; }
function scheduleWaiting() {
  clearTimeout(waiting.timer); waiting.timer = null;
  const parts = waitingParts();
  if (!parts) return;
  if (waiting.steps) { waiting.timer = setTimeout(scheduleWaiting, 2000); return; }  // Still on his walk.
  const idle = Date.now() - waiting.since, canWalk = strollRoom(parts.dock) > 0;
  const {action} = waitingStep(idle, waiting.done, canWalk);
  if (action) {
    waiting.done = WAITING_ORDER.slice(0, WAITING_ORDER.indexOf(action) + 1);
    if (action === "stroll") stroll(parts.dock); else playPose(action === "sit" ? "sitting" : "sleeping");
  }
  const {wait} = waitingStep(idle, waiting.done, canWalk);
  if (wait !== null) waiting.timer = setTimeout(scheduleWaiting, wait + 50);
}
// Something happened: he stops his pastime and goes back to his place (at once when he leaves the chat).
function stopWaiting(instant = false) {
  clearTimeout(waiting.timer); clearTimeout(waiting.steps); waiting.timer = waiting.steps = null;
  endPose();
  const dock = $("mascot-dock");
  if (dock && waiting.x) { dock.style.setProperty("--dobby-walk", instant ? "0s" : ".35s"); dock.style.setProperty("--dobby-x", "0px"); }
  waiting.x = 0;
}
// You type or click: the calm starts again. Woken from his sleep by typing, he jumps, surprised.
function wakeDobby(kind) {
  const was = waiting.pose;
  calmFrom();
  if (was === "curious" && !waiting.steps) return scheduleWaiting();  // Let him finish looking.
  if (was || waiting.steps || waiting.x) stopWaiting();
  if (was === "sleeping" && kind === "typing") playPose("curious");
  scheduleWaiting();
}
function mascotTextOnly(reason) {
  if (mascot.textOnly) return;
  mascot.textOnly = true; $("mascot-dock")?.classList.add("text-only");
  globalThis.console?.warn?.("DOBBY · la mascota se muestra como texto:", reason);
}
function initMascot() {
  if (!$("mascot-dock")) return;
  if (!globalThis.customElements?.get?.("dobby-mascota")) mascotTextOnly("no se cargó dobby-mascota.js");
  else if (typeof Image === "function") {
    // A background image gives no error event: a hidden copy of the sprite sheet tells whether it loads.
    const probe = new Image(); probe.onerror = () => mascotTextOnly("no se cargó dobby-sprites.png"); probe.src = "/dobby-sprites.png";
    // His waiting sheet loads now, so its first frame never shows empty; without it he just waits standing.
    const poses = new Image(); poses.onerror = () => { waiting.off = true; stopWaiting(true); }; poses.src = "/dobby-espera.png";
  }
  // After appearing or success the component goes back to idle by itself; then nothing is pending here either.
  $("mascot")?.addEventListener("dobby-statechange", event => {
    if (event.detail?.state === "idle" && mascot.passing && !mascot.tasks.size) { stopPassing(); showMascot(); }
  });
  mascotAppear();
  // «Activar»: back to DOBBY after at least 30 s away (minimized or in another window) plays appearing again.
  const away = () => { mascot.awaySince ||= Date.now(); };
  const back = () => { const since = mascot.awaySince; mascot.awaySince = 0; if (since && Date.now() - since >= 30000) mascotAppear(); };
  document.addEventListener("visibilitychange", () => document.hidden ? away() : back());
  globalThis.addEventListener?.("blur", away); globalThis.addEventListener?.("focus", back);
  document.addEventListener("keydown", () => wakeDobby("typing"));
  document.addEventListener("pointerdown", () => wakeDobby("pointer"));
}
try { initMascot(); } catch (error) { mascotTextOnly(error); }

// What failed and what the owner can do. The kind comes from the server (chat.py failure_kind); a browser error
// without an answer means DOBBY's own server could not be reached.
function describeFailure(error) {
  const who = error?.provider || "La IA", status = error?.status;
  const kind = error?.kind || (error instanceof TypeError ? "local" : status === 504 ? "timeout" : "");
  const detail = error?.message || "";
  switch (kind) {
    case "cancelled": return {kind, title:"Tarea cancelada.", detail, action:"Tu mensaje volvió al cuadro de texto. En {{free_mode}}, lo que alcanzó a hacer quedó guardado."};
    case "timeout": return {kind, title:who + " tardó demasiado y se agotó el tiempo de espera.", detail,
      action:"Vuelve a enviarla. Si es una tarea larga, divídela en partes o baja el esfuerzo."};
    case "tool": return {kind, title:"Falló una herramienta" + (error?.provider ? " de " + error.provider : "") + ".", detail,
      action:"Vuelve a intentarlo. Si se repite, apágala en Conexiones o pide la tarea sin ella."};
    case "connection": return {kind, title:"Se perdió la conexión con " + (error?.provider || "la IA") + ".", detail,
      action:"Comprueba tu internet y, en Conexiones, que el programa de " + (error?.provider || "la IA") + " siga instalado y con la sesión iniciada; luego vuelve a enviar."};
    case "local": return {kind, title:"Se perdió la conexión con DOBBY.", detail:"El navegador no recibió respuesta del servidor de DOBBY.",
      action:"Comprueba que DOBBY sigue abierto (si se cerró, ábrelo desde su icono) y vuelve a enviar. Tu borrador se conserva."};
    case "provider": return {kind, title:who + " no pudo completar la tarea.", detail,
      action:status === 401 ? "Inicia sesión otra vez en " + who + " desde Conexiones y vuelve a enviar." :
        status === 429 ? "Llegaste al límite de tu plan en " + who + ": espera a que se reinicie o elige otra IA." :
        status === 400 || status === 409 ? "" :  // A choice that is not available: the message itself says what to change.
        "Revisa " + who + " en Conexiones o elige otra IA, y vuelve a enviar."};
    default: return {kind:"other", title:"No se pudo completar la tarea.", detail,
      action:!status || status >= 500 ? "Vuelve a intentarlo; si se repite, revisa Conexiones." : ""};
  }
}
function failureLine(error) {
  const failure = describeFailure(error);
  return [failure.title, failure.detail && failure.detail !== failure.title ? failure.detail : "", failure.action].filter(Boolean).join(" ");
}

// Shared local help: opens only by clicking a name or pressing Enter/Space on it.
let helpAnchor = null, helpHideTimer = null, helpPointer = false, helpFocused = null;
function helpTarget(node) {
  if(node?.closest?.("input,select,textarea"))return null;
  const anchor=node?.closest?.("[data-help]") || null;
  // A section title only opens or closes its section; its explanation lives in the small ? beside it.
  return anchor?.tagName==="SUMMARY" ? null : anchor;
}
function helpDot(ids) {
  const dot=el("button","?","help-dot");dot.type="button";dot.setAttribute("data-help",ids);
  dot.setAttribute("aria-label","Qué es esto");dot.title="Qué es esto";return dot;
}
function addHelpDots(root=document) {
  for(const summary of root.querySelectorAll("summary[data-help]"))
    if(!summary.querySelector(".help-dot"))summary.append(helpDot(summary.getAttribute("data-help")));
}
function hideContextualHelp() {
  clearTimeout(helpHideTimer); helpAnchor = null; helpFocused = null;
  const tip = $("contextual-help");
  if (!tip.hidden) { try { tip.hidePopover?.(); } catch {} tip.hidden = true; }
}
function showContextualHelp(anchor) {
  const text = (anchor?.dataset.help || "").split(/\s+/).map(id => $(id)?.textContent.trim()).filter(Boolean).join("\n\n");
  if (!text) { hideContextualHelp(); return; }
  clearTimeout(helpHideTimer); helpAnchor = anchor;
  const tip = $("contextual-help"), host = anchor.closest("dialog[open]") || document.body;
  // Keep help inside a modal's active tree so it remains readable and hoverable.
  if (tip.parentElement !== host) { try { tip.hidePopover?.(); } catch {} host.append(tip); }
  tip.textContent = text; tip.hidden = false;
  const scope = anchor.closest(".utility-panel, dialog[open]")?.getBoundingClientRect?.();
  const width = globalThis.innerWidth || document.documentElement?.clientWidth || 1024;
  const height = globalThis.innerHeight || document.documentElement?.clientHeight || 768;
  const left = Math.max(12, (scope?.left || 0) + (scope ? 12 : 0));
  const right = Math.min(width - 12, scope ? scope.left + scope.width - 12 : width - 12);
  tip.style.maxWidth = Math.max(0, right-left) + "px";
  // A popover stays above native dialogs and is not clipped by scrolling panels.
  try { tip.showPopover?.(); } catch {}
  const rect = anchor.getBoundingClientRect?.() || {left:12,top:12,bottom:32};
  const size = tip.getBoundingClientRect?.() || {width:340,height:120};
  tip.style.left = Math.max(left,Math.min(rect.left,right-size.width)) + "px";
  const below = rect.bottom + 8;
  tip.style.top = Math.max(12,Math.min(below+size.height <= height-12 ? below : rect.top-size.height-8,height-size.height-12)) + "px";
}
function leaveContextualHelp(event) {
  if (event.pointerType === "touch") return;
  const tip = $("contextual-help"), next = event.relatedTarget;
  if (helpAnchor?.contains(next) || tip.contains(next)) return;
  clearTimeout(helpHideTimer);
  helpHideTimer = setTimeout(() => { if (!helpFocused) hideContextualHelp(); },120);
}
// Descriptions open on the name, never on hover or while editing controls.
document.addEventListener("pointerdown", event => {
  if(!helpTarget(event.target) && !$("contextual-help").contains(event.target))hideContextualHelp();
});
document.addEventListener("click", event => {
  const anchor=helpTarget(event.target), dot=anchor?.classList?.contains("help-dot");
  if(!anchor || (["BUTTON","A"].includes(anchor.tagName) && !dot))return;
  // The ? inside a section title must not also open or close that section.
  if(anchor.tagName==="LABEL" || dot)event.preventDefault?.();
  if(anchor===helpAnchor)hideContextualHelp();else showContextualHelp(anchor);
});
document.addEventListener("keydown", event => {
  const anchor=helpTarget(event.target);
  if(anchor && !["SUMMARY","BUTTON","A"].includes(anchor.tagName) && ["Enter"," "].includes(event.key)){
    event.preventDefault();if(anchor===helpAnchor)hideContextualHelp();else showContextualHelp(anchor);
  }
});
for(const anchor of document.querySelectorAll("label[data-help],h2[data-help],h3[data-help]")){anchor.setAttribute("tabindex","0");anchor.setAttribute("role","button");}
addHelpDots();

document.addEventListener("scroll", event => { if (!$("contextual-help").contains(event.target)) hideContextualHelp(); },true);
document.addEventListener("close", hideContextualHelp,true);
globalThis.addEventListener?.("resize", hideContextualHelp);

const APP_RELEASE = "__DOBBY_VERSION__";
const APP_UI_BUILD = "__DOBBY_UI_BUILD__";
const PAGE_UI_BUILD = $("dobby-ui-build")?.getAttribute("content") || "";
let versionInfo = null, versionError = false, versionRequest = null, versionTimer = null;
function validAppVersion(info) {
  const build = value => value && /^\d+\.\d+\.\d+$/.test(value.version) &&
    /^[a-f0-9]{64}$/.test(value.backend_build) && /^[a-f0-9]{64}$/.test(value.ui_build);
  return info?.scope === "local" && build(info.running) && build(info.installed) && typeof info.server_current === "boolean";
}
function versionView() {
  if (versionError) return {state:"unknown", label:"Sin comprobar", status:"No se pudo comprobar la versión de DOBBY.",
    action:"Reabre DOBBY desde su icono y vuelve a comprobar. Tu mensaje permanece en esta pantalla."};
  if (!versionInfo) return {state:"checking",label:"Comprobando…",status:"Comprobando la versión local…",action:""};
  if (!versionInfo.server_current || versionInfo.running.backend_build !== versionInfo.installed.backend_build ||
      versionInfo.running.version !== versionInfo.installed.version)
    return {state:"update", reopen:true, label:"Reabrir DOBBY", status:"Hay cambios del programa pendientes de cargar.",
      action:"Pulsa Reabrir ahora: DOBBY se cierra, arranca la versión nueva y esta pantalla se recarga sola. Vuelves al mismo chat con lo que estabas escribiendo."};
  if (APP_UI_BUILD !== versionInfo.installed.ui_build || PAGE_UI_BUILD !== APP_UI_BUILD || APP_RELEASE !== versionInfo.installed.version)
    return {state:"update",label:"Recargar página",status:"Esta pantalla tiene una versión anterior de la interfaz.",
      action:"Cuando hayas terminado tu mensaje, recarga esta página para ver la interfaz más reciente."};
  return {state:"current",label:"Al día",status:"Estás usando la versión más reciente guardada en esta carpeta.",action:"No hay cambios pendientes de cargar."};
}
function renderAppVersion() {
  const view = versionView();
  const number = /^\d+\.\d+\.\d+$/.test(APP_RELEASE) ? "v" + APP_RELEASE : "Versión";
  $("app-version-number").textContent = number;
  $("app-version-state").textContent = view.label;
  $("app-version").dataset.state = view.state;
  $("app-version").title = number + " · " + view.label + ". Ver versiones y cambios.";
  $("version-status").textContent = view.status;
  $("version-action").textContent = reopening || view.action;
  $("version-reopen").hidden = !view.reopen; $("version-reopen").disabled = Boolean(reopening) || busy;
  const buildLabel = value => value ? "v" + value.version : "Sin comprobar";
  $("version-page").textContent = number + (/^[a-f0-9]{64}$/.test(APP_UI_BUILD) ? "" : " sin identificar");
  $("version-running").textContent = buildLabel(versionInfo?.running);
  $("version-installed").textContent = buildLabel(versionInfo?.installed);
  $("version-checked").textContent = versionInfo?.checked_at ? "Última comprobación: " + localTime(versionInfo.checked_at) + (versionError ? " · no se pudo actualizar la lectura." : ".") : "";
  const releases = Array.isArray(versionInfo?.releases) ? versionInfo.releases : [];
  $("version-releases").replaceChildren(...releases.slice(0,8).filter(release => release && typeof release.version === "string").map(release => {
    const section = el("section");
    section.append(el("h3", "v" + release.version + (release.date ? " · " + release.date : "")), el("p", release.title || "", "fine"));
    const list = el("ul");
    for (const change of (Array.isArray(release.changes) ? release.changes : [])) if (typeof change === "string") list.append(el("li", change));
    section.append(list); return section;
  }));
  renderUpdateNotice();
}
function refreshAppVersion() {
  if (versionRequest) return versionRequest;
  clearTimeout(versionTimer);
  $("version-check").disabled = true;
  versionRequest = (async () => {
    let timeout;
    try {
      const info = await Promise.race([api("/api/version"), new Promise((_, reject) => {
        timeout = setTimeout(() => reject(new Error("Sin respuesta del programa.")), 8000);
      })]);
      if (!validAppVersion(info)) throw new Error("Versión sin identificar.");
      versionInfo = info; versionError = false;
    } catch { versionError = true; }
    finally {
      clearTimeout(timeout); versionRequest = null; renderAppVersion(); $("version-check").disabled = false;
      if (!document.hidden) versionTimer = setTimeout(() => refreshAppVersion(), 60000);
    }
  })();
  return versionRequest;
}
// «Reabrir ahora»: the launcher restarts DOBBY without opening another window; this page waits and reloads.
let reopening = "";
async function reopenDobby() {
  if (reopening) return;
  if (busy) { toast("Espera a que termine la respuesta y vuelve a pulsar Reabrir ahora."); return; }
  saveResume();  // 0.1.69: the open chat and what you were writing come back after the restart.
  await api("/api/desktop/reopen", {});
  reopening = "Reabriendo DOBBY… esta pantalla se recargará sola.";
  renderAppVersion();
  const started = Date.now();
  while (Date.now() - started < 90000) {
    await new Promise(resolve => setTimeout(resolve, 1500));
    try {
      const info = await api("/api/version");
      if (validAppVersion(info) && info.server_current && info.running.backend_build === info.installed.backend_build) { globalThis.location?.reload?.(); return; }
    } catch {}  // While it restarts nothing answers.
  }
  reopening = "";versionError = true;renderAppVersion();
  toast("DOBBY no volvió a responder. Ábrelo desde su icono.");
}
function openAppVersion() {
  renderAppVersion(); $("version-dialog").showModal();
  return refreshAppVersion();
}

function invalidate() {
  prepared = null; spec = null; $("prepared").hidden = true; $("prompt-empty").hidden = false;
  $("prompt-count").textContent = "SIN PREPARAR";
  $("desk").classList.remove("has-prepared");
  $("prepare").disabled = busy || !$("task").value.trim();
  if (!busy) pendingChat = null;
  if (!busy && cleanupReviewed?.key !== cleanupKey(draftForSend())) cleanupReviewed = null;
  if (!busy && memoryHandled && memoryHandled.key !== memoryCommandKey()) memoryHandled = null;
  updateSendState(); resizeTask();
}
const panelNames = ["history","memory","jobs","game","connections","help"], panelStorageKey = "dobby.panel-widths.v1";
let panelWidths = readPanelWidths(), panelDrag = null;
function readPanelWidths() {
  try {
    const saved=JSON.parse(globalThis.localStorage?.getItem(panelStorageKey) || "{}"), clean={};
    for(const name of panelNames) if(typeof saved?.[name] === "number" && Number.isFinite(saved[name]) && saved[name]>0) clean[name]=saved[name];
    return clean;
  } catch { return {}; }
}
function savePanelWidths() { try { globalThis.localStorage?.setItem(panelStorageKey,JSON.stringify(panelWidths)); } catch {} }
function panelLimits() {
  const viewport=globalThis.innerWidth || document.documentElement?.clientWidth || 1024;
  const rail=parseFloat(globalThis.getComputedStyle?.(document.documentElement || document.body)?.getPropertyValue("--rail")) || (viewport<=560?54:70);
  const max=Math.max(0,viewport-rail-(viewport>850?48:12));
  return {viewport,rail,min:Math.min(340,max),max};
}
function applyPanelLayout(transient = null) {
  const panel=$("utility-panel");
  if(panel.hidden) { document.body.classList.remove("panel-docked"); return; }
  const limits=panelLimits(), name=panel.dataset.tab;
  const wanted=transient ?? panelWidths[name] ?? (["jobs","game"].includes(name)?920:name==="settings"?860:400);  // 0.1.102: Ajustes has a side menu.
  const width=Math.round(Math.max(limits.min,Math.min(limits.max,wanted)));
  document.body.style.setProperty("--panel",width+"px");
  document.body.classList.toggle("panel-docked",limits.viewport>=1180 && limits.viewport-limits.rail-width>=560);
  // Installed as an app: if the panel reaches the window buttons, its close button moves out from under them.
  const overlay=globalThis.navigator?.windowControlsOverlay;
  if(overlay?.visible){const area=overlay.getTitlebarAreaRect();panel.classList.toggle("under-controls",limits.rail+width>area.x+area.width);}
  const handle=$("panel-resizer");
  handle.setAttribute("aria-valuemin",String(limits.min));handle.setAttribute("aria-valuemax",String(limits.max));
  handle.setAttribute("aria-valuenow",String(width));handle.setAttribute("aria-valuetext",width+" píxeles");
  return width;
}
function setPanelWidth(width) {
  const name=$("utility-panel").dataset.tab;
  if(!panelNames.includes(name)) return;
  panelWidths[name]=applyPanelLayout(width);savePanelWidths();resizeTask();
}
function finishPanelResize(commit = false) {
  if(!panelDrag) return;
  const drag=panelDrag;panelDrag=null;
  document.body.classList.remove("panel-resizing");
  try { $("panel-resizer").releasePointerCapture?.(drag.id); } catch {}
  if(commit && $("utility-panel").dataset.tab===drag.name) {
    panelWidths[drag.name]=Number($("panel-resizer").getAttribute("aria-valuenow"));savePanelWidths();
  }
  applyPanelLayout();resizeTask();
}
function resetPanelWidth() {
  finishPanelResize();delete panelWidths[$("utility-panel").dataset.tab];savePanelWidths();applyPanelLayout();resizeTask();
}
$("panel-resizer").addEventListener("pointerdown",event=>{
  if(panelDrag || event.button!==0 || event.isPrimary===false || $("utility-panel").hidden) return;
  event.preventDefault();hideContextualHelp();
  panelDrag={id:event.pointerId,x:event.clientX,width:applyPanelLayout(),name:$("utility-panel").dataset.tab};
  document.body.classList.add("panel-resizing");$("panel-resizer").focus({preventScroll:true});
  try { $("panel-resizer").setPointerCapture?.(event.pointerId); } catch {}
});
$("panel-resizer").addEventListener("pointermove",event=>{
  if(!panelDrag || event.pointerId!==panelDrag.id || !Number.isFinite(event.clientX)) return;
  applyPanelLayout(panelDrag.width+event.clientX-panelDrag.x);resizeTask();
});
$("panel-resizer").addEventListener("pointerup",event=>{ if(panelDrag?.id===event.pointerId) finishPanelResize(true); });
$("panel-resizer").addEventListener("pointercancel",event=>{ if(panelDrag?.id===event.pointerId) finishPanelResize(); });
$("panel-resizer").addEventListener("lostpointercapture",event=>{ if(panelDrag?.id===event.pointerId) finishPanelResize(); });
$("panel-resizer").addEventListener("dblclick",resetPanelWidth);
$("panel-resizer").addEventListener("keydown",event=>{
  const current=Number($("panel-resizer").getAttribute("aria-valuenow")),limits=panelLimits();
  const delta=event.shiftKey?80:20;
  const values={ArrowLeft:current-delta,ArrowRight:current+delta,Home:limits.min,End:limits.max};
  if(event.key==="Enter") { event.preventDefault();resetPanelWidth(); }
  else if(Object.hasOwn(values,event.key)) { event.preventDefault();hideContextualHelp();setPanelWidth(values[event.key]); }
});
globalThis.addEventListener?.("blur",()=>finishPanelResize());
function tab(name, trigger = null, restoreFocus = true) {
  // 0.1.89: Conexiones is a tab of Ajustes. Old links, saved places and «Abrir Conexiones» go there.
  if (name === "connections") { openSettings("connections"); return; }
  finishPanelResize();
  const panel = $("utility-panel");
  const previous = panel.dataset.tab;
  if (trigger && !panel.hidden && previous === name) name = "desk";
  if (name === "knowledge") {
    // 0.1.70: a project's instructions and files live in its page inside Chats y proyectos.
    const real = (state?.projects || []).find(project => project.id === projectId && project.kind !== "general");
    chatsWant = real ? {view:real.id, segment:"knowledge"} : {view:"home"}; name = "history";
    if (!panel.hidden && previous === "history") { chatsView = chatsWant.view; chatsSegment = chatsWant.segment || "chats"; chatsWant = null; loadHistory().catch(e => toast(e.message)); applyPanelLayout(); return; }
  }
  const labels = {desk:"Mesa de trabajo", memory:"Memoria", history:"Chats y proyectos", jobs:"Empleo", game:"Racha y monedas", connections:"Conexiones", settings:"Ajustes", help:"Ayuda"};
  if (name === "desk" && soloApp) leaveSolo();  // 0.1.72: an app alone that needs the chat becomes the whole DOBBY.
  panel.hidden = name === "desk";
  panel.classList.toggle("wide", name === "jobs" || name === "game");
  document.body.classList.toggle("panel-open", !panel.hidden);
  document.querySelectorAll(".page").forEach(p => p.hidden = p.id !== name);
  document.querySelectorAll(".nav").forEach(n => {
    const active = n.dataset.tab === name;
    n.classList.toggle("active", active); n.setAttribute("aria-pressed", String(active));
    if (n.hasAttribute("aria-controls")) n.setAttribute("aria-expanded", String(active));
  });
  if (!panel.hidden) {
    panel.dataset.tab = name; $("panel-title").textContent = tr(labels[name]);
    panel.scrollTop = 0; $("panel-title").focus({preventScroll:true});
  } else if (previous) {
    if (restoreFocus) document.querySelector('.nav[data-tab="' + previous + '"]').focus({preventScroll:true});
    delete panel.dataset.tab;
  }
  $("panel-new-chat").hidden=name!=="history";$("panel-new-chat").disabled=busy;
  applyPanelLayout();
  // Chats opens on the project in use; «Ver todos los proyectos…» opens it on every chat.
  if (name === "history" && previous !== "history") { chatsView = chatsWant?.view ?? "home"; chatsSegment = chatsWant?.segment || "chats"; chatsWant = null; }
  if (name === "history") { loadHistory().catch(e => toast(e.message)); refreshImports().catch(() => {}); }
  if (name === "memory") Promise.all([refreshNotes(),refreshMemoryReview(false)]).catch(e => toast("No se pudo actualizar Memoria. " + e.message));
  if (name === "settings") { renderSettings(); refreshMobile(); if (jobs) renderJobKeys(); else refreshJobs().catch(() => {}); if (settingsTab === "connections") loadConnections(); }
  let loaded;
  if (name === "game") {
    if (previous !== "game") showGameView("progress");
    if (!currentGame) $("game-status").textContent = "Cargando tu racha…";
    loaded = refreshGame();
  }
  if (name === "jobs") refreshJobs().catch(e => toast("No se pudo abrir Empleo. " + e.message));
  applySectionScopes();
  resizeTask(); rememberPlace();
  return loaded;
}
// Ajustes · Apariencia. theme.js applies it before the page is drawn; without it (tests), it lasts until closing.
const themeFallback = {choice:{theme:"dark", accent:"green", resolved:"dark", sections:{}, updated_at:""}, themes:["auto","light","dark"], accents:["green","blue","gray"],
  sections:["mesa","history","memory","jobs","game","connections","settings"], scopes:["dark-green","dark-blue","dark-gray","light-green","light-blue","light-gray"],
  current() { return {...this.choice, sections:{...this.choice.sections}}; },
  set(change, when) { Object.assign(this.choice, change, {updated_at: when || new Date().toISOString()}); this.choice.resolved = this.choice.theme === "auto" ? "dark" : this.choice.theme; this.listeners.forEach(fn => fn(this.current())); return this.current(); },
  scope(section) { return this.choice.sections[section] || null; },
  setSection(section, value) { const sections = {...this.choice.sections}; if (this.scopes.includes(value)) sections[section] = value; else delete sections[section]; return this.set({sections}); },
  adopt(copy) { if (!copy?.updated_at || copy.updated_at <= this.choice.updated_at) return false; this.set({theme:copy.theme, accent:copy.accent, sections:copy.sections || {}}, copy.updated_at); return true; },
  listeners:[], onChange(fn) { this.listeners.push(fn); }};
const appearance = () => globalThis.dobbyTheme || themeFallback;
// Estilos por sección (0.1.63): the open section gets data-scope="light-blue"… and themes.css gives it its whole set
// of colours, so it changes entirely (background, texts, borders, buttons) instead of mixing with the rest.
// The rail button of that section takes its style too, joined to its panel like a tab.
const SECTION_OF = {history:"history", memory:"memory", jobs:"jobs", game:"game", connections:"connections", settings:"settings", help:"settings"};
const SECTION_NAMES = {mesa:"Chat y mesa", history:"Chats", memory:"Memoria", jobs:"Empleo", game:"Racha y monedas", connections:"Conexiones", settings:"Ajustes y Ayuda"};
const SCOPE_NAMES = {"dark-green":"Oscuro · verde", "dark-blue":"Oscuro · azul", "dark-gray":"Oscuro · gris", "light-green":"Claro · verde", "light-blue":"Claro · azul", "light-gray":"Claro · gris"};
function setScope(node, scope) { if (!node) return; if (scope) node.dataset.scope = scope; else delete node.dataset.scope; }
function applySectionScopes() {
  const theme = appearance(), panel = $("utility-panel"), open = panel && !panel.hidden ? panel.dataset.tab : null;
  const section = SECTION_OF[open] || null;
  const scope = section ? theme.scope?.(section) || null : null;
  setScope(panel, scope);
  setScope($("main-workspace"), theme.scope?.("mesa") || null);
  document.querySelectorAll(".nav").forEach(nav => setScope(nav, nav.classList.contains("active") ? scope : null));
}
// The server keeps a dated copy, so the phone uses the same style and a change made there comes back here.
let appearanceSent = "";
async function syncAppearance() {
  try {
    const copy = await api("/api/appearance");
    if (copy?.updated_at && appearance().adopt?.(copy)) return;
    const mine = appearance().current();
    if (mine.updated_at && mine.updated_at !== appearanceSent && (!copy?.updated_at || mine.updated_at > copy.updated_at)) await sendAppearance();
  } catch { /* An older DOBBY without the copy: the style stays in this window. */ }
}
async function sendAppearance() {
  const {theme, accent, sections, updated_at} = appearance().current();
  if (!updated_at || updated_at === appearanceSent) return;
  appearanceSent = updated_at;
  try { await api("/api/appearance", {theme, accent, sections, updated_at}); } catch { appearanceSent = ""; }
}
function sectionStyles(theme, choice) {
  const group = el("div", undefined, "setting-group section-styles");
  group.append(el("p", "Por sección", "setting-label"),
    el("p", "Cada sección puede tener su propio estilo entero. «Igual que DOBBY» usa el de arriba.", "fine"));
  const list = el("div", undefined, "section-style-list");
  for (const section of (theme.sections || []).filter(name => name !== "connections")) {  // Conexiones goes with Ajustes (0.1.89).
    const row = el("label", undefined, "section-style"), select = el("select"), sample = el("span", undefined, "section-sample");
    const chosen = choice.sections?.[section] || "";
    for (const value of ["", ...(theme.scopes || [])]) {
      const option = el("option", value ? SCOPE_NAMES[value] : "Igual que DOBBY"); option.value = value;
      if (value === chosen) option.selected = true;
      select.append(option);
    }
    select.value = chosen; select.setAttribute("aria-label", "Estilo de " + SECTION_NAMES[section]);
    select.onchange = () => { theme.setSection(section, select.value || null); renderSettings(); };
    setScope(sample, chosen || null); sample.setAttribute("aria-hidden", "true");
    row.append(el("span", SECTION_NAMES[section], "section-style-name"), sample, select);
    list.append(row);
  }
  const reset = el("button", "Todo con el mismo estilo"); reset.type = "button";
  reset.disabled = !Object.keys(choice.sections || {}).length;
  reset.onclick = () => { theme.set({sections:{}}); renderSettings(); };
  group.append(list, reset);
  return group;
}
const themeNames = {auto:"Auto", light:"Claro", dark:"Oscuro"}, accentNames = {green:"Verde", blue:"Azul", gray:"Gris"};
function settingChoices(label, options, names, chosen, onPick, swatches = false) {
  const group = el("div", undefined, "setting-group");
  group.append(el("p", label, "setting-label"));
  const row = el("div", undefined, swatches ? "setting-choices swatches" : "setting-choices");
  row.setAttribute("role", "radiogroup"); row.setAttribute("aria-label", label);
  for (const option of options) {
    const button = el("button", undefined, "setting-choice" + (option === chosen ? " active" : ""));
    button.type = "button"; button.setAttribute("role", "radio"); button.setAttribute("aria-checked", String(option === chosen));
    button.dataset.value = option;
    if (swatches) { const dot = el("span", undefined, "swatch swatch-" + option); dot.setAttribute("aria-hidden", "true"); button.append(dot); }
    button.append(el("span", names[option]));
    button.onclick = () => { onPick(option); renderSettings(); };
    row.append(button);
  }
  group.append(row);
  return group;
}
function regionSection() {
  const box = el("section", undefined, "settings-section");
  box.append(el("h3", "Hora y moneda"), DobbyRegion.controls(async value => {
    const saved = await api("/api/region", value);
    DobbyRegion.adopt(saved);
    await refreshGame();
    toast("Hora y moneda guardadas.");
  }));
  return box;
}
async function syncRegion() {
  try {
    const updated = DobbyRegion.adopt(await api("/api/region"));
    if (updated && !$("settings").hidden) renderSettings();
    if (updated && !$("game").hidden) await refreshGame();
  } catch { /* Keep the last local settings while DOBBY reconnects. */ }
}
function renderSettings() {
  const body = $("settings-body"), theme = appearance(), choice = theme.current();
  if (!body) return;
  const section = el("section", undefined, "settings-section");
  section.append(el("h3", "Apariencia"),
    settingChoices("Tema", theme.themes, themeNames, choice.theme, value => theme.set({theme:value})),
    el("p", choice.theme === "auto" ? "Auto sigue el modo de Windows: ahora está en " + (choice.resolved === "light" ? "claro" : "oscuro") + "." : "Auto sigue el modo claro u oscuro de Windows.", "fine"),
    settingChoices("Color", theme.accents, accentNames, choice.accent, value => theme.set({accent:value}), true),
    sectionStyles(theme, choice),
    settingChoices(tr("Idioma de DOBBY"), Object.keys(UI_LANGUAGES), UI_LANGUAGES, uiLanguage, setUiLanguage),
    el("p", "Por ahora cambia la barra, los títulos, las pestañas de Ajustes y el cuadro para escribir. Lo demás sigue en español mientras se traduce.", "fine"));
  body.replaceChildren(settingsPanel("look", section, regionSection()), settingsPanel("phone", mobileSettings()), settingsPanel("notices", museSettings()),
    settingsPanel("dobby", namesSection(), dobbySettings(), windowSettings()), settingsPanel("modes", modesSettings()));
  showSettingsTab(settingsTab, {remember:false});
  // «Recibirlos en WhatsApp con Muse» (Avisos) jumps here once the phone status has loaded and drawn its part.
  if (museWanted && mobile) { museWanted = false; $("muse-settings")?.scrollIntoView?.({block:"start"}); }
}
var museWanted = false;
// Idioma de DOBBY (0.1.90), first stage: the rail, the panel titles, the tabs of Ajustes and the box to write.
// The rest of the screens are still in Spanish; each new translation goes in UI_TEXT, keyed by the Spanish text.
const UI_LANGUAGES = {"es-419":"Español (Latinoamérica)", en:"English", it:"Italiano", tr:"Türkçe"};
const UI_TEXT = {
  en:{"Mesa":"Desk", "Mesa de trabajo":"Workbench", "Chats":"Chats", "Chats y proyectos":"Chats and projects", "Memoria":"Memory", "Empleo":"Jobs", "Racha":"Streak",
      "Racha y monedas":"Streak and coins", "Conexiones":"Connections", "Ajustes":"Settings", "Ayuda":"Help", "Apariencia":"Appearance", "Celular":"Phone",
      "Avisos":"Notices", "Dobby":"Dobby", "Modos":"Modes", "Buscar en Ajustes…":"Search settings…", "Escribe qué necesitas hacer.":"Write what you need to do.",
      "Idioma de DOBBY":"DOBBY's language"},
  it:{"Mesa":"Scrivania", "Mesa de trabajo":"Scrivania", "Chats":"Chat", "Chats y proyectos":"Chat e progetti", "Memoria":"Memoria", "Empleo":"Lavoro", "Racha":"Serie",
      "Racha y monedas":"Serie e monete", "Conexiones":"Connessioni", "Ajustes":"Impostazioni", "Ayuda":"Aiuto", "Apariencia":"Aspetto", "Celular":"Telefono",
      "Avisos":"Avvisi", "Dobby":"Dobby", "Modos":"Modalità", "Buscar en Ajustes…":"Cerca nelle impostazioni…", "Escribe qué necesitas hacer.":"Scrivi cosa ti serve.",
      "Idioma de DOBBY":"Lingua di DOBBY"},
  tr:{"Mesa":"Masa", "Mesa de trabajo":"Çalışma masası", "Chats":"Sohbetler", "Chats y proyectos":"Sohbetler ve projeler", "Memoria":"Hafıza", "Empleo":"İş", "Racha":"Seri",
      "Racha y monedas":"Seri ve paralar", "Conexiones":"Bağlantılar", "Ajustes":"Ayarlar", "Ayuda":"Yardım", "Apariencia":"Görünüm", "Celular":"Telefon",
      "Avisos":"Bildirimler", "Dobby":"Dobby", "Modos":"Modlar", "Buscar en Ajustes…":"Ayarlarda ara…", "Escribe qué necesitas hacer.":"Ne yapman gerektiğini yaz.",
      "Idioma de DOBBY":"DOBBY'nin dili"}};
var uiLanguage = (() => { try { const saved = localStorage.getItem("dobby.idioma"); return UI_LANGUAGES[saved] ? saved : "es-419"; } catch { return "es-419"; } })();
function tr(text) { return UI_TEXT[uiLanguage]?.[text] || text; }
function translateLabel(button) {
  const span = [...button.children].filter(node => node.tagName === "SPAN").pop();
  if (!span) return;
  button.dataset.es ||= span.textContent;
  span.textContent = tr(button.dataset.es);
  if (button.classList.contains("nav")) { button.dataset.esTitle ||= button.getAttribute("title"); const title = tr(button.dataset.esTitle); button.setAttribute("title", title); button.setAttribute("aria-label", title); }
}
function applyLanguage() {
  if (document.documentElement) document.documentElement.lang = uiLanguage;
  document.querySelectorAll(".nav").forEach(translateLabel);
  document.querySelectorAll("[data-settings-tab]").forEach(translateLabel);
  for (const id of ["task", "settings-search"]) {
    const box = $(id); if (!box) continue;
    box.dataset.es ||= box.getAttribute("placeholder"); box.setAttribute("placeholder", tr(box.dataset.es));
  }
  const panel = $("utility-panel");
  if (panel && !panel.hidden && panel.dataset.tab) $("panel-title").textContent = tr({memory:"Memoria", history:"Chats y proyectos", jobs:"Empleo", game:"Racha y monedas", settings:"Ajustes", help:"Ayuda"}[panel.dataset.tab] || $("panel-title").textContent);
}
function setUiLanguage(value) {
  uiLanguage = UI_LANGUAGES[value] ? value : "es-419";
  try { localStorage.setItem("dobby.idioma", uiLanguage); } catch {}
  applyLanguage();
}
// Ajustes in tabs (0.1.74): each part in its own tab, and a search that looks in all of them at once.
// All the tabs are drawn (only the chosen one shows), so a search, a notice or a button can take you to any part.
const SETTINGS_TABS = {connections:"Conexiones", look:"Apariencia", phone:"Celular", notices:"Avisos y WhatsApp", dobby:"Dobby y ventana", modes:"Modos", jobs:"Empleo"};
// Conexiones (0.1.89, before its own panel): the accounts, their quota and their tools, read again each time it opens.
function loadConnections() { refreshUsage(); loadToolBoard().catch(() => {}); }
var settingsTab = (() => { try { const saved = localStorage.getItem("dobby.ajustes.tab"); return SETTINGS_TABS[saved] ? saved : "look"; } catch { return "look"; } })();
var settingsQuery = "";
function settingsPanel(name, ...parts) {
  const panel = el("div", undefined, "settings-panel"); panel.id = "settings-panel-" + name;
  panel.setAttribute("role", "tabpanel"); panel.setAttribute("aria-labelledby", "settings-tab-btn-" + name); panel.dataset.settingsPanel = name;
  panel.append(...parts);
  return panel;
}
function foldText(text) { return String(text || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase(); }
function settingsPanels() { return [$("settings-panel-connections"), ...($("settings-body")?.querySelectorAll(".settings-panel") || []), $("settings-panel-jobs")].filter(Boolean); }
// 0.1.102: each part of Ajustes says its state in the menu (show the state instead of describing the setting).
function settingsTabStatus(name) {
  const who = setupInfo?.identity, theme = appearance().current();
  if (name === "connections") {
    const items = setupInfo?.connections || [];
    if (!items.length) return "";
    const ready = items.filter(item => item.method !== "off" && connectionConfig(item.provider)?.available).length;
    return ready + " de " + items.filter(item => item.method !== "off").length + " listas";
  }
  if (name === "look") return (themeNames[theme.theme] || theme.theme) + " · " + (accentNames[theme.accent] || theme.accent);
  if (name === "phone") return !mobile ? "" : mobile.unavailable ? "Sin estado" : mobile.active ? (mobile.phone_seen ? "Conectado" : "Esperando al celular") : "Sin activar";
  if (name === "dobby") return who ? [who.owner, who.assistant].filter(Boolean).join(" · ") : "";
  if (name === "jobs") { const keys = jobs?.keys; return !keys ? "" : [keys.reed_key ? "Reed ✓" : "", keys.linkedin_client_id ? "LinkedIn ✓" : ""].filter(Boolean).join(" · ") || "Sin claves (opcional)"; }
  if (name === "notices") return "Avisos y WhatsApp";
  if (name === "modes") return "Aprender, Harto y los tuyos";
  return "";
}
function renderSettingsStatus() {
  document.querySelectorAll("[data-settings-tab]").forEach(button => {
    let line = button.querySelector(".settings-tab-status");
    if (!line) { line = el("small", "", "settings-tab-status"); button.append(line); }
    line.textContent = settingsTabStatus(button.dataset.settingsTab);
  });
}
function showSettingsTab(name, {remember = true} = {}) {
  settingsTab = SETTINGS_TABS[name] ? name : "look";
  if (remember) try { localStorage.setItem("dobby.ajustes.tab", settingsTab); } catch {}
  document.querySelectorAll("[data-settings-tab]").forEach(button => {
    const active = button.dataset.settingsTab === settingsTab;
    button.classList.toggle("active", active); button.setAttribute("aria-selected", String(active)); button.setAttribute("tabindex", active ? "0" : "-1");
    if (active && button.parentElement && button.parentElement.scrollWidth > button.parentElement.clientWidth)
      button.parentElement.scrollLeft = Math.max(0, button.offsetLeft - 16);
  });
  if (settingsTab === "jobs" && $("jobs-keys-box")) $("jobs-keys-box").open = true;  // In its own tab it does not need opening.
  renderSettingsStatus();
  applySettingsSearch();
}
// Typing shows, from every tab, only the parts that have those words (accents and capitals do not matter);
// the tabs without them fade. Empty again: back to the chosen tab.
function applySettingsSearch() {
  const words = foldText(settingsQuery).split(/\s+/).filter(Boolean), found = new Set();
  for (const panel of settingsPanels()) {
    const parts = Array.from(panel.children).filter(part => part.classList.contains("settings-section"));
    let any = false;
    for (const part of parts) {
      const hit = !words.length || words.every(word => foldText(part.textContent).includes(word));
      part.hidden = words.length ? !hit : false;
      if (words.length && hit) { any = true; if (part.tagName === "DETAILS") part.open = true; }
    }
    if (any) found.add(panel.dataset.settingsPanel);
    panel.hidden = words.length ? !any : panel.dataset.settingsPanel !== settingsTab;
  }
  document.querySelectorAll("[data-settings-tab]").forEach(button => button.classList.toggle("dim", Boolean(words.length) && !found.has(button.dataset.settingsTab)));
  const empty = $("settings-search-empty");
  if (empty) { empty.hidden = !words.length || found.size > 0; empty.textContent = "Nada en Ajustes dice «" + settingsQuery.trim() + "». Prueba con otra palabra, como celular, tema, llave o WhatsApp."; }
}
// Open Ajustes on one tab (from a notice, Empleo or the install link), with the search cleared.
function openSettings(name) {
  settingsQuery = ""; if ($("settings-search")) $("settings-search").value = "";
  showSettingsTab(name);
  tab("settings");
}
// Where Dobby lives (0.1.54): beside the box to write, in the corner of the screen (its own little window that floats
// over the other apps, like ChatGPT's pets: workbench/corner.py) or hidden. It is one Dobby: when he goes to the corner
// he disappears from here with his magic, and appears there; when he comes back, the other way round.
// The server keeps the choice, so the corner can send him back to the chat too.
var dobbyHome = {place:"chat", corner:{open:false, starting:false}, here:false, timer:null, note:""};
const DOBBY_PLACES = {chat:"En el chat", corner:"En la esquina", off:"Oculto"};
// «Apareciendo» backwards: he waves goodbye and vanishes in a burst of stars (row 0 of the sprite sheet).
const VANISH = {frames:[5, 4, 3, 2, 1, 0], delays:[160, 120, 110, 110, 130, 180]};
function dobbyHere() {
  const {place, corner} = dobbyHome;
  // In the corner but its window is not there (it could not open or was closed): he stays here.
  return place === "chat" || (place === "corner" && !corner.open && !corner.starting);
}
function vanishMascot(instant = false) {
  const dock = $("mascot-dock"), figure = $("mascot");
  return new Promise(done => {
    if (!dock || dock.hidden) return done();
    const finish = () => { dock.hidden = true; mascot.leaving = false; document.body.classList.remove("dobby-in-chat"); done(); };
    stopWaiting(true);  // Whatever he was doing while waiting, he leaves from his place.
    if (instant || mascot.textOnly || !figure || globalThis.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return finish();
    clearTimeout(figure.timer);  // The component's own timer: its frames stop changing while he leaves.
    mascot.leaving = true;
    let step = 0;
    const next = () => {
      if (step === VANISH.frames.length) return finish();
      figure.style.backgroundPosition = VANISH.frames[step] * 20 + "% 0%";
      setTimeout(next, VANISH.delays[step++]);
    };
    next();
  });
}
function returnMascot() {
  const dock = $("mascot-dock"), figure = $("mascot");
  if (!dock || !dock.hidden) return;
  dock.hidden = false; mascot.leaving = false; mascot.shown = null;
  document.body.classList.add("dobby-in-chat");
  const again = figure?.getAttribute("state") === "appearing";
  if (mascotAppear() && again) figure.play?.("appearing"); else showMascot();
}
async function applyDobbyHome(instant = false) {
  const want = dobbyHere();
  if (want === dobbyHome.here) return;
  dobbyHome.here = want;
  if (want) returnMascot(); else await vanishMascot(instant);
}
async function refreshDobbyHome(first = false) {
  clearTimeout(dobbyHome.timer);
  let status;
  try { status = await api("/api/desktop/corner"); } catch { status = null; }
  // Without an answer (an older DOBBY, or it is closing) he stays where he was; on opening, here.
  if (!status || !DOBBY_PLACES[status.place]) return first ? applyDobbyHome() : undefined;
  // Before 0.1.54 «ponerlo en la esquina al abrir DOBBY» was a box in this window: the choice moves to the server.
  let wanted = null;
  try { if (first && !status.chosen && localStorage.getItem("dobby.corner.auto") === "1") wanted = "corner"; localStorage.removeItem("dobby.corner.auto"); } catch {}
  dobbyHome.place = status.place; dobbyHome.corner = {open:Boolean(status.open), starting:Boolean(status.starting)};
  if (wanted || (first && status.place === "corner" && !status.open && !status.starting)) return setDobbyPlace("corner", {quiet:true});
  await applyDobbyHome(first);
  // While he is in the corner, look now and then: he can come back from there («Volver al chat»).
  if (status.place === "corner") dobbyHome.timer = setTimeout(refreshDobbyHome, 2000);
}
async function cornerGone() {
  for (let tries = 0; tries < 16; tries++) {
    await new Promise(next => setTimeout(next, 300));
    try { const status = await api("/api/desktop/corner"); if (!status?.open) return; } catch { return; }
  }
}
async function setDobbyPlace(place, {quiet = false} = {}) {
  if (!DOBBY_PLACES[place]) return false;
  const from = dobbyHome.place;
  clearTimeout(dobbyHome.timer);
  // To the corner: he says goodbye here first, then appears there.
  if (place !== "chat") { dobbyHome.here = false; await vanishMascot(quiet); }
  let reply;
  try { reply = await api("/api/desktop/corner", {action:"place", place}); }
  catch (error) {
    dobbyHome.note = error.message;
    if (!quiet) toast(error.message);
    dobbyHome.here = false; dobbyHome.place = from === "corner" ? "chat" : from; await applyDobbyHome();
    if ($("settings") && !$("settings").hidden) renderSettings();
    return false;
  }
  dobbyHome.place = reply.place; dobbyHome.corner = {open:Boolean(reply.open), starting:Boolean(reply.starting)};
  dobbyHome.note = {corner:"Dobby se fue a tu esquina. Ctrl+Alt+D lo trae al frente y abre su chat rápido.",
    chat:"Dobby volvió al chat.", off:"Dobby está oculto. Elige En el chat o En la esquina para traerlo."}[reply.place];
  if (reply.closing) await cornerGone();  // From the corner: he says goodbye there first, then appears here.
  dobbyHome.corner.open = dobbyHome.corner.open && reply.place === "corner";
  await applyDobbyHome();
  if (!quiet && from !== reply.place) toast(dobbyHome.note);
  if ($("settings") && !$("settings").hidden) renderSettings();
  if (reply.place === "corner") dobbyHome.timer = setTimeout(refreshDobbyHome, 2000);
  return true;
}
function dobbySettings() {
  const section = el("section", undefined, "settings-section");
  section.append(el("h3", "Dobby"),
    el("p", "Dobby es uno solo: vive junto al cuadro para escribir, en la esquina de tu pantalla o escondido. Te muestra si una IA está trabajando, si te necesita, si algo falló o si ya terminó.", "fine"),
    settingChoices("Dónde está Dobby", Object.keys(DOBBY_PLACES), DOBBY_PLACES, dobbyHome.place, value => setDobbyPlace(value)),
    el("p", "En la esquina flota sobre tus otras apps, como las mascotas de ChatGPT, y le puedes escribir o dictar un mensaje rápido (va a Sin proyecto). Ctrl+Alt+D lo trae al frente. Clic derecho en él: Mini, ocultarlo un rato o volver al chat. Necesita la ventana propia instalada.", "fine"));
  if (dobbyHome.note) section.append(el("p", dobbyHome.note, "fine"));
  return section;
}
// What Dobby in the corner should stop showing as «listo»: what the owner is looking at in this window.
function markSeen(which) {
  if (document.hidden || (typeof document.hasFocus === "function" && !document.hasFocus())) return;
  api("/api/activity/seen", which).catch(() => {});
}
// «Abrir en DOBBY» from the corner: this window opens that conversation (in its project) when it comes to the front.
async function takePendingOpen() {
  try {
    const reply = await api("/api/desktop/take-open", {});
    const wanted = reply?.open;
    if (!wanted || busy) return;
    if (await useProject(wanted.project_id)) await loadConversation(wanted.conversation_id);
    markSeen({conversation_id:wanted.conversation_id});
  } catch {}
}
// DOBBY as an installed app: Chrome and Edge then drop the title bar and draw the window buttons over the page.
let installPrompt = null, installNote = "", windowStatus = null, windowStatusAsked = false;
async function loadWindowStatus() {
  windowStatusAsked = true;
  try { windowStatus = await api("/api/desktop/window"); } catch { windowStatus = null; }
  if ($("settings") && !$("settings").hidden) renderSettings();
}
globalThis.addEventListener?.("beforeinstallprompt", event => { event.preventDefault?.(); installPrompt = event; if ($("settings") && !$("settings").hidden) renderSettings(); });
globalThis.addEventListener?.("appinstalled", () => { installPrompt = null; installNote = "Instalado. Cierra esta ventana y abre DOBBY desde su icono: se abrirá sin barra."; if ($("settings") && !$("settings").hidden) renderSettings(); });
// Only an installed app can hide the title bar. The --app window that DOBBY opened until now also says
// "standalone", so that alone does not prove DOBBY is installed.
function installedWindow() {
  return Boolean(globalThis.matchMedia?.("(display-mode: window-controls-overlay)")?.matches);
}
// Ajustes · Celular (0.1.63, workbench/mobile.py): DOBBY in the phone through a Google Drive folder, also with the PC off.
let mobile = null;
async function refreshMobile() {
  try { mobile = await api("/api/mobile/status"); } catch (error) { mobile = {error: error.message, unavailable: true}; }
  if ($("settings") && !$("settings").hidden) renderSettings();
}
function mobileLink(text, url) { const link = el("a", text); link.href = url; link.target = "_blank"; link.rel = "noopener noreferrer"; return link; }
function mobileSettings() {
  const section = el("section", undefined, "settings-section mobile-settings");
  section.append(el("h3", "Celular"), el("p", "DOBBY en tu celular por tu Google Drive, aunque la PC esté apagada: un chat con DOBBY, Vacantes, Racha y monedas, registrar CVs y el estilo. "
    + "En el chat, lo sencillo lo contesta Gemini gratis en el celular y lo pesado llega aquí como recado: esta PC lo contesta con tus planes, en modo Normal, y puede buscar en internet (🌐). "
    + "Los temas del celular quedan en Chats con 📱, también lo que contestó Gemini. "
    + "La app del celular es la que deja tu PC en Drive, así siempre va en la misma versión.", "fine"));
  if (!mobile) { section.append(el("p", "Revisando…", "fine")); return section; }
  if (mobile.unavailable) { section.append(el("p", "No pude ver el estado (" + mobile.error + "). Reinicia DOBBY si acabas de actualizarlo.", "fine")); return section; }
  const run = async (path, data, message) => { mobile = await api(path, data); renderSettings(); if (message) toast(message); };
  if (!mobile.active) {
    const field = el("label", "Carpeta de Google Drive"), input = el("input"), activate = el("button", "Activar", "primary");
    input.value = mobile.suggested || ""; input.placeholder = "G:\\Mi unidad\\Proyectos"; input.autocomplete = "off"; field.append(input);
    activate.type = "button";
    activate.onclick = guard(() => run("/api/mobile/activate", {folder:input.value}, "Listo: DOBBY dejó la app y tus datos en Drive. Sigue los pasos para abrirla en el celular."));
    section.append(el("p", mobile.suggested ? "Se crea la carpeta DOBBY-celular ahí; Google Drive la sube sola." : "No encontré Google Drive para ordenadores. Escribe la carpeta de tu Drive (por ejemplo G:\\Mi unidad).", "fine"),
      field, activate);
    return section;
  }
  const facts = el("ul", undefined, "mobile-facts");
  facts.append(el("li", "Carpeta: " + mobile.folder + (mobile.found ? "" : " · no la encuentro (¿está abierto Google Drive?)")),
    el("li", mobile.last_export ? "La PC dejó sus datos: " + localTime(mobile.last_export) : "La PC todavía no deja datos."),
    el("li", mobile.phone_seen ? "Lo último del celular: " + localTime(mobile.phone_seen) + " · " + mobile.applied + " cambios aplicados aquí" : "El celular todavía no guarda nada."),
    el("li", "Versión de la app del celular: " + mobile.version + " (la de esta PC)"
      + (mobile.restart ? " · la " + mobile.restart + " ya está guardada: reinicia DOBBY para que llegue al celular y a los recados" : "")),
    el("li", mobile.recados?.pending ? mobile.recados.pending + (mobile.recados.pending === 1 ? " recado del celular esperando respuesta" : " recados del celular esperando respuesta")
      : mobile.recados?.answered ? "Recados contestados: " + mobile.recados.answered + (mobile.recados.last ? " · el último " + localTime(mobile.recados.last) : "") : "Todavía no llegan recados del celular."));
  section.append(facts);
  // 0.1.65: the newest chats of this PC, in Drive for the phone (to read them and go on there).
  const share = el("label", undefined, "mobile-share"), shareBox = el("input");
  shareBox.type = "checkbox"; shareBox.checked = mobile.share_chats !== false;
  shareBox.onchange = guard(() => run("/api/mobile/chats", {on:shareBox.checked}, shareBox.checked ? "Tus chats recientes se ven en el celular." : "Tus chats de la PC ya no van al celular."));
  share.append(shareBox, el("span", " Ver mis chats de la PC en el celular (los 15 más recientes, de todos los proyectos; se guardan en tu Google Drive)"));
  section.append(share);
  if (mobile.error) section.append(el("p", "Último problema: " + mobile.error, "warning"));
  const steps = el("ol", undefined, "mobile-steps"), copy = el("button", "Copiar el código"), url = el("input"), saveUrl = el("button", "Guardar dirección");
  copy.type = saveUrl.type = "button";
  copy.onclick = guard(async () => { await copyText(mobile.script); toast("Código copiado. Pégalo en script.google.com."); });
  const one = el("li", "Copia el código para Google: "); one.append(copy);
  const two = el("li", "Abre "); two.append(mobileLink("script.google.com", "https://script.google.com/home/projects/create"),
    el("span", " con tu cuenta de Google: en el proyecto nuevo borra lo que trae, pega el código y guarda (💾)."));
  const three = el("li", "Implementar → Nueva implementación → ⚙ Aplicación web. Ejecutar como: Yo. Quién tiene acceso: Solo yo. Implementar y autoriza el acceso a tu Drive "
    + "y a «conectarse a un servicio externo» (es la llamada a Gemini). Si avisa que la app no está verificada: Configuración avanzada → Ir a… (es tuya; nadie más puede abrirla). "
    + "Si ya lo habías pegado antes de la 0.1.64, pega el código nuevo y en Gestionar implementaciones → Editar → Nueva versión.");
  const four = el("li", "Pega aquí la dirección que te da (termina en /exec), ábrela en el celular y, en Safari, Compartir → Añadir a pantalla de inicio.");
  url.value = mobile.url || ""; url.placeholder = "https://script.google.com/macros/s/…/exec"; url.autocomplete = "off"; url.inputMode = "url";
  saveUrl.onclick = guard(() => run("/api/mobile/url", {url:url.value}, url.value ? "Dirección guardada." : "Dirección borrada."));
  const urlRow = el("div", undefined, "mobile-url"); urlRow.append(url, saveUrl); four.append(urlRow);
  if (mobile.url) {
    four.append(mobileLink("Abrir la app del celular ↗", mobile.url));
    // 0.1.72: each app alone on the phone too — the same address with ?app=, as its own icon on the home screen.
    const alone = el("p", "Cada app con su propio icono en el celular: abre una de estas direcciones en Safari y Añadir a pantalla de inicio: ", "fine");
    [["racha", "Racha y monedas"], ["tareas", "Tareas"], ["empleo", "Vacantes"]].forEach(([id, name], index) => {
      if (index) alone.append(el("span", " · "));
      alone.append(mobileLink(name, mobile.url + "?app=" + id));
    });
    four.append(alone);
  }
  const five = el("li", "Para Gemini gratis: saca una clave en "); five.append(mobileLink("aistudio.google.com", "https://aistudio.google.com/apikey"),
    el("span", " (sin tarjeta) y pégala en el celular, en la pestaña DOBBY. Se guarda solo en tu cuenta de Google, no en tu Drive ni en esta PC."));
  steps.append(one, two, three, four, five);
  const actions = el("div", undefined, "jobs-actions"), now = el("button", "Sincronizar ahora"), off = el("button", "Desactivar");
  now.type = off.type = "button";
  now.onclick = guard(() => run("/api/mobile/sync", {}, "Sincronizado con la carpeta de Drive."));
  off.onclick = guard(() => run("/api/mobile/deactivate", {}, "El celular ya no se sincroniza. La carpeta queda en Drive."));
  actions.append(now, off);
  section.append(el("p", "Para abrirlo en el celular (una sola vez):", "setting-label"), steps, actions, ownAppSettings(run));
  return section;
}
// 0.1.73 · Tu propia app: the phone app on its own page (GitHub Pages, free), with the Dobby icon, without the white
// strip and with updates that do not need this PC. Your data stays in your Drive; the page reaches it with a key.
function ownAppSettings(run) {
  const box = el("div", undefined, "own-app");
  box.append(el("p", "Tu propia app (recomendada)", "setting-label"),
    el("p", "La misma app del celular, pero en una página tuya: con el logo de Dobby en la pantalla de inicio, sin la franja blanca de Google "
      + "y se actualiza sola, aunque esta PC esté apagada. Tus datos se quedan en tu Drive: la página entra con una llave que solo tienen tu cuenta de Google y tu celular.", "fine"));
  const steps = el("ol", undefined, "mobile-steps"), build = el("button", "Preparar los archivos"), url = el("input"), save = el("button", "Guardar dirección de tu app");
  const copy = el("button", "Copiar el código (versión 4)");
  build.type = save.type = copy.type = "button";
  build.onclick = guard(async () => {
    const result = await api("/api/mobile/own-app/build", {});
    toast("Listo: " + result.files.length + " archivos en " + result.folder);
    built.textContent = "Archivos de la versión " + result.version + " en: " + result.folder + " (súbelos todos, con la carpeta iconos).";
  });
  const built = el("p", "", "fine");
  url.value = mobile.own_app || ""; url.placeholder = "https://tu-usuario.github.io/dobby-celular/"; url.autocomplete = "off"; url.inputMode = "url";
  save.onclick = guard(() => run("/api/mobile/own-app", {url:url.value}, url.value ? "Dirección de tu app guardada: el código de Google ya la lleva." : "Dirección borrada."));
  copy.onclick = guard(async () => { await copyText(mobile.script); toast("Código versión 4 copiado. Pégalo en script.google.com."); });
  const one = el("li", "Crea una cuenta gratis en "); one.append(mobileLink("github.com", "https://github.com/signup"),
    el("span", " y un repositorio público llamado dobby-celular (New repository → Public → Create)."));
  const two = el("li", "Prepara los archivos de tu app y súbelos al repositorio (Add file → Upload files, arrastra todo lo de la carpeta). "
    + "Si conectaste GitHub a Claude, Claude también puede subirlos por ti. "); two.append(build, built);
  const three = el("li", "En el repositorio: Settings → Pages → Deploy from a branch → main y / (root) → Save. En un minuto te da la dirección; pégala aquí:");
  const row = el("div", undefined, "mobile-url"); row.append(url, save); three.append(row);
  const four = el("li", "Copia el código de Google y pégalo en tu proyecto de script.google.com (borra lo de antes, guarda). Luego Implementar → Nueva implementación → "
    + "Aplicación web. Ejecutar como: Yo. Quién tiene acceso: Cualquier persona. Tu implementación de antes queda igual. "); four.append(copy);
  const five = el("li", "En el editor de script.google.com elige la función crearLlave y pulsa ▶ Ejecutar. Te llega un correo con un enlace: ábrelo en el celular, "
    + "toca Conectar y luego, en Safari, Compartir → Añadir a pantalla de inicio. Ya sale con el logo de Dobby.");
  steps.append(one, two, three, four, five);
  box.append(steps, el("p", "Cada versión nueva de DOBBY: vuelve a preparar los archivos y súbelos (o pídeselo a Claude). La app del celular se pone al día sola al abrirla. "
    + "No reenvíes el correo de la llave; si crees que alguien la vio, vuelve a ejecutar crearLlave y conecta otra vez.", "fine"));
  if (mobile.own_app) box.append(mobileLink("Abrir tu app ↗", mobile.own_app));
  return box;
}
// Ajustes · Muse y WhatsApp (0.1.71): DOBBY leaves its notices in the phone's Drive folder; Muse reads them there.
function museSettings() {
  const section = el("section", undefined, "settings-section muse-settings"); section.id = "muse-settings";
  section.append(el("h3", "Muse y WhatsApp"), el("p", "Muse (la IA de Meta en tu WhatsApp) puede mandarte los avisos de DOBBY. DOBBY deja una copia en tu Google Drive, "
    + "en la carpeta DOBBY-celular («Avisos de DOBBY.txt»), y Muse la lee con su conector de Google Drive. DOBBY no se conecta a Muse ni a WhatsApp: solo deja el archivo.", "fine"));
  if (!mobile || mobile.unavailable) { section.append(el("p", mobile ? "No pude ver el estado." : "Revisando…", "fine")); return section; }
  if (!mobile.active) { section.append(el("p", "Primero activa el celular (pestaña Celular): esa carpeta de Drive es la que lee Muse.", "fine")); return section; }
  const muse = mobile.muse || {};
  const run = async (on) => { mobile = await api("/api/mobile/muse", {on}); renderSettings(); toast(on ? "Los avisos se dejan en Drive para Muse." : "Los avisos ya no se dejan para Muse."); };
  const toggle = el("label", undefined, "mobile-share"), box = el("input");
  box.type = "checkbox"; box.checked = muse.on !== false; box.onchange = guard(() => run(box.checked));
  toggle.append(box, el("span", " Dejar los avisos en Drive para Muse (se revisan cada 5 minutos; el archivo cambia solo cuando cambia algo)"));
  section.append(toggle);
  if (muse.on === false) return section;
  section.append(el("p", muse.written ? "Archivo: " + muse.file + " · actualizado " + localTime(muse.written) : "El archivo se crea en la próxima sincronización (cada minuto).", "fine"));
  const steps = el("ol", undefined, "mobile-steps"), copy = el("button", "Copiar el texto para Muse"); copy.type = "button";
  copy.onclick = guard(async () => { await copyText(muse.prompt || ""); toast("Copiado. Pégaselo a Muse en WhatsApp."); });
  const three = el("li", "Crea la tarea diaria: copia este texto y mándaselo a Muse. "); three.append(copy, el("blockquote", muse.prompt || "", "muse-prompt"));
  steps.append(el("li", "En Muse (WhatsApp o su app), conecta Google Drive con la misma cuenta de tu carpeta DOBBY-celular: Ajustes → Conectores, o pídele «Conecta mi Google Drive»."),
    el("li", "Pruébalo: pregúntale «¿Qué avisos tengo en DOBBY?». Debe leer el archivo y contestarte."),
    three,
    el("li", "Si Muse te dice que una tarea programada no puede leer tu Drive, dímelo y buscamos otra ruta. Cuando quieras, pregúntale también por tu racha o tus vacantes: el archivo trae un resumen."));
  section.append(el("p", "Para recibirlos en WhatsApp (una sola vez):", "setting-label"), steps,
    el("p", "Usar Muse como modelo dentro del chat de DOBBY necesitaría Muse Code, que se paga aparte de Muse. No se activa sin que lo decidas.", "fine"));
  return section;
}
function windowSettings() {
  const section = el("section", undefined, "settings-section");
  section.append(el("h3", "Ventana"));
  if (globalThis.pywebview) {
    section.append(el("p", "DOBBY está en su propia ventana de Windows, sin navegador. Tu icono de DOBBY abre esta ventana.", "fine"));
    const row = el("div", undefined, "jobs-actions");
    const chrome = el("button", "Abrir en Chrome"); chrome.type = "button";
    chrome.title = "Abre DOBBY en tu navegador (Chrome o el que tengas por defecto). Esta ventana sigue abierta.";
    chrome.onclick = guard(async () => {
      const result = await api("/api/desktop/open-in-browser", {});
      installNote = result.opened ? "Se abrió DOBBY en tu navegador." : "No se pudo abrir el navegador. Escribe 127.0.0.1:8765 en Chrome.";
      renderSettings();
    });
    const icon = el("button", "Poner el icono de DOBBY en el escritorio"); icon.type = "button";
    icon.title = "Vuelve a crear el icono DOBBY del escritorio para que abra esta ventana (reemplaza el que haya creado Chrome con el mismo nombre).";
    icon.onclick = guard(async () => {
      await api("/api/desktop/shortcut", {});
      installNote = "Listo: el icono DOBBY del escritorio abre esta ventana. Si te quedó otro icono de Chrome, puedes borrarlo.";
      renderSettings();
    });
    row.append(chrome, icon); section.append(row);
    if (installNote) section.append(el("p", installNote, "fine"));
    return section;
  }
  if (!windowStatusAsked) loadWindowStatus();
  const own = el("div", undefined, "jobs-actions");
  if (windowStatus?.installed) {
    section.append(el("p", "Ventana propia: instalada. Es DOBBY como app aparte de Windows, sin nada de Chrome. Se abre con tu icono de DOBBY (el de PowerShell) o con este botón; después puedes cerrar esta ventana de Chrome.", "fine"));
    const openOwn = el("button", "Abrir ventana propia", "primary"); openOwn.type = "button";
    openOwn.onclick = guard(async () => {
      openOwn.disabled = true; openOwn.textContent = "Abriendo…";
      try {
        const result = await api("/api/desktop/open-window", {});
        installNote = result.existing ? "Ya estaba abierta: la traje al frente." : "Listo: se abrió la ventana propia de DOBBY. Ya puedes cerrar esta.";
      } catch (error) { installNote = error.message; }
      renderSettings();
    });
    own.append(openOwn);
  } else {
    section.append(el("p", "Ventana propia: DOBBY se abre como una app aparte de Windows, sin Chrome, extensiones ni menús del navegador, con la barra de arriba del color de DOBBY. Se instala una vez (pywebview, con el motor de Edge que ya trae Windows); después el icono de siempre la abre. Seguirás pudiendo abrirlo en Chrome.", "fine"));
    if (windowStatusAsked && windowStatus) section.append(el("p", "Todavía no está instalada para el Python de DOBBY.", "fine"));
    const ownButton = el("button", "Instalar ventana propia", "primary"); ownButton.type = "button";
    ownButton.onclick = guard(async () => {
      await api("/api/desktop/install-window", {});
      installNote = "Se abrió una ventana negra que lo instala. Cuando diga «Listo», pulsa Comprobar.";
      renderSettings();
    });
    const check = el("button", "Comprobar"); check.type = "button";
    check.onclick = guard(async () => { installNote = ""; await loadWindowStatus(); });
    own.append(ownButton, check);
  }
  section.append(own);
  if (installedWindow()) {
    section.append(el("p", "Ahora mismo está instalado como app de Chrome: sin barra, pero con los botones de Chrome.", "fine"));
    if (installNote) section.append(el("p", installNote, "fine"));
    return section;
  }
  section.append(el("p", "O, sin instalar nada, como app de Chrome o Edge (sin barra, pero con los botones del navegador):", "fine"));
  const row = el("div", undefined, "jobs-actions");
  if (installPrompt) {
    const install = el("button", "Instalar DOBBY como app"); install.type = "button";
    install.onclick = guard(async () => {
      const prompt = installPrompt; installPrompt = null;
      await prompt.prompt();
      const choice = await prompt.userChoice?.catch?.(() => null);
      installNote = choice?.outcome === "accepted" ? "Instalado. Cierra esta ventana y abre DOBBY desde su icono: se abrirá sin barra." : "No se instaló. Puedes volver a intentarlo cuando quieras.";
      renderSettings();
    });
    row.append(install);
  } else {
    const open = el("button", "Abrir en el navegador para instalar"); open.type = "button";
    open.onclick = guard(async () => {
      const result = await api("/api/desktop/open-in-browser", {install:true});
      installNote = result.opened ? "Se abrió DOBBY en tu navegador. Ahí pulsa Instalar DOBBY (en Ajustes → Ventana o en el icono de la barra de direcciones)." : "No se pudo abrir el navegador. Abre http://127.0.0.1:8765 en Chrome o Edge.";
      renderSettings();
    });
    row.append(open);
  }
  section.append(row);
  if (installNote) section.append(el("p", installNote, "fine"));
  section.append(el("p", "Si ya la instalaste y aún ves la barra, pulsa la flechita ⌃ que aparece arriba a la derecha, junto a los botones de la ventana.", "fine"));
  return section;
}
function watchWindowControls() {
  const overlay = globalThis.navigator?.windowControlsOverlay;
  const update = () => document.body.classList.toggle("window-controls", Boolean(overlay?.visible));
  overlay?.addEventListener?.("geometrychange", update); update();
  try { globalThis.navigator?.serviceWorker?.register("/sw.js").catch(() => {}); } catch {}
  if (new URLSearchParams(globalThis.location?.search || "").has("instalar")) openSettings("dobby");
}
// If Windows switches between light and dark while Auto is on, the Ajustes text follows.
appearance().onChange?.(() => { if ($("settings") && !$("settings").hidden) renderSettings(); applySectionScopes(); sendAppearance(); });
applySectionScopes();
function displayChoice(value) { return value === "Automático" ? "Auto" : value; }
function populate(id, values) {
  $(id).replaceChildren(...values.map(v => {
    const option = el("option", displayChoice(typeof v === "string" ? v : v.name));
    option.value = typeof v === "string" ? v : v.id; return option;
  }));
}
async function loadProject(openLatest = true) {
  const version = ++viewVersion;
  const expectedConversation = ++conversationVersion; loadingConversation = false;
  projectId = Number($("project").value); selected = new Set();
  attachments = []; ++attachmentVersion; renderAttachments();
  status();
  conversationId = crypto.randomUUID(); resetElfMode(); applyStartMode(); messages = []; renderConversation();
  notes = []; renderNotes(); renderMemory();++memoryReviewRevision;$("memory-review-now").disabled=false;$("memory-review-list").replaceChildren();$("memory-review-status").textContent="";
  $("suggestion-info").textContent = "";
  // Tasks and provider output from one project never carry into another.
  $("task").value = ""; $("details").value = ""; invalidate();
  const result = await api("/api/notes?project_id=" + projectId);
  if (version !== viewVersion) return;
  notes = result.items;
  renderNotes(); renderMemory();
  // At start DOBBY opens on a new chat, like the ChatGPT and Claude apps; earlier chats stay in Chats.
  await Promise.all([loadHistory(), openLatest && expectedConversation === conversationVersion ? loadConversation() : Promise.resolve()]);
}
function memorySubgroups(items) {
  const groups=new Map();
  for(const note of items){
    const name=String(note.subgroup || "General").trim() || "General";
    const key=name.normalize("NFD").replace(/[\u0300-\u036f]/g,"").toLowerCase();
    if(!groups.has(key))groups.set(key,{key,name:key==="general" ? "General" : name,items:[]});
    groups.get(key).items.push(note);
  }
  return [...groups.values()].sort((a,b)=>a.name.localeCompare(b.name,"es"));
}
function renderProjectRelevance(prefix,values={}) {
  const list=$(prefix+"-relevance");list.replaceChildren();
  for(const project of state?.projects || []){
    const label=el("label",undefined,"memory-project-priority");label.append(el("span",project.name));
    const select=el("select");select.dataset.projectId=String(project.id);select.setAttribute("aria-label","Prioridad en "+project.name);
    for(const [value,text] of [["auto","Auto"],["high","Alta"],["low","Baja"],["off","No usar en Auto"]]){const option=el("option",text);option.value=value;select.append(option);}
    select.value=values[String(project.id)] || "auto";label.append(select);list.append(label);
  }
}
function readProjectRelevance(prefix) {
  const values={};for(const select of $(prefix+"-relevance").querySelectorAll("select"))if(select.value!=="auto")values[select.dataset.projectId]=select.value;
  return values;
}
function disableProjectRelevance(prefix,value) {for(const select of $(prefix+"-relevance").querySelectorAll("select"))select.disabled=value;}
function updateSubgroupChoices(prefix) {
  const category=$(prefix+"-category").value;
  const names=category==="escuela" ? ["Tec","Hull"] : category==="proyectos" ? (state?.projects || []).map(p=>p.name) : [];
  for(const note of notes)if(note.category===category && note.subgroup)names.push(note.subgroup);
  $(prefix+"-subgroup-choices").replaceChildren(...[...new Set(names)].sort().map(name=>{const option=el("option");option.value=name;return option;}));
}
function renderNotes() {
  const approved = notes.filter(n => n.approved);
  updateNoteCount();
  $("note-choices").replaceChildren();
  if (!approved.length) {
    $("note-choices").append(el("p", "No hay notas aprobadas.", "muted"));
  }
  for(const [category,name] of Object.entries(memoryCategories)) {
    const items=approved.filter(note=>(note.category || "otros")===category);if(!items.length)continue;
    const group=el("details",undefined,"note-category-group");group.open=items.some(note=>selected.has(note.id));
    group.append(el("summary",name+" · "+items.length));
    for(const subgroup of memorySubgroups(items)) {
      const child=el("details",undefined,"note-subgroup");child.open=subgroup.items.some(note=>selected.has(note.id));
      child.append(el("summary",subgroup.name+" · "+subgroup.items.length));
    for (const note of subgroup.items) {
      const label = el("label", undefined, "note-option");
      const check = el("input"); check.type = "checkbox"; check.checked = selected.has(note.id); check.disabled=busy || $("memory-mode").value==="off";
      check.addEventListener("change", () => {
        if (check.checked) selected.add(note.id); else selected.delete(note.id);
        invalidate(); updateNoteCount();
      });
      const text = el("span", note.title); text.append(el("small", note.project_id === null ? "Global" : "Solo este proyecto"));
      label.append(check, text); child.append(label);
    }
      group.append(child);
    }
    $("note-choices").append(group);
  }
}
function updateNoteCount() {
  const memoryMode=$("memory-mode").value || "auto";
  $("selected-count").textContent=memoryMode==="auto" ? "Auto"+(selected.size ? " +"+selected.size : "") : memoryMode==="off" ? "Sin memoria" : selected.size;
  $("selected-count").title=memoryMode==="auto" ? "Memoria relevante al enviar; "+selected.size+" notas fijadas" : memoryMode==="off" ? "No se añaden memorias" : selected.size+" notas elegidas";
}
function renderMemory() {
  if ($("memory-tree-dialog")?.open) renderMemoryTree();
  const openCategories=new Set([...$("memory-list").querySelectorAll(".memory-group")].filter(node=>node.open).map(node=>node.dataset.category));
  const openGroups=new Set([...$("memory-list").querySelectorAll(".memory-subgroup")].filter(node=>node.open).map(node=>node.dataset.groupKey));
  $("memory-list").replaceChildren();
  for(const [category,name] of Object.entries(memoryCategories)) {
    const items=notes.filter(note=>(note.category || "otros")===category);
    const group=el("details",undefined,"memory-group");group.dataset.category=category;group.open=openCategories.has(category);
    group.append(el("summary",name+" · "+items.length));
    const body=el("div",undefined,"memory-group-body");
    if(!items.length)body.append(el("p","Todavía no hay memorias aquí.","fine"));
    group.append(body);$("memory-list").append(group);
  for(const subgroup of memorySubgroups(items)) {
    const child=el("details",undefined,"memory-subgroup");child.dataset.groupKey=category+":"+subgroup.key;child.open=openGroups.has(child.dataset.groupKey);
    child.append(el("summary",subgroup.name+" · "+subgroup.items.length));
    const contents=el("div",undefined,"memory-subgroup-body");child.append(contents);body.append(child);
  for (const note of subgroup.items) {
    const card = el("article", undefined, "card");
    card.append(el("span", note.approved ? "Aprobada" : "Borrador por revisar", "chip" + (note.approved ? " approved" : "")),
      el("span", note.project_id === null ? "Global" : "Este proyecto", "chip"), el("h2", note.title),
      el("span",note.always_use ? "Contexto básico" : "Por relevancia","chip"));
    const detail=el("details",undefined,"memory-detail"), summary=el("summary","Ver memoria");
    detail.append(summary,el("p", note.body, "memory-body"));
    if(note.source) detail.append(el("p","Origen: "+note.source,"fine"));
    const actions = el("div", undefined, "actions");
    const edit = el("button", "Revisar / editar"); edit.onclick = () => openNote(note);
    const remove = el("button", "Eliminar"); remove.onclick = guard(async () => {
      if (!confirm("¿Eliminar esta nota? Las preparaciones guardadas conservan el contexto que usaron.")) return;
      await api("/api/notes/delete", {id:note.id}); await refreshNotes(); toast("Nota eliminada.");
    });
    actions.append(edit, remove); detail.append(actions);card.append(detail); contents.append(card);
  }
  }
  }
}
// Árbol de memorias: the same notes as the list, drawn as a map you open branch by branch.
// Centre → category → subgroup → each memory. Zoom with the wheel or the buttons, drag the background
// to move around and drag any circle to place it where you like (kept in this browser; «Orden original» undoes it).
const SVG_NS = "http://www.w3.org/2000/svg";
const TREE_STORAGE = "dobby.memory-tree.v1";
const TREE_RADII = [0, 210, 420, 640];
const tree = {open: new Set(), moves: null, layout: new Map(), view: {x: 0, y: 0, k: 1}, elements: new Map(), wires: new Map(), points: new Map(), gesture: null, query: ""};
function svgEl(tag, attributes = {}, text) {
  const item = document.createElementNS(SVG_NS, tag);
  for (const [name, value] of Object.entries(attributes)) item.setAttribute(name, String(value));
  if (text !== undefined) item.textContent = text;
  return item;
}
function shortLabel(text, size) { const value = String(text || "").trim(); return value.length > size ? value.slice(0, size - 1) + "…" : value; }
function plainSearch(text) { return String(text || "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase(); }
function treeMoves() {
  if (!tree.moves) { try { tree.moves = JSON.parse(localStorage.getItem(TREE_STORAGE) || "{}").moves || {}; } catch { tree.moves = {}; } }
  return tree.moves;
}
function saveTreeMoves() { try { localStorage.setItem(TREE_STORAGE, JSON.stringify({moves: tree.moves || {}})); } catch { /* Private storage off: the layout lasts until DOBBY closes. */ } }
function memoryTreeModel() {
  // The full tree; which parts show depends on what is open (and on the search, which opens what it finds).
  const query = plainSearch(tree.query).trim();
  const root = {key: "root", kind: "root", depth: 0, children: [], count: notes.length};
  for (const [category, name] of Object.entries(memoryCategories)) {
    const items = notes.filter(note => (note.category || "otros") === category);
    const branch = {key: "c:" + category, kind: "branch", depth: 1, name, tone: "tree-" + category, count: items.length, parent: root, children: []};
    for (const group of memorySubgroups(items)) {
      const twig = {key: "g:" + category + ":" + group.key, kind: "group", depth: 2, name: group.name, tone: branch.tone, count: group.items.length, parent: branch, children: []};
      for (const note of group.items) {
        const hit = query ? plainSearch(note.title + " " + note.body + " " + group.name).includes(query) : false;
        twig.children.push({key: "n:" + note.id, kind: "leaf", depth: 3, note, name: note.title, tone: branch.tone, parent: twig, children: [], hit, dim: !!query && !hit});
      }
      twig.hit = twig.children.some(leaf => leaf.hit);
      branch.children.push(twig);
    }
    branch.hit = branch.children.some(twig => twig.hit);
    root.children.push(branch);
  }
  return root;
}
function treeIsOpen(node) { return node.kind === "root" || tree.open.has(node.key) || (!!tree.query.trim() && node.hit); }
function memoryTreeLayout() {
  // Each visible end takes one share of the circle, so opening a branch gives it room and the others make way.
  const root = memoryTreeModel(), visible = [];
  const weight = node => {
    const shown = treeIsOpen(node) ? node.children : [];
    node.shown = shown;
    node.weight = shown.length ? shown.reduce((sum, child) => sum + weight(child), 0) + (node.kind === "branch" ? 0.6 : 0) : 1;
    return node.weight;
  };
  weight(root);
  // Each circle asks for at least the angle it needs at its distance so neighbours never overlap;
  // what is left of the circle is shared by size. Then every child takes its share inside its parent.
  const least = {branch: 132 / TREE_RADII[1], group: 92 / TREE_RADII[2], leaf: 26 / TREE_RADII[3]};
  const demand = node => {
    node.demand = Math.max(least[node.kind] || 0, node.shown.reduce((sum, child) => sum + demand(child), 0));
    return node.demand;
  };
  demand(root);
  const place = (node, start, end) => {
    node.angle = (start + end) / 2;
    const radius = TREE_RADII[node.depth];
    const moves = treeMoves(), own = moves[node.key] || [0, 0], inherited = node.parent ? node.parent.shift : [0, 0];
    node.shift = [inherited[0] + own[0], inherited[1] + own[1]];
    node.x = Math.cos(node.angle) * radius + node.shift[0];
    node.y = Math.sin(node.angle) * radius + node.shift[1];
    visible.push(node);
    let cursor = start;
    const asked = node.shown.reduce((sum, child) => sum + child.demand, 0), spare = Math.max(0, end - start - asked);
    const scale = asked > end - start ? (end - start) / asked : 1, total = node.shown.reduce((sum, child) => sum + child.weight, 0) || 1;
    for (const child of node.shown) {
      const size = child.demand * scale + spare * child.weight / total;
      place(child, cursor, cursor + size);
      cursor += size;
    }
  };
  place(root, -Math.PI / 2, Math.PI * 1.5);
  return visible;
}
function treeSize() {
  const svg = $("memory-tree"), box = svg?.getBoundingClientRect?.();
  return {w: box?.width || svg?.clientWidth || 1000, h: box?.height || svg?.clientHeight || 700};
}
function applyTreeView(smooth = false) {
  const viewport = tree.viewport; if (!viewport) return;
  viewport.classList.toggle("tree-smooth-view", smooth);
  viewport.style.transform = `translate(${tree.view.x.toFixed(1)}px,${tree.view.y.toFixed(1)}px) scale(${tree.view.k.toFixed(4)})`;
  viewport.setAttribute("transform", `translate(${tree.view.x.toFixed(1)} ${tree.view.y.toFixed(1)}) scale(${tree.view.k.toFixed(4)})`);
  const zoom = $("memory-tree-zoom"); if (zoom) zoom.textContent = Math.round(tree.view.k * 100) + " %";
}
function zoomTree(factor, at = null) {
  const {w, h} = treeSize(), point = at || {x: w / 2, y: h / 2};
  const k = Math.min(4, Math.max(0.12, tree.view.k * factor)), ratio = k / tree.view.k;
  tree.view = {x: point.x - (point.x - tree.view.x) * ratio, y: point.y - (point.y - tree.view.y) * ratio, k};
  applyTreeView(!at);
}
function fitTree(keys = null, smooth = true) {
  // Frames the given circles (or everything shown), so what you just opened is in view.
  const points = [];
  for (const [key, point] of tree.points) {
    if (keys && !keys.includes(key)) continue;
    points.push(point);
    if (key.startsWith("n:")) {
      // A memory's title runs outwards from its dot: keep the whole title in view.
      const length = Math.hypot(point.x, point.y) || 1;
      points.push({x: point.x + point.x / length * 300, y: point.y + point.y / length * 300});
    }
  }
  if (!points.length) return;
  const pad = 80, xs = points.map(point => point.x), ys = points.map(point => point.y);
  const left = Math.min(...xs) - pad, right = Math.max(...xs) + pad, top = Math.min(...ys) - pad, bottom = Math.max(...ys) + pad;
  const {w, h} = treeSize(), k = Math.min(1.6, Math.max(0.12, Math.min(w / (right - left), h / (bottom - top))));
  tree.view = {k, x: w / 2 - (left + right) / 2 * k, y: h / 2 - (top + bottom) / 2 * k};
  applyTreeView(smooth);
}
function treeCurve(from, to) {
  // Leaves the parent along its own direction from the centre and reaches the child along its own: an organic branch.
  const direction = (node, other) => {
    const length = Math.hypot(node.x, node.y);
    if (length > 1) return [node.x / length, node.y / length];
    const away = Math.hypot(other.x, other.y) || 1;
    return [other.x / away, other.y / away];
  };
  const reach = Math.hypot(to.x - from.x, to.y - from.y) * 0.42;
  const [ax, ay] = direction(from, to), [bx, by] = direction(to, from);
  return `M${from.x.toFixed(1)},${from.y.toFixed(1)} C${(from.x + ax * reach).toFixed(1)},${(from.y + ay * reach).toFixed(1)} ${(to.x - bx * reach).toFixed(1)},${(to.y - by * reach).toFixed(1)} ${to.x.toFixed(1)},${to.y.toFixed(1)}`;
}
function treeNodeElement(node) {
  const group = svgEl("g", {tabindex: 0, role: "button"});
  group.dataset.key = node.key;
  const parts = {};
  if (node.kind === "root") {
    group.append(svgEl("circle", {r: 62}), parts.name = svgEl("text", {y: -9, "text-anchor": "middle", "dominant-baseline": "middle", class: "tree-centre-name"}, "DOBBY"),
      parts.count = svgEl("text", {y: 18, "text-anchor": "middle", "dominant-baseline": "middle", class: "tree-branch-count"}));
  } else if (node.kind === "branch") {
    group.append(svgEl("circle", {r: 54}), parts.name = svgEl("text", {y: -10, "text-anchor": "middle", "dominant-baseline": "middle", class: "tree-branch-name"}),
      parts.count = svgEl("text", {y: 16, "text-anchor": "middle", "dominant-baseline": "middle", class: "tree-branch-count"}));
  } else if (node.kind === "group") {
    group.append(svgEl("circle", {r: 22}), parts.count = svgEl("text", {"text-anchor": "middle", "dominant-baseline": "middle", class: "tree-group-count"}),
      parts.name = svgEl("text", {y: -36, "text-anchor": "middle", "dominant-baseline": "middle", class: "tree-group-label"}));
  } else {
    group.append(parts.title = svgEl("title"), svgEl("circle", {r: 8, class: "tree-dot"}), parts.name = svgEl("text", {x: 16, "dominant-baseline": "middle", class: "tree-leaf-label"}));
  }
  group.parts = parts;
  group.addEventListener("pointerdown", event => startTreeGesture(event, node.key));
  group.addEventListener("keydown", event => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); treeActivate(node.key); } });
  return group;
}
function renderMemoryTree(focusKeys = null) {
  const svg = $("memory-tree"); if (!svg) return;
  if (!tree.viewport || tree.viewport.parentElement !== svg) {
    const defs = svgEl("defs"), glow = svgEl("radialGradient", {id: "memory-tree-glow"});
    glow.append(svgEl("stop", {offset: "0%", class: "tree-glow-in"}), svgEl("stop", {offset: "100%", class: "tree-glow-out"}));
    defs.append(glow);
    const viewport = tree.viewport = svgEl("g", {id: "memory-tree-viewport"});
    tree.wiresLayer = svgEl("g", {id: "memory-tree-wires"}); tree.nodesLayer = svgEl("g", {id: "memory-tree-nodes"});
    viewport.append(svgEl("circle", {r: 300, fill: "url(#memory-tree-glow)", class: "tree-glow"}), tree.wiresLayer, tree.nodesLayer);
    svg.replaceChildren(defs, viewport);
    tree.elements.clear(); tree.wires.clear();
  }
  const visible = memoryTreeLayout(), seen = new Set(), wiresSeen = new Set(), grow = [];
  const nodesLayer = tree.nodesLayer, wiresLayer = tree.wiresLayer;
  tree.points = new Map(visible.map(node => [node.key, {x: node.x, y: node.y}]));
  tree.layout = new Map(visible.map(node => [node.key, node]));
  for (const node of visible) {
    seen.add(node.key);
    let item = tree.elements.get(node.key);
    if (!item) {
      item = treeNodeElement(node); tree.elements.set(node.key, item); nodesLayer.append(item);
      const from = node.parent && tree.points.get(node.parent.key);
      if (from) { item.style.transform = `translate(${from.x.toFixed(1)}px,${from.y.toFixed(1)}px) scale(.2)`; grow.push(item); }
    }
    const open = treeIsOpen(node) && node.children.length;
    item.setAttribute("class", ["tree-" + (node.kind === "root" ? "centre" : node.kind), node.tone, node.hit ? "tree-hit" : "", node.dim ? "tree-dim" : "", open ? "tree-open" : "",
      node.kind === "leaf" && !node.note.approved ? "tree-draft" : ""].filter(Boolean).join(" "));
    item.setAttribute("aria-label", node.kind === "leaf" ? "Abrir memoria: " + node.name : node.kind === "root" ? "Cerrar todas las ramas" : (open ? "Cerrar " : "Abrir ") + node.name + " · " + node.count);
    item.dataset.target = `translate(${node.x.toFixed(1)}px,${node.y.toFixed(1)}px)`;
    if (!grow.includes(item)) item.style.transform = item.dataset.target;
    item.setAttribute("transform", `translate(${node.x.toFixed(1)} ${node.y.toFixed(1)})`);
    const parts = item.parts;
    if (node.kind === "root") parts.count.textContent = node.count + " memorias";
    else if (node.kind === "branch") {
      // A long name («Vida personal») goes on two lines so it stays inside its circle.
      const [first, ...rest] = node.name.length > 10 && node.name.includes(" ") ? node.name.split(" ") : [node.name];
      parts.name.textContent = first; parts.name.setAttribute("y", rest.length ? -22 : -10);
      if (rest.length) {
        if (!parts.extra) { parts.extra = svgEl("text", {y: -1, "text-anchor": "middle", "dominant-baseline": "middle", class: "tree-branch-name"}); item.append(parts.extra); }
        parts.extra.textContent = rest.join(" ");
      }
      parts.count.setAttribute("y", rest.length ? 24 : 16);
      parts.count.textContent = node.count + (open ? " · −" : " · +");
    }
    else if (node.kind === "group") { parts.name.textContent = shortLabel(node.name, 22); parts.count.textContent = String(node.count); }
    else {
      // A leaf's title points outwards from the centre, and is never upside down.
      const angle = Math.atan2(node.y, node.x) * 180 / Math.PI, flip = Math.abs(angle) > 90;
      parts.name.textContent = shortLabel(node.name, 34);
      parts.name.setAttribute("x", flip ? -16 : 16);
      parts.name.setAttribute("text-anchor", flip ? "end" : "start");
      parts.name.setAttribute("transform", `rotate(${(flip ? angle + 180 : angle).toFixed(1)})`);
      parts.title.textContent = node.note.title + "\n" + shortLabel(node.note.body, 240) + (node.note.approved ? "" : "\n(Borrador por revisar)");
    }
    if (node.parent) {
      const key = node.parent.key + ">" + node.key;
      wiresSeen.add(key);
      let wire = tree.wires.get(key);
      const d = treeCurve(tree.points.get(node.parent.key), tree.points.get(node.key));
      if (!wire) {
        wire = svgEl("path", {}); tree.wires.set(key, wire); wiresLayer.append(wire);
        const from = tree.points.get(node.parent.key);
        wire.style.d = `path("M${from.x.toFixed(1)},${from.y.toFixed(1)} L${from.x.toFixed(1)},${from.y.toFixed(1)}")`;
        wire.dataset.grow = "1";
      }
      wire.setAttribute("class", `tree-wire tree-wire-${node.kind} ${node.tone}${node.dim ? " tree-dim" : ""}`);
      wire.setAttribute("d", d);
      wire.dataset.target = `path("${d}")`;
      if (!wire.dataset.grow) wire.style.d = wire.dataset.target;
    }
  }
  for (const [key, item] of tree.elements) if (!seen.has(key)) { item.remove?.(); tree.elements.delete(key); }
  for (const [key, wire] of tree.wires) if (!wiresSeen.has(key)) { wire.remove?.(); tree.wires.delete(key); }
  // New circles and branches grow out of their parent on the next frame.
  const later = globalThis.requestAnimationFrame || (callback => callback());
  later(() => later(() => {
    for (const item of grow) item.style.transform = item.dataset.target;
    for (const wire of tree.wires.values()) if (wire.dataset.grow) { delete wire.dataset.grow; wire.style.d = wire.dataset.target; }
  }));
  $("memory-tree-count").textContent = notes.length + (notes.length === 1 ? " memoria" : " memorias") + " · " + notes.filter(note => !note.approved).length + " borradores";
  const filters = $("memory-tree-filters"); filters.replaceChildren();
  for (const [key, name] of Object.entries(memoryCategories)) {
    const button = el("button", name + " · " + notes.filter(note => (note.category || "otros") === key).length, "tree-" + key);
    button.type = "button"; button.setAttribute("aria-pressed", String(tree.open.has("c:" + key)));
    button.onclick = () => treeActivate("c:" + key);
    filters.append(button);
  }
  applyTreeView(false);
  if (focusKeys) fitTree(focusKeys);
}
function treeActivate(key) {
  // A memory opens its note; a branch or a group opens (and the view goes to it) or closes; the centre closes everything.
  if (key.startsWith("n:")) { const note = notes.find(item => "n:" + item.id === key); if (note) openNote(note); return; }
  if (key === "root") { tree.open.clear(); renderMemoryTree(); fitTree(); return; }
  if (tree.open.has(key)) {
    tree.open.delete(key);
    for (const other of [...tree.open]) if (other.startsWith("g:" + key.slice(2) + ":")) tree.open.delete(other);
    renderMemoryTree(); return;
  }
  tree.open.add(key);
  renderMemoryTree();
  const node = tree.layout.get(key), family = [key, ...(node?.shown || []).map(child => child.key)];
  fitTree(family.length > 1 ? family : null);
}
function treePoint(event) {
  const box = $("memory-tree").getBoundingClientRect?.() || {left: 0, top: 0};
  return {x: event.clientX - box.left, y: event.clientY - box.top};
}
function startTreeGesture(event, key = null) {
  if (event.button !== undefined && event.button !== 0) return;
  event.stopPropagation?.();
  const origin = treePoint(event), moves = treeMoves();
  tree.gesture = {key, origin, moved: false, view: {...tree.view}, start: key ? [...(moves[key] || [0, 0])] : null, pointer: event.pointerId};
  $("memory-tree").setPointerCapture?.(event.pointerId);
}
function moveTreeGesture(event) {
  const gesture = tree.gesture; if (!gesture) return;
  const point = treePoint(event), dx = point.x - gesture.origin.x, dy = point.y - gesture.origin.y;
  if (!gesture.moved && Math.hypot(dx, dy) < 5) return;
  if (!gesture.moved) { gesture.moved = true; $("memory-tree").classList.add("tree-dragging"); }
  if (gesture.key && gesture.key !== "root") {
    // Dragging a circle moves it with everything that hangs from it.
    treeMoves()[gesture.key] = [gesture.start[0] + dx / tree.view.k, gesture.start[1] + dy / tree.view.k];
    renderMemoryTree();
  } else {
    tree.view = {...gesture.view, x: gesture.view.x + dx, y: gesture.view.y + dy};
    applyTreeView(false);
  }
}
function endTreeGesture() {
  const gesture = tree.gesture; tree.gesture = null;
  $("memory-tree")?.classList.remove("tree-dragging");
  if (!gesture) return;
  if (gesture.moved && gesture.key && gesture.key !== "root") saveTreeMoves();
  else if (!gesture.moved && gesture.key) treeActivate(gesture.key);
}
function openMemoryTree() {
  // It always starts close up, with only the main branches: you open each side as you go.
  tree.open.clear(); tree.query = ""; $("memory-tree-search").value = ""; $("memory-tree-open-all").textContent = "Abrir todo";
  if (!$("memory-tree-dialog").open) $("memory-tree-dialog").showModal();
  renderMemoryTree();
  fitTree(null, false);
}
function setMemoryView(view) {
  $("memory-view-list").setAttribute("aria-pressed", String(view === "list"));
  $("memory-view-tree").setAttribute("aria-pressed", String(view === "tree"));
  if (view === "tree") openMemoryTree();
  else if ($("memory-tree-dialog").open) $("memory-tree-dialog").close();
}
function openNote(note = null) {
  editing = note; $("note-heading").textContent = note ? "Editar nota" : "Nueva nota";
  $("note-title").value = note?.title || ""; $("note-body").value = note?.body || "";
  $("note-global").checked = !!note && note.project_id === null; $("note-approved").checked = !!note?.approved;
  $("note-always").checked=!!note?.always_use;$("note-category").value=note?.category || "otros";
  $("note-subgroup").value=note?.subgroup || "";updateSubgroupChoices("note");renderProjectRelevance("note",note?.project_relevance || {});
  $("note-dialog").showModal();
}
async function refreshMemoryReview(force=false) {
  const project=projectId,revision=++memoryReviewRevision;
  $("memory-review-now").disabled=true;
  try {
    const result=await api("/api/memory/review",{project_id:project,force});
    if(project!==projectId || revision!==memoryReviewRevision)return;
    $("memory-review-frequency").value=result.frequency || "monthly";
    $("memory-review-next").textContent=result.due_at ? "Revisión pendiente desde "+localTime(result.due_at)+(result.paused ? ". Revisa las propuestas para continuar." : ".") : result.next_run ? "Próxima revisión: "+localTime(result.next_run)+"." : "Revisión automática desactivada.";
    const items=Array.isArray(result.items) ? result.items : [];
    $("memory-review-status").textContent=(items.length ? items.length+(items.length===1 ? " posible memoria por revisar." : " posibles memorias por revisar.") : "Sin propuestas pendientes.")+" Revisión local · sin consultas IA."+(result.more ? " Quedan mensajes: revisa estas propuestas y pulsa Revisar novedades." : "");
    const list=$("memory-review-list");list.replaceChildren();
    if(items.length)list.append(el("h3","Por revisar"));
    for(const item of items) {
      const card=el("details",undefined,"memory-proposal");card.append(el("summary",item.body.length>90 ? item.body.slice(0,87)+"…" : item.body));
      card.append(el("p",item.body),el("p","Tu mensaje · "+localTime(item.source_date)+" · chat "+item.conversation_id.slice(0,8),"fine"));
      const actions=el("div",undefined,"actions"),review=el("button","Revisar y guardar"),dismiss=el("button","Descartar");
      review.onclick=guard(async()=>{
        if(project!==projectId)return;
        const saved=await reviewMemory({title:item.body.split("\n")[0].slice(0,150),body:item.body,category:item.category,subgroup:item.subgroup,candidate_id:item.id,local_only:true},{project_id:project});
        if(saved){await refreshNotes();await refreshMemoryReview(false);toast("Memoria guardada tras tu revisión.");}
      });
      dismiss.onclick=guard(async()=>{dismiss.disabled=true;try{await api("/api/memory/review/dismiss",{project_id:project,id:item.id});await refreshMemoryReview(false);}finally{dismiss.disabled=false;}});
      actions.append(review,dismiss);card.append(actions);list.append(card);
    }
  } finally {if(revision===memoryReviewRevision)$("memory-review-now").disabled=false;}
}
function possibleMemoryIntent(text) {
  const plain = String(text || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "");
  return /\b(?:recuerda|recuerdame|recuerdes|recordar|acuerdate|memoria|memorias|memoriza|memorizar|remember|memory|save|store|guarda|guardalo|anota|anotalo)\b|\bno\s+olvides\b/i.test(plain);
}
function memoryCommandKey() { return JSON.stringify({project_id:projectId,task:$("task").value}); }
function memorySource() { return {...currentSpec(),model:$("model").value,effort:$("effort").value}; }
function finishMemoryDecision(result = null) {
  if (memorySaving) return;
  const resolve = memoryDecision;
  if (!resolve) return;
  memoryDecision = null; $("memory-intent-dialog").close(); resolve(result);
}
function reviewMemory(suggestion, source) {
  memoryContext = {suggestion,source,unconfirmed:false};
  $("memory-intent-title").value = suggestion.title || "Nueva memoria";
  $("memory-intent-body").value = suggestion.body || "";
  $("memory-intent-scope").value = "project";$("memory-intent-category").value=suggestion.category || "otros";
  $("memory-intent-subgroup").value=suggestion.subgroup || "";updateSubgroupChoices("memory-intent");renderProjectRelevance("memory-intent",suggestion.project_relevance || {});
  const project = state?.projects?.find(item => item.id === source.project_id);
  $("memory-intent-project").textContent = "Proyecto actual: " + (project?.name || "Proyecto " + source.project_id) + ".";
  $("memory-intent-status").textContent = suggestion.local_only === false ? "Después de guardar, el mensaje también continuará hacia el modelo. No guardar cancela este intento." : "";
  for (const id of ["memory-intent-title","memory-intent-body","memory-intent-scope","memory-intent-category","memory-intent-subgroup","memory-intent-save","memory-intent-cancel"]) $(id).disabled = false;
  return new Promise(resolve => {
    memoryDecision = resolve; $("memory-intent-dialog").showModal(); $("memory-intent-cancel").focus({preventScroll:true});
  });
}
async function saveReviewedMemory() {
  if (!memoryDecision || memorySaving || !memoryContext) return;
  const title = $("memory-intent-title").value.trim(), body = $("memory-intent-body").value.trim();
  const scope = $("memory-intent-scope").value;
  if (!title || !body || title.length > 160 || body.length > 16000 || !["project","global"].includes(scope)) {
    $("memory-intent-status").textContent = "Escribe un título y el dato que quieres guardar. Máximo 160 caracteres de título y 16.000 de contenido.";
    (!title ? $("memory-intent-title") : $("memory-intent-body")).focus(); return;
  }
  const payload = {project_id:memoryContext.source.project_id,scope,title,body,category:$("memory-intent-category").value,subgroup:$("memory-intent-subgroup").value,project_relevance:readProjectRelevance("memory-intent")};
  if(memoryContext.suggestion.candidate_id)payload.candidate_id=memoryContext.suggestion.candidate_id;
  const fingerprint = JSON.stringify(payload);
  const id = memoryPending?.fingerprint === fingerprint ? memoryPending.id : crypto.randomUUID();
  memoryPending = {id,fingerprint}; memorySaving = true;
  for (const field of ["memory-intent-title","memory-intent-body","memory-intent-scope","memory-intent-category","memory-intent-subgroup","memory-intent-save","memory-intent-cancel"]) $(field).disabled = true;
  disableProjectRelevance("memory-intent",true);
  $("memory-intent-status").textContent = "Guardando memoria…";
  try {
    const result = await api("/api/memory/save", {...payload,id});
    if (typeof result.id !== "number" || result.approved !== true) throw new Error("La app no confirmó el guardado. Reintenta este mismo contenido para comprobarlo sin duplicarlo.");
    memoryPending = null; memorySaving = false; finishMemoryDecision({...result,title});
  } catch (error) {
    if (error.status && error.status < 500 && error.status !== 409) memoryPending = null;
    memoryContext.unconfirmed = memoryPending?.id === id;
    $("memory-intent-status").textContent = error instanceof TypeError
      ? "No se pudo confirmar el guardado. Reintenta el mismo contenido: ese intento no se duplicará." : error.message;
  } finally {
    memorySaving = false;disableProjectRelevance("memory-intent",false);
    for (const field of ["memory-intent-title","memory-intent-body","memory-intent-scope","memory-intent-category","memory-intent-subgroup","memory-intent-save","memory-intent-cancel"]) $(field).disabled = false;
  }
}
async function handleMemoryIntent() {
  const source = memorySource(), key = memoryCommandKey();
  if (!possibleMemoryIntent(source.task) || memoryHandled?.key === key) return false;
  const fingerprint = JSON.stringify(source);
  setBusy(true); $("send-label").textContent = "Memoria…";
  try {
    status("Revisando la petición de memoria…", "loading");
    const suggestion = await api("/api/memory/suggest", {project_id:source.project_id,task:source.task,details:source.details});
    if (JSON.stringify(memorySource()) !== fingerprint) { status("El borrador cambió. Pulsa Enviar para revisar la versión actual."); return true; }
    if (!suggestion.suggested) return false;
    const result = await reviewMemory(suggestion, source);
    if (!result) {
      status(memoryContext?.unconfirmed ? "El último guardado quedó sin confirmar. Revisa Memoria o reintenta el mismo contenido." : "No se guardó la memoria. Conservas tu borrador.");
      return true;
    }
    const notice = "Memoria " + (result.scope === "global" ? "general" : "del proyecto") + " guardada: " + result.title + ".";
    try { await refreshNotes(); } catch { toast("La memoria se guardó; no se pudo actualizar la lista de notas."); }
    const unchanged = JSON.stringify(memorySource()) === fingerprint;
    if (suggestion.local_only !== false) {
      if (unchanged && $("task").value === source.task) $("task").value = "";
      invalidate();
      status(notice + (source.details.trim() || source.attachment_ids?.length ? " El material y los adjuntos siguen en el borrador." : ""));
      const show = el("button", "Ver memoria", "text-button"); show.type = "button";
      show.onclick = () => tab("memory");
      $("chat-status").append(el("span", " "),show);
      return true;
    }
    memoryHandled = {key,notice}; toast(notice);
    if (!unchanged) { status(notice + " El borrador cambió; pulsa Enviar para continuar."); return true; }
    return false;
  } catch (error) {
    status("No se pudo revisar la petición de memoria. " + error.message + " Conservas tu borrador.", "error"); return true;
  } finally { setBusy(false); resizeTask(); $("task").focus({preventScroll:true}); }
}
async function refreshNotes() {
  const project = projectId, version = viewVersion;
  const result = await api("/api/notes?project_id=" + project);
  if (project !== projectId || version !== viewVersion) return;
  notes = result.items;
  selected = new Set([...selected].filter(id => notes.some(n => n.id === id && n.approved)));
  invalidate(); renderNotes(); renderMemory();
}
function currentSpec() {
  const result = {project_id:projectId, task:$("task").value || (attachments.length ? "Revisa los archivos adjuntos." : references.length ? "Revisa la referencia de otro chat." : ""), details:$("details").value,
    mode:$("mode").value, provider:$("provider").value, note_ids:$("memory-mode").value==="off" ? [] : [...selected].sort((a,b)=>a-b),memory_mode:$("memory-mode").value || "auto"};
  if (attachments.length) result.attachment_ids = attachments.map(item => item.id);
  // Only what was chosen travels (ids and paragraph numbers); the server reads the text from the chat itself.
  if (references.length) result.references = references.map(referencePayload);
  return result;
}
let sendOverride = null, retryDecision = null;
function elfMode() { return $("persona")?.value === "elfo"; }
// 0.1.75: your own modes (Ajustes → Modos) in «Modo de DOBBY», between Normal and free mode. They talk like Normal,
// with your rules; each project can start in one (its page, «Al entrar empieza en»), and its projects inside follow it.
var lastPersona = "normal";
function customModes() { return state?.custom_modes || []; }
// 0.1.104: your modes (📚 Estudio, Aprender, Harto…) go in their own selector, beside Normal / free mode, so they can go
// together: free mode + Aprender works on your files and explains with hints.
function customModeId() { const match = /^mode:([0-9]+)$/.exec($("study-mode")?.value || ""); return match ? Number(match[1]) : null; }
// 0.1.82: groups of modes, like Grok. «📚 Estudio» holds Aprender and Harto: the bar shows the group, and its modes as
// small buttons beside it («dots») to switch with one click. The message still carries the mode, never the group.
function modeGroups() { return state?.mode_groups || []; }
function groupOf(modeId) { return modeGroups().find(group => (group.modes || []).includes(modeId)) || null; }
function groupChoices() { try { return JSON.parse(globalThis.localStorage?.getItem("dobby.modos.grupo") || "{}") || {}; } catch { return {}; } }
function rememberGroupChoice(groupId, modeId) {
  try { globalThis.localStorage?.setItem("dobby.modos.grupo", JSON.stringify({...groupChoices(), [groupId]:modeId})); } catch {}
}
function modeLabel(value) {
  const mode = customModes().find(item => "mode:" + item.id === value), group = mode ? groupOf(mode.id) : null;
  return mode ? (mode.icon ? mode.icon + " " : "") + (group ? group.name + " · " : "") + mode.name : "Normal";
}
var lastStudy = "";
function renderPersonaOptions(wanted = null) {
  // «Modo de DOBBY» is Normal or free mode; «Tu modo» is none or one of yours (a group shows as one line with dots).
  const select = $("persona"), study = $("study-mode"); if (!select || !study) return;
  const option = (value, label) => { const item = el("option", label); item.value = value; return item; };
  const askedMode = /^mode:[0-9]+$/.test(wanted || "") ? wanted : wanted === "" ? "" : study.value || lastStudy;
  const persona = wanted === "elfo" || wanted === "normal" ? wanted : select.value || lastPersona || "normal";
  select.replaceChildren(option("normal", "Normal"), option("elfo", "{{free_mode}}"));
  select.value = persona === "elfo" ? "elfo" : "normal"; lastPersona = select.value;
  const alive = new Set(customModes().map(mode => mode.id)), asked = Number(/^mode:([0-9]+)$/.exec(askedMode || "")?.[1]) || null, items = [option("", "Sin modo")];
  for (const group of modeGroups()) {
    const members = (group.modes || []).filter(id => alive.has(id));
    if (!members.length) continue;
    // One line per group: the mode asked for, else the one chosen last in that group, else its first.
    const chosen = members.includes(asked) ? asked : members.includes(groupChoices()[group.id]) ? groupChoices()[group.id] : members[0];
    const item = option("mode:" + chosen, ((group.icon || "") + " " + group.name).trim()); item.dataset.group = String(group.id);
    items.push(item);
  }
  for (const mode of customModes()) if (!groupOf(mode.id)) items.push(option("mode:" + mode.id, modeLabel("mode:" + mode.id)));
  items.push(option("__modes__", "＋ Tus modos…"));
  study.replaceChildren(...items);
  study.value = items.some(item => item.value === askedMode) && askedMode !== "__modes__" ? askedMode : "";
  lastStudy = study.value;
  study.classList.toggle("active", Boolean(study.value));
  if (customModeId() && groupOf(customModeId())) rememberGroupChoice(groupOf(customModeId()).id, customModeId());
  renderModeDots();
}
function renderModeDots() {
  // The modes of the chosen group, as small buttons beside «Modo de DOBBY» (only when the group has two or more).
  const box = $("persona-dots"); if (!box) return;
  const current = customModeId(), group = current ? groupOf(current) : null;
  const members = group ? group.modes.map(id => customModes().find(mode => mode.id === id)).filter(Boolean) : [];
  box.hidden = members.length < 2;
  box.setAttribute("aria-label", group ? "Modos de " + group.name : "Modos del grupo");
  box.replaceChildren(...(members.length < 2 ? [] : members.map(mode => {
    const dot = el("button", (mode.icon ? mode.icon + " " : "") + mode.name, "mode-dot" + (mode.id === current ? " active" : ""));
    dot.type = "button"; dot.setAttribute("aria-pressed", String(mode.id === current)); dot.title = (mode.rules || "").split("\n")[0];
    dot.onclick = () => {
      if (busy || mode.id === customModeId()) return;
      renderPersonaOptions("mode:" + mode.id); invalidate(); updateSendState();
    };
    return dot;
  })));
}
function applyStartMode() {
  // Entering a project: the mode it starts with (its own or the one of the project above), else none. Normal / free mode stay as they are.
  if (!$("study-mode")) return;
  const start = (state?.projects || []).find(item => item.id === projectId)?.start_mode || "";
  renderPersonaOptions(start && customModes().some(mode => "mode:" + mode.id === start) ? start : "");
}
function validElfGrant() {return elfGrant?.project===projectId && elfGrant?.conversation===conversationId;}
function resetElfMode() {
  elfGrant=null;elfActivationTarget=null;
  ++selfCardRequest;if($("self-card")){$("self-card").hidden=true;$("self-card").open=false;$("self-card-text").textContent="";}
  if($("persona")?.value==="elfo"){$("persona").value="normal";lastPersona="normal";}  // 0.1.75: your own mode stays.
  if($("elf-activation")?.open)$("elf-activation").close();
}
function requestElfActivation() {
  if(!elfMode() || busy || elfActivating)return;
  if(validElfGrant())return;
  conversationId ||= crypto.randomUUID();
  elfActivationTarget={project:projectId,conversation:conversationId,version:viewVersion};
  $("elf-activation-error").textContent="";$("elf-activation").showModal();
}
async function confirmElfActivation() {
  if(elfActivating || !$("elf-activation").open || !elfActivationTarget)return;
  const target=elfActivationTarget;
  elfActivating=true;$("elf-activation-confirm").disabled=true;$("elf-activation-cancel").disabled=true;
  try {
    const result=await api("/api/elf/activate",{project_id:target.project,conversation_id:target.conversation,policy:"local-v1"});
    if(target!==elfActivationTarget || target.project!==projectId || target.conversation!==conversationId || target.version!==viewVersion || !elfMode())return;
    if(typeof result.proof!=="string" || result.policy!=="local-v1")throw new Error("No se pudo activar el acceso local.");
    elfGrant={...target,proof:result.proof};$("elf-activation").close();const retry=pendingChat;invalidate();pendingChat=retry;await refreshSelfCard();
  } catch(error) {$("elf-activation-error").textContent=error.message;}
  finally {elfActivating=false;$("elf-activation-confirm").disabled=false;$("elf-activation-cancel").disabled=false;updateSendState();}
}
// Quota cap for one message (0.1.37): 0 = no cap and no subagents.

function budgetValue() { const value = Number($("budget")?.value || 0); return Number.isInteger(value) && value > 0 && value <= 30 ? value : 0; }

function showBudget() { if ($("budget-value")) $("budget-value").textContent = budgetValue() ? budgetValue() + " %" : "Sin tope"; }

function draftForSend() {
  // A retry accepted in the dialog changes the destination of that one message only.
  // «free mode» is only named when it is on, so ordinary messages stay exactly as before.
  return {...currentSpec(), conversation_id:conversationId || null, model:$("model").value, effort:$("effort").value,
    ...(elfMode() ? {persona:"elfo",...(validElfGrant() ? {elf_access:elfGrant.proof} : {})} : {}), ...(customModeId() ? {custom_mode:customModeId()} : {}),
    ...(budgetValue() ? {budget_percent:budgetValue()} : {}), ...(sendOverride || {})};
}
function chatDraftKey(base) {return JSON.stringify({...base,...(base.elf_access ? {elf_access:"local-v1"} : {})});}
let selfCardRequest = 0;
async function refreshSelfCard() {
  // Shows the exact card DOBBY receives about itself. Reading it sends nothing to any AI.
  const box = $("self-card");
  if (!box) return;
  box.hidden = !elfMode();
  if (!elfMode() || !box.open) return;
  const request = ++selfCardRequest, project = projectId;
  $("self-card-text").textContent = "Leyendo la ficha…";
  try {
    const result = await api("/api/self?project_id=" + encodeURIComponent(project));
    if (request === selfCardRequest) $("self-card-text").textContent = typeof result.card === "string" ? result.card : "La ficha no está disponible.";
  } catch (error) {
    if (request === selfCardRequest) $("self-card-text").textContent = "No se pudo leer la ficha. " + error.message;
  }
}
function finishRetryDecision(accepted) {
  const resolve = retryDecision;
  if (!resolve) return;
  retryDecision = null;
  if ($("retry-dialog").open) $("retry-dialog").close();
  resolve(accepted);
}
function askRetry(retry, message) {
  // Gemini chosen by hand is never replaced on its own: DOBBY asks first and names the AI it would use.
  const target = retry.provider + (retry.model_name ? " (" + retry.model_name + ")" : "");
  const left = reportedNumber(retry.remaining_percent);
  $("retry-title").textContent = (retry.from || "Gemini") + " no respondió";
  $("retry-summary").textContent = message;
  $("retry-question").textContent = "¿Lo intento con " + target + "?" + (left === null ? "" : " Le queda " + percentText(left) + " % de su plan.");
  $("retry-confirm").textContent = "Intentar con " + retry.provider;
  return new Promise(resolve => {
    retryDecision = resolve;
    $("retry-dialog").showModal(); $("retry-cancel").focus({preventScroll:true});
  });
}
async function offerRetry(retry, message, task) {
  // Only when the failed text is still the draft, so a new message is never sent by mistake.
  if ($("task").value !== task || !retry?.provider) return;
  if (!await askRetry(retry, message)) { status("No se reintentó. Conservas tu borrador."); return; }
  sendOverride = {provider:retry.provider, model:"Automático", effort:"Automático"};
  try { await sendMessage(); } finally { sendOverride = null; }
}
function cleanupKey(base) { return JSON.stringify({base, cleanup:$("message-cleanup")?.value || "review"}); }
function shouldReviewMessage(task) {
  return $("message-cleanup")?.value !== "off" && (task.length >= 240 || /^\s*(?:bueno|a ver|o sea|pues|mira)\s*[,;:]/i.test(task));
}
function finishCleanupDecision(choice = null) {
  const resolve = cleanupDecision;
  if (!resolve) return;
  cleanupDecision = null;
  const result = choice === "clean" ? {task:cleanupSource.cleaned, original_task:cleanupSource.original} : choice === "original" ? {} : null;
  $("cleanup-dialog").close(); cleanupSource = null; resolve(result);
}
async function reviewMessage(base, key) {
  if (cleanupReviewed?.key === key) return cleanupReviewed.choice;
  if (!shouldReviewMessage(base.task)) return {};
  status("Revisando el mensaje localmente…", "loading"); $("send-label").textContent = "Revisando…";
  const result = await api("/api/message/clean", {task:base.task});
  if (cleanupKey(draftForSend()) !== key) return null;
  if (typeof result.cleaned !== "string" || result.original !== base.task || !result.cleaned.trim() || result.cleaned.length > 100000) {
    throw new Error("No se pudo revisar el mensaje. Conservas el original; puedes desactivar la limpieza para enviarlo.");
  }
  if (!result.changed || result.cleaned === base.task) { cleanupReviewed = {key, choice:{}}; return {}; }
  cleanupSource = result;
  $("cleanup-original").value = base.task; $("cleanup-proposed").value = result.cleaned;
  $("cleanup-reasons").textContent = (result.reasons || []).join(" · ");
  const before = [...base.task].length, after = [...result.cleaned].length;
  $("cleanup-stats").textContent = numberText(before) + " → " + numberText(after) + " caracteres · " + numberText(Math.max(0,before - after)) + " menos";
  const choice = await new Promise(resolve => {
    cleanupDecision = resolve; $("cleanup-dialog").showModal(); $("cleanup-dialog").scrollTop = 0;
    $("cleanup-cancel").focus({preventScroll:true});
  });
  if (choice && cleanupKey(draftForSend()) === key) cleanupReviewed = {key, choice};
  return choice;
}
function fileSizeText(size) {
  return size < 1024 ? size + " B" : size < 1024 * 1024 ? Math.ceil(size / 1024) + " KB" : (size / (1024 * 1024)).toLocaleString("es-MX",{maximumFractionDigits:1}) + " MB";
}
function attachmentImageUrl(item) {
  const url = item.content_url;
  return item.kind === "image" && typeof url === "string" && url.startsWith("/api/attachments/") ? url : null;
}
// The small icon on each attached file: its type at a glance, drawn with CSS only.
const fileFamilies = {pdf:["PDF","pdf","Documento PDF"], doc:["DOC","doc","Documento de Word"], docx:["DOC","doc","Documento de Word"],
  txt:["TXT","text","Texto"], md:["MD","text","Texto"], csv:["CSV","sheet","Tabla"], tsv:["TSV","sheet","Tabla"], xlsx:["XLS","sheet","Hoja de cálculo"],
  json:["JSON","code","Código"], py:["PY","code","Código"], js:["JS","code","Código"], cjs:["JS","code","Código"], ts:["TS","code","Código"],
  html:["HTML","code","Código"], css:["CSS","code","Código"], ipynb:["NB","code","Cuaderno"], sql:["SQL","code","Código"], ps1:["PS","code","Código"],
  cmd:["CMD","code","Código"], yaml:["YAML","code","Código"], yml:["YAML","code","Código"], xml:["XML","code","Código"], log:["LOG","text","Registro"]};
function fileFamily(item) {
  const extension = (String(item?.name || "").match(/\.([a-z0-9]{1,6})$/i)?.[1] || "").toLowerCase();
  if (fileFamilies[extension]) return fileFamilies[extension];
  if (item?.mime_type === "application/pdf") return fileFamilies.pdf;
  if (item?.kind === "image") return [extension ? extension.toUpperCase().slice(0,4) : "IMG", "image", "Imagen"];
  return [extension ? extension.toUpperCase().slice(0,4) : "ARCH", "other", "Archivo"];
}
function fileIcon(item) {
  const [label, family] = fileFamily(item);
  const icon = el("span", undefined, "file-icon file-" + family);
  icon.setAttribute("aria-hidden", "true");
  icon.append(el("span", label, "file-icon-label"));
  return icon;
}
function attachmentChip(item, removable = false) {
  const chip = el("div", undefined, removable ? "attachment-chip" : "message-attachment");
  if (removable) chip.setAttribute("role", "listitem");
  const url = attachmentImageUrl(item);
  if (url) {
    const image = el("img", undefined, "attachment-thumb"); image.src = url; image.alt = item.name; chip.append(image);
  } else chip.append(fileIcon(item));
  const label = el("span", item.name, "attachment-name"); label.title = item.name;
  label.append(el("small", fileFamily(item)[2] + (item.size ? " · " + fileSizeText(item.size) : ""))); chip.append(label);
  if (removable) {
    const remove = el("button", "×", "icon-button"); remove.type = "button"; remove.disabled = busy;
    remove.setAttribute("aria-label", "Quitar " + item.name);
    remove.onclick = () => { attachments = attachments.filter(file => file.id !== item.id); renderAttachments(); invalidate(); };
    chip.append(remove);
  }
  return chip;
}
function renderAttachments() {
  const list = $("attachment-list");
  if (list) { list.hidden = !attachments.length; list.replaceChildren(...attachments.map(item => attachmentChip(item, true))); }
  if ($("attach-files")) $("attach-files").disabled = busy || uploading > 0 || attachments.length >= attachmentLimits.count;
  updateSendState();
}
async function encodeFile(file) {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = "";
  for (let offset = 0; offset < bytes.length; offset += 16384) binary += String.fromCharCode(...bytes.subarray(offset, offset + 16384));
  return btoa(binary);
}
async function uploadFiles(files) {
  const candidates = [...(files || [])];
  if (!candidates.length) return;
  if (busy || uploading) return toast("Espera a que termine el envío actual antes de adjuntar.");
  const project = projectId, version = attachmentVersion;
  uploading++; renderAttachments(); status("Añadiendo archivos…", "loading");
  const failures = [], notices = [];
  try {
    for (const file of candidates) {
      if (version !== attachmentVersion || project !== projectId) break;
      if (attachments.length >= attachmentLimits.count) { failures.push("Puedes adjuntar hasta 6 archivos por mensaje."); break; }
      if (file.size > attachmentLimits.file) { failures.push(file.name + ": el máximo es 8 MB por archivo."); continue; }
      if (attachments.reduce((sum,item) => sum + item.size, 0) + file.size > attachmentLimits.total) { failures.push("Los adjuntos del mensaje no pueden superar 16 MB."); continue; }
      try {
        const data_base64 = await encodeFile(file);
        if (version !== attachmentVersion || project !== projectId) break;
        const result = await api("/api/attachments", {project_id:project, name:file.name, mime_type:file.type || "application/octet-stream", data_base64});
        if (version !== attachmentVersion || project !== projectId) break;
        if (!result.item?.id) throw new Error("La app no confirmó el archivo adjunto.");
        attachments.push(result.item); renderAttachments(); invalidate();
        if (result.item.warnings?.length) notices.push(file.name + ": " + result.item.warnings.join(" "));
      } catch (error) { failures.push(file.name + ": " + error.message); }
    }
  } finally {
    uploading--; renderAttachments();
    if (version === attachmentVersion && project === projectId) {
      status((failures.length ? failures.join(" ") : "Archivos listos. Puedes añadir una indicación o enviarlos.") +
        (notices.length ? " " + notices.join(" ") : ""), failures.length ? "error" : "");
    }
  }
}
function isChatAtBottom() {
  const viewport = $("chat-scroll");
  return !viewport || viewport.scrollHeight - (viewport.scrollTop || 0) - (viewport.clientHeight || 0) < 90;
}
function scrollChatToBottom() {
  const viewport = $("chat-scroll");
  if (viewport) viewport.scrollTop = viewport.scrollHeight;
}
function status(message = "", kind = "") {
  $("chat-status").textContent = message;
  $("chat-status").dataset.status = kind;
}
function supportsChat() {
  return ["Automático", "ChatGPT", "Claude", "Gemini"].includes($("provider").value);
}
// Auto shows a catalog that can answer; the server picks the destination for each message.
function autoConnection() { return !providerConfigs.ChatGPT?.available && providerConfigs.Claude?.available ? "Claude" : "ChatGPT"; }
function selectedConnection() { return $("provider").value === "Automático" ? autoConnection() : $("provider").value; }
function connectionConfig(provider) {
  return (chatConfig.provider || "ChatGPT") === provider ? chatConfig : providerConfigs[provider];
}
function chatReady() {
  return supportsChat() && !configLoading && (chatConfig.provider || "ChatGPT") === selectedConnection() && chatConfig.available;
}
function updateSendState() {
  const memoryPossible = possibleMemoryIntent($("task").value);
  $("send").disabled = busy || elfActivating || uploading > 0 || loadingConversation || (!memoryPossible && !chatReady()) || (!$("task").value.trim() && !attachments.length && !references.length);
  $("model").disabled = busy || !chatReady();
  $("effort").disabled = busy || !chatReady();
  renderConfiguration();
}
function modelName(id, provider = selectedConnection()) {
  return connectionConfig(provider)?.models?.find(m => m.id === id)?.name || id || provider;
}
function configurationSummary() {
  const mode = $("mode").value || "Automático", provider = $("provider").value || "Automático";
  const model = $("model").value || "Automático", effort = $("effort").value || "Automático";
  const elf = ""; // Mode has its own control beside this button.
  const cap = budgetValue() ? " · tope " + budgetValue() + " %" : "";

  if ([mode,provider,model,effort].every(value => value === "Automático")) return elf + "Auto" + cap;
  const supported = ["Automático","ChatGPT","Claude","Gemini"].includes(provider);
  const currentCatalog = !configLoading && (chatConfig.provider || "ChatGPT") === selectedConnection();
  const parts = [!supported || !currentCatalog ? displayChoice(provider) : model !== "Automático" ? modelName(model) : displayChoice(provider)];
  if (mode !== "Automático") parts.push(mode);
  if (supported && currentCatalog && effort !== "Automático") parts.push(effortNames[effort] || effort);
  return elf + parts.join(" · ") + cap;
}
function renderConfiguration() {
  const button = $("configuration-button"), summary = $("configuration-summary");
  if (!button || !summary) return;
  const label = configurationSummary(); summary.textContent = label;
  renderDestinationModel();
  button.disabled = busy;
  button.setAttribute("aria-label", "Configuración del mensaje: " + label);
  button.title = "Cambiar forma de trabajar, destino, modelo y esfuerzo";
  if ($("configuration-current")) $("configuration-current").textContent = "Selección: " + label;
  const description = $("configuration-description");
  if (!description) return;
  description.replaceChildren(); description.hidden = true;
  const notice=$("configuration-notice");notice.hidden=true;notice.textContent="";
  if (!supportsChat()) {
    description.append(el("p", displayChoice($("provider").value) + " todavía no tiene una conexión activa para enviar desde DOBBY."));
    notice.textContent=description.textContent;notice.hidden=false;
    return;
  }
  if (!chatReady()) { notice.textContent=configLoading ? "Comprobando la conexión…" : connectionConfig(selectedConnection())?.message || "La conexión todavía no está disponible.";notice.hidden=false;return; }
  description.hidden = true;
  const automaticModel = $("model").value === "Automático";
  const resolvedModel = automaticModel ? chatConfig.default_model : $("model").value;
  const model = chatConfig.models?.find(item => item.id === resolvedModel);
  const automaticEffort = $("effort").value === "Automático";
  const resolvedEffort = automaticEffort ? model?.default_effort : $("effort").value;
  const autoDestination = $("provider").value === "Automático";
  const details = [autoDestination ? automaticModel ? "Destino: Auto. Se elige según la tarea, la disponibilidad y la cuota." : "Destino: " + selectedConnection() + ", la conexión del modelo que elegiste." : "Destino: " + selectedConnection() + ", elegido por ti.",
    automaticModel ? "Modelo: Auto lo elige según la tarea." : "Modelo: " + modelName(resolvedModel) + ", elegido por ti.",
    automaticEffort ? "Esfuerzo: Auto lo ajusta según la tarea." : "Esfuerzo: " + (effortNames[resolvedEffort] || resolvedEffort || "No disponible") + ", elegido por ti."];
  if (model?.input_modalities && !automaticModel) details.push(model.input_modalities.includes("image") ? "Este modelo admite imágenes adjuntas." : "Este modelo no declara entrada de imágenes.");
  if (elfMode()) details.push("{{free_mode}}: ChatGPT puede consultar carpetas y archivos y editar texto; Claude tiene además comandos y web. Al aceptar el aviso, lecturas y cambios reversibles no preguntan. Las acciones de riesgo sí. Gemini sigue sin herramientas.");
  description.append(el("p", details.join(" ")));
  if (autoDestination) description.append(el("p", "Si esa conexión no está disponible, no admite tus adjuntos o le queda menos del 10 %, usa otra conexión. Pide confirmación si ninguna tiene cuota suficiente o el dato es desconocido. Es una regla local: no mide qué IA responde mejor.", "fine"));
}
let destinationPickerTarget=null, destinationPickerRevision=0;
function renderDestinationModel() {
  const control=$("destination-model");if(!control)return;
  const provider=$("provider").value || "Automático", model=$("model").value || "Automático";
  control.textContent=provider==="Automático" && model==="Automático" ? "Auto" : model==="Automático" ? provider+" · Auto" : modelName(model);
  control.disabled=busy;control.setAttribute("aria-label","Destino y modelo: "+control.textContent);
}
function closeDestinationPicker() {
  ++destinationPickerRevision;destinationPickerTarget=null;
  $("destination-picker").close();$("destination-model").focus({preventScroll:true});
}
function destinationRow(label, action, disabled=false) {
  const button=el("button",label,"destination-choice");button.type="button";button.disabled=disabled;
  button.onclick=guard(action);return button;
}
function showDestinationProviders() {
  ++destinationPickerRevision;destinationPickerTarget=null;
  $("destination-picker-title").textContent="Destino";$("destination-back").hidden=true;
  $("destination-picker-status").textContent="";
  const list=$("destination-choices");list.replaceChildren();
  list.append(destinationRow("Auto",()=>applyDestinationModel("Automático","Automático")));
  for(const name of ["ChatGPT","Claude","Gemini"])list.append(destinationRow(name+"  ›",()=>showDestinationModels(name)));
}
async function showDestinationModels(provider, force=false) {
  const revision=++destinationPickerRevision;destinationPickerTarget=provider;
  $("destination-picker-title").textContent=provider;$("destination-back").hidden=false;
  const list=$("destination-choices");list.replaceChildren();
  $("destination-picker-status").textContent="Comprobando modelos…";
  let config=connectionConfig(provider);
  if(force || !config?.available || !config?.models?.length)config=await refreshChatConfig(provider);
  if(revision!==destinationPickerRevision || !$("destination-picker").open || destinationPickerTarget!==provider)return;
  list.replaceChildren(destinationRow(provider+" · Auto",()=>applyDestinationModel(provider,"Automático")));
  for(const model of config.models || [])if(!model.hidden)list.append(destinationRow(model.name+(model.needs_credits ? " · requiere créditos" : ""),()=>applyDestinationModel(provider,model.id),Boolean(model.needs_credits)));
  $("destination-picker-status").textContent=config.available ? "" : config.message || "No se pudo comprobar esta conexión.";
  if(!config.available)list.append(destinationRow("Comprobar "+provider,()=>showDestinationModels(provider,true)));
}
function applyDestinationModel(provider,model) {
  if(busy || !["Automático","ChatGPT","Claude","Gemini"].includes(provider) || typeof model!=="string")return;
  if(provider==="Automático" && model!=="Automático")return;
  const existing=connectionConfig(provider)?.models?.find(row=>row.id===model);
  if(model!=="Automático" && (!existing || existing.hidden || existing.needs_credits)) {toast("Elige un modelo disponible e incluido en tu plan.");return;}
  if(!configLoading)providerSelections[chatConfig.provider || "ChatGPT"]={model:$("model").value,effort:$("effort").value};
  $("provider").value=provider;$("model").value="Automático";invalidate();
  const target=selectedConnection();
  const config=connectionConfig(target);
  ++chatConfigRevision;configLoading=false;
  if((chatConfig.provider || "ChatGPT")!==target)$("effort").value="Automático";
  chatConfig=config || {provider:target,available:false,models:[],message:"Comprueba la conexión de "+target+"."};
  $("model").replaceChildren();
  const auto=el("option","Auto");auto.value="Automático";$("model").append(auto);
  for(const item of chatConfig.models || [])if(!item.hidden){const option=el("option",item.name);option.value=item.id;$("model").append(option);}
  const fresh=(chatConfig.models || []).find(row=>row.id===model);
  if(model!=="Automático" && (!fresh || fresh.hidden || fresh.needs_credits)) {
    $("model").value="Automático";chosenModel="Automático";
    toast("El catálogo cambió. Revisa el modelo antes de enviar.");updateEfforts();invalidate();updateSendState();return;
  }
  $("model").value=model;chosenModel=model;
  providerSelections[target]={model,effort:$("effort").value};
  updateEfforts();invalidate();updateSendState();closeDestinationPicker();
}
function openConfiguration() {
  if (busy) return;
  renderConfiguration(); $("configuration-dialog").showModal(); $("configuration-dialog").scrollTop = 0;
}
function resizeTask() {
  const task = $("task");
  if (!task?.style) return;
  task.style.height = "auto";
  const height = Math.max(42, Number(task.scrollHeight) || 42);
  task.style.height = Math.min(height, 180) + "px";
  const visibleHeight = task.clientHeight || Math.min(height, 180);
  task.style.overflowY = height > visibleHeight + 1 ? "auto" : "hidden";
}
function updateEfforts() {
  const previous = $("effort").value || "Automático";
  const modelId = $("model").value === "Automático" ? chatConfig.default_model : $("model").value;
  const model = chatConfig.models?.find(m => m.id === modelId);
  $("effort").replaceChildren();
  const auto = el("option", "Auto"); auto.value = "Automático"; $("effort").append(auto);
  for (const value of model?.efforts || []) {
    const option = el("option", effortNames[value] || value); option.value = value; $("effort").append(option);
  }
  $("effort").value = [...$("effort").options].some(o => o.value === previous) ? previous : "Automático";
  $("effort").removeAttribute?.("title");
}
function cacheConnectionConfig(config, serial) {
  const name = config?.provider;
  if (!name || serial < (providerConfigSerials[name] || 0)) return;
  providerConfigSerials[name] = serial;
  const saved = {...config}; delete saved.connections;
  providerConfigs[name] = saved;
}
async function refreshChatConfig(provider = selectedConnection()) {
  const automaticDestination = $("provider").value === "Automático";
  const apply = provider === selectedConnection(), revision = apply ? ++chatConfigRevision : null;
  const serial = ++configReadSerial;
  const sameProvider = (chatConfig.provider || "ChatGPT") === provider;
  const selection = sameProvider && !configLoading ? {model:$("model").value || "Automático", effort:$("effort").value || "Automático"} : providerSelections[provider] || {model:"Automático",effort:"Automático"};
  if (apply) {
    configLoading = true;
    if (!sameProvider) { $("model").value = "Automático"; $("effort").value = "Automático"; }
    updateSendState();
    if (!busy) status("Comprobando conexión…", "loading");
  }
  let result;
  try {
    result = await api(provider === "ChatGPT" ? "/api/chat/config" : "/api/chat/config?provider=" + encodeURIComponent(provider));
    if (!result || typeof result !== "object" || (provider === "Claude" && result.provider !== provider) || (result.provider && result.provider !== provider)) throw new Error("La conexión devolvió el catálogo de otro destino.");
    result = {...result, provider};
  } catch {
    result = {provider, available:false, models:[], message:"No se pudo comprobar la conexión con " + provider + "."};
  }
  for (const config of result.connections || []) cacheConnectionConfig(config, serial);
  cacheConnectionConfig(result, serial);
  if (apply && automaticDestination && provider !== selectedConnection() && providerConfigs[selectedConnection()]) {
    // Auto moved to the other connection; its catalog arrived with this same reply.
    provider = selectedConnection();
    result = {...providerConfigs[provider], connections:result.connections};
  }
  if (!apply || revision !== chatConfigRevision || provider !== selectedConnection()) { renderConnections(); return result; }
  chatConfig = result; configLoading = false;
  const previous = selection.model;
  $("model").replaceChildren();
  const auto = el("option", "Auto"); auto.value = "Automático"; $("model").append(auto);
  for (const model of (chatConfig.models || []).filter(m => !m.hidden)) {
    const option = el("option", model.name + (model.needs_credits ? " · requiere créditos" : "")); option.value = model.id; $("model").append(option);
  }
  $("model").value = [...$("model").options].some(o => o.value === previous) ? previous : "Automático";
  chosenModel = $("model").value;
  $("model").title = chatConfig.default_model ? "Auto: " + modelName(chatConfig.default_model) : "Modelo";
  $("effort").value = selection.effort;
  updateEfforts(); updateSendState(); renderConnections(); renderConversation();
  if (!busy) status(chatConfig.available ? "" : chatConfig.message, chatConfig.available ? "" : "error");
  return result;
}
function showCreditsNotice(model) {
  $("credits-title").textContent = model.name + " requiere créditos";
  $("credits-summary").textContent = model.name + " no está incluido en tu plan. Funciona con créditos de uso, que se pagan aparte.";
  if (!$("credits-dialog").open) $("credits-dialog").showModal();
}
function closeCreditsNotice(keep) {
  // Leaving the notice without confirming goes back to the previous model.
  if (keep) chosenModel = $("model").value;
  else { $("model").value = chosenModel; updateEfforts(); invalidate(); updateSendState(); }
  if ($("credits-dialog").open) $("credits-dialog").close();
}
function renderMessageContent(node, content) {
  const parts = String(content || "").split(/```[^\n]*\n([\s\S]*?)```/g);
  parts.forEach((part, index) => {
    if (index % 2) { const pre = el("pre"); pre.append(el("code", part)); node.append(pre); }
    else if (part) node.append(el("span", part));
  });
}

// Answers arrive as Markdown. Every piece is built with textContent, so nothing the
// AI writes can become HTML or a script; only http(s) and mailto links are clickable.
const MD_FENCE = /^ {0,3}(`{3,}|~{3,})[ \t]*([^\s`]*)[^`]*$/;
const MD_HEADING = /^ {0,3}(#{1,6})[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$/;
const MD_RULE = /^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$/;
const MD_QUOTE = /^ {0,3}>[ \t]?/;
const MD_ITEM = /^( *)([-*+]|\d{1,9}[.)])(?:[ \t]+(.*)|[ \t]*)$/;
const MD_TABLE_RULE = /^ {0,3}\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)*\|?[ \t]*$/;
const MD_INLINE = new RegExp([
  "\\\\([\\\\`*_{}\\[\\]()#+\\-.!|~>])",
  "(`+)(?!`)([^\\n]*?[^`\\n])\\2(?!`)",
  "\\*\\*\\*(?=\\S)([^\\n]*?[^\\s\\\\])\\*\\*\\*",
  "\\*\\*(?=\\S)([^\\n]*?[^\\s\\\\])\\*\\*",
  "(?<![\\p{L}\\p{N}])__(?=\\S)([^\\n]*?[^\\s\\\\])__(?![\\p{L}\\p{N}])",
  "~~(?=\\S)([^\\n]*?[^\\s\\\\])~~",
  // A single * or _ only marks italics around whole words, so 5*6*7 and mi_variable stay as written.
  "(?<![\\p{L}\\p{N}*\\\\])\\*(?=[^\\s*])([^\\n*]*?[^\\s*\\\\])\\*(?![*\\p{L}\\p{N}])",
  "(?<![\\p{L}\\p{N}_\\\\])_(?=[^\\s_])([^\\n_]*?[^\\s_\\\\])_(?![\\p{L}\\p{N}_])",
  // An image is offered as a link with its description: nothing is fetched from the web to draw an answer.
  "!?\\[([^\\]\\n]{1,300})\\]\\([ \\t]*<?([^\\s<>)]{1,2000})>?(?:[ \\t]+\"[^\"\\n]*\")?[ \\t]*\\)",
  "(https?:\\/\\/[^\\s<>\"'`]+)"
].join("|"), "gu");
// A Windows path is not a run of escapes: C:\Users\ana\*.jar and %appdata%\.minecraft keep every backslash.
const MD_PATH = /^[^\p{L}\p{N}%.\\]*(?:[A-Za-z]:\\|%[^%\s\\]+%\\|\.{1,2}\\)|\\[\p{L}\p{N}]/u;
function mdInPath(text, index) {
  let start = index, end = index;
  while (start > 0 && index - start < 300 && !/\s/.test(text[start - 1])) start--;
  while (end < text.length && end - index < 300 && !/\s/.test(text[end])) end++;
  return MD_PATH.test(text.slice(start, end));
}
function mdText(value) { return document.createTextNode ? document.createTextNode(value) : el("span", value); }
function mdLink(label, url) {
  const link = el("a", label); link.setAttribute("href", url);
  link.setAttribute("target", "_blank"); link.setAttribute("rel", "noopener noreferrer");
  return link;
}
function mdInline(node, text, depth = 0) {
  // Very long unbroken lines stay as plain text, so reading a message is always fast.
  if (depth > 5 || text.length > 20000) { if (text) node.append(mdText(text)); return; }
  let last = 0;
  const nested = (tag, inner) => { const item = el(tag); mdInline(item, inner, depth + 1); return item; };
  for (const match of text.matchAll(MD_INLINE)) {
    if (match.index > last) node.append(mdText(text.slice(last, match.index)));
    last = match.index + match[0].length;
    if (match[1] !== undefined) node.append(mdText(mdInPath(text, match.index) ? match[0] : match[1]));
    else if (match[2] !== undefined) node.append(el("code", match[3].replace(/^ (.*\S.*) $/, "$1")));
    else if (match[4] !== undefined) { const strong = el("strong"); strong.append(nested("em", match[4])); node.append(strong); }
    else if (match[5] !== undefined) node.append(nested("strong", match[5]));
    // __init__ and __pycache__ are Python names, not bold text.
    else if (match[6] !== undefined) node.append(/^[a-z0-9_]+$/.test(match[6]) ? mdText(match[0]) : nested("strong", match[6]));
    else if (match[7] !== undefined) node.append(nested("del", match[7]));
    else if (match[8] !== undefined) node.append(nested("em", match[8]));
    else if (match[9] !== undefined) node.append(nested("em", match[9]));
    else if (match[10] !== undefined) {
      if (/^(?:https?:\/\/|mailto:)/i.test(match[11])) { const link = mdLink("", match[11]); mdInline(link, match[10], depth + 1); node.append(link); }
      else node.append(mdText(match[0]));
    } else {
      // A sentence's closing punctuation is not part of the address.
      let url = match[12], tail = "";
      while (/[.,;:!?)\]}*_~]$/.test(url) && !(url.endsWith(")") && url.split("(").length > url.split(")").length - 1)) { tail = url.slice(-1) + tail; url = url.slice(0, -1); }
      node.append(mdLink(url, url)); if (tail) node.append(mdText(tail));
    }
  }
  if (last < text.length) node.append(mdText(text.slice(last)));
}
function mdLines(node, lines) {
  lines.forEach((line, index) => { if (index) node.append(el("br")); mdInline(node, line); });
}
function mdCells(line) {
  const cells = []; let cell = "", code = false;
  const row = line.trim().replace(/^\|/, "");
  for (let index = 0; index < row.length; index++) {
    const char = row[index];
    if (char === "\\" && row[index + 1] === "|") { cell += "|"; index++; }
    else if (char === "`") { code = !code; cell += char; }
    else if (char === "|" && !code) { cells.push(cell.trim()); cell = ""; }
    else cell += char;
  }
  if (cell.trim() || !row.endsWith("|")) cells.push(cell.trim());
  return cells;
}
function mdIndent(line) { return line.length - line.trimStart().length; }
function mdStartsBlock(lines, index) {
  const line = lines[index];
  return MD_FENCE.test(line) || MD_HEADING.test(line) || MD_RULE.test(line) || MD_QUOTE.test(line) || MD_ITEM.test(line) ||
    (line.includes("|") && index + 1 < lines.length && lines[index + 1].includes("-") && MD_TABLE_RULE.test(lines[index + 1]));
}
function mdBlocks(node, lines, inlineFirst = false, depth = 0) {
  let index = 0, first = true;
  while (index < lines.length) {
    const line = lines[index];
    if (!line.trim()) { index++; continue; }
    const fence = line.match(MD_FENCE);
    if (fence) {
      const indent = mdIndent(line), body = []; index++;
      const close = new RegExp("^ {0,3}" + fence[1][0] + "{" + fence[1].length + ",}[ \\t]*$");
      while (index < lines.length && !close.test(lines[index])) body.push(lines[index++].replace(new RegExp("^ {0," + indent + "}"), ""));
      index++;
      const pre = el("pre"), code = el("code", body.join("\n"));
      if (fence[2]) pre.dataset.language = fence[2].slice(0, 30);
      pre.append(code); node.append(pre); first = false; continue;
    }
    const heading = line.match(MD_HEADING);
    if (heading) {
      const title = el("h" + Math.min(6, heading[1].length + 2)); mdInline(title, heading[2]);
      node.append(title); index++; first = false; continue;
    }
    if (MD_RULE.test(line)) { node.append(el("hr")); index++; first = false; continue; }
    if (MD_QUOTE.test(line) && depth < 6) {
      const inner = [];
      while (index < lines.length && MD_QUOTE.test(lines[index])) inner.push(lines[index++].replace(MD_QUOTE, ""));
      const quote = el("blockquote"); mdBlocks(quote, inner, false, depth + 1);
      node.append(quote); first = false; continue;
    }
    if (line.includes("|") && index + 1 < lines.length && lines[index + 1].includes("-") && MD_TABLE_RULE.test(lines[index + 1]) &&
        mdCells(line).length === mdCells(lines[index + 1]).length) {
      const head = mdCells(line), aligns = mdCells(lines[index + 1]).map(cell =>
        cell.startsWith(":") && cell.endsWith(":") ? "center" : cell.endsWith(":") ? "right" : "");
      const table = el("table"), top = el("thead"), headRow = el("tr"), body = el("tbody");
      const fill = (row, cells, tag) => head.forEach((_, column) => {
        const cell = el(tag); if (aligns[column]) cell.style.textAlign = aligns[column];
        mdInline(cell, cells[column] || ""); row.append(cell);
      });
      fill(headRow, head, "th"); top.append(headRow); table.append(top); index += 2;
      while (index < lines.length && lines[index].trim() && lines[index].includes("|")) {
        const row = el("tr"); fill(row, mdCells(lines[index++]), "td"); body.append(row);
      }
      table.append(body);
      const wrap = el("div", undefined, "md-table"); wrap.append(table); node.append(wrap); first = false; continue;
    }
    const item = line.match(MD_ITEM);
    if (item && depth < 8) {
      const base = item[1].length, ordered = /\d/.test(item[2]);
      const list = el(ordered ? "ol" : "ul");
      if (ordered && parseInt(item[2], 10) !== 1) list.setAttribute("start", String(parseInt(item[2], 10)));
      while (index < lines.length) {
        const current = lines[index].match(MD_ITEM);
        if (!current || current[1].length !== base || /\d/.test(current[2]) !== ordered || MD_RULE.test(lines[index])) break;
        const content = base + current[2].length + 1, inner = [current[3] || ""]; index++;
        while (index < lines.length) {
          const next = lines[index];
          if (!next.trim()) {
            let ahead = index + 1;
            while (ahead < lines.length && !lines[ahead].trim()) ahead++;
            if (ahead < lines.length && mdIndent(lines[ahead]) > base) { inner.push(""); index++; continue; }
            break;
          }
          if (mdIndent(next) > base) { inner.push(next.slice(Math.min(mdIndent(next), content))); index++; continue; }
          if (mdStartsBlock(lines, index)) break;
          inner.push(next.trim()); index++;
        }
        const entry = el("li"), task = inner[0].match(/^\[([ xX])\][ \t]+(.*)$/);
        if (task) { entry.className = "md-task"; entry.append(el("span", task[1] === " " ? "☐ " : "☑ ", "md-check")); inner[0] = task[2]; }
        mdBlocks(entry, inner, true, depth + 1); list.append(entry);
        // A blank line between two items of the same list does not end the list.
        let ahead = index;
        while (ahead < lines.length && !lines[ahead].trim()) ahead++;
        const following = ahead > index && ahead < lines.length ? lines[ahead].match(MD_ITEM) : null;
        if (following && following[1].length === base && /\d/.test(following[2]) === ordered) index = ahead;
      }
      node.append(list); first = false; continue;
    }
    const text = [line.trim()]; index++;
    while (index < lines.length && lines[index].trim() && !mdStartsBlock(lines, index)) text.push(lines[index++].trim());
    if (inlineFirst && first) mdLines(node, text);
    else { const paragraph = el("p"); mdLines(paragraph, text); node.append(paragraph); }
    first = false;
  }
}
function renderMarkdown(node, content) {
  node.classList.add("rich");
  mdBlocks(node, String(content || "").replace(/\r\n?/g, "\n").replace(/\t/g, "    ").split("\n"));
}
function reportedNumber(value) { return typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : null; }
function numberText(value) { const number = reportedNumber(value); return number === null ? "No disponible" : number.toLocaleString("es-MX"); }
function usageLine(usage) {
  const total = reportedNumber(usage?.totalTokens);
  if (total === null) return "Tokens no disponibles";
  const parts = [numberText(total) + " tokens"];
  if (reportedNumber(usage.inputTokens) !== null) parts.push("entrada " + numberText(usage.inputTokens));
  if (reportedNumber(usage.outputTokens) !== null) parts.push("salida " + numberText(usage.outputTokens));
  return parts.join(" · ");
}
function quotaNumber(value) { const number = reportedNumber(value); return number !== null && number <= 100 ? number : null; }
function quotaWindowText(window) {
  const used = quotaNumber(window.used_percent), remaining = quotaNumber(window.remaining_percent);
  const text = windowName(window.window_minutes) + ": ";
  return text + (used === null ? "uso no disponible" : percentText(used) + " % usado") +
    (remaining === null ? "" : " · " + percentText(remaining) + " % disponible");
}
function savedQuotaWindows(usage) {
  const snapshot = usage?.[usage.display_source];
  return Array.isArray(snapshot?.windows) ? snapshot.windows : Array.isArray(usage?.windows) ? usage.windows : [];
}
function observedQuotaWindows(usage) {
  const delta = usage?.observed_delta;
  if (delta?.comparable !== true) return [];
  if (Array.isArray(delta.windows) && delta.windows.length) return delta.windows.filter(item => quotaNumber(item.used_percentage_points) !== null);
  if (quotaNumber(delta.used_percentage_points) === null) return [];
  const window = usage.selected_window || usage.after?.selected_window || savedQuotaWindows(usage).reduce((selected,item) =>
    !selected || (quotaNumber(item.used_percent) ?? -1) > (quotaNumber(selected.used_percent) ?? -1) ? item : selected, null);
  return [{...window, used_percentage_points:delta.used_percentage_points}];
}
function messageQuotaLine(usage, refreshPaused = false) {
  if (!usage) return "Esta acción · porcentaje de cuota no medido";
  if (usage.after_pending) return refreshPaused ? "Esta acción · porcentaje pendiente de actualizar" : "Esta acción · midiendo porcentaje de cuota…";
  const windows = observedQuotaWindows(usage);
  if (!windows.length) return "Esta acción · porcentaje de cuota no disponible";
  return "Esta acción · " + windows.map(window => {
    const period = windowName(window.window_minutes), points = window.used_percentage_points;
    if (points === 0) return "cambio de cuota no detectable (" + period + ")";
    const amount = percentText(points);
    return (amount.startsWith("<") ? amount : "≈" + amount) + " % de cuota (" + period + ")";
  }).join(" · ");
}
function appendMessageQuotaInfo(content, usage) {
  const details = el("details"); details.append(el("summary", "Consumo de esta acción"));
  details.append(el("p", messageQuotaLine(usage)));
  const readings = el("details"); readings.append(el("summary", "Lecturas de la cuenta antes y después"));
  for (const [key, label] of [["before", "Antes de enviar"], ["after", "Al terminar"]]) {
    const snapshot = usage?.[key];
    if (!snapshot) continue;
    readings.append(el("p", label + (snapshot.checked_at ? " · " + localTime(snapshot.checked_at) : "")));
    for (const window of snapshot.windows || []) {
      readings.append(el("p", quotaWindowText(window)));
      readings.append(el("p", window.resets_at == null ? "Renovación no informada" : "Se renueva: " + localTime(window.resets_at * 1000), "fine"));
    }
  }
  const windows = observedQuotaWindows(usage);
  for (const window of windows) {
    const points = window.used_percentage_points, period = windowName(window.window_minutes);
    details.append(el("p", points === 0 ? "El contador de " + period + " marcó lo mismo antes y después. No significa que esta acción haya consumido cero cuota." :
      "Cambio observado durante la consulta (" + period + "): +" + percentText(points) + (points === 1 ? " punto porcentual." : " puntos porcentuales.")));
  }
  if (!windows.length && usage && !usage.after_pending) details.append(el("p", "No hay dos lecturas comparables para calcular el cambio observado."));
  details.append(el("p", "Se estima por la diferencia entre lecturas del contador. Puede incluir actividad externa, retrasos y redondeo; no equivale al porcentaje exacto gastado por este mensaje. Los tokens no se convierten a cuota.", "fine"));
  if (usage?.before || usage?.after) details.append(readings);
  content.append(details);
}
function cancelQuotaRefresh() {
  clearTimeout(quotaRefreshTimer); quotaRefreshTimer = null; ++quotaRefreshRevision;
}
function scheduleQuotaRefresh() {
  cancelQuotaRefresh();
  const wasPaused = quotaRefreshPaused; quotaRefreshPaused = false;
  if (wasPaused) renderConversation();
  if (!messages.some(item => item.role === "assistant" && item.quota_usage?.after_pending)) return;
  const revision = quotaRefreshRevision, project = projectId, conversation = conversationId;
  const delays = [2000, 4000, 9000, 20000];
  let attempt = 0;
  const current = () => revision === quotaRefreshRevision && project === projectId && conversation === conversationId;
  const refresh = async () => {
    if (!current()) return;
    try {
      const query = new URLSearchParams({project_id:project, conversation_id:conversation});
      const result = await api("/api/chat/history?" + query);
      if (!current()) return;
      let changed = false;
      for (const message of messages) {
        const saved = result.items?.find(item => item.id === message.id && item.role === "assistant");
        if (message.quota_usage?.after_pending && saved?.quota_usage && JSON.stringify(saved.quota_usage) !== JSON.stringify(message.quota_usage)) {
          message.quota_usage = saved.quota_usage; changed = true;
        }
      }
      if (changed) renderConversation();
    } catch { /* A saved answer remains usable if its quota refresh is unavailable. */ }
    if (current() && messages.some(item => item.quota_usage?.after_pending)) {
      if (attempt < delays.length) quotaRefreshTimer = setTimeout(refresh, delays[attempt++]);
      else { quotaRefreshPaused = true; renderConversation(); }
    }
  };
  quotaRefreshTimer = setTimeout(refresh, delays[attempt++]);
}
function definitionList(rows) {
  const list = el("dl", undefined, "configuration-list");
  for (const [label, value] of rows) list.append(el("dt", label), el("dd", value ?? "No registrado"));
  return list;
}
function openMessageInfo(message) {
  const content = $("message-info-content"); content.replaceChildren();
  const config = message.configuration || {}, routing = message.routing || {};
  const provider = routing.provider || message.provider || "ChatGPT", catalog = connectionConfig(provider);
  const selection = (requested, auto, effort = false) => requested != null ?
    (effort ? effortNames[requested] || displayChoice(requested) : displayChoice(requested)) :
    auto === true ? "Auto" : auto === false ? "Manual" : "No registrada";
  content.append(definitionList([
    ["Destino usado", provider],
    ["Forma de trabajar", routing.mode ? routing.mode + (routing.auto_mode === true ? " · Auto" : routing.auto_mode === false ? " · Manual" : "") : null],
    ["Modelo usado", modelName(message.model, provider)],
    ["Elección de modelo", selection(config.requested_model, config.auto_model)],
    ["Esfuerzo usado", effortNames[message.effort] || message.effort],
    ["Elección de esfuerzo", selection(config.requested_effort, config.auto_effort, true)],
  ]));
  const why = el("details"); why.open = true; why.append(el("summary", "Por qué se eligió"));
  why.append(el("p", config.reason || "El criterio original de modelo y esfuerzo no se guardaba en esta respuesta antigua. Se muestran los valores usados, sin deducirlos de tus ajustes actuales."));
  if (!config.reason) {
    const currentDefault = catalog?.models?.find(item => item.id === catalog.default_model);
    if (currentDefault) why.append(el("p", "Como referencia actual para " + provider + ", Modelo Auto usa " + currentDefault.name + " y esfuerzo " + (effortNames[currentDefault.default_effort] || currentDefault.default_effort) + ", los valores predeterminados que devuelve esa conexión."));
  }
  if (routing.reason) why.append(el("p", routing.reason));
  why.append(el("p", "Esta ficha lee los datos guardados por DOBBY. Abrirla no genera otra respuesta ni añade tokens.", "fine"));
  content.append(why);
  const memory=el("details",undefined,"message-memory");
  memory.append(el("summary",message.memory ? "Memoria usada · "+message.memory.items.length : "Memoria usada · no registrada"));
  if(message.memory) {
    const labels={auto:"Auto",manual:"Manual",off:"Sin memoria"};
    memory.append(el("p",(labels[message.memory.mode] || "No registrado")+" · "+(message.memory.automatic_characters || 0)+" caracteres automáticos","fine"));
    for(const note of message.memory.items) {
      const row=el("details");row.append(el("summary",note.title),el("p",note.body),
        el("p",(note.project_id===null ? "General" : "Del proyecto")+" · "+note.reason,"fine"));
      if(note.source)row.append(el("p","Origen: "+note.source,"fine"));
      memory.append(row);
    }
    if(!message.memory.items.length)memory.append(el("p","No se añadieron notas a esta consulta.","fine"));
    if(message.memory.omitted?.length)memory.append(el("p",message.memory.omitted.length+" notas omitidas por límite de contexto o por existir una versión más reciente.","fine"));
  } else memory.append(el("p","Este mensaje antiguo no conservó la selección de memoria.","fine"));
  content.append(memory);
  if (message.imported_chats?.length) {
    // «Busca en mis chats…»: what DOBBY found locally in the imported ChatGPT and Claude chats and sent with the message.
    const found = el("details", undefined, "message-memory");
    found.append(el("summary", "Tus chats de ChatGPT y Claude · " + message.imported_chats.length));
    for (const item of message.imported_chats) found.append(el("p", item.provider + " · " + item.title + (item.date ? " · " + item.date : ""), "fine"));
    found.append(el("p", "Fragmentos encontrados por DOBBY en tu equipo, sin IA; se enviaron con tu mensaje.", "fine"));
    content.append(found);
  }
  if (message.image) {
    const picture = el("details", undefined, "message-memory");
    picture.append(el("summary", message.image.missing ? "Imagen · no se creó" : "Imagen creada · " + (message.image.made || 0)));
    if (message.image.revised_prompt) picture.append(el("p", "Lo que se pidió al generador: " + message.image.revised_prompt, "fine"));
    if (message.image.missing) picture.append(el("p", "No se creó: " + message.image.missing + ".", "fine"));
    content.append(picture);
  }
  if (message.web) {
    // Búsqueda en internet: why DOBBY sent this message to search, what was searched, or why it could not.
    const web = el("details", undefined, "message-memory");
    const count = message.web.searches || 0;
    web.append(el("summary", message.web.missing ? "Internet · sin búsqueda" : "Búsqueda en internet · " + count));
    if (message.web.reason) web.append(el("p", "Necesitaba internet porque " + message.web.reason + ".", "fine"));
    if (message.web.helper) web.append(el("p", "Dividido en dos: " + message.web.helper.provider + " buscó en internet" + (message.web.helper.model ? " (" + message.web.helper.model + ")" : "") + " y esta IA programó con lo que encontró" + (message.web.helper.usage?.totalTokens ? ". La búsqueda usó " + numberText(message.web.helper.usage.totalTokens) + " tokens aparte" : "") + ".", "fine"));
    for (const query of message.web.queries || []) web.append(el("p", "Buscó: " + query, "fine"));
    if (message.web.missing) web.append(el("p", "No se buscó: " + message.web.missing + ". Se le pidió a la IA que diga si no lo sabe.", "fine"));
    else if (!count) web.append(el("p", "Tenía la búsqueda activada, pero respondió sin buscar.", "fine"));
    content.append(web);
  }
  const tokens = el("details"); tokens.append(el("summary", "Tokens de esta consulta"));
  tokens.append(definitionList([
    ["Total reportado", numberText(message.usage?.totalTokens)],
    ["Entrada, incluido contexto", numberText(message.usage?.inputTokens)],
    ["Salida", numberText(message.usage?.outputTokens)],
    ["Razonamiento reportado", numberText(message.usage?.reasoningOutputTokens)],
    ["Entrada recuperada de caché", numberText(message.usage?.cachedInputTokens)],
    ["Entrada escrita en caché", numberText(message.usage?.cacheWriteInputTokens)],
  ]));
  tokens.append(el("p", "Son los valores devueltos para el turno completo. El contexto y el historial también forman parte de la entrada. La conexión no da un porcentaje semanal atribuible a este mensaje.", "fine"));
  content.append(tokens);
  appendMessageQuotaInfo(content, message.quota_usage);
  const more = el("details"); more.append(el("summary", "Pedir una explicación más amplia a la IA"));
  more.append(el("p", "Puedes añadir una pregunta al borrador. Solo usará tokens si después la envías."));
  const ask = el("button", "Añadir pregunta a Tarea"); ask.disabled = busy;
  ask.onclick = () => {
    const question = ["Describe en lenguaje sencillo el criterio de esta ficha histórica de DOBBY:",
      "Modelo usado: " + modelName(message.model, provider),
      "Esfuerzo usado: " + (effortNames[message.effort] || message.effort || "No registrado"),
      "Elección original del modelo: " + selection(config.requested_model, config.auto_model),
      "Elección original del esfuerzo: " + selection(config.requested_effort, config.auto_effort, true),
      "Criterio guardado: " + (config.reason || "No registrado"),
      "Criterio de la tarea y destino: " + (routing.reason || "No registrado"),
      "Señala los datos que falten y evita inventar motivos."].join("\n");
    $("task").value = ($("task").value.trim() ? $("task").value + "\n\n" : "") + question;
    invalidate(); resizeTask(); $("message-info").close(); $("task").focus();
  };
  more.append(ask); content.append(more); $("message-info").showModal();
}
function chatWelcome() {
  const project = (state?.projects || []).find(item => item.id === projectId);
  const box = el("div", undefined, "chat-welcome");
  box.append(el("p", "Hola, {{owner}}. ¿En qué trabajamos hoy?", "chat-welcome-title"),
    el("p", (project && project.kind !== "general" ? "Proyecto " + project.name + " · " : "") + "Tus conversaciones anteriores están en Chats.", "chat-welcome-sub"));
  // 0.1.72: DOBBY's apps, each with what matters there now; ↗ opens one alone.
  box.append(appTiles());
  // 0.1.69: the latest chats, to pick up where you left off without opening Chats.
  const recent = el("div", undefined, "chat-welcome-recent"); recent.hidden = true;
  box.append(recent); fillRecentChats(recent); refreshRecentChats().catch(() => {});
  return box;
}
// Las apps de DOBBY (0.1.72, workbench/apps.py): the desk is the home of every app, and each can open alone
// (/?app=<id>) in its own window or from a Desktop icon. The ones still to come show as «en camino».
var appLines = {}, appLinesAt = 0;
var APPS = [
  {id:"empleo", name:"Empleo", icon:"💼", line:"Vacantes, LinkedIn y tu CV"},
  {id:"racha", name:"Racha y monedas", icon:"🔥", line:"Tu racha, tus monedas y la tienda"},
  {id:"tareas", name:"Tareas", icon:"✅", line:"Crea tus tareas y gana monedas"},
  {id:"chats", name:"Chats y proyectos", icon:"💬", line:"Tus chats y tus proyectos"},
  {id:"memoria", name:"Memoria", icon:"🧠", line:"Lo que DOBBY sabe de ti"},
  {id:"finanzas", name:"Finanzas", icon:"💳", line:"En camino: tarjetas, límites y deuda", soon:true},
  {id:"idiomas", name:"Idiomas", icon:"🌍", line:"En camino: inglés C1/C2 y otro idioma", soon:true}];
function appTiles() {
  const grid = el("div", undefined, "app-tiles");
  grid.setAttribute("role", "list"); grid.setAttribute("aria-label", "Tus apps");
  for (const app of APPS) {
    const tile = el("div", undefined, "app-tile" + (app.soon ? " soon" : "")), open = el("button", undefined, "app-open");
    tile.setAttribute("role", "listitem"); tile.dataset.app = app.id;
    open.type = "button"; open.disabled = Boolean(app.soon);
    const icon = el("span", app.icon, "app-icon"); icon.setAttribute("aria-hidden", "true");
    open.append(icon, el("span", app.name, "app-name"), el("span", appLines[app.id] || app.line, "app-line"));
    open.setAttribute("aria-label", app.name + ": " + (appLines[app.id] || app.line));
    tile.append(open);
    if (!app.soon) {
      open.onclick = guard(() => openApp(app.id));
      const alone = el("button", "↗", "app-alone icon-button"); alone.type = "button";
      alone.title = "Abrir " + app.name + " sola, en su propia ventana"; alone.setAttribute("aria-label", alone.title);
      alone.onclick = guard(() => openAppAlone(app.id));
      tile.append(alone);
    }
    grid.append(tile);
  }
  refreshAppLines().catch(() => {});
  return grid;
}
async function refreshAppLines(force = false) {
  if (!recentReady || (!force && Date.now() - appLinesAt < 30000)) return;  // Only once DOBBY has started, like recent chats.
  appLinesAt = Date.now();
  const result = await api("/api/apps");
  appLines = result?.lines || {};
  for (const tile of document.querySelectorAll(".app-tile")) {
    const app = APPS.find(item => item.id === tile.dataset.app), line = tile.querySelector(".app-line");
    if (app && line && !app.soon) { line.textContent = appLines[app.id] || app.line; tile.querySelector(".app-open").setAttribute("aria-label", app.name + ": " + line.textContent); }
  }
}
async function openApp(id) {
  if (id === "chats") return tab("history");
  if (id === "memoria") return tab("memory");
  if (id === "empleo") {
    tab("jobs"); showJobsTab("vacancies"); return;
  }
  const loaded = tab("game");
  showGameView("progress");
  if (id === "tareas") {
    const box = $("game-tasks-box"); box.open = true;
    await loaded;
    if (!$("game").hidden && !$("game-progress-view").hidden && currentGame) {
      box.scrollIntoView?.({block:"start"}); $("game-task-name")?.focus?.({preventScroll:true});
    }
  }
}
async function openAppAlone(id) {
  const result = await api("/api/apps/open", {app:id});
  if (!result?.opened) globalThis.open(result?.url || "/?app=" + id, "_blank", "noopener");
  else toast((APPS.find(item => item.id === id)?.name || "La app") + " se abrió en su propia ventana.");
}
// /?app=<id>: only that app, filling the window. Anything that needs the rest of DOBBY (the chat) brings it back.
var soloApp = (() => { try { const id = new URLSearchParams(location.search).get("app"); return APPS.some(app => app.id === id && !app.soon) ? id : null; } catch { return null; } })();
function startSolo() {
  if (!soloApp) return;
  const app = APPS.find(item => item.id === soloApp);
  document.body.classList.add("solo-app"); document.title = "DOBBY · " + app.name;
  $("solo-bar").hidden = false; $("solo-name").textContent = app.icon + " " + app.name;
  openApp(soloApp);
}
function leaveSolo() {
  if (!soloApp) return;
  soloApp = null; document.body.classList.remove("solo-app"); $("solo-bar").hidden = true; document.title = "DOBBY";
  try { history.replaceState(null, "", "/"); } catch {}
}
$("solo-shortcut").onclick = guard(async () => {
  const result = await api("/api/apps/shortcut", {app:soloApp});
  toast("Listo: «" + result.name.replace(/\.lnk$/, "") + "» está en tu Escritorio. Ábrelo y se abre solo esta app.");
});
function renderConversation() { renderWindowBar();
  // Where you are, in the header (in DOBBY's own window the title bar already says it).
  if ($("breadcrumb")) { $("breadcrumb").textContent = conversationLabel(); $("breadcrumb").title = conversationLabel(); }
  const viewport = $("chat-scroll"), follow = isChatAtBottom(), previousTop = viewport?.scrollTop || 0;
  $("conversation").replaceChildren();
  if (!messages.length) $("conversation").append(chatWelcome());
  for (const message of messages) {
    if (message.role === "pending") {
      const article = el("article", undefined, "chat-message assistant pending");
      article.dataset.pending = message.id.slice("thinking-".length);
      const meta = el("div", undefined, "message-meta");
      meta.append(el("span", message.status, "pending-status"), el("span", "·", "pending-separator"), el("span", message.seconds + " s", "pending-time"));
      const details = thoughtBlock(message.thought, "Ver lo que está pensando");
      details.hidden = !message.thought;
      // «Detener» (0.1.53) stops any answer; in «free mode» the question an action is waiting on also appears here.
      const pendingId = article.dataset.pending;
      const stop = el("button", "Detener", "text-button elf-stop");
      stop.type = "button"; stop.disabled = Boolean(message.elf?.stopping) || mascot.stopping.has(pendingId);
      stop.title = "Detener esta respuesta. Tu mensaje vuelve al cuadro de texto; en {{free_mode}} lo ya hecho se conserva y queda listado.";
      stop.onclick = () => stopChat(pendingId, stop);
      meta.append(stop);
      const question = el("div", undefined, "elf-question");
      question.hidden = true;
      article.append(meta, details, question);
      if (message.elf?.permission) renderElfQuestion(question, article.dataset.pending, message.elf.permission);
      $("conversation").append(article);
      continue;
    }
    if (!["user", "assistant", "error"].includes(message.role)) continue;
    const article = el("article", undefined, "chat-message " + message.role + (message.failure?.kind === "cancelled" ? " cancelled" : ""));
    const who = message.role === "user" ? (message.unsent ? "Tú · No enviado" : message.handoff?.to ? "↪ " + (message.handoff.from || "DOBBY") + " → " + message.handoff.to + " · con tu permiso" : "Tú")
      : message.role === "error" ? message.failure?.title || "No se pudo enviar" :
      modelName(message.model, message.routing?.provider || message.provider || "ChatGPT") + (message.effort ? " · " + (effortNames[message.effort] || message.effort) : "") +
      (message.persona === "elfo" ? " · {{free_mode}}" : "") +
      (message.custom_mode ? " · " + (message.custom_mode.icon ? message.custom_mode.icon + " " : "") + message.custom_mode.name : "");
    const meta = el("div", undefined, "message-meta");
    if (message.role === "assistant") {
      const config = el("button", who, "message-config");
      config.title = "Ver configuración y uso · sin consulta adicional";
      config.setAttribute("aria-haspopup", "dialog"); config.setAttribute("aria-controls", "message-info");
      config.onclick = () => openMessageInfo(message); meta.append(config);
    } else meta.textContent = who;
    article.append(meta);
    if (message.role === "assistant" && message.thought) {
      article.append(thoughtBlock(message.thought, "Pensamiento" + (Number.isInteger(message.response_seconds) ? " · " + message.response_seconds + " s" : "")));
    }
    const content = el("div", undefined, "message-content");
    // Only answers are formatted; what you wrote is shown exactly as you typed it.
    if (message.role === "assistant") renderMarkdown(content, message.content); else renderMessageContent(content, message.content);
    article.append(content);
    if (message.role === "error" && message.failure) {
      // What the owner can do, and the task id to find the technical cause in logs/tareas.log.
      if (message.failure.action) article.append(el("p", message.failure.action, "failure-action"));
      if (message.failure.taskId) article.append(el("p", "Tarea " + String(message.failure.taskId).slice(0, 8) + (!message.failure.logged ? "" :
        message.failure.kind === "cancelled" ? " · quedó registrada en logs/tareas.log" : " · la causa técnica quedó en logs/tareas.log"), "failure-task"));
    }
    if (message.role === "user" && typeof message.original_task === "string" && message.original_task !== message.content) {
      const original = el("details", undefined, "message-original");
      original.append(el("summary", "Versión limpia enviada · ver original"), el("div", message.original_task, "original-content"));
      article.append(original);
    }
    if (message.attachments?.length) {
      const files = el("div", undefined, "message-attachments");
      files.append(...message.attachments.map(item => attachmentChip(item))); article.append(files);
    }
    if (message.role === "user" && message.references?.length) {
      const chats = el("div", undefined, "message-attachments message-references");
      chats.append(...message.references.map(item => referenceChip(item))); article.append(chats);
    }
    if (message.role === "assistant" && message.knowledge) article.append(knowledgeNote(message.knowledge));
    if (message.role === "assistant" && message.images?.length) {
      // Images ChatGPT made for this answer (0.1.34): kept in the project like an attachment; a click opens them full size.
      const gallery = el("div", undefined, "message-images");
      for (const image of message.images.slice(0, 4)) {
        const link = el("a"); link.href = image.content_url; link.target = "_blank"; link.rel = "noopener";
        const picture = el("img"); picture.src = image.content_url; picture.alt = message.image?.revised_prompt || image.name; picture.loading = "lazy";
        link.append(picture); gallery.append(link);
      }
      article.append(gallery);
    }
    if (message.role === "assistant" && message.actions?.length) article.append(elfActions(message));
    if (message.role === "assistant" && message.dobby_actions?.length) article.append(dobbyActionsCard(message));
    if (message.role === "assistant") {
      if (message.id) article.append(ratingRow(message));
      article.append(el("p", usageLine(message.usage), "message-usage"));
      const quota = el("p", messageQuotaLine(message.quota_usage, quotaRefreshPaused), "message-quota");
      quota.title = "Variación observada del contador durante esta acción. Es aproximada: puede incluir otros usos, retrasos y redondeo.";
      article.append(quota);
      if (message.quota_usage?.after_pending && quotaRefreshPaused) {
        const refresh = el("button", "Actualizar cuota", "text-button quota-refresh");
        refresh.title = "Revisar la lectura guardada, sin enviar otra consulta al modelo";
        refresh.onclick = scheduleQuotaRefresh; article.append(refresh);
      }
    }
    if (["user", "assistant"].includes(message.role) && typeof message.id === "string" && /:(user|assistant)$/.test(message.id)) article.append(citeButton(message));
    $("conversation").append(article);
  }
  markCurrentConversation(); updateMoveButton();
  if (viewport) { if (follow) scrollChatToBottom(); else viewport.scrollTop = previousTop; }
}
function markCurrentConversation() {
  document.querySelectorAll(".conversation-card").forEach(card => {
    card.setAttribute("aria-current", String(card.dataset.conversationId === conversationId));
  });
}
async function loadConversation(id = null, followBottom = true) {
  const project = projectId, version = viewVersion;
  const revision = ++conversationVersion; loadingConversation = true; updateSendState();
  try {
    const query = new URLSearchParams({project_id:project});
    if (id) query.set("conversation_id", id);
    const result = await api("/api/chat/history?" + query);
    if (version !== viewVersion || project !== projectId || revision !== conversationVersion) return false;
    const nextConversation=result.conversation_id || crypto.randomUUID();
    if(nextConversation!==conversationId)resetElfMode();
    conversationId = nextConversation;
    messages = result.items; renderConversation(); if (followBottom) scrollChatToBottom(); scheduleQuotaRefresh();
    rememberPlace(); renderWindowBar();
    return true;
  } finally {
    if (revision === conversationVersion) { loadingConversation = false; updateSendState(); }
  }
}
function setBusy(value) {
  busy = value;
  for (const id of ["project","new-project","new-chat","panel-new-chat","mode","provider","refresh-chat","message-cleanup","memory-mode","persona","study-mode"]) if ($(id)) $(id).disabled = value;
  $("send-label").textContent = value ? "Respondiendo…" : "Enviar";
  $("prepare").disabled = value || !$("task").value.trim();
  for (const check of $("note-choices").querySelectorAll("input")) check.disabled=value || $("memory-mode").value==="off";
  renderAttachments(); renderReferences(); updateMoveButton(); renderUpdateNotice();
  updateSendState();
}
function finishQuotaDecision(accepted) {
  const resolve = quotaDecision;
  if (!resolve) return;
  quotaDecision = null;
  $("quota-dialog").close(); resolve(accepted);
}
async function approveQuotaPlan(plan, request, offerAlternatives = false) {
  if (plan?.decision === "ready") return {};
  if (plan?.decision !== "confirmation_required" || !plan.confirmation_token) {
    throw new Error("No se pudo comprobar la cuota antes del envío. Vuelve a comprobar la conexión.");
  }
  const quota = plan.quota || {}, remaining = reportedNumber(quota.remaining_percent);
  const provider = plan.provider || "ChatGPT";
  $("quota-title").textContent = remaining === null ? "No se pudo comprobar la cuota" : "Queda poca cuota";
  $("quota-summary").textContent = remaining === null
    ? "Auto eligió " + provider + ", pero no hay un dato fiable de la cuota restante. ¿Quieres usarlo para este mensaje?"
    : "Auto eligió " + provider + ", pero queda " + percentText(remaining) + " % en uno de sus periodos. ¿Quieres usarlo para este mensaje?";
  const details = $("quota-details"); details.replaceChildren();
  details.append(el("p", modelName(plan.model, provider) + " · " + (effortNames[plan.effort] || plan.effort || "Auto")));
  for (const window of quota.windows || []) appendQuotaWindow(details, window);
  if (quota.checked_at) details.append(el("p", "Comprobado: " + localTime(quota.checked_at), "fine"));
  details.append(el("p", "Mensaje: " + request.task.slice(0, 500) + (request.task.length > 500 ? "…" : ""), "fine"));
  $("quota-quality-note").textContent = plan.quality_note || "Auto no encontró otra conexión con cuota suficiente; cambiar de modelo usa la misma cuota de esa cuenta.";
  // A second option the server checked for this same message. Choosing one changes only this send.
  const options = $("quota-alternatives"); options.replaceChildren();
  const alternatives = offerAlternatives && Array.isArray(plan.alternatives) ? plan.alternatives.filter(item =>
    ["ChatGPT","Claude","Gemini"].includes(item?.provider) && item.provider !== provider) : [];
  if (alternatives.length) {
    options.append(el("p", alternatives.length === 1 ? "Otra opción para este mensaje" : "Otras opciones para este mensaje", "quota-alternatives-title"));
    for (const item of alternatives) {
      const left = reportedNumber(item.remaining_percent);
      const button = el("button", "Usar " + item.provider + " · " + (item.model_name || item.model || "Auto"), "quota-alternative"); button.type = "button";
      button.append(el("small", left !== null ? "queda " + percentText(left) + " %" : item.quota_reported === false ? "no informa su cuota" : "cuota sin comprobar"));
      button.onclick = () => finishQuotaDecision({alternative:item});
      options.append(button);
    }
  }
  if (offerAlternatives) for (const item of Array.isArray(plan.unavailable) ? plan.unavailable : []) {
    if (typeof item?.reason === "string") options.append(el("p", item.reason, "fine"));
  }
  if (offerAlternatives && !alternatives.length) options.append(el("p", "No hay otra conexión que pueda atender este mensaje ahora.", "fine"));
  $("quota-confirm").textContent = "Usar " + provider + " de todos modos";
  const accepted = await new Promise(resolve => {
    quotaDecision = resolve;
    $("quota-dialog").showModal(); $("quota-cancel").focus({preventScroll:true});
  });
  if (accepted?.alternative) return {alternative:accepted.alternative};
  return accepted ? {confirmation_token:plan.confirmation_token} : null;
}
function restoreRequestDraft(base, files = [], chosen = []) {
  const sameDraft = !$("task").value || $("task").value === base.task;
  if (!$("task").value) $("task").value = base.task;
  if (sameDraft && !$("details").value) $("details").value = base.details;
  if (sameDraft && !attachments.length) { attachments = files; renderAttachments(); }
  if (sameDraft && !references.length && chosen.length) { references = chosen; renderReferences(); }
}
function thoughtBlock(text, label, open = false) {
  const details = el("details", undefined, "message-thought");
  details.open = open;
  details.append(el("summary", label), el("div", text, "thought-content"));
  return details;
}
function updatePending(id, reply) {
  // Patches the waiting block in place, so an expanded thought stays open while it grows.
  const pending = messages.find(message => message.id === "thinking-" + id);
  if (!pending) return;
  Object.assign(pending, {status:reply.status || pending.status, thought:reply.thought || pending.thought, seconds:reply.seconds ?? pending.seconds});
  const article = [...$("conversation").querySelectorAll(".pending")].find(node => node.dataset.pending === id);
  if (!article) return;
  article.querySelector(".pending-status").textContent = pending.status;
  article.querySelector(".pending-time").textContent = pending.seconds + " s";
  const details = article.querySelector(".message-thought");
  details.hidden = !pending.thought;
  details.querySelector(".thought-content").textContent = pending.thought;
  pending.elf = reply.elf || null;
  const stop = article.querySelector(".elf-stop"), question = article.querySelector(".elf-question");
  if (stop) stop.disabled = Boolean(pending.elf?.stopping) || mascot.stopping.has(id);
  if (!question) return;
  const permission = pending.elf?.permission || null;
  // Redrawn only when the question changes, so a press is never lost to a refresh.
  if ((question.dataset.permission || "") === (permission?.id || "")) return;
  if (permission) { renderElfQuestion(question, id, permission); if (isChatAtBottom()) scrollChatToBottom(); }
  else { question.replaceChildren(); question.hidden = true; delete question.dataset.permission; }
}
const elfKinds = {read:"Leer", list:"Ver carpeta", search:"Buscar", write:"Cambiar", command:"Comando", web:"Web", other:"Herramienta", computer:"Tu compu"};
const elfOutcomes = {allowed:"lectura libre", approved:"aprobado por ti", declined:"dijiste que no", unanswered:"sin respuesta a tiempo",
  stopped:"detenido", protected:"protegido: no se permite", refused:"no admitido", computer:"en tu computadora", asked:"esperando tu permiso"};
function renderElfQuestion(box, id, permission) {
  // Built with text nodes only: a path, a command or a file's content is never read as HTML.
  box.replaceChildren(); box.hidden = false; box.dataset.permission = permission.id;
  const who = permission.provider && permission.kind !== "computer" ? permission.provider + " quiere: " : "";
  box.append(el("p", (permission.kind === "computer" ? "🖱️ " : "") + who + permission.title, "elf-title"));
  if (permission.note) box.append(el("p", "Para: " + permission.note, "elf-note"));
  if (permission.command) {
    const pre = el("pre", undefined, "elf-command"); pre.append(el("code", permission.command)); box.append(pre);
  } else if (permission.target) box.append(el("p", permission.target, "elf-target"));
  if (permission.kind === "write" && permission.inside === false) box.append(el("p", "Este archivo está fuera de la carpeta de DOBBY.", "elf-warning"));
  if (permission.diff?.length) {
    const diff = el("div", undefined, "elf-diff");
    diff.setAttribute("role", "group"); diff.setAttribute("aria-label", "Cambio propuesto");
    for (const row of permission.diff) {
      const line = el("div", (row.mark === "@" ? "" : row.mark + " ") + row.text, "elf-line " + ({"+":"added", "-":"removed", "@":"hunk"}[row.mark] || "same"));
      diff.append(line);
    }
    if (permission.diff_cut) diff.append(el("div", "… el cambio sigue; se muestra el principio.", "elf-line hunk"));
    box.append(diff);
  }
  if (permission.warning) box.append(el("p", permission.warning, "elf-warning"));
  const actions = el("div", undefined, "elf-actions");
  // 0.1.83: Computer Use brings its own options (Permitir, Permitir en esta tarea…); DOBBY adds «No» and «No, y detener».
  const choices = permission.options?.length ? permission.options.map((option, index) => [option.id, option.label, index === 0 ? "primary" : ""]) : [["allow", "Permitir", "primary"]];
  if (permission.folder) choices.push(["allow_folder", "Permitir leer esta carpeta en esta conversación", ""]);
  choices.push(["deny", "No", ""], ["stop", "No, y detener", ""]);
  for (const [choice, label, kind] of choices) {
    const button = el("button", label, kind || "secondary");
    button.type = "button";
    if (choice === "allow_folder") button.title = permission.folder;
    button.onclick = () => decideElf(id, permission.id, choice, box);
    actions.append(button);
  }
  box.append(actions);
}
async function decideElf(id, permissionId, choice, box) {
  for (const button of box.querySelectorAll("button")) button.disabled = true;
  try {
    const reply = await api("/api/elf/decision", {request_id:id, permission_id:permissionId, choice});
    if (reply.accepted) { box.replaceChildren(); box.hidden = true; }
    else toast("Esa pregunta ya no estaba esperando respuesta.");
  } catch (error) {
    for (const button of box.querySelectorAll("button")) button.disabled = false;
    toast(error.message);
  }
}
async function stopChat(id, button) {
  button.disabled = true;
  try {
    await api("/api/chat/stop", {request_id:id}); status("Deteniendo…", "loading");
    // Whatever arrives after «Detener» ends this task as cancelled, never as a success.
    if (mascot.tasks.has(id)) mascot.stopping.add(id);
  }
  catch (error) { button.disabled = false; toast(error.message); }
}
function elfActions(message) {
  // What «free mode» did in this answer, as recorded by DOBBY and not as told by the AI.
  const details = el("details", undefined, "elf-record");
  const done = message.actions.filter(item => (item.outcome === "approved" || item.outcome === "allowed") && item.ok!==false).length;
  details.append(el("summary", "Acciones · " + message.actions.length + (done === message.actions.length ? "" : " · " + (message.actions.length - done) + " no hechas")));
  const list = el("ul");
  for (const item of message.actions) {
    const row = el("li", undefined, "elf-row " + item.outcome);
    const failed = item.ok === false && (item.outcome === "approved" || item.outcome === "allowed");
    const detail=el("details",undefined,"elf-action-detail"), summary=el("summary");
    const target=String(item.target || ""), short=target.split(/[\\/]/).filter(Boolean).at(-1) || target;
    summary.append(el("span",elfKinds[item.kind] || item.tool,"elf-kind"),el("span",short,"elf-what"),
      el("span",(item.outcome==="allowed" && item.kind==="write" ? "cambio reversible permitido" : elfOutcomes[item.outcome] || item.outcome)+(failed ? " · la herramienta falló" : ""),"elf-outcome"));
    detail.append(summary,el("p",item.tool+" · "+target,"elf-action-path"));
    if(failed)detail.append(el("p",item.error || "Esta respuesta antigua no guardó el motivo del fallo.","elf-action-error"));
    row.append(detail);
    list.append(row);
  }
  details.append(list);
  if (message.undo?.available) {
    const undo = el("button", "Deshacer los cambios de archivos", "secondary elf-undo");
    undo.type = "button";
    undo.title = "Devuelve cada archivo cambiado en esta respuesta a como estaba. Lo que hizo un comando no se deshace.";
    undo.onclick = () => undoElf(message, undo);
    details.append(undo);
  } else if (message.undo?.done) {
    const skipped = message.undo.skipped?.length ? " No se tocaron " + message.undo.skipped.length + " que cambiaron después." : "";
    details.append(el("p", "Cambios deshechos: " + (message.undo.restored ?? 0) + " archivo(s)." + skipped, "elf-undone"));
  }
  return details;
}
// Acciones de DOBBY: what the AI asked the app to do, with its real state as recorded by DOBBY.
const dobbyActionText = {
  pendiente_linkedin:{proposed:"Esperando tu respuesta", done:"Añadido a tus pendientes de LinkedIn", declined:"Dijiste que no",
    undone:"Quitado de tus pendientes", failed:"No se pudo añadir", go:"Añadir a pendientes", again:"Volver a añadir"},
  memoria:{proposed:"Esperando tu confirmación", done:"Guardada en memoria", declined:"Dijiste que no", undone:"Memoria borrada",
    failed:"No se pudo guardar", go:"Guardar en memoria", again:"Volver a guardar"},
  avance:{proposed:"Esperando tu respuesta", done:"Añadido a los avances del mes", declined:"Dijiste que no", undone:"Quitado de los avances",
    failed:"No se pudo añadir", go:"Añadir a avances", again:"Volver a añadir"},
  nota_proyecto:{proposed:"Esperando tu confirmación", done:"Guardada en el proyecto", declined:"Dijiste que no", undone:"Nota borrada",
    failed:"No se pudo guardar", go:"Guardar en el proyecto", again:"Volver a guardar"}};
const memoryCategoryNames = {trabajo:"Trabajo", escuela:"Escuela", vida_personal:"Vida personal", proyectos:"Proyectos", otros:"Otros"};
function dobbyActionsCard(message, act = actDobby) {
  const box = el("section", undefined, "dobby-actions");
  box.setAttribute("aria-label", "Acciones de DOBBY");
  for (const action of message.dobby_actions) {
    if (action.kind === "pasar_a") { box.append(handoffCard(message, action, act)); continue; }
    const card = el("div", undefined, "dobby-action " + action.status);
    const words = dobbyActionText[action.kind];
    const head = el("div", undefined, "dobby-action-head");
    head.append(el("span", action.label || "Acción de DOBBY", "dobby-action-kind"));
    let state = action.status === "invalid" ? "La IA pidió algo que DOBBY no entiende" : words?.[action.status] || action.status;
    if (action.status === "done" && action.existing) state = "Añadido al tema que ya tenías";
    if (action.status === "done" && action.auto) state += " · {{free_mode}}";
    head.append(el("span", state, "dobby-action-state"));
    card.append(head);
    if (action.title) card.append(el("p", action.title, "dobby-action-title"));
    if (action.kind === "memoria") card.append(el("p", (action.scope === "global" ? "General" : "Este proyecto") + " · " + (memoryCategoryNames[action.category] || "Otros"), "dobby-action-where"));
    if (action.kind === "nota_proyecto") card.append(el("p", "Proyecto: " + action.project, "dobby-action-where"));
    if (action.kind === "avance") card.append(el("p", "Empleo → Revisión de proyectos · avances de este mes", "dobby-action-where"));
    if (action.source) card.append(el("p", "De: " + action.source, "dobby-action-where"));
    if (action.files?.length) {
      // The files of the message travel with the topic and become the draft's material.
      const files = el("div", undefined, "dobby-action-files");
      for (const name of action.files) files.append(attachmentChip({name, size:0, kind:/\.(png|jpe?g)$/i.test(name) ? "image" : "text"}));
      card.append(el("p", "Guardados con el tema; pasan al material del borrador:", "dobby-action-where"), files);
    }
    for (const note of action.notes || []) card.append(el("p", note, "dobby-action-error"));
    if (action.body) {
      const body = el("details", undefined, "dobby-action-body");
      body.append(el("summary", action.kind === "pendiente_linkedin" ? "Ver resumen" : "Ver contenido"), el("p", action.body));
      card.append(body);
    }
    if (action.message) card.append(el("p", action.message, "dobby-action-error"));
    const buttons = el("div", undefined, "dobby-action-buttons");
    const button = (label, choice, kind = "secondary") => {
      const item = el("button", label, kind); item.type = "button";
      item.onclick = () => act(message, action, choice, card);
      buttons.append(item);
    };
    if (words && ["proposed", "failed"].includes(action.status)) { button(action.status === "failed" ? "Reintentar" : words.go, "do", "primary"); button("No", "no"); }
    else if (words && action.status === "done") button("Deshacer", "undo");
    else if (words && ["declined", "undone"].includes(action.status)) button(words.again, "do");
    if (buttons.children.length) card.append(buttons);
    box.append(card);
  }
  return box;
}
// 0.1.82: «Pasar a otra IA». The AI that answered saw that another one does it better; with the owner's click DOBBY sends
// the job as a new message of this chat to that AI (with the files of his message), or, outside DOBBY, gives it to copy.
function askedBefore(message) {
  const index = messages.indexOf(message);
  return index > 0 ? messages.slice(0, index).reverse().find(item => item.role === "user") || null : null;
}
function handoffCard(message, action, act) {
  const outside = action.where === "app", waiting = ["proposed", "failed", "declined"].includes(action.status);
  const card = el("div", undefined, "dobby-action handoff " + action.status), head = el("div", undefined, "dobby-action-head");
  const state = action.status === "invalid" ? "No se puede pasar" : action.status === "done" ? (outside ? "Copiado" : "Mandado: su respuesta está abajo")
    : action.status === "declined" ? "Dijiste que no" : action.status === "failed" ? "No se pudo mandar" : "Esperando tu permiso";
  head.append(el("span", (outside ? "Para la app de " : "Pasar a ") + (action.to || "otra IA"), "dobby-action-kind"), el("span", state, "dobby-action-state"));
  card.append(head);
  if (action.why) card.append(el("p", action.why, "dobby-action-title"));
  if (action.note) card.append(el("p", action.note, "dobby-action-where"));
  if (action.message) card.append(el("p", action.message, "dobby-action-error"));
  const files = !outside ? (askedBefore(message)?.attachments || []).filter(item => item.id) : [];
  if (files.length && waiting) card.append(el("p", "Van también " + (files.length === 1 ? "tu archivo: " : "tus " + files.length + " archivos: ") + files.map(item => item.name).join(", "), "dobby-action-where"));
  if (action.body) {
    const body = el("details", undefined, "dobby-action-body");
    body.append(el("summary", "Ver el mensaje para " + action.to), el("p", action.body));
    card.append(body);
  }
  const buttons = el("div", undefined, "dobby-action-buttons");
  if (waiting && !outside) {
    const send = el("button", "Mandar a " + action.to, "primary"); send.type = "button";
    send.onclick = () => sendHandoff(message, action, card);
    buttons.append(send);
  }
  if (outside && action.status !== "invalid") {
    const copy = el("button", action.status === "done" ? "Copiar otra vez" : "Copiar mensaje", waiting ? "primary" : "secondary"); copy.type = "button";
    copy.onclick = async () => {
      try { await navigator.clipboard.writeText(action.body); } catch { toast("No se pudo copiar; ábrelo en «Ver el mensaje» y cópialo a mano."); return; }
      toast("Copiado: pégalo en " + action.to + ".");
      if (waiting) act(message, action, "do", card);
    };
    buttons.append(copy);
    if (action.app) { const open = el("a", "Abrir " + action.to + " ↗", "text-button"); open.href = action.app; open.target = "_blank"; open.rel = "noopener"; buttons.append(open); }
  }
  if (["proposed", "failed"].includes(action.status)) {
    const no = el("button", "No", "secondary"); no.type = "button"; no.onclick = () => act(message, action, "no", card); buttons.append(no);
  }
  if (buttons.children.length) card.append(buttons);
  return card;
}
async function sendHandoff(message, action, card) {
  if (busy || uploading || loadingConversation) { toast("Espera a que termine lo que está en curso."); return; }
  const requestId = String(message.id || "").replace(/:assistant$/, ""), asked = askedBefore(message), id = crypto.randomUUID();
  const files = (asked?.attachments || []).filter(item => item.id);
  const request = {...draftForSend(), task:action.body, details:"", provider:action.to, model:"Automático", effort:"Automático", id,
    handoff:{request_id:requestId, action_id:action.id}};
  for (const name of ["attachment_ids", "references", "budget_percent", "original_task"]) delete request[name];
  if (files.length) request.attachment_ids = files.map(item => item.id);
  for (const item of card.querySelectorAll("button")) item.disabled = true;
  setBusy(true); taskStarted(id, "chat");
  let outcome = "cancelled", stopProgress = () => {}, shown = false;
  try {
    status("Preparando el mensaje para " + action.to + "…", "loading");
    stopProgress = watchProgress(id);
    let approval = await approveQuotaPlan(await api("/api/chat/plan", request), request);
    if (!approval) { status("No se le mandó a " + action.to + "."); return; }
    messages = messages.filter(item => item.role !== "error");
    messages.push({id:"pending-" + id, role:"user", content:action.body, attachments:files, handoff:{from:message.provider || "", to:action.to, why:action.why || ""}},
      {id:"thinking-" + id, role:"pending", status:"Enviando a " + action.to + "…", thought:"", seconds:0});
    shown = true; renderConversation(); scrollChatToBottom();
    let result;
    for (let attempt = 0; ; attempt++) {
      status("Esperando a " + action.to + "…", "loading");
      try { result = await api("/api/chat", {...request, ...approval}); break; }
      catch (error) {
        if (error.code !== "quota_confirmation_required" || !error.plan || attempt >= 2) throw error;
        approval = await approveQuotaPlan(error.plan, request);
        if (!approval) throw new Error("No se le mandó a " + action.to + ": no confirmaste la cuota.");
      }
    }
    outcome = "ok";
    await loadConversation(result.conversation_id || conversationId, false);
    status(); scheduleQuotaRefresh(); refreshUsage(true);
    loadHistory().catch(() => {});
  } catch (error) {
    if (shown) messages = messages.filter(item => item.id !== "pending-" + id && item.id !== "thinking-" + id);
    outcome = describeFailure(error).kind === "cancelled" ? "cancelled" : "error";
    renderConversation(); status(failureLine(error), outcome === "cancelled" ? "" : "error");
  } finally {
    stopProgress(); taskEnded(id, outcome); setBusy(false);
  }
}
async function actDobby(message, action, choice, card) {
  const requestId = String(message.id || "").replace(/:assistant$/, "");
  for (const item of card.querySelectorAll("button")) item.disabled = true;
  try {
    const reply = await api("/api/dobby/action", {request_id:requestId, action_id:action.id, choice});
    message.dobby_actions = reply.actions || message.dobby_actions;
    renderConversation();
    if (action.kind === "pendiente_linkedin" && jobs) refreshJobs().catch(() => {});
    if (action.kind === "memoria") refreshNotes().catch(() => {});
  } catch (error) {
    for (const item of card.querySelectorAll("button")) item.disabled = false;
    toast(error.message);
  }
}
async function undoElf(message, button) {
  const requestId = String(message.id || "").replace(/:assistant$/, "");
  button.disabled = true;
  try {
    const report = await api("/api/elf/undo", {request_id:requestId});
    if (report.message) toast(report.message);
    else toast("Deshecho: " + report.restored.length + " archivo(s)." + (report.skipped.length ? " " + report.skipped.length + " cambiaron después y no se tocaron." : ""));
    await loadConversation(conversationId, false);
  } catch (error) { button.disabled = false; toast(error.message); }
}
function watchProgress(id) {
  // The server reports what it is doing; a missed reading only leaves the last status up.
  let active = true;
  const read = async () => {
    if (!active) return;
    try {
      const reply = await api("/api/chat/progress?id=" + encodeURIComponent(id));
      if (active && reply.status) { status(reply.status, "loading"); updatePending(id, reply); }
    } catch {}
    if (active) setTimeout(read, 600);
  };
  setTimeout(read, 300);
  return () => { active = false; };
}
async function sendMessage() {
  const next = await sendMessageOnce();
  // the owner picked the second option in the low-quota notice: the same draft goes there, this once.
  if (!next?.alternative || $("task").value !== next.task) return;
  sendOverride = {provider:next.alternative.provider, model:"Automático", effort:"Automático"};
  // The text was already reviewed; the same decision applies to this resend.
  if (next.reviewChoice) cleanupReviewed = {key:cleanupKey(draftForSend()), choice:next.reviewChoice};
  try { await sendMessageOnce(); } finally { sendOverride = null; }
}
async function sendMessageOnce() {
  if (busy || uploading || loadingConversation || (!$("task").value.trim() && !attachments.length && !references.length)) return;
  // «/dobby» (or «/pet», as in ChatGPT) puts Dobby in the corner instead of sending a message.
  if (["/dobby", "/pet"].includes($("task").value.trim().toLowerCase()) && !attachments.length) {
    $("task").value = ""; invalidate(); await setDobbyPlace("corner"); return;
  }
  if(elfMode() && !validElfGrant()){requestElfActivation();return;}
  if (possibleMemoryIntent($("task").value) && memoryHandled?.key !== memoryCommandKey() && await handleMemoryIntent()) return;
  if (!chatReady()) {
    const notice = memoryHandled?.key === memoryCommandKey() ? memoryHandled.notice + " " : "";
    status(notice + (supportsChat() ? configLoading ? "Espera a que termine la comprobación de " + selectedConnection() + "." : connectionConfig(selectedConnection())?.message || "Comprueba la conexión de " + selectedConnection() + " antes de enviar." : "Ese destino todavía no está conectado. Elige ChatGPT, Claude, Gemini o Auto."), "error");
    return;
  }
  conversationId ||= crypto.randomUUID();
  const draft = draftForSend(), draftKey = cleanupKey(draft);
  let retry = null, failure = "", reviewChoice = null;
  let base = draft, id, stopProgress = () => {};
  // How the mascot's task ends (0.1.52): until the answer arrives, leaving early counts as cancelled.
  let outcome = "cancelled";
  const sentAttachments = [...attachments], sentReferences = [...references];
  setBusy(true);
  let staged = false;
  try {
    const choice = await reviewMessage(draft, draftKey);
    if (cleanupKey(draftForSend()) !== draftKey) {
      status("El borrador cambió durante la revisión. Pulsa Enviar para revisar la versión actual."); return;
    }
    if (choice === null) { status("No se envió el mensaje. Conservas tu borrador."); return; }
    reviewChoice = choice;
    base = {...draft, ...choice};
    const fingerprint = chatDraftKey(base);
    id = pendingChat?.fingerprint === fingerprint ? pendingChat.id : crypto.randomUUID();
    const request = {...base, id};
    taskStarted(id, "chat");
    status("Preparando envío…", "loading");
    stopProgress = watchProgress(id);
    $("send-label").textContent = "Comprobando…";
    let approval = await approveQuotaPlan(await api("/api/chat/plan", request), request, !sendOverride);
    if (!approval) { status("Tarea cancelada: no se envió el mensaje. Conservas tu borrador."); return; }
    if (approval.alternative) {
      // Nothing was sent yet; sendMessage repeats this draft with the chosen connection.
      outcome = "handoff";
      status("Cambiando a " + approval.alternative.provider + " para este mensaje…", "loading");
      return {alternative:approval.alternative, reviewChoice, task:draft.task};
    }
    if (cleanupKey(draftForSend()) !== draftKey) {
      status("El borrador cambió durante la revisión. Pulsa Enviar para revisar la versión actual."); return;
    }
    ++conversationVersion; pendingChat = {fingerprint,id,elf:base.persona==="elfo"}; staged = true;
    $("context-options").open = false;
    if ($("context-toggle")) $("context-toggle").setAttribute("aria-expanded", "false");
    messages = messages.filter(m => m.role !== "error");
    messages.push({id:"pending-" + id, role:"user", content:base.task, original_task:base.original_task, attachments:sentAttachments, references:sentReferences},
      {id:"thinking-" + id, role:"pending", status:"Enviando…", thought:"", seconds:0}); renderConversation(); scrollChatToBottom();
    attachments = []; renderAttachments(); references = []; renderReferences();
    $("task").value = ""; $("details").value = ""; invalidate();
    if ($("budget")) { $("budget").value = "0"; showBudget(); }  // The cap was for that message only.
    let result;
    for (let attempt = 0; ; attempt++) {
      status("Esperando respuesta…", "loading"); $("send-label").textContent = "Respondiendo…";
      try { result = await api("/api/chat", {...request, ...approval}); break; }
      catch (error) {
        if (error.code !== "quota_confirmation_required" || !error.plan) throw error;
        if (attempt >= 2) throw new Error("La configuración o la cuota cambió varias veces. Revisa la conexión y vuelve a enviar.");
        status("La cuota o la configuración cambió. Esperando tu decisión…", "loading");
        $("send-label").textContent = "Confirmación…";
        approval = await approveQuotaPlan(error.plan, request);
        if (!approval) {
          pendingChat = null;
          restoreRequestDraft(draft, sentAttachments, sentReferences);
          // Keep the original text visible if a new draft was typed meanwhile.
          messages = messages.filter(m => m.id !== "thinking-" + id && (m.id !== "pending-" + id || $("task").value !== draft.task));
          const unsent = messages.find(m => m.id === "pending-" + id);
          if (unsent) { unsent.id = "unsent-" + id; unsent.unsent = true; }
          renderConversation(); status("Tarea cancelada: no se envió este intento. Conservas tu borrador."); return;
        }
      }
    }
    if (typeof result.answer !== "string" || !result.answer.trim()) throw new Error("La conexión no devolvió una respuesta de texto.");
    outcome = "ok";
    try { await loadConversation(result.conversation_id, false); }
    catch {
      messages = messages.filter(m => m.id !== "pending-" + id && m.id !== "thinking-" + id);
      messages.push({role:"user",content:base.task,original_task:base.original_task,attachments:sentAttachments}, {id:result.id ? result.id + ":assistant" : undefined,role:"assistant",content:result.answer,provider:result.provider || (base.provider === "Automático" ? "ChatGPT" : base.provider),model:result.model,effort:result.effort,usage:result.usage,quota_usage:result.quota_usage,routing:result.routing,configuration:result.configuration,memory:result.memory,thought:result.thought,response_seconds:result.response_seconds,persona:result.persona,custom_mode:result.custom_mode,actions:result.actions,undo:result.undo,dobby_actions:result.dobby_actions,imported_chats:result.imported_chats,web:result.web,image:result.image,images:result.images});
      renderConversation();
    }
    pendingChat = null; memoryHandled = null; cleanupReviewed = null; status(); scheduleQuotaRefresh();
    markSeen({conversation_id:result.conversation_id || conversationId});  // Read here: not «listo» in the corner.
    loadHistory().catch(() => toast("La respuesta llegó; no se pudo actualizar la lista del historial."));
    refreshUsage(true);
  } catch (error) {
    messages = messages.filter(m => m.id !== "pending-" + id && m.id !== "thinking-" + id);
    // What failed and what to do; the task id matches the line in logs/tareas.log (0.1.52).
    const failed = describeFailure(error), taskId = error.taskId || id;
    outcome = failed.kind === "cancelled" ? "cancelled" : "error";
    const message = failureLine(error);
    if (outcome === "error") globalThis.console?.warn?.("DOBBY · falló la tarea", taskId, error);
    if (staged) messages.push({role:"error", content:failed.detail || failed.title, failure:{...failed, taskId, logged:Boolean(error.taskId)}});
    renderConversation();
    if (error.code === "claude_model_needs_credits") {
      const refused = chatConfig.models?.find(item => item.id === draft.model);
      if (refused) showCreditsNotice(refused);
      refreshChatConfig().catch(() => {});
    }
    if (error.status && error.status !== 409) pendingChat = null;
    restoreRequestDraft(draft, sentAttachments);
    if(error.code==="elf_access_expired"){resetElfMode();invalidate();}
    status(message, outcome === "cancelled" ? "" : "error");
    if (error.retry && !sendOverride) { retry = error.retry; failure = failed.detail || message; }
  } finally {
    stopProgress();
    // An answer that arrives after «Detener» (free mode) still shows what was done, but the task was cancelled.
    if (id && taskEnded(id, outcome) === "cancelled" && outcome === "ok") status("Tarea cancelada: lo que alcanzó a hacer está en la respuesta y en Acciones.");
    setBusy(false); resizeTask(); $("task").focus({preventScroll:true});
  }
  if (retry) await offerRetry(retry, failure, draft.task);
}
// Top selector (0.1.49): «Sin proyecto» first, then starred projects (or the first ones if none is starred) and the
// one in use; at the end «Ver todos los proyectos…» (opens Chats with every project) and «Nuevo proyecto…».
// 0.1.70: Chats y proyectos in one panel. "home": your projects, then the chats without a project; a number: that
// project's page, with its chats or its instructions and files (chatsSegment). var: read by tab() early.
var chatsView = "home", chatsSegment = "chats", chatsWant = null;
function projectName(id) { const item = (state?.projects || []).find(project => project.id === Number(id)); return item ? item.name : "Proyecto"; }
// 0.1.75: projects inside projects (Maestría › one per class). path = «Maestría › Estadística», depth 0 at the top.
const MAX_PROJECT_DEPTH = 3;
function projectPath(id) { const item = (state?.projects || []).find(project => project.id === Number(id)); return item ? item.path || item.name : "Proyecto"; }
function childProjects(id) { return (state?.projects || []).filter(project => project.kind !== "general" && project.parent_id === id).sort((a, b) => (b.pinned ? 1 : 0) - (a.pinned ? 1 : 0) || a.id - b.id); }
function projectHeight(id) { const below = childProjects(id); return 1 + (below.length ? Math.max(...below.map(child => projectHeight(child.id))) : 0); }
// Where a project can go: «Arriba de todo» or inside a project with room, never inside itself or its own.
function parentOptions(select, current, moving = null) {
  const height = moving ? projectHeight(moving) : 1, inside = new Set();
  if (moving) { const walk = id => { inside.add(id); childProjects(id).forEach(child => walk(child.id)); }; walk(moving); }
  const option = (value, label) => { const item = el("option", label); item.value = value; return item; };
  const places = (state?.projects || []).filter(project => project.kind !== "general" && !inside.has(project.id) && (project.depth || 0) + 1 + height <= MAX_PROJECT_DEPTH)
    .sort((a, b) => (a.path || a.name).localeCompare(b.path || b.name, "es"));
  select.replaceChildren(option("", "Arriba de todo (no va dentro de otro)"), ...places.map(project => option(String(project.id), project.path || project.name)));
  select.value = current ? String(current) : "";
}
function projectRow(project) {
  const row = el("div", undefined, "chats-project" + (project.id === projectId ? " current" : ""));
  const open = el("button", undefined, "chats-project-open"); open.type = "button";
  open.append(svgIcon("icon-folder"), el("span", project.name, "chats-project-name"));
  if (project.id === projectId) open.append(el("span", "En uso", "chats-project-badge"));
  const inside = childProjects(project.id).length;
  if (inside) open.append(el("span", inside === 1 ? "1 dentro" : inside + " dentro", "chats-project-badge chats-project-inside"));
  if (project.goal) open.append(el("span", project.goal, "chats-project-goal"));
  open.title = "Abrir " + project.name + ": sus chats, instrucciones y archivos" + (inside ? " y lo que tiene dentro" : "");
  open.onclick = guard(() => openProjectPage(project.id));
  row.append(open, starButton(project));
  return row;
}
function generalProject() { return (state?.projects || []).find(project => project.kind === "general") || null; }
function populateProjects(current = projectId) {
  const all = state?.projects || [], general = generalProject(), real = all.filter(project => project.kind !== "general");
  const starred = real.filter(project => project.pinned);
  const shown = [...(general ? [general] : []), ...(starred.length ? starred : real.slice(0, 6))];
  const active = all.find(project => project.id === Number(current));
  if (active && !shown.includes(active)) shown.push(active);
  const option = (value, label, disabled = false) => { const item = el("option", label); item.value = String(value); item.disabled = disabled; return item; };
  $("project").replaceChildren(...shown.map(project => option(project.id, project.kind === "general" ? "Sin proyecto" : (project.pinned ? "★ " : "") + (project.path || project.name))),
    option("", "──────────", true), option("__all__", "Ver todos los proyectos…"), option("__new__", "＋ Nuevo proyecto…"));
  if (active) $("project").value = String(active.id);
}
async function useProject(id) {
  if (Number(id) === projectId) return true;
  populateProjects(Number(id)); $("project").value = String(id);
  await loadProject(false);
  return projectId === Number(id);
}
async function chooseProject() {
  const value = $("project").value;
  if (value === "__new__" || value === "__all__") {
    $("project").value = String(projectId);
    if (value === "__new__") openProjectDialog();
    else await openChatsHome();
    return;
  }
  // Entering a project starts a new chat linked to it; its earlier chats are in Chats.
  await loadProject(false);
}
async function pinProject(project, pinned) {
  await api("/api/projects/pin", {id:project.id, pinned});
  project.pinned = pinned ? 1 : 0; populateProjects(); await loadHistory();
}
function viewedProject() {
  const id = Number(chatsView);
  return Number.isInteger(id) ? (state?.projects || []).find(project => project.id === id && project.kind !== "general") || null : null;
}
function starButton(project) {
  const star = el("button", project.pinned ? "★" : "☆", "chats-project-star" + (project.pinned ? " on" : "")); star.type = "button";
  star.setAttribute("aria-pressed", String(Boolean(project.pinned)));
  star.setAttribute("aria-label", (project.pinned ? "Quitar de destacados: " : "Destacar: ") + project.name);
  star.title = project.pinned ? "Quitar de destacados (deja de salir arriba)" : "Destacar: sale en el selector de arriba";
  star.onclick = guard(() => pinProject(project, !project.pinned));
  return star;
}
function chatsHome() {
  // First your projects (to go into one or create one), then the chats that have no project.
  const head = el("div", undefined, "chats-head");
  const title = el("div", undefined, "chats-section-head"), create = el("button", "＋ Nuevo proyecto", "text-button chats-new-project");
  create.type = "button"; create.onclick = () => openProjectDialog();
  title.append(el("h3", "Proyectos"), create); head.append(title);
  const projects = (state?.projects || []).filter(project => project.kind !== "general" && !project.parent_id)
    .sort((a, b) => (b.pinned ? 1 : 0) - (a.pinned ? 1 : 0) || a.id - b.id);
  const list = el("div", undefined, "chats-projects"); list.setAttribute("aria-label", "Proyectos");
  for (const project of projects) list.append(projectRow(project));
  if (!projects.length) list.append(el("p", "Todavía no tienes proyectos. Crea uno para darle instrucciones y archivos y juntar ahí sus chats.", "fine"));
  head.append(list, el("h3", "Chats sin proyecto", "history-label"));
  return head;
}
function projectHead(project) {
  const head = el("div", undefined, "chats-head project-head");
  const parent = project.parent_id ? (state?.projects || []).find(item => item.id === project.parent_id) : null;
  const back = el("button", parent ? "‹ " + parent.name : "‹ Proyectos y chats", "link-button chats-back"); back.type = "button";
  back.onclick = guard(() => parent ? openProjectPage(parent.id) : openChatsHome());
  const title = el("div", undefined, "project-head-title");
  title.append(svgIcon("icon-folder"), el("h3", project.name), starButton(project));
  if (project.id === projectId) title.append(el("span", "En uso", "chats-project-badge"));
  const start = el("button", "＋ Nuevo chat en este proyecto", "primary project-new-chat"); start.type = "button";
  start.title = "Un chat nuevo que usa las instrucciones y archivos de " + project.name;
  start.onclick = guard(() => newChatIn(project.id));
  const segments = el("div", undefined, "project-segments"); segments.setAttribute("role", "group"); segments.setAttribute("aria-label", "Partes del proyecto");
  for (const [value, label] of [["chats", "Chats"], ["knowledge", "Instrucciones y archivos"]]) {
    const button = el("button", label, "project-segment"); button.type = "button";
    button.setAttribute("aria-pressed", String(chatsSegment === value));
    button.onclick = guard(async () => { chatsSegment = value; await loadHistory(); });
    segments.append(button);
  }
  head.append(back);
  if (parent) head.append(el("p", (project.path || "").split(" › ").slice(0, -1).join(" › ") + " ›", "fine project-head-path"));
  head.append(title);
  if (project.goal) head.append(el("p", project.goal, "project-head-goal"));
  head.append(projectModeRow(project), start, segments);
  if (chatsSegment === "chats") head.append(projectsInside(project));
  return head;
}
function projectModeRow(project) {
  const row = el("div", undefined, "project-mode"), select = el("select"), id = "project-mode-" + project.id;
  const label = el("label", "Al entrar empieza en", "fine"); label.htmlFor = id; select.id = id;
  const parent = project.parent_id ? (state?.projects || []).find(item => item.id === project.parent_id) : null;
  const option = (value, text) => { const item = el("option", text); item.value = value; return item; };
  select.replaceChildren(option("", parent ? "Igual que «" + parent.name + "» (" + modeLabel(parent.start_mode || "") + ")" : "Normal"),
    ...customModes().map(mode => option("mode:" + mode.id, modeLabel("mode:" + mode.id))));
  select.value = project.default_mode && customModes().some(mode => "mode:" + mode.id === project.default_mode) ? project.default_mode : "";
  select.title = "El modo que se elige solo al entrar a " + project.name + (childProjects(project.id).length ? " (y a lo que tiene dentro, si no tiene uno suyo)" : "") + ". Lo cambias cuando quieras abajo del chat.";
  select.onchange = guard(async () => {
    const result = await api("/api/projects/mode", {id:project.id, mode:select.value});
    state = await api("/api/state");
    if (projectId === project.id) applyStartMode();
    toast("«" + project.name + "» empieza en " + modeLabel(result.start_mode) + ".");
    await loadHistory();
  });
  row.append(label, select);
  return row;
}
function modesSettings() {
  // Ajustes → Modos (0.1.75): your modes, in your words.
  const section = el("section", undefined, "settings-section"); section.id = "modes-settings";
  section.append(el("h3", "Tus modos"), el("p", "Un modo es cómo quieres que te contesten. Sale abajo del chat, en «Modo de DOBBY», junto a Normal y {{free_mode}}. "
    + "Con uno elegido, sus reglas van en cada mensaje y mandan sobre la forma de siempre; cámbialo cuando quieras, también a mitad de un chat. "
    + "Cada proyecto puede empezar en uno (en su página: «Al entrar empieza en»), y lo que tiene dentro lo sigue.", "fine"));
  // 0.1.82: groups, like Grok (Estudio: Aprender y Harto; Fitness/Salud…). In the bar you pick the group and switch its modes with the buttons beside it.
  const groups = el("div", undefined, "mode-groups");
  groups.append(el("h4", "Grupos"), el("p", "Junta tus modos por tema, por ejemplo 📚 Estudio (Aprender y Harto) o 💪 Fitness/Salud. "
    + "En la barrita del chat eliges el grupo y, al lado, cambias entre sus modos con un clic.", "fine"));
  const groupRow = (group = null) => {
    const row = el("div", undefined, "mode-group-row" + (group ? "" : " new")), icon = el("input"), name = el("input"), save = el("button", group ? "Guardar" : "Crear grupo", group ? "text-button" : "primary");
    icon.maxLength = 8; icon.value = group?.icon || ""; icon.placeholder = "🙂"; icon.className = "mode-icon-input"; icon.setAttribute("aria-label", "Icono del grupo");
    name.maxLength = 30; name.value = group?.name || ""; name.placeholder = group ? "" : "Grupo nuevo, por ejemplo Fitness/Salud"; name.setAttribute("aria-label", group ? "Nombre del grupo " + group.name : "Nombre del grupo nuevo");
    save.type = "button";
    save.onclick = guard(async () => {
      const saved = await api("/api/modes/group", {...(group ? {id:group.id} : {}), name:name.value, icon:icon.value});
      state = await api("/api/state"); renderPersonaOptions(); renderSettings();
      toast(group ? "Grupo «" + saved.name + "» guardado." : "Grupo «" + saved.name + "» creado: ahora crea sus modos abajo y elige este grupo.");
    });
    if (group) name.title = (group.modes || []).length + ((group.modes || []).length === 1 ? " modo" : " modos");
    row.append(icon, name, save);
    if (group) {
      const remove = el("button", "Borrar", "text-button"); remove.type = "button";
      remove.onclick = guard(async () => {
        if (!confirm("¿Borrar el grupo «" + group.name + "»? Sus modos se quedan, sin grupo.")) return;
        await api("/api/modes/group/delete", {id:group.id});
        state = await api("/api/state"); renderPersonaOptions(); renderSettings(); toast("Grupo «" + group.name + "» borrado; sus modos siguen.");
      });
      row.append(remove);
    }
    return row;
  };
  for (const group of modeGroups()) groups.append(groupRow(group));
  groups.append(groupRow());
  section.append(groups);
  const form = (mode = null) => {
    const box = el("div", undefined, "mode-form"), icon = el("input"), name = el("input"), rules = el("textarea"), save = el("button", mode ? "Guardar modo" : "Crear modo", "primary");
    icon.maxLength = 8; icon.value = mode?.icon || ""; icon.placeholder = "🙂"; icon.setAttribute("aria-label", "Icono (un emoji)"); icon.className = "mode-icon-input";
    name.maxLength = 40; name.value = mode?.name || ""; name.placeholder = "Nombre, por ejemplo Examen"; name.setAttribute("aria-label", "Nombre del modo");
    rules.maxLength = 4000; rules.rows = 6; rules.value = mode?.rules || ""; rules.setAttribute("aria-label", "Reglas del modo");
    rules.placeholder = "Lo que este modo tiene que respetar, en tus palabras. Ejemplo: Hazme 5 preguntas tipo examen y corrígeme al final.";
    save.type = "button";
    save.onclick = guard(async () => {
      const saved = await api("/api/modes", {...(mode ? {id:mode.id} : {}), name:name.value, icon:icon.value, rules:rules.value,
        ...(place ? {group_id:place.value ? Number(place.value) : null} : {})});
      state = await api("/api/state"); renderPersonaOptions(); renderSettings();
      toast(mode ? "Modo «" + saved.name + "» guardado." : "Modo «" + saved.name + "» creado: ya sale abajo del chat.");
    });
    const top = el("div", undefined, "mode-name-row"); top.append(icon, name);
    box.append(top, rules);
    let place = null;
    if (modeGroups().length) {
      // In which group it shows in the bar.
      place = el("select"); place.setAttribute("aria-label", "Grupo del modo");
      const none = el("option", "Sin grupo"); none.value = ""; place.append(none);
      for (const group of modeGroups()) { const item = el("option", ((group.icon || "") + " " + group.name).trim()); item.value = String(group.id); place.append(item); }
      place.value = String(mode ? groupOf(mode.id)?.id ?? "" : "");
      const label = el("label", "Grupo", "mode-group-field"); label.append(place);
      box.append(label);
    }
    const actions = el("div", undefined, "mode-actions"); actions.append(save);
    if (mode) {
      const remove = el("button", "Borrar", "text-button"); remove.type = "button";
      remove.onclick = guard(async () => {
        if (!confirm("¿Borrar el modo «" + mode.name + "»? Los chats que lo usaron no cambian; los proyectos que empezaban en él empiezan en Normal.")) return;
        await api("/api/modes/delete", {id:mode.id});
        state = await api("/api/state"); renderPersonaOptions(); applyStartMode(); renderSettings(); toast("Modo «" + mode.name + "» borrado.");
      });
      actions.append(remove);
    }
    box.append(actions);
    return box;
  };
  // The modes, under their group (only titled when there are groups).
  const blocks = modeGroups().length ? [...modeGroups().map(group => [((group.icon || "") + " " + group.name).trim(), customModes().filter(mode => groupOf(mode.id)?.id === group.id)]),
    ["Sin grupo", customModes().filter(mode => !groupOf(mode.id))]] : [[null, customModes()]];
  for (const [title, list] of blocks) {
    if (!list.length) continue;
    if (title) section.append(el("h4", title, "mode-group-title"));
    for (const mode of list) {
      const card = el("details", undefined, "mode-card"), summary = el("summary");
      summary.append(el("span", mode.icon || "🙂", "mode-card-icon"), el("strong", mode.name), el("span", mode.rules.split("\n")[0], "fine mode-card-rule"));
      card.append(summary, form(mode));
      section.append(card);
    }
  }
  if (!customModes().length) section.append(el("p", "Todavía no tienes modos.", "fine"));
  const add = el("details", undefined, "mode-card mode-new"); const addSummary = el("summary"); addSummary.append(el("strong", "＋ Nuevo modo"));
  add.open = !customModes().length; add.append(addSummary, form());
  section.append(add);
  return section;
}
function projectsInside(project) {
  // 0.1.75: the projects inside this one (one per class of the Maestría, say). Each uses this one's instructions and files too.
  const box = el("div", undefined, "project-inside"), top = el("div", undefined, "chats-section-head");
  const children = childProjects(project.id), room = (project.depth || 0) + 1 < MAX_PROJECT_DEPTH;
  top.append(el("h3", children.length ? "Dentro de " + project.name : "Proyectos dentro", "history-label"));
  if (room) {
    const add = el("button", "＋ Proyecto dentro", "text-button chats-new-project"); add.type = "button";
    add.title = "Un proyecto dentro de " + project.name + ": usa sus instrucciones y archivos, y además los suyos";
    add.onclick = () => openProjectDialog(project.id);
    top.append(add);
  }
  box.append(top);
  if (children.length) {
    const list = el("div", undefined, "chats-projects"); list.setAttribute("aria-label", "Proyectos dentro de " + project.name);
    for (const child of children) list.append(projectRow(child));
    box.append(list);
  } else if (room) {
    box.append(el("p", "Puedes poner proyectos dentro de este, por ejemplo uno por clase. Cada uno usa las instrucciones y archivos de «" + project.name + "» y además los suyos.", "fine"));
  }
  return box;
}
async function openChatsHome() {
  chatsView = "home"; chatsSegment = "chats";
  if ($("history-search")) { $("history-search").value = ""; chatsSearchList = null; }
  if ($("utility-panel").hidden || $("utility-panel").dataset.tab !== "history") { chatsWant = {view:"home"}; tab("history"); }
  else await loadHistory();
}
async function openProjectPage(id, segment = "chats") {
  chatsView = id; chatsSegment = segment;
  if ($("history-search")) { $("history-search").value = ""; chatsSearchList = null; }
  if ($("utility-panel").hidden || $("utility-panel").dataset.tab !== "history") { chatsWant = {view:id, segment}; tab("history"); }
  else await loadHistory();
}
async function newChatIn(id) {
  // «Unirte» a un proyecto: a new chat there, with its instructions and files.
  if (busy) return toast("Espera a que termine la respuesta.");
  if (id !== projectId) { if (!await useProject(id)) return; }
  else $("new-chat").click();
  tab("desk"); $("task").focus({preventScroll:true});
  toast("Chat nuevo en «" + projectName(id) + "».");
}
function conversationRow(item, owner, all) {
  const card = el("button", undefined, "card conversation-card");
  card.type = "button"; card.dataset.conversationId = item.id;
  card.setAttribute("aria-label", item.title);
  card.setAttribute("aria-current", String(item.id === conversationId));
  card.onclick = guard(async () => {
    if (busy) return toast("Espera a que termine la acción actual.");
    // A chat of another project opens in that project.
    if (!await useProject(owner)) return;
    if (await loadConversation(item.id)) { invalidate(); tab("desk"); $("task").focus({preventScroll:true}); }
  });
  card.append(el("span", item.title, "conversation-title"));
  if (all) card.append(el("span", item.project_kind === "general" ? "Sin proyecto" : item.project_name, "conversation-project"));
  card.append(el("span", new Date(item.updated_at).toLocaleString("es-MX", {timeZone:DobbyRegion.zone()}), "fine"));
  // 0.1.68: a chat can go to another project (or a new one) with everything it has.
  const row = el("div", undefined, "conversation-row"), move = el("button", undefined, "icon-button conversation-move");
  move.type = "button"; move.title = "Mover a otro proyecto"; move.setAttribute("aria-label", "Mover «" + item.title + "» a otro proyecto");
  move.append(svgIcon("icon-move"));
  move.onclick = () => openMoveChat({id:item.id, title:item.title, project_id:owner});
  row.append(card, move);
  return row;
}
async function loadHistory() {
  // 0.1.69: while there is a search, Chats shows what matches in every project.
  if ($("history-search")?.value.trim()) return searchChats();
  if (chatsView !== "home" && !viewedProject()) chatsView = "home";
  const version = viewVersion, view = chatsView, project = projectId, segment = chatsSegment;
  const page = viewedProject(), shown = page ? page.id : generalProject()?.id ?? projectId;
  $("imports").hidden = Boolean(page);
  // A project page with «Instrucciones y archivos»: the files view under its head, no chats.
  if (page && segment === "knowledge") {
    $("history-list").replaceChildren(projectHead(page)); $("knowledge-view").hidden = false;
    await refreshKnowledge();
    return;
  }
  const [saved, chats] = await Promise.all([api("/api/history?project_id=" + shown), api("/api/chat/conversations?project_id=" + shown)]);
  if (version !== viewVersion || project !== projectId || view !== chatsView || segment !== chatsSegment) return;
  $("knowledge-view").hidden = true;
  const history = saved.items;
  $("history-list").replaceChildren(page ? projectHead(page) : chatsHome());
  if (!history.length && !chats.items.length) {
    $("history-list").append(el("p", page ? "Este proyecto todavía no tiene chats. Empieza uno con «Nuevo chat en este proyecto» o mueve aquí uno que ya tengas."
      : "No hay chats sin proyecto.", "fine chats-empty"));
  }
  for (const item of chats.items) $("history-list").append(conversationRow(item, item.project_id ?? shown, false));
  if (history.length) $("history-list").append(el("h3", "Contextos guardados", "history-label"));
  for (const item of history) {
    const details = el("details", undefined, "card history-item");
    details.append(el("summary", item.task), el("p",
      item.provider + " · " + item.mode + " · " + new Date(item.created_at).toLocaleString("es-MX", {timeZone:DobbyRegion.zone()}), "metadata"));
    const snapshot = el("details"); snapshot.append(el("summary", "Ver contexto guardado"), el("pre", item.prompt, "prompt-snapshot"));
    const response = el("textarea"); response.rows = 6; response.value = item.response || "";
    response.placeholder = "Pega aquí la respuesta que recibiste del proveedor.";
    response.setAttribute("aria-label", "Respuesta del proveedor"); response.maxLength = 100000;
    const rating = el("select", undefined, "rating"); rating.setAttribute("aria-label", "Utilidad de la respuesta");
    for (const [value, text] of [["","Sin valorar"],["1","1 · No me ayudó"],["2","2 · Poco útil"],["3","3 · Aceptable"],["4","4 · Útil"],["5","5 · Muy útil"]]) {
      const option = el("option", text); option.value = value; rating.append(option);
    }
    rating.value = item.rating || "";
    const save = el("button", "Guardar respuesta y valoración", "primary");
    save.onclick = guard(async () => {
      await api("/api/response", {id:item.id, response:response.value, rating:rating.value ? Number(rating.value) : null});
      toast("Respuesta guardada.");
    });
    details.append(snapshot, el("label", "Respuesta recibida · registro manual"), response,
      rating, save);
    $("history-list").append(details);
  }
}
// Tus chats de ChatGPT y Claude (Chats → ChatGPT y Claude). Importar y buscar es local; revisar usa una IA.
let imports = null, importsTimer = null, importHits = [], importChosen = new Set();
const importNames = {ok:"importado", error:"no se pudo leer"};
const countText = (count, one, many) => count.toLocaleString("es-MX") + " " + (count === 1 ? one : many);
async function refreshImports() {
  imports = await api("/api/imports");
  renderImports();
  clearTimeout(importsTimer);
  if ((imports.scanning || imports.reviewing) && !$("history").hidden) importsTimer = setTimeout(() => refreshImports().catch(() => {}), 3000);
}
function exportLinks(items) {
  const row = el("div", undefined, "imports-links");
  for (const item of items) {
    const link = el("a", "Exportar en " + item.name); link.href = item.link; link.target = "_blank"; link.rel = "noopener noreferrer";
    row.append(link, el("span", item.steps, "fine"));
  }
  return row;
}
function renderImports() {
  const body = $("imports-body"), data = imports;
  if (!body || !data) return;
  const total = (data.counts.ChatGPT || 0) + (data.counts.Claude || 0);
  const waiting = (data.review?.actions || []).filter(item => item.status === "proposed").length;
  $("imports-summary").textContent = (total ? " · " + countText(total, "chat", "chats") : " · sin importar") +
    (waiting ? " · " + countText(waiting, "propuesta", "propuestas") : "") + (data.reminder ? " · toca exportar" : "");
  $("imports-reminder-open").hidden = !data.reminder;
  const parts = [];
  if (data.reminder) {
    const remind = el("div", undefined, "imports-reminder");
    remind.append(el("p", "Toca exportar tus chats de este mes. Te llega un correo con el ZIP (el enlace caduca en 24 horas): descárgalo y DOBBY lo encuentra solo."),
      exportLinks(data.reminder.providers));
    const hide = el("button", "Ya las pedí"); hide.type = "button";
    hide.onclick = guard(async () => { imports = await api("/api/imports/reminder", {}); renderImports(); });
    remind.append(hide); parts.push(remind);
  }
  if (!total) {
    parts.push(el("p", "Exporta tus datos de ChatGPT y de Claude y descarga los ZIP del correo. DOBBY los busca en tu carpeta de descargas y los importa en tu equipo, sin IA ni tokens. La primera vez es tu historial: queda para buscar, y solo su último mes entra en la revisión con IA.", "fine"),
      exportLinks(data.links));
  } else {
    parts.push(el("p", "ChatGPT: " + countText(data.counts.ChatGPT, "chat", "chats") + " · Claude: " + countText(data.counts.Claude, "chat", "chats") + ". Las memorias de cada app no vienen en la exportación.", "fine"));
  }
  const actions = el("div", undefined, "imports-actions");
  const scan = el("button", data.scanning ? "Buscando…" : "Buscar ZIP ahora"); scan.type = "button"; scan.disabled = data.scanning;
  scan.onclick = guard(async () => { await api("/api/imports/scan", {}); await refreshImports(); });
  actions.append(scan, el("span", data.watch ? "Revisa sola cada 5 minutos: " + data.folder : "Revisión automática apagada: " + data.folder, "fine"));
  parts.push(actions);
  if (!data.folder_found) parts.push(el("p", "No encuentro esa carpeta en este equipo. Elige otra abajo.", "dobby-action-error"));
  if (data.progress) { const progress = el("p", data.progress, "fine"); progress.setAttribute("role", "status"); parts.push(progress); }
  const folder = el("details", undefined, "imports-folder");
  const input = el("input"); input.value = data.folder; input.maxLength = 400; input.setAttribute("aria-label", "Carpeta de descargas");
  const watchBox = el("input"); watchBox.type = "checkbox"; watchBox.checked = data.watch;
  const watchLabel = el("label"); watchLabel.append(watchBox, el("span", "Revisarla sola cada 5 minutos"));
  const saveFolder = el("button", "Guardar"); saveFolder.type = "button";
  saveFolder.onclick = guard(async () => { imports = await api("/api/imports/settings", {folder:input.value, watch:watchBox.checked}); renderImports(); toast("Carpeta guardada."); });
  folder.append(el("summary", "Carpeta y archivos"), input, watchLabel, saveFolder);
  for (const file of data.files) {
    folder.append(el("p", (file.provider || "ZIP") + " · " + file.name + " · " + (file.status === "ok"
      ? file.added + " nuevos, " + file.changed + " con cambios, de " + file.total : (importNames[file.status] || file.status) + (file.message ? ": " + file.message : "")), "fine"));
  }
  parts.push(folder);
  if (total) {
    const form = el("form", undefined, "imports-search");
    const query = el("input"); query.type = "search"; query.maxLength = 300; query.placeholder = "Buscar en tus chats (ej.: green belt, juego de ritmo)";
    query.setAttribute("aria-label", "Buscar en tus chats de ChatGPT y Claude"); query.id = "imports-query"; query.value = $("imports-query")?.value || "";
    const go = el("button", "Buscar"); go.type = "submit";
    form.append(query, go);
    form.onsubmit = guard(async event => {
      event.preventDefault();
      importHits = (await api("/api/imports/search?q=" + encodeURIComponent(query.value))).items; importChosen = new Set(); renderImports();
    });
    parts.push(form, importResults());
  }
  parts.push(importReview(data));
  body.replaceChildren(...parts);
}
function importResults() {
  const box = el("div", undefined, "imports-results");
  for (const hit of importHits) {
    const key = JSON.stringify([hit.provider, hit.id]);
    const card = el("div", undefined, "imports-hit");
    card.append(el("p", hit.provider + " · " + hit.title + " · " + (hit.local_day || (hit.date || "").slice(0, 10)) + " · " + hit.matched + " de " + hit.words + " palabras", "dobby-action-kind"),
      el("p", hit.who + ": " + hit.snippet, "imports-snippet"));
    const row = el("div", undefined, "dobby-action-buttons");
    const read = el("button", "Leer el chat"); read.type = "button";
    read.onclick = guard(async () => {
      const chat = await api("/api/imports/chat?provider=" + encodeURIComponent(hit.provider) + "&id=" + encodeURIComponent(hit.id));
      const reader = el("div", undefined, "imports-reader");
      for (const message of chat.messages) reader.append(el("p", (message.role === "user" ? "Tú: " : "IA: ") + message.text, message.role === "user" ? "imports-mine" : "fine"));
      if (chat.messages.length < chat.total) reader.append(el("p", "Se muestran los primeros " + chat.messages.length + " de " + chat.total + " mensajes.", "fine"));
      card.querySelector(".imports-reader")?.remove(); card.append(reader); read.disabled = true;
    });
    const choose = el("input"); choose.type = "checkbox"; choose.checked = importChosen.has(key);
    choose.onchange = () => { if (choose.checked) importChosen.add(key); else importChosen.delete(key); renderImports(); };
    const label = el("label"); label.append(choose, el("span", "Elegir para revisar"));
    row.append(read, label); card.append(row); box.append(card);
  }
  if (importHits.length) {
    const review = el("button", "Revisar los elegidos con IA (" + importChosen.size + ")"); review.type = "button";
    review.disabled = !importChosen.size || imports.reviewing;
    review.onclick = guard(async () => {
      await api("/api/imports/review", {chats:[...importChosen].map(item => JSON.parse(item))}); await refreshImports();
    });
    box.append(review, el("p", "Una consulta a Claude o ChatGPT con esos chats completos (hasta el tope). Te propone qué guardar; nada se guarda sin tu clic.", "fine"));
  } else if ($("imports-query")?.value) box.append(el("p", "Sin resultados.", "fine"));
  return box;
}
function importReview(data) {
  const box = el("section", undefined, "imports-review");
  box.append(el("h3", "Revisión con IA"));
  box.append(el("p", data.pending.chats ? countText(data.pending.chats, "chat tiene", "chats tienen") + " mensajes tuyos nuevos. Cada mes, desde el día 25, cuando lleguen tus exportaciones (o el último día a las 18:00), una IA los lee y te propone memorias, pendientes de LinkedIn, avances y notas de proyecto." : "No hay mensajes tuyos nuevos por revisar.", "fine"),
    el("p", data.budget, "fine"));
  const now = el("button", data.reviewing ? "Revisando…" : "Revisar ahora con IA"); now.type = "button";
  now.disabled = data.reviewing || !data.pending.chats;
  now.onclick = guard(async () => { await api("/api/imports/review", {}); await refreshImports(); });
  box.append(now);
  const review = data.review;
  if (review) {
    const names = {done:"lista", no_news:"sin novedades", skipped:"sin IA disponible", error:"con error", running:"en curso", interrupted:"interrumpida"};
    const tokens = review.usage?.totalTokens ? " · " + numberText(review.usage.totalTokens) + " tokens" : "";
    box.append(el("p", "Última revisión: " + new Date(review.created_at).toLocaleString("es-MX", {timeZone:DobbyRegion.zone()}) + " · " + (names[review.status] || review.status) +
      (review.provider ? " · " + review.provider + (review.model ? " · " + review.model : "") : "") + (review.chats ? " · " + review.chats + " chats" : "") + tokens, "fine"));
    if (review.summary) box.append(el("p", review.summary));
    if (review.message) box.append(el("p", review.message, "fine"));
    if (review.actions.length) box.append(dobbyActionsCard({dobby_actions:review.actions, review_id:review.id}, actImport));
  }
  return box;
}
async function actImport(message, action, choice, card) {
  for (const item of card.querySelectorAll("button")) item.disabled = true;
  try {
    const reply = await api("/api/imports/action", {review_id:message.review_id, action_id:action.id, choice});
    imports.review = reply.review; renderImports();
    if (action.kind === "pendiente_linkedin" && jobs) refreshJobs().catch(() => {});
    if (["memoria", "nota_proyecto"].includes(action.kind)) refreshNotes().catch(() => {});
  } catch (error) {
    for (const item of card.querySelectorAll("button")) item.disabled = false;
    toast(error.message);
  }
}
async function refreshUsage(force = false) {
  if (usagePromise) {
    if (!force) return usagePromise;
    await usagePromise;
    return refreshUsage(true);
  }
  if (!force && usageState && Date.now() - usageFetchedAt < 30000) return usageState;
  usagePromise = (async () => {
    try { usageState = await api("/api/chat/usage"); usageFetchedAt = Date.now(); }
    catch { usageState = {app:null,connections:[],message:"El uso no está disponible en este momento."}; }
    finally { renderConnections(); usagePromise = null; }
    return usageState;
  })();
  return usagePromise;
}
function windowName(minutes) {
  const value = reportedNumber(minutes);
  if (value === null) return "Periodo no informado";
  if (value === 10080) return "7 días";
  if (value % 1440 === 0) return value / 1440 + " días";
  if (value % 60 === 0) return value / 60 + " horas";
  return value + " minutos";
}
function percentText(value) {
  return value > 0 && value < 0.01 ? "<0.01" : value.toLocaleString("es-MX", {maximumFractionDigits:2, roundingMode:"trunc"});
}
function localTime(date) {
  const parsed = new Date(date);
  if (!Number.isFinite(parsed.getTime())) return "No informado";
  return parsed.toLocaleString("es-MX",{timeZone:DobbyRegion.zone(),day:"2-digit",month:"short",hour:"2-digit",minute:"2-digit"}) + " · " + DobbyRegion.label(DobbyRegion.zone());
}
function appendQuotaWindow(card, window) {
  if (!window) return;
  const row = el("div", undefined, "quota-window");
  const remaining = reportedNumber(window.remaining_percent);
  const label = windowName(window.window_minutes) + ": " + (remaining === null ? "restante no disponible" : "queda " + percentText(remaining) + " %");
  row.append(el("p", label));
  if (remaining !== null) {
    const meter = el("meter", undefined, "quota-bar");
    meter.min = 0; meter.max = 100; meter.low = 15; meter.high = 40; meter.optimum = 100; meter.value = remaining;
    meter.setAttribute("aria-label", label); row.append(meter);
  }
  row.append(el("p", window.resets_at == null ? "Reinicio no informado" : "Se renueva: " + localTime(window.resets_at * 1000), "fine"));
  card.append(row);
}
function renderAppUsage() {
  const node = $("app-usage"); node.replaceChildren(el("h3", "DOBBY · últimos 7 días"));
  const app = usageState?.app;
  if (!app) { node.append(el("p", usageState?.message || "Consultando uso…")); return; }
  if (app.completed_requests === 0) { node.append(el("p", "Sin consultas completadas en este periodo.")); return; }
  const completeTotal = reportedNumber(app.tokens?.total), knownTotal = reportedNumber(app.known_tokens?.total);
  node.append(el("p", completeTotal !== null ? numberText(completeTotal) + " tokens reportados" : knownTotal !== null ? numberText(knownTotal) + " tokens registrados (datos parciales)" : "Total de tokens no disponible"));
  node.append(el("p", numberText(app.completed_requests) + " consultas completadas · " + numberText(app.messages) + " mensajes"));
  if (app.unknown?.total > 0) node.append(el("p", app.unknown.total + " consultas sin total de tokens disponible.", "fine"));
  const details = el("details", undefined, "usage-details"); details.append(el("summary", "Desglose registrado"));
  details.append(definitionList([
    ["Entrada", numberText(app.tokens?.input)], ["Salida", numberText(app.tokens?.output)],
    ["Razonamiento", numberText(app.tokens?.reasoning)], ["Entrada en caché", numberText(app.tokens?.cached_input)],
  ]));
  node.append(details, el("p", "Solo cuenta las consultas guardadas por DOBBY en todos sus proyectos.", "fine"));
}
const claudeLogin = {waiting:false, checking:false, note:"", timer:null};
const connectionChecks = {};  // What the last «Comprobar» found for each connection, shown under its button.
function noteConnectionCheck(provider) {
  const config = connectionConfig(provider), time = new Date().toLocaleTimeString("es-MX", {timeZone:DobbyRegion.zone(), hour:"2-digit", minute:"2-digit"});
  const missing = provider === "Claude" ? "todavía sin sesión. Pulsa Iniciar sesión o abre instalar-claude.cmd." :
    provider === "Gemini" ? "sin sesión. Abre instalar-gemini.cmd." : "sin sesión. Inicia sesión en la app de Codex con tu cuenta de ChatGPT.";
  connectionChecks[provider] = "Comprobado a las " + time + ": " + (config?.available ? "conectado." :
    config?.needs_login || config?.login_required ? missing : (config?.message || "sin conexión."));
  if (provider === "Claude") claudeLogin.note = connectionChecks.Claude;
}
function noteClaudeCheck() { noteConnectionCheck("Claude"); }
function connectionCheckButton(provider) {
  const check = el("button", "Comprobar " + provider, "connection-check"); check.type = "button";
  check.disabled = busy || Boolean(connectionChecks[provider + ":checking"]);
  check.title = "Vuelve a leer la sesión y la cuota de " + provider + ". No envía mensajes ni gasta tu plan.";
  check.onclick = guard(async () => {
    if (busy) return;
    connectionChecks[provider + ":checking"] = true; renderConnections();
    try { await Promise.all([refreshChatConfig(provider), refreshUsage(true)]); }
    finally { delete connectionChecks[provider + ":checking"]; noteConnectionCheck(provider); renderConnections(); }
  });
  return check;
}
function connectionCheckNote(provider) {
  const text = connectionChecks[provider + ":checking"] ? "Comprobando…" : connectionChecks[provider];
  return text ? el("p", text, "fine connection-checked") : null;
}
async function startClaudeLogin() {
  if (claudeLogin.waiting) return;
  await api("/api/claude/login", {});
  claudeLogin.waiting = true; claudeLogin.note = "Se abrió una ventana: inicia sesión en tu navegador y pulsa Autorizar. DOBBY lo comprueba solo.";
  renderConnections();
  let tries = 0;
  const check = async () => {
    tries++;
    try { await refreshChatConfig("Claude"); } catch {}
    if (connectionConfig("Claude")?.available) {
      claudeLogin.waiting = false; noteClaudeCheck(); refreshUsage(true).catch(() => {}); renderConnections(); toast("Claude conectado.");
      return;
    }
    // About three minutes of checks; each one only asks the official program for its sign-in state.
    if (tries >= 36) { claudeLogin.waiting = false; noteClaudeCheck(); renderConnections(); return; }
    claudeLogin.timer = setTimeout(check, 5000);
  };
  claudeLogin.timer = setTimeout(check, 5000);
}
// One-tap rating of an answer (0.1.35): 👍 or 👎 and, after 👎, where it should have gone. Kept for Auto to learn from later.
function ratingRow(message) {
  const row = el("div", undefined, "message-rating"), current = message.rating?.value || null;
  const send = guard(async (value, shouldBe = null) => {
    const result = await api("/api/chat/rating", {project_id: projectId, message_id: message.id, rating: value, should_be: shouldBe});
    message.rating = result.rating; row.replaceWith(ratingRow(message));
  });
  for (const [value, mark, label] of [["up", "👍", "Buena respuesta"], ["down", "👎", "Mala respuesta"]]) {
    const button = el("button", mark, "rating-button"); button.type = "button";
    button.setAttribute("aria-label", label); button.setAttribute("aria-pressed", String(current === value)); button.title = current === value ? "Quitar valoración" : label;
    button.onclick = () => send(current === value ? null : value);
    row.append(button);
  }
  if (current === "down") {
    row.append(el("span", "¿Debió ir a…?", "fine"));
    for (const [value, name] of [["ChatGPT", "ChatGPT"], ["Claude", "Claude"], ["Gemini", "Gemini"], ["igual", "Daba igual"]]) {
      const choice = el("button", name, "rating-choice"); choice.type = "button"; choice.setAttribute("aria-pressed", String(message.rating?.should_be === value));
      choice.onclick = () => send("down", message.rating?.should_be === value ? null : value);
      row.append(choice);
    }
  }
  return row;
}
// Conexiones · Herramientas (0.1.35): what each connection can do in DOBBY, with switches the owner can change.
// The defaults are how DOBBY already worked; «Todavía no» lists what is visible for later (plugins, subagents…).
let toolBoard = null, toolBoardLoading = false, computerCheck = "";
const openToolLists = new Set();
async function loadToolBoard() {
  if (toolBoardLoading) return;
  toolBoardLoading = true;
  try { toolBoard = await api("/api/connections/tools"); } finally { toolBoardLoading = false; }
  renderConnections();
}
function toolsSection(provider) {
  const entry = toolBoard?.connections?.find(item => item.provider === provider);
  if (!entry) return null;
  const section = el("details", undefined, "connection-tools"); section.open = openToolLists.has(provider);
  section.addEventListener("toggle", () => { if (section.open) openToolLists.add(provider); else openToolLists.delete(provider); });
  const switches = entry.features.filter(item => item.state === "switch");
  const changed = switches.filter(item => item.changed).length;
  section.append(el("summary", (provider === "DOBBY" ? "Decisiones de Auto · " : "Herramientas · ") + (count => count + (count === 1 ? " encendida" : " encendidas"))(entry.features.filter(item => item.on).length) + (changed ? " · " + changed + (changed === 1 ? " cambiada por ti" : " cambiadas por ti") : "")));
  if (provider !== "DOBBY") section.append(el("p", entry.program + ".", "fine"));
  const where = {chat: "Chat", elfo: "{{free_mode}}", auto: "Auto"};
  for (const item of entry.features) {
    const row = el("div", undefined, "tool-row tool-" + item.state);
    const text = el("div", undefined, "tool-text");
    text.append(el("strong", item.name), el("span", where[item.where] + (item.program ? " · " + item.program : ""), "fine"));
    if (item.what) text.append(el("span", item.what, "fine"));
    if (item.later) text.append(el("span", "Todavía no: " + item.later, "fine"));
    if (provider === "ChatGPT" && item.id === "computer") {
      // 0.1.83: is Computer Use on in the Codex app? Reads its plugin list; asks no model.
      const check = el("button", "Comprobar", "text-button"), said = el("span", computerCheck || "", "fine computer-check"); check.type = "button";
      check.onclick = guard(async () => {
        check.disabled = true; said.textContent = "Comprobando en la app de Codex…";
        try { const reply = await api("/api/connections/computer"); computerCheck = (reply.ready ? "✅ " : "⚠️ ") + reply.message; }
        finally { check.disabled = false; }
        said.textContent = computerCheck;
      });
      text.append(check, said);
    }
    row.append(text);
    if (item.state === "switch") {
      const toggle = el("input"); toggle.type = "checkbox"; toggle.setAttribute("type", "checkbox"); toggle.setAttribute("role", "switch"); toggle.className = "tool-switch";
      toggle.checked = item.on; toggle.disabled = busy; toggle.setAttribute("aria-label", item.name + " · " + provider);
      toggle.onchange = guard(async () => { toolBoard = await api("/api/connections/tools", {provider, feature: item.id, enabled: toggle.checked}); renderConnections(); });
      row.append(toggle);
    } else row.append(el("span", item.state === "fixed" ? "Siempre" : "Todavía no", "chip tool-chip"));
    section.append(row);
  }
  if (changed) {
    const reset = el("button", "Volver a lo predeterminado", "connection-check"); reset.type = "button"; reset.disabled = busy;
    reset.onclick = guard(async () => { toolBoard = await api("/api/connections/tools/reset", {provider}); renderConnections(); });
    section.append(reset);
  }
  return section;
}
function renderConnections() {
  renderSettingsStatus();
  $("connection-state").textContent = "Auto elige entre ChatGPT, Claude y Gemini según el tipo de tarea y la cuota. También puedes fijar cualquiera en la configuración del mensaje.";
  renderAppUsage();
  $("connection-list").replaceChildren();
  for (const provider of state.diagnostics.providers) {
    const card = el("article", undefined, "card connection-card");
    const config = connectionConfig(provider.name), ready = !!config?.available;
    const method = setupConnection(provider.name)?.method || config?.method;
    if (method === "api_key" || method === "off") {
      // 0.1.100: with an API key (or off) there is no program to install or sign in to: only its state and the key.
      card.append(el("span", method === "off" ? "APAGADA" : ready ? "CHAT DISPONIBLE" : "REVISA LA CLAVE", "chip"), el("h2", provider.name),
        el("p", method === "off" ? provider.name + " está apagada en DOBBY." : config?.message || "Comprobando la clave…"),
        connectionMethodBlock(provider.name, renderConnections));
      $("connection-list").append(card);
      continue;
    }
    const setup = {Claude:{ready:"Sesión oficial de Claude Code con tu plan de Claude. Respuestas dentro de DOBBY."},
      Gemini:{ready:"Programa oficial de Google (Antigravity CLI) con tu plan de Google AI. Solo modelos Gemini. Auto lo usa para Estudio y Escritura, y como reserva."}}[provider.name];
    const label = ready ? "CHAT DISPONIBLE" : setup && config?.installed === false ? "FALTA INSTALAR" : setup && (config?.needs_login || config?.login_required) ? "INICIA SESIÓN" : "PENDIENTE";
    card.append(el("span", label, "chip"), el("h2", provider.name),
      el("p", ready ? setup?.ready || "Sesión oficial de ChatGPT en Codex. Respuestas dentro de esta app." : config?.message || "Sin conexión para enviar desde esta app."));
    if (provider.name === "ChatGPT") {
      const actions = el("div", undefined, "connection-actions");
      actions.append(connectionCheckButton("ChatGPT")); card.append(actions);
      const note = connectionCheckNote("ChatGPT"); if (note) card.append(note);
    }
    if (provider.name === "Gemini") {
      if (!ready) card.append(el("p", "Abre instalar-gemini.cmd en la carpeta de DOBBY: instala Antigravity CLI e inicia sesión con tu cuenta de Google.", "fine"));
      const actions = el("div", undefined, "connection-actions");
      actions.append(connectionCheckButton("Gemini"));
      if (ready) {
        // Google does not tell DOBBY the plan's percentage; Antigravity's own panel does.
        const quota = el("button", "Ver cuota en Antigravity", "connection-check"); quota.type = "button"; quota.disabled = busy;
        quota.title = "Abre Antigravity CLI en una ventana. Escribe /usage para ver tu cuota de Gemini. No manda mensajes.";
        quota.onclick = guard(async () => { await api("/api/gemini/usage", {}); connectionChecks.Gemini = "Se abrió Antigravity: escribe /usage y pulsa Enter. Para salir, /quit."; renderConnections(); });
        actions.append(quota);
      }
      card.append(actions);
      const note = connectionCheckNote("Gemini"); if (note) card.append(note);
    }
    if (provider.name === "Claude") {
      if (!ready) {
        if (config?.installed === false) {
          const install = el("a", "Cómo instalar Claude Code"); install.href = "https://code.claude.com/docs/en/setup"; install.target = "_blank"; install.rel = "noopener noreferrer"; card.append(install);
        }
        card.append(el("p", "Pulsa Iniciar sesión: se abre la ventana oficial y entras con tu cuenta de pago en el navegador. DOBBY lo detecta solo. "
          + "También puedes abrir instalar-claude.cmd o escribir en una terminal:", "fine"));
        card.append(el("code", "claude auth login"));
      }
      const actions = el("div", undefined, "connection-actions");
      if (!ready && config?.installed !== false && (config?.needs_login || config?.login_required || claudeLogin.waiting)) {
        // Opens the official sign-in in its own window; DOBBY then checks by itself until it is done.
        const login = el("button", claudeLogin.waiting ? "Esperando tu inicio de sesión…" : "Iniciar sesión", "primary connection-login");
        login.type = "button"; login.disabled = busy || claudeLogin.waiting;
        login.onclick = guard(startClaudeLogin);
        actions.append(login);
      }
      const creditModels = (config?.models || []).filter(model => model.needs_credits);
      if (ready && creditModels.length) card.append(el("p", creditModels.map(model => model.name).join(", ") + ": no incluido en tu plan. Requiere créditos de uso, que se pagan aparte; Auto no lo usa.", "fine"));
      const check = el("button", "Comprobar Claude", "connection-check"); check.type = "button"; check.disabled = busy || claudeLogin.checking;
      check.onclick = guard(async () => {
        if (busy) return;
        claudeLogin.checking = true; renderConnections();
        try { await Promise.all([refreshChatConfig("Claude"), refreshUsage(true)]); }
        finally { claudeLogin.checking = false; noteClaudeCheck(); renderConnections(); }
      });
      actions.append(check); card.append(actions);
      // Always say what the check found, so a press never looks like nothing happened.
      if (claudeLogin.checking) card.append(el("p", "Comprobando…", "fine connection-checked"));
      else if (claudeLogin.note) card.append(el("p", claudeLogin.note, "fine connection-checked"));
    }
    const spent = usageState?.app?.by_provider?.[provider.name];
    if (spent?.requests) {
      const tokens = spent.total_tokens ? numberText(spent.total_tokens) + " tokens" + (spent.unknown ? " (" + spent.unknown + " sin dato)" : "") : "tokens sin dato";
      card.append(el("p", "Uso de DOBBY con " + provider.name + " · últimos 7 días: " + spent.requests + (spent.requests === 1 ? " respuesta" : " respuestas") + " · " + tokens + ".", "fine connection-spent"));
    }
    if (spent?.ratings) {
      const where = Object.entries(spent.ratings.should_be || {}).map(([name, count]) => (name === "igual" ? "daba igual" : name) + " " + count).join(", ");
      card.append(el("p", "Tus valoraciones · últimos 7 días: 👍 " + spent.ratings.up + " · 👎 " + spent.ratings.down + (where ? " (debió ir a: " + where + ")" : "") + ". Auto todavía no las usa para decidir.", "fine connection-spent"));
    }
    const connection = usageState?.connections?.find(item => item.provider === provider.name);
    const limits = connection?.limits;
    if (limits?.available && limits.buckets?.length) {
      for (const bucket of limits.buckets) {
        if (limits.buckets.length > 1 || bucket.name) card.append(el("h3", bucket.name || (bucket.id === "codex" ? "Codex" : bucket.id)));
        appendQuotaWindow(card, bucket.primary); appendQuotaWindow(card, bucket.secondary);
      }
      if (limits.checked_at) card.append(el("p", "Actualizado: " + localTime(limits.checked_at), "fine"));
    } else card.append(el("p", setup && ready ? limits?.message || "Cuota restante no disponible." : usageState ? "Cuota restante no disponible." : "Cuota pendiente de consultar.", "fine"));
    const tools = toolsSection(provider.name); if (tools) card.append(tools);
    card.append(connectionMethodBlock(provider.name, renderConnections));  // 0.1.100: account, API key or off.
    $("connection-list").append(card);
  }
  const auto = toolsSection("DOBBY");
  if (auto) {
    const card = el("article", undefined, "card connection-card");
    card.append(el("span", "AUTO", "chip"), el("h2", "DOBBY"), el("p", "Lo que DOBBY decide solo antes de mandar un mensaje. Apágalo si prefieres pedirlo tú con palabras.", "fine"), auto);
    $("connection-list").append(card);
  }
}
// ---------- 0.1.100: tus nombres, cómo se conecta cada IA y la configuración inicial ----------
// The names live in DOBBY's database and the keys only in the file .env of this computer: the page never receives a
// key back, only its last four characters. A key is saved only after «Probar conexión» worked with that same key.
let setupInfo = null, setupStep = 0;
const setupKeys = {};
async function refreshSetup() { setupInfo = await api("/api/setup"); return setupInfo; }
function setupConnection(name) { return setupInfo?.connections?.find(item => item.provider === name); }
function setupKey(provider) { return setupKeys[provider] || (setupKeys[provider] = {pick:null, typed:"", tested:"", note:"", bad:false}); }
function connectionMethodBlock(provider, redraw) {
  const info = setupConnection(provider), local = setupKey(provider);
  const box = el("div", undefined, "connection-method"); box.dataset.provider = provider;
  if (!info) { box.append(el("p", "Cargando cómo se conecta…", "fine")); return box; }
  const pick = local.pick || info.method;
  const choices = el("div", undefined, "method-choices"); choices.setAttribute("role", "group"); choices.setAttribute("aria-label", "Cómo se conecta " + provider);
  const names = {login:"Con tu cuenta", api_key:"Con clave de API", off:"Apagada"};
  for (const method of ["login", "api_key", "off"]) {
    const button = el("button", names[method], "method-choice" + (pick === method ? " active" : "")); button.type = "button";
    button.setAttribute("aria-pressed", String(pick === method)); button.dataset.method = method; button.disabled = busy;
    button.onclick = guard(async () => {
      local.pick = method; local.note = ""; local.bad = false;
      if (method !== "api_key" || info.key_saved) {
        setupInfo = {...setupInfo, ...await api("/api/setup/method", {provider, method})}; local.pick = null;
        refreshChatConfig(provider).catch(() => {});
      }
      redraw();
    });
    choices.append(button);
  }
  box.append(el("h3", "Cómo se conecta"), choices);
  if (pick === "login") {
    box.append(el("p", info.login.how, "fine"));
    const link = el("a", "Instrucciones de " + info.login.program); link.href = info.login.url; link.target = "_blank"; link.rel = "noopener noreferrer";
    box.append(link);
  } else if (pick === "off") {
    box.append(el("p", provider + " no se usa en DOBBY. Tus chats con ella se quedan; la prendes cuando quieras.", "fine"));
  } else {
    box.append(el("p", info.paid ? info.company + " cobra cada mensaje a tu cuenta: la clave de API no es gratis ni usa tu plan de " + provider + "."
      : "La clave de Google es gratis, con un límite de mensajes por día.", info.paid ? "fine method-paid" : "fine"));
    const get = el("a", "Conseguir una clave de " + info.company); get.href = info.get_key; get.target = "_blank"; get.rel = "noopener noreferrer";
    box.append(get);
    if (info.key_saved && !local.replacing) {
      box.append(el("p", "Clave guardada en esta computadora (" + info.key_hint + ").", "fine method-saved"));
      const actions = el("div", undefined, "connection-actions");
      const test = el("button", "Probar conexión", "connection-check"); test.type = "button"; test.disabled = busy;
      test.onclick = guard(async () => {
        try { local.note = (await api("/api/setup/key/test", {provider})).message; local.bad = false; }
        catch (error) { local.note = error.message; local.bad = true; }
        redraw();
      });
      const change = el("button", "Cambiar clave", "connection-check"); change.type = "button"; change.disabled = busy;
      change.onclick = () => { local.replacing = true; local.typed = ""; local.tested = ""; local.note = ""; redraw(); };
      const remove = el("button", "Quitar clave", "connection-check danger"); remove.type = "button"; remove.disabled = busy;
      remove.onclick = guard(async () => {
        setupInfo = {...setupInfo, ...await api("/api/setup/key/remove", {provider})}; local.pick = null; local.note = "Clave borrada de esta computadora.";
        refreshChatConfig(provider).catch(() => {}); redraw();
      });
      actions.append(test, change, remove); box.append(actions);
    } else {
      const id = "setup-key-" + provider.toLowerCase();
      const label = el("label", "Pega tu clave de " + info.company); label.htmlFor = id;
      const input = el("input", undefined, "method-key"); input.id = id; input.type = "password"; input.setAttribute("type", "password");
      input.setAttribute("autocomplete", "off"); input.setAttribute("spellcheck", "false"); input.setAttribute("placeholder", "Pega aquí la clave");
      input.value = local.typed;
      const actions = el("div", undefined, "connection-actions");
      const test = el("button", "Probar conexión", "connection-check"); test.type = "button";
      const save = el("button", "Guardar y usar", "primary"); save.type = "button";
      const sync = () => { test.disabled = busy || !input.value.trim(); save.disabled = busy || !local.tested || local.tested !== input.value.trim(); };
      input.oninput = () => { local.typed = input.value; sync(); };
      test.onclick = guard(async () => {
        const key = input.value.trim(); test.disabled = true; local.note = "Probando…"; local.bad = false;
        try { local.note = (await api("/api/setup/key/test", {provider, key})).message; local.tested = key; }
        catch (error) { local.note = error.message; local.bad = true; local.tested = ""; }
        redraw();
      });
      save.onclick = guard(async () => {
        const result = await api("/api/setup/key", {provider, key:input.value.trim()});
        setupInfo = {...setupInfo, connections:result.connections};
        Object.assign(local, {pick:null, typed:"", tested:"", replacing:false, bad:false, note:"Guardada. " + provider + " ya responde con tu clave."});
        refreshChatConfig(provider).catch(() => {}); refreshUsage(true).catch(() => {}); redraw();
      });
      sync(); actions.append(test, save);
      if (local.replacing) { const cancel = el("button", "Cancelar", "connection-check"); cancel.type = "button"; cancel.onclick = () => { local.replacing = false; local.note = ""; redraw(); }; actions.append(cancel); }
      box.append(label, input, actions,
        el("p", "Se guarda solo en el archivo .env de esta computadora. Nunca se sube a GitHub ni se manda a otra IA.", "fine"));
    }
  }
  if (local.note) box.append(el("p", local.note, "fine connection-checked" + (local.bad ? " method-error" : "")));
  return box;
}
function namesSection() {
  // Ajustes → Dobby: your name, the assistant's and the free mode's. The page is drawn with them, so a reload shows them everywhere.
  const section = el("section", undefined, "settings-section names-settings"); section.id = "names-settings";
  const who = setupInfo?.identity || {};
  section.append(el("h3", "Nombres"), el("p", "Cómo te llama el asistente, cómo se llama él y cómo se llama el modo en que las IA pueden cambiar archivos en tu computadora.", "fine"));
  const fields = [["owner", "Tu nombre", 40], ["assistant", "Nombre del asistente", 30], ["free_mode", "Nombre del modo libre", 30]];
  const inputs = {};
  for (const [key, text, size] of fields) {
    const id = "names-" + key, label = el("label", text); label.htmlFor = id;
    const input = el("input"); input.id = id; input.value = who[key] || ""; input.setAttribute("maxlength", String(size));
    inputs[key] = input; section.append(label, input);
  }
  const save = el("button", "Guardar nombres", "primary"); save.type = "button";
  save.onclick = guard(async () => {
    const result = await api("/api/setup/identity", Object.fromEntries(Object.entries(inputs).map(([key, input]) => [key, input.value])));
    setupInfo = {...setupInfo, identity:result.identity};
    toast("Nombres guardados. Recarga DOBBY (F5) para verlos en todas las pantallas.");
  });
  section.append(save);
  return section;
}
function openSetup() {
  // The first time (a new install): four short steps. Nothing here edits files by hand: the page does it.
  const layer = $("setup-screen"); if (!layer) return;
  layer.hidden = false;
  renderSetup();
}
function renderSetup() {
  const layer = $("setup-screen"); if (!layer) return;
  const who = setupInfo?.identity || {}, card = el("div", undefined, "setup-card");
  const steps = ["Tú", "Nombres", "Tus IA", "Listo"];
  const dots = el("ol", undefined, "setup-steps");
  steps.forEach((name, index) => { const dot = el("li", name, index === setupStep ? "active" : index < setupStep ? "done" : ""); if (index === setupStep) dot.setAttribute("aria-current", "step"); dots.append(dot); });
  const title = text => { const node = el("h2", text); node.id = "setup-title"; return node; };
  const field = (key, text, size, hint) => {
    const id = "setup-" + key, label = el("label", text); label.htmlFor = id;
    const input = el("input"); input.id = id; input.value = who[key] || ""; input.setAttribute("maxlength", String(size));
    input.oninput = () => { who[key] = input.value; };  // «who» is setupInfo.identity itself.
    return [label, input, ...(hint ? [el("p", hint, "fine")] : [])];
  };
  const next = el("button", "Siguiente", "primary"); next.type = "button";
  const back = el("button", "Atrás", "connection-check"); back.type = "button"; back.hidden = setupStep === 0;
  back.onclick = () => { setupStep -= 1; renderSetup(); };
  const nav = el("div", undefined, "setup-nav"); nav.append(back, next);
  if (setupStep === 0) {
    card.append(el("h2", "¡Hola! Vamos a dejar tu asistente listo"), el("p", "Son 4 pasos cortos. Todo se queda en tu computadora.", "fine"));
    const language = settingChoices(tr("Idioma de DOBBY"), Object.keys(UI_LANGUAGES), UI_LANGUAGES, uiLanguage, value => { setUiLanguage(value); renderSetup(); });
    card.append(language, ...field("owner", "¿Cómo te llamas?", 40, "Así te va a llamar el asistente."));
    next.onclick = guard(async () => {
      if (!String(who.owner || "").trim()) { toast("Escribe tu nombre para seguir."); return; }
      setupInfo.identity = (await api("/api/setup/identity", {owner:who.owner, language:uiLanguage === "en" ? "en" : "es"})).identity;
      setupStep = 1; renderSetup();
    });
  } else if (setupStep === 1) {
    card.append(title("Ponle nombre"), ...field("assistant", "Nombre de tu asistente", 30, "Puedes dejar DOBBY o ponerle el que quieras."),
      ...field("free_mode", "Nombre del modo libre", 30, "En este modo las IA pueden leer y cambiar archivos de tu computadora, siempre pidiéndote permiso. Ponle el nombre que quieras."));
    next.onclick = guard(async () => {
      setupInfo.identity = (await api("/api/setup/identity", {assistant:who.assistant, free_mode:who.free_mode})).identity;
      setupStep = 2; renderSetup();
    });
  } else if (setupStep === 2) {
    card.append(title("Conecta tus IA"), el("p", "Elige al menos una. «Con tu cuenta» usa tu plan de ChatGPT, Claude o Gemini (como en su app) y no cobra aparte. "
      + "«Con clave de API» funciona sin instalar nada; la de Google es gratis y las de OpenAI y Anthropic se pagan por uso.", "fine"));
    for (const provider of ["Gemini", "ChatGPT", "Claude"]) {
      const block = el("article", undefined, "card setup-ai"); block.append(el("h3", provider), connectionMethodBlock(provider, renderSetup)); card.append(block);
    }
    card.append(el("p", "Opcional: instala Ollama (instalar-ollama.cmd) para que DOBBY decida cosas pequeñas en tu computadora sin gastar mensajes.", "fine"));
    next.onclick = () => { setupStep = 3; renderSetup(); };
  } else {
    const ready = (setupInfo?.connections || []).filter(item => item.method !== "off" && (item.method === "api_key" ? item.key_saved : true));
    card.append(title("¡Listo, " + (who.owner || "") + "!"), el("p", "Tu asistente se llama " + (who.assistant || "DOBBY") + ". "
      + "Puedes cambiar los nombres en Ajustes → Dobby y las IA en Ajustes → Conexiones cuando quieras.", "fine"),
      el("p", ready.some(item => item.method === "api_key") ? "Con clave: " + ready.filter(item => item.method === "api_key").map(item => item.provider).join(", ") + "." : "Si elegiste «Con tu cuenta», abre el programa de esa IA e inicia sesión; DOBBY lo detecta solo.", "fine"),
      el("p", "¿Buscas trabajo? En Empleo le cuentas a la IA qué buscas y dónde estás, y ella llena tu búsqueda y tu perfil.", "fine"));
    if (who.author_repo) {
      // 0.1.102: optional and by hand. Nothing is sent by itself: it opens GitHub, where the person decides what to write.
      const hello = el("div", undefined, "setup-hello");
      const say = el("a", "👋 Avisarle al autor que lo instalé", "connection-check");
      say.href = who.author_repo + "/issues/new?labels=instalaciones&title=" + encodeURIComponent("Lo instalé") + "&body="
        + encodeURIComponent("¡Hola! Instalé el proyecto. (Opcional: desde dónde lo usas y para qué.)");
      say.target = "_blank"; say.rel = "noopener noreferrer";
      const star = el("a", "⭐ Darle una estrella", "connection-check"); star.href = who.author_repo; star.target = "_blank"; star.rel = "noopener noreferrer";
      hello.append(el("p", "Opcional: así el autor sabe que hay gente usándolo. Se abre GitHub y tú decides qué escribir; DOBBY no manda nada solo.", "fine"), say, star);
      card.append(hello);
    }
    next.textContent = "Empezar";
    next.onclick = guard(async () => {
      await api("/api/setup/identity", {finish:true});
      location.reload();  // The page is drawn again with the names.
    });
  }
  layer.replaceChildren(dots, card, nav);
}
// ---------- 0.1.102: Empleo de un vistazo ----------
// Four numbers first (week goal, streak, closing soon, best matches), then the funnel of the vacancies by stage, then the
// tools as buttons. A click on a number or a stage shows those vacancies. Dashboards guide: the most important first,
// colour for state, few words (see docs/tablero.md).
const JOB_STAGES = [["nueva","Nuevas","🆕"],["interesa","Me interesan","⭐"],["preparada","Preparadas","📝"],["enviada","Enviadas","📤"],["seguimiento","Seguimiento","💬"]];
const JOB_TOOLS = [["jobs-rate","🎯","¿Me conviene?"],["jobs-cvs","📄","Mis CV"],["jobs-search-preferences","🧭","Qué busco"],["jobs-search-plan","🔎","Buscadores"],["jobs-last-search","🧾","Última búsqueda"]];
function jobDaysLeft(item) {
  const day = String(item.closing || "").slice(0, 10), today = String(jobs?.post_scheduler?.local_now || "").slice(0, 10);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(day) || !/^\d{4}-\d{2}-\d{2}$/.test(today)) return null;
  return Math.round((Date.parse(day + "T00:00:00Z") - Date.parse(today + "T00:00:00Z")) / 86400000);
}
function jobsClosingSoon() {
  return (jobs?.vacancies || []).filter(item => { const left = jobDaysLeft(item); return ["nueva","interesa","preparada"].includes(item.state) && left !== null && left >= 0 && left <= 7; })
    .sort((a, b) => jobDaysLeft(a) - jobDaysLeft(b));
}
function jobsBestMatches() {
  return (jobs?.vacancies || []).filter(item => ["nueva","interesa"].includes(item.state) && (jobRating(item)?.stars || 0) >= 4)
    .sort((a, b) => (b.score || 0) - (a.score || 0));
}
function progressRing(done, goal) {
  const share = Math.max(0, Math.min(1, done / Math.max(1, goal))), size = 64, stroke = 7, radius = (size - stroke) / 2, length = 2 * Math.PI * radius;
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 " + size + " " + size); svg.setAttribute("class", "ring"); svg.setAttribute("aria-hidden", "true");
  for (const [name, dash] of [["ring-track", length], ...(share ? [["ring-fill", length * share]] : [])]) {
    const circle = document.createElementNS("http://www.w3.org/2000/svg", "circle");
    circle.setAttribute("cx", String(size / 2)); circle.setAttribute("cy", String(size / 2)); circle.setAttribute("r", String(radius));
    circle.setAttribute("class", name); circle.setAttribute("stroke-dasharray", dash + " " + length); svg.append(circle);
  }
  return svg;
}
function jobsKpi(kind, value, label, sub, onclick, visual) {
  const card = el("button", undefined, "jobs-kpi " + kind); card.type = "button"; card.dataset.kpi = kind;
  if (visual) card.append(visual);
  const text = el("span", undefined, "jobs-kpi-text"); text.append(el("strong", String(value)), el("span", label, "jobs-kpi-label"), el("span", sub, "jobs-kpi-sub"));
  card.append(text); card.onclick = onclick; card.setAttribute("aria-label", value + " " + label + ". " + sub);
  return card;
}
function showJobsGroup(filter) {
  jobsFilter = filter; renderJobs();
  $("jobs-list")?.scrollIntoView?.({behavior:"smooth", block:"start"});
}
function renderJobsBoard() {
  if (!jobs || !$("jobs-board")) return;
  const start = $("jobs-start"), setup = Boolean(jobs.search_preferences?.needs_setup);
  start.hidden = !setup;
  $("jobs-kpis").hidden = $("jobs-funnel").hidden = setup;  // A new search starts with one question, not a page of zeros.
  $("jobs-start-go").disabled = !$("jobs-start-message").value.trim() || searchAiBusy || jobs.running;
  $("jobs-start-profile").hidden = Boolean(jobs.profile?.available);
  const game = currentGame, week = game?.week, streak = game?.streak;
  const soon = jobsClosingSoon(), best = jobsBestMatches(), nearest = soon.length ? jobDaysLeft(soon[0]) : null;
  const kpis = [];
  if (week) kpis.push(jobsKpi("week" + (week.met ? " met" : streak?.at_risk ? " risk" : ""), week.count + "/" + week.goal, "CVs esta semana",
    week.met ? "¡Meta cumplida!" : weekMissing(week) + " · " + (week.days_left === 0 ? "termina hoy" : week.days_left === 1 ? "queda 1 día" : "quedan " + week.days_left + " días"),
    () => { hideContextualHelp(); tab("game"); }, progressRing(week.count, week.goal)));
  if (streak) kpis.push(jobsKpi("streak", "🔥 " + streak.current, streak.current === 1 ? "semana seguida" : "semanas seguidas",
    "Mejor: " + weeksText(streak.best || streak.current), () => { hideContextualHelp(); tab("game"); }));
  kpis.push(jobsKpi("soon" + (nearest !== null && nearest <= 3 ? " risk" : ""), "⏳ " + soon.length, "cierran pronto",
    nearest === null ? "Nada en los próximos 7 días" : nearest === 0 ? "la primera, hoy" : nearest === 1 ? "la primera, mañana" : "la primera en " + nearest + " días",
    () => showJobsGroup("pronto")));
  kpis.push(jobsKpi("best", "★ " + best.length, "muy buenas para ti", best.length ? "4 o 5 estrellas, sin decidir" : "Ninguna con 4–5 estrellas aún",
    () => showJobsGroup("mejores")));
  $("jobs-kpis").replaceChildren(...kpis);
  const counts = jobs.counts || {}, top = Math.max(1, ...JOB_STAGES.map(([state]) => counts[state] || 0));
  $("jobs-funnel").replaceChildren(...JOB_STAGES.flatMap(([state, label, icon], index) => {
    const stage = el("button", undefined, "jobs-stage stage-" + state + (jobsFilter === state ? " active" : "")); stage.type = "button"; stage.dataset.stage = state;
    const count = counts[state] || 0, bar = el("span", undefined, "jobs-stage-bar"), fill = el("span");
    fill.style.width = Math.round(100 * count / top) + "%"; bar.append(fill);
    stage.append(el("span", icon, "jobs-stage-icon"), el("strong", String(count)), el("span", label, "jobs-stage-label"), bar);
    stage.setAttribute("aria-label", count + " " + label + ": mostrar"); stage.setAttribute("aria-pressed", String(jobsFilter === state));
    stage.onclick = () => showJobsGroup(state);
    return index ? [el("span", "›", "jobs-stage-arrow"), stage] : [stage];
  }));
  $("jobs-tools").replaceChildren(...JOB_TOOLS.map(([id, icon, label]) => {
    const panel = $(id); if (!panel) return el("span");
    panel.classList.add("jobs-tool-panel");
    const extra = id === "jobs-cvs" ? (jobs.cvs || []).length || "" : "";
    const button = el("button", icon + " " + label + (extra ? " · " + extra : ""), "jobs-tool" + (panel.open ? " active" : "")); button.type = "button";
    button.hidden = Boolean(panel.hidden); button.setAttribute("aria-expanded", String(Boolean(panel.open))); button.setAttribute("aria-controls", id);
    button.onclick = () => { panel.open = !panel.open; renderJobsBoard(); if (panel.open) panel.scrollIntoView?.({behavior:"smooth", block:"start"}); };
    return button;
  }));
  const current = document.querySelector(".jobs-current"), plan = $("jobs-search-plan");
  if (current && plan && current.parentElement !== plan) plan.append(current);  // «Configuración actual» lives with the searchers.
}
async function startJobsSearchSetup() {
  // The same proposal as «Pedir cambios con IA»: one short request, and the person checks it before anything is saved.
  $("search-ai-message").value = $("jobs-start-message").value;
  $("search-ai-provider").value = $("jobs-start-provider").value;
  $("jobs-start-status").textContent = "La IA está preparando tu búsqueda…";
  try { await proposeSearchPreferences(); $("jobs-start-status").textContent = $("search-ai-status").textContent; }
  catch (error) { $("jobs-start-status").textContent = error.message; }
}
// ---------- 0.1.102: tu perfil de Empleo, hecho con IA y dibujado en tarjetas ----------
let profileDraft = null, profileBusy = false, profileText = "", profileBuilt = null;
const STUDY = {in_progress:"en curso", completed:"terminado", paused:"en pausa"};
function chips(items, className = "chip-soft") { const row = el("div", undefined, "chip-row"); for (const item of items.filter(Boolean)) row.append(el("span", item, className)); return row; }
// 0.1.103: every chip can be clicked to see where it comes from (a certificate, its date, its state). Orange = a
// certificate is recommended: a language that is not native, or a course, without a proof with a date.
const LANGUAGE_EXAMS = {"inglés":"IELTS, TOEFL o Cambridge", "ingles":"IELTS, TOEFL o Cambridge", "english":"IELTS, TOEFL o Cambridge",
  "alemán":"Goethe-Zertifikat o TestDaF", "aleman":"Goethe-Zertifikat o TestDaF", "francés":"DELF o DALF", "frances":"DELF o DALF",
  "italiano":"CILS o CELI", "portugués":"CELPE-Bras o CAPLE", "japonés":"JLPT", "chino":"HSK", "turco":"TÖMER o YÖS"};
function infoChips(entries) {
  // entries: {label, warn, details:[text]}. One detail open per group; the same chip closes it.
  const wrap = el("div", undefined, "chip-group"), row = el("div", undefined, "chip-row"), detail = el("div", undefined, "profile-detail");
  detail.hidden = true; detail.setAttribute("role", "status");
  let open = null;
  for (const entry of entries.filter(item => item?.label)) {
    const chip = el("button", entry.label, "chip-soft chip-btn" + (entry.warn ? " chip-warn" : "")); chip.type = "button";
    chip.setAttribute("aria-expanded", "false");
    if (entry.warn) chip.title = "Te conviene tener un certificado";
    chip.onclick = () => {
      const closing = open === chip;
      row.querySelectorAll(".chip-btn").forEach(item => { item.classList.remove("open"); item.setAttribute("aria-expanded", "false"); });
      open = closing ? null : chip; detail.hidden = closing;
      if (!closing) {
        chip.classList.add("open"); chip.setAttribute("aria-expanded", "true");
        detail.replaceChildren(el("strong", entry.label), ...(entry.details || []).filter(Boolean).map(text => el("p", text, text.startsWith("🟠") ? "warn-line" : "")));
        if (!(entry.details || []).filter(Boolean).length) detail.append(el("p", "Sin más datos en tu perfil.", "fine"));
      }
    };
    row.append(chip);
  }
  wrap.append(row, detail);
  return wrap;
}
function languageEntry(item) {
  const proofs = (item.proofs || []).map(proof => "📜 " + proof.name + (proof.score != null && proof.score !== "" ? " · " + proof.score : "") + " · " + (proof.date ? "fecha: " + proof.date : "sin fecha"));
  const exams = LANGUAGE_EXAMS[String(item.language || "").toLowerCase()] || "un examen oficial de ese idioma";
  return {label: item.language + (item.level ? " · " + item.level : ""), warn: Boolean(item.recommend), details: [
    item.native ? "Lengua materna." : null, ...proofs,
    item.proofs?.length && !item.checked ? "Estado: falta revisar el documento del certificado." : null,
    item.as_of ? "Nivel según tú en " + item.as_of + "." : null, item.note,
    item.recommend ? "🟠 Te conviene tener un certificado con fecha (" + exams + ") para demostrar tu nivel." : null]};
}
function certificateEntry(item) {
  return {label: item.title, warn: Boolean(item.recommend), details: [
    item.issuer ? "Emitido por " + item.issuer : null, item.date ? "Fecha: " + item.date : "Sin fecha en tu perfil.",
    item.hours ? item.hours + (item.hours === 1 ? " hora" : " horas") + " de curso" : null, item.status ? "Estado: " + item.status : null, item.note,
    item.recommend ? "🟠 Te conviene tener el certificado (con su fecha) a la mano para mostrarlo." : null]};
}
function profileView(profile, draft = false) {
  // The saved profile and the AI's proposal are drawn the same way (both arrive as the same «card»).
  const view = el("div", undefined, "profile-view" + (draft ? " draft" : ""));
  const head = el("div", undefined, "profile-head");
  head.append(el("span", (profile.name || "?").trim().slice(0, 1).toUpperCase(), "profile-avatar"));
  const who = el("div"); who.append(el("strong", profile.name || "Sin nombre"), el("p", profile.summary || "", "fine"));
  head.append(who); view.append(head);
  const grid = el("div", undefined, "profile-grid");
  const box = (icon, title, body) => { const card = el("section", undefined, "profile-card"); card.append(el("h4", icon + " " + title), body); return card; };
  const education = profile.education || [];
  if (education.length) grid.append(box("🎓", "Estudios", infoChips(education.map(item => ({label:item.program || item.institution, details:[
    item.institution ? "En " + item.institution : null, item.status ? "Estado: " + (STUDY[item.status] || item.status) : null]})))));
  const skills = profile.skills || [];
  if (skills.length) { const body = el("div"); for (const area of skills) { body.append(el("p", area.area, "profile-skill-area"), infoChips((area.items || []).map(item => {
    const entry = typeof item === "string" ? {name:item} : item;
    return {label:entry.name, warn:Boolean(entry.recommend), details:[area.evidence ? "Dónde lo usaste: " + area.evidence : null,
      entry.certificate ? "📜 " + entry.certificate : null, entry.recommend ? "🟠 Te conviene terminar o conseguir ese certificado." : null]};
  }))); } grid.append(box("🛠️", "Lo que sabes hacer", body)); }
  const languages = profile.languages || [];
  if (languages.length) grid.append(box("🌍", "Idiomas", infoChips(languages.map(languageEntry))));
  const certificates = profile.certificates || [];
  if (certificates.length) grid.append(box("📜", "Certificados y cursos", infoChips(certificates.map(certificateEntry))));
  const projects = profile.project_cards || [];
  if (projects.length) { const body = el("div", undefined, "profile-projects"); for (const item of projects) { const card = el("article", undefined, "profile-project"); card.append(el("strong", item.title), chips(item.technologies || [], "chip-tech")); body.append(card); } grid.append(box("🚀", "Proyectos", body)); }
  const experience = profile.experience || [];
  if (experience.length) grid.append(box("💼", "Experiencia", infoChips(experience.map(item => ({label:[item.role, item.employer].filter(Boolean).join(" · "),
    details:[item.start ? "Desde " + item.start + (item.end ? " hasta " + item.end : " (sigue)") : null]})))));
  const missing = profile.missing || [];
  if (missing.length) grid.append(box("❓", "Falta preguntarte", chips(missing, "chip-ask")));
  view.append(grid);
  if ([...languages, ...certificates].some(item => item.recommend)) view.append(el("p", "🟠 Naranja: te conviene tener ese certificado (o su fecha). Toca cualquier chip para ver su información.", "fine profile-legend"));
  return view;
}
function profileBuilder() {
  const wrap = el("div", undefined, "profile-builder");
  wrap.append(el("h4", "Crea tu perfil con IA"), el("p", "Pega tu CV o cuéntale de ti: qué estudias, qué sabes hacer, tus proyectos y experiencia. La IA arma tu perfil; tú lo revisas antes de guardarlo. No inventa: lo que falte te lo pregunta.", "fine"));
  const text = el("textarea"); text.id = "profile-builder-text"; text.rows = 6; text.setAttribute("maxlength", "12000");
  text.value = profileText; text.oninput = () => { profileText = text.value; };
  text.setAttribute("placeholder", "Ej.: Soy Ana, estudio Ingeniería Mecatrónica (8.º semestre). Sé PLC (TIA Portal), Python y SolidWorks. Hice un brazo robótico en un hackathon…");
  const label = el("label", "Tu CV o lo que quieras contar"); label.htmlFor = text.id;
  const provider = el("select"); provider.id = "profile-builder-provider";
  for (const [value, name] of [["Automático","Auto"],["Gemini","Gemini"],["ChatGPT","ChatGPT"],["Claude","Claude"]]) { const option = el("option", name); option.value = value; provider.append(option); }
  const go = el("button", profileBusy ? "Armando…" : "Armar mi perfil con IA", "primary"); go.type = "button"; go.disabled = profileBusy;
  const status = el("p", "", "fine"); status.setAttribute("role", "status");
  go.onclick = guard(async () => {
    if (text.value.trim().length < 30) { status.textContent = "Cuéntale un poco más (al menos un par de líneas)."; return; }
    profileBusy = true; go.disabled = true; go.textContent = "Armando…"; status.textContent = "Una consulta a la IA…";
    try { profileDraft = await trackedTask("Empleo · tu perfil con IA", task => api("/api/jobs/profile/propose", {text:text.value, provider:provider.value}, {"X-Dobby-Task":task})); }
    catch (error) { status.textContent = error.message; return; }
    finally { profileBusy = false; }
    renderJobs();
  });
  const actions = el("div", undefined, "jobs-actions"); const pick = el("label", "IA"); pick.append(provider); actions.append(pick, go);
  wrap.append(label, text, actions, status);
  if (profileDraft) {
    wrap.append(el("p", "Propuesta de " + profileDraft.provider + ". Revísala; si algo está mal, corrige el texto de arriba y vuelve a armarla.", "fine"), profileView(profileDraft.card || {}, true));
    const save = el("button", "Guardar mi perfil", "primary"); save.type = "button";
    save.onclick = guard(async () => { await api("/api/jobs/profile/save", {profile:profileDraft.profile}); profileDraft = null; profileText = ""; toast("Perfil guardado."); await refreshJobs(); });
    const discard = el("button", "Descartar"); discard.type = "button"; discard.onclick = () => { profileDraft = null; renderJobs(); };
    const row = el("div", undefined, "jobs-actions"); row.append(save, discard); wrap.append(row);
  }
  return wrap;
}
// ---------- Empleo ----------
let jobs = null, jobsFilter = "destacadas", jobsTimer = null, jobsDecision = null, jobsRefreshRevision = 0;
let currentGame = null, gameRevision = 0;
const openDrafts = new Set();
let editorialProject = null, editorialDirty = false, monthlyDirty = false;
let scheduleEditors = new Map(), scheduleSelected = new Set(), scheduleReview = null, scheduleRevision = 0, scheduleSaving = false;
const jobStateNames = {nueva:"Nueva", interesa:"Me interesa", preparada:"Candidatura preparada", enviada:"Enviada", seguimiento:"En seguimiento", descartada:"Descartada", caducada:"Caducada"};
const jobFilters = {nueva:["nueva"], interesa:["interesa"], proceso:["preparada","enviada","seguimiento"], descartada:["descartada","caducada"],
  preparada:["preparada"], enviada:["enviada"], seguimiento:["seguimiento"]};  // The last three: the stages of the funnel (0.1.102).
async function refreshJobs() {
  const revision = ++jobsRefreshRevision, gameAtStart = gameRevision;
  const result = await api("/api/jobs/state" + (jobsFilter === "descartada" ? "?all=1" : ""));
  if (revision !== jobsRefreshRevision || !Array.isArray(result?.drafts)) return;
  jobs = result;
  if (gameAtStart === gameRevision && result.game) {
    currentGame = result.game;
    gameRevision++;
  }
  renderJobs();
  updatePostAlerts();
  clearTimeout(jobsTimer);
  // While a search runs, the panel follows its progress.
  if ((jobs.running || jobs.monthly?.running || jobs.drafts?.some(draft => ["scheduled","publishing"].includes(draft.publish_state))) && $("utility-panel").dataset.tab === "jobs")
    jobsTimer = setTimeout(() => refreshJobs().catch(() => {}), jobs.running || jobs.monthly?.running ? 3000 : 15000);
  return jobs;
}
let postAlertSeen = new Set(), postAlertAction = false, postAlertTimer = null, postAlertRender = "";
function pendingPostAlerts() {
  return (jobs?.drafts || []).filter(draft => !draft.published_at && !draft.deleted_at && ["missed","needs_review"].includes(draft.schedule?.status))
    .sort((a,b) => a.schedule.scheduled_at.localeCompare(b.schedule.scheduled_at));
}
function postAlertKey(draft) { return [draft.schedule.id,draft.schedule.status,draft.schedule.scheduled_at].join(":"); }
function updatePostAlerts(force = false) {
  const pending = pendingPostAlerts(), dialog = $("post-alerts-dialog"), badge = $("post-alerts-open");
  badge.hidden = !pending.length; badge.textContent = "Posts pendientes · " + pending.length;
  if (!pending.length) { if (dialog.open) dialog.close(); postAlertRender=""; return; }
  const unseen = pending.some(draft => !postAlertSeen.has(postAlertKey(draft)));
  if (!dialog.open && (!force && !unseen || postAlertAction || document.querySelector("dialog[open]"))) return;
  const fingerprint = JSON.stringify([pending,jobs.linkedin?.connected,jobs.linkedin?.name]);
  if (postAlertRender !== fingerprint) {
    postAlertRender=fingerprint;
    $("post-alerts-list").replaceChildren(...pending.map(draft => {
      const row=el("section",undefined,"post-alert-item");
      row.append(el("h3",draft.title),el("p","Horario previsto: " + localTime(draft.schedule.scheduled_at),"fine"),
        el("p",draft.schedule.error || "El envío quedó pendiente de revisión."));
      const ready = !draft.publish_state && jobs.linkedin?.connected;
      if (draft.publish_state === "uncertain") row.append(el("p","El envío pudo haberse completado. Comprueba tu perfil antes de preparar otra publicación; aquí no se reenvía.","fine"));
      if (!jobs.linkedin?.connected) row.append(el("p","Reconecta LinkedIn antes de publicar o confirmar otro horario.","fine"));
      else row.append(el("p","Cuenta actual: " + jobs.linkedin.name + (draft.schedule.owner_name && draft.schedule.owner_name !== jobs.linkedin.name ? ". El horario original era de " + draft.schedule.owner_name + "." : "."),"fine"));
      const actions=el("div",undefined,"jobs-actions");
      for (const [action,label] of [["publish","Publicar ahora"],["schedule","Cambiar fecha"]]) {
        const button=el("button",label,action==="publish"?"primary":""); button.type="button"; button.disabled=!ready || postAlertAction;
        button.setAttribute("data-post-action",action); button.setAttribute("data-draft-id",draft.id);
        button.onclick=guard(()=>actOnPostAlert(draft.id,action)); actions.append(button);
      }
      const profile=safeLinkedinProfile(jobs.linkedin?.profile_url);
      if(profile){const link=el("a","Revisar mi perfil ↗","button-link");link.href=profile;link.target="_blank";link.rel="noopener noreferrer";actions.append(link);}
      row.append(actions);return row;
    }));
  }
  if (!dialog.open) dialog.showModal();
  pending.forEach(draft => postAlertSeen.add(postAlertKey(draft)));
}
async function actOnPostAlert(id,action) {
  if (postAlertAction) return;
  postAlertAction=true;
  try {
    const current=await refreshJobs();
    if (!current) throw new Error("No se pudo comprobar el estado actual. Vuelve a intentarlo.");
    const draft=pendingPostAlerts().find(item=>item.id===id);
    if (!draft || draft.publish_state || !jobs.linkedin?.connected) { toast("Cambió el estado del post. Revisa sus pendientes y la conexión."); return; }
    $("post-alerts-dialog").close();
    if(action==="publish") await publishDraft(draft);
    else openPostSchedule(id);
  } finally { postAlertAction=false; postAlertRender=""; updatePostAlerts(); }
}
async function checkPostAlerts() {
  clearTimeout(postAlertTimer);
  try { if (!document.hidden) await refreshJobs(); } catch {}
  if (!document.hidden) postAlertTimer=setTimeout(checkPostAlerts,60000);
}
async function downloadPostReminder(id) {
  const result=await api("/api/linkedin/schedule/calendar?id="+encodeURIComponent(id));
  const url=URL.createObjectURL(new Blob([result.calendar],{type:"text/calendar;charset=utf-8"}));
  const link=el("a");link.href=url;link.download=result.filename;link.click();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
  toast("Importa el archivo en el calendario de tu celular. Si cambias la fecha, sustituye el recordatorio anterior.");
}
$("post-alerts-open").onclick=()=>updatePostAlerts(true);
$("imports-reminder-open").onclick = () => { tab("history"); $("imports").open = true; };
$("post-alerts-later").onclick=()=>$("post-alerts-dialog").close();
document.addEventListener("close",()=>setTimeout(()=>updatePostAlerts(),0),true);
document.addEventListener("DOMContentLoaded",()=>checkPostAlerts());
document.addEventListener("visibilitychange",()=>{ if(document.hidden) clearTimeout(postAlertTimer); else checkPostAlerts(); });
// The deadline counted from today's local date, the same day the server uses to archive what closed.
function jobClosingText(item) {
  if (!item.closing) return null;
  const day = String(item.closing).slice(0, 10), today = String(jobs?.post_scheduler?.local_now || "").slice(0, 10);
  let text = "Cierra " + item.closing;
  if (/^\d{4}-\d{2}-\d{2}$/.test(day) && /^\d{4}-\d{2}-\d{2}$/.test(today)) {
    const days = Math.round((Date.parse(day + "T00:00:00Z") - Date.parse(today + "T00:00:00Z")) / 86400000);
    text = days < 0 ? "Cerró el " + day : days === 0 ? "Cierra hoy (" + day + ")" : days === 1 ? "Cierra mañana (" + day + ")"
      : days <= 7 ? "Cierra en " + days + " días (" + day + ")" : "Cierra " + day;
  }
  return text + (item.closing_from_ad ? " · según el anuncio" : "");
}
function jobList(title, items, className) {
  if (!items?.length) return null;
  const box = el("div", undefined, "job-notes " + className);
  box.append(el("h4", title));
  const list = el("ul"); items.forEach(item => list.append(el("li", item))); box.append(list);
  return box;
}
const openJobRequirements = new Set();
function featuredJobs(last) {
  const selection = jobs.featured || last?.report?.selection;
  const raw = selection?.items || (last?.report?.top || []).map(id => ({id,origin:"local",reason:"Orden local de un informe anterior; aún sin revisión IA."}));
  const available = new Map(jobs.vacancies.filter(item => !["descartada","caducada","enviada","seguimiento"].includes(item.state)).map(item => [item.id,item]));
  const seen = new Set(), items=[];
  for (const choice of raw) {
    if (!available.has(choice.id) || seen.has(choice.id)) continue;
    seen.add(choice.id);items.push({...choice, origin:choice.origin === "ChatGPT" ? "ChatGPT" : "local"});
    if (items.length === 10) break;
  }
  return {...selection, items, available};
}
const searchPreferenceFields={country:"search-country",city:"search-city",ideal_min:"search-ideal-min",ideal_max:"search-ideal-max",max_hours:"search-max-hours",leave_by:"search-leave-by",notes:"search-notes",profile_description:"search-profile-description",areas:"search-areas",adjacent:"search-adjacent",keywords:"search-keywords",sites:"search-sites",excluded:"search-excluded"};
const searchPreferenceLists=new Set(["areas","adjacent","keywords","sites","excluded"]);
let searchPreferencesDirty=false, searchPreferencesSaving=false, searchPreferencesRevision=null;
let searchAiBusy=false, searchAiRequest=null, searchAiProposal=null, renderedJobsFilter=null;
function searchCountryIsUK(value) {return ["gb","uk","reino unido","united kingdom","great britain"].includes(String(value || "").trim().toLowerCase());}
function fillSearchPreferences() {
  const config=jobs?.search_preferences;
  if(!config) return;
  const value=config.preferences;
  for(const [key,id] of Object.entries(searchPreferenceFields)) $(id).value=searchPreferenceLists.has(key) ? (value[key] || []).join("\n") : value[key] ?? "";
  for(const mode of ["onsite","hybrid","remote"]) $("search-"+mode).checked=(value.work_modes || []).includes(mode);
  $("search-exclude-senior").checked=value.exclude_senior;
  searchPreferencesRevision=config.revision;
}
function searchPreferencesForm() {
  const form={};
  for(const [key,id] of Object.entries(searchPreferenceFields)) {
    const value=$(id).value;
    form[key]=searchPreferenceLists.has(key) ? value.split(/\r?\n/).map(v=>v.trim()).filter(Boolean) : ["ideal_min","ideal_max","max_hours"].includes(key) ? Number(value) : value;
  }
  form.work_modes=["onsite","hybrid","remote"].filter(mode=>$("search-"+mode).checked);
  form.exclude_senior=$("search-exclude-senior").checked;
  return form;
}
function renderSearchPreferences() {
  const config=jobs?.search_preferences;
  if(!config) return;
  const value=config.preferences;
  $("jobs-preferences-summary").textContent=" · "+value.city+", "+value.country+" · hasta "+value.max_hours+" h";
  if(!searchPreferencesDirty && !searchPreferencesSaving && !searchAiBusy) fillSearchPreferences();
  const locked=jobs.running || searchPreferencesSaving || searchAiBusy;
  for(const id of [...Object.values(searchPreferenceFields),"search-onsite","search-hybrid","search-remote","search-exclude-senior"]) $(id).disabled=locked;
  for(const id of ["search-ai-message","search-ai-provider"]) $(id).disabled=locked;
  $("search-ai-propose").disabled=locked || !$("search-ai-message").value.trim();
  $("search-ai-propose").textContent=searchAiBusy ? "Preparando…" : "Proponer con IA";
  $("search-preferences-save").disabled=locked || !searchPreferencesDirty;
  $("search-preferences-reload").disabled=locked;
  $("search-preferences-save").textContent=searchPreferencesSaving ? "Guardando…" : "Guardar criterios";
  $("jobs-preferences-notice").hidden=!config.changed_since_search;
  $("jobs-preferences-notice").textContent=config.changed_since_search ? "Criterios actualizados. Ofertas guardadas reevaluadas localmente; Buscar ahora consultará la nueva zona." : "";
}
async function saveSearchPreferences() {
  if(searchPreferencesSaving || searchAiBusy || jobs?.running) return;
  const preferences=searchPreferencesForm(), revision=searchPreferencesRevision;
  searchPreferencesSaving=true;renderSearchPreferences();$("jobs-run").disabled=true;
  try {
    const result=await api("/api/jobs/search/preferences",{preferences,revision});
    jobs.search_preferences={...jobs.search_preferences,...result};
    searchPreferencesDirty=false;
    $("search-preferences-status").textContent="Guardado. Se aplicará a la próxima búsqueda; guardar no usa IA.";
    await refreshJobs();
  } finally {searchPreferencesSaving=false;renderSearchPreferences();$("jobs-run").disabled=Boolean(jobs?.running);}
}

function searchFormKey(form) {return JSON.stringify(Object.keys(form).sort().map(key=>[key,form[key]]));}
function showSearchProposal(result) {
  searchAiProposal=result;
  const box=$("search-ai-review-changes");box.replaceChildren();
  const show=value=>Array.isArray(value) ? value.map(v=>({onsite:"Presencial",hybrid:"Híbrido",remote:"Remoto"}[v] || v)).join(" · ") : typeof value==="boolean" ? value ? "Sí" : "No" : String(value || "Sin especificar");
  for(const change of result.changes || []) {
    const row=el("section",undefined,"search-ai-change");row.append(el("h3",change.label),el("p","Antes: "+show(change.before),"fine"),el("p","Después: "+show(change.after)));box.append(row);
  }
  if(!box.children.length)box.append(el("p","No hay cambios propuestos."));
  const usage=result.usage?.totalTokens;
  $("search-ai-review-source").textContent=(result.cached ? "Propuesta recuperada · sin consulta adicional. " : "Propuesta de ")+result.provider+" · "+result.model+(Number.isFinite(usage) ? " · "+usage.toLocaleString()+" tokens" : " · tokens no disponibles");
  $("search-ai-review-question").textContent=result.question || "";
  $("search-ai-review-error").textContent="";
  $("search-ai-review-save").disabled=!(result.changes || []).length;
  $("search-ai-review").showModal();$("search-ai-review").scrollTop=0;
}
async function proposeSearchPreferences() {
  if(searchAiBusy || searchPreferencesSaving || jobs?.running || !jobs?.search_preferences)return;
  const form=searchPreferencesForm(),message=$("search-ai-message").value,provider=$("search-ai-provider").value,revision=searchPreferencesRevision;
  const key=JSON.stringify({form:searchFormKey(form),message,provider,revision});
  if(searchAiRequest?.key!==key)searchAiRequest={key,id:crypto.randomUUID()};
  const request=searchAiRequest;
  searchAiBusy=true;renderSearchPreferences();$("jobs-run").disabled=true;
  $("search-ai-status").textContent="Preparando una propuesta con una sola conexión…";
  try {
    const result=await trackedTask("Empleo · criterios",task=>api("/api/jobs/search/propose",{id:request.id,preferences:form,message,provider,revision},{"X-Dobby-Task":task}));
    if(searchFormKey(searchPreferencesForm())!==searchFormKey(form) || jobs.search_preferences.revision!==revision || $("utility-panel").dataset.tab!=="jobs") {
      $("search-ai-status").textContent="La propuesta llegó, pero el formulario o la pantalla cambió. No se aplicó nada.";return;
    }
    $("search-ai-status").textContent=result.cached ? "Propuesta recuperada sin otra consulta. Revisa antes de guardar." : "Propuesta lista. Todavía no se cambió nada.";
    showSearchProposal({...result,sourceFormKey:searchFormKey(form)});
  } catch(error) {
    $("search-ai-status").textContent=failureLine(error);
    if(error.status && error.code!=="proposal_pending")searchAiRequest=null; // Red o petición aún activa: comprobar el mismo ID, sin duplicar la consulta.
  } finally {searchAiBusy=false;renderSearchPreferences();$("jobs-run").disabled=Boolean(jobs?.running || searchPreferencesSaving);}
}
async function saveSearchProposal() {
  const proposal=searchAiProposal;
  if(!$("search-ai-review").open || !proposal?.changes?.length || searchPreferencesSaving)return;
  if(searchFormKey(searchPreferencesForm())!==proposal.sourceFormKey || searchPreferencesRevision!==proposal.revision) {
    $("search-ai-review-error").textContent="El formulario cambió. Vuelve sin guardar y revisa los criterios.";return;
  }
  searchPreferencesSaving=true;$("search-ai-review-save").disabled=true;$("search-ai-review-cancel").disabled=true;renderSearchPreferences();
  try {
    const result=await api("/api/jobs/search/preferences",{preferences:proposal.preferences,revision:proposal.revision});
    jobs.search_preferences={...jobs.search_preferences,...result};searchPreferencesDirty=false;
    $("search-ai-review").close();
    $("search-ai-status").textContent="Cambios guardados. Guardar no consultó otra IA ni inició una búsqueda.";
    try {await refreshJobs();} catch {toast("Los cambios están guardados; no se pudo actualizar la lista de vacantes.");}
  } catch(error) {$("search-ai-review-error").textContent=error.message;}
  finally {searchPreferencesSaving=false;$("search-ai-review-cancel").disabled=false;$("search-ai-review-save").disabled=false;renderSearchPreferences();}
}

function renderJobSearches(last) {
  const plan=$("jobs-search-plan-body"); plan.replaceChildren();
  for (const source of jobs.search_plan || []) {
    const group=el("section",undefined,"job-query-group");group.append(el("h4",source.name),el("p",source.where || "","fine"));
    group.append(el("p",(source.terms || []).join(" · ")),el("p",source.filters || "","fine"));plan.append(group);
  }
  if (!plan.children.length) plan.append(el("p","La configuración de búsqueda no quedó registrada en esta versión.","fine"));
  const trace=$("jobs-search-queries");trace.replaceChildren();
  for (const source of last?.sources || []) {
    const group=el("section",undefined,"job-query-group");group.append(el("h4",source.name));
    if (!source.queries?.length) group.append(el("p",source.error || "Consultas no registradas en esta búsqueda.","fine"));
    else {
      const list=el("ul");
      for (const query of source.queries) {
        const names={distance_miles:"radio (millas)",distance:"radio",results_max:"máximo",results_per_page:"máximo",max_days_old:"antigüedad máxima (días)",what_and:"incluye",part_time:"tiempo parcial"};
        const filters=Object.entries(query.filters || {}).filter(([key])=>Object.hasOwn(names,key)).map(([key,value])=>names[key]+": "+(key==="part_time" ? value ? "sí" : "no" : value)).join(", ");
        list.append(el("li",[query.terms,query.where,filters,query.status].filter(Boolean).join(" · ")));
      }
      group.append(list);
      if(source.queries_truncated) group.append(el("p","Se conservan hasta 40 consultas; la lista está recortada.","fine"));
    }
    trace.append(group);
  }
  if(!trace.children.length) trace.append(el("p","Todavía no hay consultas ejecutadas.","fine"));
}
function jobRequirements(item) {
  const detail=el("details",undefined,"job-requirements"), summary=el("summary");
  const rows=item.requirements?.items || [], pending=rows.filter(row=>row.status==="por_confirmar").length;
  summary.textContent="Requisitos y tu perfil"+(pending ? " · "+pending+" por confirmar" : "");
  summary.setAttribute("data-help","job-requirements-help");summary.setAttribute("aria-describedby","job-requirements-help");
  detail.dataset.id=item.id;detail.open=openJobRequirements.has(item.id);
  detail.addEventListener("toggle",()=>{if(detail.open)openJobRequirements.add(item.id);else openJobRequirements.delete(item.id);});
  detail.append(summary);summary.append(helpDot("job-requirements-help"));
  const labels={cumple:"Cumples · con evidencia",no_cumple:"No cumple con tu perfil o disponibilidad",por_confirmar:"Falta confirmar"};
  for(const row of rows) {
    const box=el("div",undefined,"job-requirement-row"), status=Object.hasOwn(labels,row.status)?row.status:"por_confirmar";
    box.append(el("strong",row.requirement),el("span",labels[status],"requirement-state "+status),
      el("p","Oferta: "+row.offer_evidence,"fine"),el("p","Tu perfil: "+row.profile_evidence,"fine"),
      el("span",row.importance || "No especificado","fine"));detail.append(box);
  }
  detail.append(el("p",item.requirements?.note || "No quedaron requisitos detallados en este resumen. Revisa el anuncio completo; no se consideran cumplidos por omisión.","fine"));
  return detail;
}
const openCompanies = new Set(), jobInsightBusy = new Set(), companyBusy = new Set();
let jobsTab = "vacancies";
function showJobsTab(name) {
  jobsTab = ["vacancies","linkedin","projects"].includes(name) ? name : "vacancies";
  document.querySelectorAll("button[data-jobs-tab]").forEach(button => {
    const active = button.dataset.jobsTab === jobsTab;
    button.classList.toggle("active", active); button.setAttribute("aria-selected", String(active)); button.setAttribute("tabindex", active ? "0" : "-1");
    // On a narrow screen the tabs scroll sideways: keep the chosen one in sight.
    if (active && button.parentElement && button.parentElement.scrollWidth > button.parentElement.clientWidth)
      button.parentElement.scrollLeft = Math.max(0, button.offsetLeft - 16);
  });
  for (const id of ["vacancies","linkedin","projects"]) $("jobs-tab-" + id).hidden = id !== jobsTab;
  $("utility-panel").dataset.jobsTab = jobsTab; applySectionScopes();
}
function starText(stars) { return "★".repeat(stars) + "☆".repeat(5 - stars); }
// The AI's view replaces DOBBY's estimate when there is one; both say whose they are.
function jobRating(item) {
  const ai = item.insight, local = item.stars;
  if (ai?.stars) return {stars:ai.stars, fit:ai.fit, chance:ai.chance, why:ai.why, who:"según " + (ai.provider || "la IA")};
  if (local?.stars) return {stars:local.stars, fit:local.fit, chance:local.chance, why:local.why, who:"estimación de DOBBY, sin IA"};
  return null;
}
function jobStars(item) {
  const rating = jobRating(item);
  if (!rating) return null;
  const stars = el("span", starText(rating.stars), "job-stars s" + rating.stars);
  stars.setAttribute("role", "img"); stars.setAttribute("aria-label", rating.stars + " de 5 estrellas: qué tan recomendable es intentar aplicar");
  stars.title = rating.stars + " de 5 · " + rating.who + (rating.why ? ". " + rating.why : "");
  return stars;
}
// Tus CV (0.1.88): the list of CVs, each with its focus; «CV para esta plaza» checks it before writing a new one.
const cvBusy = new Map(), cvResults = new Map(), cvEditing = new Set();
let cvAdding = false;
const cvLanguages = {en:"Inglés", es:"Español"};
function cvFileUrl(cv, show = false) {
  const base = "/api/jobs/cv/file?id=" + encodeURIComponent(cv.id);
  return cv.pdf ? base + (show ? "&ver=1" : "") : base + "&kind=html";
}
function cvLinks(cv) {
  const box = el("span", undefined, "cv-links");
  if (cv.pdf) { const get = el("a", "Descargar PDF", "button-link"); get.href = cvFileUrl(cv); get.setAttribute("download", ""); box.append(get); }
  const see = el("a", cv.pdf ? "Ver" : "Ver para imprimir", cv.pdf ? "link-button" : "button-link"); see.href = cvFileUrl(cv, true); see.target = "_blank"; see.rel = "noopener";
  box.append(see);
  return box;
}
function cvChips(cv) {
  const chips = el("span", undefined, "cv-chips");
  chips.append(el("span", cv.focus, "job-chip strong"), el("span", cvLanguages[cv.language] || cv.language, "job-chip"));
  if (cv.pages) chips.append(el("span", cv.pages === 1 ? "1 página" : cv.pages + " páginas", "job-chip" + (cv.pages > 1 ? " warn" : "")));
  return chips;
}
function cvRow(cv, removed = false) {
  const row = el("div", undefined, "cv-row"); row.dataset.id = cv.id;
  const main = el("div", undefined, "cv-main");
  main.append(el("strong", cv.title), cvChips(cv));
  const facts = [cv.source === "dobby" ? "Hecho por DOBBY" + (cv.provider ? " con " + cv.provider : "") : "Subido por ti", localTime(cv.created_at)];
  if (cv.vacancy_title) facts.push("para «" + cv.vacancy_title + "»");
  if (cv.used?.length) facts.push("usado en " + cv.used.length + (cv.used.length === 1 ? " plaza" : " plazas"));
  if (cv.source !== "dobby" && !cv.text_chars) facts.push("DOBBY no pudo leer su texto: no lo compara");
  main.append(el("p", facts.join(" · "), "fine"));
  row.append(main);
  const actions = el("div", undefined, "cv-actions");
  if (removed) {
    const back = el("button", "Volver a la lista", "link-button"); back.type = "button";
    back.onclick = guard(async () => { await api("/api/jobs/cvs/restore", {id:cv.id}); await refreshJobs(); });
    actions.append(back); row.append(actions); return row;
  }
  if (cvEditing.has(cv.id)) {
    const focus = el("input"); focus.value = cv.focus; focus.maxLength = 80; focus.setAttribute("aria-label", "A qué va dirigido «" + cv.title + "»"); focus.setAttribute("list", "cv-focus-hints");
    const language = el("select"); language.setAttribute("aria-label", "Idioma de «" + cv.title + "»");
    Object.entries(cvLanguages).forEach(([value, name]) => { const option = el("option", name); option.value = value; language.append(option); });
    language.value = cv.language;
    const save = el("button", "Guardar", "primary"); save.type = "button";
    save.onclick = guard(async () => { await api("/api/jobs/cvs/update", {id:cv.id, focus:focus.value, language:language.value}); cvEditing.delete(cv.id); await refreshJobs(); });
    const cancel = el("button", "Cancelar", "link-button"); cancel.type = "button";
    cancel.onclick = () => { cvEditing.delete(cv.id); renderCvList(); };
    actions.append(focus, language, save, cancel);
  } else {
    const edit = el("button", "Cambiar enfoque", "link-button"); edit.type = "button";
    edit.onclick = () => { cvEditing.add(cv.id); renderCvList(); };
    const remove = el("button", "Quitar", "link-button"); remove.type = "button"; remove.title = "Sale de la lista; su archivo se queda en data/empleo/cvs.";
    remove.onclick = guard(async () => { await api("/api/jobs/cvs/remove", {id:cv.id}); await refreshJobs(); });
    actions.append(cvLinks(cv));
    if (cv.editable) actions.append(cvPickButton(cv));
    actions.append(edit, remove);
  }
  row.append(actions);
  if (cvPicking.has(cv.id)) row.append(cvPickPanel(cv));
  return row;
}

// Elegir viñetas (0.1.104), like a friend's project: the AI proposes more bullets and projects than fit; you switch them on and
// off, see which ones the AI chose (✨ IA), and DOBBY prints the PDF again without asking any AI.
const cvPicking = new Map();
const CV_WORDS = 560;  // About one A4 page with DOBBY's layout.
function cvWordsOn(parts) {
  const count = text => String(text || "").split(/\s+/).filter(Boolean).length;
  return ["education", "experience"].reduce((sum, key) => sum + (parts[key] || []).filter(row => row.on)
    .reduce((total, row) => total + count([row.title, row.place, row.dates].join(" ")) + row.points.filter(point => point.on).reduce((n, point) => n + count(point.text), 0), 0), 0);
}
function cvPickButton(cv) {
  const open = cvPicking.has(cv.id), button = el("button", open ? "Cerrar viñetas" : "✏️ Elegir viñetas", "link-button"); button.type = "button";
  button.title = "Prende o apaga viñetas y proyectos; DOBBY rehace el PDF sin usar IA.";
  button.setAttribute("aria-expanded", String(open));
  button.onclick = guard(async () => {
    if (cvPicking.has(cv.id)) { cvPicking.delete(cv.id); renderCvList(); return; }
    await loadCvPicker(cv);
  });
  return button;
}
async function loadCvPicker(cv) {
  const parts = await api("/api/jobs/cvs/bullets", {id:cv.id});
  cvPicking.set(cv.id, {parts:{education:parts.education, experience:parts.experience}, other:0, saved:"", note:""});
  const pick = cvPicking.get(cv.id);
  pick.other = parts.words - cvWordsOn(pick.parts); pick.saved = JSON.stringify(pick.parts);
  renderCvList();
}
async function openCvPicker(cv) {
  // From «CV para esta plaza»: open Tus CV with that CV's bullets ready.
  if (!cvPicking.has(cv.id)) await loadCvPicker(cv);
  const box = $("jobs-cvs"); if (box) box.open = true;
  const row = [...($("jobs-cvs-list")?.querySelectorAll(".cv-row") || [])].find(item => item.dataset.id === cv.id);
  row?.scrollIntoView?.({behavior:"smooth", block:"start"});
}
function cvPickPanel(cv) {
  const pick = cvPicking.get(cv.id), parts = pick.parts, panel = el("div", undefined, "cv-pick");
  const head = el("div", undefined, "cv-pick-head");
  head.append(el("strong", "Elige qué va en este CV"), el("span", "✨ IA = lo que eligió la IA", "cv-pick-ai"));
  panel.append(head);
  const section = (key, title) => {
    if (!(parts[key] || []).length) return;
    panel.append(el("h4", title));
    parts[key].forEach((row, index) => {
      const card = el("div", "", "cv-pick-entry" + (row.on ? "" : " off"));
      const line = el("label", undefined, "cv-pick-title"), box = el("input"); box.type = "checkbox"; box.checked = row.on;
      box.setAttribute("aria-label", "Incluir «" + row.title + "»");
      box.onchange = () => { row.on = box.checked; renderCvList(); };
      line.append(box, el("b", row.title));
      if (row.place || row.dates) line.append(el("span", [row.place, row.dates].filter(Boolean).join(" · "), "fine"));
      if (row.ai) line.append(el("span", "✨ IA", "cv-ai-badge"));
      card.append(line);
      if (row.points.length) {
        const chips = el("div", undefined, "cv-pick-points");
        row.points.forEach((point, number) => {
          const chip = el("button", undefined, "cv-point" + (point.on ? " on" : "")); chip.type = "button"; chip.disabled = !row.on;
          chip.setAttribute("aria-pressed", String(point.on));
          chip.append(el("span", point.on ? "✓" : "＋", "cv-point-mark"), el("span", point.text));
          if (point.ai) chip.append(el("span", "✨ IA", "cv-ai-badge"));
          chip.onclick = () => { point.on = !point.on; renderCvList(); };
          chips.append(chip);
        });
        card.append(chips);
        const on = row.points.filter(point => point.on).length;
        if (row.on && on > 4) card.append(el("p", on + " viñetas: con más de 4 el CV se alarga. Lo normal son 2–4.", "cv-pick-warn"));
        if (row.on && !on && !index && key === "experience") card.append(el("p", "Sin viñetas, este proyecto solo muestra su título.", "fine"));
      }
      panel.append(card);
    });
  };
  section("education", "Formación");
  section("experience", "Proyectos y experiencia");
  const words = pick.other + cvWordsOn(parts), changed = JSON.stringify(parts) !== pick.saved;
  const foot = el("div", undefined, "cv-pick-foot");
  foot.append(el("span", "≈ " + words + " palabras" + (words > CV_WORDS ? " · puede pasar de una página" : " · cabe en una página"), "cv-pick-words" + (words > CV_WORDS ? " warn" : "")));
  const ai = el("button", "Volver a lo de la IA", "link-button"); ai.type = "button";
  ai.onclick = () => { ["education", "experience"].forEach(key => (parts[key] || []).forEach(row => { row.on = row.ai; row.points.forEach(point => { point.on = point.ai; }); })); renderCvList(); };
  const save = el("button", pick.saving ? "Rehaciendo el PDF…" : "Guardar y rehacer PDF", "primary"); save.type = "button"; save.disabled = pick.saving || !changed;
  save.onclick = guard(async () => {
    pick.saving = true; pick.note = ""; renderCvList();
    const choice = key => (parts[key] || []).map(row => ({on:row.on, points:row.points.map(point => point.on)}));
    try {
      const result = await api("/api/jobs/cvs/choose", {id:cv.id, education:choice("education"), experience:choice("experience")});
      pick.parts = {education:result.education, experience:result.experience}; pick.other = result.words - cvWordsOn(pick.parts); pick.saved = JSON.stringify(pick.parts);
      pick.note = !result.printed ? "Guardado. No encontré Chrome ni Edge para el PDF: usa «Ver para imprimir»."
        : result.pages > 1 ? "Guardado, pero ocupa " + result.pages + " páginas: apaga algunas viñetas." : "Listo: el PDF se rehízo en 1 página.";
      await refreshJobs();
    } catch (error) { pick.note = failureLine(error); }
    finally { pick.saving = false; renderCvList(); }
  });
  foot.append(ai, save);
  panel.append(foot);
  if (pick.note) panel.append(el("p", pick.note, "fine cv-pick-note"));
  return panel;
}
function renderCvList() {
  const state = jobs?.cvs || {items:[], removed:[], focus_hints:[]}, items = state.items || [], removed = state.removed || [];
  $("jobs-cvs-count").textContent = items.length ? "· " + items.length : "· todavía ninguno";
  const list = $("jobs-cvs-list");
  list.replaceChildren(...(items.length ? items.map(cv => cvRow(cv)) :
    [el("p", "Aún no hay CV en la lista. Agrega los que ya tienes, o pulsa «CV para esta plaza» en una vacante y DOBBY hará uno.", "fine")]));
  if (removed.length) {
    const gone = el("details", undefined, "cv-removed"); gone.append(el("summary", "Quitados · " + removed.length), ...removed.map(cv => cvRow(cv, true)));
    list.append(gone);
  }
  $("cv-focus-hints").replaceChildren(...(state.focus_hints || []).map(hint => { const option = el("option"); option.value = hint; return option; }));
  $("cv-add").disabled = cvAdding || !$("cv-file").files?.length || !$("cv-focus").value.trim();
  $("cv-add").textContent = cvAdding ? "Agregando…" : "Agregar a la lista";
}
async function pdfText(file) {
  // What the CV says, read here with PDF.js (no AI), so DOBBY can compare it with each plaza.
  const doc = await openPdf(file), parts = [];
  try {
    for (let number = 1; number <= Math.min(doc.numPages, 4); number++) {
      const content = await (await doc.getPage(number)).getTextContent();
      parts.push(content.items.map(item => item.str + (item.hasEOL ? "\n" : " ")).join(""));
    }
  } finally { doc.destroy?.(); }
  return parts.join("\n").replace(/[ \t]+/g, " ").trim().slice(0, 20000);
}
async function addCv() {
  const file = $("cv-file").files?.[0];
  if (!file) return;
  if (!isPdf(file)) { $("cv-add-status").textContent = "Sube el CV en PDF. Si está en Word, guárdalo como PDF primero."; return; }
  cvAdding = true; renderCvList(); $("cv-add-status").textContent = "Leyendo «" + file.name + "»…";
  try {
    let text = "", note = "";
    try { text = await pdfText(file); } catch (error) { note = " " + error.message; }
    const result = await api("/api/jobs/cvs/add", {name:file.name, data_base64:await encodeFile(file), text, focus:$("cv-focus").value, language:$("cv-language").value});
    $("cv-file").value = ""; $("cv-focus").value = "";
    $("cv-add-status").textContent = "Agregado: «" + result.cv.title + "»." + (result.readable ? "" : " DOBBY no pudo leer su texto (¿es una imagen escaneada?), así que no lo comparará con las plazas." + note);
    await refreshJobs();
  } catch (error) { $("cv-add-status").textContent = failureLine(error); }
  finally { cvAdding = false; renderCvList(); }
}
async function cvForVacancy(item, fresh = false) {
  cvBusy.set(item.id, fresh ? "new" : "check"); cvResults.delete(item.id); renderJobs();
  try {
    const result = await trackedTask("Empleo · CV para la plaza", task => api("/api/jobs/cv/for", {vacancy_id:item.id, new:fresh}, {"X-Dobby-Task":task}));
    cvResults.set(item.id, result);
    await refreshJobs();
  } catch (error) { cvResults.set(item.id, {error:failureLine(error)}); }
  finally { cvBusy.delete(item.id); renderJobs(); }
}
function jobCvBox(item) {
  const busy = cvBusy.get(item.id), result = cvResults.get(item.id);
  const used = (jobs?.cvs?.items || []).filter(cv => cv.used?.includes(item.id));
  if (!busy && !result && !used.length) return null;
  const box = el("div", undefined, "job-cv");
  const again = label => { const button = el("button", label, "link-button"); button.type = "button"; button.onclick = guard(() => cvForVacancy(item, true)); return button; };
  if (busy) { box.append(el("p", busy === "new" ? "Haciendo un CV nuevo para esta plaza… tarda un poco." : "Revisando tus CV; si ninguno sirve, hago uno nuevo…", "fine")); return box; }
  if (result?.error) { box.append(el("p", result.error, "job-cv-error"), again("Hacer uno nuevo")); return box; }
  const cv = result?.cv ? (jobs?.cvs?.items || []).find(other => other.id === result.cv.id) || result.cv : used[used.length - 1];
  if (!result) {
    const line = el("p", undefined, "job-cv-line"); line.append(el("span", "CV para esta plaza: «" + cv.title + "» "), cvLinks(cv));
    box.append(line); return box;
  }
  box.append(el("h4", result.action === "reused" ? "Te sirve un CV que ya tienes" : "CV nuevo para esta plaza"));
  const head = el("p", undefined, "job-cv-line"); head.append(el("strong", "«" + cv.title + "» "), cvChips(cv)); box.append(head);
  if (result.action === "made" && result.checked) box.append(el("p", "Revisé " + result.checked + (result.checked === 1 ? " CV tuyo" : " CV tuyos") + ": " + (result.why_new || "ninguno encajaba bien."), "fine"));
  if (result.why) box.append(el("p", result.why));
  [jobList("Si quieres, cámbiale a mano", result.tips, "confirm"), jobList("Revisa antes de enviarlo", result.confirm, "confirm")].forEach(list => list && box.append(list));
  if (result.action === "made" && !result.printed) box.append(el("p", "No encontré Chrome ni Edge para hacer el PDF: ábrelo con «Ver para imprimir» y usa Imprimir → Guardar como PDF.", "fine"));
  if (result.action === "made" && result.pages > 1) box.append(el("p", "Ocupa " + result.pages + " páginas. Si lo quieres en una, pide uno nuevo.", "fine"));
  const actions = el("div", undefined, "jobs-actions"); actions.append(cvLinks(cv));
  if (result.action === "made" && cv.editable) {
    const pick = el("button", "✏️ Elegir viñetas", "link-button"); pick.type = "button";
    pick.title = "Abre el CV en Tus CV para prender o apagar viñetas.";
    pick.onclick = guard(async () => { await openCvPicker(cv); });
    actions.append(pick);
  }
  if (result.action === "reused") actions.append(again("Hacer uno nuevo de todos modos"));
  box.append(actions);
  const who = [result.provider, result.model].filter(Boolean).join(" · ");
  if (who) box.append(el("p", (result.action === "reused" ? "Revisó " : "Lo escribió ") + who + " · se guardó en Tus CV.", "fine"));
  return box;
}

// «¿Me conviene esta plaza?» (0.1.84): an advert the owner found himself, rated sí / tal vez / no.
const verdictNames = {si:"Sí te conviene", tal_vez:"Tal vez", no:"No te conviene"};
let rateBusy = false, rated = null;
function jobVerdict(item) {
  const rating = jobRating(item);
  if (item.insight?.verdict) return item.insight.verdict;
  return rating ? (rating.stars >= 4 ? "si" : rating.stars === 3 ? "tal_vez" : "no") : null;
}
function rateReady() {
  const text = $("jobs-rate-text").value.trim(), url = $("jobs-rate-url").value.trim();
  const link = /^https?:\/\/\S+$/.test(url);
  $("jobs-rate-go").disabled = rateBusy || !(text.length >= 60 || link);
  if (!rateBusy && text && text.length < 60 && !link) $("jobs-rate-status").textContent = "Pega un poco más del anuncio (puesto, requisitos, horario…).";
  else if (!rateBusy && $("jobs-rate-status").dataset.hint) $("jobs-rate-status").textContent = "";
  $("jobs-rate-status").dataset.hint = !rateBusy && text && text.length < 60 && !link ? "1" : "";
}
async function rateJob() {
  rateBusy = true; rateReady(); $("jobs-rate-go").textContent = "Calificando…";
  $("jobs-rate-status").textContent = "DOBBY está leyendo el anuncio y comparándolo con tu perfil…";
  try {
    const body = {text:$("jobs-rate-text").value, url:$("jobs-rate-url").value.trim(), title:$("jobs-rate-title").value.trim(),
                  employer:$("jobs-rate-employer").value.trim(), provider:$("jobs-rate-provider").value};
    const result = await trackedTask("Empleo · ¿me conviene?", task => api("/api/jobs/rate", body, {"X-Dobby-Task":task}));
    rated = result;
    if (jobs) {
      const list = jobs.vacancies || (jobs.vacancies = []), at = list.findIndex(item => item.id === result.vacancy.id);
      if (at >= 0) list[at] = result.vacancy; else list.unshift(result.vacancy);
    }
    for (const id of ["jobs-rate-text","jobs-rate-url","jobs-rate-title","jobs-rate-employer"]) $(id).value = "";
    $("jobs-rate-status").textContent = (result.by_ai ? "Calificada por " + result.provider + " · " + result.model
      + (Number.isFinite(result.usage?.totalTokens) ? " · " + result.usage.totalTokens.toLocaleString() + " tokens" : "") : "Calificada por DOBBY, sin IA")
      + (result.read_from ? " · leí el anuncio desde el enlace" : "") + ".";
  } catch (error) { $("jobs-rate-status").textContent = failureLine(error); }
  finally { rateBusy = false; $("jobs-rate-go").textContent = "Calificar"; rateReady(); renderJobs(); }
}
function renderRated() {
  const box = $("jobs-rate-result");
  if (!rated) { box.hidden = true; box.replaceChildren(); return; }
  const item = (jobs?.vacancies || []).find(other => other.id === rated.vacancy.id) || rated.vacancy;
  const rating = jobRating(item), word = jobVerdict(item) || rated.verdict, ai = item.insight;
  const head = el("div", undefined, "rate-verdict " + word);
  head.append(el("strong", verdictNames[word] || "Sin calificar"));
  const stars = jobStars(item); if (stars) head.append(stars);
  if (rating) head.append(el("span", rating.who, "fine"));
  box.replaceChildren(head);
  if (rating?.why) box.append(el("p", rating.why, "rate-why"));
  [jobList("A favor", ai?.pros, "fits"), jobList("En contra", ai?.cons, "gaps"), jobList("Pregunta o revisa", ai?.check, "confirm")]
    .forEach(list => list && box.append(list));
  if (!rated.by_ai) box.append(el("p", (rated.error ? "No se usó IA: " + rated.error + " " : "") + "Es la estimación de DOBBY con tus criterios; abajo puedes pedir la opinión de una IA.", "fine"));
  box.append(el("p", rated.existing ? "Ya la tenías en tus Vacantes: se actualizó con este anuncio." : "Quedó en tus Vacantes (Nuevas). Márcala como «Me interesa» si vas a aplicar.", "fine"));
  box.append(jobCard(item));
  const close = el("button", "Cerrar calificación", "link-button"); close.type = "button";
  close.onclick = () => { rated = null; renderRated(); };
  box.append(close);
  box.hidden = false;
}
async function askJobInsight(ids, refresh = false) {
  ids.forEach(id => jobInsightBusy.add(id)); renderJobs();
  $("jobs-insight-status").textContent = ids.length > 1 ? "Resumiendo " + ids.length + " vacantes en una sola consulta…" : "";
  try {
    const result = await trackedTask("Empleo · qué harías", task => api("/api/jobs/insight", {ids, refresh}, {"X-Dobby-Task":task}));
    for (const item of jobs?.vacancies || []) if (result.insights?.[item.id]) item.insight = result.insights[item.id];
    if (rated && result.insights?.[rated.vacancy.id]) rated.vacancy.insight = result.insights[rated.vacancy.id];
    const missing = result.missing?.length ? " " + result.missing.length + " no recibieron resumen." : "";
    $("jobs-insight-status").textContent = result.cached ? "Ya estaban resumidas; no se hizo otra consulta." :
      "Resumen de " + result.provider + " · " + result.model + (Number.isFinite(result.usage?.totalTokens) ? " · " + result.usage.totalTokens.toLocaleString() + " tokens" : "") + "." + missing;
  } catch (error) { $("jobs-insight-status").textContent = failureLine(error); }
  finally { ids.forEach(id => jobInsightBusy.delete(id)); renderJobs(); }
}
async function askCompany(item, refresh = false) {
  const key = item.company_key || item.id;
  companyBusy.add(key); openCompanies.add(item.id); renderJobs();
  try {
    const result = await trackedTask("Empleo · empresa", task => api("/api/jobs/company", {vacancy_id:item.id, refresh}, {"X-Dobby-Task":task}));
    for (const other of jobs?.vacancies || []) if (other.company_key === result.key) other.company = result.company;
    item.company = result.company;
  } catch (error) { item.companyError = failureLine(error); }
  finally { companyBusy.delete(key); renderJobs(); }
}
function companyPanel(item) {
  const box = el("div", undefined, "job-company"), info = item.company, busy = companyBusy.has(item.company_key || item.id);
  box.append(el("h4", "De qué va " + (item.employer || "la empresa")));
  if (busy) { box.append(el("p", "Preguntando a la IA… es una consulta corta.", "fine")); return box; }
  if (!info) { box.append(el("p", item.companyError || "Todavía no hay información guardada.", "fine")); return box; }
  box.append(el("p", info.about));
  if (info.agency) box.append(el("p", "Es una agencia de reclutamiento: la empresa donde trabajarías puede ser otra. Pregúntales cuál es.", "job-company-agency"));
  const facts = [info.sector, info.size].filter(Boolean);
  if (facts.length) box.append(el("p", facts.join(" · "), "fine"));
  if (info.interview) box.append(el("p", "Para la entrevista: " + info.interview));
  const links = el("p", undefined, "fine");
  for (const url of [info.site, ...(info.sources || [])].filter((value, index, all) => value && all.indexOf(value) === index).slice(0, 4)) {
    const link = el("a", url.replace(/^https?:\/\/(www\.)?/, "").split("/")[0] + " ↗"); link.href = url; link.target = "_blank"; link.rel = "noopener noreferrer";
    links.append(link, el("span", " "));
  }
  if (links.children.length) box.append(links);
  const again = el("button", "Volver a preguntar", "link-button"); again.type = "button";
  again.onclick = guard(() => askCompany(item, true));
  box.append(el("p", info.provider + " · " + (info.web ? "con búsqueda web" : "sin búsqueda web: puede estar desactualizado") + " · " + localTime(info.at), "fine"), again);
  return box;
}
function jobInsightBox(item) {
  const box = el("div", undefined, "job-insight"), ai = item.insight, rating = jobRating(item), busy = jobInsightBusy.has(item.id);
  if (ai?.role) {
    box.append(el("h4", "Qué harías"), el("p", ai.role));
    if (ai.use) box.append(el("h4", "Para qué te sirve"), el("p", ai.use));
  }
  if (rating) {
    const chips = el("p", undefined, "job-rating");
    if (ai?.verdict) chips.append(el("span", verdictNames[ai.verdict], "job-chip verdict " + ai.verdict));
    chips.append(el("span", "Recomendado intentar: " + rating.stars + "/5", "job-chip strong"));
    if (rating.fit) chips.append(el("span", "Encaje " + rating.fit, "job-chip"));
    if (rating.chance) chips.append(el("span", "Posibilidades " + rating.chance, "job-chip"));
    chips.append(el("span", rating.who + (rating.why ? " · " + rating.why : ""), "fine"));
    box.append(chips);
  }
  const ask = el("button", busy ? "Resumiendo…" : ai ? "Volver a resumir" : "Qué harías y estrellas con IA", ai ? "link-button" : "");
  ask.type = "button"; ask.disabled = busy;
  ask.title = "Una consulta corta con la oferta y tu perfil. Se guarda: no hay que volver a pedirla.";
  ask.onclick = guard(() => askJobInsight([item.id], Boolean(ai)));
  box.append(ask);
  return box;
}
function jobCard(item, feature=null) {
  const card = el("article", undefined, "card job-card state-" + item.state + (item.score <= 0 ? " weak" : ""));
  card.dataset.id = item.id;
  const head = el("div", undefined, "job-head");
  const title = el("h3", item.title);
  head.append(title);
  // 0.1.102: its stage in colour and, when it closes within two weeks, the days left.
  const left = ["nueva","interesa","preparada"].includes(item.state) ? jobDaysLeft(item) : null;
  const tags = el("span", undefined, "job-tags");
  tags.append(el("span", jobs?.states?.[item.state] || item.state, "job-state state-" + item.state));
  if (left !== null && left >= 0 && left <= 14) tags.append(el("span", "⏳ " + (left === 0 ? "hoy" : left === 1 ? "1 día" : left + " días"), "job-countdown" + (left <= 3 ? " urgent" : left <= 7 ? " soon" : "")));
  head.append(tags);
  const stars = jobStars(item); if (stars) head.append(stars);
  if (item.url) { const link = el("a", "Abrir oferta ↗", "job-link"); link.href = item.url; link.target = "_blank"; link.rel = "noopener noreferrer"; head.append(link); }
  card.append(head);
  const meta = el("p", undefined, "job-meta");
  if (item.employer) {
    const company = el("button", item.employer, "job-company-name"); company.type = "button";
    company.setAttribute("aria-expanded", String(openCompanies.has(item.id)));
    company.title = item.company ? "Ver de qué va la empresa" : "Preguntar a la IA de qué va la empresa (una consulta corta)";
    company.onclick = guard(async () => {
      if (openCompanies.has(item.id)) { openCompanies.delete(item.id); renderJobs(); return; }
      if (item.company || companyBusy.has(item.company_key || item.id)) { openCompanies.add(item.id); renderJobs(); return; }
      await askCompany(item);
    });
    meta.append(company);
    if (item.location) meta.append(el("span", " · " + item.location));
  } else meta.textContent = item.location || "Empresa y lugar no informados";
  card.append(meta);
  if (item.employer && openCompanies.has(item.id)) card.append(companyPanel(item));
  const facts = [...new Set([item.mode, item.hours, item.contract, item.salary, jobClosingText(item)].filter(Boolean))];
  if (facts.length) card.append(el("p", facts.join(" · "), "job-facts"));
  card.append(jobInsightBox(item));
  const origin = el("p", undefined, "job-origin");
  item.sources.forEach(source => {
    if (source === "Adzuna") { const a = el("a", "Adzuna"); a.href = "https://www.adzuna.co.uk"; a.target = "_blank"; a.rel = "noopener noreferrer"; origin.append(a, el("span", " ")); }
    else origin.append(el("span", source + " "));
  });
  if (item.link_text) origin.append(el("span", "· " + item.link_text));
  if (item.reported_in && item.state === "nueva" && item.first_run !== jobs.runs?.[0]?.id) origin.append(el("span", " · ya informada antes"));
  card.append(origin);
  if (feature) {
    const label=(feature.position ? "#"+feature.position+" · " : "")+(feature.origin==="ChatGPT" ? "Elegida por ChatGPT" : "Preselección local");
    card.append(el("p",label,"job-featured-label"),el("p",feature.reason || "Revisa el encaje y los datos pendientes.","job-featured-reason"));
  }
  [jobList("Por qué se parece a lo que buscas", item.fits, "fits"), jobList("Qué no cumple", item.gaps, "gaps"),
   jobList("Qué falta confirmar", item.confirm, "confirm")].forEach(box => box && card.append(box));
  card.append(jobRequirements(item));
  if (item.notes) card.append(el("p", "Nota: " + item.notes, "fine"));
  const actions = el("div", undefined, "jobs-actions");
  const select = el("select"); select.setAttribute("aria-label", "Estado de la vacante");
  Object.entries(jobStateNames).forEach(([value, name]) => { const option = el("option", name); option.value = value; select.append(option); });
  select.value = item.state;
  select.onchange = guard(async () => { const previous = item.state; if (!await setJobState(item, select.value)) select.value = previous; });
  const letter = el("button", "Carta de presentación"); letter.type = "button";
  letter.onclick = guard(() => makeDraft("cover_letter", {vacancy_id:item.id}, letter));
  const points = el("button", "Puntos para el CV"); points.type = "button";
  points.onclick = guard(() => makeDraft("cv_points", {vacancy_id:item.id}, points));
  const cvButton = el("button", cvBusy.has(item.id) ? "Preparando CV…" : "CV para esta plaza", "primary"); cvButton.type = "button";
  cvButton.disabled = cvBusy.has(item.id);
  cvButton.title = "Revisa tus CV y te da el que sirve; si ninguno sirve, hace uno nuevo de una página en PDF.";
  cvButton.onclick = guard(() => cvForVacancy(item));
  actions.append(select, cvButton, letter, points);
  card.append(actions);
  const cvBox = jobCvBox(item); if (cvBox) card.append(cvBox);
  return card;
}
function renderJobKeys() {
  const keys = jobs?.keys;
  if (!keys) { $("jobs-keys-status").textContent = ""; return; }
  const adzunaReady = Boolean(keys.adzuna_app_id && keys.adzuna_app_key);
  $("jobs-keys-status").textContent = "Reed: " + (keys.reed_key ? "guardada" : "sin configurar")
    + " · LinkedIn: " + (keys.linkedin_client_id && keys.linkedin_client_secret ? "claves guardadas" : keys.linkedin_client_id || keys.linkedin_client_secret ? "configuración incompleta" : "sin configurar")
    + " · Adzuna: " + (adzunaReady ? "guardadas" : keys.adzuna_app_id || keys.adzuna_app_key ? "configuración incompleta" : "sin usar (opcional)");
}
function renderJobs() {
  if (!jobs) return;
  const last = jobs.runs?.find(run => run.status !== "running");
  const keys = jobs.keys || {};
  const failed = last?.status === "failed";
  $("jobs-run").disabled = jobs.running || searchPreferencesSaving || searchAiBusy;
  renderSearchPreferences();
  $("jobs-run").textContent = jobs.running ? "Buscando…" : "Buscar ahora";
  const next = "Próxima búsqueda: " + localTime(jobs.next_run) + ".";
  $("jobs-status").textContent = jobs.running ? (jobs.progress || "Buscando vacantes…")
    : last?.status === "interrumpida" ? "Última búsqueda: " + localTime(last.started_at) + " · se interrumpió al cerrar DOBBY. " + next
    : failed ? "Última búsqueda: " + localTime(last.started_at) + " · no se pudo completar. " + next
    : last ? "Última búsqueda: " + localTime(last.started_at) + " · " + (last.found ?? 0) + " encontradas, " + (last.new ?? 0) + " nuevas. " + next
    : "Todavía no hay búsquedas. " + next;
  const adzunaReady = Boolean(keys.adzuna_app_id && keys.adzuna_app_key);
  const sourceConfig = [
    ["Reed", jobs.search_preferences && !searchCountryIsUK(jobs.search_preferences.preferences.country) ? "sin usar en este país" : keys.reed_key ? "clave guardada" : "sin configurar"],
    ["Adzuna", jobs.search_preferences && !searchCountryIsUK(jobs.search_preferences.preferences.country) ? "sin usar en este país" : adzunaReady ? "claves guardadas" : keys.adzuna_app_id || keys.adzuna_app_key ? "configuración incompleta" : "opcional · sin usar"]
  ];
  $("jobs-current-sources").replaceChildren(...sourceConfig.map(([name, label]) => el("span", name + ": " + label, "job-source current")));
  // A saved key is configuration, not proof that a source responded successfully.
  const nowConfigured = (last?.sources || []).filter(source => !source.ok &&
    ((source.name === "Reed" && keys.reed_key && source.error === "Falta tu clave.") ||
     (source.name === "Adzuna" && adzunaReady && /^(Sin usar:|Falta tu clave)/.test(source.error || ""))));
  $("jobs-config-notice").hidden = !nowConfigured.length || jobs.running;
  $("jobs-config-notice").textContent = nowConfigured.length ? nowConfigured.map(source => source.name).join(" y ") +
    (nowConfigured.length === 1 ? " ya tiene" : " ya tienen") + " configuración guardada. La última búsqueda no la usó. Pulsa Buscar ahora para comprobarla." : "";
  const history = $("jobs-last-search");
  history.hidden = !last;
  const sourceFailures = (last?.sources || []).filter(source => !source.ok && !/^(Sin usar:|Falta tu clave)/.test(source.error || ""));
  history.classList.toggle("has-errors", Boolean(failed || last?.status === "interrumpida" || sourceFailures.length));
  $("jobs-last-search-label").textContent = "Detalle de la última búsqueda" + (last ? " · " + localTime(last.started_at) : "") +
    (failed ? " · falló" : last?.status === "interrumpida" ? " · interrumpida" : sourceFailures.length ? " · con errores" : "");
  $("jobs-sources").replaceChildren(...(last?.sources || []).map(source => {
    const chip = el("span", source.name + ": " + (source.ok ? source.count + (source.skipped ? " (" + source.skipped + " fuera de tus áreas)" : "") : source.error), "job-source " + (source.ok ? "ok" : "off"));
    return chip;
  }));
  const report = last?.report;
  $("jobs-report").hidden = !report;
  if (report) {
    $("jobs-report").replaceChildren(el("h3", failed ? "Búsqueda incompleta" : "Resultado guardado"));
    if (failed) $("jobs-report").append(el("p", "No se pudieron comprobar vacantes en esa búsqueda."));
    if (report.summary && (!failed || !/^No apareció ninguna vacante(?: esta vez)?\.?$/.test(report.summary)))
      $("jobs-report").append(el("p", report.summary));
    if (report.ai_summary) $("jobs-report").append(el("p", "ChatGPT: " + report.ai_summary, "fine"));
  }
  renderJobSearches(last);
  const featured=featuredJobs(last), featuredMap=new Map(featured.items.map((item,index)=>[item.id,{...item,position:index+1}]));
  const aiCount=featured.items.filter(item=>item.origin==="ChatGPT").length;
  $("jobs-featured-filter").textContent="Destacadas · "+featured.items.length;
  const scope=featured.api_total ? " · "+(featured.api_reviewed || 0)+" de "+featured.api_total+" ofertas API aportadas a ChatGPT, más "+(featured.web_reviewed || 0)+" web" : "";
  $("jobs-featured-status").textContent=featured.items.length ? featured.items.length+" destacadas · "+aiCount+" elegidas por ChatGPT · "+(featured.items.length-aiCount)+" locales"+scope : "Sin destacadas compatibles en esta búsqueda. Puedes revisar Todas.";
  $("jobs-featured-status").title=featured.note || "";
  document.querySelectorAll(".jobs-filter").forEach(button => button.classList.toggle("active", button.dataset.filter === jobsFilter));
  const wanted = jobFilters[jobsFilter];
  const items = jobsFilter === "destacadas" ? featured.items.map(choice=>featured.available.get(choice.id)) : jobsFilter === "pronto" ? jobsClosingSoon()
    : jobsFilter === "mejores" ? jobsBestMatches() : jobs.vacancies.filter(item => !wanted || wanted.includes(item.state));
  $("jobs-list-label").textContent = {pronto:"Cierran en los próximos 7 días", mejores:"Muy buenas para ti (4–5 ★)", preparada:"Preparadas", enviada:"Enviadas", seguimiento:"En seguimiento"}[jobsFilter] || "Vacantes";
  const vacancyScroll=renderedJobsFilter===jobsFilter ? $("jobs-list").scrollTop : 0;
  $("jobs-list").replaceChildren(...(items.length ? items.map(item=>jobCard(item,featuredMap.get(item.id))) : [el("p", jobsFilter === "nueva" ? failed ? "La última búsqueda no se pudo completar. Revisa sus detalles o vuelve a intentarlo." : "No hay vacantes nuevas. Pulsa Buscar ahora o revisa Todas." : jobsFilter === "destacadas" ? failed ? "La última búsqueda no se pudo completar. Revisa sus detalles o vuelve a intentarlo." : "No hay destacadas compatibles. Revisa Todas o pulsa Buscar ahora para actualizar la selección." : "No hay vacantes en este grupo.", "panel-intro")]));
  $("jobs-list").scrollTop=vacancyScroll;renderedJobsFilter=jobsFilter;
  const unsummarized=featured.items.map(choice=>featured.available.get(choice.id)).filter(item=>item && !item.insight).map(item=>item.id).slice(0,10);
  $("jobs-insight-all").hidden=jobsFilter!=="destacadas" || !unsummarized.length;
  $("jobs-insight-all").textContent=jobInsightBusy.size ? "Resumiendo…" : "Resumir "+unsummarized.length+(unsummarized.length===1?" destacada":" destacadas")+" con IA · 1 consulta";
  $("jobs-insight-all").disabled=Boolean(jobInsightBusy.size);
  $("jobs-insight-all").dataset.ids=unsummarized.join(" ");
  renderRated(); renderCvList();
  const pendingDrafts=(jobs.drafts || []).filter(draft=>!draft.published_at).length;
  $("jobs-drafts-count").hidden=!pendingDrafts;$("jobs-drafts-count").textContent=String(pendingDrafts);
  renderGame(); renderJobsBoard();
  showJobsTab(jobsTab);
  const profile = jobs.profile;
  const box = $("jobs-profile");
  // Empleo redraws often: the builder is kept as it is (with what you are typing) unless its proposal changed.
  const builderKey = JSON.stringify([Boolean(profileDraft), profileBusy]);
  if (!profile.available && profileBuilt?.key === builderKey && box.contains(profileBuilt.node)) { /* keep it */ }
  else if (!profile.available) { box.replaceChildren(); profileBuilt = {key:builderKey, node:profileBuilder()}; box.append(profileBuilt.node); }
  else {
    box.replaceChildren(); profileBuilt = null;
    // 0.1.102: the profile as cards and chips; what is missing stays as questions to confirm in each vacancy.
    box.append(el("p", (profile.prepared_at ? "Perfil del " + profile.prepared_at : "Tu perfil"), "fine"), profileView(profile));
  }
  const project = $("jobs-project"), chosen = project.value;
  project.replaceChildren(...(profile.projects || []).map(item => {
    const count = (item.materials || []).length;
    const option = el("option", item.title + (count ? " · " + count + (count === 1 ? " archivo" : " archivos") : "")); option.value = item.id; return option;
  }));
  if ((profile.projects || []).some(item => item.id === chosen)) project.value = chosen;
  $("draft-linkedin-post").disabled = !(profile.projects || []).length;
  $("jobs-project-done").disabled = !(profile.projects || []).length;
  $("jobs-posted-box").hidden = !(profile.posted_projects || []).length;
  $("jobs-posted-projects").replaceChildren(...(profile.posted_projects || []).map(item => {
    const row = el("div", undefined, "jobs-actions"); row.append(el("span", item.title));
    const restore = el("button", "Volver a pendientes"); restore.type = "button";
    restore.onclick = guard(async () => { await archiveJobProject(item.id, false); }); row.append(restore); return row;
  }));
  renderJobKeys();
  const linkedin = jobs.linkedin;
  $("jobs-linkedin-status").textContent = linkedin.connected ? "Conectado como " + (linkedin.name || "tu cuenta") + (linkedin.expires ? ". El permiso vence el " + localTime(linkedin.expires) + "." : ".")
    : keys.linkedin_client_id ? "Sin conectar. Al conectar, LinkedIn te pide permiso en tu navegador." : "Para publicar posts, crea tu app en LinkedIn y guarda sus claves en Ajustes → Empleo.";
  const profileLink = $("linkedin-profile-link");
  const profileUrl = safeLinkedinProfile(linkedin.profile_url);
  profileLink.hidden = !profileUrl;
  profileLink.href = profileUrl || "";
  $("linkedin-profile-edit").textContent = profileUrl ? "Cambiar enlace de mi perfil" : "Guardar enlace de mi perfil";
  $("linkedin-connect").hidden = linkedin.connected; $("linkedin-disconnect").hidden = !linkedin.connected;
  $("linkedin-connect").disabled = !(keys.linkedin_client_id && keys.linkedin_client_secret);
  $("post-schedule-queue").hidden = !jobs.linkedin.connected || jobs.drafts.filter(canSchedulePost).length < 2;
  // 0.1.76: Empleo redraws every few seconds during a search; whoever is writing in a draft keeps their place.
  const typing = document.activeElement?.dataset?.draftField ? {id:document.activeElement.dataset.draftId, field:document.activeElement.dataset.draftField,
    start:document.activeElement.selectionStart, end:document.activeElement.selectionEnd, scroll:document.activeElement.scrollTop} : null;
  // 0.1.79: what is already on LinkedIn leaves Borradores and goes to «Publicados», newest first.
  const pending = jobs.drafts.filter(draft => !draft.published_at);
  const published = jobs.drafts.filter(draft => draft.published_at).sort((a, b) => String(b.published_at).localeCompare(String(a.published_at)));
  $("jobs-drafts").replaceChildren(...(pending.length ? pending.map(draftCard)
    : [el("p", published.length ? "No hay borradores pendientes. Lo que ya salió está en Publicados." : "Todavía no hay borradores.", "fine")]));
  $("jobs-published-box").hidden = !published.length;
  $("jobs-published-count").textContent = published.length ? String(published.length) : "";
  $("jobs-published").replaceChildren(...published.map(draftCard));
  if (typing) {
    const again = Array.from($("jobs-drafts").querySelectorAll("textarea")).find(item => item.dataset.draftId === typing.id && item.dataset.draftField === typing.field);
    if (again) { again.focus({preventScroll:true}); again.scrollTop = typing.scroll || 0; try { again.setSelectionRange(typing.start, typing.end); } catch {} }
  }
  renderEditorialContext(); renderMonthlyReview();
  const deleted = jobs.deleted_drafts || [];
  $("jobs-deleted-box").hidden = !deleted.length;
  $("jobs-deleted-drafts").replaceChildren(...deleted.map(draft => {
    const row = el("div", undefined, "job-deleted-row"); row.append(el("span", draft.title));
    const restore = el("button", "Recuperar"); restore.type = "button";
    restore.setAttribute("aria-label", "Recuperar borrador: " + draft.title);
    restore.onclick = guard(async () => { restore.disabled = true; try { await setDraftDeleted(draft, false); } finally { restore.disabled = false; } });
    row.append(restore); return row;
  }));
}
let materialEditor = null;
const materialRequests = new Map();
async function openPostMaterials(draft) {
  const ctx = {id:draft.id, data:null, selected:new Set(), imageMode:"auto", chosenPhotos:new Set(), reviewChoiceId:null, busy:false};
  materialEditor = ctx;
  $("post-materials-draft").textContent = draft.title;
  $("post-materials-note").value = ""; $("post-materials-files").value = "";
  $("post-materials-image-mode").value = "auto";
  $("post-materials-list").replaceChildren(); $("post-materials-images").replaceChildren();
  $("post-materials-images-box").hidden = true; $("post-materials-result").hidden = true;
  $("post-materials-status").textContent = "Cargando material guardado…";
  $("post-materials-dialog").showModal();
  lockPostMaterials(ctx, true);
  await loadPostMaterials(ctx);
}
function currentMaterialEditor(ctx) { return ctx === materialEditor && $("post-materials-dialog").open; }
function lockPostMaterials(ctx, value) {
  ctx.busy = value;
  if (!currentMaterialEditor(ctx)) return;
  $("post-materials-dialog").querySelectorAll("input,textarea,select,button").forEach(node => {
    if (node.id !== "post-materials-close") node.disabled = value;
  });
  if (!value) {
    $("post-materials-images").querySelectorAll('input[type="checkbox"]').forEach(node => node.disabled = ctx.imageMode === "auto");
    $("post-materials-review").disabled = !ctx.data?.items?.length;
    $("post-materials-apply").disabled = !ctx.data?.review || ctx.data.review.stale || Boolean(ctx.data.review.applied_at);
  }
}
async function loadPostMaterials(ctx) {
  const data = await api("/api/jobs/materials?draft_id=" + encodeURIComponent(ctx.id));
  if (!currentMaterialEditor(ctx)) return;
  ctx.data = data;
  const valid = new Set(data.items.flatMap(item => item.images.map(image => image.id)));
  ctx.selected = new Set([...ctx.selected].filter(id => valid.has(id)));
  renderPostMaterials(ctx); lockPostMaterials(ctx, false);
}
function renderPostMaterials(ctx) {
  const data = ctx.data;
  $("post-materials-status").textContent = data.notice || (data.items.length ? "Material guardado en este borrador. Adjuntar no consulta IA." : "Añade PDF, imágenes, documentos o una nota para empezar.");
  $("post-materials-list").replaceChildren(...data.items.map(item => {
    const row = el("article", undefined, "material-file"), head = el("div", undefined, "section-heading");
    const remove = el("button", "Quitar"); remove.type = "button"; remove.setAttribute("aria-label", "Quitar material " + item.name);
    remove.onclick = guard(() => changePostMaterial(ctx, "/api/jobs/materials/remove", {material_id:item.id}));
    head.append(el("strong", item.name), remove); row.append(head);
    if (item.pages.some(page => page.text)) {
      const text = el("details"); text.append(el("summary", "Texto extraído"), el("pre", item.pages.map(page => (page.page ? "Página " + page.page + "\n" : "") + page.text).join("\n\n"), "draft-text")); row.append(text);
    }
    item.warnings.forEach(message => row.append(el("p", message, "fine"))); return row;
  }));
  const images = data.items.flatMap(item => item.images);
  $("post-materials-images-box").hidden = !images.length;
  $("post-materials-images-title").textContent = "Imágenes encontradas · " + images.length + (ctx.imageMode === "auto" ? " · revisión Auto" : "");
  $("post-materials-images").replaceChildren(...images.map((image,index) => {
    const figure = el("figure"), picture = el("img"); picture.src = image.content_url; picture.alt = image.name; picture.loading = "lazy";
    const check = el("input"); check.type = "checkbox"; check.setAttribute("type","checkbox");check.checked = ctx.imageMode === "auto" ? index < 48 : ctx.selected.has(image.id);check.disabled = ctx.imageMode === "auto";
    check.setAttribute("aria-label", "Revisar con IA: " + image.name + " · imagen " + image.position);
    check.onchange = () => {
      if (check.checked && ctx.selected.size >= 4) { check.checked = false; toast("Marca hasta 4 imágenes para esta revisión."); return; }
      if (check.checked) ctx.selected.add(image.id); else ctx.selected.delete(image.id);
    };
    const label = el("label", undefined, "check"); label.append(check, el("span", ctx.imageMode === "auto" ? index < 48 ? "Incluida en Auto" : "Fuera del límite de Auto" : "Revisar con IA"));
    const add = el("button", "Añadir al post"); add.type = "button";
    add.setAttribute("aria-label", "Añadir al post: " + image.name + " · imagen " + image.position);
    add.onclick = guard(async () => {
      if (ctx.busy || !currentMaterialEditor(ctx)) return;
      lockPostMaterials(ctx, true);
      try { await api("/api/jobs/materials/photo", {draft_id:ctx.id, image_id:image.id}); toast("Foto añadida al borrador. Todavía no se publica."); await loadPostMaterials(ctx); await refreshJobs(); }
      finally { lockPostMaterials(ctx, false); }
    });
    figure.append(picture, el("figcaption", image.name + " · imagen " + image.position), label, add); return figure;
  }));
  const result = data.review; $("post-materials-result").hidden = !result;
  if (result) {
    if (ctx.reviewChoiceId !== result.id) { ctx.reviewChoiceId = result.id; ctx.chosenPhotos = new Set(result.applied_at ? result.applied_image_ids || [] : result.selected_image_ids || []); }
    const usage = result.usage?.totalTokens;
    $("post-materials-review-source").textContent = result.provider + " · " + result.model + (typeof usage === "number" ? " · " + usage.toLocaleString("es-MX") + " tokens" : "")
      + (result.applied_at ? " · Texto ya aplicado al borrador" : result.stale ? " · El material o el post cambió: hace falta otra revisión" : " · Propuesta sin aplicar");
    $("post-materials-summary").textContent = result.summary;
    $("post-materials-visual-status").textContent = result.visual ? "Análisis visual: " + result.visual.reviewed + " de " + result.visual.available + " imágenes enviadas" + (result.visual.mode === "auto" ? " en " + result.visual.sheets + " vista(s) numerada(s)." : ".") + (result.visual.reviewed < result.visual.available ? " Revisión parcial; puedes elegir otras manualmente." : "") : "Esta revisión anterior no registró selección visual. Pulsa Revisar material con IA para analizar las imágenes con Auto.";
    const recommended = (result.selected_image_ids || []).map(id => images.find(image => image.id === id)).filter(Boolean);
    $("post-materials-recommended").replaceChildren(...recommended.map(image => {
      const figure=el("figure"),picture=el("img");picture.src=image.content_url;picture.alt=image.name;
      const check=el("input");check.type="checkbox";check.checked=ctx.chosenPhotos.has(image.id);check.setAttribute("aria-label","Usar foto propuesta: "+image.name+" · imagen "+image.position);
      check.onchange=()=>{ if(check.checked)ctx.chosenPhotos.add(image.id);else ctx.chosenPhotos.delete(image.id);materialApplyLabel(ctx); };
      const label=el("label",undefined,"check");label.append(check,el("span","Añadir con la propuesta"));
      figure.append(picture,el("figcaption",image.name+" · imagen "+image.position),label);return figure;
    }));
    $("post-materials-photo-note").textContent = recommended.length ? "Fotos propuestas por la IA. Puedes desmarcar cualquiera antes de aplicar; se conservan las fotos actuales." : result.visual?.reviewed ? "La IA no eligió fotos para añadir. Su motivo debe aparecer en el resumen o las dudas; puedes añadir una manualmente." : "No se analizaron imágenes en esta revisión.";
    materialApplyLabel(ctx);
    const names = new Map(data.items.map(item => [item.id,item.name]));
    $("post-materials-findings").replaceChildren(...result.findings.map(item => el("p", (names.get(item.source) || "Material anterior") + (item.page ? " · pág. " + item.page : "") + ": " + item.detail, "material-finding")),
      ...result.images.map(item => el("p", (images.find(image => image.id === item.id)?.name || "Imagen anterior") + ": " + item.reason, "material-finding")));
    $("post-materials-questions").replaceChildren(...result.questions.map(question => el("p", "Por confirmar: " + question, "schedule-notice")));
    $("post-materials-before").textContent = result.before;
    $("post-materials-proposed").value = result.post;
  }
}
function materialApplyLabel(ctx) { $("post-materials-apply").textContent = ctx.chosenPhotos.size ? "Usar texto y " + ctx.chosenPhotos.size + " foto(s) propuestas" : "Usar este texto en el borrador"; }
$("post-materials-image-mode").onchange = () => {
  const ctx=materialEditor; if (!ctx || ctx.busy || !ctx.data) return;
  const edited=$("post-materials-proposed").value;
  ctx.imageMode=$("post-materials-image-mode").value; renderPostMaterials(ctx);lockPostMaterials(ctx,false);
  if(ctx.data.review)$("post-materials-proposed").value=edited;
};
async function changePostMaterial(ctx, path, extra) {
  if (!currentMaterialEditor(ctx) || ctx.busy) return;
  lockPostMaterials(ctx, true);
  try { await api(path, {draft_id:ctx.id,...extra}); await loadPostMaterials(ctx); await refreshJobs(); }
  finally { lockPostMaterials(ctx, false); }
}
$("post-materials-upload").onclick = () => $("post-materials-files").click();
$("post-materials-files").onchange = guard(async () => {
  const ctx = materialEditor, files = [...($("post-materials-files").files || [])];
  if (!ctx || ctx.busy || !ctx.data || !files.length) return;
  if (ctx.data.items.length + files.length > 6 || files.some(file => !/\.(pdf|jpe?g|png|docx|txt|md)$/i.test(file.name) || !file.size || file.size > 8*1024*1024)) throw new Error("Usa hasta 6 materiales PDF/JPG/PNG/DOCX/TXT/MD, de hasta 8 MiB cada uno.");
  lockPostMaterials(ctx, true); $("post-materials-status").textContent = "Extrayendo material localmente…";
  try { for (const file of files) await api("/api/jobs/materials/upload", {draft_id:ctx.id,name:file.name,data_base64:await encodeFile(file)}); }
  finally { if (currentMaterialEditor(ctx)) $("post-materials-files").value = ""; try { await loadPostMaterials(ctx); await refreshJobs(); } finally { lockPostMaterials(ctx, false); } }
});
$("post-materials-save-note").onclick = guard(async () => {
  const ctx=materialEditor, text=$("post-materials-note").value.trim(); if (!ctx || ctx.busy || !text) return;
  await changePostMaterial(ctx,"/api/jobs/materials/upload",{name:"Nota de apoyo",text});
  if (currentMaterialEditor(ctx)) $("post-materials-note").value="";
});
$("post-materials-review").onclick = guard(async () => {
  const ctx=materialEditor; if (!ctx || ctx.busy || !ctx.data?.items.length) return;
  if ($("post-materials-note").value.trim()) throw new Error("Guarda primero la nota de apoyo para incluirla en la revisión.");
  const request={draft_id:ctx.id,revision:ctx.data.revision,provider:$("post-materials-provider").value,image_mode:ctx.imageMode,image_ids:ctx.imageMode === "auto" ? [] : [...ctx.selected].sort()};
  const key=JSON.stringify(request); if (!materialRequests.has(key)) materialRequests.set(key,crypto.randomUUID());
  lockPostMaterials(ctx,true); $("post-materials-status").textContent="Revisando con una IA… El post se conserva.";
  try {
    const result = await trackedTask("LinkedIn · material", task => api("/api/jobs/materials/review",{id:materialRequests.get(key),...request},{"X-Dobby-Task":task}));
    await loadPostMaterials(ctx);
    if (currentMaterialEditor(ctx)) {
      ctx.data.review = {...result,stale:ctx.data.revision !== result.revision};
      renderPostMaterials(ctx);
    }
  } catch(error) {
    if (error.status && error.status !== 409) materialRequests.delete(key);
    if (currentMaterialEditor(ctx)) $("post-materials-status").textContent=failureLine(error);
    throw error;
  } finally { lockPostMaterials(ctx,false); }
});
$("post-materials-apply").onclick = guard(async () => {
  const ctx=materialEditor; if (!ctx || ctx.busy || !ctx.data?.review || ctx.data.review.stale || ctx.data.review.applied_at) return;
  await changePostMaterial(ctx,"/api/jobs/materials/apply",{id:ctx.data.review.id,text:$("post-materials-proposed").value,image_ids:[...ctx.chosenPhotos],confirmed:true});
  toast("Propuesta aplicada con las fotos que confirmaste. Publicar o programar sigue pidiendo tu confirmación.");
});

function draftCard(draft) {
  const card = el("article", undefined, "card job-draft");
  card.dataset.draftId = draft.id;
  const header = el("div", undefined, "job-draft-header");
  const toggle = el("button", undefined, "job-draft-toggle"); toggle.type = "button";
  const arrow = el("span", "›", "job-draft-arrow"); arrow.setAttribute("aria-hidden", "true");
  const label = el("span", undefined, "job-draft-label");
  const draftState = draft.published_at ? "Publicado: " + localTime(draft.published_at) : draft.publish_state === "scheduled" ? "Programado: " + localTime(draft.schedule?.scheduled_at)
    : draft.publish_state === "publishing" ? "Publicando…" : draft.publish_state || ["missed","needs_review"].includes(draft.schedule?.status) ? "Por revisar" : "Borrador";
  label.append(el("span", draft.title, "job-draft-title"), el("span", (draft.provider || "IA") + " · " + (draft.published_at ? "" : localTime(draft.created_at) + " · ") + draftState, "job-draft-meta"));
  toggle.append(arrow, label);
  const body = el("div", undefined, "job-draft-body"); body.id = "draft-body-" + draft.id;
  body.hidden = !openDrafts.has(draft.id);
  toggle.setAttribute("aria-expanded", String(!body.hidden)); toggle.setAttribute("aria-controls", body.id);
  toggle.onclick = () => {
    body.hidden = !body.hidden; toggle.setAttribute("aria-expanded", String(!body.hidden));
    if (body.hidden) openDrafts.delete(draft.id); else openDrafts.add(draft.id);
  };
  const remove = el("button", "×", "job-draft-delete"); remove.type = "button";
  remove.title = "Eliminar borrador de DOBBY"; remove.setAttribute("aria-label", "Eliminar borrador: " + draft.title);
  remove.disabled = draft.publish_state === "publishing";
  remove.onclick = guard(async () => { remove.disabled = true; try { await setDraftDeleted(draft, true); } finally { remove.disabled = draft.publish_state === "publishing"; } });
  header.append(toggle, remove); card.append(header, body);
  body.append(el("p", "Escrito por " + draft.provider + (draft.model ? " · " + draft.model : "") + " · " + localTime(draft.created_at) + (draft.published_at ? " · publicado en LinkedIn el " + localTime(draft.published_at) : ""), "fine"));
  // 0.1.79: the post on LinkedIn, when LinkedIn gave its reference.
  if (draft.published_at && /^urn:li:(share|ugcPost|activity):[0-9]+$/.test(draft.publish_ref || "")) {
    const link = el("a", "Ver en LinkedIn ↗"); link.href = "https://www.linkedin.com/feed/update/" + draft.publish_ref + "/"; link.target = "_blank"; link.rel = "noopener noreferrer";
    const line = el("p", undefined, "fine"); line.append(link); body.append(line);
  }
  if (draft.material_review) body.append(el("p", "Revisión de apoyo aplicada · " + draft.material_review.provider + (draft.material_review.model ? " · " + draft.material_review.model : "") + " · " + localTime(draft.material_review.applied_at), "fine"));
  const editable = !draft.published_at && !draft.publish_state;
  if (editable) body.append(draftEditor(draft)); else {
    body.append(el("pre", draft.content, "draft-text"));
    if (draft.publish_state === "scheduled") body.append(el("p", "Para cambiar el texto, cancela la programación.", "fine"));
  }
  if (draft.kind === "linkedin_post" && draft.editorial) { const advice = el("div", undefined, "post-advice"); renderPostAdvice(advice, draft.editorial); body.append(advice); }
  // 0.1.77: a LinkedIn post has its material, its photos and the change box together; other drafts, just the box.
  if (editable) body.append(draft.kind === "linkedin_post" ? draftWorkshop(draft) : draftAsk(draft));
  const actions = el("div", undefined, "jobs-actions");
  const copy = el("button", "Copiar"); copy.type = "button";
  copy.onclick = guard(async () => { await navigator.clipboard.writeText(draftEdits.get(draft.id) ?? draft.content); toast("Borrador copiado."); });
  actions.append(copy);
  if (draft.kind === "linkedin_post") {
    if (!editable) body.append(photoGallery(draft.images || [], null));  // An editable post shows them in «Mejorar el post».
    if (draft.publish_state && draft.publish_state !== "scheduled") body.append(el("p", "Publicación en curso o pendiente de comprobar. Revisa tu perfil antes de volver a publicar.", "fine"));
    if (draft.schedule && !["published","cancelled"].includes(draft.schedule.status)) {
      if (draft.schedule.status === "scheduled") {
        const reminder=el("button","Recordatorio para mi calendario");reminder.type="button";
        reminder.setAttribute("data-help","calendar-help");reminder.setAttribute("aria-describedby","calendar-help");
        reminder.onclick=guard(()=>downloadPostReminder(draft.schedule.id));actions.append(reminder);
      }
      body.append(el("p", "Programación: " + localTime(draft.schedule.scheduled_at) + (draft.schedule.owner_name ? " · " + draft.schedule.owner_name : ""), "fine"));
      if (draft.schedule.error) body.append(el("p", draft.schedule.error, "schedule-notice"));
      if (draft.schedule.status !== "publishing") {
        const cancel = el("button", "Cancelar programación"); cancel.type = "button";
        cancel.onclick = guard(async () => { cancel.disabled = true; try { await api("/api/linkedin/schedule/cancel", {id:draft.schedule.id}); await refreshJobs(); toast("Programación cancelada. El borrador se conserva."); } finally { cancel.disabled = false; } });
        actions.append(cancel);
      }
    }
    if (draft.published_at && draft.project_id && !draft.project_archived) {
      const done = el("button", "Quitar proyecto de pendientes"); done.type = "button";
      done.onclick = guard(() => archiveJobProject(draft.project_id, true)); actions.append(done);
    }
  }
  if (draft.kind === "linkedin_post" && !draft.published_at && !draft.publish_state && jobs.linkedin.connected) {
    const publish = el("button", "Publicar en LinkedIn", "primary"); publish.type = "button";
    publish.onclick = guard(async () => { publish.disabled = true; try { if (await saveDraftEdit(draft)) await refreshJobs(); await publishDraft(currentDraft(draft)); } finally { publish.disabled = false; } });
    actions.append(publish);
    const schedule = el("button", "Programar"); schedule.type = "button";
    schedule.onclick = guard(async () => { if (await saveDraftEdit(draft)) await refreshJobs(); openPostSchedule(draft.id); }); actions.append(schedule);
  }
  body.append(actions);
  return card;
}
// 0.1.76 · Change a draft: write in its box (it stays until you save, even if Empleo refreshes), or ask an AI with your
// own words what to change. Every change can be undone. Nothing here publishes.
const draftEdits = new Map(), draftAsks = new Map();
function currentDraft(draft) { return (jobs?.drafts || []).find(item => item.id === draft.id) || draft; }
function draftLimit(draft) { return draft.kind === "linkedin_post" ? 3000 : 20000; }
async function saveDraftEdit(draft) {
  // Saves what is written in the box, if it changed. True when something was saved.
  const text = draftEdits.get(draft.id);
  if (text === undefined || text.trim() === draft.content.trim()) { draftEdits.delete(draft.id); return false; }
  await api("/api/jobs/draft/text", {id:draft.id, text});
  draftEdits.delete(draft.id);
  return true;
}
function draftEditor(draft) {
  const box = el("div", undefined, "draft-editor"), area = el("textarea", undefined, "draft-text draft-edit");
  const limit = draftLimit(draft);
  area.value = draftEdits.get(draft.id) ?? draft.content; area.maxLength = limit; area.spellcheck = true;
  area.dataset.draftId = draft.id; area.dataset.draftField = "text";
  area.setAttribute("aria-label", "Texto de " + draft.title + " (puedes escribir y borrar)");
  area.rows = Math.min(18, Math.max(6, area.value.split("\n").length + 1));
  const row = el("div", undefined, "draft-edit-row"), count = el("span", "", "fine draft-count");
  const save = el("button", "Guardar cambios", "primary"), discard = el("button", "Descartar", "text-button");
  save.type = discard.type = "button";
  const sync = () => {
    const dirty = area.value.trim() !== draft.content.trim();
    if (dirty) draftEdits.set(draft.id, area.value); else draftEdits.delete(draft.id);
    save.hidden = discard.hidden = !dirty;
    count.textContent = area.value.trim().length.toLocaleString("es-MX") + " / " + limit.toLocaleString("es-MX") + " caracteres" + (dirty ? " · sin guardar" : "");
    count.classList.toggle("warn", area.value.trim().length > limit * 0.95);
  };
  area.addEventListener("input", sync);
  save.onclick = guard(async () => { save.disabled = true; try { await saveDraftEdit(draft); await refreshJobs(); toast("Cambios guardados. Publicar sigue pidiendo tu confirmación."); } finally { save.disabled = false; } });
  discard.onclick = () => { area.value = draft.content; sync(); };
  row.append(count, discard, save);
  const fresh = draftFresh.get(draft.id);
  if (fresh) box.append(draftDoneNotice(draft, fresh));
  box.append(area, row);
  const last = draft.last_change;
  if (last?.before !== undefined && last.before !== draft.content) box.append(draftDiffBox(draft, last, Boolean(fresh)));
  if (last) {
    const note = el("p", undefined, "fine draft-last-change"), undo = el("button", "Deshacer", "link-button"); undo.type = "button";
    note.append(el("span", (last.change === "ia" ? "Último cambio: " + (last.provider || "IA") + " según «" + (last.instruction || "") + "»" : "Último cambio: tú, a mano") + " · " + localTime(last.at) + " · "), undo);
    undo.onclick = guard(async () => {
      undo.disabled = true;
      try { draftEdits.delete(draft.id); await api("/api/jobs/draft/undo", {id:draft.id}); await refreshJobs(); toast("Listo: el borrador volvió a como estaba antes de ese cambio."); }
      finally { undo.disabled = false; }
    });
    box.append(note);
  }
  sync();
  return box;
}
function draftWorkshop(draft) {
  // 0.1.77 · «Mejorar el post»: the support material, the photos and the change box, together. The AI change reads the
  // text in the box and the material's text (his presentation, notes…), so «menciona lo que aprendí» can be found there.
  const box = el("section", undefined, "draft-workshop"); box.setAttribute("aria-label", "Mejorar el post: material de apoyo, fotos y cambios con IA");
  box.append(el("h4", "✨ Mejorar el post"));
  // Support material.
  const items = draft.material_items || [], material = el("div", undefined, "workshop-part");
  const materialHead = el("div", undefined, "workshop-head");
  materialHead.append(el("strong", "Material de apoyo" + (items.length ? " · " + items.length : "")),
    el("span", "Tu presentación, notas o certificados: la IA los lee al hacer un cambio. Se quedan en tu PC.", "fine"));
  const chips = el("div", undefined, "workshop-chips");
  for (const item of items) {
    const chip = el("span", undefined, "workshop-chip" + (item.has_text ? "" : " no-text")), remove = el("button", "×", "workshop-chip-remove");
    chip.append(el("span", (item.has_text ? "📄 " : "🖼️ ") + item.name));
    if (!item.has_text) chip.title = "No tiene texto que la IA pueda leer (son imágenes). «Revisar material e imágenes» sí mira sus imágenes.";
    remove.type = "button"; remove.setAttribute("aria-label", "Quitar material " + item.name);
    remove.onclick = guard(async () => { remove.disabled = true; try { await api("/api/jobs/materials/remove", {draft_id:draft.id, material_id:item.id}); await refreshJobs(); toast("Material quitado."); } finally { remove.disabled = false; } });
    chip.append(remove); chips.append(chip);
  }
  const materialPicker = el("input"); materialPicker.type = "file"; materialPicker.accept = ".pdf,.jpg,.jpeg,.png,.docx,.txt,.md"; materialPicker.multiple = true; materialPicker.hidden = true;
  materialPicker.setAttribute("aria-label", "Material de apoyo para " + draft.title);
  const addMaterial = el("button", "＋ Material"); addMaterial.type = "button"; addMaterial.disabled = items.length >= 6;
  addMaterial.title = "PDF, imágenes, Word, texto o Markdown; hasta 6 archivos de 8 MiB";
  addMaterial.onclick = () => materialPicker.click();
  materialPicker.onchange = guard(async () => {
    const files = [...(materialPicker.files || [])]; materialPicker.value = "";
    if (!files.length) return;
    if (items.length + files.length > 6 || files.some(file => !/\.(pdf|jpe?g|png|docx|txt|md)$/i.test(file.name) || !file.size || file.size > 8 * 1024 * 1024))
      throw new Error("Usa hasta 6 materiales PDF/JPG/PNG/DOCX/TXT/MD, de hasta 8 MiB cada uno.");
    addMaterial.disabled = true; status("Guardando material (se lee aquí, sin IA)…");
    try { for (const file of files) await api("/api/jobs/materials/upload", {draft_id:draft.id, name:file.name, data_base64:await encodeFile(file)}); await refreshJobs(); toast(files.length === 1 ? "Material añadido." : files.length + " materiales añadidos."); }
    finally { status(); addMaterial.disabled = false; }
  });
  const review = el("button", "Revisar material e imágenes…", "text-button"); review.type = "button";
  review.title = "La revisión completa: una IA mira también las imágenes del material y propone fotos para el post";
  review.onclick = guard(async () => { if (await saveDraftEdit(draft)) await refreshJobs(); openPostMaterials(currentDraft(draft)); });
  chips.append(addMaterial, materialPicker);
  material.append(materialHead, chips);
  if (items.length) material.append(review);
  // Photos of the post (JPG/PNG, or a PDF that becomes images).
  const photos = el("div", undefined, "workshop-part"), photosHead = el("div", undefined, "workshop-head");
  const images = draft.images || [];
  photosHead.append(el("strong", "Fotos del post · " + images.length + " de 4"), el("span", "JPG, PNG o un PDF (DOBBY lo convierte en imagen). Se envían solo al publicar.", "fine"));
  const picker = el("input"); picker.type = "file"; picker.accept = "image/jpeg,image/png,application/pdf,.pdf"; picker.multiple = true; picker.hidden = true;
  picker.setAttribute("aria-label", "Fotos para el post de LinkedIn");
  const add = el("button", "＋ Fotos o PDF"); add.setAttribute("data-help","post-photos-help"); add.setAttribute("aria-describedby","post-photos-help"); add.type = "button";
  add.disabled = images.length >= 4;
  add.onclick = () => picker.click();
  picker.onchange = guard(async () => {
    add.disabled = true;
    try { await addJobPhotos(draft, [...(picker.files || [])]); }
    finally { picker.value = ""; add.disabled = (draft.images || []).length >= 4; }
  });
  const photoRow = el("div", undefined, "workshop-photos");
  photoRow.append(photoGallery(images, image => removeJobPhoto(draft, image)), add, picker);
  photos.append(photosHead, photoRow);
  // The change, in his words.
  const ask = el("div", undefined, "workshop-part draft-ask-inline"), askHead = el("div", undefined, "workshop-head");
  askHead.append(el("strong", "Pídele un cambio a la IA"),
    el("span", "Cambia solo lo que pides, no inventa logros y puedes deshacerlo. O pídele que rehaga el post entero con todo lo importante de tu material.", "fine"));
  // 0.1.78: everything the AI gets, so he knows it has all the context.
  const context = ["el texto del cuadro", "tu comentario", "tu perfil", ...items.filter(item => item.has_text).map(item => "«" + item.name + "»"),
    ...(draft.material_reviewed ? ["lo que vio «Revisar material e imágenes»"] : [])];
  const reads = el("p", "La IA lee: " + context.join(" · ") + ".", "fine draft-context");
  ask.append(askHead, reads, ...draftAskControls(draft, {redo:items.some(item => item.has_text) || Boolean(draft.material_reviewed)}));
  box.append(material, photos, ask);
  return box;
}
function draftAskControls(draft, {redo = null} = {}) {
  const area = el("textarea"), go = el("button", "Hacer el cambio", "primary");
  // 0.1.78: «Rehacer el post con todo el material» (only where there is material): a whole new post with what matters.
  const again = redo === null ? null : el("button", "Rehacer el post con todo el material");
  if (again) {
    again.type = "button"; again.disabled = !redo;
    again.title = redo ? "Gemini lee todo tu material (y lo que vio la revisión de imágenes) y escribe un post nuevo con lo importante. Lo que escribas arriba va como deseos extra."
      : "Primero añade material con texto (tu presentación, notas…) o usa «Revisar material e imágenes».";
  }
  area.rows = 3; area.maxLength = 1500; area.value = draftAsks.get(draft.id) || ""; area.dataset.draftId = draft.id; area.dataset.draftField = "ask";
  area.placeholder = "Dile qué quieres, con tus palabras. Ejemplo: hazlo más corto, menciona que fue en equipo, quita la parte en inglés, empieza con lo que aprendí…";
  area.setAttribute("aria-label", "Qué quieres que cambie la IA en " + draft.title);
  area.addEventListener("input", () => { if (area.value.trim()) draftAsks.set(draft.id, area.value); else draftAsks.delete(draft.id); });
  go.type = "button";
  const working = el("p", "", "draft-working"); working.hidden = true; working.setAttribute("role", "status"); working.setAttribute("aria-live", "polite");
  const showWorking = () => {
    const since = draftWorking.get(draft.id);
    go.disabled = area.disabled = Boolean(since); go.textContent = since ? "Cambiando…" : "Hacer el cambio";
    if (again) again.disabled = Boolean(since) || !redo;
    working.hidden = !since; working.dataset.workingSince = since ? String(since) : "";
    if (since) working.textContent = workingText(since);
  };
  const run = fresh => guard(async () => {
    if (!fresh && !area.value.trim()) { area.focus(); return toast("Escribe qué quieres que cambie."); }
    draftWorking.set(draft.id, Date.now()); draftFresh.delete(draft.id); showWorking(); tickWorking();
    try {
      const text = draftEdits.get(draft.id);
      const result = await trackedTask(fresh ? "LinkedIn · post nuevo con todo" : "LinkedIn · cambio con IA",
        task => api("/api/jobs/draft/ask", {id:draft.id, instruction:area.value, ...(text !== undefined ? {text} : {}), ...(fresh ? {fresh:true} : {})}, {"X-Dobby-Task":task}));
      draftEdits.delete(draft.id); draftAsks.delete(draft.id);
      // 0.1.78: a «Listo» that stays in the draft (with what changed marked), the toast and, if you were elsewhere, the window title.
      draftFresh.set(draft.id, {provider:result.provider, changed:result.changed, read:result.material_read || [], unread:result.material_unreadable || [], at:Date.now()});
      draftWorking.delete(draft.id);
      openDrafts.add(draft.id);
      await refreshJobs();
      const unread = (result.material_unreadable || []).length ? " No pudo leer " + result.material_unreadable.map(name => "«" + name + "»").join(", ") + " (no tiene texto)." : "";
      toast(result.changed ? "✅ Listo: " + result.provider + " cambió tu post. Lo nuevo está subrayado en el borrador." + unread : "Listo: " + result.provider + " lo dejó igual. Prueba a decirlo de otra forma." + unread);
      announceDone(result.changed ? "✅ Post listo" : "Post sin cambios");
      $("jobs-drafts").querySelector('[data-draft-id="' + draft.id + '"]')?.querySelector(".draft-done")?.scrollIntoView?.({block:"center", behavior:"smooth"});
    } finally { draftWorking.delete(draft.id); showWorking(); }
  });
  go.onclick = run(false);
  if (again) again.onclick = run(true);
  showWorking();
  const buttons = el("div", undefined, "draft-ask-buttons"); buttons.append(...(again ? [again] : []), go);
  return [area, working, buttons];
}
// 0.1.78 · Knowing it finished and what changed: while the AI writes, a line with the seconds; then a «Listo» that stays
// in the draft until hidden, the changes marked (new underlined, removed struck through), and the window title if away.
const draftWorking = new Map(), draftFresh = new Map();
let workingTimer = null;
function workingText(since) { return "⏳ Escribiendo tu cambio… " + Math.max(0, Math.round((Date.now() - since) / 1000)) + " s. Primero Gemini y, si no responde, ChatGPT o Claude."; }
function tickWorking() {
  clearTimeout(workingTimer);
  if (!draftWorking.size) return;
  workingTimer = setTimeout(() => {
    Array.from(document.querySelectorAll(".draft-working")).filter(line => line.dataset.workingSince)
      .forEach(line => { line.textContent = workingText(Number(line.dataset.workingSince)); });
    tickWorking();
  }, 1000);
}
let titleBefore = null;
function announceDone(message) {
  // Only when he is looking elsewhere: the taskbar shows it until he comes back to DOBBY.
  if (!document.hidden && document.hasFocus?.() !== false) return;
  titleBefore ??= document.title; document.title = message + " · DOBBY";
  const back = () => { if (titleBefore !== null) { document.title = titleBefore; titleBefore = null; } globalThis.removeEventListener?.("focus", back); };
  globalThis.addEventListener?.("focus", back);
}
function wordDiff(before, after) {
  // Word by word (spaces kept), with what both share at the start and end left out of the table.
  const split = text => text.match(/\s+|[^\s]+/g) || [];
  let a = split(before), b = split(after), head = 0, tail = 0;
  while (head < a.length && head < b.length && a[head] === b[head]) head++;
  while (tail < a.length - head && tail < b.length - head && a[a.length - 1 - tail] === b[b.length - 1 - tail]) tail++;
  const pieces = [], push = (type, text) => { const last = pieces[pieces.length - 1]; if (last && last.type === type) last.text += text; else if (text) pieces.push({type, text}); };
  push("same", a.slice(0, head).join(""));
  const x = a.slice(head, a.length - tail), y = b.slice(head, b.length - tail);
  if (x.length * y.length > 4000000) { push("del", x.join("")); push("add", y.join("")); }
  else {
    const table = Array.from({length:x.length + 1}, () => new Uint16Array(y.length + 1));
    for (let i = x.length - 1; i >= 0; i--) for (let j = y.length - 1; j >= 0; j--)
      table[i][j] = x[i] === y[j] ? table[i + 1][j + 1] + 1 : Math.max(table[i + 1][j], table[i][j + 1]);
    let i = 0, j = 0;
    while (i < x.length && j < y.length) {
      if (x[i] === y[j]) { push("same", x[i]); i++; j++; }
      else if (table[i + 1][j] >= table[i][j + 1]) push("del", x[i++]);
      else push("add", y[j++]);
    }
    while (i < x.length) push("del", x[i++]);
    while (j < y.length) push("add", y[j++]);
  }
  push("same", a.slice(a.length - tail).join(""));
  // A change that is only spaces reads better as unchanged.
  const merged = pieces.map(piece => piece.type !== "same" && !piece.text.trim() ? {...piece, type:"same"} : piece)
    .reduce((list, piece) => { const last = list[list.length - 1]; if (last && last.type === piece.type) last.text += piece.text; else list.push({...piece}); return list; }, []);
  // A rewritten sentence reads better whole: a few shared words (up to 3, same line) between two changes join the
  // change, so it shows the old phrase struck through and then the new one underlined, not a word salad.
  const out = []; let gone = "", added = "";
  const flush = () => { if (gone) out.push({type:"del", text:gone}); if (added) out.push({type:"add", text:added}); gone = added = ""; };
  merged.forEach((piece, index) => {
    if (piece.type === "del") gone += piece.text;
    else if (piece.type === "add") added += piece.text;
    else if ((gone || added) && index < merged.length - 1 && !piece.text.includes("\n") && piece.text.trim().split(/\s+/).length <= 3) { gone += piece.text; added += piece.text; }
    else { flush(); out.push(piece); }
  });
  flush();
  return out;
}
function draftDiffBox(draft, last, open) {
  const box = el("details", undefined, "draft-diff-box"), pieces = wordDiff(last.before, draft.content);
  const parts = pieces.filter((piece, index) => piece.type !== "same" && (index === 0 || pieces[index - 1].type === "same")).length;  // Old + new = one part.
  box.open = open;
  box.append(el("summary", "Ver qué cambió" + (parts ? " · " + parts + (parts === 1 ? " parte" : " partes") : "")));
  const view = el("div", undefined, "draft-diff");
  view.setAttribute("aria-label", "Texto con los cambios: lo nuevo subrayado, lo quitado tachado");
  for (const piece of pieces) view.append(piece.type === "add" ? el("ins", piece.text, "diff-add") : piece.type === "del" ? el("del", piece.text, "diff-del") : el("span", piece.text));
  box.append(el("p", "Subrayado: lo nuevo. Tachado: lo que se quitó. El cuadro de arriba ya tiene el texto nuevo.", "fine"), view);
  return box;
}
function draftDoneNotice(draft, fresh) {
  const notice = el("div", undefined, "draft-done" + (fresh.changed ? "" : " same")), text = el("p");
  text.append(el("strong", fresh.changed ? "✅ Listo: " + fresh.provider + " cambió tu post." : "Listo: " + fresh.provider + " lo dejó igual."),
    el("span", fresh.changed ? " Abajo ves lo nuevo subrayado y lo quitado tachado. Si no te gusta, Deshacer." : " Prueba a pedirlo de otra forma o con más detalle."));
  if (fresh.read.length) text.append(el("span", " Leyó tu material: " + fresh.read.join(", ") + ".", "fine"));
  if (fresh.unread.length) text.append(el("span", " No pudo leer " + fresh.unread.map(name => "«" + name + "»").join(", ") + " (no tiene texto).", "fine"));
  const hide = el("button", "Entendido", "text-button"); hide.type = "button";
  hide.onclick = () => { draftFresh.delete(draft.id); notice.hidden = true; };
  notice.append(text, hide);
  return notice;
}
function draftAsk(draft) {
  // «Pídele un cambio a la IA» for drafts that are not LinkedIn posts: your comment, in your words.
  const box = el("details", undefined, "draft-ask"), summary = el("summary", "✨ Pedirle un cambio a la IA");
  box.open = draftAsks.has(draft.id);
  const controls = draftAskControls(draft), [area] = controls;
  box.append(summary, el("p", "Va el texto como está en el cuadro, con tu comentario. La IA cambia solo lo que pides y no inventa logros; usa la misma ruta que para escribir borradores (Gemini, luego ChatGPT o Claude). Puedes deshacerlo.", "fine"),
    ...controls);
  box.addEventListener("toggle", () => { if (box.open) draftAsks.set(draft.id, area.value); else if (!area.value.trim()) draftAsks.delete(draft.id); });
  return box;
}
async function setDraftDeleted(draft, deleted) {
  await api(deleted ? "/api/jobs/draft/delete" : "/api/jobs/draft/restore", {id:draft.id});
  openDrafts.delete(draft.id);
  await refreshJobs();
  toast(deleted ? "Borrador eliminado de DOBBY. Puedes recuperarlo en Eliminados." : "Borrador recuperado.");
}


function renderPostAdvice(box, advice) {
  box.replaceChildren(el("p", "Sugerencia local sobre fotos · sin consultas IA", "fine"),
    el("p", advice?.photo?.message || "El texto puede funcionar solo. Añade una imagen si ayuda a entender la experiencia.", "fine"));
  for (const issue of advice?.timeline || []) box.append(el("p", issue.message, "schedule-notice"));
  box.hidden = false;
}
function renderEditorialContext(force = false) {
  const project = $("jobs-project").value;
  if (!force && editorialProject === project && editorialDirty) return;
  editorialProject = project; editorialDirty = false;
  const context = jobs.project_contexts?.[project] || {};
  $("post-event-date").value = context.event_date || "";
  $("post-learning").value = context.learning || "";
  const previous = $("post-previous-project"), empty = el("option", "Sin conexión con otro proyecto"); empty.value = "";
  previous.replaceChildren(empty, ...[...(jobs.profile.projects || []),...(jobs.profile.posted_projects || [])].filter(item => item.id !== project).map(item => { const option=el("option",item.title);option.value=item.id;return option; }));
  previous.value = context.previous_id || "";
  $("post-context-save").disabled = !project;
}
function renderMonthlyReview() {
  const monthly = jobs.monthly;
  if (!monthly) return;
  if (!monthlyDirty) { $("monthly-enabled").checked = monthly.enabled; $("monthly-notes").value = monthly.notes || ""; }
  const consulted = (monthly.answers || []).filter(answer => answer.status !== "skipped");
  $("monthly-run").disabled = monthly.running || consulted.length === 3 && monthly.review?.month === monthly.month;
  $("monthly-run").textContent = monthly.running ? "Revisando…" : consulted.length === 3 && monthly.review?.month === monthly.month ? "Revisión guardada" : monthly.answers?.some(answer => answer.status === "skipped") ? "Consultar conexiones pendientes" : "Revisar este mes";
  $("monthly-status").textContent = monthly.progress || (monthly.review?.status === "no_evidence" ? "No hay avances registrados para ese mes. No se gastaron consultas." : monthly.review ? "Revisión guardada de " + monthly.review.month + ". Son propuestas por confirmar." : "Próxima revisión al final del mes; también puedes iniciarla aquí.");
  $("monthly-budget").textContent = monthly.budget;
  $("monthly-answers").replaceChildren(...(monthly.answers || []).map(answer => {
    const details=el("details",undefined,"monthly-answer"), usage=answer.usage?.totalTokens;
    details.append(el("summary", answer.provider + " · " + ({ok:"propuestas",skipped:"sin consultar",error:"no respondió",interrupted:"interrumpida",running:"revisando"}[answer.status] || answer.status)
      + (typeof usage === "number" ? " · " + usage.toLocaleString("es-MX") + " tokens" : "")), el("pre",answer.text || "Revisando…","draft-text"));
    return details;
  }));
  const evidence = monthly.review?.evidence;
  $("monthly-evidence-box").hidden = !evidence;
  $("monthly-evidence").replaceChildren();
  if (evidence) {
    $("monthly-evidence").append(el("p",evidence.scope,"fine"));
    for(const project of evidence.projects || []) {
      $("monthly-evidence").append(el("p",project.title + (project.event_date ? " · " + project.event_date : " · fecha por confirmar"),"fine"));
      if(project.summary) $("monthly-evidence").append(el("p",project.summary,"fine"));
      if(project.previous_learning) $("monthly-evidence").append(el("p","Aprendizaje de " + project.previous_learning.project + ": " + project.previous_learning.learning,"fine"));
      if(project.already_posted) $("monthly-evidence").append(el("p","Ya publicado; confirmar una novedad antes de proponer otro post.","fine"));
    }
    if(evidence.notes_shared_by_carlos) $("monthly-evidence").append(el("p",evidence.notes_shared_by_carlos,"fine"));
  }
}

function canSchedulePost(draft) { return draft.kind === "linkedin_post" && !draft.published_at && !draft.publish_state; }
function invalidateScheduleReview() {
  ++scheduleRevision; scheduleReview = null;
  $("post-schedule-confirm").disabled = true; $("post-schedule-review").hidden = true;
  $("post-schedule-items").hidden = false; $("post-schedule-edit").hidden = true;
}
function scheduleRequest() {
  return {start_local:$("post-schedule-start").value, interval:Number($("post-schedule-interval").value || 1), unit:$("post-schedule-unit").value || "days",
    items:[...scheduleSelected].map(id => { const editor = scheduleEditors.get(id); return {draft_id:id,text:editor.text.value,image_ids:(editor.draft.images || []).map(image => image.id)}; })};
}
function openPostSchedule(draftId = null) {
  const drafts = (jobs?.drafts || []).filter(canSchedulePost).filter(draft => !draftId || draft.id === draftId);
  if (!drafts.length) { toast("No hay posts disponibles para programar."); return; }
  scheduleEditors = new Map(); scheduleSelected = new Set(draftId ? [draftId] : []); invalidateScheduleReview();
  $("post-schedule-start").value = "";
  $("post-schedule-interval").value = "3"; $("post-schedule-unit").value = "days";
  $("post-schedule-interval-row").hidden = Boolean(draftId);
  $("post-schedule-title").textContent = draftId ? "Programar post" : "Programar varios posts";
  $("post-schedule-items").replaceChildren(...drafts.map(draft => {
    const section = el("section", undefined, "post-schedule-entry");
    const label = el("label", undefined, "post-schedule-choice"), checkbox = el("input"); checkbox.type = "checkbox"; checkbox.checked = Boolean(draftId); checkbox.setAttribute("aria-label", draft.title);
    const position = el("span", draftId ? "1" : "", "post-schedule-position");
    label.append(checkbox, el("span", draft.title), position);
    const details = el("details"); details.open = Boolean(draftId); details.append(el("summary", "Revisar texto y fotos"));
    const text = el("textarea"); text.value = draft.content; text.rows = 6; text.maxLength = 3000; text.setAttribute("aria-label", "Texto de " + draft.title);
    text.oninput = invalidateScheduleReview;
    details.append(text, photoGallery(draft.images || [])); section.append(label, details);
    scheduleEditors.set(draft.id, {draft,text,checkbox,position});
    checkbox.onchange = () => {
      if (checkbox.checked) scheduleSelected.add(draft.id); else scheduleSelected.delete(draft.id);
      for (const [id, editor] of scheduleEditors) editor.position.textContent = scheduleSelected.has(id) ? String([...scheduleSelected].indexOf(id) + 1) : "";
      invalidateScheduleReview();
    };
    return section;
  }));
  $("post-schedule-dialog").showModal(); $("post-schedule-start").focus({preventScroll:true});
}
async function previewPostSchedule() {
  invalidateScheduleReview();
  const request = scheduleRequest(), key = JSON.stringify(request), revision = scheduleRevision;
  if (!request.items.length) throw new Error("Elige al menos un post.");
  const button = $("post-schedule-preview"); button.disabled = true;
  try {
    const result = await api("/api/linkedin/schedule/preview", request);
    if (revision !== scheduleRevision || key !== JSON.stringify(scheduleRequest()) || !$("post-schedule-dialog").open) return;
    if (!result.plan?.items?.length || !result.approval) throw new Error("No se pudo preparar la revisión de horarios.");
    scheduleReview = {key, plan:result.plan, approval:result.approval};
    $("post-schedule-account").textContent = "Se publicará como público en: " + result.plan.owner_name + " · hora local.";
    $("post-schedule-warnings").replaceChildren(...(result.plan.warnings || []).map(warning => el("p", warning)));
    $("post-schedule-dates").replaceChildren(...result.plan.items.map(item => {
      const row = el("li"); row.append(el("h3", item.title), el("p", localTime(item.at), "schedule-date"), el("pre", item.text, "draft-text"));
      const advice = el("div",undefined,"post-advice"); renderPostAdvice(advice,item.advice); row.append(advice);
      row.append(photoGallery(scheduleEditors.get(item.draft_id)?.draft.images || [])); return row;
    }));
    $("post-schedule-review").hidden = false; $("post-schedule-confirm").disabled = result.plan.items.some(item => item.advice?.timeline?.some(issue => issue.blocking));
    $("post-schedule-items").hidden = true; $("post-schedule-edit").hidden = false;
  } finally { button.disabled = false; }
}
async function confirmPostSchedule() {
  if (scheduleSaving) return;
  if (!scheduleReview || scheduleReview.key !== JSON.stringify(scheduleRequest())) { invalidateScheduleReview(); throw new Error("Cambió la selección. Revisa los horarios otra vez."); }
  if (scheduleReview.plan.items.some(item => item.advice?.timeline?.some(issue => issue.blocking))) throw new Error("Ajusta las referencias temporales antes de confirmar.");
  const approved = scheduleReview;
  scheduleSaving = true; $("post-schedule-confirm").disabled = true; $("post-schedule-close").disabled = true;
  const controls = [$("post-schedule-start"),$("post-schedule-interval"),$("post-schedule-unit"),$("post-schedule-preview"),$("post-schedule-edit"),
    ...[...scheduleEditors.values()].flatMap(editor => [editor.text,editor.checkbox])];
  controls.forEach(control => control.disabled = true);
  try {
    const result = await api("/api/linkedin/schedule", {plan:approved.plan,approval:approved.approval,confirmed:true});
    $("post-schedule-dialog").close(); invalidateScheduleReview();
    await refreshJobs(); toast(result.scheduled + " post(s) programados. DOBBY debe estar abierto a esas horas.");
  } finally { scheduleSaving = false; $("post-schedule-close").disabled = false; controls.forEach(control => control.disabled = false); }
}
function closePostSchedule() { if (!scheduleSaving) { $("post-schedule-dialog").close(); invalidateScheduleReview(); } }

function safeLinkedinProfile(value) {
  return typeof value === "string" && /^https:\/\/(?:www\.)?linkedin\.com\/in\/[\w%.-]+\/$/.test(value) ? value : "";
}
function photoGallery(images, remove = null) {
  const gallery = el("div", undefined, "jobs-photos");
  for (const image of images) {
    const figure = el("figure");
    const img = el("img"); img.src = image.content_url; img.alt = image.name; img.loading = "lazy";
    figure.append(img, el("figcaption", image.name));
    if (remove) {
      const button = el("button", "Quitar foto"); button.type = "button";
      button.setAttribute("aria-label", "Quitar " + image.name);
      button.onclick = guard(async () => { button.disabled = true; try { await remove(image); } finally { button.disabled = false; } }); figure.append(button);
    }
    gallery.append(figure);
  }
  gallery.hidden = !images.length;
  return gallery;
}
// 0.1.76 · A PDF (a certificate, say) becomes images LinkedIn accepts (PNG; JPG if a page is very heavy), here in the
// PC with PDF.js (static/vendor/pdfjs), without internet or AI. With several pages you choose which ones.
let pdfjsLoading = null;
function loadPdfjs() {
  if (globalThis.dobbyPdfjs) return Promise.resolve(globalThis.dobbyPdfjs);  // Tests put a fake one here.
  pdfjsLoading ||= import("/vendor/pdfjs/pdf.min.mjs").then(pdfjs => { pdfjs.GlobalWorkerOptions.workerSrc = "/vendor/pdfjs/pdf.worker.min.mjs"; return pdfjs; })
    .catch(error => { pdfjsLoading = null; throw new Error("No pude abrir el lector de PDF de DOBBY (" + error.message + "). Reabre DOBBY e inténtalo otra vez."); });
  return pdfjsLoading;
}
function isPdf(file) { return /\.pdf$/i.test(file.name) || file.type === "application/pdf"; }
async function openPdf(file) {
  if (!file.size || file.size > 30 * 1024 * 1024) throw new Error("«" + file.name + "» está vacío o pesa más de 30 MiB.");
  const pdfjs = await loadPdfjs();
  try {
    return await pdfjs.getDocument({data:new Uint8Array(await file.arrayBuffer()), isEvalSupported:false, enableXfa:false, disableAutoFetch:true, stopAtErrors:false}).promise;
  } catch (error) {
    throw new Error(error?.name === "PasswordException" ? "«" + file.name + "» tiene contraseña. Guarda una copia sin contraseña y súbela." : "No pude leer «" + file.name + "» como PDF.");
  }
}
async function pdfPageCanvas(doc, number, longSide) {
  const page = await doc.getPage(number), size = page.getViewport({scale:1});
  const viewport = page.getViewport({scale:Math.min(4, longSide / Math.max(size.width, size.height))});
  const canvas = document.createElement("canvas"); canvas.width = Math.round(viewport.width); canvas.height = Math.round(viewport.height);
  await page.render({canvas, viewport, background:"white"}).promise;
  return canvas;
}
async function pdfPageImage(doc, number, name, longSide = 2000) {
  const canvas = await pdfPageCanvas(doc, number, longSide);
  const blob = (type, quality) => new Promise(resolve => canvas.toBlob(resolve, type, quality));
  let image = await blob("image/png"), suffix = "png";
  if (!image || image.size > 7.5 * 1024 * 1024) { image = await blob("image/jpeg", 0.9); suffix = "jpg"; }
  if (!image) throw new Error("No pude convertir la página " + number + " de «" + name + "».");
  const base = name.replace(/\.pdf$/i, "").replace(/[\\/:*?"<>|]+/g, "-").slice(0, 80) || "pdf";
  return new File([image], base + (doc.numPages > 1 ? "-pagina-" + number : "") + "." + suffix, {type:image.type});
}
function choosePdfPages(doc, name, room) {
  // Several pages: thumbnails to tick, as many as still fit in the post (4 photos in all).
  return new Promise(resolve => {
    const dialog = $("pdf-pages-dialog"), list = $("pdf-pages-list"), shown = Math.min(doc.numPages, 20);
    $("pdf-pages-title").textContent = "¿Qué páginas de «" + name + "»?";
    $("pdf-pages-text").textContent = "Tiene " + doc.numPages + " páginas. Elige hasta " + room + (room === 1 ? " (cabe 1 foto más en el post)." : " (caben " + room + " fotos más en el post).")
      + (doc.numPages > shown ? " Se muestran las primeras " + shown + "." : "");
    list.replaceChildren();
    const boxes = [];
    for (let number = 1; number <= shown; number++) {
      const label = el("label", undefined, "pdf-page"), check = el("input"), thumb = el("img");
      check.type = "checkbox"; check.value = String(number); check.checked = number <= Math.min(room, 1);
      thumb.alt = "Página " + number; thumb.className = "pdf-thumb";
      label.append(check, thumb, el("span", "Página " + number)); list.append(label); boxes.push(check);
      // A data: picture (DOBBY's page only allows its own pictures and data:, never blob:).
      pdfPageCanvas(doc, number, 260).then(canvas => { thumb.src = canvas.toDataURL("image/jpeg", 0.8); }).catch(() => { thumb.alt = "Página " + number + " (sin vista previa)"; });
    }
    const update = () => {
      const chosen = boxes.filter(box => box.checked).length;
      boxes.forEach(box => { box.disabled = !box.checked && chosen >= room; });
      $("pdf-pages-confirm").disabled = !chosen;
      $("pdf-pages-confirm").textContent = chosen === 1 ? "Añadir 1 página como foto" : "Añadir " + chosen + " páginas como fotos";
    };
    boxes.forEach(box => box.addEventListener("change", update)); update();
    const finish = value => { dialog.close(); $("pdf-pages-form").onsubmit = $("pdf-pages-cancel").onclick = $("pdf-pages-close").onclick = null; resolve(value); };
    $("pdf-pages-form").onsubmit = event => { event.preventDefault?.(); finish(boxes.filter(box => box.checked).map(box => Number(box.value))); };
    $("pdf-pages-cancel").onclick = $("pdf-pages-close").onclick = () => finish([]);
    dialog.showModal();
  });
}
async function photosFromFiles(draft, files) {
  // JPG/PNG go as they are; each PDF becomes its chosen pages as images.
  const result = [];
  for (const file of files) {
    if (!isPdf(file)) { result.push(file); continue; }
    const room = 4 - (draft.images || []).length - result.length - files.filter(item => item !== file && !isPdf(item)).length;
    if (room <= 0) throw new Error("Ya no caben más fotos en el post (máximo 4). Quita una para añadir páginas del PDF.");
    status("Convirtiendo «" + file.name + "» en imágenes…");
    try {
      const doc = await openPdf(file);
      const pages = doc.numPages === 1 ? [1] : await choosePdfPages(doc, file.name, room);
      for (const number of pages) result.push(await pdfPageImage(doc, number, file.name));
      doc.destroy?.();
    } finally { status(); }
  }
  return result;
}
async function addJobPhotos(draft, files) {
  if (!files.length) return;
  files = await photosFromFiles(draft, files);
  if (!files.length) return;
  const current = draft.images || [];
  if (current.length + files.length > 4 || current.reduce((n, image) => n + image.size, 0) + files.reduce((n, file) => n + file.size, 0) > 16 * 1024 * 1024)
    throw new Error("Puedes añadir hasta 4 fotos, con un máximo de 16 MiB en conjunto.");
  if (files.some(file => !/\.(png|jpe?g)$/i.test(file.name) || !file.size || file.size > 8 * 1024 * 1024))
    throw new Error("Usa fotos JPG/PNG (o un PDF) de hasta 8 MiB cada una.");
  try {
    for (const file of files) {
      const data_base64 = await encodeFile(file);
      await api("/api/jobs/photos", {draft_id:draft.id, name:file.name, data_base64});
    }
    toast("Fotos añadidas. Se enviarán a LinkedIn solo cuando confirmes Publicar.");
  } finally { await refreshJobs(); }
}
async function removeJobPhoto(draft, image) {
  await api("/api/jobs/photos/remove", {draft_id:draft.id, image_id:image.id}); await refreshJobs();
}
async function archiveJobProject(project_id, archived) {
  const result = await api("/api/jobs/project/archive", {project_id, archived}); await refreshJobs();
  // «Ya lo publiqué» counts as this week's LinkedIn post (0.1.71): the coins show with the message.
  celebrateGame(result?.game, archived ? "Proyecto retirado de pendientes. Su información y sus borradores se conservan." : "Proyecto de nuevo en pendientes.");
  refreshNotices();
}
function askJobs(title, text, value, confirm, placeholder = "", images = []) {
  $("jobs-dialog-title").textContent = title; $("jobs-dialog-text").textContent = text;
  $("jobs-dialog-input").value = value; $("jobs-dialog-input").placeholder = placeholder;
  $("jobs-dialog-input").oninput = null; $("jobs-dialog-confirm").disabled = false; $("jobs-dialog-advice").hidden = true;
  $("jobs-dialog-confirm").textContent = confirm;
  $("jobs-dialog-images").replaceChildren(photoGallery(images));
  $("jobs-dialog-images").hidden = !images.length;
  return new Promise(resolve => { jobsDecision = resolve; $("jobs-dialog").showModal(); $("jobs-dialog-input").focus({preventScroll:true}); });
}
function finishJobsDecision(accepted) {
  const resolve = jobsDecision;
  if (!resolve) return;
  jobsDecision = null;
  const value = $("jobs-dialog-input").value;
  if ($("jobs-dialog").open) $("jobs-dialog").close();
  resolve(accepted ? value : null);
}
async function setJobState(item, state) {
  let note = "";
  if (state === "enviada") {
    // "Enviada" only with evidence of the submission, never inferred.
    note = await askJobs("¿Cómo la enviaste?", "Escribe el enlace, el correo o la fecha del envío. Sin eso no se marca como enviada.", item.notes || "", "Marcar como enviada", "Ej.: enviada por Indeed el 9 nov");
    if (note === null || !note.trim()) return false;
  }
  const result = await api("/api/jobs/vacancy", {id:item.id, state, note});
  await refreshJobs();
  celebrateGame(result?.game);
  return true;
}
// Racha y monedas (0.1.62, workbench/job_game.py). The server keeps the score; the page only shows it and asks.
const GAME_WEEK = {cumplida:"cumplida", protegida:"protegida", fallida:"sin cumplir", en_curso:"en curso"};
const GAME_RULES = [["goal_start","Meta inicial (CVs por semana)"],["goal_step_weeks","Semanas seguidas para que la meta suba"],["goal_max","Meta máxima"],
  ["cv_sent","Monedas por CV enviado"],["prepared","Por candidatura preparada"],["follow_up","Por seguimiento"],["weekly_goal","Bono por cumplir la meta de la semana"],
  ["streak_bonus","Bono cada vez que completas esas semanas seguidas"],["coins_per_pound","Monedas por £1"],["shield_price","Precio del protector"],
  ["linkedin_post","Monedas por post de LinkedIn"],["linkedin_weekly","Con temas pendientes, la semana pide 1 post (1 sí · 0 no)"]];
const GAME_MONTHS = ["ene","feb","mar","abr","may","jun","jul","ago","sep","oct","nov","dic"];
let gameRuleInputs = [], gameRulesDirty = false;  // Rules being edited are not redrawn by the refresh each minute.
function coinText(value) { return String(Math.abs(Math.round(Number(value) || 0))).replace(/\B(?=(\d{3})+(?!\d))/g, ",").replace(/^/, Number(value) < 0 ? "-" : ""); }
function weeksText(value) { return value + (value === 1 ? " semana" : " semanas"); }
function gameDay(day) { const [year, month, date] = String(day).split("-").map(Number); return date + " " + GAME_MONTHS[month - 1] + (year !== Number(DobbyRegion.parts(new Date()).year) ? " " + year : ""); }
// 0.1.71: weeks with LinkedIn topics pending ask for 1 post too (job_game.py).
function postStatus(week) { return week?.needs_post ? (week.posts ? " · post ✓" : " · falta 1 post") : ""; }
function weekMissing(week) {
  const cvs = Math.max(0, week.goal - week.count), post = week.needs_post && !week.posts;
  const parts = [cvs ? (cvs === 1 ? "1 CV" : cvs + " CVs") : "", post ? "1 post de LinkedIn" : ""].filter(Boolean);
  return (cvs + (post ? 1 : 0) > 1 ? "Te faltan " : "Te falta ") + parts.join(" y ");
}
function gameCard(title, big, small, className = "") {
  const card = el("div", undefined, "game-card " + className);
  card.append(el("span", title, "fine"), el("strong", big), el("span", small, "fine"));
  return card;
}
// 0.1.73: the big flame with the days in a row and this week, Monday to Sunday (racha.css), like the phone.
const DUO_DAYS = ["L", "M", "X", "J", "V", "S", "D"];
function duoFlame(className) {
  const svg = svgEl("svg", {viewBox:"0 0 48 60", class:"duo-flame" + (className ? " " + className : ""), "aria-hidden":"true"});
  svg.append(svgEl("path", {class:"duo-flame-out", d:"M24 2c3 9 15 15 15 31 0 11-7 20-15 20S9 44 9 33c0-7 3-12 7-15 0 6 3 9 6 9-2-8 0-17 2-25Z"}),
    svgEl("path", {class:"duo-flame-in", d:"M24 30c2 5 8 7 8 14 0 5-4 9-8 9s-8-4-8-9c0-4 2-6 4-8 0 3 1 4 3 4-1-4 0-7 1-10Z"}));
  return svg;
}
function duoHero(days, today) {
  const hero = el("div", undefined, "duo-hero" + (days.today ? " lit" : "")), count = el("div", undefined, "duo-count"), words = el("div", undefined, "duo-words");
  hero.dataset.pose = days.today ? (days.current % 7 === 0 ? "semana" : "celebra") : (days.current ? "cuida" : "espera");
  count.append(duoFlame(days.current ? "" : "off"), el("span", String(days.current), "duo-big"));
  words.append(el("strong", days.current === 1 ? "día seguido" : "días seguidos"),
    el("span", days.today ? "¡Hoy ya cuenta! Mejor racha: " + days.best : days.current ? "Haz algo hoy para no perderla: una tarea, un CV o un post." : "Una tarea, un CV o un post hoy la empieza.", "fine"));
  const week = el("div", undefined, "duo-week"), at = (new Date(today + "T00:00:00Z").getUTCDay() + 6) % 7;
  week.setAttribute("aria-label", "Esta semana: " + (days.week || []).filter(Boolean).length + " de 7 días con algo hecho");
  DUO_DAYS.forEach((letter, index) => {
    const day = el("div", undefined, "duo-day" + ((days.week || [])[index] ? " on" : "") + (index === at ? " now" : "") + (index > at ? " later" : ""));
    const dot = el("span", undefined, "duo-dot"); if ((days.week || [])[index]) dot.append(duoFlame());
    day.append(el("span", letter), dot); week.append(day);
  });
  hero.append(count, words, week);
  return hero;
}
let revealedPack = null;
function showGameView(view) {
  for (const name of ["progress","album","shop"]) {
    $("game-" + name + "-view").hidden = name !== view;
    $("game-" + name + "-button").setAttribute("aria-pressed", String(name === view));
  }
}
$("game-progress-button").onclick = () => showGameView("progress");
$("game-album-button").onclick = () => showGameView("album");
$("game-shop-button").onclick = () => showGameView("shop");
async function refreshGame() {
  const revision = ++gameRevision;
  try {
    const game = await api("/api/game/state");
    if (revision !== gameRevision) return;
    if (!game?.week) throw new Error("Faltan los datos de Racha y monedas.");
    setGame(game);
  } catch (error) {
    if (revision === gameRevision) $("game-status").textContent = "No se pudo actualizar tu racha. " + error.message;
  }
}
function setGame(game) {
  DobbyRegion.adopt(game?.region);
  gameRevision++;
  currentGame = game;
  renderGame();
}
async function gameAlbumAction(action, ref) {
  const opening = action === "open" ? DobbyAlbum.opening(currentGame.album, ref) : null;
  const game = await api("/api/game/album", {action, ref});
  if (opening) revealedPack = opening;
  setGame(game);
  toast(action === "open" ? "Abriste tu sobre del Callejón." : "Copia vendida. Las monedas ya están en tu saldo.");
}
function renderGame() {
  const game = currentGame, strip = $("jobs-game-strip"), count = $("game-shop-balance");
  $("game-content").hidden = !game;
  if (!game) {
    $("game-hero").replaceChildren();
    strip.hidden = count.hidden = true;
    $("game-summary").replaceChildren(el("p", "Todavía no se han cargado los datos de tu racha.", "panel-intro"));
    return;
  }
  $("game-status").textContent = "";
  const {week, streak} = game, left = week.days_left;
  count.hidden = false; count.textContent = "🪙 " + coinText(game.balance) + " monedas";
  strip.hidden = false;
  strip.textContent = "🔥 " + weeksText(streak.current) + " · Esta semana " + week.count + " de " + week.goal + postStatus(week) + " · 🪙 " + coinText(game.balance) + " (≈ " + DobbyRegion.money(game.pounds) + ")";
  strip.classList.toggle("risk", Boolean(streak.at_risk)); strip.classList.toggle("met", Boolean(week.met));
  strip.title = "Abrir Racha y monedas";
  const weekText = week.met ? "¡Meta cumplida! Lo que mandes de más también suma."
    : weekMissing(week) + " · " + (left === 0 ? "termina hoy" : left === 1 ? "queda 1 día" : "quedan " + left + " días")
      + (streak.at_risk && streak.current ? " · tu racha está en riesgo" : "");
  const bar = el("div", undefined, "game-bar"), fill = el("span");
  fill.style.width = Math.min(100, Math.round(100 * week.count / Math.max(1, week.goal))) + "%"; bar.append(fill);
  const weekCard = gameCard("Esta semana · hasta el domingo " + gameDay(week.end), week.count + " de " + week.goal + (week.goal === 1 ? " CV" : " CVs"), weekText, week.met ? "met" : streak.at_risk ? "risk" : "");
  if (week.needs_post) weekCard.append(el("span", week.posts ? "✓ Post de LinkedIn de la semana hecho." : "Tienes temas pendientes de LinkedIn: esta semana cuenta también 1 post.", "fine game-post-line"));
  weekCard.append(bar, el("span", week.goal_rises_in ? "La meta sube a " + week.next_goal + " en " + weeksText(week.goal_rises_in) + " si no fallas." : "Ya estás en la meta máxima.", "fine"));
  const days = game.days || {current:0, best:0, today:false, week:[]};
  $("game-hero").replaceChildren(duoHero(days, localDay()));
  const extras = [game.cvs + (game.cvs === 1 ? " CV enviado" : " CVs enviados")];
  if (Number(game.cash_total)) extras.push(DobbyRegion.money(game.cash_total) + " canjeadas");
  if (game.shields) extras.push("🛡️ " + game.shields + (game.shields === 1 ? " protector" : " protectores"));
  $("game-summary").replaceChildren(
    gameCard("Racha", "🔥 " + weeksText(streak.current), streak.alive ? "Mejor racha: " + weeksText(streak.best) : "Manda un CV esta semana para empezarla. Mejor racha: " + weeksText(streak.best), streak.alive ? "alive" : ""),
    weekCard,
    gameCard("Monedas", "🪙 " + coinText(game.balance), "≈ " + DobbyRegion.money(game.pounds) + " · " + extras.join(" · ")));
  if (game.album) {
    $("game-pack").replaceChildren(DobbyAlbum.packStatus(game.album, () => showGameView("album")));
    $("game-album-view").replaceChildren(DobbyAlbum.albumPage(game.album, revealedPack, day => guard(() => gameAlbumAction("open", day))()));
    $("game-sales").replaceChildren(DobbyAlbum.shop(game.album, copy => guard(() => gameAlbumAction("sell", copy))()));
  }
  renderGameTasks(game);
  $("game-weeks").replaceChildren(...game.weeks.map(item => {
    const cell = el("span", item.status === "protegida" ? "🛡️" : String(item.count), "game-week " + item.status);
    cell.setAttribute("role", "listitem");
    cell.title = "Semana del " + gameDay(item.start) + " · " + GAME_WEEK[item.status] + " · " + item.count + " de " + item.goal;
    cell.setAttribute("aria-label", cell.title);
    return cell;
  }));
  $("game-weeks-legend").textContent = "Cada cuadro es una semana: CVs enviados. Verde, cumplida; 🛡️, protegida; rojo, sin cumplir.";
  const shield = el("div", undefined, "game-item"), buyShield = el("button", "Comprar · 🪙 " + coinText(game.rules.shield_price));
  shield.append(el("span", "🛡️ Protector de racha", "game-item-name"), el("span", "Si una semana no llegas a la meta, se gasta solo y tu racha sigue.", "fine game-item-text"));
  buyShield.type = "button"; buyShield.disabled = game.balance < game.rules.shield_price;
  buyShield.onclick = guard(() => gameRedeem({shield:true}, "Protector comprado: cuida una semana de tu racha."));
  shield.append(buyShield);
  const rewards = game.rewards.map(reward => {
    const row = el("div", undefined, "game-item"), buy = el("button", "Canjear · 🪙 " + coinText(reward.price)), remove = el("button", "×", "icon-button");
    buy.type = remove.type = "button"; buy.disabled = game.balance < reward.price;
    buy.title = buy.disabled ? "Te faltan " + coinText(reward.price - game.balance) + " monedas" : "";
    // 0.1.72: what it takes to earn it — no more buying on a whim.
    const progress = el("div", undefined, "game-progress"), fill = el("span");
    fill.style.width = Math.min(100, Math.round(100 * Math.max(0, game.balance) / reward.price)) + "%"; progress.append(fill);
    buy.onclick = guard(() => gameRedeem({reward_id:reward.id}, "Canjeado: " + reward.name + ". ¡Te lo ganaste!"));
    remove.setAttribute("aria-label", "Quitar " + reward.name + " de la tienda");
    remove.onclick = guard(async () => { setGame(await api("/api/game/reward/delete", {id:reward.id})); });
    row.append(el("span", reward.name, "game-item-name"), buy, remove, progress, el("span", rewardMissing(game, reward.price), "fine game-item-text"));
    return row;
  });
  $("game-shop").replaceChildren(shield, ...(rewards.length ? rewards : [el("p", "Aún no hay premios tuyos. Añade algo que te guste darte: una cena, un juego, una salida.", "fine")]));
  updateGameCash();
  $("game-history").replaceChildren(...(game.history.length ? game.history.map(item => {
    const row = el("div", undefined, "game-move" + (item.undone ? " undone" : ""));
    row.append(el("span", localTime(item.at), "fine"), el("span", item.reason === "cash" ? DobbyRegion.movement(item.label) : item.label, "game-move-label"),
      el("span", item.coins ? (item.coins > 0 ? "+" : "") + coinText(item.coins) : "", "game-coins " + (item.coins > 0 ? "plus" : item.coins < 0 ? "minus" : "")));
    if (item.kind === "spend" && !item.undone) {
      const undo = el("button", "Deshacer", "link-button"); undo.type = "button";
      undo.onclick = guard(async () => { setGame(await api("/api/game/undo", {id:item.id})); toast("Deshecho: las monedas volvieron."); });
      row.append(undo);
    } else if (item.undone) row.append(el("span", "Deshecho", "fine"));
    return row;
  }) : [el("p", "Todavía no hay movimientos. Marca una vacante como Enviada o registra un CV que mandaste por fuera.", "fine")]));
  if (!gameRulesDirty) renderGameRules(game.rules);
}
// 0.1.72: what is missing to earn something, in things the owner does (CVs or tasks).
function rewardMissing(game, price) {
  const missing = price - game.balance;
  if (missing <= 0) return "¡Ya te lo ganaste!";
  const cv = game.rules.cv_sent, task = Math.max(0, ...(game.tasks || []).map(item => item.coins));
  const ways = [cv ? "≈ " + Math.ceil(missing / cv) + (Math.ceil(missing / cv) === 1 ? " CV" : " CVs") : "",
    task ? Math.ceil(missing / task) + (Math.ceil(missing / task) === 1 ? " tarea" : " tareas") : ""].filter(Boolean);
  return "Te faltan 🪙 " + coinText(missing) + (ways.length ? " · " + ways.join(" o ") : "");
}
// Tareas que dan monedas (0.1.72, job_game.py): they keep the streak of days going. 0.1.80: grouped in sections
// (Salud, Trabajo, Emocional or the owner's own), N times a day or a week (extra times pay too if he wants) and tasks
// of fixed days, like mass on Sundays. «when», «count», «can» and the streak come from the game itself.
const TASK_EVERY = {dia:"cada día", dias:"algunos días", semana:"cada semana", una:"una vez"};
const TASK_DAYS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábados", "domingos"];
const TASK_DAY = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"];
let gameTaskEditing = null, gameTaskSection = "";  // The task being changed in the form, and the section chosen last.
function weekdayOf(day) { return (new Date(String(day).slice(0, 10) + "T00:00:00Z").getUTCDay() + 6) % 7; }
// The same words as days_text and when_text of job_game.py, for the form's «Así queda».
function taskDaysText(days) {
  const list = [...new Set(days)].sort((a, b) => a - b), key = list.join(",");
  if (list.length === 7) return "todos los días";
  if (key === "0,1,2,3,4") return "de lunes a viernes";
  if (key === "5,6") return "los fines de semana";
  const names = list.map(day => TASK_DAYS[day]);
  return "los " + (names.length > 1 ? names.slice(0, -1).join(", ") + " y " + names.at(-1) : names.join(""));
}
function taskWhen(every, times, days) {
  if (every === "una") return "una vez";
  if (every === "dias") return (times > 1 ? times + " veces " : "") + taskDaysText(days);
  if (times > 1) return times + " veces " + (every === "dia" ? "al día" : "por semana");
  return every === "dia" ? "cada día" : "cada semana";
}
function taskProgress(task) {
  const when = task.every === "semana" ? "esta semana" : "hoy";
  if (task.every === "una") return "";
  if (task.every === "dias" && !task.today) return task.next ? "toca el " + TASK_DAY[weekdayOf(task.next)] + " " + gameDay(task.next) : "";
  if ((task.times || 1) > 1 || task.count > 1) return task.count > (task.times || 1) ? task.count + " veces " + when : task.count + " de " + task.times + " " + when;
  return "";
}
function taskStreak(task) {
  const count = task.streak;
  if (!count) return "";
  if (task.every === "semana") return "🔥 " + count + (count === 1 ? " semana" : " semanas");
  if (task.every === "dias") return "🔥 " + count + ((task.days || []).length === 1 ? " " + (count === 1 ? TASK_DAY : TASK_DAYS)[task.days[0]] : count === 1 ? " vez seguida" : " seguidas");
  return "🔥 " + count + (count === 1 ? " día" : " días");
}
function renderGameTasks(game) {
  const list = $("game-tasks");
  if (!list) return;
  const tasks = game.tasks || [], sections = game.sections || [];
  renderTaskSectionOptions(sections); renderGameSections(sections); updateTaskForm();
  if (!tasks.length && !sections.length) { list.replaceChildren(el("p", "Aún no tienes tareas. Añade algo que quieras hacer seguido: ir al gym, estudiar inglés, leer…", "fine")); return; }
  const groups = sections.map(section => [section, tasks.filter(task => task.section === section.id)]);
  const loose = tasks.filter(task => !sections.some(section => section.id === task.section));
  if (loose.length) groups.push([{id:"", name:"Sin sección", icon:"📌"}, loose]);
  list.replaceChildren(...groups.map(([section, items]) => gameSectionGroup(section, items)));
}
function gameSectionGroup(section, tasks) {
  const box = el("div", undefined, "game-section-group"), head = el("div", undefined, "game-section-head"), rows = el("div", undefined, "game-section-tasks");
  head.append(el("span", section.icon || "📁", "game-section-icon"), el("strong", section.name));
  const today = tasks.filter(task => task.today ?? task.every === "dia"), done = today.filter(task => task.done).length;
  if (today.length) head.append(el("span", done + " de " + today.length + " hoy", "game-pill" + (done === today.length ? " met" : "")));
  const add = el("button", "＋ Añadir aquí", "link-button"); add.type = "button";
  add.setAttribute("aria-label", "Añadir una tarea a " + section.name);
  add.onclick = () => startTaskIn(section.id);
  head.append(add);
  rows.setAttribute("role", "list"); rows.setAttribute("aria-label", "Tareas de " + section.name);
  rows.append(...(tasks.length ? tasks.map(gameTaskRow) : [el("p", "Aún sin tareas: «＋ Añadir aquí» pone la tarea nueva en esta sección.", "fine")]));
  box.append(head, rows);
  return box;
}
function gameTaskRow(task) {
  const later = task.every === "dias" && !task.today, can = task.can ?? !task.done, again = task.done && can;
  const row = el("div", undefined, "game-task" + (task.done ? " done" : "") + (later ? " later" : ""));
  const check = el("button", again ? "+1" : task.done ? "✓" : task.count ? String(task.count) : "", "game-check" + (again ? " again" : !task.done && task.count ? " partial" : ""));
  row.setAttribute("role", "listitem");
  check.type = "button"; check.disabled = !can;
  check.setAttribute("aria-label", !can ? task.name + (later ? ": hoy no toca" : ": hecha") : again ? "Marcar «" + task.name + "» otra vez: +" + coinText(task.coins) + " monedas" : "Marcar «" + task.name + "» como hecha");
  if (later) check.title = "Hoy no toca: " + taskProgress(task);
  check.onclick = guard(async () => {
    const pending = currentGame?.album?.ready || [];
    const result = await api("/api/game/task/done", {id:task.id});
    setGame(result.state);
    const after = (result.state?.tasks || []).find(item => item.id === task.id), progress = after ? taskProgress(after) : "";
    const pack = result.state?.album?.ready.some(day => !pending.includes(day));
    celebrateGame(result, "«" + task.name + "» hecha" + (progress ? " (" + progress + ")" : "") + (pack ? ". ¡Ganaste un sobre!" : "."));
    refreshNotices?.().catch?.(() => {});
  });
  const info = el("div", undefined, "game-task-info"), several = (task.times || 1) > 1 || task.extra;
  info.append(el("span", task.name, "game-item-name"),
    el("span", [task.when || TASK_EVERY[task.every], "🪙 " + coinText(task.coins) + (several ? " cada vez" : ""), taskProgress(task), taskStreak(task),
      task.extra ? "repetirla da más" : ""].filter(Boolean).join(" · "), "fine"));
  row.append(check, info);
  if (task.fact) {
    const undo = el("button", "Deshacer", "link-button"); undo.type = "button";
    undo.title = "Quita la última vez que la marcaste";
    undo.onclick = guard(async () => { setGame(await api("/api/game/undo", {id:task.fact})); toast("Deshecho: esa vez de «" + task.name + "» ya no cuenta."); });
    row.append(undo);
  }
  const change = el("button", "Editar", "link-button"); change.type = "button";
  change.setAttribute("aria-label", "Cambiar «" + task.name + "»");
  change.onclick = () => fillTaskForm(task);
  const remove = el("button", "×", "icon-button"); remove.type = "button";
  remove.setAttribute("aria-label", "Quitar «" + task.name + "» de tus tareas"); remove.title = "Quitar de tus tareas (lo que ya ganó se queda)";
  remove.onclick = guard(async () => { setGame(await api("/api/game/task/delete", {id:task.id})); });
  row.append(change, remove);
  return row;
}
// The form of a task: new, or one being changed («Editar»).
function taskDayBoxes() { return [...$("game-task-days").querySelectorAll("[data-day]")]; }
function taskFormDays() { return taskDayBoxes().filter(box => box.checked).map(box => Number(box.dataset.day)); }
function updateTaskForm() {
  const every = $("game-task-every").value, once = every === "una", extra = $("game-task-extra");
  $("game-task-days").hidden = every !== "dias";
  $("game-task-times").disabled = extra.disabled = once;
  if (once) { $("game-task-times").value = "1"; extra.checked = false; }
  const times = Math.max(1, Math.round(Number($("game-task-times").value) || 1)), coins = Number($("game-task-coins").value), days = taskFormDays();
  $("game-task-preview").textContent = coins && !Number.isInteger(coins) ? "Las monedas van sin decimales (" + Math.floor(coins) + " o " + Math.ceil(coins) + "). Si la haces varias veces, usa «Veces»."
    : every === "dias" && !days.length ? "Elige qué días toca."
    : "Así queda: " + taskWhen(every, times, days) + (coins > 0 ? " · 🪙 " + coinText(coins) + (times > 1 || extra.checked ? " cada vez" : "") : "") + (extra.checked ? " · si la repites, también suma" : "");
}
function renderTaskSectionOptions(sections) {
  const select = $("game-task-section"), keep = select.value || gameTaskSection;
  const none = el("option", "Sin sección"); none.value = "";
  select.replaceChildren(none, ...sections.map(section => { const option = el("option", ((section.icon || "") + " " + section.name).trim()); option.value = section.id; return option; }));
  select.value = sections.some(section => section.id === keep) ? keep : "";
}
function resetTaskForm() {
  gameTaskEditing = null;
  $("game-task-name").value = $("game-task-coins").value = ""; $("game-task-times").value = "1"; $("game-task-every").value = "dia";
  $("game-task-extra").checked = false; taskDayBoxes().forEach(box => { box.checked = false; });
  $("game-task-section").value = gameTaskSection;
  $("game-task-save").textContent = "Añadir tarea"; $("game-task-cancel").hidden = true;
  updateTaskForm();
}
function startTaskIn(section) {
  if (gameTaskEditing) resetTaskForm();
  gameTaskSection = section; $("game-task-section").value = section; $("game-tasks-box").open = true;
  $("game-task-form").scrollIntoView?.({block:"center"}); $("game-task-name").focus?.();
}
function fillTaskForm(task) {
  gameTaskEditing = task.id;
  $("game-task-name").value = task.name; $("game-task-coins").value = String(task.coins); $("game-task-times").value = String(task.times || 1);
  $("game-task-every").value = task.every; $("game-task-section").value = task.section || ""; $("game-task-extra").checked = Boolean(task.extra);
  taskDayBoxes().forEach(box => { box.checked = (task.days || []).includes(Number(box.dataset.day)); });
  $("game-task-save").textContent = "Guardar cambios"; $("game-task-cancel").hidden = false;
  updateTaskForm(); $("game-tasks-box").open = true;
  $("game-task-form").scrollIntoView?.({block:"center"}); $("game-task-name").focus?.();
}
// Tus secciones: rename, change the icon or take one off (its tasks go to «Sin sección»).
function renderGameSections(sections) {
  const box = $("game-sections");
  if (!box || box.contains(document.activeElement)) return;  // A name being typed is not undone by the refresh each minute.
  box.replaceChildren(...sections.map(section => {
    const row = el("form", undefined, "game-section-row"), icon = el("input"), name = el("input"), save = el("button", "Guardar", "link-button"), remove = el("button", "×", "icon-button");
    icon.value = section.icon || ""; icon.maxLength = 8; icon.setAttribute("aria-label", "Ícono de " + section.name);
    name.value = section.name; name.maxLength = 30; name.setAttribute("aria-label", "Nombre de la sección " + section.name);
    save.type = "submit"; remove.type = "button";
    row.onsubmit = guard(async event => {
      event.preventDefault?.();
      const updated = await api("/api/game/section", {id:section.id, name:name.value, icon:icon.value}); document.activeElement?.blur?.(); setGame(updated); toast("Sección guardada.");
    });
    remove.setAttribute("aria-label", "Quitar la sección " + section.name); remove.title = "Quitar la sección (sus tareas pasan a «Sin sección»)";
    remove.onclick = guard(async () => {
      setGame(await api("/api/game/section/delete", {id:section.id}));
      toast("Quité «" + section.name + "»" + (section.tasks ? ": sus tareas quedaron en «Sin sección»." : "."));
    });
    row.append(icon, name, el("span", section.tasks + (section.tasks === 1 ? " tarea" : " tareas"), "fine"), save, remove);
    return row;
  }));
}
// «£15» or «15.50» with a £ becomes coins at the game's rate; a plain number is coins.
function rewardPrice(text, rules) {
  const value = String(text || "").trim().replace(",", ".");
  const symbol = value.match(/^(£|MX\$|\$)\s*/i);
  if (symbol) { const pounds = Number(DobbyRegion.pounds(value.slice(symbol[0].length), symbol[1] === "£" ? "GBP" : "MXN")); return pounds > 0 ? Math.ceil(Math.round(pounds * 100) * rules.coins_per_pound / 100) : NaN; }
  return Number(value);
}
function renderGameRules(rules) {
  gameRuleInputs = GAME_RULES.map(([key]) => { const input = el("input"); input.type = "number"; input.step = "1"; input.min = "0"; input.value = String(rules[key] ?? ""); input.dataset.rule = key;
    if (key === "linkedin_weekly") input.max = "1";
    input.addEventListener("input", () => { gameRulesDirty = true; }); return input; });
  const save = el("button", "Guardar reglas", "primary"), actions = el("div", undefined, "jobs-actions wide");
  save.type = "submit"; actions.append(save);
  $("game-rules-form").replaceChildren(...GAME_RULES.map(([, label], index) => { const field = el("label", label); field.append(gameRuleInputs[index]); return field; }), actions);
}
function updateGameCash() {
  const game = currentGame, pounds = Number(DobbyRegion.pounds($("game-cash-pounds").value));
  $("game-reward-price").placeholder = DobbyRegion.current().currency === "MXN" ? "1500 o MX$300" : "1500 o £15";
  $("game-cash-pounds").max = String(10000 * (DobbyRegion.current().currency === "MXN" ? DobbyRegion.current().rate : 1));
  $("game-cash-unit").textContent = DobbyRegion.current().currency === "MXN" ? "Pesos mexicanos" : "Libras";
  if (!game) return;
  const price = pounds > 0 ? Math.ceil(Math.round(pounds * 100) * game.rules.coins_per_pound / 100) : 0;
  $("game-cash-price").textContent = price ? "Cuesta 🪙 " + coinText(price) + (price > game.balance ? " · te faltan " + coinText(price - game.balance) : "")
    : "🪙 " + coinText(game.rules.coins_per_pound) + " = " + DobbyRegion.money(1) + " · tienes ≈ " + DobbyRegion.money(game.pounds);
  $("game-cash-save").disabled = !price || price > game.balance;
}
async function gameRedeem(data, message) {
  const result = await api("/api/game/redeem", data);
  setGame(result); toast(message + " Si fue sin querer, se deshace en Movimientos.");
  return result;
}
// After a state change or a CV registered by hand: what it earned, said once.
function celebrateGame(game, prefix = "") {
  const changes = (game?.changes || []).filter(change => change.coins);
  if (!changes.length) { if (prefix) toast(prefix); return; }
  const total = changes.reduce((sum, change) => sum + change.coins, 0);
  const goal = changes.some(change => change.reason === "weekly_goal" && change.coins > 0), streak = changes.find(change => change.reason === "streak_bonus" && change.coins > 0);
  toast((prefix ? prefix + " " : "") + (total >= 0 ? "+" : "") + coinText(total) + " monedas" + (goal ? " · ¡Meta de la semana cumplida!" : "") + (streak ? " · ¡Bono de racha!" : "")
    + " · Tienes 🪙 " + coinText(game.balance) + ".");
}
async function makeDraft(kind, extra, button) {
  const label = button.textContent;
  button.disabled = true; button.textContent = "Escribiendo…";
  try { await api("/api/jobs/draft", {kind, ...extra}); $("jobs-drafts-box").open = true; toast(button.closest?.("#jobs-tab-linkedin") ? "Borrador listo. Púlsalo en Borradores para abrirlo." : "Borrador listo en la pestaña LinkedIn y borradores."); await refreshJobs(); }
  finally { button.disabled = false; button.textContent = label; }
}
async function publishDraft(draft) {
  const images = (draft.images || []).map(image => ({...image}));
  const accountRevision = jobs?.linkedin?.account_revision || "";
  let text = draft.content, advice = draft.editorial;
  while (true) {
    const pending = askJobs("Publicar en LinkedIn", "Revisa el texto, las fotos y la sugerencia local. Se publicará como público en el perfil de " + (jobs?.linkedin?.name || "la cuenta conectada") + (images.length ? " con " + images.length + " foto(s)." : "."), text, "Publicar", "", images);
    renderPostAdvice($("jobs-dialog-advice"), advice);
    $("jobs-dialog-confirm").disabled = Boolean(advice?.timeline?.some(issue => issue.blocking));
    let revision=0, timer, active=true;
    $("jobs-dialog-input").oninput = () => {
      const current=++revision, value=$("jobs-dialog-input").value;
      clearTimeout(timer); $("jobs-dialog-confirm").disabled=true;
      timer=setTimeout(async()=>{
        try {
          const result=await api("/api/linkedin/review",{draft_id:draft.id,text:value});
          if(!active || current!==revision) return;
          renderPostAdvice($("jobs-dialog-advice"),result);
          $("jobs-dialog-confirm").disabled=Boolean(result.timeline?.some(issue=>issue.blocking));
        } catch { if(active && current===revision) $("jobs-dialog-confirm").disabled=false; }
      },300);
    };
    text = await pending; active=false; clearTimeout(timer); $("jobs-dialog-input").oninput=null;
    if(text===null) return;
    advice=await api("/api/linkedin/review",{draft_id:draft.id,text});
    if(advice.timeline?.some(issue=>issue.blocking)) { toast("Ajusta las referencias temporales del texto antes de publicar."); continue; }
    const published = await api("/api/linkedin/publish", {draft_id:draft.id, text, confirmed:true, image_ids:images.map(image => image.id), account_revision:accountRevision});
    $("jobs-published-box").open = true;
    celebrateGame(published?.game, "Publicado en LinkedIn. Lo pasé a Publicados."); await refreshJobs(); refreshNotices(); return;
  }
}
async function copyText(text) {
  try { await navigator.clipboard.writeText(text); toast("Contexto copiado."); }
  catch {
    $("prompt").closest("details").open = true;
    $("prompt").focus(); $("prompt").select();
    toast("Seleccioné el texto. Usa Ctrl+C para copiarlo.");
  }
}
$("app-version").onclick = openAppVersion;
$("version-check").onclick = refreshAppVersion;
$("version-reopen").onclick = guard(reopenDobby);
document.addEventListener("DOMContentLoaded", () => { renderAppVersion(); refreshAppVersion(); });
document.addEventListener("DOMContentLoaded", () => { try { watchWindowControls(); } catch {} try { setupOwnWindow(); } catch {} });
// DOBBY's own window (workbench/window.py) has no Windows title bar: this is its bar.
// ☰ menu · side bar · back/forward · DOBBY / project / conversation · Nueva · window buttons. The empty parts drag the window.
var ownWindowReady = false, navHistory = [], navIndex = -1, navMoving = false;  // var: used by tab() before this line runs.
function wb(id) { return $(id) || $("window-bar")?.querySelector("#" + id) || null; }
function windowApi() { return globalThis.pywebview?.api || {}; }
function navState() { return {tab: $("utility-panel").hidden ? "desk" : $("utility-panel").dataset.tab || "desk", conversation: conversationId}; }
function rememberPlace() {
  if (!ownWindowReady || navMoving) return;
  const place = navState(), last = navHistory[navIndex];
  if (last && last.tab === place.tab && last.conversation === place.conversation) return;
  navHistory = navHistory.slice(0, navIndex + 1); navHistory.push(place); navIndex = navHistory.length - 1;
  if (navHistory.length > 50) { navHistory.shift(); navIndex--; }
  renderWindowBar();
}
async function goPlace(step) {
  const target = navHistory[navIndex + step];
  if (!target) return;
  navMoving = true;
  try {
    navIndex += step;
    if (target.conversation && target.conversation !== conversationId) await loadConversation(target.conversation);
    const now = navState().tab;
    if (target.tab !== now) tab(target.tab, null, false);
  } finally { navMoving = false; renderWindowBar(); }
}
function conversationLabel() {
  const first = (messages || []).find(item => item.role === "user" && typeof item.content === "string");
  return first ? first.content.replace(/\s+/g, " ").trim().slice(0, 48) + (first.content.length > 48 ? "…" : "") : "Nueva conversación";
}
function renderWindowBar() {
  if (!ownWindowReady) return;
  wb("window-back").disabled = navIndex <= 0; wb("window-forward").disabled = navIndex >= navHistory.length - 1;
  wb("window-conversation").textContent = conversationLabel();
  const rail = !document.body.classList.contains("rail-hidden");
  wb("window-rail").setAttribute("aria-pressed", String(rail)); wb("window-rail").title = rail ? "Ocultar la barra lateral" : "Mostrar la barra lateral";
}
// Line icons drawn at a fixed size, so they look the same whatever the window or page size.
const WINDOW_ICONS = {menu:"M2.5 4h11M2.5 8h11M2.5 12h11", rail:"M4 3h8a2 2 0 0 1 2 2v6a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2zM6.5 3v10",
  back:"M10 3.5 5.5 8l4.5 4.5", forward:"M6 3.5 10.5 8 6 12.5", minimize:"M3 8.5h10", maximize:"M3.5 3.5h9v9h-9z",
  restore:"M5.5 5.5h7v7h-7zM3.5 10.5v-7h7", close:"M4 4l8 8M12 4l-8 8"};
function windowIcon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"), path = document.createElementNS("http://www.w3.org/2000/svg", "path");
  svg.setAttribute("viewBox", "0 0 16 16"); svg.setAttribute("aria-hidden", "true"); svg.setAttribute("class", "window-icon");
  path.setAttribute("d", WINDOW_ICONS[name]); svg.append(path); return svg;
}
function windowButton(id, label, icon, onClick) {
  const button = el("button", undefined, "window-button"); button.type = "button"; button.id = id; button.append(windowIcon(icon));
  button.setAttribute("aria-label", label); button.title = label; button.onclick = onClick; return button;
}
function showMaximized(maximized) {
  document.body.classList.toggle("window-maximized", Boolean(maximized));
  const button = wb("window-maximize"); if (!button) return;
  button.replaceChildren(windowIcon(maximized ? "restore" : "maximize"));
  button.title = maximized ? "Restaurar" : "Maximizar"; button.setAttribute("aria-label", button.title);
}
const WINDOW_MENU = [
  ["Archivo", [["Nueva conversación", () => $("new-chat").click()], ["Nuevo proyecto", () => $("new-project").click()], ["Abrir en Chrome", () => api("/api/desktop/open-in-browser", {})], ["Cerrar ventana", () => windowApi().close?.()]]],
  ["Editar", [["Deshacer", () => document.execCommand?.("undo")], ["Rehacer", () => document.execCommand?.("redo")], ["Cortar", () => document.execCommand?.("cut")],
    ["Copiar", () => document.execCommand?.("copy")], ["Pegar", () => document.execCommand?.("paste")], ["Seleccionar todo", () => document.execCommand?.("selectAll")]]],
  ["Ver", [["Barra lateral", () => toggleRail()], ["Dobby en la esquina o en el chat", () => setDobbyPlace(dobbyHome.place === "corner" ? "chat" : "corner")], ["Acercar", () => zoomPage(0.1)], ["Alejar", () => zoomPage(-0.1)], ["Tamaño normal", () => zoomPage(0)],
    ["Pantalla completa", () => windowApi().fullscreen?.()], ["Recargar", () => globalThis.location?.reload?.()]]],
  ["Ayuda", [["Ayuda de DOBBY", () => tab("help")], ["Versiones y cambios", () => openAppVersion()], ["Ajustes", () => tab("settings")]]]
];
function toggleRail() {
  document.body.classList.toggle("rail-hidden");
  try { localStorage.setItem("dobby.rail-hidden", document.body.classList.contains("rail-hidden") ? "1" : "0"); } catch {}
  applyPanelLayout(); renderWindowBar();
}
var pageZoom = 1;
function zoomPage(step) {
  pageZoom = step === 0 ? 1 : Math.min(1.6, Math.max(0.7, Math.round((pageZoom + step) * 10) / 10));
  document.documentElement.style.zoom = String(pageZoom);
  try { localStorage.setItem("dobby.zoom", String(pageZoom)); } catch {}
}
function closeWindowMenu() { $("window-menu").hidden = true; wb("window-menu-button").setAttribute("aria-expanded", "false"); }
function openWindowMenu() {
  const menu = $("window-menu"); menu.replaceChildren();
  for (const [title, items] of WINDOW_MENU) {
    const group = el("div", undefined, "window-menu-group"); group.append(el("p", title, "window-menu-title"));
    for (const [label, action] of items) {
      const item = el("button", label, "window-menu-item"); item.type = "button"; item.setAttribute("role", "menuitem");
      item.onclick = guard(async () => { closeWindowMenu(); await action(); });
      group.append(item);
    }
    menu.append(group);
  }
  menu.hidden = false; wb("window-menu-button").setAttribute("aria-expanded", "true");
}
async function toggleMaximize() {
  showMaximized(await windowApi().toggle_maximize?.());
}
function startResize(event, edge) {
  if (event.button !== 0 || document.body.classList.contains("window-maximized")) return;
  event.preventDefault?.();
  const start = {x:event.screenX, y:event.screenY, w:globalThis.outerWidth, h:globalThis.outerHeight};
  let frame = null, size = null;
  const move = moved => {
    const dx = moved.screenX - start.x, dy = moved.screenY - start.y;
    size = [start.w + (edge.includes("left") ? -dx : edge.includes("right") ? dx : 0), start.h + (edge.includes("top") ? -dy : edge.includes("bottom") ? dy : 0)];
    if (!frame) frame = (globalThis.requestAnimationFrame || (fn => setTimeout(fn, 16)))(() => { frame = null; windowApi().resize_to?.(size[0], size[1], edge); });
  };
  const stop = () => { globalThis.removeEventListener?.("mousemove", move); globalThis.removeEventListener?.("mouseup", stop); };
  globalThis.addEventListener?.("mousemove", move); globalThis.addEventListener?.("mouseup", stop);
}
function setupOwnWindow() {
  if (ownWindowReady || !globalThis.pywebview) return;
  ownWindowReady = true;
  document.body.classList.add("own-window");
  const bar = $("window-bar"); bar.hidden = false;
  const left = el("div", undefined, "window-bar-side");
  const menuButton = windowButton("window-menu-button", "Menú", "menu", () => $("window-menu").hidden ? openWindowMenu() : closeWindowMenu());
  menuButton.setAttribute("aria-haspopup", "menu"); menuButton.setAttribute("aria-expanded", "false");
  left.append(menuButton, windowButton("window-rail", "Ocultar la barra lateral", "rail", toggleRail),
    windowButton("window-back", "Atrás", "back", guard(() => goPlace(-1))), windowButton("window-forward", "Adelante", "forward", guard(() => goPlace(1))));
  // Where you are: DOBBY / project (the same selector as always) / conversation. The empty space drags the window.
  const path = el("div", undefined, "window-path window-drag");
  // The logo (0.1.52) goes with the name; both are part of the empty space that drags the window.
  const brand = el("span", undefined, "window-brand window-drag"), logo = el("img", undefined, "window-logo window-drag");
  logo.src = "/dobby-logo.png"; logo.alt = ""; logo.draggable = false;
  brand.append(logo, el("span", "DOBBY", "window-drag"));
  path.append(brand, el("span", "|", "window-slash window-drag"), document.querySelector(".project-picker"),
    el("span", "|", "window-slash window-drag"), el("span", "", "window-conversation window-drag"), $("app-version"));
  path.querySelector(".window-conversation").id = "window-conversation";
  const right = el("div", undefined, "window-bar-side right");
  for (const id of ["notices-open", "post-alerts-open", "imports-reminder-open", "new-chat"]) if ($(id)) right.append($(id));
  const closeButton = windowButton("window-close", "Cerrar", "close", () => windowApi().close?.()); closeButton.classList.add("close");
  right.append(windowButton("window-minimize", "Minimizar", "minimize", () => windowApi().minimize?.()),
    windowButton("window-maximize", "Maximizar", "maximize", guard(toggleMaximize)), closeButton);
  bar.replaceChildren(left, path, right, $("window-menu"));
  bar.addEventListener("dblclick", event => { if (event.target?.classList?.contains("window-drag")) toggleMaximize().catch(() => {}); });
  for (const edge of ["top", "bottom", "left", "right", "top-left", "top-right", "bottom-left", "bottom-right"]) {
    const grip = el("div", undefined, "resize-grip " + edge); grip.dataset.edge = edge;
    grip.addEventListener("mousedown", event => startResize(event, edge)); document.body.append(grip);
  }
  document.addEventListener("pointerdown", event => { if (!$("window-menu").hidden && !$("window-bar").contains(event.target)) closeWindowMenu(); });
  try { if (localStorage.getItem("dobby.rail-hidden") === "1") document.body.classList.add("rail-hidden"); } catch {}
  try { const saved = parseFloat(localStorage.getItem("dobby.zoom")); if (saved >= 0.7 && saved <= 1.6) { pageZoom = saved; document.documentElement.style.zoom = String(saved); } } catch {}
  Promise.resolve(windowApi().maximized?.()).then(showMaximized).catch(() => {});
  applyPanelLayout(); rememberPlace(); renderWindowBar();
}
globalThis.addEventListener?.("pywebviewready", () => { try { setupOwnWindow(); } catch {} });

document.addEventListener("visibilitychange", () => {
  if (document.hidden) clearTimeout(versionTimer); else refreshAppVersion();
});
globalThis.addEventListener?.("focus", () => {
  refreshAppVersion(); takePendingOpen(); refreshDobbyHome();
  if (conversationId) markSeen({conversation_id:conversationId});
});

// ── 0.1.68 · Proyecto: instrucciones y archivos, otro chat como referencia y mover chats ──────────────────────
// Everything here is local: choosing, saving and moving never call an AI. What is sent goes with your next message.
function svgIcon(id) {
  const svg = document.createElementNS(SVG_NS, "svg"), use = document.createElementNS(SVG_NS, "use");
  svg.setAttribute("class", "icon"); svg.setAttribute("aria-hidden", "true"); svg.setAttribute("focusable", "false");
  use.setAttribute("href", "#" + id); svg.append(use); return svg;
}
const countText68 = value => Number(value || 0).toLocaleString("es-MX");
function currentProject() { return (state?.projects || []).find(project => project.id === projectId) || null; }
function savedChat() { return messages.some(message => typeof message.id === "string" && /:(user|assistant)$/.test(message.id)); }

// Proyecto (panel): what DOBBY knows of this project.
const KNOWLEDGE_SUFFIXES = new Set([".txt",".md",".markdown",".csv",".tsv",".json",".jsonl",".py",".js",".mjs",".cjs",".ts",".tsx",".jsx",".html",
  ".css",".xml",".yaml",".yml",".sql",".log",".toml",".ini",".tex",".pdf",".docx",
  // The same extra code types as workbench/project_knowledge.py (EXTRA_TEXT).
  ".gd",".gdshader",".tscn",".tres",".cfg",".cs",".c",".h",".cpp",".hpp",".java",".kt",".rs",".go",".rb",".php",".lua",".sh",".ps1",".bat",".cmd",
  ".swift",".dart",".vue",".svelte",".scss",".sass",".less",".rst",".srt"]);
const KNOWLEDGE_SKIP = new Set(["node_modules",".git","__pycache__",".venv","venv","dist","build",".next",".cache",".idea",".vscode"]);
const KNOWLEDGE_FOLDER_LIMIT = 100;
function fileSuffix(name) { const dot = String(name).lastIndexOf("."); return dot > 0 ? String(name).slice(dot).toLowerCase() : ""; }
// The project whose page is open in Chats y proyectos (0.1.70), not necessarily the one in use.
function knowledgeId() { return viewedProject()?.id ?? projectId; }
async function refreshKnowledge() {
  const project = knowledgeId(), revision = ++knowledgeRevision;
  const result = await api("/api/project/knowledge?project_id=" + project);
  if (project !== knowledgeId() || revision !== knowledgeRevision) return;
  knowledgeState = result; renderKnowledge();
}
function knowledgeBudgetText(totals, limits, instructions) {
  if (!totals.enabled) return instructions ? "Con cada mensaje van tus instrucciones (≈" + countText68(Math.ceil(instructions / 4)) + " tokens)." : "Todavía no hay nada guardado en este proyecto.";
  const files = totals.enabled === 1 ? "1 archivo en uso" : countText68(totals.enabled) + " archivos en uso";
  if (totals.whole) return files + " · " + countText68(totals.characters) + " caracteres. Van completos en cada mensaje, con las instrucciones (≈" + countText68(totals.sent_tokens) + " tokens de entrada).";
  return files + " · " + countText68(totals.characters) + " caracteres: más de lo que cabe en un mensaje (" + countText68(limits.budget) +
    "). Cada mensaje lleva las partes que más se parecen a lo que preguntas y un índice de todos (≈" + countText68(totals.sent_tokens) + " tokens de entrada).";
}
function renderKnowledge() {
  const data = knowledgeState;
  if (!data || data.project?.id !== knowledgeId() || data.general) return;
  $("knowledge-name").textContent = data.project.name;
  if (!$("knowledge-about").open) {
    $("knowledge-project-name").value = data.project.name; $("knowledge-project-goal").value = data.project.goal;
    parentOptions($("knowledge-project-parent"), data.project.parent_id, data.project.id);
  }
  // 0.1.75: what the projects above lend to this one.
  const lent = (data.inherited || []).map(item => "«" + item.name + "» (" + [item.instructions ? "instrucciones" : "", item.files ? (item.files === 1 ? "1 archivo" : item.files + " archivos") : ""].filter(Boolean).join(" y ") + ")");
  $("knowledge-inherited").hidden = !lent.length;
  $("knowledge-inherited").textContent = lent.length ? "También usa lo de " + lent.join(", ") + ": va antes que lo de este proyecto en cada mensaje." : "";
  const box = $("knowledge-instructions");
  if (box.dataset.project !== String(knowledgeId()) || box.dataset.saved === box.value) { box.value = data.instructions; box.dataset.saved = data.instructions; }
  box.dataset.project = String(knowledgeId());
  showInstructionsState();
  $("knowledge-budget").textContent = knowledgeBudgetText(data.totals, data.limits, data.instructions.length);
  $("knowledge-folders").replaceChildren(...data.folders.map(name => { const option = el("option"); option.value = name; return option; }));
  for (const id of ["knowledge-upload","knowledge-upload-folder","knowledge-new-note"]) $(id).disabled = knowledgeUploading;
  const list = $("knowledge-files"); list.replaceChildren();
  if (!data.files.length) { list.append(el("p", "Sin archivos todavía. Sube documentos o una carpeta, o escribe una nota.", "fine knowledge-empty")); return; }
  const groups = new Map([["", []]]);
  for (const folder of data.folders) groups.set(folder, []);
  for (const item of data.files) groups.get(item.folder)?.push(item);
  for (const [folder, items] of groups) {
    if (!items.length && !folder) continue;
    const group = el("details", undefined, "knowledge-folder"); group.open = true; group.dataset.folder = folder;
    const summary = el("summary");
    const toggle = el("input"); toggle.type = "checkbox"; toggle.checked = items.length > 0 && items.every(item => item.enabled);
    toggle.indeterminate = items.some(item => item.enabled) && !toggle.checked;
    toggle.setAttribute("aria-label", "Usar todo " + (folder ? "«" + folder + "»" : "lo que no está en carpeta"));
    toggle.onclick = event => event.stopPropagation();
    toggle.onchange = guard(async () => { await api("/api/project/folder", {project_id:knowledgeId(), action:"enable", folder, enabled:toggle.checked}); await refreshKnowledge(); });
    summary.append(toggle, svgIcon("icon-folder"), el("span", folder || "Sin carpeta", "knowledge-folder-name"), el("span", String(items.length), "note-count"));
    if (folder) {
      const rename = el("button", "Renombrar", "text-button"); rename.type = "button";
      rename.onclick = guard(async event => { event.preventDefault(); await renameKnowledgeFolder(folder); });
      const remove = el("button", "Borrar", "text-button"); remove.type = "button";
      remove.onclick = guard(async event => {
        event.preventDefault();
        if (!confirm("¿Borrar la carpeta «" + folder + "» y sus " + items.length + " archivos del proyecto? Tus archivos originales no se tocan.")) return;
        await api("/api/project/folder", {project_id:knowledgeId(), action:"delete", folder}); await refreshKnowledge(); toast("Carpeta borrada del proyecto.");
      });
      summary.append(rename, remove);
    }
    group.append(summary);
    for (const item of items) group.append(knowledgeRow(item));
    list.append(group);
  }
}
function knowledgeRow(item) {
  const row = el("div", undefined, "knowledge-file" + (item.enabled ? "" : " off"));
  const use = el("input"); use.type = "checkbox"; use.checked = item.enabled; use.setAttribute("aria-label", "Usar " + item.name);
  use.title = item.enabled ? "Se usa en los mensajes de este proyecto" : "Guardado, pero no se manda";
  use.onchange = guard(async () => { await api("/api/project/files/update", {project_id:knowledgeId(), id:item.id, enabled:use.checked}); await refreshKnowledge(); });
  const open = el("button", item.name, "knowledge-file-name"); open.type = "button"; open.title = "Ver, mover o renombrar";
  open.onclick = guard(() => openKnowledgeFile(item));
  const kind = item.kind === "nota" ? "Nota" : item.extraction === "pdf_text" ? "PDF" : item.extraction === "docx_text" ? "DOCX" : (fileSuffix(item.name).slice(1).toUpperCase() || "Texto");
  row.append(use, open, el("span", kind + " · " + countText68(item.characters) + " caracteres", "fine"));
  return row;
}
function showInstructionsState() {
  const box = $("knowledge-instructions"), changed = box.value !== (box.dataset.saved ?? "");
  $("knowledge-instructions-save").disabled = !changed;
  $("knowledge-instructions-count").textContent = countText68(box.value.length) + " / " + countText68(knowledgeState?.limits?.instructions || 8000) + (changed ? " · sin guardar" : "");
}
async function renameKnowledgeFolder(folder) {
  const name = prompt("Nuevo nombre (o ruta, como «Docs/viejos») para «" + folder + "»:", folder);
  if (name === null || name.trim() === folder) return;
  const result = await api("/api/project/folder", {project_id:knowledgeId(), action:"rename", folder, new_folder:name});
  await refreshKnowledge(); toast(result.moved === 1 ? "1 archivo cambió de carpeta." : countText68(result.moved) + " archivos cambiaron de carpeta.");
}
let knowledgeEditing = null;
async function openKnowledgeFile(item = null) {
  knowledgeEditing = item ? await api("/api/project/file?project_id=" + knowledgeId() + "&id=" + encodeURIComponent(item.id)) : null;
  const note = !knowledgeEditing || knowledgeEditing.kind === "nota";
  $("knowledge-file-heading").textContent = !knowledgeEditing ? "Nueva nota" : note ? "Nota del proyecto" : "Archivo del proyecto";
  $("knowledge-file-name").value = knowledgeEditing?.name || "";
  $("knowledge-file-folder").value = knowledgeEditing ? knowledgeEditing.folder : $("knowledge-target-folder").value.trim();
  $("knowledge-file-text").value = knowledgeEditing?.text || "";
  $("knowledge-file-text").readOnly = !note; $("knowledge-file-text").required = note;
  $("knowledge-file-delete").hidden = !knowledgeEditing;
  $("knowledge-file-info").textContent = !knowledgeEditing ? "Se guarda como texto del proyecto y va con tus mensajes como un archivo más." :
    note ? "Editada " + new Date(knowledgeEditing.updated_at).toLocaleString("es-MX", {timeZone:DobbyRegion.zone()}) + "." :
    "Es el texto que DOBBY sacó del archivo; para cambiarlo, sube otra vez el archivo con el mismo nombre. Aquí puedes renombrarlo o moverlo de carpeta." +
      (knowledgeEditing.warnings?.length ? " " + knowledgeEditing.warnings.join(" ") : "");
  $("knowledge-file-dialog").showModal(); $(knowledgeEditing ? "knowledge-file-folder" : "knowledge-file-name").focus({preventScroll:true});
}
async function saveKnowledgeFile() {
  const item = knowledgeEditing, folder = $("knowledge-file-folder").value, name = $("knowledge-file-name").value;
  if (!item || item.kind === "nota") await api("/api/project/note", {project_id:knowledgeId(), id:item?.id ?? null, folder, name, text:$("knowledge-file-text").value});
  else await api("/api/project/files/update", {project_id:knowledgeId(), id:item.id, folder, name});
  $("knowledge-file-dialog").close(); await refreshKnowledge(); toast(item ? "Cambios guardados." : "Nota guardada en el proyecto.");
}
async function uploadKnowledge(files, fromFolder = false) {
  const candidates = [...(files || [])];
  if (!candidates.length || knowledgeUploading) return;
  const project = knowledgeId(), target = $("knowledge-target-folder").value.trim();
  const counts = {added:0, replaced:0, unchanged:0}, skipped = [], failures = [];
  const chosen = [];
  for (const file of candidates) {
    const parts = String(fromFolder && file.webkitRelativePath || file.name).split("/").filter(Boolean);
    if (parts.slice(0, -1).some(part => KNOWLEDGE_SKIP.has(part) || part.startsWith("."))) continue;  // Tools' folders, never the project.
    if (!KNOWLEDGE_SUFFIXES.has(fileSuffix(file.name))) { skipped.push(file.name); continue; }
    if (file.size > attachmentLimits.file) { failures.push(file.name + ": supera 8 MB."); continue; }
    const folder = [...target.split("/").filter(Boolean), ...parts.slice(0, -1)].slice(0, 4).join("/");
    chosen.push({file, folder});
  }
  if (chosen.length > KNOWLEDGE_FOLDER_LIMIT) {
    failures.push("Solo se suben " + KNOWLEDGE_FOLDER_LIMIT + " archivos a la vez; quedaron " + countText68(chosen.length - KNOWLEDGE_FOLDER_LIMIT) + " fuera.");
    chosen.length = KNOWLEDGE_FOLDER_LIMIT;
  }
  knowledgeUploading = true; renderKnowledge();
  try {
    for (const [index, {file, folder}] of chosen.entries()) {
      if (project !== knowledgeId()) break;
      $("knowledge-status").textContent = "Guardando " + (index + 1) + " de " + chosen.length + ": " + file.name + "…";
      try {
        const result = await api("/api/project/files", {project_id:project, folder, name:file.name, data_base64:await encodeFile(file)});
        counts[result.status] = (counts[result.status] || 0) + 1;
      } catch (error) { failures.push(file.name + ": " + error.message); }
    }
  } finally {
    knowledgeUploading = false;
    if (project === knowledgeId()) {
      const done = [counts.added && countText68(counts.added) + (counts.added === 1 ? " nuevo" : " nuevos"),
        counts.replaced && countText68(counts.replaced) + (counts.replaced === 1 ? " actualizado" : " actualizados"),
        counts.unchanged && countText68(counts.unchanged) + " sin cambios"].filter(Boolean).join(", ");
      $("knowledge-status").textContent = [done ? "Listo: " + done + "." : chosen.length ? "" : "No había archivos que se puedan guardar.",
        skipped.length ? countText68(skipped.length) + " sin formato compatible (por ejemplo " + skipped.slice(0, 3).join(", ") + ")." : "",
        failures.join(" ")].filter(Boolean).join(" ");
      await refreshKnowledge().catch(() => {});
    }
  }
}
$("knowledge-instructions").addEventListener("input", showInstructionsState);
$("knowledge-instructions-save").onclick = guard(async () => {
  const box = $("knowledge-instructions"), text = box.value;
  await api("/api/project/instructions", {project_id:knowledgeId(), text});
  box.dataset.saved = text.trim(); box.value = text.trim(); await refreshKnowledge(); toast(text.trim() ? "Instrucciones guardadas." : "Instrucciones borradas.");
});
$("knowledge-about-form").onsubmit = guard(async event => {
  event.preventDefault();
  const id = knowledgeId(), was = (state?.projects || []).find(item => item.id === id)?.parent_id ?? null;
  const parent = $("knowledge-project-parent").value ? Number($("knowledge-project-parent").value) : null;
  await api("/api/projects/update", {id, name:$("knowledge-project-name").value, goal:$("knowledge-project-goal").value});
  if (parent !== was) await api("/api/projects/move", {id, parent_id:parent});
  state = await api("/api/state");  // Paths and places change for it and everything inside it.
  populateProjects(); $("knowledge-about").open = false; await loadHistory();
  toast(parent !== was ? "Proyecto actualizado: ahora está en " + projectPath(id) + "." : "Proyecto actualizado.");
});
$("knowledge-upload").onclick = () => $("knowledge-file-input").click();
$("knowledge-upload-folder").onclick = () => $("knowledge-folder-input").click();
$("knowledge-file-input").onchange = () => { const files = [...$("knowledge-file-input").files]; $("knowledge-file-input").value = ""; uploadKnowledge(files).catch(error => toast(error.message)); };
$("knowledge-folder-input").onchange = () => { const files = [...$("knowledge-folder-input").files]; $("knowledge-folder-input").value = ""; uploadKnowledge(files, true).catch(error => toast(error.message)); };
$("knowledge-new-note").onclick = guard(() => openKnowledgeFile());
$("knowledge-file-form").onsubmit = guard(async event => { event.preventDefault(); await saveKnowledgeFile(); });
$("knowledge-file-delete").onclick = guard(async () => {
  const item = knowledgeEditing;
  if (!item || !confirm("¿Borrar «" + item.name + "» del proyecto? " + (item.kind === "nota" ? "La nota se pierde." : "Tu archivo original no se toca."))) return;
  await api("/api/project/files/delete", {project_id:knowledgeId(), id:item.id});
  $("knowledge-file-dialog").close(); await refreshKnowledge(); toast("Borrado del proyecto.");
});
dismissOnBackdrop($("knowledge-file-dialog"));
function knowledgeNote(value) {
  // Under an answer: what of the project went with that message (names only).
  const details = el("details", undefined, "message-memory message-knowledge");
  const files = value.files || [];
  details.append(el("summary", "Proyecto: " + [value.instructions ? "instrucciones" : "", files.length ? files.length + (files.length === 1 ? " archivo" : " archivos") : ""].filter(Boolean).join(" y ")));
  const list = el("ul");
  for (const item of files) list.append(el("li", item.path + (item.whole ? "" : " · " + item.parts + (item.parts === 1 ? " parte" : " partes"))));
  if (value.left_out) list.append(el("li", value.left_out + (value.left_out === 1 ? " archivo no cupo en este mensaje" : " archivos no cupieron en este mensaje"), "fine"));
  if (files.length || value.left_out) details.append(list);
  return details;
}

// Otro chat como referencia: like attaching a file, but a chat of DOBBY or some of its paragraphs.
function referenceCounts(item) {
  if (item.whole) return "todo el chat";
  if (item.paragraphs) return item.paragraphs + (item.paragraphs === 1 ? " párrafo" : " párrafos");
  return (item.messages || 0) + (item.messages === 1 ? " mensaje" : " mensajes");
}
function referencePayload(item) {
  return item.parts ? {conversation_id:item.conversation_id, messages:item.parts} : {conversation_id:item.conversation_id};
}
function referenceChip(item, removable = false) {
  const chip = el("div", undefined, (removable ? "attachment-chip" : "message-attachment") + " reference-chip");
  if (removable) chip.setAttribute("role", "listitem");
  chip.append(svgIcon("icon-quote"));
  const label = el("span", "«" + item.title + "»", "attachment-name"); label.title = item.title + (item.project ? " · " + item.project : "");
  label.append(el("small", (item.project ? item.project + " · " : "") + referenceCounts(item) + (item.cut ? " · recortado" : "")));
  chip.append(label);
  if (removable) {
    const remove = el("button", "×", "icon-button"); remove.type = "button"; remove.disabled = busy;
    remove.setAttribute("aria-label", "Quitar la referencia «" + item.title + "»");
    remove.onclick = () => { references = references.filter(other => other !== item); renderReferences(); invalidate(); };
    chip.append(remove);
  } else if (item.conversation_id) {
    chip.classList.add("reference-open"); chip.tabIndex = 0; chip.title = "Abrir ese chat";
    chip.onclick = guard(() => openReferencedChat(item.conversation_id));
  }
  return chip;
}
function renderReferences() {
  const list = $("reference-list");
  if (list) { list.hidden = !references.length; list.replaceChildren(...references.map(item => referenceChip(item, true))); }
  if ($("add-reference")) $("add-reference").disabled = busy;
  updateSendState();
}
async function openReferencedChat(id) {
  if (busy) return toast("Espera a que termine la acción actual.");
  const outline = await api("/api/chat/reference?conversation_id=" + encodeURIComponent(id));
  if (!await useProject(outline.conversation.project_id)) return;
  if (await loadConversation(id)) { invalidate(); tab("desk"); }
}
function citeButton(message) {
  const button = el("button", undefined, "text-button message-cite"); button.type = "button";
  button.append(svgIcon("icon-quote"), el("span", "Citar en otro chat"));
  button.title = "Elegir párrafos de este mensaje para usarlos como referencia en otro chat";
  button.onclick = guard(() => openReferenceDialog({conversation:conversationId, message:message.id}));
  return button;
}
var referencePicker = {chats:[], outline:null, chosen:new Map(), revision:0};
async function openReferenceDialog(start = {}) {
  if (busy) return;
  referencePicker = {chats:[], outline:null, chosen:new Map(), revision:referencePicker.revision + 1};
  $("reference-error").textContent = ""; $("reference-search").value = "";
  $("reference-dialog").showModal();
  if (start.conversation) return showReferenceParts(start.conversation, start.message);
  showReferenceChats();
  const revision = referencePicker.revision;
  try {
    const result = await api("/api/chat/conversations?project_id=0");
    if (revision !== referencePicker.revision) return;
    referencePicker.chats = result.items; renderReferenceChats();
  } catch (error) { $("reference-error").textContent = "No se pudieron leer tus chats. " + error.message; }
}
function showReferenceChats() {
  $("reference-pick").hidden = false; $("reference-parts-view").hidden = true;
  renderReferenceChats(); $("reference-search").focus({preventScroll:true});
}
function renderReferenceChats() {
  const query = plainSearch($("reference-search").value).trim(), list = $("reference-chats");
  const chats = referencePicker.chats.filter(item => !query || plainSearch(item.title + " " + (item.project_kind === "general" ? "sin proyecto" : item.project_name)).includes(query));
  list.replaceChildren();
  if (!chats.length) { list.append(el("p", referencePicker.chats.length ? "Ningún chat coincide." : "Leyendo tus chats…", "fine")); return; }
  for (const item of chats.slice(0, 80)) {
    const button = el("button", undefined, "reference-chat"); button.type = "button"; button.setAttribute("role", "listitem");
    if (item.id === conversationId) button.classList.add("current");
    button.append(el("span", item.title, "conversation-title"),
      el("span", (item.project_kind === "general" ? "Sin proyecto" : item.project_name) + " · " + new Date(item.updated_at).toLocaleDateString("es-MX", {timeZone:DobbyRegion.zone()}) + (item.id === conversationId ? " · este chat" : ""), "fine"));
    button.onclick = guard(() => showReferenceParts(item.id));
    list.append(button);
  }
}
async function showReferenceParts(id, preselect = null) {
  const revision = referencePicker.revision;
  $("reference-pick").hidden = true; $("reference-parts-view").hidden = false;
  $("reference-title").textContent = "Leyendo el chat…"; $("reference-where").textContent = ""; $("reference-parts").replaceChildren();
  referencePicker.chosen = new Map(); referencePicker.outline = null; updateReferenceCount();
  const outline = await api("/api/chat/reference?conversation_id=" + encodeURIComponent(id));
  if (revision !== referencePicker.revision) return;
  referencePicker.outline = outline;
  const where = outline.conversation.project_kind === "general" ? "Sin proyecto" : "Proyecto " + outline.conversation.project_name;
  $("reference-title").textContent = outline.conversation.title;
  $("reference-where").textContent = where + " · " + new Date(outline.conversation.updated_at).toLocaleString("es-MX", {timeZone:DobbyRegion.zone()}) + (outline.omitted ? " · se muestran los últimos 200 mensajes" : "");
  const message = outline.messages.find(item => item.id === preselect);
  if (message) referencePicker.chosen.set(message.id, new Set(message.paragraphs.map((_, index) => index)));
  renderReferenceParts();
}
function renderReferenceParts() {
  const outline = referencePicker.outline, box = $("reference-parts"); box.replaceChildren();
  if (!outline) return;
  if (!outline.messages.length) box.append(el("p", "Este chat todavía no tiene mensajes guardados.", "fine"));
  for (const message of outline.messages) {
    const picked = referencePicker.chosen.get(message.id) || new Set();
    const block = el("div", undefined, "reference-message " + message.role);
    const head = el("label", undefined, "reference-message-head");
    const all = el("input"); all.type = "checkbox"; all.checked = picked.size === message.paragraphs.length;
    all.indeterminate = picked.size > 0 && !all.checked;
    all.onchange = () => {
      if (all.checked) referencePicker.chosen.set(message.id, new Set(message.paragraphs.map((_, index) => index)));
      else referencePicker.chosen.delete(message.id);
      renderReferenceParts();
    };
    head.append(all, el("strong", message.role === "user" ? "Tú" : message.who), el("span", new Date(message.created_at).toLocaleString("es-MX", {timeZone:DobbyRegion.zone()}), "fine"));
    block.append(head);
    if (message.paragraphs.length > 1 || picked.size) {
      message.paragraphs.forEach((text, index) => {
        const row = el("label", undefined, "reference-paragraph" + (picked.has(index) ? " chosen" : ""));
        const check = el("input"); check.type = "checkbox"; check.checked = picked.has(index);
        check.onchange = () => {
          const set = new Set(referencePicker.chosen.get(message.id) || []);
          if (check.checked) set.add(index); else set.delete(index);
          if (set.size) referencePicker.chosen.set(message.id, set); else referencePicker.chosen.delete(message.id);
          renderReferenceParts();
        };
        row.append(check, el("span", text, "reference-text"));
        block.append(row);
      });
    } else block.append(el("p", message.paragraphs[0], "reference-text"));
    box.append(block);
  }
  updateReferenceCount();
}
function updateReferenceCount() {
  let paragraphs = 0;
  for (const set of referencePicker.chosen.values()) paragraphs += set.size;
  const chats = referencePicker.chosen.size;
  $("reference-count").textContent = chats ? countText68(chats) + (chats === 1 ? " mensaje" : " mensajes") + " · " + countText68(paragraphs) + (paragraphs === 1 ? " párrafo" : " párrafos") : "Nada marcado todavía.";
  $("reference-add").disabled = !chats;
  $("reference-whole").disabled = !referencePicker.outline?.messages.length;
}
function addReference(reference) {
  const existing = references.findIndex(item => item.conversation_id === reference.conversation_id);
  if (existing < 0 && references.length >= 5) { $("reference-error").textContent = "Puedes usar hasta 5 chats de referencia por mensaje. Quita uno primero."; return false; }
  if (existing >= 0) references.splice(existing, 1, reference); else references.push(reference);
  $("reference-dialog").close(); renderReferences(); invalidate();
  toast(existing >= 0 ? "Referencia de «" + reference.title + "» actualizada." :
    reference.conversation_id === conversationId ? "Lista para usar. Abre el chat donde la quieras y escribe tu mensaje." : "Referencia añadida a tu mensaje.");
  $("task").focus({preventScroll:true});
  return true;
}
function chosenReference() {
  const outline = referencePicker.outline, parts = [];
  let paragraphs = 0, partial = false;
  for (const message of outline.messages) {
    const set = referencePicker.chosen.get(message.id);
    if (!set?.size) continue;
    if (set.size === message.paragraphs.length) parts.push({id:message.id});
    else { parts.push({id:message.id, paragraphs:[...set].sort((a, b) => a - b)}); partial = true; }
    paragraphs += set.size;
  }
  const project = outline.conversation.project_kind === "general" ? null : outline.conversation.project_name;
  const everything = !outline.omitted && parts.length === outline.messages.length && !partial;
  return {conversation_id:outline.conversation.id, title:outline.conversation.title, project, whole:everything,
    parts:everything ? null : parts, messages:parts.length, paragraphs:partial ? paragraphs : null};
}
$("add-reference").onclick = () => openReferenceDialog();
$("reference-search").oninput = renderReferenceChats;
$("reference-back").onclick = () => { referencePicker.revision++; referencePicker.outline = null; showReferenceChats();
  if (!referencePicker.chats.length) api("/api/chat/conversations?project_id=0").then(result => { referencePicker.chats = result.items; renderReferenceChats(); }).catch(() => {}); };
$("reference-whole").onclick = () => {
  const outline = referencePicker.outline; if (!outline) return;
  addReference({conversation_id:outline.conversation.id, title:outline.conversation.title, whole:true, parts:null,
    project:outline.conversation.project_kind === "general" ? null : outline.conversation.project_name, messages:outline.messages.length});
};
$("reference-add").onclick = () => { if (referencePicker.outline && referencePicker.chosen.size) addReference(chosenReference()); };
$("reference-dialog").addEventListener("close", () => { referencePicker.revision++; });
dismissOnBackdrop($("reference-dialog"));

// Mover un chat a otro proyecto (or to a new one).
let moveTarget = null;
function updateMoveButton() {
  if ($("move-current-chat")) { $("move-current-chat").hidden = !savedChat(); $("move-current-chat").disabled = busy; }
}
function openProjectDialog(parentId = null) {
  // A chat with messages can come along to the new project.
  $("new-project-move-row").hidden = !savedChat() || busy; $("new-project-move").checked = generalProject()?.id === projectId && !parentId;
  // 0.1.75: «Dentro de»: from a project's page it goes inside that project.
  parentOptions($("new-parent"), parentId);
  $("project-heading").textContent = parentId ? "Un proyecto dentro de «" + projectName(parentId) + "»" : "Un nuevo proyecto";
  $("project-dialog").showModal();
}
function openMoveChat(chat) {
  if (busy && chat.id === conversationId) return toast("Espera a que termine la respuesta para mover el chat.");
  moveTarget = chat;
  $("move-chat-title").textContent = "«" + chat.title + "» · ahora en " + (generalProject()?.id === chat.project_id ? "Sin proyecto" : projectName(chat.project_id));
  const select = $("move-chat-project");
  const option = (value, label) => { const item = el("option", label); item.value = String(value); return item; };
  select.replaceChildren(...(state?.projects || []).filter(project => project.id !== chat.project_id)
    .map(project => option(project.id, project.kind === "general" ? "Sin proyecto" : project.path || project.name)), option("__new__", "＋ Proyecto nuevo…"));
  select.value = select.options[0]?.value || "__new__";
  $("move-chat-name").value = ""; $("move-chat-goal").value = ""; $("move-chat-error").textContent = "";
  showMoveTarget(); $("move-chat-dialog").showModal(); select.focus({preventScroll:true});
}
function showMoveTarget() {
  const fresh = $("move-chat-project").value === "__new__";
  $("move-chat-new").hidden = !fresh; $("move-chat-name").required = fresh; $("move-chat-goal").required = fresh;
}
async function followMovedChat(id, target, moved) {
  // The open chat moved: DOBBY goes with it to its new project and keeps what you were writing.
  const keep = {task:$("task").value, details:$("details").value, files:moved?.attachments ? [...attachments] : []};
  populateProjects(target); $("project").value = String(target);
  await loadProject(false);
  $("task").value = keep.task; $("details").value = keep.details;
  if (keep.files.length) { attachments = keep.files; renderAttachments(); }
  invalidate(); resizeTask();
  await loadConversation(id);
}
$("move-chat-project").onchange = showMoveTarget;
$("move-current-chat").onclick = () => {
  const first = messages.find(message => message.role === "user");
  openMoveChat({id:conversationId, title:String(first?.content || "Este chat").slice(0, 100), project_id:projectId});
};
$("move-chat-form").onsubmit = async event => {
  event.preventDefault();
  const chat = moveTarget; if (!chat) return;
  const current = chat.id === conversationId;
  if (current && busy) { $("move-chat-error").textContent = "Espera a que termine la respuesta."; return; }
  $("move-chat-submit").disabled = true; $("move-chat-error").textContent = "";
  try {
    let target = $("move-chat-project").value;
    if (target === "__new__") {
      const created = await api("/api/projects", {name:$("move-chat-name").value, goal:$("move-chat-goal").value});
      target = created.id; state = await api("/api/state"); populateProjects();
    }
    target = Number(target);
    const moved = await api("/api/chat/move", {conversation_id:chat.id, project_id:target, draft_attachment_ids:current ? attachments.map(item => item.id) : []});
    $("move-chat-dialog").close(); moveTarget = null;
    if (current) await followMovedChat(chat.id, target, moved); else await loadHistory();
    toast("Chat movido a " + (moved.general ? "Sin proyecto" : "«" + moved.project_name + "»") + ".");
  } catch (error) { $("move-chat-error").textContent = error.message; }
  finally { $("move-chat-submit").disabled = false; }
};
dismissOnBackdrop($("move-chat-dialog"));

// ── 0.1.69 · Aviso de versión nueva, volver donde estabas, chats recientes y buscar en Chats ─────────────────
// All local: nothing here asks an AI. The browser keeps a small note (localStorage) only to come back after a restart.
const UPDATE_LATER_KEY = "dobby.update-later.v1", RESUME_KEY = "dobby.resume.v1", SEEN_VERSION_KEY = "dobby.seen-version.v1";
const UPDATE_LATER_MS = 3 * 60 * 60 * 1000, RESUME_MS = 10 * 60 * 1000;
let justUpdated = null, updateNoticeTimer = null;
function compareVersions(a, b) {
  const parts = value => String(value || "").split(".").map(Number);
  const [x, y] = [parts(a), parts(b)];
  for (let index = 0; index < 3; index++) if ((x[index] || 0) !== (y[index] || 0)) return (x[index] || 0) - (y[index] || 0);
  return 0;
}
function updateKey() {
  const installed = versionInfo?.installed;
  return installed ? installed.version + ":" + installed.backend_build.slice(0, 12) + ":" + installed.ui_build.slice(0, 12) : "";
}
function updateLater() {
  try { const saved = JSON.parse(localStorage.getItem(UPDATE_LATER_KEY) || "null"); return saved && saved.until > Date.now() ? saved.key : null; } catch { return null; }
}
function releaseTitle(version) {
  const release = (versionInfo?.releases || []).find(item => item?.version === version);
  return typeof release?.title === "string" ? release.title : "";
}
function renderUpdateNotice() {
  const box = $("update-notice"); if (!box) return;
  const view = versionView();
  let kind = view.state === "update" ? (view.reopen ? "reopen" : "reload") : justUpdated ? "updated" : null;
  if (kind && kind !== "updated" && (reopening || updateLater() === updateKey())) kind = null;
  box.hidden = !kind; box.dataset.kind = kind || "";
  if (!kind) return;
  const installed = versionInfo?.installed?.version, newer = installed && compareVersions(installed, APP_RELEASE) > 0;
  // The new release's title, only when it is a newer number (the same number with changed code has no title of its own).
  const title = kind === "updated" ? releaseTitle(APP_RELEASE) : newer ? releaseTitle(installed) : "";
  if (kind === "updated") {
    $("update-notice-title").textContent = "DOBBY se actualizó a v" + APP_RELEASE;
    $("update-notice-sub").textContent = title || "Mira qué cambió.";
  } else if (kind === "reopen") {
    $("update-notice-title").textContent = "Hay una versión nueva de DOBBY" + (newer ? " · v" + installed : "");
    $("update-notice-sub").textContent = (title ? title + ". " : "Hay cambios guardados que se cargan al reabrir. ") + (busy ? "Cuando termine la respuesta podrás reabrir." :
      "Tarda unos segundos y vuelves aquí con lo que estabas escribiendo.");
  } else {
    $("update-notice-title").textContent = "Esta pantalla tiene cambios nuevos";
    $("update-notice-sub").textContent = busy ? "Cuando termine la respuesta podrás recargarla." : "Recargar tarda un momento y conserva lo que estabas escribiendo.";
  }
  $("update-notice-go").hidden = kind === "updated";
  $("update-notice-go").textContent = kind === "reload" ? "Recargar" : "Reabrir ahora";
  $("update-notice-go").disabled = busy || Boolean(reopening);
  $("update-notice-later").textContent = kind === "updated" ? "Listo" : "Más tarde";
  $("update-notice-changes").hidden = kind === "reload";
  renderNotices();
}
// Avisos (0.1.71, workbench/notices.py): what needs attention, most urgent first. The bell opens them; on opening
// DOBBY they show by themselves when something urgent or important is new today. «Ocultar» hides one until tomorrow,
// or until it changes (its id changes with what matters: another vacancy, a higher level, another week).
var notices = null, noticesTimer = null, noticesMore = false;
// var, not const: the version banner can draw the bell before this part of the file has run.
var NOTICE_LEVELS = {urgente:"Urgente", importante:"Importante", info:"Para saber"};
var NOTICES_SHOWN = 4;  // The rest wait behind «Ver N más», so the panel is never crowded.
var NOTICES_HIDDEN = "dobby.notices-hidden.v1", NOTICES_AUTO = "dobby.notices-auto.v1";
function localDay() { return DobbyRegion.day(); }
let lastRegionalDay = localDay();
async function checkRegionalDay() {
  const day = localDay();
  if (day !== lastRegionalDay && !document.hidden) {
    lastRegionalDay = day;
    if (!$("game").hidden) await refreshGame();
    if (!$("jobs").hidden) await refreshJobs();
    await refreshNotices(false);
  }
}
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) { syncRegion(); checkRegionalDay().catch(() => {}); }
});
if (typeof setInterval === "function") setInterval(() => checkRegionalDay().catch(() => {}), 15000);
function readJson(key, fallback) { try { return JSON.parse(localStorage.getItem(key) || "null") ?? fallback; } catch { return fallback; } }
function writeJson(key, value) { try { localStorage.setItem(key, JSON.stringify(value)); } catch {} }
function hiddenNotices() {
  const today = localDay(), saved = readJson(NOTICES_HIDDEN, {}), kept = {};
  for (const [id, day] of Object.entries(saved || {})) if (day === today) kept[id] = day;
  return kept;
}
function pageNotices() {
  // What only the page knows: a new version waiting (the same as the banner on the desk).
  const box = $("update-notice");
  if (!box || box.hidden || !["reopen", "reload"].includes(box.dataset.kind)) return [];
  return [{id:"version:" + (versionInfo?.installed?.version || APP_RELEASE) + ":" + box.dataset.kind, kind:"version", level:"importante", icon:"⬆️",
    title:$("update-notice-title").textContent, text:$("update-notice-sub").textContent,
    action:{label:$("update-notice-go").textContent || "Reabrir ahora", place:"update"}}];
}
function visibleNotices() {
  const hidden = hiddenNotices(), order = Object.keys(NOTICE_LEVELS);
  return [...pageNotices(), ...(notices?.items || [])].filter(item => !hidden[item.id])
    .sort((a, b) => order.indexOf(a.level) - order.indexOf(b.level));  // Stable: the server's order stays inside each level.
}
function renderNotices() {
  const button = $("notices-open"), count = $("notices-count");
  if (!button || !NOTICE_LEVELS) return;
  const items = visibleNotices(), loud = items.filter(item => item.level !== "info");
  count.hidden = !items.length; count.textContent = loud.length ? String(loud.length) : "";
  count.classList.toggle("quiet", !loud.length); count.classList.toggle("urgent", items.some(item => item.level === "urgente"));
  button.title = items.length ? (loud.length ? countText(loud.length, "aviso importante", "avisos importantes") : countText(items.length, "aviso", "avisos")) : "Avisos · nada pendiente";
  button.setAttribute("aria-label", "Avisos" + (items.length ? ": " + button.title : ", nada pendiente"));
  if ($("notices-panel").hidden) return;
  const list = $("notices-list");
  if (!items.length) {
    list.replaceChildren(el("p", notices ? "Todo en orden: no hay nada que atender ahora." : "Revisando…", "notices-empty"));
    $("notices-sub").textContent = "Lo más urgente primero."; return;
  }
  $("notices-sub").textContent = loud.length ? countText(loud.length, "aviso importante", "avisos importantes") + " · lo más urgente primero" : "Nada urgente: solo para que lo sepas.";
  const shown = noticesMore ? items : items.slice(0, NOTICES_SHOWN);
  const rows = shown.map(item => {
    const row = el("article", undefined, "notice " + item.level);
    const icon = el("span", item.icon || "•", "notice-icon"); icon.setAttribute("aria-hidden", "true");
    const body = el("div", undefined, "notice-body"), head = el("div", undefined, "notice-head");
    head.append(el("strong", item.title), el("span", NOTICE_LEVELS[item.level] || "", "notice-level"));
    const actions = el("div", undefined, "notice-actions"), go = el("button", item.action?.label || "Ver", "primary"), hide = el("button", "Ocultar hoy", "text-button");
    go.type = hide.type = "button";
    go.onclick = guard(() => goNotice(item)); hide.onclick = () => hideNotice(item.id);
    hide.title = "No lo muestra hasta mañana, o antes si cambia.";
    actions.append(go, hide); body.append(head, el("p", item.text, "fine"), actions);
    row.append(icon, body); return row;
  });
  if (items.length > NOTICES_SHOWN) {
    const more = el("button", noticesMore ? "Ver menos" : "Ver " + (items.length - NOTICES_SHOWN) + " más", "text-button notices-more"); more.type = "button";
    more.onclick = () => { noticesMore = !noticesMore; renderNotices(); };
    rows.push(more);
  }
  list.replaceChildren(...rows);
}
function hideNotice(id) {
  const hidden = hiddenNotices(); hidden[id] = localDay(); writeJson(NOTICES_HIDDEN, hidden);
  renderNotices();
}
function openNotices(focus = true) {
  $("notices-panel").hidden = false; $("notices-open").setAttribute("aria-expanded", "true");
  renderNotices();
  if (focus) { $("notices-close").focus({preventScroll:true}); refreshNotices().catch(() => {}); }
}
function closeNotices(restoreFocus = false) {
  if ($("notices-panel").hidden) return;
  $("notices-panel").hidden = true; $("notices-open").setAttribute("aria-expanded", "false"); noticesMore = false;
  if (restoreFocus) $("notices-open").focus({preventScroll:true});
}
async function goNotice(item) {
  closeNotices();
  const place = item.action?.place;
  if (place === "update") { $("update-notice-go").click(); return; }
  if (place === "post-alerts") { updatePostAlerts(true); return; }
  if (place === "imports") { $("imports-reminder-open").click(); return; }
  if (place === "settings") { openSettings("phone"); return; }  // Today the only notice that goes to Ajustes is the phone's.
  if (place === "game") { tab("game"); showGameView("shop"); return; }
  if (["jobs", "jobs-linkedin"].includes(place)) {
    if ($("utility-panel").dataset.tab !== "jobs") tab("jobs");
    showJobsTab(place === "jobs-linkedin" ? "linkedin" : "vacancies");
  }
}
function autoShowNotices() {
  // Once a day, and again only when something urgent or important appears that was not shown yet.
  const today = localDay(), saved = readJson(NOTICES_AUTO, {}), seen = saved?.day === today ? saved.ids || [] : [];
  const fresh = visibleNotices().filter(item => item.level !== "info" && !seen.includes(item.id));
  if (!fresh.length || !$("notices-panel").hidden || document.querySelector("dialog[open]")) return false;
  writeJson(NOTICES_AUTO, {day:today, ids:[...seen, ...fresh.map(item => item.id)]});
  openNotices(false); return true;  // By itself it does not take the cursor away from what you are writing.
}
async function refreshNotices(auto = false) {
  clearTimeout(noticesTimer);
  try { notices = await api("/api/notices"); }
  finally { noticesTimer = setTimeout(() => refreshNotices(true).catch(() => {}), 5 * 60000); }
  renderNotices();
  if (auto) autoShowNotices();
  return notices;
}
$("notices-open").onclick = () => $("notices-panel").hidden ? openNotices() : closeNotices(true);
$("notices-close").onclick = () => closeNotices(true);
$("notices-whatsapp").onclick = () => { closeNotices(); museWanted = true; openSettings("notices"); refreshMobile(); };
$("notices-panel").addEventListener("keydown", event => { if (event.key === "Escape") { event.preventDefault?.(); closeNotices(true); } });
document.addEventListener("pointerdown", event => {
  const panel = $("notices-panel");
  if (!panel.hidden && !panel.contains(event.target) && !$("notices-open").contains(event.target)) closeNotices();
});
function saveResume() {
  // What comes back after «Reabrir ahora» or a reload: the project, the open chat and your unsent draft.
  try {
    localStorage.setItem(RESUME_KEY, JSON.stringify({at:Date.now(), from:APP_RELEASE, project:projectId, conversation:savedChat() ? conversationId : null,
      task:$("task").value, details:$("details").value, references, attachments}));
  } catch {}
}
async function resumeAfterRestart() {
  let saved = null;
  try { saved = JSON.parse(localStorage.getItem(RESUME_KEY) || "null"); localStorage.removeItem(RESUME_KEY); } catch {}
  if (!saved || typeof saved.at !== "number" || Date.now() - saved.at > RESUME_MS) return false;
  if (Number.isInteger(saved.project) && saved.project !== projectId && (state?.projects || []).some(item => item.id === saved.project)) await useProject(saved.project);
  if (typeof saved.conversation === "string" && saved.project === projectId) await loadConversation(saved.conversation).catch(() => false);
  if (!$("task").value && typeof saved.task === "string") $("task").value = saved.task;
  if (!$("details").value && typeof saved.details === "string") $("details").value = saved.details;
  if (!references.length && Array.isArray(saved.references)) { references = saved.references.filter(item => item?.conversation_id).slice(0, 5); renderReferences(); }
  if (!attachments.length && Array.isArray(saved.attachments) && saved.project === projectId) { attachments = saved.attachments.filter(item => item?.id).slice(0, 6); renderAttachments(); }
  invalidate(); resizeTask();
  return true;
}
function noticeNewVersion() {
  // Opened on a newer version than last time (after Reabrir ahora, or DOBBY was updated while closed): say so once.
  if (!/^\d+\.\d+\.\d+$/.test(APP_RELEASE)) return;
  let seen = null;
  try { seen = localStorage.getItem(SEEN_VERSION_KEY); localStorage.setItem(SEEN_VERSION_KEY, APP_RELEASE); } catch { return; }
  if (!seen || compareVersions(APP_RELEASE, seen) <= 0) return;
  justUpdated = {from:seen}; renderUpdateNotice();
  clearTimeout(updateNoticeTimer); updateNoticeTimer = setTimeout(() => { justUpdated = null; renderUpdateNotice(); }, 30000);
}
function reloadForUpdate() { saveResume(); globalThis.location?.reload?.(); }
$("update-notice-go").onclick = guard(async () => {
  if (busy) return toast("Espera a que termine la respuesta.");
  if ($("update-notice").dataset.kind === "reload") return reloadForUpdate();
  await reopenDobby(); renderUpdateNotice();
});
$("update-notice-later").onclick = () => {
  if ($("update-notice").dataset.kind === "updated") { justUpdated = null; clearTimeout(updateNoticeTimer); }
  else { try { localStorage.setItem(UPDATE_LATER_KEY, JSON.stringify({key:updateKey(), until:Date.now() + UPDATE_LATER_MS})); } catch {} toast("Te lo recuerdo más tarde. También está arriba, en el número de versión."); }
  renderUpdateNotice();
};
$("update-notice-changes").onclick = guard(() => openAppVersion());

// Chats recientes en el chat vacío: seguir donde te quedaste.
var recentChats = null, recentChatsAt = 0, recentReady = false;
function timeAgo(value) {
  const then = new Date(value).getTime(), minutes = Math.round((Date.now() - then) / 60000);
  if (!Number.isFinite(minutes)) return "";
  if (minutes < 2) return "ahora";
  if (minutes < 60) return "hace " + minutes + " min";
  if (minutes < 24 * 60) return "hace " + Math.round(minutes / 60) + " h";
  if (minutes < 48 * 60) return "ayer";
  return new Date(value).toLocaleDateString("es-MX", {timeZone:DobbyRegion.zone(), day:"numeric", month:"short"});
}
function fillRecentChats(box) {
  const items = (recentChats || []).filter(item => item.id !== conversationId).slice(0, 3);
  box.hidden = !items.length; box.replaceChildren();
  if (!items.length) return;
  box.append(el("p", "Seguir donde te quedaste", "chat-welcome-recent-label"));
  for (const item of items) {
    const button = el("button", undefined, "chat-welcome-chat"); button.type = "button";
    button.append(el("span", item.title, "chat-welcome-chat-title"),
      el("span", (item.project_kind === "general" ? "Sin proyecto" : item.project_name) + " · " + timeAgo(item.updated_at), "chat-welcome-chat-meta"));
    button.onclick = guard(() => openChatIn(item.id, item.project_id));
    box.append(button);
  }
}
async function refreshRecentChats(force = false) {
  if (!recentReady || (!force && Date.now() - recentChatsAt < 20000)) return;
  recentChatsAt = Date.now();
  const result = await api("/api/chat/conversations?project_id=0");
  recentChats = Array.isArray(result?.items) ? result.items : [];
  const box = messages.length ? null : $("conversation").querySelector(".chat-welcome-recent");
  if (box) fillRecentChats(box);
}
async function openChatIn(id, project) {
  if (busy) return toast("Espera a que termine la acción actual.");
  if (!await useProject(project)) return;
  if (await loadConversation(id)) { invalidate(); tab("desk"); $("task").focus({preventScroll:true}); }
}

// Buscar en Chats: by title and project, across every project (the latest 200 chats).
var chatsSearchList = null, chatsSearchTimer = null;
async function searchChats() {
  const query = plainSearch($("history-search").value).trim(), version = viewVersion;
  if (!query) { chatsSearchList = null; return loadHistory(); }
  if (!chatsSearchList) chatsSearchList = (await api("/api/chat/conversations?project_id=0")).items;
  if (version !== viewVersion || plainSearch($("history-search").value).trim() !== query) return;
  const words = query.split(/\s+/);
  const found = chatsSearchList.filter(item => {
    const text = plainSearch(item.title + " " + (item.project_kind === "general" ? "sin proyecto" : item.project_name));
    return words.every(word => text.includes(word));
  });
  const list = $("history-list"); $("knowledge-view").hidden = true; $("imports").hidden = true;
  list.replaceChildren(el("h3", found.length ? (found.length === 1 ? "1 chat encontrado" : found.length + " chats encontrados") : "Ningún chat coincide", "history-label chats-found"));
  if (!found.length) list.append(el("p", "Busca por palabras del título o por el nombre del proyecto.", "fine"));
  for (const item of found.slice(0, 60)) list.append(conversationRow(item, item.project_id, true));
}
$("history-search").addEventListener("input", () => {
  clearTimeout(chatsSearchTimer);
  if (!$("history-search").value.trim()) chatsSearchList = null;
  chatsSearchTimer = setTimeout(() => searchChats().catch(error => toast(error.message)), 150);
});
$("history-search").addEventListener("keydown", event => {
  if (event.key === "Escape" && $("history-search").value) { event.stopPropagation(); $("history-search").value = ""; chatsSearchList = null; loadHistory().catch(() => {}); }
});

document.querySelectorAll("[data-tab]").forEach(button => button.onclick = () => tab(button.dataset.tab, button));
document.querySelectorAll("[data-close]").forEach(button => button.onclick = () => $(button.dataset.close).close());
function dismissOnBackdrop(dialog, dismiss = () => dialog.close()) {
  let backdropStart = null;
  const outside = event => {
    const bounds = dialog.getBoundingClientRect();
    return event.clientX < bounds.left || event.clientX >= bounds.right || event.clientY < bounds.top || event.clientY >= bounds.bottom;
  };
  dialog.addEventListener("pointerdown", event => {
    backdropStart = event.target === dialog && event.button === 0 && event.isPrimary !== false && outside(event)
      ? {x:event.clientX,y:event.clientY} : null;
  });
  dialog.addEventListener("click", event => {
    const start = backdropStart; backdropStart = null;
    if (start && event.target === dialog && outside(event) && Math.hypot(event.clientX - start.x,event.clientY - start.y) <= 6) dismiss();
  });
  dialog.addEventListener("pointercancel", () => { backdropStart = null; });
  dialog.addEventListener("close", () => { backdropStart = null; });
}
for (const id of ["message-info","configuration-dialog","version-dialog"]) if ($(id)) dismissOnBackdrop($(id));
dismissOnBackdrop($("destination-picker"),closeDestinationPicker);
if ($("cleanup-dialog")) {
  dismissOnBackdrop($("cleanup-dialog"), () => finishCleanupDecision());
  $("cleanup-dialog").addEventListener("cancel", event => { event.preventDefault(); finishCleanupDecision(); });
  $("cleanup-dialog").addEventListener("close", () => { if (!$("cleanup-dialog").open) finishCleanupDecision(); });
  $("cleanup-cancel").onclick = () => finishCleanupDecision();
  $("cleanup-use-original").onclick = () => finishCleanupDecision("original");
  $("cleanup-use-proposed").onclick = () => finishCleanupDecision("clean");
}
if ($("memory-intent-dialog")) {
  dismissOnBackdrop($("memory-intent-dialog"), () => finishMemoryDecision());
  $("memory-intent-dialog").addEventListener("cancel", event => { event.preventDefault(); finishMemoryDecision(); });
  $("memory-intent-dialog").addEventListener("close", () => { if (!$("memory-intent-dialog").open) finishMemoryDecision(); });
  $("memory-intent-cancel").onclick = () => finishMemoryDecision();
  $("memory-intent-save").onclick = saveReviewedMemory;
}
$("close-panel").onclick = () => tab("desk");
document.addEventListener("keydown", event => {
  helpPointer = false;
  if (event.key === "Escape" && panelDrag) { event.preventDefault(); finishPanelResize(); return; }
  if (event.key === "Escape" && helpAnchor) { event.preventDefault(); hideContextualHelp(); return; }
  if (event.key === "Escape" && !soloApp && !document.querySelector("dialog[open]") && !$("utility-panel").hidden) tab("desk");
});
document.addEventListener("pointerdown", event => {
  // An app alone (0.1.72) is the whole window: nothing outside it closes it. Avisos float over the panel.
  if (soloApp || $("utility-panel").hidden || document.querySelector("dialog[open]")) return;
  if (event.target?.closest?.(".utility-panel, .utility-rail, dialog, #contextual-help, #notices-panel")) return;
  tab("desk", null, false);
});
globalThis.addEventListener?.("resize", () => { finishPanelResize(); applyPanelLayout(); resizeTask(); });
$("go-memory").onclick = () => tab("memory");
$("project").onchange = guard(chooseProject);
for (const id of ["task","details","mode","provider","model","effort","message-cleanup","persona","study-mode"]) if ($(id)) $(id).addEventListener("input", invalidate);
if ($("study-mode")) $("study-mode").addEventListener("change", () => {
  // «＋ Tus modos…» opens Ajustes → Modos and leaves the mode as it was.
  if ($("study-mode").value === "__modes__") { $("study-mode").value = lastStudy; openSettings("modes"); return; }
  lastStudy = $("study-mode").value; $("study-mode").classList.toggle("active", Boolean(lastStudy));
  if (customModeId() && groupOf(customModeId())) rememberGroupChoice(groupOf(customModeId()).id, customModeId());
  renderModeDots(); invalidate(); updateSendState();
});
if ($("persona")) $("persona").addEventListener("change", () => {
  lastPersona = $("persona").value;
  const retry=elfMode() && pendingChat?.elf ? pendingChat : null;if(elfMode())requestElfActivation();else resetElfMode();invalidate();if(retry)pendingChat=retry;updateSendState();refreshSelfCard();
});
$("elf-activation-confirm").onclick=guard(confirmElfActivation);
$("elf-activation-cancel").onclick=()=>{if(!elfActivating){resetElfMode();invalidate();updateSendState();refreshSelfCard();}};
$("elf-activation").addEventListener("cancel",event=>{event.preventDefault();if(!elfActivating)$("elf-activation-cancel").click();});
dismissOnBackdrop($("elf-activation"),()=>{if(!elfActivating)$("elf-activation-cancel").click();});
if ($("self-card")) $("self-card").addEventListener("toggle", refreshSelfCard);
let localWarmAt = -Infinity;
function warmLocalModel() {
  // Loads the local model while you write; it frees itself 3 minutes after the last use.
  const automatic = ["mode","provider","model","effort"].some(id => $(id)?.value === "Automático");
  if (!automatic || $("task").value.trim().length < 3 || Date.now() - localWarmAt < 60000) return;
  localWarmAt = Date.now();
  // Sent apart from api(): it is a background hint and never blocks or reports an error.
  fetch("/api/local/warm", {method:"POST", headers:{"Content-Type":"application/json","X-Workbench-Token":token}, body:"{}"}).catch(() => {});
}
$("task").addEventListener("input", warmLocalModel);
$("provider").addEventListener("change", guard(async () => {
  if (busy) return;
  if (!configLoading) providerSelections[chatConfig.provider || "ChatGPT"] = {model:$("model").value || "Automático", effort:$("effort").value || "Automático"};
  invalidate();
  if (!supportsChat()) {
    ++chatConfigRevision; configLoading = false;
    $("model").value = "Automático"; $("effort").value = "Automático"; updateSendState();
    status("Ese destino todavía no está conectado. Elige ChatGPT, Claude, Gemini o Auto.", "error"); return;
  }
  if (!configLoading && (chatConfig.provider || "ChatGPT") === selectedConnection() && chatConfig.available) {
    updateSendState(); status(); return;
  }
  await refreshChatConfig();
}));
$("model").addEventListener("change", () => {
  updateEfforts(); invalidate();
  const model = chatConfig.models?.find(item => item.id === $("model").value);
  if (model?.needs_credits) showCreditsNotice(model); else chosenModel = $("model").value;
});
for(const id of [...Object.values(searchPreferenceFields),"search-onsite","search-hybrid","search-remote","search-exclude-senior"]) $(id).addEventListener("input",()=>{
  searchPreferencesDirty=true;$("search-preferences-status").textContent="Cambios sin guardar.";renderSearchPreferences();
});
$("search-country").addEventListener("change",()=>{
  if(jobs?.search_preferences && searchCountryIsUK(jobs.search_preferences.preferences.country) && !searchCountryIsUK($("search-country").value)) {
    if($("search-city").value===jobs.search_preferences.preferences.city) $("search-city").value="";
    if($("search-leave-by").value===jobs.search_preferences.preferences.leave_by) $("search-leave-by").value="";
    if($("search-sites").value===jobs.search_preferences.preferences.sites.join("\n")) $("search-sites").value="LinkedIn Jobs\nIndeed\nPortales oficiales de empresas";
    searchPreferencesDirty=true;$("search-preferences-status").textContent="Revisa ciudad, horas, disponibilidad y fuentes del nuevo país antes de guardar.";renderSearchPreferences();
  }
});
$("search-preferences-save").onclick=guard(saveSearchPreferences);
$("search-preferences-reload").onclick=guard(async()=>{if(searchPreferencesSaving || jobs?.running)return;searchPreferencesSaving=true;renderSearchPreferences();try{await refreshJobs();searchPreferencesDirty=false;fillSearchPreferences();$("search-preferences-status").textContent="Criterios guardados cargados; no se lanzó una búsqueda.";}finally{searchPreferencesSaving=false;renderSearchPreferences();}});
$("jobs-project").addEventListener("change", () => { editorialDirty=false; renderEditorialContext(true); });
for(const id of ["post-event-date","post-previous-project","post-learning"]) $(id).addEventListener("input",()=>editorialDirty=true);
$("post-context-save").onclick=guard(async()=>{
  await api("/api/jobs/project/context",{project_id:$("jobs-project").value,event_date:$("post-event-date").value,previous_id:$("post-previous-project").value,learning:$("post-learning").value});
  editorialDirty=false;await refreshJobs();$("post-context-status").textContent="Guardado. Se usará al generar un post nuevo, sin gastar otra consulta.";
});
$("post-project-add").onclick=guard(async()=>{
  const value=await askJobs("Añadir proyecto para LinkedIn","Primera línea: título. Después describe solo lo que hiciste, el trabajo de equipo y los resultados comprobables. No se consulta a una IA.","","Guardar proyecto");
  if(value===null) return;
  const [title,...lines]=value.trim().split(/\r?\n/);
  const result=await api("/api/jobs/project/add",{title,summary:lines.join("\n").trim()});
  editorialDirty=false;await refreshJobs();$("jobs-project").value=result.id;renderEditorialContext(true);toast("Proyecto guardado. Puedes añadir su fecha y aprendizaje relacionado.");
});
for(const id of ["monthly-enabled","monthly-notes"]) $(id).addEventListener("input",()=>monthlyDirty=true);
$("monthly-save").onclick=guard(async()=>{
  await api("/api/jobs/monthly/settings",{enabled:$("monthly-enabled").checked,notes:$("monthly-notes").value});
  monthlyDirty=false;await refreshJobs();toast("Preferencias y avances guardados. No se ha consultado a las IA.");
});
$("monthly-run").onclick=guard(async()=>{await api("/api/jobs/monthly/review",{});await refreshJobs();});
$("post-schedule-queue").onclick = () => openPostSchedule();
$("post-schedule-preview").onclick = guard(previewPostSchedule);
$("post-schedule-edit").onclick = invalidateScheduleReview;
$("post-schedule-confirm").onclick = guard(confirmPostSchedule);
$("post-schedule-close").onclick = closePostSchedule;
for (const id of ["post-schedule-start","post-schedule-interval","post-schedule-unit"]) $(id).addEventListener("input", invalidateScheduleReview);
$("post-schedule-dialog").addEventListener("cancel", event => { event.preventDefault(); closePostSchedule(); });
dismissOnBackdrop($("post-schedule-dialog"), closePostSchedule);
$("search-ai-propose").onclick=guard(proposeSearchPreferences);
$("search-ai-review-save").onclick=guard(saveSearchProposal);
$("search-ai-review-cancel").onclick=()=>$("search-ai-review").close();
dismissOnBackdrop($("search-ai-review"),()=>{if(!searchPreferencesSaving)$("search-ai-review").close();});
$("search-ai-review").addEventListener("cancel",event=>{if(searchPreferencesSaving)event.preventDefault();});
for(const id of ["search-ai-message","search-ai-provider"]) $(id).addEventListener("input",()=>{searchAiRequest=null;renderSearchPreferences();});
document.querySelectorAll("button[data-jobs-tab]").forEach(button => {
  button.onclick = () => { hideContextualHelp(); showJobsTab(button.dataset.jobsTab); };
  button.addEventListener("keydown", event => {
    const names = ["vacancies","linkedin","projects"], step = {ArrowRight:1, ArrowLeft:-1}[event.key];
    if (!step) return;
    event.preventDefault?.(); showJobsTab(names[(names.indexOf(jobsTab) + step + names.length) % names.length]);
    $("jobs-tab-btn-" + jobsTab).focus();
  });
});
$("jobs-game-strip").onclick = () => { hideContextualHelp(); tab("game"); };
$("game-cash-pounds").addEventListener("input", updateGameCash);
$("game-apply-form").onsubmit = guard(async event => {
  event.preventDefault?.();
  const data = {title:$("game-apply-title").value, employer:$("game-apply-employer").value, url:$("game-apply-url").value, note:$("game-apply-note").value};
  if (!data.title.trim() || !data.employer.trim() || !data.note.trim()) { toast("Escribe el puesto, la empresa y cómo la enviaste."); return; }
  $("game-apply-save").disabled = true;
  try {
    const result = await api("/api/jobs/application", data);
    for (const id of ["game-apply-title","game-apply-employer","game-apply-url","game-apply-note"]) $(id).value = "";
    await refreshJobs(); celebrateGame(result.game);
  } finally { $("game-apply-save").disabled = false; }
});
$("game-reward-form").onsubmit = guard(async event => {
  event.preventDefault?.();
  setGame(await api("/api/game/reward", {name:$("game-reward-name").value, price:rewardPrice($("game-reward-price").value, currentGame.rules)}));
  $("game-reward-name").value = $("game-reward-price").value = "";
});
$("game-task-form").onsubmit = guard(async event => {
  event.preventDefault?.();
  const every = $("game-task-every").value, editing = gameTaskEditing;
  const data = {name:$("game-task-name").value, coins:Number($("game-task-coins").value), every, times:Number($("game-task-times").value || 1),
    section:$("game-task-section").value, extra:Boolean($("game-task-extra").checked)};
  if (every === "dias") data.days = taskFormDays();
  if (editing) data.id = editing;
  const updated = await api("/api/game/task", data);
  gameTaskSection = data.section; resetTaskForm(); setGame(updated);
  toast(editing ? "Tarea guardada." : "Tarea añadida: márcala cuando la hagas.");
});
$("game-task-form").addEventListener("input", updateTaskForm);
$("game-task-form").addEventListener("change", updateTaskForm);
$("game-task-cancel").onclick = () => resetTaskForm();
$("game-section-form").onsubmit = guard(async event => {
  event.preventDefault?.();
  setGame(await api("/api/game/section", {name:$("game-section-name").value, icon:$("game-section-icon").value}));
  $("game-section-name").value = $("game-section-icon").value = ""; toast("Sección creada: elígela al añadir una tarea.");
});
$("game-cash-form").onsubmit = guard(async event => {
  event.preventDefault?.();
  const pounds = DobbyRegion.pounds($("game-cash-pounds").value);
  if (!pounds) return;
  await gameRedeem({pounds}, "Te ganaste " + DobbyRegion.money(pounds) + " para gastar en lo que quieras.");
  $("game-cash-pounds").value = ""; updateGameCash();
});
$("game-rules-form").onsubmit = guard(async event => {
  event.preventDefault?.();
  const data = Object.fromEntries(gameRuleInputs.map(input => [input.dataset.rule, Number(input.value)]));
  const updated = await api("/api/game/rules", data); gameRulesDirty = false; setGame(updated); toast("Reglas guardadas: valen desde esta semana.");
});
$("jobs-open-keys").onclick = () => { openSettings("jobs"); $("jobs-keys-box").open = true; $("jobs-keys-box").scrollIntoView({block:"start"}); };
document.querySelectorAll("[data-settings-tab]").forEach(button => {
  button.onclick = () => { hideContextualHelp(); settingsQuery = ""; $("settings-search").value = ""; showSettingsTab(button.dataset.settingsTab); if (settingsTab === "connections") loadConnections(); };
  button.addEventListener("keydown", event => {
    const names = Object.keys(SETTINGS_TABS), step = {ArrowRight:1, ArrowLeft:-1}[event.key];
    if (!step) return;
    event.preventDefault?.(); settingsQuery = ""; $("settings-search").value = "";
    showSettingsTab(names[(names.indexOf(settingsTab) + step + names.length) % names.length]);
    if (settingsTab === "connections") loadConnections();
    $("settings-tab-btn-" + settingsTab).focus();
  });
});
$("settings-search").addEventListener("input", () => { settingsQuery = $("settings-search").value; applySettingsSearch(); });
$("settings-search").addEventListener("keydown", event => {
  if (event.key !== "Escape" || !$("settings-search").value) return;
  event.preventDefault?.(); event.stopPropagation?.(); settingsQuery = ""; $("settings-search").value = ""; applySettingsSearch();
});
$("jobs-insight-all").onclick = guard(() => askJobInsight(($("jobs-insight-all").dataset.ids || "").split(" ").filter(Boolean)));
$("jobs-start-message").addEventListener("input", renderJobsBoard);
$("jobs-start-go").onclick = guard(startJobsSearchSetup);
$("jobs-start-profile").onclick = () => { jobsTab = "projects"; showJobsTab("projects"); $("jobs-profile")?.scrollIntoView?.({behavior:"smooth"}); };
$("jobs-run").onclick = guard(async () => { const result = await api("/api/jobs/run", {}); if (result.started === false && result.message) toast(result.message); await refreshJobs(); });
for (const id of ["jobs-rate-text","jobs-rate-url"]) $(id).addEventListener("input", rateReady);
$("jobs-rate-go").onclick = guard(rateJob);
$("cv-file").addEventListener("change", renderCvList); $("cv-focus").addEventListener("input", renderCvList);
$("cv-add").onclick = guard(addCv);
document.querySelectorAll(".jobs-filter").forEach(button => button.onclick = guard(async () => { jobsFilter = button.dataset.filter; await refreshJobs(); }));
$("jobs-save-keys").onclick = guard(async () => {
  const data = {};
  ["adzuna_app_id","adzuna_app_key","reed_key","linkedin_client_id","linkedin_client_secret"].forEach(key => { const value = $("key-" + key).value.trim(); if (value) data[key] = value; });
  if (!Object.keys(data).length) { toast("Escribe al menos una clave."); return; }
  jobs = await api("/api/jobs/keys", data);
  ++jobsRefreshRevision;
  ["adzuna_app_id","adzuna_app_key","reed_key","linkedin_client_id","linkedin_client_secret"].forEach(key => $("key-" + key).value = "");
  renderJobs(); toast("Claves guardadas en esta computadora.");
});
$("draft-linkedin-profile").onclick = guard(() => makeDraft("linkedin_profile", {}, $("draft-linkedin-profile")));
$("draft-linkedin-projects").onclick = guard(() => makeDraft("linkedin_projects", {}, $("draft-linkedin-projects")));
$("draft-linkedin-post").onclick = guard(() => makeDraft("linkedin_post", {project_id:$("jobs-project").value}, $("draft-linkedin-post")));
$("jobs-project-done").onclick = guard(() => archiveJobProject($("jobs-project").value, true));
$("linkedin-profile-edit").onclick = guard(async () => {
  const url = await askJobs("Tu perfil de LinkedIn", "Pega el enlace público de tu perfil. Así el botón abrirá exactamente tu cuenta. Déjalo vacío para quitarlo.", jobs?.linkedin?.profile_url || "", "Guardar enlace", "https://www.linkedin.com/in/tu-nombre/");
  if (url === null) return;
  await api("/api/linkedin/profile", {url}); await refreshJobs(); toast("Enlace del perfil guardado.");
});
$("linkedin-connect").onclick = () => { window.open("/api/linkedin/connect", "_blank", "noopener"); toast("Autoriza en LinkedIn y vuelve aquí; luego abre Empleo de nuevo."); };
$("linkedin-disconnect").onclick = guard(async () => { await api("/api/linkedin/disconnect", {}); await refreshJobs(); });
$("jobs-dialog-cancel").onclick = () => finishJobsDecision(false);
$("jobs-dialog-confirm").onclick = () => finishJobsDecision(true);
$("jobs-dialog").addEventListener("cancel", event => { event.preventDefault(); finishJobsDecision(false); });
$("jobs-dialog").addEventListener("close", () => { if (!$("jobs-dialog").open) finishJobsDecision(false); });
$("retry-cancel").onclick = () => finishRetryDecision(false);
$("retry-confirm").onclick = () => finishRetryDecision(true);
$("retry-dialog").addEventListener("cancel", event => { event.preventDefault(); finishRetryDecision(false); });
$("retry-dialog").addEventListener("close", () => { if (!$("retry-dialog").open) finishRetryDecision(false); });
$("credits-keep").onclick = () => closeCreditsNotice(true);
$("credits-cancel").onclick = () => closeCreditsNotice(false);
$("credits-buy").addEventListener("click", () => closeCreditsNotice(false));
$("credits-dialog").addEventListener("cancel", event => { event.preventDefault(); closeCreditsNotice(false); });
dismissOnBackdrop($("credits-dialog"), () => closeCreditsNotice(false));
$("task").addEventListener("keydown", event => {
  if (event.key === "Enter" && !event.shiftKey && !event.altKey && !event.isComposing) {
    event.preventDefault(); if (!event.repeat && !$("send").disabled) $("send").click();
  }
});
$("send").onclick = guard(sendMessage);
if ($("configuration-button")) $("configuration-button").onclick = openConfiguration;
$("destination-model").onclick=()=>{if(busy)return;showDestinationProviders();$("destination-picker").showModal();};
$("destination-back").onclick=showDestinationProviders;
$("destination-cancel").onclick=closeDestinationPicker;
$("destination-picker").addEventListener("cancel",()=>{++destinationPickerRevision;destinationPickerTarget=null;});
if ($("configuration-done")) $("configuration-done").onclick = () => $("configuration-dialog").close();
if ($("attach-files")) $("attach-files").onclick = () => $("file-input").click();
if ($("file-input")) $("file-input").onchange = guard(async () => {
  const files = [...$("file-input").files]; $("file-input").value = ""; await uploadFiles(files);
});
$("task").addEventListener("paste", event => {
  const files = [...(event.clipboardData?.files || [])];
  if (!files.length) return;
  if (!event.clipboardData?.getData?.("text/plain")) event.preventDefault();
  uploadFiles(files).catch(error => toast(error.message));
});
document.addEventListener("dragover", event => { if (event.dataTransfer?.types?.includes("Files")) event.preventDefault(); });
document.addEventListener("drop", event => {
  const files = [...(event.dataTransfer?.files || [])];
  if (!files.length) return;
  event.preventDefault(); uploadFiles(files).catch(error => toast(error.message));
});
if ($("context-toggle")) {
  $("context-toggle").onclick = () => {
    const options = $("context-options"); options.open = !options.open;
    $("context-toggle").setAttribute("aria-expanded", String(options.open));
    if (options.open) scrollChatToBottom();
  };
  $("context-options").addEventListener("toggle", () => $("context-toggle").setAttribute("aria-expanded", String($("context-options").open)));
}
$("quota-cancel").onclick = () => finishQuotaDecision(false);
$("quota-confirm").onclick = () => finishQuotaDecision(true);
$("quota-dialog").addEventListener("cancel", event => { event.preventDefault(); finishQuotaDecision(false); });
$("quota-dialog").addEventListener("close", () => { if (!$("quota-dialog").open) finishQuotaDecision(false); });
applyLanguage();
$("refresh-chat").onclick = guard(async () => { await Promise.all([refreshChatConfig(), refreshUsage(true)]); });
$("new-chat").onclick = () => {
  if (busy) return;
  ++conversationVersion; loadingConversation = false;
  conversationId = crypto.randomUUID(); messages = []; selected = new Set();
  resetElfMode();
  attachments = []; ++attachmentVersion; renderAttachments();
  $("task").value = ""; $("details").value = "";
  renderConversation(); renderNotes(); invalidate();
  status(chatReady() ? "" : connectionConfig(selectedConnection())?.message || "Comprueba la conexión elegida.");
  tab("desk"); $("task").focus(); rememberPlace(); renderWindowBar();
};
// In a project's page, + starts the chat in that project (0.1.70).
$("panel-new-chat").onclick=()=>{ const page=$("utility-panel").dataset.tab==="history" ? viewedProject() : null; if(page) newChatIn(page.id).catch(error=>toast(error.message)); else $("new-chat").click(); };
$("memory-mode").onchange=()=>{
  try { localStorage.setItem("dobby.memory-mode.v1",$("memory-mode").value); } catch {}
  invalidate();renderNotes();
};
try { const saved=localStorage.getItem("dobby.memory-mode.v1");if(["auto","manual","off"].includes(saved))$("memory-mode").value=saved; } catch {}
$("add-note").onclick = () => openNote();
if ($("budget")) $("budget").oninput = () => { showBudget(); renderConfiguration(); };
$("memory-view-list").onclick = () => setMemoryView("list");
$("memory-view-tree").onclick = () => setMemoryView("tree");
$("memory-tree-search").oninput = () => { tree.query = $("memory-tree-search").value; renderMemoryTree(); if (tree.query.trim()) fitTree(); };
$("memory-tree").addEventListener("pointerdown", event => startTreeGesture(event));
$("memory-tree").addEventListener("pointermove", moveTreeGesture);
$("memory-tree").addEventListener("pointerup", endTreeGesture);
$("memory-tree").addEventListener("pointercancel", () => { tree.gesture = null; $("memory-tree").classList.remove("tree-dragging"); });
$("memory-tree").addEventListener("wheel", event => { event.preventDefault(); zoomTree(Math.exp(-event.deltaY * 0.0015), treePoint(event)); }, {passive: false});
$("memory-tree-zoom-in").onclick = () => zoomTree(1.25);
$("memory-tree-zoom-out").onclick = () => zoomTree(0.8);
$("memory-tree-fit").onclick = () => fitTree();
$("memory-tree-open-all").onclick = () => {
  const all = memoryTreeModel(), everything = all.children.flatMap(branch => [branch.key, ...branch.children.map(group => group.key)]);
  const allOpen = everything.every(key => tree.open.has(key));
  tree.open = allOpen ? new Set() : new Set(everything);
  $("memory-tree-open-all").textContent = allOpen ? "Abrir todo" : "Cerrar todo";
  renderMemoryTree(); fitTree();
};
$("memory-tree-reset").onclick = () => { tree.moves = {}; saveTreeMoves(); renderMemoryTree(); fitTree(); };
$("memory-tree-dialog").addEventListener("close", () => setMemoryView("list"));
dismissOnBackdrop($("memory-tree-dialog"));
$("note-category").onchange=()=>updateSubgroupChoices("note");
$("memory-intent-category").onchange=()=>updateSubgroupChoices("memory-intent");
$("memory-review-now").onclick=guard(()=>refreshMemoryReview(true));
$("memory-review-frequency").onchange=guard(async()=>{
  await api("/api/memory/review/settings",{project_id:projectId,frequency:$("memory-review-frequency").value});
  await refreshMemoryReview(false);toast("Frecuencia de revisión guardada.");
});
$("new-project").onclick = () => openProjectDialog();
$("note-form").onsubmit = guard(async event => {
  event.preventDefault();
  await api("/api/notes", {id:editing?.id ?? null, project_id:$("note-global").checked ? null : projectId,
    title:$("note-title").value, body:$("note-body").value, approved:$("note-approved").checked,always_use:$("note-always").checked,category:$("note-category").value,subgroup:$("note-subgroup").value,project_relevance:readProjectRelevance("note")});
  $("note-dialog").close(); await refreshNotes(); toast("Memoria guardada.");
});
$("project-form").onsubmit = guard(async event => {
  event.preventDefault();
  // 0.1.68: «Mover este chat al proyecto nuevo» takes the open chat along, with your draft.
  const bring = !$("new-project-move-row").hidden && $("new-project-move").checked && savedChat() ? conversationId : null;
  if (bring && busy) return toast("Espera a que termine la respuesta para mover el chat.");
  const parent = $("new-parent").value ? Number($("new-parent").value) : null;
  const result = await api("/api/projects", {name:$("new-name").value, goal:$("new-goal").value, ...(parent ? {parent_id:parent} : {})});
  state = await api("/api/state");
  $("project-dialog").close(); $("project-form").reset();
  if (bring) {
    const moved = await api("/api/chat/move", {conversation_id:bring, project_id:result.id, draft_attachment_ids:attachments.map(item => item.id)});
    await followMovedChat(bring, result.id, moved);
    toast("Proyecto creado y este chat ya está en él.");
    return;
  }
  populateProjects(result.id); $("project").value = String(result.id);
  await loadProject(false); toast("Proyecto creado.");
});
$("suggest").onclick = guard(async () => {
  const result = await api("/api/suggest", {project_id:projectId, task:$("task").value});
  const suggestions = result.items.map(m => notes.find(n => n.id === m.id).title);
  $("suggestion-info").textContent = suggestions.length ? "Coincidencias: " + suggestions.join(", ") + ". Márcalas si te sirven." : "Sin coincidencias de palabras en tus notas aprobadas.";
});
$("prepare").onclick = guard(async () => {
  const button = $("prepare"); button.disabled = true;
  try {
    const original = currentSpec();
    const previewConversation=conversationId;
    const request = {...original,conversation_id:previewConversation || null};
    const result = await api("/api/prepare", request);
    // Discard stale previews if the input or selected project changed meanwhile.
    if (previewConversation !== conversationId || JSON.stringify(original) !== JSON.stringify(currentSpec())) return;
    spec = {...request, id:crypto.randomUUID()}; prepared = result;
    $("prepared").hidden = false; $("prompt-empty").hidden = true;
    $("desk").classList.add("has-prepared");
    $("prompt-count").textContent = result.note_ids.length + " NOTAS USADAS";
    $("resolved-mode").textContent = result.mode + (result.auto_mode ? " · Auto" : " · Manual");
    $("resolved-provider").textContent = result.provider + (result.auto_provider ? " · Auto" : " · Manual");
    $("prompt").value = result.prompt; $("recommendation").textContent = result.recommendation; $("reason").textContent = result.reason;
    $("missing").replaceChildren(...result.missing.map(m => el("li", m)));
    $("estimate").textContent = result.characters + " caracteres · ~" + result.estimated_tokens + " tokens estimados.";
    $("save").textContent = "Guardar contexto"; $("save").disabled = false;
  } finally { button.disabled = busy || !$("task").value.trim(); }
});
$("copy").onclick = guard(async () => { if (prepared) await copyText(prepared.prompt); });
$("save").onclick = guard(async () => {
  if (!spec) return;
  const saving = {...spec}; await api("/api/save", saving);
  if (spec?.id === saving.id) { $("save").textContent = "Preparación guardada ✓"; $("save").disabled = true; }
  toast("Preparación guardada en Chats."); await loadHistory();
});
$("download").onclick = () => {
  if (!prepared) return;
  const url = URL.createObjectURL(new Blob([prepared.prompt], {type:"text/markdown;charset=utf-8"}));
  const link = el("a"); link.href = url; link.download = "contexto-dobby.md"; link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
};
guard(async () => {
  $("prepare").disabled = true;
  state = await api("/api/state");
  await syncRegion();
  populateProjects(generalProject()?.id ?? state.projects[0]?.id); populate("mode", state.modes); populate("provider", state.providers); renderPersonaOptions();
  $("mode").value = "Automático"; $("provider").value = "Automático";
  await refreshSetup().catch(() => null);  // 0.1.100: names and how each AI connects.
  if (setupInfo && !setupInfo.identity?.setup_done) openSetup();
  renderConnections(); renderSettings(); await Promise.all([loadProject(false), refreshChatConfig(), refreshUsage()]);
  refreshImports().catch(() => {});  // Only to show «Exportar chats» arriba cuando toca.
  // 0.1.69: after «Reabrir ahora» you are back in the same chat with your draft; a new version says what changed.
  await resumeAfterRestart().catch(() => false);
  noticeNewVersion();
  refreshNotices(true).catch(() => {});  // 0.1.71: what needs attention, shown by itself when it is urgent.
  startSolo();  // 0.1.72: /?app=empleo and the like show only that app.
  recentReady = true; if (!messages.length) { refreshRecentChats(true).catch(() => {}); refreshAppLines(true).catch(() => {}); }
  takePendingOpen();
  refreshDobbyHome(true);  // Where Dobby lives: here, in the corner (it opens it if needed) or hidden.
  syncAppearance();  // The style of each section, also when it was changed from the phone.
})();

