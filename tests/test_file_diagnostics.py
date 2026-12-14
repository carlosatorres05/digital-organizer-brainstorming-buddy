"""Local file diagnostics, with isolated disposable documents and mocked PDF workers."""
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
import uuid
from unittest.mock import patch

from workbench import attachments, elf, self_knowledge
from workbench.local_files import LocalFiles


class FileDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='file-diagnostics-',dir=Path(__file__).parent)
        self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name).resolve()
        app=self.root/'app';app.mkdir();self.docs=self.root/'docs';self.docs.mkdir()
        workshop=elf.Workshop(app,app/'data',seconds=.1)
        self.session=workshop.session(str(uuid.uuid4()),'chat',automatic=True,provider='ChatGPT')
        self.files=LocalFiles(self.session)

    def read(self,path,**extra):
        return self.files.call({'callId':str(uuid.uuid4()),'tool':'dobby_read_file','arguments':{'path':str(path),**extra}})

    def test_notebooks_larger_than_plaintext_limit_return_useful_cells_without_image_outputs(self):
        notebook=self.docs/'assignment.ipynb'
        notebook.write_text(json.dumps({'cells':[{'cell_type':'markdown','source':['# Assignment\n']},{'cell_type':'code','source':['print(42)\n'],'outputs':[{'output_type':'display_data','data':{'image/png':'X'*2300000}},{'output_type':'stream','text':['42\n']}]}],'metadata':{'private':'not useful'}}),encoding='utf8')
        result=self.read(notebook)
        self.assertTrue(result['success'])
        payload=json.loads(result['contentItems'][0]['text'])
        self.assertIn('print(42)',payload['text']);self.assertIn('42',payload['text'])
        self.assertNotIn('XXX',payload['text']);self.assertNotIn('not useful',payload['text'])
        self.assertLess(len(payload['text']),500)

    def test_invalid_fragment_limits_are_rejected_before_extraction_and_error_is_recorded(self):
        pdf=self.docs/'assignment.pdf';pdf.write_bytes(b'%PDF fixture')
        with patch.object(self.files,'_bytes',side_effect=AssertionError('Must validate first')):
            result=self.read(pdf,offset=-1,limit=500)
        self.assertFalse(result['success'])
        action=self.session.public_actions()[-1]
        self.assertFalse(action['ok']);self.assertTrue(action['error']);self.assertLessEqual(len(action['error']),700)

    def test_pdf_missing_isolated_dependency_is_not_reported_as_a_corrupt_document(self):
        worker=SimpleNamespace(stdout=b'{"error":"dependency"}')
        with patch.object(attachments,'pdf_runtime',return_value='python-fixture'),patch.object(attachments.Path,'is_file',return_value=False),patch.object(attachments.subprocess,'run',return_value=worker):
            with self.assertRaisesRegex(attachments.AttachmentError,'no encuentra pypdf'):
                attachments.extract_pdf(b'%PDF fixture')

    def test_pdf_can_retry_the_bundled_isolated_reader_without_installing_anything(self):
        workers=[SimpleNamespace(stdout=b'{"error":"dependency"}'),SimpleNamespace(stdout=b'{"text":"Texto del PDF"}')]
        with patch.object(attachments,'pdf_runtime',return_value='python-fixture'),patch.object(attachments.Path,'is_file',return_value=True),patch.object(attachments.subprocess,'run',side_effect=workers) as run:
            self.assertEqual(attachments.extract_pdf(b'%PDF fixture'),'Texto del PDF')
            self.assertEqual(run.call_count,2)
            self.assertTrue(all('-I' in call.args[0] and '-B' in call.args[0] for call in run.call_args_list))

    def test_self_card_reports_connection_reason_without_inventing_a_model(self):
        card=self_knowledge.self_card(connections=[{'provider':'Claude','available':False,'message':'Inicia sesión con claude auth login.','models':[]}])
        self.assertIn('Claude: no disponible ahora.',card)
        self.assertIn('claude auth login',card)


if __name__=='__main__':unittest.main()
