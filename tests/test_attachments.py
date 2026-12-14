import base64
import hashlib
import io
import json
import tempfile
import unittest
import uuid
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from app import Handler
from test_chat import FakeProvider, FakeRpc, model
from workbench.attachments import AttachmentError, MAX_UPLOAD_BODY, fit_image, native_images, pdf_runtime
from workbench.chat import ChatError, ChatService
from workbench.codex_client import CodexClient
from workbench.core import Store


def image_bytes(format="PNG", color="red"):
    stream = io.BytesIO()
    Image.new("RGB", (3, 2), color).save(stream, format=format)
    return stream.getvalue()


def docx_bytes(text="Texto del documento"):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>' + text + '</w:t></w:r></w:p></w:body></w:document>')
    return stream.getvalue()


def pdf_bytes():
    stream = b"BT /F1 12 Tf 10 50 Td (Hello PDF fixture) Tj ET"
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 100] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>", b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"]
    result, offsets = b"%PDF-1.4\n", [0]
    for i, obj in enumerate(objects, 1):
        offsets.append(len(result))
        result += str(i).encode() + b" 0 obj\n" + obj + b"\nendobj\n"
    start = len(result)
    result += b"xref\n0 6\n0000000000 65535 f \n" + b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets[1:])
    return result + b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n" + str(start).encode() + b"\n%%EOF\n"


class AttachmentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.store = Store(Path(self.tmp.name) / "files.sqlite3")
        self.store.seed()
        self.provider = FakeProvider()
        self.chat = ChatService(self.store, self.provider)

    def tearDown(self):
        self.tmp.cleanup()

    def upload(self, name, data, project=1, mime="application/octet-stream"):
        return self.chat.attachments.upload({"project_id": project, "name": name, "mime_type": mime,
                                             "data_base64": base64.b64encode(data).decode()})

    def spec(self, **changes):
        value = {"id": str(uuid.uuid4()), "conversation_id": str(uuid.uuid4()), "project_id": 1,
                 "task": "Revisa los archivos adjuntos.", "provider": "Automático"}
        value.update(changes)
        return value

    def request(self, method, path, body=None, token=True):
        encoded = b"" if body is None else json.dumps(body).encode()
        headers = f"{method} {path} HTTP/1.0\r\nHost: 127.0.0.1:8765\r\nContent-Type: application/json\r\nContent-Length: {len(encoded)}\r\n"
        if token:
            headers += "X-Workbench-Token: test-token\r\n"
        class Socket:
            def __init__(self):
                self.output = bytearray()
            def makefile(self, *_):
                return io.BytesIO(headers.encode() + b"\r\n" + encoded)
            def sendall(self, value):
                self.output.extend(value)
        sock = Socket()
        Handler(sock, ("127.0.0.1", 1234), SimpleNamespace(server_address=("127.0.0.1", 8765)),
                store=self.store, csrf="test-token", chat=self.chat)
        header, data = bytes(sock.output).split(b"\r\n\r\n", 1)
        return int(header.split(b" ")[1]), header, data

    def test_upload_stages_project_scoped_bytes_without_any_provider_call(self):
        item = self.upload("notas.md", "Texto del archivo áéí".encode())
        self.assertEqual(item["kind"], "text")
        self.assertEqual(item["extraction"], "text")
        self.assertEqual(item["size"], len("Texto del archivo áéí".encode()))
        self.assertEqual(item["sha256"], hashlib.sha256("Texto del archivo áéí".encode()).hexdigest())
        self.assertNotIn("data", item)
        self.assertNotIn("path", item)
        self.assertNotIn("extracted_text", item)
        self.assertEqual(self.provider.calls, [])
        self.assertEqual((self.provider.config_reads, self.provider.quota_reads), (0, 0))
        with self.assertRaises(AttachmentError):
            self.chat.attachments.selected(2, [item["id"]])

    def test_png_jpeg_webp_are_validated_and_previewed_with_fixed_mime(self):
        for suffix, format, mime in (("png", "PNG", "image/png"), ("jpg", "JPEG", "image/jpeg"), ("webp", "WEBP", "image/webp")):
            with self.subTest(format=format):
                raw = image_bytes(format)
                item = self.upload("captura." + suffix, raw, mime="text/html")
                self.assertEqual(item["mime_type"], mime)
                self.assertEqual((item["width"], item["height"]), (3, 2))
                code, headers, data = self.request("GET", item["content_url"])
                self.assertEqual(code, 200)
                self.assertIn(("Content-Type: " + mime).encode(), headers)
                self.assertIn(b"X-Content-Type-Options: nosniff", headers)
                self.assertEqual(data, raw)
                self.assertEqual(self.request("GET", item["content_url"].replace("project_id=1", "project_id=2"))[0], 400)

    def test_unsafe_names_formats_corrupt_images_and_invalid_base64_are_rejected(self):
        for name, raw in (("../auth.json", b"bad"), ("C:\\auth.json", b"bad"), ("program.exe", b"MZ"),
                          ("fake.png", b"<script>alert(1)</script>"), ("wrong.jpg", image_bytes())):
            with self.subTest(name=name), self.assertRaises(AttachmentError):
                self.upload(name, raw)
        with self.assertRaises(AttachmentError):
            self.chat.attachments.upload({"project_id": 1, "name": "file.txt", "data_base64": "not valid base64!"})
        self.assertEqual(self.provider.calls, [])

    def test_file_count_byte_and_text_limits_are_enforced_without_generation(self):
        with patch("workbench.attachments.MAX_FILE_BYTES", 8), self.assertRaises(AttachmentError):
            self.upload("large.txt", b"123456789")
        first = self.upload("one.txt", b"123456")
        second = self.upload("two.txt", b"abcdef")
        with patch("workbench.attachments.MAX_BATCH_BYTES", 10), self.assertRaises(AttachmentError):
            self.chat.plan(self.spec(attachment_ids=[first["id"], second["id"]]))
        with patch("workbench.attachments.MAX_TOTAL_TEXT_CHARS", 10), self.assertRaises(AttachmentError):
            self.chat.plan(self.spec(attachment_ids=[first["id"], second["id"]]))
        with self.assertRaises(ValueError):
            self.chat.plan(self.spec(attachment_ids=[str(uuid.uuid4()) for _ in range(7)]))
        with self.assertRaises(AttachmentError):
            self.upload("long.txt", b"a" * 64001)
        self.assertEqual(self.provider.calls, [])

    def test_docx_text_extraction_is_local_and_does_not_follow_zip_paths(self):
        item = self.upload("informe.docx", docx_bytes())
        selected = self.chat.attachments.selected(1, [item["id"]])[0]
        self.assertEqual(selected["extracted_text"], "Texto del documento")
        self.assertEqual(item["extraction"], "docx_text")
        self.assertTrue(item["warnings"])
        with self.assertRaises(AttachmentError):
            self.upload("bad.docx", b"not a zip")
        self.assertEqual(self.provider.calls, [])

    @unittest.skipUnless(pdf_runtime(), "Optional local PDF parser runtime is unavailable")
    def test_pdf_text_is_extracted_with_the_available_local_parser(self):
        item = self.upload("informe.pdf", pdf_bytes())
        self.assertEqual(item["extraction"], "pdf_text")
        self.assertIn("Hello PDF fixture", self.chat.attachments.selected(1, [item["id"]])[0]["extracted_text"])
        self.assertTrue(item["warnings"])
        self.assertEqual(self.provider.calls, [])

    def test_selected_text_and_native_images_are_persisted_without_hidden_image_replay(self):
        text = self.upload("datos.csv", b"city,total\nHull,7\n")
        picture = self.upload("captura.png", image_bytes())
        unused = self.upload("no-elegido.txt", b"UNSELECTED_SECRET_MARKER")
        spec = self.spec(attachment_ids=[text["id"], picture["id"]])
        result = self.chat.send(spec)
        call = self.provider.calls[0]
        self.assertIn("Hull,7", call["prompt"])
        self.assertNotIn("UNSELECTED_SECRET_MARKER", call["prompt"])
        self.assertEqual(call["image_inputs"][0]["type"], "image")
        self.assertTrue(call["image_inputs"][0]["url"].startswith("data:image/png;base64,"))
        history = self.chat.history(1, spec["conversation_id"])
        self.assertEqual([item["id"] for item in history["items"][0]["attachments"]], [text["id"], picture["id"]])
        self.assertNotIn("data:image", json.dumps(history))
        self.assertEqual(self.chat.send(spec), result)
        with self.store.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_request_attachments").fetchone()[0], 2)
        self.chat.send(self.spec(conversation_id=spec["conversation_id"], task="Dame un resumen de lo anterior."))
        next_call = self.provider.calls[1]
        self.assertNotIn("image_inputs", next_call)
        self.assertIn("no se reenvían", next_call["history"][0]["content"])
        self.assertNotIn(unused["id"], json.dumps(next_call))

    def test_empty_attachment_list_preserves_legacy_request_hash_and_image_model_capability_is_required(self):
        spec = self.spec()
        self.assertEqual(self.chat._request(spec), self.chat._request({**spec, "attachment_ids": []}))
        self.assertNotIn("attachment_ids", self.chat._request(spec))
        first = self.chat.send(spec)
        self.assertEqual(self.chat.send({**spec, "attachment_ids": []}), first)
        picture = self.upload("captura.png", image_bytes())
        self.provider.input_modalities = ["text"]
        with self.assertRaises(ChatError) as caught:
            self.chat.plan(self.spec(attachment_ids=[picture["id"]]))
        self.assertEqual(caught.exception.payload["code"], "unsupported_attachment_modality")
        self.assertEqual(len(self.provider.calls), 1)

    def test_quota_confirmation_binds_selected_ids_and_actual_content(self):
        item = self.upload("nota.txt", b"Original")
        other = self.upload("otro.txt", b"Other")
        window = self.provider.quota_info["limits"]["buckets"][0]["primary"]
        window["remaining_percent"], window["used_percent"] = 9, 91
        spec = self.spec(attachment_ids=[item["id"]])
        token = self.chat.plan(spec)["confirmation_token"]
        with self.assertRaises(ChatError) as changed:
            self.chat.send({**spec, "attachment_ids": [other["id"]], "confirmation_token": token})
        self.assertEqual(changed.exception.payload["code"], "quota_confirmation_required")
        with self.store.connection() as db:
            db.execute("UPDATE attachments SET extracted_text='Edited content' WHERE id=?", (item["id"],))
        with self.assertRaises(ChatError) as changed:
            self.chat.send({**spec, "confirmation_token": token})
        self.assertEqual(changed.exception.payload["code"], "quota_confirmation_required")
        with self.store.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_requests").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM chat_request_attachments").fetchone()[0], 0)
        self.assertEqual(self.provider.calls, [])

    def test_file_only_review_has_stable_explicit_intent_and_other_projects_cannot_attach(self):
        item = self.upload("nota.txt", b"Selected file")
        result = self.chat.send(self.spec(task="", attachment_ids=[item["id"]]))
        self.assertEqual(result["mode"], "General")
        self.assertEqual(self.chat.history(1)["items"][0]["content"], "Revisa los archivos adjuntos.")
        with self.assertRaises(AttachmentError):
            self.chat.send(self.spec(project_id=2, attachment_ids=[item["id"]]))
        self.assertEqual(len(self.provider.calls), 1)

    def test_http_upload_has_csrf_larger_upload_budget_and_no_model_side_effect(self):
        body = {"project_id": 1, "name": "texto.txt", "mime_type": "text/plain", "data_base64": base64.b64encode(("🙂" * 60000).encode()).decode()}
        self.assertGreater(len(json.dumps(body)), 262144)
        self.assertEqual(self.request("POST", "/api/attachments", body, token=False)[0], 403)
        code, _, result = self.request("POST", "/api/attachments", body)
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(result)["item"]["text_characters"], 60000)
        too_large = {**body, "data_base64": "A" * MAX_UPLOAD_BODY}
        self.assertEqual(self.request("POST", "/api/attachments", too_large)[0], 413)
        self.assertEqual(self.provider.calls, [])


class NativeImagePreparationTests(unittest.TestCase):
    def test_small_images_pass_untouched_and_only_validated_data_urls_are_read(self):
        for format, mime in (("PNG", "image/png"), ("JPEG", "image/jpeg"), ("WEBP", "image/webp")):
            raw = image_bytes(format)
            self.assertEqual(native_images([{"type": "image", "url": "data:" + mime + ";base64," + base64.b64encode(raw).decode()}]), [(mime, raw)])
        self.assertEqual(native_images(None), [])
        self.assertEqual(native_images([]), [])
        for inputs in ("x", [{"type": "image", "url": "file:///C:/x.png"}], [{"type": "text", "url": "data:image/png;base64,AAAA"}],
                       [{"type": "image", "url": "data:image/png;base64,"}]):
            with self.assertRaises(AttachmentError):
                native_images(inputs)

    def test_oversized_pictures_are_reduced_keeping_orientation_and_transparency_safe(self):
        stream = io.BytesIO()
        Image.new("RGB", (4000, 1000), "navy").save(stream, format="JPEG")
        data, mime = fit_image(stream.getvalue(), "image/jpeg")
        with Image.open(io.BytesIO(data)) as reduced:
            self.assertEqual((reduced.size, mime), ((2576, 644), "image/jpeg"))
        rotated, exif = io.BytesIO(), Image.Exif()
        exif[0x0112] = 6  # The camera held sideways: viewers rotate it a quarter turn.
        Image.new("RGB", (3000, 1500), "navy").save(rotated, format="JPEG", exif=exif)
        data, _ = fit_image(rotated.getvalue(), "image/jpeg")
        with Image.open(io.BytesIO(data)) as reduced:
            self.assertEqual(reduced.size, (1288, 2576))
        clear = io.BytesIO()
        Image.effect_noise((1600, 1600), 90).convert("RGBA").save(clear, format="PNG")
        data, mime = fit_image(clear.getvalue(), "image/png", max_bytes=400_000)
        self.assertLessEqual(len(data), 400_000)
        with Image.open(io.BytesIO(data)) as reduced:
            self.assertEqual((mime, reduced.mode), ("image/jpeg", "RGB"))
        with self.assertRaises(AttachmentError):
            fit_image(clear.getvalue(), "image/png", max_bytes=200)


class NativeImageProtocolTests(unittest.TestCase):
    def test_missing_modality_field_does_not_invent_vision_or_substitute_a_model(self):
        unknown = model("gpt-6.1-sol", default=True)
        unknown.pop("inputModalities")
        vision = model("gpt-6-sol")
        vision["inputModalities"] = ["text", "image"]
        rpc = FakeRpc(models=[unknown, vision])
        client = CodexClient(Path(__file__).parent / "unused-runtime", transport_factory=lambda: rpc)
        config = client.config()
        self.assertEqual(config["default_model"], "gpt-6.1-sol")
        self.assertEqual(config["models"][0]["input_modalities"], ["text"])
        image = {"type": "image", "url": "data:image/png;base64," + base64.b64encode(image_bytes()).decode()}
        with self.assertRaises(ChatError) as caught:
            client.complete("Describe esta captura.", [], image_inputs=[image])
        self.assertEqual(caught.exception.status, 400)
        self.assertNotIn("thread/start", [method for method, _ in rpc.calls])
        self.assertNotIn("turn/start", [method for method, _ in rpc.calls])

    def test_native_image_input_uses_data_url_with_the_environment_still_disabled(self):
        vision = model("gpt-6.1-sol", default=True)
        vision["inputModalities"] = ["text", "image"]
        rpc = FakeRpc(models=[vision])
        client = CodexClient(Path(__file__).parent / "unused-runtime", transport_factory=lambda: rpc)
        image = {"type": "image", "url": "data:image/png;base64," + base64.b64encode(image_bytes()).decode()}
        result = client.complete("Describe esta captura.", [], image_inputs=[image])
        self.assertEqual(result["answer"], "OK")
        thread = next(params for method, params in rpc.calls if method == "thread/start")
        turn = next(params for method, params in rpc.calls if method == "turn/start")
        self.assertEqual(thread["environments"], [])
        self.assertEqual(turn["environments"], [])
        self.assertEqual(turn["sandboxPolicy"]["type"], "readOnly")
        self.assertEqual(turn["input"][1], image)
        self.assertNotIn("path", turn["input"][1])

    def test_text_only_model_and_external_or_local_paths_never_start_a_turn(self):
        image = {"type": "image", "url": "data:image/png;base64," + base64.b64encode(image_bytes()).decode()}
        for inputs in ([image], [{"type": "image", "url": "https://example.com/image.png"}], [{"type": "localImage", "path": "C:\\private.png"}]):
            with self.subTest(inputs_kind=inputs[0]["type"]):
                rpc = FakeRpc()
                client = CodexClient(Path(__file__).parent / "unused-runtime", transport_factory=lambda: rpc)
                with self.assertRaises(ChatError):
                    client.complete("Describe esta captura.", [], image_inputs=inputs)
                self.assertNotIn("turn/start", [method for method, _ in rpc.calls])


if __name__ == "__main__":
    unittest.main()
