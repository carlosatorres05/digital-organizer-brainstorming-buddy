/**
 * DOBBY en el celular · Google Apps Script (desde DOBBY 0.1.63; versión 2 desde 0.1.64, con Gemini gratis;
 * versión 3 desde 0.1.73: tu propia app en GitHub habla con esto usando una llave).
 *
 * Versión 3 (la guía completa está en docs/celular.md; también en DOBBY → Ajustes → Celular):
 *   1. En script.google.com, en tu proyecto de DOBBY: borra lo que hay, pega este archivo completo y guarda.
 *   2. Implementar → Nueva implementación → Tipo: Aplicación web.
 *      Ejecutar como: Yo. Quién tiene acceso: Cualquier persona. Implementar.
 *      (Tu implementación de antes se queda igual: tu icono viejo sigue funcionando mientras pruebas la app nueva.)
 *   3. Arriba elige la función crearLlave y pulsa ▶ Ejecutar. Te llega un correo con el enlace para conectar tu app.
 *      Ábrelo en tu celular. La llave queda solo en tu cuenta de Google y en tu celular.
 *
 * Por qué «Cualquier persona»: tu app vive en GitHub (fuera de Google) y no puede entrar con tu sesión de Google.
 * Por eso cada pedido trae la llave: sin la llave correcta esto no da ni guarda nada. Si alguna vez crees que alguien
 * la vio, vuelve a ejecutar crearLlave: la llave vieja deja de servir y te llega un enlace nuevo.
 * Esta implementación nueva no le muestra la app a nadie más: solo tú (con tu sesión de Google) ves la página de antes;
 * a cualquier otro le contesta solo qué es esto, sin tus datos.
 *
 * Corre en Google con tu cuenta, así funciona aunque la PC esté apagada. Lee y escribe solo la carpeta DOBBY-celular.
 *
 * Gemini gratis (versión 2): la app del celular guarda aquí tu clave de la API de Gemini (aistudio.google.com, sin tarjeta)
 * con geminiGuardarClave. Queda en las propiedades de este proyecto, en tu cuenta de Google: nunca en tu Drive ni en la PC.
 * Al autorizar, Google pide también «conectarse a un servicio externo»: es la llamada a Gemini.
 */
var CARPETA = 'DOBBY-celular';
var VERSION_CODIGO = 4;  // La app del celular avisa si este código es más viejo que el que espera.
var CLAVE = 'GEMINI_CLAVE';
var LLAVE = 'DOBBY_LLAVE';
var APP_WEB = '__APP_WEB__';  // La dirección de tu app en GitHub. La pone tu PC al copiar este código.

function version() {
  return VERSION_CODIGO;
}

// La página de siempre (la app en tu Drive), solo para ti. A cualquier otro solo le dice qué es esto, nunca tus datos:
// con «Cualquier persona», la página daría tus datos a quien la abriera, así que se la muestra únicamente a tu cuenta.
function doGet() {
  if (eresTu_()) return paginaDeDrive_();
  var donde = /^https:\/\//.test(APP_WEB) ? ' Abre tu app: ' + APP_WEB : ' Abre tu app de DOBBY.';
  return ContentService.createTextOutput('DOBBY · datos de tu celular (código ' + VERSION_CODIGO + ').' + donde);
}

function eresTu_() {
  var tu = '', quien = '';
  try { tu = Session.getEffectiveUser().getEmail(); quien = Session.getActiveUser().getEmail(); } catch (error) { return false; }
  return Boolean(tu) && quien === tu;
}

function paginaDeDrive_() {
  var html = null, aviso = '';
  try {
    html = leer_(subcarpeta_('app'), 'index.html');
  } catch (error) {
    aviso = error.message;
  }
  if (!html) {
    html = '<!DOCTYPE html><meta name="viewport" content="width=device-width, initial-scale=1">' +
      '<body style="font:16px system-ui,sans-serif;padding:24px;background:#141516;color:#eceeed">' +
      '<h2>DOBBY</h2><p>' + (aviso || 'Todavía no está la app en tu Drive.') + '</p>' +
      '<p>En tu PC: abre DOBBY → Ajustes → Celular → Activar. Espera a que Google Drive suba la carpeta y vuelve a abrir esto.</p></body>';
  }
  return HtmlService.createHtmlOutput(html).setTitle('DOBBY')
    .addMetaTag('viewport', 'width=device-width, initial-scale=1, viewport-fit=cover');
}

// Lo que tu app puede pedir, siempre con la llave.
var PEDIDOS = {version: version, datos: datos, guardar: guardar, gemini: gemini, geminiTieneClave: geminiTieneClave,
  geminiGuardarClave: geminiGuardarClave, geminiBorrarClave: geminiBorrarClave, cvPdf: cvPdf, subirCv: subirCv};

function doPost(e) {
  var pedido;
  try {
    pedido = JSON.parse(e.postData.contents);
  } catch (error) {
    return json_({ok: false, error: 'No entendí el pedido.'});
  }
  if (!llaveValida_(pedido && pedido.llave)) {
    Utilities.sleep(1000);  // Probar llaves al azar es lento.
    return json_({ok: false, error: 'llave'});
  }
  var funcion = Object.prototype.hasOwnProperty.call(PEDIDOS, pedido.fn) ? PEDIDOS[pedido.fn] : null;
  if (!funcion) return json_({ok: false, error: 'Este código no sabe hacer «' + pedido.fn + '».'});
  try {
    return json_({ok: true, valor: funcion.apply(null, Object.prototype.toString.call(pedido.args) === '[object Array]' ? pedido.args : [])});
  } catch (error) {
    return json_({ok: false, error: error.message});
  }
}

function json_(cosa) {
  return ContentService.createTextOutput(JSON.stringify(cosa)).setMimeType(ContentService.MimeType.JSON);
}

function llaveValida_(llave) {
  var buena = PropertiesService.getScriptProperties().getProperty(LLAVE);
  if (!buena || typeof llave !== 'string' || llave.length !== buena.length) return false;
  var diferencia = 0;  // Compara todo, letra por letra, sin cortar antes: no da pistas de cuánto acertó.
  for (var i = 0; i < buena.length; i++) diferencia |= buena.charCodeAt(i) ^ llave.charCodeAt(i);
  return diferencia === 0;
}

// Ejecútala tú desde el editor (▶). Crea una llave nueva (la anterior deja de servir) y te manda el enlace por correo.
function crearLlave() {
  var llave = (Utilities.getUuid() + Utilities.getUuid()).replace(/-/g, '').toLowerCase();
  PropertiesService.getScriptProperties().setProperty(LLAVE, llave);
  var direccion = ScriptApp.getService().getUrl() || '';
  var enlace = (/^https:\/\//.test(APP_WEB) ? APP_WEB : '') + '#conectar=' + encodeURIComponent(direccion) + '&llave=' + llave;
  Logger.log('Llave nueva de DOBBY. Abre este enlace en tu celular para conectar tu app:');
  Logger.log(enlace);
  try {
    MailApp.sendEmail(Session.getEffectiveUser().getEmail(), 'Conecta tu DOBBY del celular',
      'Abre este enlace en tu celular (una sola vez) para conectar tu app de DOBBY con tus datos:\n\n' + enlace +
      '\n\nSi la dirección del enlace termina en /dev en vez de /exec, en la app pega la dirección de tu implementación (termina en /exec).' +
      '\nNo reenvíes este correo: el enlace lleva tu llave.');
  } catch (error) {
    Logger.log('No pude mandarte el correo (' + error.message + '). Copia el enlace de arriba.');
  }
  return 'Listo: revisa tu correo o el registro de ejecución.';
}

// Lo que la app del celular lee al abrir: lo último de la PC, si está prendida y lo que ya guardó el celular.
// Tus CV (versión 4): bajar al celular un PDF que dejó la PC y subir uno desde el celular para que la PC lo agregue.
var ID_CV = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
function cvPdf(id) {
  if (!ID_CV.test(String(id))) throw new Error('Ese CV no existe.');
  var lista = carpeta_().getFoldersByName('cvs');
  var archivo = lista.hasNext() ? archivo_(lista.next(), id + '.pdf') : null;
  if (!archivo) throw new Error('Ese CV todavía no llega a tu Drive: abre DOBBY en tu PC y espera un minuto.');
  return Utilities.base64Encode(archivo.getBlob().getBytes());
}
function subirCv(id, base64) {
  if (!ID_CV.test(String(id))) throw new Error('Pedido inválido.');
  var bytes = Utilities.base64Decode(String(base64 || ''));
  if (bytes.length > 6 * 1024 * 1024) throw new Error('Ese PDF pesa más de 6 MiB.');
  if (String.fromCharCode(bytes[0], bytes[1], bytes[2], bytes[3], bytes[4]) !== '%PDF-') throw new Error('Sube el CV en PDF.');
  var lista = carpeta_().getFoldersByName('subidos');
  var carpeta = lista.hasNext() ? lista.next() : carpeta_().createFolder('subidos');
  if (!archivo_(carpeta, id + '.pdf')) carpeta.createFile(Utilities.newBlob(bytes, 'application/pdf', id + '.pdf'));
  return true;
}

function datos() {
  var carpeta = subcarpeta_('datos');
  return {pc: leer_(carpeta, 'pc.json'), celular: leer_(carpeta, 'celular.json'), vivo: leer_(carpeta, 'pc-vivo.json')};
}

// Gemini gratis: la clave queda en tu cuenta de Google y la pregunta la arma la app del celular.
function geminiTieneClave() {
  return Boolean(PropertiesService.getUserProperties().getProperty(CLAVE));
}

function geminiGuardarClave(clave) {
  clave = String(clave || '').replace(/\s+/g, '');
  if (!/^[A-Za-z0-9_\-]{20,100}$/.test(clave)) throw new Error('Esa no parece una clave de la API de Gemini.');
  PropertiesService.getUserProperties().setProperty(CLAVE, clave);
  return true;
}

function geminiBorrarClave() {
  PropertiesService.getUserProperties().deleteProperty(CLAVE);
  return true;
}

function gemini(modelo, cuerpo) {
  if (!/^[a-z0-9][a-z0-9.\-]{2,60}$/.test(String(modelo || ''))) throw new Error('Ese modelo no es válido.');
  var clave = PropertiesService.getUserProperties().getProperty(CLAVE);
  if (!clave) return {status: 0, body: '', error: 'sin_clave'};
  var respuesta = UrlFetchApp.fetch('https://generativelanguage.googleapis.com/v1beta/models/' + modelo + ':generateContent', {
    method: 'post', contentType: 'application/json', headers: {'x-goog-api-key': clave},
    payload: JSON.stringify(cuerpo), muteHttpExceptions: true
  });
  return {status: respuesta.getResponseCode(), body: respuesta.getContentText()};
}

// Guarda lo que hiciste en el celular. Lo junta con lo que ya había, así nada se pierde aunque abras dos pestañas.
function guardar(texto) {
  var nuevo = JSON.parse(texto);
  if (!nuevo || nuevo.format !== 'dobby-celular-1') throw new Error('Eso no es lo que guarda DOBBY.');
  var candado = LockService.getUserLock();
  candado.waitLock(20000);
  try {
    var carpeta = subcarpeta_('datos'), viejo = leer_(carpeta, 'celular.json');
    var junto = viejo ? unir_(JSON.parse(viejo), nuevo) : nuevo;
    var salida = JSON.stringify(junto);
    escribir_(carpeta, 'celular.json', salida);
    return salida;
  } finally {
    candado.releaseLock();
  }
}

function carpeta_() {
  var lista = DriveApp.getFoldersByName(CARPETA), mejor = null;
  while (lista.hasNext()) {
    var una = lista.next();
    if (!una.isTrashed() && (!mejor || una.getLastUpdated() > mejor.getLastUpdated())) mejor = una;
  }
  if (!mejor) throw new Error('No encontré la carpeta ' + CARPETA + ' en tu Google Drive.');
  return mejor;
}

function subcarpeta_(nombre) {
  var lista = carpeta_().getFoldersByName(nombre);
  while (lista.hasNext()) {
    var una = lista.next();
    if (!una.isTrashed()) return una;
  }
  throw new Error('Falta la carpeta ' + nombre + ' dentro de ' + CARPETA + '.');
}

function archivo_(carpeta, nombre) {
  var lista = carpeta.getFilesByName(nombre), mejor = null;
  while (lista.hasNext()) {
    var uno = lista.next();
    if (!uno.isTrashed() && (!mejor || uno.getLastUpdated() > mejor.getLastUpdated())) mejor = uno;
  }
  return mejor;
}

function leer_(carpeta, nombre) {
  var archivo = archivo_(carpeta, nombre);
  return archivo ? archivo.getBlob().getDataAsString('UTF-8') : null;
}

function escribir_(carpeta, nombre, texto) {
  var archivo = archivo_(carpeta, nombre);
  if (archivo) archivo.setContent(texto);
  else carpeta.createFile(nombre, texto, MimeType.PLAIN_TEXT);
}

// Junta dos copias: las listas se unen por id (o por semana, en las reglas) y, si las dos tienen la misma cosa,
// se queda la más reciente; un objeto con fecha (el estilo) también se queda con el más reciente.
function unir_(a, b) {
  var salida = {}, claves = {}, clave;
  for (clave in a) claves[clave] = true;
  for (clave in b) claves[clave] = true;
  for (clave in claves) {
    var x = a[clave], y = b[clave];
    if (Object.prototype.toString.call(x) === '[object Array]' || Object.prototype.toString.call(y) === '[object Array]') {
      salida[clave] = unirListas_(x || [], y || []);
    } else if (x && y && typeof x === 'object' && typeof y === 'object' && ('updated_at' in x || 'updated_at' in y)) {
      salida[clave] = String(y.updated_at || '') >= String(x.updated_at || '') ? y : x;
    } else {
      salida[clave] = (y !== undefined && y !== null) ? y : x;
    }
  }
  return salida;
}

function unirListas_(x, y) {
  var porClave = {}, orden = [], sueltos = [], todos = x.concat(y);
  for (var i = 0; i < todos.length; i++) {
    var cosa = todos[i], clave = cosa && (cosa.id !== undefined ? 'id:' + cosa.id : cosa.from_week !== undefined ? 'semana:' + cosa.from_week : null);
    if (!clave) { sueltos.push(cosa); continue; }
    if (!(clave in porClave)) { porClave[clave] = cosa; orden.push(clave); }
    else if (String(cosa.updated_at || '') >= String(porClave[clave].updated_at || '')) porClave[clave] = cosa;
  }
  return orden.map(function (k) { return porClave[k]; }).concat(sueltos);
}
