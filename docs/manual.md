# Manual de DOBBY

**D.O.B.B.Y.** significa **Digital Organizer & Brainstorming Buddy for You**: organizador digital y compañero de ideas para ti.

## Abrir DOBBY

La carpeta activa está en `C:\Users\ana\Projects\ai-workbench`. Puedes abrir **DOBBY** desde Inicio o con `C:\Users\ana\Projects\DOBBY.lnk`. Esos accesos locales no necesitan la carpeta del Tec. El icono del Escritorio apunta al mismo destino, pero Windows todavía guarda ese Escritorio en OneDrive del Tec. [Traslado y Google Drive](traslado-local.md).

Usa el icono **DOBBY** del escritorio. Abre una ventana propia de Chrome o Edge en modo aplicación, sin pestañas ni barra de direcciones. El servidor arranca oculto y se reutiliza si está al día; abrir otra ventana no duplica el servidor. Si todavía no tienes el icono, abre una vez `abrir-dobby.cmd`: también actualiza un acceso directo anterior.

Desde 0.1.28, DOBBY abre siempre en un **chat nuevo** con un saludo, como las apps de ChatGPT y Claude. Tus conversaciones anteriores siguen en **Chats**. Al cambiar de proyecto se abre la última conversación de ese proyecto, como antes.

**Primer cambio desde la consola antigua:** termina las tareas y pulsa Ctrl+C en la ventana negra de DOBBY una vez. Después abre el icono. El lanzador reconoce esa versión anterior y explica este paso sin matar procesos.

Cerrar la ventana de la app solo cierra la vista (y Dobby se despide de la esquina; vuelve cuando abres la ventana). DOBBY sigue funcionando en segundo plano para sus horarios mientras la computadora esté encendida y despierta. Para detenerlo por completo usa `cerrar-dobby.cmd` o, en Dobby de la esquina, clic derecho → **Cerrar DOBBY**; para reiniciar, `reiniciar-dobby.cmd`. Si hay una tarea, búsqueda o publicación activa, pide esperar y conserva el trabajo. Si lo único pendiente es una IA de {{free_mode}} que espera tu respuesta, pregunta si quieres cerrarlo de todos modos: al decir que sí, se le contesta No y se detiene (lo que ya hizo se queda, con su resumen), y DOBBY se cierra en cuanto ese chat termina. Al abrir el icono, una versión anterior compatible se actualiza solo si está libre. Los errores de arranque aparecen en un cuadro y el diagnóstico queda en `logs/dobby-error.log` y `logs/dobby-output.log`. `start.cmd` conserva la consola como opción de diagnóstico.

## Tus apps en DOBBY (desde 0.1.72)

DOBBY es el centro de tus apps. En la **Mesa** (con un chat nuevo) ves sus tarjetas, cada una con lo más importante de ahora: **Empleo** (cómo va tu semana y qué vacantes cierran), **Racha y monedas**, **Tareas** (cuántas llevas hoy y tus días seguidos), **Chats y proyectos** y **Memoria**. **Finanzas** e **Idiomas** salen «en camino»: son las siguientes.

- Pulsa una tarjeta para abrir esa app.
- **↗** (al pasar el ratón) la abre **sola**, en su propia ventana de Chrome o Edge, sin el resto de DOBBY. Arriba tiene **Crear acceso directo**: pone en tu Escritorio un icono «DOBBY Empleo», «DOBBY Tareas»… que abre solo esa app (y arranca DOBBY si hace falta). **Abrir DOBBY completo** vuelve a todo.
- Si en una app sola haces algo que necesita el chat, se convierte en DOBBY completo.
- En el celular, cada app puede tener su propio icono: en **Ajustes → Celular** están las direcciones (la de tu app con `?app=racha`, `?app=tareas` o `?app=empleo`); ábrela en Safari y **Añadir a pantalla de inicio**.
- En la PC abre **Racha** en la barra lateral y en el celular **☰ → Racha y monedas**. Dentro puedes elegir **Mi racha** o **Tienda** para canjear tus monedas. En la PC puedes registrar un CV en **Empleo → Vacantes**.
- Desde 0.1.73, **Racha y monedas** tiene estilo de juego: una llama grande con tus días seguidos, la semana en bolitas y botones gorditos (en la PC y en el celular).
- Desde 0.1.73 el celular puede ser **tu propia app** (Ajustes → Celular → Tu propia app): con el logo de Dobby, sin la franja blanca y se actualiza sin la PC. Guía en `docs/celular.md`.

## Tareas por secciones, varias veces y días fijos (desde 0.1.80)

En **Racha y monedas → Tareas que dan monedas**, tus tareas van por secciones: **Salud**, **Trabajo**, **Emocional** y las que crees en **Tus secciones**. Al crear o **Editar** una tarea eliges sus monedas (cada vez), cuántas **Veces** (por ejemplo, lavarte los dientes 3 veces al día: cada vez da monedas), **Cada** día, semana, **días fijos** (misa los domingos: solo se marca ese día) o una sola vez, y su **Sección**. Con **«Si la repites, también da monedas»**, hacerla de más (el gym dos veces en un día) también suma. Abajo, **Así queda** te lo dice en palabras antes de guardar. Todo funciona igual en el celular. Más detalle en [cómo funciona el juego](juego-empleo.md).

## Publicados (desde 0.1.79)

En **Empleo → LinkedIn y borradores**, un post que ya salió en LinkedIn deja **Borradores** y pasa a **Publicados** (debajo), del más reciente al más viejo, con su fecha de publicación y **Ver en LinkedIn ↗** cuando LinkedIn dio su referencia. Ahí se puede abrir, copiar o quitar su proyecto de pendientes; cambiarlo ahí no cambia lo publicado. Al publicar desde DOBBY se mueve solo. Los publicados ya no ocupan lugar entre los 40 borradores recientes.

## Borradores que puedes cambiar, con IA o a mano, y PDF como fotos (desde 0.1.76)

En **Empleo → LinkedIn → Borradores**, cada borrador que todavía no se publica ni está programado:
- **Se escribe directo en su cuadro:** borra, añade o cambia lo que quieras. Abajo dice cuántos caracteres lleva (LinkedIn admite 3.000) y «sin guardar» mientras no guardes. **Guardar cambios** lo deja así; **Descartar** vuelve al texto guardado. Lo que escribes no se pierde aunque Empleo se actualice. Publicar, Programar o Material de apoyo guardan antes lo que hay en el cuadro.
- **✨ Mejorar el post** (desde 0.1.77, todo junto debajo del cuadro):
  - **Material de apoyo:** tu presentación, notas o certificados (PDF, imágenes, Word, texto). Se añaden y se quitan ahí mismo; 📄 es un archivo con texto y 🖼️ uno que solo tiene imágenes. **Revisar material e imágenes…** abre la revisión completa, donde una IA también mira las imágenes y propone fotos.
  - **Fotos del post:** las que van al publicar (hasta 4), con **＋ Fotos o PDF**.
  - **Rehacer el post con todo el material** (desde 0.1.78): la IA lee todo tu material y escribe un post nuevo con lo importante (lo que hiciste, lo que aprendiste, herramientas y resultados documentados), en los mismos idiomas. Lo que escribas en el cuadro de comentario va como deseos extra. Se puede deshacer igual.
  - **La IA lee:** debajo del título lo dice siempre: el texto del cuadro, tu comentario, tu perfil, cada archivo con texto y, si usaste **Revisar material e imágenes**, lo que esa revisión vio (también en las imágenes).
  - **Saber que terminó y qué cambió** (desde 0.1.78): mientras escribe sale «⏳ Escribiendo tu cambio… N s» y Dobby trabaja en la esquina. Al terminar queda un aviso **✅ Listo** arriba del cuadro (hasta que pulses «Entendido») y **Ver qué cambió**: lo nuevo subrayado y lo que quitó tachado; una frase reescrita se ve entera, la vieja tachada y la nueva subrayada. Si estabas en otra ventana, el título de DOBBY en la barra de tareas dice «✅ Post listo».
  - **Pídele un cambio a la IA:** escribe con tus palabras qué quieres («hazlo más corto», «busca los temas que aprendí en la presentación y menciónalos», «quita la parte en inglés») y pulsa **Hacer el cambio**. La IA lee el texto del cuadro, tu comentario y el texto de tu material de apoyo; cambia solo lo que pides y no inventa logros, fechas ni cifras (si le falta un dato deja una marca [confirm: …]). Al terminar te dice qué material leyó y cuál no pudo leer porque no tiene texto. Va por la misma ruta que redactar: Gemini y, si no responde, ChatGPT o Claude.
- **Deshacer:** debajo del cuadro dice cuál fue el último cambio (tuyo o de qué IA, y con qué comentario). **Deshacer** lo regresa; puedes deshacer varios seguidos.
- Un borrador programado se ve sin cuadro: cancela la programación para cambiarlo.

**Añadir fotos** ahora también acepta **PDF** (un certificado, por ejemplo): DOBBY convierte la página en una imagen PNG que LinkedIn acepta, aquí en tu PC y sin IA ni internet. Si el PDF tiene varias páginas, te muestra miniaturas para elegir cuáles, hasta llenar las 4 fotos del post. Un PDF con contraseña no se puede abrir: guarda una copia sin contraseña.

## Proyectos dentro de proyectos (desde 0.1.75)

Un proyecto puede tener proyectos dentro, por ejemplo **Maestría** con uno por clase, hasta 3 niveles (Maestría › Estadística › Regresión).
- En **Chats y proyectos** el inicio muestra solo los de arriba; cada uno dice cuántos tiene dentro. Entra a uno y verás **Dentro de…** con sus proyectos y **＋ Proyecto dentro**.
- **Cada proyecto de dentro usa también lo del de arriba:** las instrucciones y archivos de Maestría van en cada mensaje de Estadística, antes que los de Estadística. En «Instrucciones y archivos» lo dice («También usa lo de «Maestría»…»). Maestría no ve lo de sus clases.
- Para crear uno dentro: **＋ Proyecto dentro** en la página del proyecto, o **Dentro de** al crear uno nuevo.
- Para mover uno que ya tienes: en su página, **Instrucciones y archivos → Cambiar nombre, objetivo o dónde está → Dentro de**. Se lleva sus chats, archivos y lo que tenga dentro.
- En el selector de arriba se ve dónde está cada uno («Maestría › Estadística»).

## Tus CV y «CV para esta plaza» (desde 0.1.88)

En **Empleo → Vacantes** cada vacante tiene el botón **CV para esta plaza**:
- **Primero revisa tus CV.** Si ya hiciste uno para esa plaza, te lo da sin consultar. Si no, una IA ligera compara la plaza con los CV de tu lista (1 consulta corta) y, si uno sirve, te lo da con el porqué y, si hace falta, hasta 3 cambios pequeños que puedes hacer a mano.
- **Solo si ninguno sirve hace uno nuevo:** en inglés, de una página, con lo que pide la plaza primero. Lo escribe la IA solo con hechos de tu perfil (tus títulos van «in progress», los proyectos de la escuela no se hacen pasar por empleos). Tus datos de contacto los pone DOBBY desde tu perfil y no se mandan a la IA. El PDF lo hace Chrome o Edge en tu PC, sin abrir ventanas.
- **Revisa antes de enviarlo:** DOBBY te lista lo que no pudo confirmar (fechas, por ejemplo). Eso no entra al CV.
- **Descargar PDF** y listo para subirlo. **Hacer uno nuevo de todos modos** salta la revisión.
- **Tus CV** (arriba en Vacantes) es la lista: cada CV dice a qué va dirigido (programación, manufactura…), su idioma, sus páginas, quién lo hizo y en qué plazas lo usaste. **Cambiar enfoque** corrige la etiqueta; **Quitar** lo saca de la lista sin borrar el archivo.
- **Agregar un CV que ya tienes:** súbelo en PDF y escribe a qué va dirigido. DOBBY lee su texto ahí mismo, sin IA, para compararlo con cada plaza. Si es una imagen escaneada no lo puede leer y te lo dice.
- Los archivos se quedan en tu PC, en `data/empleo/cvs`. DOBBY no aplica ni manda nada por ti.

## ¿Me conviene esta plaza? (desde 0.1.86)

¿Encontraste tú una vacante en Indeed, LinkedIn o la página de una empresa? En **Empleo → Vacantes**, abre **¿Me conviene esta plaza?**:
- **Pega el texto del anuncio** (puesto, requisitos, horario, sueldo…). El enlace, el puesto y la empresa son opcionales. Si el sitio deja que programas lo lean, basta con el enlace; LinkedIn, Indeed y Glassdoor no lo dejan, así que de esos pega el texto.
- **Calificar** hace 1 consulta corta, solo con el texto del anuncio, tu perfil y lo que buscas, sin buscar en internet. Te dice **Sí te conviene**, **Tal vez** o **No te conviene**, con estrellas, el porqué, **A favor**, **En contra** y **Pregunta o revisa**.
- La plaza queda en tus **Vacantes** (Nuevas, origen «Puesta por ti») con todo lo de siempre: requisitos, empresa, carta de presentación y puntos para el CV. Si ya la tenías, se actualiza con el anuncio que pegaste.
- Si no hay una IA con cuota suficiente o su respuesta no sirve, la plaza se guarda igual con la **estimación de DOBBY, sin IA**, y te lo dice.
- No aplica ni manda nada por ti, y no juzga tu permiso de trabajo: eso sale en «Pregunta o revisa».

## ChatGPT usa tu computadora (desde 0.1.83)

En **{{free_mode}}**, ChatGPT puede usar tu computadora como en su propia app: abrir apps y páginas, ver la pantalla, hacer clic y escribir. Usa el **Computer Use** de la app de Codex que ya tienes instalada.
- **Una vez:** en la app de Codex, **Configuración → Computer use → Any App → Instalar** (o enciéndelo). Necesita Windows 11. En **Ajustes → Conexiones → ChatGPT → Herramientas**, **Comprobar** te dice si ya está listo. Ahí mismo lo puedes apagar.
- **Cómo pedírselo:** en {{free_mode}}, con ChatGPT, pídele algo como «abre Chrome y activa GitHub Pages en mi repositorio dobby-celular».
- **Permisos:** antes de usar cada app te sale en el chat 🖱️ **ChatGPT quiere usar tu computadora**, con **Permitir**, **Permitir en esta tarea**, **No** o **No, y detener**. Nada se hace sin tu permiso, aunque hayas aceptado el aviso de {{free_mode}}.
- **Lo que hizo:** cada clic y cada texto que escribe queda en **Acciones**, bajo la respuesta, como «Tu compu». **Detener** lo para.
- **En Windows toma el mouse y el teclado** mientras trabaja: no uses la compu al mismo tiempo.
- **Lo que no hace:** escribir contraseñas, códigos o datos de pago (para iniciar sesión, te lo pide a ti), ni comprar, enviar, publicar o borrar sin que lo confirmes en el chat.
- Si Computer Use no está encendido, {{free_mode}} sigue funcionando con tus archivos, y ChatGPT te dice qué falta.

## Pasar un mensaje a otra IA (desde 0.1.82)

Cada IA de DOBBY sabe para qué conviene cada una: **Gemini** para ver fotos, capturas y PDF con imágenes; **ChatGPT** para buscar en internet y crear imágenes; **Claude** para programar y cambiar archivos. Si la que te contesta ve que otra lo haría mejor, no lo hace a medias: te lo dice en una línea y deja una tarjeta **Pasar a Gemini** (o a la que sea) con el porqué y el mensaje que le mandaría.
- **Mandar a Gemini:** con un clic, DOBBY se lo manda en el mismo chat, con las fotos y archivos de tu mensaje. Esa IA ve la conversación, y su respuesta sale ahí mismo. Arriba del mensaje dice «↪ ChatGPT → Gemini · con tu permiso».
- **No:** no se manda nada. Nunca se manda solo.
- **Fuera de DOBBY:** si hace falta algo que DOBBY todavía no tiene, como el modo agente de ChatGPT que usa tu navegador y tu computadora, la tarjeta dice **Para la app de ChatGPT**. Con **Copiar mensaje** y **Abrir ChatGPT ↗** lo pegas allá.
- Una IA no se lo pasa a sí misma ni se lo devuelve a la que se lo pasó, y solo pasa una cosa por respuesta. Si la otra IA no está conectada, la tarjeta te lo da para copiarlo en su app.

## Dos selectores: Normal / {{free_mode}} y Tu modo (desde 0.1.104)

Abajo del chat hay dos selectores que se combinan:
- **Modo de DOBBY:** Normal (solo conversa) o {{free_mode}} (trabaja en tu PC con tu permiso).
- **Tu modo:** Sin modo, 📚 Estudio (Aprender / Harto) o cualquiera que inventes.

Por ejemplo, **{{free_mode}} + 📚 Aprender** trabaja en tus archivos y te lo explica con pistas. Apagar {{free_mode}} deja tu modo como estaba. En el celular es más angosto y **Tu modo** pasa a una segunda línea.

## Grupos de modos: Estudio, Fitness/Salud… (desde 0.1.82)

Tus modos se juntan por tema, como en Grok. **📚 Estudio** trae **Aprender** y **Harto**. Abajo del chat eliges el grupo en **Tu modo** (antes en **Modo de DOBBY**), y al lado salen unos botoncitos para cambiar entre sus modos con un clic. DOBBY recuerda el último que usaste en cada grupo.
- **Crear un grupo** (por ejemplo 💪 Fitness/Salud): Ajustes → 🎭 Modos → **Grupos** → escribe el icono y el nombre → **Crear grupo**. Luego crea sus modos abajo y en **Grupo** elige el nuevo.
- **Borrar un grupo** no borra sus modos: se quedan, sin grupo.
- Un modo sin grupo sale solo en el selector, como antes.

## Modos tuyos: Aprender, Harto y los que inventes (desde 0.1.75)

Abajo del chat, en **Tu modo** (desde 0.1.104; antes en **Modo de DOBBY**), salen tus modos. Vienen dos listos para que los ajustes:
- **📚 Aprender:** solo pistas y preguntas, un paso a la vez; nada de la solución completa.
- **😤 Harto:** la respuesta completa y directa de una vez, sin pistas.

Con un modo elegido, sus reglas van en cada mensaje y mandan sobre la forma de trabajar de siempre. Puedes cambiarlo a mitad de un chat: el siguiente mensaje ya va con el modo nuevo. Cada respuesta dice con qué modo se hizo (por ejemplo «· 📚 Aprender»).
- **Crear o cambiar modos:** Ajustes → **🎭 Modos** (o «＋ Tus modos…» en el mismo selector). Un modo es un icono, un nombre y sus reglas en tus palabras.
- **Que un proyecto empiece en un modo:** en la página del proyecto, **Al entrar empieza en**. Los proyectos de dentro lo siguen, salvo que les pongas otro. Al ir a otro proyecto sin modo, vuelve a «Sin modo».
- Desde 0.1.104 un modo también va junto con {{free_mode}}: sus reglas cambian cómo te habla, y {{free_mode}} sigue pidiendo permiso antes de cada acción.

## Ajustes en pestañas (desde 0.1.74)

Ajustes ya no es una lista larga. Arriba tiene sus pestañas:
- **🎨 Apariencia:** tema, color y el estilo de cada sección.
- **📱 Celular:** la app del celular por Drive, los iconos por app y **Tu propia app**.
- **🔔 Avisos:** dejar los avisos en Drive para que Muse te los mande por WhatsApp.
- **🤖 Dobby:** dónde está Dobby y la ventana propia de DOBBY.
- **🎭 Modos** (desde 0.1.75): tus modos, como Aprender y Harto.
- **💼 Empleo:** las claves de Adzuna, Reed y LinkedIn.

Debajo está **Buscar en Ajustes**: escribe una palabra (por ejemplo *llave*, *tema* o *WhatsApp*) y verás, de todas las pestañas, solo lo que la tiene; las pestañas sin nada se apagan. **Esc** o borrar la búsqueda te regresa a tu pestaña. DOBBY recuerda la última pestaña que abriste, y los botones de otras partes (como «Recibirlos en WhatsApp» en Avisos o las claves de Empleo) te llevan directo a la suya.

## Avisos (desde 0.1.71)

La **campana** de arriba junta lo que conviene atender, ordenado por urgencia: **Urgente** (hoy o mañana), **Importante** (esta semana) y **Para saber**. El número cuenta los urgentes e importantes; si solo hay cosas para saber, es un puntito. Al abrir DOBBY, la lista se abre sola si hay algo urgente o importante que no te había mostrado hoy (sin quitarte el cursor de donde escribes).

- Qué avisa: vacantes que marcaste **Me interesa** o **preparadas**, o con 4–5 estrellas, que cierran en 7 días o menos; que ya toca buscar empleos (la búsqueda del lunes no salió o no te quedan vacantes abiertas); vacantes nuevas de la última búsqueda; tu racha (qué te falta y cuántos días quedan); seguimientos a CVs enviados hace 10 días o más; un post programado que no salió; el permiso de LinkedIn por vencer; un mes sin temas pendientes para LinkedIn; un premio que ya te alcanza; el celular sin sincronizar; y que toca exportar tus chats.
- Cada aviso tiene su botón para ir al lugar. **Ocultar hoy** lo quita hasta mañana, o antes si cambia (otra vacante, más urgente, otra semana). Se ven 4 y el resto con **Ver N más**.
- Los botones de antes **Posts pendientes** y **Exportar chats** ahora viven dentro de Avisos.
- No usa IA ni internet: DOBBY lo calcula con lo que ya tiene (`workbench/notices.py`).

**Recibirlos en WhatsApp con Muse:** si el celular está activado, DOBBY deja una copia en tu Google Drive (`DOBBY-celular/Avisos de DOBBY.txt`) con los avisos marcados URGENTE o NUEVO (de las últimas 24 horas) y un resumen de tu racha, monedas y vacantes. Muse (la IA de Meta en WhatsApp) lo lee con su conector de Google Drive. En **Ajustes → Muse y WhatsApp** están los pasos y el texto para crear la tarea diaria en Muse. DOBBY no se conecta a Muse ni a WhatsApp: solo deja el archivo.

## Posts pendientes y recordatorios del celular

Al abrir DOBBY se comprueban localmente los horarios aunque estés en Mesa. Si algún post perdió su hora o necesita revisión, aparece una alerta grande con un apartado por post: título, hora, motivo y cuenta. **Publicar ahora** abre la revisión final con texto/fotos/cuenta; **Cambiar fecha** abre una nueva programación para ese post. Ninguna de esas acciones publica sin tu confirmación. Un envío incierto requiere comprobar el perfil y no habilita otro envío.

**Más tarde** conserva los pendientes y no vuelve a abrir el mismo aviso en cada actualización de esa sesión. El botón **Posts pendientes** permite recuperarlo y se avisa otra vez al abrir la app o ante un horario nuevo. No se superpone a otro diálogo de revisión.

En un post programado, **Recordatorio para mi calendario** descarga un `.ics` con aviso quince minutos antes. Impórtalo en el calendario que uses en tu celular. No incluye el texto del post, fotos, cuentas ni enlaces locales. Es un archivo para importar, no una sincronización automática: si cambias o cancelas el horario, sustituye o elimina el recordatorio anterior. Este aviso del calendario puede recordar la hora aunque DOBBY esté cerrado; no informa si un envío falló. Las notificaciones remotas de fallos no están conectadas y requieren un servicio externo. Consultar pendientes o exportar el calendario no usa IA ni tokens.

## Tu versión de DOBBY

Junto al nombre aparece la versión, empezando por **v0.1.0**, la primera versión numerada. Al pulsarla se abre **Versiones de DOBBY**, con la versión de la pantalla, la del programa abierto, la disponible en la carpeta y sus cambios. Las futuras versiones conservarán las entradas anteriores en `VERSION.json`.

- **Al día:** esta pantalla y el programa coinciden con el código guardado en esta carpeta.
- **Recargar página:** cambió la interfaz; recarga la página (el aviso de abajo lo hace por ti y conserva tu borrador).
- **Reabrir DOBBY:** cambió el programa; pulsa **Reabrir ahora** (o ábrelo de nuevo desde el icono del escritorio). Recargar la página no reinicia Python.
- **Sin comprobar:** el programa no respondió o no pudo identificar la versión. No se considera actualizado por defecto.

Se comprueba al abrir, cada minuto mientras la pestaña está visible, al volver a ella y con **Comprobar ahora**. Todo es local, no usa IA ni tokens. No recarga, reinicia ni borra mensajes automáticamente. También detecta modificaciones del código aunque una IA haya olvidado cambiar el número. No consulta versiones en internet ni lee `data` para esta comprobación.

Para estrenar este indicador, reabre DOBBY una vez desde su icono; los servidores anteriores no tienen la ruta de versiones.

**Aviso dentro de DOBBY** (desde 0.1.69): cuando hay una versión nueva, aparece un aviso arriba del chat con **Qué cambió**, **Más tarde** y **Reabrir ahora** (o **Recargar** si solo cambió la pantalla). Al reabrir vuelves al mismo proyecto y chat, con lo que estabas escribiendo, los adjuntos y las referencias sin enviar (DOBBY lo guarda en este navegador unos minutos y lo borra al usarlo). Mientras llega una respuesta, el botón espera a que termine. **Más tarde** lo esconde 3 horas para esa versión; el número de versión de arriba sigue diciendo **Reabrir DOBBY**. Al abrir una versión más nueva que la última que usaste, un aviso dice **DOBBY se actualizó a vX** con el título de la versión.

## Ayudas sin ocupar la pantalla

Los títulos y nombres de controles con subrayado punteado tienen una explicación breve. Pulsa **LinkedIn**, **Fecha y aprendizajes relacionados**, **Revisión de proyectos al final del mes**, las claves o las opciones de configuración para verla. En **Añadir fotos** aparecen los formatos y límites.

Con teclado, usa Tab para enfocar el nombre y Enter o Espacio para abrir su ayuda; enfocarlo o pasar el cursor no la abre. En pantalla táctil, toca el nombre. Los campos se pueden editar sin disparar descripciones. Escape, tocar fuera o desplazar el panel cierra la ayuda. El título de un apartado sigue abriendo/cerrando sus controles al pulsarlo. Las ayudas tienen fondo negro y se colocan sobre el panel o diálogo, sin ocupar espacio entre las acciones. Aprovechan su ancho disponible: quedan más horizontales en un panel amplio y el texto pasa a más líneas al estrecharlo. Consultarlas es local y no usa IA ni tokens.

Los estados de conexión, errores, consumo y resultados siguen visibles, igual que el texto, la cuenta, las fotos y los horarios que revisas antes de confirmar. **Ayuda** conserva el manual completo.

## Enviar una tarea

1. Elige el **Proyecto**.
2. Escribe en el cuadro de mensaje, abajo.
3. Pulsa **Enter** o **Enviar**.
4. Lee la respuesta y escribe otra tarea para continuar.

El botón **Auto**, junto al clip, reúne la configuración. Púlsalo para abrir **Destino y modelo**, Forma de trabajar y Esfuerzo. En Destino y modelo aparecen primero solo Auto, ChatGPT, Claude y Gemini. Al entrar en un destino aparecen su Auto y sus modelos, sin mezclar catálogos. Volver, Cancelar, Escape o pulsar fuera conserva la selección; elegir un modelo la confirma. Los modelos con créditos quedan deshabilitados aquí. Limpieza y la ficha de DOBBY están en Más opciones. Si eliges ChatGPT o un modelo manualmente, el botón muestra esa selección; solo dice Auto cuando las cuatro opciones están en Auto. Los cambios se aplican al siguiente mensaje y no envían nada por sí mismos. Cierra con **Listo**, Escape o pulsando fuera.

**Shift+Enter** añade una línea sin enviar. **Nueva conversación**, o **+** en la cabecera de Chats, abre otro hilo dentro del mismo proyecto y vuelve a Normal; los anteriores siguen en Chats.

Las respuestas se muestran con formato: títulos, **negritas**, cursivas, listas, citas, tablas, enlaces y bloques de código. Lo que tú escribes se muestra tal cual lo tecleaste. Solo se pueden abrir enlaces `http`, `https` y `mailto`; cualquier HTML que escriba una IA aparece como texto, sin ejecutarse.

### La mascota y los errores (desde 0.1.52)

Dobby, la mascota, está parado sobre el borde de arriba del cuadro de mensaje, a la derecha (desde 0.1.54). Aparece al abrir DOBBY o al volver a él después de al menos 30 segundos fuera. Trabaja mientras una IA responde o actúa, también en Empleo («Qué harías», la empresa, los criterios de búsqueda y la revisión del material de LinkedIn). Si hay varias tareas a la vez, sigue trabajando hasta que termine la última. Celebra una sola vez cuando la última termina bien y luego espera instrucciones. Si la última falla o la cancelas, no celebra. Es una regla local: DOBBY cuenta las tareas en curso, ninguna IA decide el estado de la mascota.

Si una tarea falla, el chat dice qué falló (la IA, una herramienta, la conexión o el tiempo de espera), qué puedes hacer y el número de la tarea. Con ese número encuentras la causa técnica en `logs/tareas.log`, dentro de la carpeta de DOBBY: tipo de error, dónde ocurrió y el error que había detrás. No guarda tu mensaje ni la respuesta. Si pulsas **Detener** en {{free_mode}} o dices que no a la cuota mientras se envía, la tarea aparece como **cancelada** y no como error. En los dos casos tu mensaje vuelve al cuadro de texto.

Si no cargan las imágenes de la mascota, verás su estado escrito («Dobby · Trabajando…») y el chat seguirá funcionando. Para probarla sin gastar cuota: `python tests\preview_mascota.py` y abre http://127.0.0.1:8768/.

### Detener (desde 0.1.53)

Mientras una IA responde, junto a lo que está haciendo aparece **Detener**, en cualquier chat y no solo en {{free_mode}}. DOBBY le pide a la conexión que pare (ChatGPT, Claude o Gemini, cada una con su forma oficial), la tarea queda **cancelada** y tu mensaje vuelve al cuadro. Si la IA ya había terminado, la respuesta se conserva. Lo que ya gastó de cuota no se recupera.

### Dónde está Dobby (desde 0.1.54)

Dobby es uno solo. En **Ajustes → Dobby** eliges dónde vive: **En el chat** (sobre el cuadro de mensaje), **En la esquina** (flota sobre tus otras apps) u **Oculto**. Cuando cambia de lugar, se despide en uno con su magia (saluda y desaparece en estrellas) y aparece en el otro. Mientras está en la esquina no sale en el chat. Si la ventanita de la esquina no se puede abrir, se queda en el chat y DOBBY te dice por qué. La elección se guarda en tu PC (`%LOCALAPPDATA%\DOBBY\esquina`) y vale cada vez que abres DOBBY.

**Mientras espera en el chat** (cuando ninguna IA trabaja): a los 30 s sin que escribas ni hagas clic, Dobby pasea por el borde del cuadro de mensaje, mira alrededor, vuelve a su lugar y se asoma a la orilla. Al minuto y cuarto se sienta, aburrido (parpadea y suspira), y a los 3 minutos y medio se duerme con sus «zZZ». Escribir o hacer clic lo despierta; si estaba dormido y escribes, da un brinco de sorpresa. Cuando una IA empieza a trabajar, deja lo que hacía y vuelve a su sitio. Si el cuadro es angosto o Windows tiene las animaciones reducidas, no pasea. Sus dibujos están en `static/dobby-espera.png`.

### Dobby en la esquina (desde 0.1.53)

Como las mascotas de ChatGPT, Dobby puede flotar en la esquina de tu pantalla, encima de tus otras apps. Ponlo en **Ajustes → Dobby → En la esquina**, en el menú ☰ → Ver, o escribiendo `/dobby` (o `/pet`) en el chat. Necesita la ventana propia instalada.

- **Cómo se ve:** solo Dobby, sus tarjetas y su barra de controles; alrededor se ve tu escritorio. Desde 0.1.56 la página no tiene fondo y Windows deja ver lo de atrás (el recorte de 0.1.54 no tapaba la página). La ventanita se encoge a lo que muestra; en ese pequeño rectángulo invisible los clics los recibe Dobby. No sale en la barra de tareas ni en Alt+Tab. `logs/esquina.log` dice si Windows aceptó la transparencia.
- **Te necesita:** cuando una IA de {{free_mode}} pide permiso (un comando, un archivo, la web), la pregunta sale en la esquina con lo que quiere hacer (el comando o el principio del cambio) y los mismos botones que en DOBBY: **Permitir**, **No**, **No, y detener**, y **Permitir la carpeta** cuando aplica. **Ver en DOBBY** la abre en la ventana grande.
- **Qué muestra:** lo que hacen las IA de todo DOBBY, también Empleo y el momento en que DOBBY elige a qué IA enviar. Por orden de importancia: **te necesita** (una pregunta de {{free_mode}} o confirmar la cuota), **falló**, **listo** y **trabajando**. Se entera al instante, igual que el chat. La campana cambia la burbuja por la lista completa. Pulsar una tarea abre esa conversación en DOBBY; la × la quita. Si algo trabaja, puedes pulsar **Detener**.
- **Chat rápido:** el lápiz (o **Ctrl+Alt+D** desde cualquier app) abre un cuadro para escribirle. El mensaje va a **Sin proyecto**, con Auto, y la conversación sigue hasta que pulsas **Nuevo chat**. **Abrir en DOBBY** la muestra completa en la ventana grande. Si queda poca cuota, te pregunta antes de enviar.
- **Voz:** pulsa el micrófono y habla; Dobby escribe en el cuadro lo que dices cada vez que haces una pausa. Vuelve a pulsarlo, o calla unos segundos, para terminar, y envía con Enter. Usa el reconocimiento de voz de Windows (el mismo de Windows + H) sin abrir su panel. Necesita en Windows el **Reconocimiento de voz en línea** y el permiso del micrófono para aplicaciones de escritorio; si falta algo, Dobby te dice qué activar y te ofrece **Usar Windows + H**. El altavoz hace que Dobby lea en voz alta sus respuestas con las voces de Windows (prefiere una voz de español de México si la tienes). DOBBY no graba ni guarda tu voz.
- **Mover y ocultar:** arrastra a Dobby para moverlo; recuerda dónde lo dejaste. Doble clic abre DOBBY. El clic derecho tiene Abrir DOBBY, **Mini** (solo los controles), **Ocultar un rato** (Ctrl+Alt+D lo trae), **Volver al chat de DOBBY** y **Cerrar DOBBY** (lo cierra todo, como `cerrar-dobby.cmd`). Al cerrar la ventana de DOBBY, Dobby se despide de la esquina y vuelve a ella cuando abres la ventana otra vez; si DOBBY se cierra por completo, también se va.
- Respeta la opción de Windows de reducir animaciones: entonces Dobby se queda quieto.

### Terminales que se abren solas (desde 0.1.54)

Todo lo que DOBBY abre va sin ventana. Si aun así ves terminales que aparecen y se cierran, DOBBY apunta cada una en `logs/terminales.log`: la hora, su título y qué programa la abrió (solo nombres de programas, nunca lo que había dentro). Con eso se sabe si viene de Ollama, Codex, Claude Code, Antigravity u otro programa.

Desde 0.1.56 solo se apuntan las ventanas que de verdad se ven en pantalla (las consolas tienen ventanitas ocultas que no cuentan).

Desde 0.1.55: el registro mostró que venían de **Ollama** (el modelo local que lee tus mensajes en Auto). Un Ollama abierto sin consola, por una versión vieja de DOBBY o por otro programa que ya se cerró, abre una terminal cada vez que carga el modelo. Ahora DOBBY lo reinicia oculto: al abrirse, si encuentra uno así, y si aun así ve una terminal de Ollama (una vez por sesión, y lo apunta en el registro). Además carga el modelo con el mismo tamaño con que lo usa, para que Ollama no lo cargue otra vez al enviar, y lo deja cargado 15 minutos en vez de 3.

### Un chat, varias IA (desde 0.1.60)

Cada chat se guarda entero en DOBBY. Con cada mensaje, la IA que contesta recibe los últimos 10 mensajes completos, cada respuesta con quién la escribió (por ejemplo «Claude en {{free_mode}}»), y los anteriores en una línea cada uno. Así ChatGPT entiende lo que estabas haciendo con Claude, o al revés, o Gemini.

- **Si la IA te preguntó algo** (una pregunta o una decisión al final de su respuesta, o un permiso de {{free_mode}} que dijiste que no o que no alcanzaste a contestar), tu respuesta se queda con esa misma IA en Auto, aunque tus palabras parezcan de otro tipo de tarea. En «Por qué» verás «Sigue Claude porque le respondes a lo que te preguntó». Solo cambia si a esa IA ya no le queda cuota o si eliges otra a mano.
- La IA que conteste, sea cual sea, recibe una nota: quién dio la respuesta anterior, lo que preguntó y qué permisos quedaron sin hacer. Así «sí, sigue» tiene sentido para cualquiera.
- En {{free_mode}}, la siguiente respuesta también sabe qué pidió y no se hizo, no solo lo que sí se hizo.

## Selectores

| Control | Para qué sirve |
| --- | --- |
| **Forma de trabajar** | Adapta las instrucciones a la tarea. Auto detecta la intención del texto que escribas. |
| **Destino** | Elige la conexión de IA. Auto escoge entre ChatGPT, Claude y Gemini antes de enviar. También puedes fijar una. Claude necesita Claude Code instalado y tu sesión iniciada; Gemini, Antigravity CLI. |
| **Modelo** | Elige la versión que responderá. Se muestran las opciones del catálogo del CLI, incluidas 6.1 o 6.0 cuando estén disponibles. |
| **Esfuerzo** | Solicita más o menos razonamiento al modelo elegido. Solo se ofrecen sus niveles compatibles; puedes combinar, por ejemplo, una versión 6.1 con Max. |

Puedes fijar cualquiera de estos valores y dejar los demás en Auto. Un modelo listado puede estar sujeto al acceso y los límites de la cuenta.

Las formas de trabajar son:

- **General:** respuesta directa, sin asumir que estudias o programas.
- **Desarrollo:** un cambio pequeño y cómo comprobarlo.
- **Estudio:** pistas y preguntas; solución completa cuando la pidas.
- **Escritura:** redacción clara que conserve los hechos aportados.

La detección del modo usa el mensaje, no el material de referencia. Si no encuentra una intención clara, usa General.

Auto elige la conexión, el modelo y el esfuerzo según la tarea. Si tienes el [modelo local](modelo-local.md), él lee el mensaje; si no, DOBBY usa reglas de palabras. Ninguno mide qué IA responde mejor. Lo que fijes a mano tiene prioridad y nunca se cambia.

Mientras espera, el chat muestra lo que está pasando y cuánto tiempo lleva: si está leyendo tu mensaje, comprobando la cuota, o lo que Claude, ChatGPT o Gemini estén pensando y escribiendo. **Ver lo que está pensando** despliega ese razonamiento completo, y queda guardado sobre la respuesta como **Pensamiento**. Es el resumen que da cada IA y puede salir en inglés.

Gemini se conecta con `instalar-gemini.cmd`. [Detalles](conectar-gemini.md).

**Empleo**, en la barra izquierda, busca vacantes cada lunes a las 9:00 (hora local) y con **Buscar ahora**, explica cada una y prepara borradores de candidaturas y de LinkedIn. Al entrar verás **Destacadas**, hasta diez opciones con origen ChatGPT o local; **Todas** conserva el resto. **Buscadores y filtros** muestra la configuración; el detalle de la última búsqueda conserva las consultas ejecutadas. En cada oferta, abre **Requisitos y tu perfil** para comparar el requisito y tu evidencia. La selección usa la misma consulta web, sin otro turno IA; abrir estos detalles no usa tokens. Nunca envía nada por su cuenta. [Detalles](empleo.md). [Tabla de la regla](conectar-claude.md#modelo-y-esfuerzo-en-auto).

**Búsqueda en internet (desde 0.1.32):** si tu mensaje necesita información actual, Auto lo manda a ChatGPT con búsqueda web, la misma que usa Empleo. Cuenta como «necesita internet» si lo pides («busca en internet…», un enlace), o si el modelo local ve que preguntas por algo nuevo o que cambia (un producto o una IA que quizá no conoce, noticias, precios, clima, resultados). Sin el modelo local lo deciden reglas de palabras como «ubicas», «precio» o «noticias». No se busca en internet lo que es de tus archivos, notas o «busca en mis chats…». Una búsqueda usa al menos el modelo normal (Sol).

**Imágenes (desde 0.1.34):** si pides una imagen («genera una imagen de…», «hazme una foto para mi post», «crea un logo», «dibuja un…»), Auto la manda a ChatGPT, que la crea con la generación de imágenes de Codex (solo se activa en ese mensaje). La imagen aparece bajo la respuesta y se guarda en el proyecto; púlsala para verla en grande. Hablar de una imagen, mirar una adjunta o pedir el código de un dibujo no cuenta. Si a ChatGPT le queda menos del 10 % o elegiste otra IA a mano, esa IA te dice que no puede crearla y te ofrece describirla o escribir el texto para generarla. La ficha de la respuesta dice si se creó o por qué no. Un mensaje que pide una imagen no busca en internet a la vez.

**Conexiones · Herramientas (desde 0.1.35):** cada conexión tiene una lista de sus herramientas en DOBBY:
- **Siempre**: lo básico (responder con texto, ver imágenes adjuntas; en Claude, leer y cambiar archivos en {{free_mode}}).
- **Interruptor**: lo que puedes encender o apagar. ChatGPT: buscar en internet, crear imágenes y archivos en {{free_mode}}. Claude: comandos y web en {{free_mode}}. Gemini: modo Autónomo. Y una tarjeta **DOBBY** con lo que Auto decide solo: detectar cuándo hace falta internet, dividir programar y buscar, y detectar pedidos de imagen. De fábrica todo está como antes; si cambias algo, la lista dice «cambiada por ti» y aparece **Volver a lo predeterminado**.
- **Todavía no**: lo que la conexión tiene pero DOBBY aún no sabe usar con seguridad (apps y plugins, subagentes, navegador, Chrome…), con el motivo. Están a la vista para conectarlos más adelante, empezando por los plugins.
Apagar algo nunca le da a la IA otra forma de hacerlo: la ficha le dice «{{owner}} lo apagó» y DOBBY no lo usa.

**Valorar respuestas (desde 0.1.35):** bajo cada respuesta hay 👍 y 👎. Con 👎 puedes decir a qué IA debió ir (o «Daba igual»). Pulsar otra vez quita la valoración. Conexiones muestra tus valoraciones de los últimos 7 días por IA. Por ahora solo se guardan: más adelante Auto aprenderá de ellas.

**La ficha de DOBBY (desde 0.1.34):** cada mensaje lleva una ficha corta para la IA que contesta: que es DOBBY, a través de qué IA, modelo y esfuerzo responde, qué tiene DOBBY y qué puede y qué no en ese mensaje (por ejemplo, buscar en internet sí, abrir archivos no). Sale de `workbench/capabilities.py`, el catálogo de lo que puede cada conexión y lo que está apagado y por qué. Desde 0.1.35 también dice cuánta cuota le queda a la IA que responde y si Ollama está encendido. Ocupa unos 1000 caracteres (unos 300 tokens). En {{free_mode}} la ficha es más larga, pero en vez de listar todos tus archivos trae un índice de dónde leer más.

**Tope de cuota y subagentes (desde 0.1.37):** en la configuración del mensaje (el botón Auto) hay una barra **Tope de cuota de este mensaje**, de «Sin tope» a 30 %. Son puntos de la ventana de cuota de la IA (en Claude, la de 5 horas o la semanal, la que más suba).
- Con tope y en {{free_mode}}, Claude puede lanzar **subagentes** para repartir el trabajo. Cada subagente espera tu aprobación, y lo que haga pasa por las mismas reglas de {{free_mode}}.
- DOBBY lee la cuota de Claude mientras trabaja y, si sube tanto como el tope, lo detiene; la respuesta dice que paró por el tope.
- La barra vuelve a «Sin tope» después de enviar: vale solo para ese mensaje. El botón de configuración muestra «tope N %» mientras está puesta.
- Por ahora el tope solo se cumple en Claude dentro de {{free_mode}}: ChatGPT y Gemini no informan su cuota mientras responden. Los subagentes se apagan en Conexiones → Claude → Subagentes.

**Claude también busca (desde 0.1.36):** cuando DOBBY ve que un mensaje necesita internet y responde Claude, Claude busca él mismo con WebSearch y WebFetch (solo esas dos herramientas, sin archivos ni comandos). Así, un mensaje de programación que necesita internet lo resuelve Claude solo, en una respuesta, sin dividirlo con ChatGPT. Para preguntas generales Auto sigue prefiriendo a ChatGPT; si a ChatGPT le queda menos del 10 %, ahora busca Claude. Se apaga en Conexiones → Claude → «Buscar en internet en el chat normal»; apagado, vuelve la división de 0.1.33.

**Programar y buscar a la vez (desde 0.1.33):** si un mensaje de programación también necesita internet (lo pides, o el modelo local ve que depende de una API, librería o versión actual), Auto mira quién puede hacer cada parte. Si la IA que mejor programa (Claude) no puede buscar, lo **divide en dos**: ChatGPT busca primero y Claude programa con lo que encontró, con las fuentes. Si Claude no está disponible o le falta cuota, ChatGPT hace las dos cosas en una sola respuesta. La razón dice cuál hizo qué, y la ficha muestra la búsqueda y los tokens que usó aparte. Si la búsqueda falla, Claude programa igual y avisa lo que no pudo comprobar. Lo que eliges a mano no se divide. Si a ChatGPT le queda menos del 10 % o elegiste otra IA a mano, esa IA responde sin buscar y DOBBY le pide que diga si no lo sabe en vez de inventar. En la ficha de la respuesta, **Búsqueda en internet** dice por qué y qué buscó. En {{free_mode}} no cambia nada: Claude ya tiene su propia búsqueda web.

**Cómo elige Destino Auto:** empieza por Claude en Desarrollo, por Gemini en Estudio y Escritura, y por ChatGPT en lo demás. Se decidió el 7 de noviembre de 2026 con comparaciones públicas ([comparativa](estadisticas.md)) y se ajustará con las cifras que guarda DOBBY. Si esa conexión no está disponible, no admite lo que pides o le queda menos del 10 %, usa otra. Gemini no informa su cuota: Auto lo usa sin saber cuánto queda y, si no responde, intenta una vez con otra IA. Si eliges Gemini a mano y falla, DOBBY no lo cambia por su cuenta: te pregunta si lo intenta con otra IA y te dice con cuál y cuánto le queda; tú decides. Con imágenes usa una conexión que las admita. Si eliges un modelo, se usa la conexión de ese modelo. La razón queda guardada al pulsar el nombre del modelo sobre la respuesta.

## Reserva de cuota en Auto

Con **Destino = Auto**, DOBBY consulta la cuota actual antes de enviar cada mensaje. Si queda **menos del 10 %** o no se puede conocer la cuota, aparece un aviso para que decidas. Gemini es la excepción: Google no da su cuota, así que no hay aviso y, si falla, Auto lo intenta con otra IA. El **10 % exacto** no activa la reserva. Si están disponibles, verás el porcentaje restante y la hora de renovación.

- Pulsa **Usar ChatGPT de todos modos** para enviar ese mensaje. La confirmación sirve solo para ese envío; el siguiente vuelve a comprobar la cuota.
- Bajo **Otras opciones para este mensaje** aparecen las demás conexiones que sí pueden atenderlo, cada una con su modelo y lo que le queda de cuota. Al pulsar una, ese mensaje se envía ahí; tu Destino y tu Modelo no cambian para los siguientes. Si fijaste un modelo a mano, la otra conexión usa el suyo en Auto.
- Si una conexión no puede con ese mensaje, el aviso dice por qué: no está disponible, no admite imágenes o no le queda cuota.
- Pulsa **No enviar** o **Escape** para cerrar el aviso conservando lo que escribiste.

La preparación y el aviso no generan una respuesta del modelo. Al confirmar se hace una consulta normal, que usa la cuota de la cuenta.

Si la conexión preferida tiene poca cuota y la otra tiene al menos un 10 %, Auto usa la otra sin preguntar. Solo pide confirmación cuando ninguna tiene cuota suficiente o el dato es desconocido. Ese cambio ocurre antes de enviar: si un envío falla, DOBBY no lo repite en la otra cuenta. No promete calidad equivalente entre conexiones. Cambiar de GPT-6.1 a GPT-6 no da una cuota separada.

El modelo y el esfuerzo que fijes manualmente se respetan. Si eliges **Destino = ChatGPT**, estás seleccionando esa conexión explícitamente: la reserva de Auto no se aplica y DOBBY no cambia el destino sin avisarte.

## Ver por qué se eligió una configuración

Pulsa el nombre del modelo y su esfuerzo que aparecen sobre una respuesta, por ejemplo **GPT-6.1 Sol · Bajo**. La ficha muestra los valores solicitados, los que se usaron y el criterio guardado para esa consulta.

La ficha se cierra pulsando fuera del cuadro o con Escape. Pulsar dentro, seleccionar texto o usar su barra de desplazamiento no la cierra. Las barras son finas y semitransparentes.

La explicación distingue una elección manual de Auto. Si un mensaje antiguo no conservó alguno de esos datos, aparecerá como desconocido.

Abrir la ficha lee información ya guardada y no genera otra consulta. Si escribes un mensaje para pedir al modelo que amplíe la explicación, ese mensaje sí usa la conexión como cualquier otra tarea.

## Añadir información

El cuadro de mensaje se mantiene abajo mientras subes para leer la conversación. Crece hasta un límite y después desplaza su propio texto. Pulsa **Contexto** para abrir el material de referencia y las notas sin agrandar el pie de la ventana.

- **Material de referencia:** pega código, errores o datos necesarios para esta tarea.
- **Memoria para esta tarea:** Auto recupera las relevantes; también puedes fijarlas manualmente o elegir Sin memoria.
- **Sugerir notas relacionadas:** busca coincidencias de palabras entre las notas aprobadas. No las marca por ti.
- **Ver contexto:** revisa el texto preparado antes de enviarlo. Es opcional; el flujo normal es escribir y enviar.

El clip permite seleccionar archivos; también puedes arrastrarlos a la app o pegar una imagen. Puedes retirar cada adjunto con **×** antes de enviar. Añadirlo al borrador no consulta al modelo: se envía al pulsar Enviar. Sin texto, el mensaje será «Revisa los archivos adjuntos».

Se admiten PNG, JPEG y WebP como imágenes, texto/código, PDF con texto y DOCX. Los documentos aportan texto extraíble, sin imágenes, formato ni OCR de páginas escaneadas. Puedes incluir hasta 6 archivos, de hasta 8 MiB cada uno y 16 MiB en conjunto. Si un modelo no admite imágenes, la app lo indica antes de generar la respuesta.

Las imágenes se pueden enviar a **ChatGPT, Claude y Gemini**. Con Destino en Auto, una imagen ya no obliga a usar ChatGPT. Para Claude y Gemini, una imagen de más de 3,5 MB o de más de 2.576 píxeles de lado se reduce antes de enviarla; las pequeñas viajan sin cambios.

El historial conserva los nombres y vistas previas. El texto puede incorporarse a la continuidad acotada; las imágenes no se reenvían automáticamente en preguntas posteriores. Adjunta de nuevo una imagen si quieres volver a inspeccionarla.

**Otro chat como referencia** (desde 0.1.68): el botón del globo de texto, junto al clip, abre tus chats de todos los proyectos. Usa el chat entero o marca mensajes o párrafos sueltos; queda una ficha en tu mensaje, como un adjunto (hasta 5). También puedes pasar el ratón por un mensaje y pulsar **Citar en otro chat**: la ficha te sigue al chat que abras hasta que la envíes o la quites. La página solo manda qué elegiste; el texto lo arma DOBBY desde el chat original, sin IA. Detalles: [proyectos.md](proyectos.md#2-otro-chat-como-referencia).

La app utiliza los programas oficiales de Codex, Claude Code y Antigravity según las conexiones disponibles. La sesión de Claude en su app no inicia automáticamente Claude Code: si Conexiones pide `claude auth login`, inicia sesión tú en ese programa y pulsa Comprobar Claude. No se sustituye la conexión por una API de pago.

## Paneles de la izquierda

Arrastra el borde derecho de un panel para ajustar su ancho. Se guarda por separado para Chats, Proyecto, Memoria, Empleo, Conexiones, Ajustes y Ayuda en este navegador. El mínimo es de 340 píxeles, salvo que la ventana sea todavía más pequeña; el máximo deja un margen para poder pulsar fuera. Si hay espacio suficiente, la mesa se acomoda al lado; si no, el panel queda encima y conserva su ancho usable. Al reducir la ventana, el panel cabe en ella y recupera el ancho que elegiste cuando vuelve a haber espacio.

También puedes enfocar el borde con Tab y usar las flechas izquierda/derecha; con Shift los pasos son mayores. Inicio y Fin eligen el mínimo y el máximo. Haz doble clic en el borde, o pulsa Enter mientras está enfocado, para recuperar el ancho predeterminado de ese apartado. Ajustar el tamaño no usa IA ni tokens.

### Chats y proyectos (desde 0.1.70)

**Chats** y **Proyecto** son ahora un solo panel, **Chats y proyectos** (el botón Chats de la izquierda):

- **Primero tus proyectos** (los destacados ★ arriba; el que usas dice «En uso») y **＋ Nuevo proyecto**.
- **Después, los chats sin proyecto**, y al final **ChatGPT y Claude**.
- **Al tocar un proyecto** se abre su página: **＋ Nuevo chat en este proyecto** (así entras a trabajar en él), y dos partes: **Chats** (los suyos) e **Instrucciones y archivos**. **‹ Proyectos y chats** vuelve al inicio. Mirar un proyecto no cambia el que estás usando hasta que empiezas un chat en él o abres uno de sus chats.
- El **+** de arriba del panel, dentro de un proyecto, empieza el chat en ese proyecto.

### Instrucciones y archivos de un proyecto (desde 0.1.68)

Lo que cualquier IA debe saber de un proyecto, como en los proyectos de Claude y ChatGPT (en su página, parte **Instrucciones y archivos**):

- **Instrucciones:** un texto que va completo en cada mensaje del proyecto.
- **Archivos y carpetas:** sube archivos o una carpeta entera (texto, código, PDF con texto, DOCX), o escribe una nota. Cada archivo o carpeta tiene **Usar**. Subir otra vez un archivo con el mismo nombre lo actualiza.
- Si los archivos en uso caben en 24.000 caracteres, van completos; si no, DOBBY manda las partes que más se parecen a tu mensaje y un índice de todos. El panel dice cuántos tokens de entrada añade. Bajo cada respuesta, **Proyecto: …** muestra qué llevó.
- También cambias aquí el nombre y el objetivo del proyecto. «Sin proyecto» no tiene instrucciones ni archivos.

**Icono en la barra de tareas** (desde 0.1.70): la ventana propia le dice a Windows que es la app DOBBY, con su logo y cómo volver a abrirla. Antes salía el icono genérico de Windows porque el Python con el que corre DOBBY no tiene icono. Si después de reabrir sigue el icono viejo, es la caché de iconos de Windows: desancla DOBBY de la barra y vuelve a anclarlo.

Guía completa: [proyectos.md](proyectos.md).

### Memoria

**Lista o Árbol** (desde 0.1.32; interactivo desde 0.1.33): **Lista** es la vista de siempre. **Árbol** abre tus memorias en grande, como un cerebro, cada rama con su color. Empieza de cerca, solo con DOBBY y las cinco ramas: pulsa una rama para abrir sus subgrupos (la vista va hacia ella), un subgrupo para ver sus memorias, y otra vez para cerrarlos. El centro cierra todo. Zoom con la rueda del ratón o con **+ y −**; arrastra el fondo para moverte. Arrastra cualquier círculo para acomodarlo donde quieras; se mueve con todo lo que cuelga de él y el lugar se guarda en este navegador. **Orden original** devuelve todo a su sitio, **Encuadrar** ajusta la vista a lo abierto y **Abrir todo** lo despliega entero. Pulsa una hoja para abrir y editar esa memoria; las huecas son borradores. **Buscar en tus memorias** abre el camino a lo que encuentra, lo resalta y atenúa el resto. Dibujarlo no usa IA ni tokens. Escape o pulsar fuera lo cierra.

Las memorias aparecen dentro de **Trabajo, Escuela, Vida personal, Proyectos y Otros**, cerrados al inicio. Abre el tema, su subgrupo y después la memoria. Escuela puede contener **Tec, Hull o Compartidas**; Proyectos, **DOBBY, Rhythm Runner** y los nombres que elijas. La agrupación inicial usa referencias explícitas: vivir en Hull no acredita estudiar allí. Las referencias a varias instituciones/proyectos quedan en Compartidas; General reúne las que no tienen subgrupo. **Subgrupo** es editable y admite texto propio. Los nombres que solo difieren en mayúsculas se reúnen visualmente. Las notas antiguas reciben una ubicación inicial por palabras locales, sin reescribir su contenido; puedes cambiar su categoría al editar. **Categoría** organiza; **General / Este proyecto** decide dónde puede usarse. Cambiar solo la categoría o el título no convierte una referencia antigua en tu dato más reciente.

Crea, revisa o edita notas. Solo las aprobadas pueden llegar a una IA. En **Contexto**, **Auto** recupera las relevantes generales o del proyecto; **Manual** usa solo las marcadas y **Sin memoria** no añade notas nuevas. Las marcadas en Auto quedan fijadas, además de las que encuentre. La elección se guarda en este navegador y se bloquea durante un envío.

También puedes escribir **«Recuerda que prefiero respuestas breves»** y pulsar Enviar. Se abrirá una pregunta con título y dato editables. Elige **Este proyecto** para que la nota pertenezca al proyecto actual, o **General** para que esté disponible en todos. **Guardar memoria** confirma la revisión; **No guardar**, Escape o pulsar fuera conserva el borrador. Si dices solo «recuerda esto», tendrás que indicar qué dato guardar.

Guardar solo una memoria no usa el modelo y funciona aunque no haya conexión con él. No aparece como una respuesta de IA: verás una confirmación local y **Ver memoria**. La nota queda aprobada: Auto puede recuperarla cuando sea relevante, y también puedes fijarla en **Contexto**. El material de referencia y los adjuntos no se copian a la memoria automáticamente. Si tu mensaje también pide una respuesta, continuará hacia el modelo después de confirmar el guardado.

Una nota global aparece en todos los proyectos. Las demás solo aparecen en el suyo. Las copias de contexto ya guardadas no cambian al editar o eliminar una nota.

**Priorizar en Auto**, al editar una nota, la trata como contexto básico. También está sujeta al límite: hasta seis notas automáticas y 6.000 caracteres adicionales por mensaje, incluyendo sus encabezados e instrucciones. Si una nota no cabe, se omite entera; no se recorta una negación o una duda. Las fijadas manualmente son una elección aparte y pueden aumentar ese tamaño.

En **Prioridad por proyecto**, al editar o guardar una memoria, puedes elegir **Auto, Alta, Baja o No usar en Auto** para cada proyecto. Alta/Baja ajustan su peso cuando hay relación con la tarea; No usar en Auto la excluye incluso si es contexto básico. Fijarla manualmente prevalece. Estas preferencias no amplían el ámbito General/Este proyecto ni dan acceso a notas de otro proyecto.

La selección combina palabras/temas, proyecto actual, proyectos nombrados expresamente y tus prioridades. Es una regla local, no entrenamiento ni aprendizaje automático de tus hábitos. Una afinidad alta no añade las notas de ese proyecto a cada saludo. La deduplicación de datos personales precede a la exclusión por proyecto: desactivar una residencia nueva no recupera otra antigua. No consulta un modelo ni crea embeddings. El contenido que sí se envía cuenta como entrada del proveedor. Una continuación explícita como «¿y eso?» puede recuperar el tema de tu último mensaje significativo de este mismo chat; un saludo o tema nuevo no hereda memorias por ser breve. **Ver contexto antes de enviar** usa esa misma selección de memoria.

En la ficha del modelo de cada respuesta, abre **Memoria usada** para ver la instantánea exacta: nota, cuerpo, origen, ámbito y por qué se eligió. Un mensaje antiguo sin esos datos muestra «no registrada». Editar o retirar una nota cambia la recuperación del siguiente mensaje; no reescribe respuestas o auditorías antiguas. Las memorias automáticas nuevas no se copian a cada turno reenviado, para evitar multiplicarlas. El historial de lo ya conversado y los contextos manuales de mensajes anteriores pueden conservar datos que ya se compartieron; Sin memoria desactiva la incorporación de nuevas notas, no borra la conversación.

Cuando guardas una corrección personal explícita como «Ahora vivo en México», la revisión sigue siendo local y confirmada por ti. Las notas directas de nombre y residencia se reconocen de forma conservadora. Una corrección guardada directamente en DOBBY tiene prioridad sobre una referencia importada, aunque esta se importe después; entre correcciones directas prevalece la más reciente del mismo dato y ámbito visible. Cambiar el contenido de una nota importada la trata como revisión directa; reorganizarla no cambia su fecha ni prioridad factual. Una negación explícita como «Ya no vivo en México» no se convierte en una afirmación positiva ni inventa otra ubicación. Los registros anteriores siguen revisables. Para cambios ambiguos, edita directamente la nota. Una ubicación de referencia no equivale a GPS y una cuenta de una IA no identifica por sí sola a la persona.

La importación personal autorizada añade notas con fuentes/fechas y conserva las dudas del expediente. Repetirla no duplica, no sobrescribe notas editadas ni resucita una memoria eliminada. No importa chats completos como hechos ni sincroniza automáticamente cuentas externas.

**Revisión de memorias** está programada para el **último día de cada mes a las 18:00 locales**. Puedes dejarla en Solo manual. Se comprueba aproximadamente cada cinco minutos mientras el servidor de DOBBY sigue abierto y la computadora está despierta; también al abrir Memoria. Si estuvo cerrado, recupera el último horario pendiente una vez, sin recorrer todos los meses anteriores a activar la función. La próxima fecha aparece en el panel. **Revisar novedades** permite una pasada manual sin aplazar el horario mensual. La antigua opción semanal pasa a mensual; una desactivación explícita se conserva. Lee como máximo 200 mensajes propios nuevos por pasada y conserva hasta 20 propuestas pendientes. Si hay veinte propuestas pendientes, pausa sin avanzar el cursor; al resolverlas puede continuar. Una pasada manual con más mensajes se continúa con Revisar novedades. Solo detecta declaraciones sencillas y literales; no resume ni garantiza descubrir todo lo importante. Omite código, citas, preguntas y mensajes mayores de 4.000 caracteres. Cada propuesta muestra fecha y chat; **Revisar y guardar** pide categoría, contenido y ámbito. **Descartar** no crea una nota ni vuelve a proponer el mismo texto. Revisión, categorías y guardado no llaman modelos. Una memoria que se incluya después en un mensaje sí cuenta como entrada.

Esto revisa únicamente lo escrito por ti dentro de DOBBY. Las respuestas de las IA no se convierten por sí solas en recuerdos aprobados. Para contexto externo puedes usar Nueva memoria y pegarlo para revisar; las apps y memorias nativas siguen sin sincronización automática. [Alcance de continuidad](continuidad-entre-apps.md). Puedes ver y editar todo desde Memoria; los detalles empiezan cerrados.

### Chats

Las conversaciones y las respuestas completadas se guardan automáticamente. Abre una conversación para retomarla.

Toda la tarjeta es clicable, incluida la fecha y el espacio alrededor del título. El fondo y el borde se resaltan al pasar el cursor; la conversación actual queda marcada. También puedes enfocarla con Tab y abrirla con Enter o Espacio.

**Mover un chat** (desde 0.1.68): el botón de carpeta con flecha de cada tarjeta lo lleva a otro proyecto o a uno nuevo, con sus mensajes, valoraciones y archivos. Con un chat abierto, el mismo botón está arriba, junto al selector de proyecto; y al crear un proyecto puedes marcar **Mover este chat al proyecto nuevo**. Desde ahí, cada mensaje nuevo de ese chat lleva las instrucciones y archivos de su nuevo proyecto.

**Buscar en tus chats** (desde 0.1.69): el cuadro de arriba busca por palabras del título o por el nombre del proyecto, en todos los proyectos (los 200 chats más recientes). Escape lo borra y vuelve a la lista de siempre.

**Seguir donde te quedaste** (desde 0.1.69): en un chat nuevo y vacío aparecen tus 3 chats más recientes de cualquier proyecto; al tocar uno se abre en su proyecto. Arriba, junto al nombre, se ve el título del chat abierto.

Las preparaciones manuales de versiones anteriores siguen disponibles. Copiar o descargar un contexto es una acción distinta de enviar un mensaje al modelo.

Arriba está **ChatGPT y Claude** (desde 0.1.31): tus chats de esas apps importados desde sus exportaciones, con búsqueda y una revisión mensual con IA que te propone qué guardar. Cómo funciona y cuánto gasta: [memoria-desde-chat.md](memoria-desde-chat.md#tus-chats-de-chatgpt-y-claude-0131).

### Empleo

**Qué estoy buscando** muestra tu destino y límite de horas guardados. Ábrelo para cambiar país/ciudad, modalidades, horas, disponibilidad, áreas y términos. **Guardar criterios** es local y no busca ni usa IA; después pulsa **Buscar ahora** para consultar con esos valores. Puedes preparar tu búsqueda para México sin cambiar tu residencia en Memoria. Las vacantes y los informes anteriores se conservan. [Detalles y cobertura por país](empleo.md#qué-estoy-buscando).

**Pedir cambios con IA**, dentro de ese apartado, permite escribir los cambios con tus palabras. **Proponer con IA** hace una consulta corta; revisa el antes/después y confirma **Guardar cambios**. Guardar y cancelar no consultan otra IA. **Mi perfil para esta búsqueda** es una descripción declarada: orienta la búsqueda y cartas/CV, sin modificar memorias, expediente académico ni LinkedIn. La edición manual no usa IA.

Desde 0.1.38 Empleo tiene tres pestañas: **Vacantes**, **LinkedIn y borradores** y **Proyectos y perfil**. La pestaña **Racha y monedas** de la barra lateral cuenta también tu actividad de Empleo: cada CV enviado da monedas, la racha semanal pide una meta que sube sola y las monedas se canjean por premios tuyos o por libras ([cómo funciona](juego-empleo.md)). Las claves están en **Ajustes → Empleo**. Los títulos de los apartados solo abren y cierran; su explicación está en el **?** de al lado.

Cada vacante muestra **estrellas de 1 a 5** (qué tan recomendable es intentar aplicar). Sin IA son una estimación de DOBBY; **Qué harías y estrellas con IA** hace una consulta corta que añade qué harías en el día a día y para qué te sirve. Pulsar el **nombre de la empresa** explica de qué va (con búsqueda web si la conexión la tiene). Todo queda guardado. [Detalles](empleo.md#estrellas-qué-harías-y-de-qué-va-la-empresa--v0138).

La lista de vacantes tiene desplazamiento propio. Cambiar de filtro reinicia la posición de esa lista; actualizar el mismo la conserva.

### Idioma de DOBBY (desde 0.1.90)

En **Ajustes → Apariencia → Idioma de DOBBY** eliges español (Latinoamérica), English, Italiano o Türkçe. Se guarda en este equipo. Por ahora cambia la barra de la izquierda, los títulos, las pestañas de Ajustes y el cuadro para escribir; lo demás sigue en español mientras se traduce por partes.

### Conexiones

**Desde 0.1.89 está en Ajustes → Conexiones** (la primera pestaña, 🔌). Ya no tiene botón propio en la barra de la izquierda; cualquier aviso o enlace que diga «Conexiones» te lleva ahí. Se vuelve a leer cada vez que abres esa pestaña, y el buscador de Ajustes también la encuentra.

Consulta el estado de la conexión. Encontrar el programa Codex no demuestra por sí solo que exista una sesión válida. Si falta el acceso, inicia sesión en el programa oficial de Codex y vuelve a comprobarlo.

Desde 0.1.28 las tres tarjetas tienen su botón **Comprobar** (ChatGPT, Claude y Gemini). Vuelve a leer la sesión y la cuota sin mandar mensajes ni gastar tu plan, y deja debajo una línea con la hora y lo que encontró.

Para Claude, pulsa **Iniciar sesión** en su tarjeta (0.1.27) o abre `instalar-claude.cmd`: instala el programa oficial Claude Code si falta, abre el inicio de sesión y prueba la conexión. Claude ya puede elegirse en **Destino** y Auto también puede usarlo. El acceso pertenece al programa oficial; DOBBY no pide tu contraseña ni guarda tokens de sesión. [Pasos y límites](conectar-claude.md). Un programa instalado, una sesión válida y un catálogo verificado son comprobaciones distintas.

Aquí se consultan los porcentajes acumulados y restantes que devuelve cada proveedor. Pueden incluir varias ventanas, como una corta y otra semanal, con su próxima hora de reinicio. Esos límites pertenecen a la cuenta y también pueden cambiar al usarla fuera de DOBBY. Los proveedores pendientes muestran uso desconocido.

### Ajustes (desde 0.1.30)

El botón **Ajustes**, abajo a la izquierda encima de Ayuda, tiene **Apariencia** y, desde 0.1.38, **Empleo · claves de Adzuna, Reed y LinkedIn**:

- **Tema:** **Oscuro** (el de siempre), **Claro** o **Auto**. Auto sigue el modo claro u oscuro de Windows y cambia solo si Windows cambia.
- **Color:** **Verde** (el de siempre), **Azul** o **Gris**. Cambia el color de acento: botones principales, bordes de las tarjetas y textos destacados. Los avisos rojos y ámbar no cambian, para que sigan llamando la atención.
- **Por sección (desde 0.1.63):** cada sección puede tener su propio estilo entero: Chat y mesa, Chats, Memoria, Empleo, Racha y monedas, y Ajustes y Ayuda (desde 0.1.89 Conexiones va dentro de Ajustes y usa su estilo). Por ejemplo, el chat oscuro y Empleo claro con azul.
  - Cambia toda la sección (fondo, textos, bordes y botones), sin mezclarse con el resto.
  - El botón de esa sección en la barra de iconos toma el mismo estilo, unido a su panel como una pestaña.
  - El estilo de **Racha y monedas** se aplica a **Mi racha** y a **Tienda**.
  - **«Igual que DOBBY»** usa el tema y color de arriba, y **Todo con el mismo estilo** quita los de cada sección.
  - El estilo se guarda también en DOBBY, para que el celular use el mismo; si lo cambias allá, llega aquí.

**Celular (desde 0.1.63):** DOBBY en tu celular por Google Drive, aunque la PC esté apagada. Desde 0.1.64 incluye un chat con DOBBY: Gemini gratis contesta lo sencillo en el celular y lo pesado llega a esta PC como recado, que lo contesta con tus planes en modo Normal. Ajustes → Celular dice cuántos recados esperan. Desde 0.1.65 un recado puede buscar en internet (🌐), los temas del celular quedan en Chats con 📱 (también lo que contestó Gemini) y el celular ve y sigue tus 15 chats más recientes de la PC; eso último se apaga ahí mismo. Pasos y detalles: [celular.md](celular.md).

**Ventana propia (desde 0.1.43):** **Instalar ventana propia** abre `instalar-ventana.cmd`, que instala `pywebview` para tu usuario. Después, el icono DOBBY abre DOBBY en su propia ventana de Windows, sin Chrome ni Edge: sin extensiones, menús ni barra de direcciones, con su icono en la barra de tareas y la barra de título del color de DOBBY (también en el tema claro). Usa el motor de Edge que ya trae Windows (WebView2). Si ya hay una ventana de DOBBY abierta, el icono la trae al frente. Desde 0.1.46 la barra de arriba no muestra nombre ni logo (siguen en la barra de tareas), y dentro de la ventana propia Ajustes → Ventana tiene **Abrir en Chrome** y **Poner el icono de DOBBY en el escritorio** (por si Chrome dejó su propio icono con el mismo nombre). Puedes seguir abriendo DOBBY en Chrome o Edge en `http://127.0.0.1:8765`. Si no está instalada, el icono usa la app de Chrome o la ventana de antes.

**Barra propia (desde 0.1.48):** la ventana propia ya no usa la barra de Windows; DOBBY dibuja la suya. A la izquierda: **☰** (menú con Archivo, Editar, Ver y Ayuda), **▭** (muestra u oculta la barra lateral de iconos) y **‹ ›** (atrás y adelante entre los paneles y chats que visitaste). Al centro: **DOBBY / proyecto / conversación** (el proyecto se cambia ahí mismo). A la derecha: **Nueva conversación** y minimizar, maximizar y cerrar. Arrastra desde cualquier parte vacía de la barra para mover la ventana; doble clic la maximiza o la restaura; los bordes y esquinas cambian el tamaño. Ver → Acercar/Alejar cambia el tamaño de todo y se recuerda.

**Proyectos (desde 0.1.49):** DOBBY abre en **Sin proyecto**, para usarlo sin atarlo a ninguno. El selector de arriba muestra Sin proyecto, tus proyectos destacados (★) y el que estés usando; al final, **Ver todos los proyectos…** (abre Chats con todos) y **＋ Nuevo proyecto…**. Elegir un proyecto empieza una conversación nueva ligada a él; sus chats anteriores están en Chats. **Chats** abre en el proyecto que estás usando; **‹ Todos los chats** muestra todos, con cada proyecto como botón y su ☆ para destacarlo. Abrir un chat de otro proyecto cambia a ese proyecto. En la barra se separan con «|». La ventana propia abre la primera vez a dos quintos del ancho de la pantalla y después recuerda tamaño y lugar.

**Reabrir ahora (desde 0.1.43):** cuando el número de versión dice «Reabrir DOBBY», ábrelo y pulsa **Reabrir ahora**: DOBBY se cierra, arranca la versión nueva y la pantalla se recarga sola, sin abrir otra ventana. Pasa cuando abriste DOBBY sin su icono (por ejemplo, desde un acceso que creó Chrome), porque solo el icono carga la versión nueva.

**Como app de Chrome o Edge (desde 0.1.40):** **Instalar DOBBY como app** (o, si el botón no aparece, **Abrir en el navegador para instalar** y ahí pulsar Instalar) convierte la ventana en una app de Chrome o Edge sin barra de título: los botones de minimizar, maximizar y cerrar quedan dentro de DOBBY, del mismo color, y la parte de arriba sirve para arrastrar la ventana. Se hace una vez. Después el icono DOBBY de siempre arranca DOBBY y abre esa app. Si el navegador crea otro icono DOBBY, usa el de siempre: el otro no arranca DOBBY y solo muestra cómo abrirlo. Para quitarla: menú de la app (los tres puntos arriba) → Desinstalar; el icono vuelve a abrir la ventana de antes.

Se aplica al momento y se guarda en este navegador; no usa IA ni tokens. Para quien edita el código: los colores de `static/style.css` son variables y `static/themes.css` lo genera `tools/colores.py` (detalles en `AGENTS.md`).

### Ayuda

El botón **?**, abajo a la izquierda, abre la referencia de controles y la guía opcional. Puedes cerrar los paneles con **×**, con **Escape**, pulsando otra vez su botón o haciendo clic en la mesa fuera del panel.

## {{free_mode}}

Junto al clip y al botón **Auto**, el selector **Modo de DOBBY** tiene dos modos: **Normal** y **{{free_mode}}**. Normal responde sin herramientas del disco. {{free_mode}} muestra un aviso: al pulsar **Activar en este chat**, permite lecturas locales y cambios reversibles sin preguntar a cada paso. ChatGPT puede listar carpetas, buscar y leer archivos/documentos/imágenes y crear o editar texto; Claude también tiene comandos y web. Gemini no tiene herramientas propias, pero desde 0.1.25 trabaja con el **modo Autónomo**: pide cada paso (leer, buscar, editar, crear) y DOBBY lo hace con las mismas reglas, en varias rondas. Cada ronda es otra consulta a tu plan de Gemini (desde la segunda, más corta). Con **Auto**, cuando pides cambiar archivos o a DOBBY, elige Claude y luego ChatGPT, la primera con al menos 25 % de cuota; Gemini solo si no hay otra. Si eliges Gemini a mano, se usa Gemini. Puedes pegar la ruta de una carpeta en el mensaje; no carga toda la carpeta.

**Acciones de DOBBY (0.1.24).** Pide, por ejemplo, «agrega mi certificado a mis pendientes de LinkedIn». Cualquier IA, también Gemini, puede pedirle a DOBBY que añada el tema a tus pendientes de posts o que proponga una memoria. Bajo la respuesta aparece una tarjeta con lo que pidió y su estado. En {{free_mode}} aceptado, el tema de LinkedIn se añade al momento y puedes **Deshacer**; en el modo normal pulsas **Añadir a pendientes** o **No**. Una memoria siempre espera tu **Guardar en memoria**. No hay acciones para publicar ni borrar; cambiar código se hace en {{free_mode}}. Con Auto, {{free_mode}} prefiere una conexión con herramientas aunque le quede poca cuota (te pregunta antes) en vez de pasar a Gemini sin avisar.

Cada acción pasa primero por DOBBY:

- **Libre tras aceptar el aviso:** listar, leer y buscar en carpetas locales concretas; cambios de texto reversibles con copia para Deshacer.
- **Prohibido siempre:** `data/` (chats, memorias y claves), `Projects/Respaldos`, `DOBBY-respaldo` y credenciales (`.ssh`, `.env`, `.codex`, `.claude`, `.gemini`, perfiles del navegador y similares).
- **Con confirmación:** comandos y web en Claude, cambios dudosos o de riesgo. Las dudas importantes también deben aclararse antes de actuar.

La pregunta aparece en el chat con el archivo, la diferencia exacta o el comando. Puedes pulsar **Permitir**, **No** o **No, y detener**; al leer otra carpeta también **Permitir leer esta carpeta en esta conversación**. Una pregunta sin responder en 15 minutos cuenta como No. **Detener**, junto al estado, corta la respuesta en cualquier momento.

Bajo la respuesta, **Acciones** lista lo que se hizo y lo que no, tal como lo registró DOBBY. **Deshacer los cambios de archivos** devuelve cada archivo cambiado en esa respuesta a como estaba; si un archivo cambió otra vez después, no lo toca y te avisa. Lo que hace un comando no se puede deshacer, por eso ves el comando completo antes de aprobarlo. En los comandos la protección de `data/` se hace por el texto del comando: léelo antes de aprobar.

El trabajo con herramientas usa el plan: los contenidos leídos cuentan como entrada. ChatGPT recibe fragmentos limitados, no todo el disco; el total de tokens depende del trabajo. **Ver la ficha que recibe** muestra el contexto de DOBBY sin consultar IA. Cambiar de chat vuelve a Normal; al reiniciar el servidor se renueva la aceptación. La recuperación de una respuesta ya terminada no vuelve a ejecutar cambios. Diseño y límites: [elfo-libre.md](elfo-libre.md). La continuidad desde las apps oficiales y el celular es un cambio separado, pendiente: [dirección de sincronización](continuidad-entre-apps.md).

## Respaldo, historial y GitHub

- **`respaldar-dobby.cmd`** copia el programa y una copia segura de la base a `DOBBY-respaldo` dentro de tu Google Drive (lo busca solo, o le indicas la carpeta la primera vez). Guarda las diez copias de datos más recientes y quita de la copia las claves de Reed, Adzuna y LinkedIn. La carpeta activa no se mueve ni se sincroniza.
- **`configurar-git.cmd`** crea el historial de cambios en la carpeta y guarda el estado actual. Vuelve a ejecutarlo cuando quieras guardar otro punto. `data/` queda fuera.
- **`subir-github.cmd`** revisa primero que no vaya nada privado (claves, correos, teléfonos, archivos de datos), te muestra lo que encuentre y sube el código a tu repositorio.

## Limpiar un mensaje antes de enviarlo

Está activado **Auto · revisar antes de enviar** en la configuración del mensaje. Se revisan mensajes de al menos 240 caracteres o con ciertas muletillas de introducción. Si hay un recorte conservador, verás ambas versiones: **Enviar versión limpia**, **Enviar original** o **Volver**. Escape y pulsar fuera vuelven sin enviar. Después se comprueba la cuota como siempre.

La revisión es local: no genera otra consulta de IA. Ajusta espacios de prosa e introducciones inequívocas, sin resumir ideas ni eliminar matices deliberadamente. Conserva el código y las citas reconocibles; los textos ambiguos se dejan tal como están. No modifica notas, archivos ni material de referencia. Puedes desactivarla desde el mismo cuadro de configuración.

Los cambios se cuentan en caracteres, sin garantizar un ahorro exacto de tokens o cuota. Si envías la propuesta, el chat muestra **Versión limpia enviada · ver original**. El original se guarda localmente para consultarlo y no se incluye en el contexto del modelo. [Detalles de funcionamiento](limpieza-mensajes.md).

## Entender los tokens y la cuota por acción

- **Entrada:** lo que se envió al modelo. Puede incluir tarea, datos, instrucciones, notas y mensajes anteriores.
- **Salida:** lo que generó el modelo.
- **Total:** el consumo informado para esa consulta. No sumes de nuevo los desgloses de caché o razonamiento al total.
- **DOBBY, últimos siete días:** suma de las consultas registradas por esta app durante ese período móvil. Si una consulta no informó tokens, se cuenta como desconocida.
- **Cuota restante, en Conexiones:** límite de la cuenta consultado al proveedor. No es el consumo de un mensaje concreto ni un límite exclusivo de DOBBY.

Debajo de los tokens aparece la **variación observada antes y después de esa acción**. Por ejemplo, «Esta acción · ≈1 % de cuota (7 días)» significa que el contador de siete días subió un punto porcentual entre ambas lecturas. No muestra el acumulado actual de la cuenta. Si se informan varios periodos, cada ventana conserva su diferencia y su nombre; sus porcentajes no se suman.

- Si los contadores son iguales, verás, por ejemplo, **Esta acción · cambio de cuota no detectable (7 días)**. No significa que la acción haya sido gratuita o haya gastado cero.
- Si todavía falta la lectura posterior, aparece **Esta acción · midiendo porcentaje de cuota…** o **Esta acción · porcentaje pendiente de actualizar**, sin sustituirla por el acumulado ni ocultar la respuesta.
- Si no se guardaron capturas, como en los mensajes antiguos, verás **Esta acción · porcentaje de cuota no medido**. No se reconstruye desde la cuota actual.
- Si faltan datos comparables, verás **Esta acción · porcentaje de cuota no disponible**. Un cambio de cuenta, de ventana o de su reinicio impide atribuir una diferencia comparable; una bajada del contador tampoco se interpreta como consumo negativo.

La ficha de configuración y uso conserva las lecturas crudas anteriores y posteriores, sus horas y la renovación de cada ventana. DOBBY comprueba que correspondan a la misma cuenta, fuente, contador, duración y reinicio antes de calcular el cambio. Los porcentajes acumulados actuales se consultan en **Conexiones**; el chat no añade una lectura actual como sustituto de las capturas de un mensaje antiguo.

La marca **≈** indica una aproximación del cambio compartido durante la consulta. Puede incluir otros usos simultáneos de la cuenta, retrasos en la actualización y la precisión o el redondeo del proveedor; no es un gasto exacto y aislado de ese mensaje. Consultar las lecturas no requiere generar otra respuesta del modelo. Los tokens no se convierten en porcentaje de cuota y un dato desconocido nunca se interpreta como cero.

## Qué ocurre al pulsar Enter

1. **La interfaz, en JavaScript**, recoge la tarea y las opciones que elegiste.
2. **El servidor, en Python**, valida el proyecto y las notas, resuelve las reglas de Auto y reúne el contexto necesario.
3. Con **Destino = Auto**, se consulta la cuota actual. Si queda menos del 10 % o es desconocida, decides en el aviso si enviar o conservar el borrador. Cuando el envío continúa, **el programa oficial de Codex** hace la consulta con tu sesión de ChatGPT y el modelo elegido.
4. **La respuesta** vuelve por esa conexión y aparece en la pantalla.
5. **La base local SQLite** guarda los mensajes, la configuración y el uso disponible.
6. **Chats** recupera esos registros para continuar o revisarlos después.

La memoria no se envía completa por defecto: Auto recupera las relevantes y respeta sus límites; las notas que fijas manualmente se añaden aparte. La continuidad utiliza mensajes recientes dentro de un límite de tamaño.

## Primera conversación

1. Deja Destino, Modelo y Esfuerzo en **Auto**.
2. Escribe una tarea pequeña, por ejemplo: «Dame tres ideas para organizar mis apuntes».
3. Pulsa **Enter**. Si aparece el aviso de cuota, decide si enviar ese mensaje o conservar el borrador. Cuando lo envíes, espera la respuesta en la misma pantalla.
4. Escribe «Desarrolla la segunda idea» para comprobar la continuidad.
5. Abre **Chats** para localizar esa conversación o pulsa **Nueva conversación** para empezar otra.

Esta prueba envía mensajes reales y guarda sus respuestas. Las cuotas son las del acceso utilizado. Si la petición falla, la app muestra el error; no lo reemplaza por una respuesta simulada.

### Lecturas y acciones desde 0.1.16

Acciones queda plegado por respuesta. Al abrirlo, cada fila muestra tipo, nombre corto y resultado; al pulsar la fila se ven ruta completa y el motivo registrado si falló. Una respuesta antigua sin motivo lo indica; no se deduce la causa a posteriori.

En {{free_mode}} de ChatGPT, los notebooks `.ipynb` se leen como celdas de texto/código y salidas textuales acotadas. Se omiten imágenes incrustadas y metadatos, sin ejecutar celdas. Sigue el límite de archivo de 8 MiB y la lectura por fragmentos. El lector PDF distingue dependencia ausente, cifrado, ausencia de texto y fallo de lectura. Si falta `pypdf` en el Python aislado, intenta el runtime incluido existente; no instala paquetes ni añade rutas arbitrarias al lector.
