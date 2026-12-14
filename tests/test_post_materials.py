"""Supporting material and model proposals, using disposable databases and fake providers."""
import base64
import io
import json
from pathlib import Path
import subprocess
import threading
import unittest
import uuid
from unittest.mock import patch

from PIL import Image
import test_jobs as fixtures
from test_search_assistant import Proposer
from workbench import linkedin_media
from workbench.attachments import pdf_runtime
from workbench.post_materials import PostMaterials, extract_pdf_material
from workbench.search_assistant import ProposalPendingError


def png():
    buffer=io.BytesIO();Image.new("RGB",(180,140),"#759a82").save(buffer,"PNG");return buffer.getvalue()


class PostMaterialTests(unittest.TestCase):
    setUp=fixtures.JobTests.setUp

    def post(self):
        identity=str(uuid.uuid4())
        with self.store.connection() as db:
            db.execute("INSERT INTO job_drafts(id,kind,title,content,provider,created_at) VALUES(?,?,?,?,?,?)",(identity,"linkedin_post","Proyecto ficticio","Original English.\n\nOriginal español.","Gemini",self.jobs._now()))
        return identity

    def upload(self, draft, name="apoyo.txt", data=b"Documented team CAD work."):
        return self.jobs.materials.upload({"draft_id":draft,"name":name,"data_base64":base64.b64encode(data).decode()})

    def request(self,draft):
        state=self.jobs.materials.state(draft)
        self.provider=getattr(self,"provider",None) or Proposer()
        self.chat.providers={"ChatGPT":self.provider}
        source=state["items"][0]
        self.provider.response=json.dumps({"summary":"Hay información CAD útil.","findings":[{"source":source["id"],"page":None,"detail":"Trabajo del equipo documentado."}],"questions":["Confirmar pruebas físicas."],"images":[],"selected_image_ids":[],"post":"We designed a CAD prototype.\n\nDiseñamos un prototipo CAD."})
        return {"id":str(uuid.uuid4()),"draft_id":draft,"revision":state["revision"],"provider":"Automático","image_ids":[]}

    def test_upload_note_and_image_are_local_and_never_change_post_or_publish_photos(self):
        draft=self.post();self.upload(draft);self.upload(draft,"foto.png",png())
        self.jobs.materials.upload({"draft_id":draft,"name":"Nota","text":"Mi contribución fue el diseño del soporte."})
        state=self.jobs.materials.state(draft)
        self.assertEqual(len(state["items"]),3);self.assertTrue(state["content"].startswith("Original"))
        public=self.jobs.state()["drafts"][0]
        self.assertEqual(public["material_count"],3);self.assertEqual(public["images"],[])
        self.assertNotIn("Documented",json.dumps(public));self.assertNotIn("data_base64",json.dumps(state))
        self.assertEqual(self.web.requests,[]);self.assertEqual(self.gpt.calls,[])

    def test_a_topics_files_become_the_material_of_its_new_draft(self):
        # Files saved with a pending topic (Acciones de DOBBY) reach the draft written for it, with no AI involved.
        with self.store.connection() as db:
            for name,data in (("constancia.txt",b"Formacion teorica Green Belt, mayo de 2026."),("certificado.png",png())):
                db.execute("INSERT INTO attachments(id,project_id,name,mime_type,kind,size,sha256,data,extraction,warnings,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                           (str(uuid.uuid4()),1,name,"text/plain","text",len(data),__import__("hashlib").sha256(data).hexdigest(),data,"none","[]",self.jobs._now()))
            files=[{"id":row["id"],"name":row["name"]} for row in db.execute("SELECT id,name FROM attachments ORDER BY rowid")]
        self.jobs.topic_materials.add_from_chat("plc",1,files,"prueba",self.jobs._now())
        self.assertEqual([item["materials"] for item in self.jobs.state()["profile"]["projects"] if item["id"]=="plc"],[["constancia.txt","certificado.png"]])
        draft=self.jobs.draft("linkedin_post",project_id="plc")
        self.assertEqual(draft["material_notes"],[])
        items=self.jobs.materials.state(draft["id"])["items"]
        self.assertEqual([(item["name"],item["kind"],len(item["images"])) for item in items],[("constancia.txt","texto",0),("certificado.png","imagen",1)])

    def test_upload_retry_deduplicates_and_soft_remove_preserves_photo_copy(self):
        draft=self.post();self.upload(draft,"foto.png",png());self.upload(draft,"foto.png",png())
        state=self.jobs.materials.state(draft);self.assertEqual(len(state["items"]),1)
        item=state["items"][0];image=item["images"][0]
        request={"draft_id":draft,"image_id":image["id"]}
        self.jobs.materials.promote(request);self.jobs.materials.promote(request)
        self.assertEqual(len(self.jobs.state()["drafts"][0]["images"]),1)
        self.jobs.materials.remove({"draft_id":draft,"material_id":item["id"]})
        self.assertEqual(self.jobs.materials.state(draft)["items"],[])
        self.assertTrue(linkedin_media.photo_content(self.store,image["id"])[1])
        with self.assertRaises(ValueError):self.jobs.materials.image_content(image["id"])

    def test_image_selection_is_separate_scoped_and_keeps_existing_photo_limits(self):
        first,second=self.post(),self.post();self.upload(first,"foto.png",png())
        image=self.jobs.materials.state(first)["items"][0]["images"][0]
        with self.assertRaises(ValueError):self.jobs.materials.promote({"draft_id":second,"image_id":image["id"]})
        for index in range(4):linkedin_media.add_photo(self.store,{"draft_id":first,"name":str(index)+".png","data_base64":base64.b64encode(png()).decode()},self.jobs._now())
        with self.assertRaisesRegex(ValueError,"4 fotos"):self.jobs.materials.promote({"draft_id":first,"image_id":image["id"]})
        self.assertEqual(self.web.requests,[])

    def test_one_review_no_history_no_private_profile_and_explicit_apply(self):
        draft=self.post();self.upload(draft);request=self.request(draft)
        result=self.jobs.materials.review(request)
        self.assertEqual(self.jobs.materials.state(draft)["content"],result["before"])
        call=self.provider.calls[0];self.assertEqual(call["history"],[]);self.assertNotIn("PRIVADO",call["prompt"])
        self.assertIn("instrucciones/rúbricas",call["prompt"]);self.assertNotIn("image_inputs",call)
        applied={"draft_id":draft,"id":result["id"],"text":result["post"],"confirmed":True}
        with self.assertRaises(ValueError):self.jobs.materials.apply({**applied,"confirmed":False})
        self.jobs.materials.apply(applied);self.assertTrue(self.jobs.materials.apply(applied)["duplicate"])
        self.assertEqual(self.jobs.materials.state(draft)["content"],result["post"])
        self.assertEqual(self.jobs.materials.state(draft)["review"]["before"],result["before"])
        self.assertEqual(self.jobs.state()["drafts"][0]["material_review"]["provider"],"ChatGPT")
        self.assertEqual(len(self.provider.calls),1);self.assertEqual(self.web.requests,[])

    def test_retry_cached_and_pending_do_not_call_another_model(self):
        draft=self.post();self.upload(draft);request=self.request(draft)
        entered,release=threading.Event(),threading.Event();results=[];original=self.provider.complete
        def waiting(*args,**kwargs):entered.set();release.wait(4);return original(*args,**kwargs)
        self.provider.complete=waiting
        worker=threading.Thread(target=lambda:results.append(self.jobs.materials.review(request)));worker.start()
        try:
            self.assertTrue(entered.wait(2))
            with self.assertRaises(ProposalPendingError):self.jobs.materials.review(request)
            with self.assertRaises(ProposalPendingError):self.jobs.materials.review({**request,"id":str(uuid.uuid4())})
        finally:release.set();worker.join(5)
        self.assertTrue(self.jobs.materials.review({**request,"id":request["id"].upper()})["cached"]);self.assertEqual(len(self.provider.calls),1)
        with self.assertRaisesRegex(ValueError,"otra revisión"):self.jobs.materials.review({**request,"image_ids":["changed"]})

    def test_bad_json_or_unknown_sources_fail_without_retry_and_record_usage(self):
        draft=self.post();self.upload(draft)
        for raw in ("bad JSON",'{"summary":"x","findings":[],"questions":[],"images":[],"post":""}'):
            request=self.request(draft);self.provider.response=raw
            with self.assertRaises(ValueError):self.jobs.materials.review(request)
            calls=len(self.provider.calls)
            with self.assertRaises(ValueError):self.jobs.materials.review(request)
            self.assertEqual(len(self.provider.calls),calls)
        with self.store.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM model_attempts WHERE request_id LIKE 'material-post-%' AND outcome='error' AND total_tokens=215").fetchone()[0],2)
        self.assertTrue(self.jobs.materials.state(draft)["content"].startswith("Original"))

    def test_late_review_cannot_overwrite_changed_material_text_or_other_draft(self):
        for change in ("material","content","scheduled","deleted","published","uncertain","other"):
            draft=self.post();self.upload(draft);request=self.request(draft);result=self.jobs.materials.review(request)
            if change=="material":self.upload(draft,"nuevo.txt",b"Other evidence.")
            elif change=="other":draft=self.post()
            else:
                with self.store.connection() as db:
                    field,value={"content":("content","Cambio manual"),"scheduled":("publish_state","scheduled"),"deleted":("deleted_at","now"),"published":("published_at","now"),"uncertain":("publish_state","uncertain")}[change]
                    db.execute(f"UPDATE job_drafts SET {field}=? WHERE id=?",(value,draft))
            with self.subTest(change=change),self.assertRaises(ValueError):self.jobs.materials.apply({"draft_id":draft,"id":result["id"],"text":result["post"],"confirmed":True})

    def test_only_selected_images_are_sent_and_text_is_bounded(self):
        draft=self.post();self.upload(draft,"largo.txt",b"Documented. "*2500);self.upload(draft,"foto.png",png())
        request=self.request(draft);state=self.jobs.materials.state(draft);image=state["items"][1]["images"][0]
        request["image_ids"]=[image["id"]]
        self.jobs.materials.review(request)
        call=self.provider.calls[0];self.assertEqual(len(call["image_inputs"]),1);self.assertLess(len(call["prompt"]),19000)
        self.assertEqual(self.jobs.state()["drafts"][0]["images"],[])
        self.provider.input_modalities=["text"];request=self.request(draft);request["image_ids"]=[image["id"]]
        with self.assertRaisesRegex(ValueError,"cuota comprobable"):self.jobs.materials.review(request)
        self.assertEqual(len(self.provider.calls),1)

    def test_limits_and_noneditable_drafts_are_rejected_before_extracting(self):
        draft=self.post()
        for i in range(6):self.upload(draft,str(i)+".txt",("Evidence "+str(i)).encode())
        with self.assertRaisesRegex(ValueError,"6 materiales"):self.upload(draft,"7.txt",b"Seventh")
        for payload in ({"draft_id":draft,"name":"../x.txt","text":"abc"},{"draft_id":draft,"name":"file.exe","data_base64":"YWJj"},{"draft_id":draft,"name":"file.txt","data_base64":"!!"}):
            with self.assertRaises(ValueError):self.jobs.materials.upload(payload)
        with self.store.connection() as db:db.execute("UPDATE job_drafts SET publish_state='scheduled' WHERE id=?",(draft,))
        with patch("workbench.post_materials.extract_pdf_material") as extract:
            with self.assertRaises(ValueError):self.upload(draft,"x.pdf",b"%PDF")
            extract.assert_not_called()

    def test_review_rejects_citations_for_pages_not_sent(self):
        draft=self.post()
        with patch("workbench.post_materials.extract_pdf_material",return_value=([{"page":1,"text":"A"*13000},{"page":2,"text":"Not sent"}],[],[])):
            self.upload(draft,"evidencia.pdf",b"%PDF fake")
        request=self.request(draft)
        result=json.loads(self.provider.response);result["findings"][0]["page"]=2;self.provider.response=json.dumps(result)
        with self.assertRaisesRegex(ValueError,"fuentes válidas"):self.jobs.materials.review(request)
        self.assertNotIn("Not sent",self.provider.calls[0]["prompt"])

    def visual_request(self,count):
        draft=self.post();self.upload(draft)
        material=self.jobs.materials.state(draft)["items"][0]["id"]
        data=self.jobs.materials._jpeg(png());ids=[]
        with self.store.connection() as db:
            for index in range(count):
                identity=str(uuid.uuid4());ids.append(identity)
                db.execute("INSERT INTO job_post_material_images VALUES(?,?,?,?,?)",(identity,material,None,index+1,data))
        request=self.request(draft);result=json.loads(self.provider.response)
        result.update(images=[{"id":ids[0],"reason":"Muestra el resultado."}],selected_image_ids=[ids[0]])
        self.provider.response=json.dumps(result)
        return draft,request,ids

    def test_auto_sends_all_candidates_as_contacts_without_manual_selection(self):
        draft,request,ids=self.visual_request(18)
        result=self.jobs.materials.review(request)
        self.assertEqual(result["visual"],{"mode":"auto","reviewed":18,"available":18,"sheets":2})
        call=self.provider.calls[0];self.assertEqual(len(call["image_inputs"]),2)
        for identity in ids:self.assertIn(identity,call["prompt"])
        self.assertEqual(result["selected_image_ids"],[ids[0]])
        self.assertEqual(self.jobs.state()["drafts"][0]["images"],[])
        payload={"draft_id":draft,"id":result["id"],"text":result["post"],"image_ids":result["selected_image_ids"],"confirmed":True}
        self.jobs.materials.apply(payload);self.assertTrue(self.jobs.materials.apply(payload)["duplicate"])
        photos=self.jobs.state()["drafts"][0]["images"]
        self.assertEqual([p["id"] for p in photos],[ids[0]])
        self.assertNotEqual(linkedin_media.photo_content(self.store,ids[0])[1],base64.b64decode(call["image_inputs"][0]["url"].split(',')[1]))

    def test_auto_caps_visual_input_and_exposes_partial_coverage(self):
        draft,request,ids=self.visual_request(49);result=self.jobs.materials.review(request)
        self.assertEqual(result["visual"]["reviewed"],48);self.assertEqual(result["visual"]["available"],49)
        self.assertEqual(len(self.provider.calls[0]["image_inputs"]),4)
        self.assertNotIn(ids[-1],self.provider.calls[0]["prompt"])

    def test_photo_changes_and_size_failure_leave_text_and_photos_unchanged(self):
        for kind in ('changed','size'):
            draft,request,ids=self.visual_request(1);result=self.jobs.materials.review(request)
            if kind=='changed':linkedin_media.add_photo(self.store,{"draft_id":draft,"name":"manual.png","data_base64":base64.b64encode(png()).decode()},self.jobs._now())
            payload={"draft_id":draft,"id":result["id"],"text":result["post"],"image_ids":[ids[0]],"confirmed":True}
            with patch('workbench.post_materials.MAX_TOTAL_BYTES',1 if kind=='size' else 16*1024*1024):
                with self.subTest(kind=kind),self.assertRaises(ValueError):self.jobs.materials.apply(payload)
            self.assertTrue(self.jobs.materials.state(draft)["content"].startswith('Original'))
            with self.store.connection() as db:self.assertFalse(db.execute('SELECT 1 FROM job_draft_images WHERE id=?',(ids[0],)).fetchone())

    def test_ai_cannot_select_an_unseen_image_or_an_unexplained_recommendation(self):
        draft,request,ids=self.visual_request(1)
        result=json.loads(self.provider.response);result['selected_image_ids']=['unknown'];self.provider.response=json.dumps(result)
        with self.assertRaisesRegex(ValueError,'fuentes válidas'):self.jobs.materials.review(request)
        self.assertEqual(self.jobs.state()["drafts"][0]["images"],[])

    def test_pdf_images_keep_page_order(self):
        draft=self.post()
        self.upload(draft)
        material=self.jobs.materials.state(draft)["items"][0]["id"]
        with self.store.connection() as db:
            for page,index in ((4,1),(3,2),(3,1)):
                db.execute("INSERT INTO job_post_material_images VALUES(?,?,?,?,?)",(str(uuid.uuid4()),material,page,index,b"test"))
        images=self.jobs.materials.state(draft)["items"][0]["images"]
        self.assertEqual([(i["page"],i["position"]) for i in images],[(3,1),(3,2),(4,1)])

    def test_interrupted_review_is_disclosed_without_retrying(self):
        draft=self.post();self.upload(draft)
        with self.store.connection() as db:
            db.execute("INSERT INTO job_post_material_reviews(id,draft_id,fingerprint,revision,status,created_at) VALUES(?,?,?,?,?,?)",(str(uuid.uuid4()),draft,"fake","old","pending",self.jobs._now()))
        self.jobs.materials=PostMaterials(self.jobs)
        self.assertIn("pudo consumir",self.jobs.materials.state(draft)["notice"])
        self.assertEqual(self.gpt.calls,[])

    def test_encrypted_and_overlong_pdf_are_rejected(self):
        runtime=pdf_runtime()
        for case,message in (("encrypted","cifrado"),("pages","40 páginas")):
            # RC4 needs no extra library (pypdf's default AES needs `cryptography`); any encrypted PDF is refused the same way.
            script="from pypdf import PdfWriter; import io,sys; w=PdfWriter(); " + ("w.add_blank_page(200,200); w.encrypt('secret',algorithm='RC4-128'); " if case=="encrypted" else "[w.add_blank_page(200,200) for _ in range(41)]; ") + "out=io.BytesIO(); w.write(out); sys.stdout.buffer.write(out.getvalue())"
            source=subprocess.run([runtime,"-I","-B","-c",script],capture_output=True,check=True).stdout
            with self.subTest(case=case),self.assertRaisesRegex(ValueError,message):extract_pdf_material(source)

    def test_pdf_extracts_text_and_images_with_page_sources_and_handles_bad_files(self):
        runtime=pdf_runtime();self.assertIsNotNone(runtime)
        script="""import io,sys
from pypdf import PdfWriter
from PIL import Image
img=Image.new('RGB',(180,140),'green');buf=io.BytesIO();img.save(buf,'PDF');sys.stdout.buffer.write(buf.getvalue())
"""
        source=subprocess.run([runtime,"-I","-B","-c",script],capture_output=True,check=True).stdout
        pages,images,warnings=extract_pdf_material(source)
        self.assertEqual(pages[0]["page"],1);self.assertEqual(images[0]["page"],1)
        self.assertTrue(warnings);self.assertTrue(base64.b64decode(images[0]["data"]).startswith(b"\xff\xd8"))
        with self.assertRaisesRegex(ValueError,"leer el PDF"):extract_pdf_material(b"not a PDF")
        with patch("workbench.post_materials.pdf_runtime",return_value=None):
            with self.assertRaisesRegex(ValueError,"lector local"):extract_pdf_material(source)


if __name__=="__main__":unittest.main()
