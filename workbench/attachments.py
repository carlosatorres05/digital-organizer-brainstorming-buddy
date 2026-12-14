"""Local, project-scoped attachments. Uploading never invokes a model."""
from __future__ import annotations

import base64
import binascii
import hashlib
import importlib.util
import io
import json
import re
import subprocess
import sys
import uuid
import warnings
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from workbench.core import now

MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_UPLOAD_BODY = 12 * 1024 * 1024
MAX_ATTACHMENTS = 6
MAX_BATCH_BYTES = 16 * 1024 * 1024
MAX_TEXT_CHARS = 64000
MAX_TOTAL_TEXT_CHARS = 120000
IMAGE_TYPES = {".png": ("PNG", "image/png"), ".jpg": ("JPEG", "image/jpeg"), ".jpeg": ("JPEG", "image/jpeg"), ".webp": ("WEBP", "image/webp")}
TEXT_TYPES = {".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".jsonl", ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".html", ".css", ".xml", ".yaml", ".yml", ".sql", ".log", ".toml", ".ini", ".tex"}


class AttachmentError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def attachment_id(value):
    if not isinstance(value, str):
        raise AttachmentError("El identificador del adjunto no es válido.")
    try:
        parsed = str(uuid.UUID(value))
    except (ValueError, AttributeError):
        raise AttachmentError("El identificador del adjunto no es válido.") from None
    if parsed != value.lower():
        raise AttachmentError("El identificador del adjunto no es válido.")
    return parsed


def public_attachment(value):
    value = dict(value)
    item = {key: value.get(key) for key in ("id", "project_id", "name", "mime_type", "kind", "size", "sha256", "text_characters", "extraction", "created_at", "width", "height")}
    warning_list = value.get("warnings", [])
    if isinstance(warning_list, str):
        try:
            warning_list = json.loads(warning_list)
        except ValueError:
            warning_list = []
    item["warnings"] = [warning for warning in warning_list if isinstance(warning, str)] if isinstance(warning_list, list) else []
    if item["kind"] == "image" and isinstance(item["project_id"], int):
        item["content_url"] = f"/api/attachments/{attachment_id(item['id'])}/content?project_id={item['project_id']}"
    return item


def pdf_runtime():
    if importlib.util.find_spec("pypdf"):
        return sys.executable
    bundled = Path.home() / ".cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe"
    return str(bundled) if bundled.is_file() else None


PDF_EXTRACTOR = r'''
import io,json,logging,sys
logging.getLogger("pypdf").setLevel(logging.ERROR)
try:
    from pypdf import PdfReader
except ImportError:
    print(json.dumps({"error":"dependency"})); sys.exit(0)
try:
    reader=PdfReader(io.BytesIO(sys.stdin.buffer.read(8388609)), strict=False)
    if reader.is_encrypted:
        print(json.dumps({"error":"encrypted"})); sys.exit(0)
    if len(reader.pages)>100:
        print(json.dumps({"error":"too_large"})); sys.exit(0)
    parts=[]; count=0
    for page in reader.pages:
        text=page.extract_text() or ""
        count+=len(text)+(2 if parts else 0)
        if count>64000:
            print(json.dumps({"error":"too_large"})); sys.exit(0)
        parts.append(text)
    text="\n\n".join(parts).strip()
    print(json.dumps({"text":text} if text else {"error":"no_text"}))
except Exception:
    print(json.dumps({"error":"parse"}))
'''


def extract_pdf(data):
    runtime = pdf_runtime()
    if runtime is None:
        raise AttachmentError("El lector de PDF no está disponible en este equipo. Puedes adjuntar el texto como .txt.")
    try:
        result = subprocess.run([runtime, "-I", "-B", "-c", PDF_EXTRACTOR], input=data, capture_output=True,
                                timeout=10, shell=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        parsed = json.loads(result.stdout.decode("utf-8"))
        if isinstance(parsed,dict) and parsed.get("error")=="dependency":
            bundled=Path.home()/".cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe"
            if bundled.is_file() and str(bundled)!=str(runtime):
                result=subprocess.run([str(bundled),"-I","-B","-c",PDF_EXTRACTOR],input=data,capture_output=True,
                                      timeout=10,shell=False,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
                parsed=json.loads(result.stdout.decode("utf-8"))
    except (OSError, ValueError, subprocess.TimeoutExpired):
        raise AttachmentError("No se pudo extraer el texto del PDF dentro del límite de lectura.") from None
    if not isinstance(parsed,dict):
        raise AttachmentError("El lector de PDF no devolvió un resultado válido.")
    if parsed.get("error"):
        messages = {"encrypted": "El PDF está cifrado. Adjunta una copia sin contraseña.",
                    "too_large": "El PDF supera 100 páginas o 64.000 caracteres de texto. Adjunta una sección más pequeña.",
                    "no_text": "El PDF no contiene texto extraíble. Puedes adjuntar las páginas necesarias como imágenes.",
                    "parse": "No se pudo leer este PDF. Comprueba el archivo o exporta su texto.",
                    "dependency":"El lector aislado de PDF no encuentra pypdf. Revisa la instalación del lector; este error no indica que el PDF esté dañado."}
        raise AttachmentError(messages.get(parsed["error"], messages["parse"]))
    return parsed["text"]


def extract_docx(data):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            members = archive.infolist()
            if len(members) > 5000 or sum(member.file_size for member in members) > 64 * 1024 * 1024:
                raise AttachmentError("El documento DOCX supera el límite de contenido descomprimido.")
            entry = archive.getinfo("word/document.xml")
            if entry.file_size > 2 * 1024 * 1024:
                raise AttachmentError("El texto del DOCX es demasiado grande. Adjunta una sección más pequeña.")
            xml = archive.read(entry)
        if b"<!DOCTYPE" in xml.upper() or b"<!ENTITY" in xml.upper():
            raise AttachmentError("Este DOCX contiene declaraciones XML no admitidas.")
        root = ElementTree.fromstring(xml)
        ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        return "\n".join("".join(node.text or "" for node in paragraph.iter(ns + "t")) for paragraph in root.iter(ns + "p")).strip()
    except AttachmentError:
        raise
    except Exception:
        raise AttachmentError("No se pudo leer este documento DOCX.") from None


def read_document(suffix, data):
    """The text of a document or code file: (text, mime type, how it was read, warnings).

    Shared by the attachments of a message and the files of a project (0.1.68), so both accept the same formats.
    """
    mime, warning_list = "text/plain", []
    if suffix in TEXT_TYPES:
        try:
            text = data.decode("utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")
        except UnicodeError:
            raise AttachmentError("El archivo de texto debe usar UTF-8 o UTF-16 con BOM.") from None
        if "\x00" in text:
            raise AttachmentError("El archivo parece binario, no texto compatible.")
        extraction = "text"
    elif suffix == ".pdf":
        text, mime, extraction = extract_pdf(data), "application/pdf", "pdf_text"
        warning_list = ["Se adjunta el texto del PDF; sus imágenes y páginas escaneadas no se envían como imágenes."]
    elif suffix == ".docx":
        text, mime, extraction = extract_docx(data), "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "docx_text"
        warning_list = ["Se adjunta el texto del documento; imágenes y formato no se incluyen."]
    else:
        raise AttachmentError("Formato no compatible. Usa PNG, JPEG, WebP, PDF con texto, DOCX o archivos de texto/código.")
    if not text.strip() or len(text) > MAX_TEXT_CHARS:
        raise AttachmentError("El archivo no contiene texto útil o supera 64.000 caracteres. Adjunta una sección más pequeña.")
    return text, mime, extraction, warning_list


class AttachmentStore:
    def __init__(self, store):
        self.store = store
        with store.connection() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS attachments (
                id TEXT PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id), name TEXT NOT NULL,
                mime_type TEXT NOT NULL, kind TEXT NOT NULL, size INTEGER NOT NULL, sha256 TEXT NOT NULL,
                data BLOB NOT NULL, extracted_text TEXT, extraction TEXT NOT NULL, warnings TEXT NOT NULL,
                width INTEGER, height INTEGER, created_at TEXT NOT NULL
            )""")

    def upload(self, request):
        project = request.get("project_id")
        if type(project) is not int:
            raise AttachmentError("El proyecto del adjunto no es válido.")
        self.store.project(project)
        name, encoded = request.get("name"), request.get("data_base64")
        if not isinstance(name, str) or not name.strip() or len(name) > 180 or re.search(r"[\\/:\x00-\x1f]", name):
            raise AttachmentError("El nombre del archivo no es válido.")
        if not isinstance(encoded, str):
            raise AttachmentError("Faltan los datos del archivo en base64.")
        if len(encoded) > ((MAX_FILE_BYTES + 2) // 3) * 4:
            raise AttachmentError("Cada adjunto puede ocupar como máximo 8 MiB.", 413)
        try:
            data = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error):
            raise AttachmentError("Los datos del archivo no son base64 válido.") from None
        if not data or len(data) > MAX_FILE_BYTES:
            raise AttachmentError("El archivo está vacío o supera el límite de 8 MiB.", 413)
        suffix = Path(name.strip()).suffix.lower()
        width = height = None
        warning_list = []
        if suffix in IMAGE_TYPES:
            try:
                from PIL import Image
                with warnings.catch_warnings():
                    warnings.simplefilter("error", Image.DecompressionBombWarning)
                    with Image.open(io.BytesIO(data)) as image:
                        width, height = image.size
                        if image.format != IMAGE_TYPES[suffix][0] or width * height > 25000000 or max(width, height) > 16384 or getattr(image, "n_frames", 1) != 1:
                            raise AttachmentError("La imagen debe ser PNG/JPEG/WebP estática y no superar 25 megapíxeles.")
                        image.load()
            except AttachmentError:
                raise
            except Exception:
                raise AttachmentError("La imagen está dañada, su formato no coincide o no puede leerse.") from None
            kind, mime, text, extraction = "image", IMAGE_TYPES[suffix][1], None, "native_image"
        else:
            kind = "text"
            text, mime, extraction, warning_list = read_document(suffix, data)
        item = {"id": str(uuid.uuid4()), "project_id": project, "name": name.strip(), "mime_type": mime, "kind": kind,
                "size": len(data), "sha256": hashlib.sha256(data).hexdigest(), "text_characters": len(text) if text is not None else None,
                "extraction": extraction, "warnings": warning_list, "width": width, "height": height, "created_at": now()}
        with self.store.connection() as db:
            db.execute("INSERT INTO attachments VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (item["id"], project, item["name"], mime, kind, len(data), item["sha256"], data, text, extraction,
                        json.dumps(warning_list, ensure_ascii=False), width, height, item["created_at"]))
        return public_attachment(item)

    def selected(self, project_id, ids):
        if len(ids) > MAX_ATTACHMENTS:
            raise AttachmentError("Puedes incluir como máximo 6 adjuntos por mensaje.")
        result = []
        with self.store.connection() as db:
            for value in ids:
                row = db.execute("SELECT * FROM attachments WHERE id=? AND project_id=?", (attachment_id(value), project_id)).fetchone()
                if row is None:
                    raise AttachmentError("El adjunto no existe en este proyecto. Vuelve a adjuntarlo.")
                item = dict(row)
                if hashlib.sha256(item["data"]).hexdigest() != item["sha256"]:
                    raise AttachmentError("El contenido guardado de un adjunto cambió. Vuelve a adjuntar el archivo.")
                item["text_characters"] = len(item["extracted_text"]) if item["extracted_text"] is not None else None
                result.append(item)
        if sum(item["size"] for item in result) > MAX_BATCH_BYTES or sum(item["text_characters"] or 0 for item in result) > MAX_TOTAL_TEXT_CHARS:
            raise AttachmentError("Los adjuntos del mensaje superan 16 MiB o 120.000 caracteres de texto. Retira archivos o usa secciones más pequeñas.")
        return result

    def image_content(self, project_id, value):
        items = self.selected(project_id, [value])
        item = items[0]
        if item["kind"] != "image":
            raise AttachmentError("Solo las imágenes tienen vista previa.")
        return item["data"], item["mime_type"]


def image_inputs(items):
    return [{"type": "image", "url": "data:" + item["mime_type"] + ";base64," + base64.b64encode(item["data"]).decode("ascii")}
            for item in items if item["kind"] == "image"]


# Claude rejects pictures over 5 MB once encoded, and a prompt travels as one line to the
# official programs. Larger pictures are reduced; the models scale them down anyway.
MAX_NATIVE_IMAGE_BYTES = 3_500_000
MAX_NATIVE_IMAGE_SIDE = 2576
NATIVE_IMAGE_MIMES = {mime: format for format, mime in IMAGE_TYPES.values()}


def fit_image(data, mime, max_bytes=MAX_NATIVE_IMAGE_BYTES, max_side=MAX_NATIVE_IMAGE_SIDE):
    """Return the picture untouched when it is small enough, or a reduced copy."""
    try:
        from PIL import Image, ImageOps
    except ImportError:
        if len(data) <= max_bytes:
            return data, mime
        raise AttachmentError("La imagen es demasiado grande para esta conexión y falta Pillow para reducirla. Adjunta una versión más pequeña.") from None
    try:
        with Image.open(io.BytesIO(data)) as source:
            if len(data) <= max_bytes and max(source.size) <= max_side:
                return data, mime
            image = ImageOps.exif_transpose(source)  # A re-encoded photo would lose its rotation mark.
            image.load()
        scale = min(1, max_side / max(image.size))
        for _ in range(5):
            size = tuple(max(1, round(side * scale)) for side in image.size)
            copy = image.resize(size, Image.LANCZOS) if size != image.size else image
            for target in dict.fromkeys((mime, "image/jpeg")):
                picture, buffer = copy, io.BytesIO()
                if target == "image/jpeg" and picture.mode != "RGB":
                    # JPEG has no transparency: place the picture on white first.
                    picture = picture.convert("RGBA")
                    flat = Image.new("RGB", picture.size, "white")
                    flat.paste(picture, mask=picture.getchannel("A"))
                    picture = flat
                options = {"optimize": True} if target == "image/png" else {"quality": 86}
                picture.save(buffer, format=NATIVE_IMAGE_MIMES[target], **options)
                if buffer.tell() <= max_bytes:
                    return buffer.getvalue(), target
            scale *= 0.75
    except AttachmentError:
        raise
    except Exception:
        raise AttachmentError("No se pudo preparar la imagen para esta conexión. Adjunta una versión más pequeña.") from None
    raise AttachmentError("La imagen sigue siendo demasiado grande después de reducirla. Adjunta una versión más pequeña.")


def native_images(inputs):
    """Check the images DOBBY prepared for a message and return (mime type, bytes) pairs.

    Only the data URLs built by image_inputs are accepted: no web addresses or local paths.
    """
    if inputs is None:
        return []
    if not isinstance(inputs, list) or len(inputs) > MAX_ATTACHMENTS:
        raise AttachmentError("La selección de imágenes no es válida.")
    result, total = [], 0
    for item in inputs:
        url = item.get("url") if isinstance(item, dict) else None
        mime = next((value for value in NATIVE_IMAGE_MIMES if isinstance(url, str) and url.startswith("data:" + value + ";base64,")), None)
        if mime is None or item.get("type") != "image":
            raise AttachmentError("Solo se admiten imágenes PNG, JPEG o WebP validadas por DOBBY.")
        try:
            data = base64.b64decode(url.split(",", 1)[1], validate=True)
        except (ValueError, binascii.Error):
            raise AttachmentError("Los datos de una imagen adjunta no son válidos.") from None
        total += len(data)
        if not data or len(data) > MAX_FILE_BYTES or total > MAX_BATCH_BYTES:
            raise AttachmentError("Los datos de una imagen adjunta no son válidos o superan el límite.")
        data, mime = fit_image(data, mime)
        result.append((mime, data))
    return result
