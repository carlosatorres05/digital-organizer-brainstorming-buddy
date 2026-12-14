# Configuración inicial, nombres y conexiones (0.1.100)

## Para quién es
- Para quien instala DOBBY desde cero (la versión pública). Al abrirlo por primera vez sale una pantalla de 4 pasos: **Tú**, **Nombres**, **Tus IA** y **Listo**.
- Una instalación que ya tiene chats no ve esa pantalla. Sigue con sus nombres: el de `data/empleo/perfil.json` y «{{free_mode}}».

## Nombres
- Son tres: tu nombre, el del asistente (DOBBY por defecto) y el del modo libre, en el que las IA pueden cambiar archivos de tu computadora pidiendo permiso.
- Se cambian en **Ajustes → Dobby → Nombres**. Recarga la página (F5) para verlos en todas partes.
- **Cómo funciona:** los textos de DOBBY pueden llevar `{{owner}}`, `{{assistant}}` y `{{free_mode}}`. El servidor pone ahí los nombres elegidos:
  - en todo lo que manda a la página (`Handler.reply`);
  - en lo que manda a cada IA (`identity.Named`).
- Los nombres se guardan en la tabla `identity` de la base local.

## Cómo se conecta cada IA
Están en **Ajustes → Conexiones → Cómo se conecta** y en el paso «Tus IA».

| Opción | Qué usa | Cuesta |
|---|---|---|
| Con tu cuenta | El programa oficial: Codex (ChatGPT), Claude Code o Antigravity CLI (Gemini) | Lo incluye tu plan |
| Con clave de API | Una clave de OpenAI, Anthropic o Google | Google: gratis con límite diario. OpenAI y Anthropic: se cobra cada mensaje a tu cuenta |
| Apagada | Nada | — |

- **La clave:**
  - Se pega en la pantalla y se guarda **solo** si «Probar conexión» funcionó con esa misma clave. Probar solo pide la lista de modelos: no manda mensajes ni gasta.
  - Vive solo en el archivo `.env` de la carpeta de DOBBY, que nunca se sube a GitHub. La página solo ve sus últimos 4 caracteres.
  - Las IA no pueden leer `.env`: {{free_mode}} lo tiene prohibido.
  - Las variables son `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` y `GEMINI_API_KEY`.
- **Con clave solo hay texto:** no hay búsqueda web, imágenes ni herramientas del modo libre. Esas vienen con los programas oficiales.
- **Cambiar de opción** cambia la conexión al momento, sin reiniciar DOBBY.

## Probarlo sin tocar tus datos
```
python tests/preview_setup.py
```
Abre http://127.0.0.1:8768/. Usa una base y un `.env` temporales.
