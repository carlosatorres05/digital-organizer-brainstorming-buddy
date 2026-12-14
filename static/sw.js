// DOBBY instalado como app (Chrome o Edge). Este trabajador no guarda nada en caché: todo sigue
// llegando del servidor local. Solo cambia una cosa: si la ventana se abre con DOBBY apagado (por
// ejemplo, desde un acceso directo que creó el navegador), muestra cómo abrirlo en vez de un error.
"use strict";
const OFF = `<!doctype html><html lang="es"><meta charset="utf-8"><title>DOBBY</title>
<style>html{background:#141516;color:#eceeed;font:15px/1.5 system-ui,sans-serif}body{display:grid;place-items:center;min-height:90vh;margin:0}
main{max-width:430px;padding:24px}h1{font-size:20px;margin:0 0 8px}p{color:#a6ada8;margin:6px 0}</style>
<main><h1>DOBBY está apagado</h1><p>Ábrelo con el icono <strong>DOBBY</strong> de tu escritorio: arranca DOBBY y abre esta ventana.</p>
<p>Si ya lo abriste, espera unos segundos y vuelve a cargar con Ctrl+R.</p></main></html>`;
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", event => event.waitUntil(self.clients.claim()));
self.addEventListener("fetch", event => {
  if (event.request.mode !== "navigate") return;
  event.respondWith(fetch(event.request).catch(() => new Response(OFF, {headers: {"Content-Type": "text/html; charset=utf-8"}})));
});
