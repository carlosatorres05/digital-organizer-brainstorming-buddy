"""Publicaciones con fotos, sin internet ni cuentas: todo vive en tests/ temporal."""
import base64
import io
import json
from datetime import timedelta
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from app import Handler
from test_workbench import MemorySocket
from urllib import parse

from PIL import Image

import test_jobs
from test_jobs import FakeWeb, Writer
from workbench import jobs, linkedin_media
from workbench.core import Store


def png():
    out = io.BytesIO()
    Image.new("RGB", (16, 12), "#111111").save(out, format="PNG")
    return out.getvalue()


class PhotoWeb(FakeWeb):
    def __init__(self):
        super().__init__()
        self.upload_url = "https://www.linkedin.com/dms-uploads/PRIVATE_RESOURCE/v2/image/part/opaque:variant/segment/0?signature=PRIVATE"
        self.upload_status, self.register_count = 201, 0
        self.registration_status, self.registration_body = 200, None

    def __call__(self, url, headers=None, data=None, method="GET", **kwargs):
        if url.endswith("assets?action=registerUpload"):
            self.requests.append((method, url, headers, data))
            self.register_count += 1
            return self.registration_status, {}, self.registration_body if self.registration_body is not None else json.dumps({"value": {
                "asset": "urn:li:digitalmediaAsset:test" + str(self.register_count),
                "uploadMechanism": {"com.linkedin.digitalmedia.uploading.MediaUploadHttpRequest": {"uploadUrl": self.upload_url}}
            }}).encode()
        if url == self.upload_url and method == "PUT":
            self.requests.append((method, url, headers, data))
            return self.upload_status, {}, b""
        return super().__call__(url, headers=headers, data=data, method=method, **kwargs)


class LinkedInMediaTests(unittest.TestCase):
    setUp = test_jobs.JobTests.setUp

    def post(self):
        self.chat.providers["Gemini"] = Writer("Gemini")
        return self.jobs.draft("linkedin_post", project_id="plc")

    def connect(self):
        self.web = PhotoWeb()
        self.jobs.fetch = self.web
        self.jobs.save_keys({"linkedin_client_id": "CID", "linkedin_client_secret": "FAKE"})
        redirect = "http://localhost:8765/api/linkedin/callback"
        url = self.jobs.linkedin_auth_url(redirect)
        state = dict(parse.parse_qsl(parse.urlsplit(url).query))["state"]
        self.jobs.linkedin_callback("fake", state, redirect)
        self.web.requests.clear()

    def add(self, draft, name="tractor.png", content=None):
        return linkedin_media.add_photo(self.store, {"draft_id": draft["id"], "name": name,
                "data_base64": base64.b64encode(content or png()).decode()}, self.jobs._now())

    def test_photos_are_local_with_preview_and_never_sent_to_a_writer(self):
        draft = self.post()
        image = self.add(draft)
        self.assertEqual(self.web.requests, [])
        public = self.jobs.state()["drafts"][0]
        self.assertEqual(public["project_id"], "plc")
        self.assertEqual(public["images"][0]["content_url"], "/api/jobs/photos/" + image["id"])
        self.assertNotIn("data_base64", json.dumps(public))
        self.assertEqual(linkedin_media.photo_content(self.store, image["id"]), ("image/png", png()))
        self.assertNotIn("tractor.png", self.chat.providers["Gemini"].prompts[0])

    def test_cancel_and_stale_photo_confirmation_do_not_contact_linkedin(self):
        self.connect()
        draft = self.post()
        image = self.add(draft)
        for confirmed, ids in ((False, [image["id"]]), (True, []), (True, ["a-different-photo"]), (True, None)):
            with self.subTest(confirmed=confirmed, ids=ids), self.assertRaises(jobs.JobError):
                self.jobs.linkedin_publish(draft["id"], "English\n\nEspañol", confirmed, ids)
        self.assertEqual(self.web.requests, [])

    def test_confirmed_photo_post_registers_uploads_then_publishes_exact_photos(self):
        self.connect()
        draft = self.post()
        images = [self.add(draft, name) for name in ("tractor.png", "control.png")]
        self.jobs.linkedin_publish(draft["id"], "Reviewed English\n\nEspañol revisado", True, [image["id"] for image in images])
        self.assertEqual([r[0] for r in self.web.requests], ["POST", "PUT", "POST", "PUT", "POST"])
        self.assertEqual(self.web.requests[1][3], png())
        share = self.web.posted["specificContent"]["com.linkedin.ugc.ShareContent"]
        self.assertEqual(share["shareMediaCategory"], "IMAGE")
        self.assertEqual([item["media"] for item in share["media"]], ["urn:li:digitalmediaAsset:test1", "urn:li:digitalmediaAsset:test2"])
        self.assertEqual(share["shareCommentary"]["text"], "Reviewed English\n\nEspañol revisado")
        with self.assertRaises(ValueError):
            self.add(draft)
        with self.assertRaises(ValueError):
            linkedin_media.remove_photo(self.store, draft["id"], images[0]["id"])

    def test_upload_failure_stops_before_post_and_can_be_retried(self):
        self.connect()
        draft = self.post()
        photo = self.add(draft)
        self.web.upload_status = 500
        with self.assertRaises(jobs.JobError) as caught:
            self.jobs.linkedin_publish(draft["id"], "Reviewed", True, [photo["id"]])
        self.assertNotIn("PRIVATE", str(caught.exception))
        self.assertIsNone(self.web.posted)
        self.assertFalse(self.jobs.state()["drafts"][0]["publish_state"])
        self.web.upload_status = 201
        self.assertTrue(self.jobs.linkedin_publish(draft["id"], "Reviewed", True, [photo["id"]])["published"])

    def test_upload_destinations_cannot_receive_authorization_outside_linkedin(self):
        self.connect()
        draft = self.post()
        photo = self.add(draft)
        for url in ("https://evil.example/mediaUpload/x", "http://api.linkedin.com/mediaUpload/x",
                    "https://api.linkedin.com.evil.example/mediaUpload/x", "https://api.linkedin.com@evil.example/mediaUpload/x",
                    "https://api.linkedin.com/not-upload/x", "https://www.linkedin.com.evil.example/dms-uploads/id/feedshare-uploadedImage/0",
                    "https://www.linkedin.com@evil.example/dms-uploads/id/feedshare-uploadedImage/0",
                    "https://www.linkedin.com:444/dms-uploads/id/feedshare-uploadedImage/0", "https://www.linkedin.com/feed/",
                    "https://www.linkedin.com/dms-uploads/id/../feedshare-uploadedImage/0",
                    "https://api.linkedin.com/mediaUpload/id/../feedshare-uploadedImage/0",
                    "https://www.linkedin.com/dms-uploads/id/feedshare-uploadedImage/0#private",
                    "https://www.linkedin.com/dms-uploads/id/feedshare-uploadedImage/0\n?secret=value"):
            self.web.upload_url = url
            self.web.requests.clear()
            with self.subTest(url=url), self.assertRaises(jobs.JobError):
                self.jobs.linkedin_publish(draft["id"], "Reviewed", True, [photo["id"]])
            self.assertEqual(len(self.web.requests), 1)
            self.assertIsNone(self.web.posted)

    def test_documented_dms_url_uploads_original_photo_synchronously(self):
        self.connect();draft=self.post();photo=self.add(draft)
        url="https://www.linkedin.com/dms-uploads/C5622AQHdBDflPp0pEg/feedshare-uploadedImage/0?ca=vector_feedshare&sync=1&ut=PRIVATE-SIGNED"
        self.web.upload_url=url
        self.jobs.linkedin_publish(draft['id'],'Reviewed',True,[photo['id']])
        self.assertEqual([row[0] for row in self.web.requests],['POST','PUT','POST'])
        registration=json.loads(self.web.requests[0][3])['registerUploadRequest']
        self.assertEqual(registration['supportedUploadMechanism'],['SYNCHRONOUS_UPLOAD'])
        self.assertEqual(self.web.requests[1][1],url);self.assertEqual(self.web.requests[1][3],png())
        self.assertEqual(self.web.requests[1][2]['Content-Type'],'image/png')

    def test_share_api_full_path_is_uploaded_with_signed_query_unchanged(self):
        self.connect();draft=self.post();photo=self.add(draft)
        url='https://api.linkedin.com/mediaUpload/C5522AQGTYER3k3ByHQ/feedshare-uploadedImage/0?signature=PRIVATE'
        self.web.upload_url=url
        self.assertTrue(self.jobs.linkedin_publish(draft['id'],'Reviewed',True,[photo['id']])['published'])
        self.assertEqual(self.web.requests[1][1],url)
        self.assertEqual(self.web.requests[1][3],png())
        self.assertEqual([r[0] for r in self.web.requests],['POST','PUT','POST'])

    def test_legacy_short_path_still_uploads_and_unknown_shape_stays_private(self):
        self.connect();draft=self.post();photo=self.add(draft)
        self.web.upload_url='https://api.linkedin.com/mediaUpload/legacy?ut=PRIVATE'
        self.assertTrue(self.jobs.linkedin_publish(draft['id'],'Reviewed',True,[photo['id']])['published'])
        shape=jobs.linkedin_upload_shape('https://api.linkedin.com/mediaUpload/PRIVATE_RESOURCE/PRIVATE_TYPE/0?ut=SECRET')
        self.assertEqual(shape,'API de LinkedIn; mediaUpload; 4 tramos')
        self.assertNotIn('PRIVATE',shape);self.assertNotIn('SECRET',shape)
        self.assertEqual(jobs.linkedin_upload_shape('https://PRIVATE.invalid/PRIVATE?secret=SECRET'),'servidor no permitido; otra ruta; 1 tramos')

    def test_documented_uploaded_image_variant_is_accepted_without_broadening_hosts(self):
        self.assertFalse(jobs.linkedin_upload_url('https://www.linkedin.com/dms-uploads-other/C4E10AQ/uploaded-image/0'))
        self.connect();draft=self.post();photo=self.add(draft)
        self.web.upload_url='https://www.linkedin.com/dms-uploads/C4E10AQ/uploaded-image/0?ut=PRIVATE'
        self.assertTrue(self.jobs.linkedin_publish(draft['id'],'Reviewed',True,[photo['id']])['published'])

    def test_eight_segment_dms_route_uploads_three_photos_without_rewriting_signed_url(self):
        self.connect();draft=self.post()
        photos=[self.add(draft,name) for name in ('prototype.png','assembly.png','simulation.png')]
        url=self.web.upload_url+'&ut=PRIVATE%2B%2f%3D&key=one&key=two'
        self.web.upload_url=url
        self.assertEqual(jobs.linkedin_upload_shape(url),'www de LinkedIn; dms-uploads; 8 tramos')
        self.assertTrue(self.jobs.linkedin_publish(draft['id'],'Reviewed',True,[p['id'] for p in photos])['published'])
        self.assertEqual([r[0] for r in self.web.requests],['POST','PUT','POST','PUT','POST','PUT','POST'])
        uploads=[row for row in self.web.requests if row[0]=='PUT']
        self.assertEqual([row[1] for row in uploads],[url]*3)
        self.assertEqual([row[3] for row in uploads],[png()]*3)
        share=self.web.posted['specificContent']['com.linkedin.ugc.ShareContent']
        self.assertEqual([item['media'] for item in share['media']],['urn:li:digitalmediaAsset:test1','urn:li:digitalmediaAsset:test2','urn:li:digitalmediaAsset:test3'])
        self.assertNotIn('PRIVATE',json.dumps(self.jobs.state()))

    def test_upload_namespace_allows_opaque_routes_without_fixed_depth_or_suffix(self):
        for origin,prefix in (('api.linkedin.com','mediaUpload'),('www.linkedin.com','dms-uploads')):
            for route in ('resource','resource/unknown-image-layout/0','resource/variant%3Aone/(opaque)_id/0',
                          '/'.join(['resource']*20)):
                url=f'https://{origin}/{prefix}/{route}?ut=PRIVATE%252f&signature=one+two'
                with self.subTest(url=url):
                    self.assertTrue(jobs.linkedin_upload_url(url))

    def test_upload_namespace_rejects_encoded_traversal_separators_and_ambiguous_paths(self):
        for origin,prefix in (('api.linkedin.com','mediaUpload'),('www.linkedin.com','dms-uploads')):
            for route in ('','/resource','resource/','resource//0','./resource','resource/../0',
                          '%2e/resource','resource/%2E%2e/0','%2fother','resource%5cother',
                          '%252e%252e/resource','%252fother','%255cother','resource%00','resource%0a',
                          'resource%7f','resource%','resource%GG','resource%ff'):
                with self.subTest(origin=origin,route=route):
                    self.assertFalse(jobs.linkedin_upload_url(f'https://{origin}/{prefix}/{route}?ut=PRIVATE'))

    def test_upload_http_errors_show_stage_code_and_keep_all_private_details_hidden(self):
        self.connect();draft=self.post();photo=self.add(draft)
        for stage,code,expected in [('registro',401,'permiso'),('registro',403,'permisos'),('registro',500,'temporal'),
                                    ('subida',413,'tamaño'),('subida',415,'formato'),('subida',429,'limitó'),
                                    ('subida',500,'temporal'),('subida',307,'redirección'),('subida',202,'procesamiento')]:
            self.web.requests.clear();self.web.registration_status=code if stage=='registro' else 200
            self.web.registration_body=b'{"message":"PRIVATE Bearer token https://evil.example/?ut=SECRET"}' if stage=='registro' else None
            self.web.upload_status=code if stage=='subida' else 201
            with self.subTest(stage=stage,code=code),self.assertRaises(jobs.JobError) as caught:
                self.jobs.linkedin_publish(draft['id'],'Reviewed',True,[photo['id']])
            message=str(caught.exception)
            self.assertIn(stage,message);self.assertIn('HTTP '+str(code),message);self.assertIn(expected,message)
            self.assertIn('Foto 1 de 1',message)
            self.assertNotIn('PRIVATE',message);self.assertNotIn('SECRET',message);self.assertNotIn('https://',message)
            self.assertIsNone(self.web.posted)
            saved=self.jobs.state()['drafts'][0]
            self.assertFalse(saved['publish_state']);self.assertEqual([p['id'] for p in saved['images']],[photo['id']])
            self.assertEqual(saved['content'],draft['content'])
            self.assertEqual(len(self.web.requests),1 if stage=='registro' else 2)

    def test_registration_response_errors_do_not_expose_provider_response(self):
        self.connect();draft=self.post();photo=self.add(draft)
        for body in (b'PRIVATE-not-json',b'[]',b'{"value":{"private":"SECRET"}}'):
            self.web.requests.clear();self.web.registration_body=body
            with self.assertRaisesRegex(jobs.JobError,'respuesta de registro') as caught:
                self.jobs.linkedin_publish(draft['id'],'Reviewed',True,[photo['id']])
            self.assertNotIn('PRIVATE',str(caught.exception));self.assertNotIn('SECRET',str(caught.exception))
            self.assertEqual(len(self.web.requests),1);self.assertIsNone(self.web.posted)

    def test_network_failures_identify_stage_without_echoing_exception(self):
        self.connect();draft=self.post();photo=self.add(draft)
        for failed_stage,error in [('registro',TimeoutError('PRIVATE')),('subida',OSError('SECRET signed url'))]:
            def failing(url,method='GET',**kwargs):
                if (failed_stage=='registro' and url.endswith('registerUpload')) or (failed_stage=='subida' and method=='PUT'):
                    raise error
                return self.web(url,method=method,**kwargs)
            self.jobs.fetch=failing
            with self.assertRaises(jobs.JobError) as caught:self.jobs.linkedin_publish(draft['id'],'Reviewed',True,[photo['id']])
            self.assertIn(failed_stage,str(caught.exception));self.assertNotIn('PRIVATE',str(caught.exception));self.assertNotIn('SECRET',str(caught.exception))
            self.assertFalse(self.jobs.state()['drafts'][0]['publish_state']);self.assertIsNone(self.web.posted)

    def test_failure_on_second_photo_reports_position_and_never_creates_post(self):
        self.connect();draft=self.post();photos=[self.add(draft,name) for name in ('first.png','second.png')]
        count=0
        def failing(url,method='GET',**kwargs):
            nonlocal count
            result=self.web(url,method=method,**kwargs)
            if method=='PUT':
                count+=1
                if count==2:return 503,{},b'PRIVATE'
            return result
        self.jobs.fetch=failing
        with self.assertRaisesRegex(jobs.JobError,'Foto 2 de 2.*HTTP 503'):
            self.jobs.linkedin_publish(draft['id'],'Reviewed',True,[p['id'] for p in photos])
        self.assertEqual([r[0] for r in self.web.requests],['POST','PUT','POST','PUT'])
        self.assertIsNone(self.web.posted);self.assertEqual(len(self.jobs.state()['drafts'][0]['images']),2)

    def test_invalid_files_and_limits_leave_no_partial_photo(self):
        draft = self.post()
        for name, content in (("fake.png", b"not a photo"), ("../photo.png", png()), ("photo.svg", b"<svg/>"), ("wrong.jpg", png())):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.add(draft, name, content)
        with self.assertRaises(ValueError):
            linkedin_media.add_photo(self.store, {"draft_id": draft["id"], "name": "photo.png", "data_base64": "!not-base64"}, self.jobs._now())
        self.assertEqual(self.jobs.state()["drafts"][0]["images"], [])
        with patch.object(linkedin_media, "MAX_FILE_BYTES", 2), self.assertRaises(ValueError):
            self.add(draft)
        for _ in range(4):
            self.add(draft)
        with self.assertRaises(ValueError):
            self.add(draft)
        self.assertEqual(len(self.jobs.state()["drafts"][0]["images"]), 4)

    def test_combined_photo_limit_and_cross_draft_removal(self):
        first, second = self.post(), self.post()
        photo = self.add(first)
        with self.assertRaises(ValueError):
            linkedin_media.remove_photo(self.store, second["id"], photo["id"])
        with patch.object(linkedin_media, "MAX_BATCH_BYTES", len(png())), self.assertRaises(ValueError):
            self.add(first)
        linkedin_media.remove_photo(self.store, first["id"], photo["id"])
        with self.assertRaises(ValueError):
            linkedin_media.photo_content(self.store, photo["id"])

    def test_uncertain_post_blocks_duplicate_send_and_photo_edits(self):
        self.connect()
        draft = self.post()
        def cut(*args, **kwargs):
            raise TimeoutError()
        self.jobs.fetch = cut
        with self.assertRaises(jobs.JobError):
            self.jobs.linkedin_publish(draft["id"], "Reviewed", True)
        self.assertEqual(self.jobs.state()["drafts"][0]["publish_state"], "uncertain")
        self.jobs.fetch = self.web
        with self.assertRaises(jobs.JobError):
            self.jobs.linkedin_publish(draft["id"], "Reviewed", True)
        with self.assertRaises(ValueError):
            self.add(draft)
        self.assertEqual(self.web.requests, [])

    def test_retiring_project_is_reversible_and_preserves_profile_and_drafts(self):
        draft = self.post()
        before = self.jobs.profile()
        self.jobs.archive_project("plc", True)
        state = self.jobs.state()
        self.assertEqual(state["profile"]["projects"], [])
        self.assertEqual(state["profile"]["posted_projects"][0]["id"], "plc")
        self.assertTrue(state["drafts"][0]["project_archived"])
        self.assertEqual(self.jobs.profile(), before)
        self.assertEqual(state["drafts"][0]["content"], draft["content"])
        self.jobs.archive_project("plc", False)
        self.assertEqual(self.jobs.state()["profile"]["projects"][0]["id"], "plc")
        with self.assertRaises(jobs.JobError):
            self.jobs.archive_project("unknown", True)

    def test_profile_link_is_explicit_validated_and_can_be_cleared(self):
        self.assertEqual(self.jobs.state()["linkedin"]["profile_url"], "")
        for url in ("javascript:alert(1)", "https://linkedin.com.evil.example/in/carlos/", "https://www.linkedin.com/feed/",
                    "https://www.linkedin.com/in/carlos/?x=1", "https://evil.example/in/carlos/"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.jobs.save_linkedin_profile(url)
        self.jobs.save_linkedin_profile("https://linkedin.com/in/carlos-prueba")
        self.assertEqual(self.jobs.state()["linkedin"]["profile_url"], "https://www.linkedin.com/in/carlos-prueba/")
        self.jobs.save_linkedin_profile("")
        self.assertEqual(self.jobs.state()["linkedin"]["profile_url"], "")

    def test_http_upload_uses_large_body_limit_and_requires_the_local_token(self):
        draft = self.post()
        out = io.BytesIO()
        Image.new("RGB", (512, 512), "black").save(out, format="PNG", compress_level=0)
        payload = {"draft_id": draft["id"], "name": "large.png", "data_base64": base64.b64encode(out.getvalue()).decode()}
        server = SimpleNamespace(server_address=("127.0.0.1", 8765), workbench_jobs=self.jobs)

        def call(method, path, data=None, token=True):
            body = json.dumps(data).encode() if data is not None else b""
            headers = {"Host": "127.0.0.1:8765", "Content-Type": "application/json", "Content-Length": str(len(body))}
            if token:
                headers["X-Workbench-Token"] = "test-csrf"
            raw = f"{method} {path} HTTP/1.0\r\n" + "".join(f"{key}: {value}\r\n" for key, value in headers.items()) + "\r\n"
            sock = MemorySocket(raw.encode() + body)
            Handler(sock, ("127.0.0.1", 12345), server, store=self.store, csrf="test-csrf", chat=self.chat)
            head, content = bytes(sock.output).split(b"\r\n\r\n", 1)
            return int(head.split(b" ")[1]), content

        self.assertGreater(len(json.dumps(payload)), 262144)
        self.assertEqual(call("POST", "/api/jobs/photos", payload, token=False)[0], 403)
        status, content = call("POST", "/api/jobs/photos", payload)
        self.assertEqual(status, 200, content)
        image = json.loads(content)["image"]
        status, content = call("GET", image["content_url"])
        self.assertEqual((status, content), (200, out.getvalue()))
        status, content = call("POST", "/api/linkedin/publish", {"draft_id": draft["id"], "text": "Text", "confirmed": False, "image_ids": [image["id"]]})
        self.assertEqual(status, 400)
        self.assertEqual(self.web.requests, [])
        self.assertEqual(call("POST", "/api/jobs/draft/delete", {"id": draft["id"]}, token=False)[0], 403)
        self.assertEqual(call("POST", "/api/jobs/draft/delete", {"id": draft["id"]})[0], 200)
        self.assertEqual(self.jobs.state()["drafts"], [])
        self.assertEqual(call("POST", "/api/jobs/draft/restore", {"id": draft["id"]})[0], 200)
        self.assertEqual(call("POST", "/api/jobs/project/archive", {"project_id": "plc", "archived": True})[0], 200)
        self.assertEqual(call("POST", "/api/linkedin/profile", {"url": "https://www.linkedin.com/in/carlos-prueba/"})[0], 200)
        self.assertEqual(call("POST", "/api/jobs/photos/remove", {"draft_id": draft["id"], "image_id": image["id"]})[0], 200)

    def test_delete_and_restore_keeps_content_photos_and_profile_without_external_calls(self):
        draft = self.post()
        image = self.add(draft)
        profile = self.jobs.profile()
        self.jobs.set_draft_deleted(draft["id"], True)
        state = self.jobs.state()
        self.assertEqual(state["drafts"], [])
        self.assertEqual(state["deleted_drafts"][0]["id"], draft["id"])
        self.assertNotIn("content", state["deleted_drafts"][0])
        self.assertNotIn("data", state["deleted_drafts"][0])
        self.jobs.set_draft_deleted(draft["id"], False)
        restored = self.jobs.state()["drafts"][0]
        self.assertEqual(restored["content"], draft["content"])
        self.assertEqual(restored["images"][0]["id"], image["id"])
        self.assertEqual(linkedin_media.photo_content(self.store, image["id"]), ("image/png", png()))
        self.assertEqual(self.jobs.profile(), profile)
        self.assertEqual(self.web.requests, [])

    def test_restoring_a_published_copy_keeps_the_reference_and_cannot_republish(self):
        self.connect()
        draft = self.post()
        self.jobs.linkedin_publish(draft["id"], "Reviewed", True)
        before = self.jobs.state()["drafts"][0]
        requests = len(self.web.requests)
        self.jobs.set_draft_deleted(draft["id"], True)
        self.jobs.set_draft_deleted(draft["id"], False)
        restored = self.jobs.state()["drafts"][0]
        for key in ("published_at", "publish_ref", "content"):
            self.assertEqual(restored[key], before[key])
        with self.assertRaises(jobs.JobError):
            self.jobs.linkedin_publish(draft["id"], "Again", True)
        self.assertEqual(len(self.web.requests), requests)

    def test_deleted_draft_rejects_a_stale_publish_confirmation_and_photo_changes(self):
        self.connect()
        draft = self.post()
        photo = self.add(draft)
        self.jobs.set_draft_deleted(draft["id"], True)
        with self.assertRaises(jobs.JobError):
            self.jobs.linkedin_publish(draft["id"], "Reviewed in another tab", True, [photo["id"]])
        with self.assertRaises(ValueError):
            self.add(draft)
        with self.assertRaises(ValueError):
            linkedin_media.remove_photo(self.store, draft["id"], photo["id"])
        self.assertEqual(self.web.requests, [])

    def test_cannot_delete_while_publishing_but_uncertain_state_survives_recovery(self):
        draft = self.post()
        self.jobs._publish_state(draft["id"], "publishing")
        with self.assertRaises(jobs.JobError):
            self.jobs.set_draft_deleted(draft["id"], True)
        self.assertIsNone(self.jobs.state()["drafts"][0]["deleted_at"])
        self.jobs._publish_state(draft["id"], "uncertain")
        self.jobs.set_draft_deleted(draft["id"], True)
        self.jobs.set_draft_deleted(draft["id"], False)
        self.assertEqual(self.jobs.state()["drafts"][0]["publish_state"], "uncertain")
        with self.assertRaises(jobs.JobError):
            self.jobs.linkedin_publish(draft["id"], "Again", True)

    def test_deleting_is_idempotent_and_invalid_requests_leave_the_draft_untouched(self):
        draft = self.post()
        for identity, deleted in (("unknown", True), (None, True), (draft["id"], "yes")):
            with self.subTest(identity=identity), self.assertRaises(jobs.JobError):
                self.jobs.set_draft_deleted(identity, deleted)
        self.assertIsNone(self.jobs.state()["drafts"][0]["deleted_at"])
        self.jobs.set_draft_deleted(draft["id"], True)
        timestamp = self.jobs.state()["deleted_drafts"][0]["deleted_at"]
        self.moment += timedelta(minutes=1)
        self.jobs.set_draft_deleted(draft["id"], True)
        self.assertEqual(self.jobs.state()["deleted_drafts"][0]["deleted_at"], timestamp)
        self.jobs.set_draft_deleted(draft["id"], False)
        self.jobs.set_draft_deleted(draft["id"], False)
        self.assertEqual(len(self.jobs.state()["drafts"]), 1)

    def test_deleted_items_are_filtered_before_the_active_draft_limit(self):
        with self.store.connection() as db:
            for index in range(42):
                db.execute("INSERT INTO job_drafts(id,kind,title,content,created_at,deleted_at) VALUES(?,?,?,?,?,?)",
                           (str(index), "linkedin_post", "Post " + str(index), "Text", f"2026-11-08T12:{index:02d}", "2026-11-09" if index else None))
        state = self.jobs.state()
        self.assertEqual([draft["id"] for draft in state["drafts"]], ["0"])
        self.assertEqual(len(state["deleted_drafts"]), 41)  # Every deleted copy remains recoverable.

    def test_legacy_drafts_survive_migration_without_guessing_their_project(self):
        legacy = Store(self.jobs.folder.parent / "legacy.sqlite3")
        with legacy.connection() as db:
            db.executescript(jobs.SCHEMA)
            db.execute("INSERT INTO job_drafts(id,kind,title,content,created_at) VALUES('old','linkedin_post','Post','Keep this text','2026-11-01')")
        upgraded = jobs.JobSearch(legacy, self.chat, self.jobs.folder, fetch=self.web, clock=self.jobs.clock)
        row = upgraded.state()["drafts"][0]
        self.assertEqual(row["content"], "Keep this text")
        self.assertIsNone(row["project_id"])
        self.assertIsNone(row["deleted_at"])
        self.assertEqual(row["images"], [])


if __name__ == "__main__":
    unittest.main()
