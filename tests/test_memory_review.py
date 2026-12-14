"""Disposable SQLite fixtures only; no accounts or model calls."""
from datetime import datetime, timedelta, timezone
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
import uuid

from workbench.core import Store
from workbench.memory import MemoryService, MemoryRequestError
from workbench.memory_review import MemoryReview, candidate


class MemoryReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='memory-review-',dir=Path(__file__).parent)
        self.addCleanup(self.tmp.cleanup)
        self.store=Store(Path(self.tmp.name)/'test.sqlite3');self.store.seed()
        self.stamp=datetime(2026,11,12,tzinfo=timezone.utc)
        self.review=MemoryReview(self.store,lambda:self.stamp)
        self.memory=MemoryService(self.store)
        self.stamp=datetime(2026,11,30,18,tzinfo=timezone.utc)

    def message(self,text,project=1,role='user'):
        with self.store.connection() as db:
            db.execute('CREATE TABLE IF NOT EXISTS chat_messages(id TEXT,conversation_id TEXT,project_id INTEGER,role TEXT,content TEXT,created_at TEXT,model TEXT)')
            identifier=str(uuid.uuid4())
            db.execute('INSERT INTO chat_messages VALUES(?,?,?,?,?,?,?)',(identifier,'chat-local',project,role,text,self.stamp.isoformat(),'modelo-ficticio'))
        return identifier

    def request(self,**extra):
        return {'id':str(uuid.uuid4()),'project_id':1,'scope':'project','title':'Preferencia','body':'Prefiero ejemplos.',**extra}

    def test_empty_database_off_and_force_are_local_and_never_create_notes(self):
        before=self.store.notes(1)
        self.assertEqual(self.review.review({'project_id':1})['items'],[])
        self.review.settings({'project_id':1,'frequency':'off'})
        self.message('Prefiero ejemplos.')
        self.assertEqual(self.review.review({'project_id':1})['scanned'],0)
        result=self.review.review({'project_id':1,'force':True})
        self.assertEqual(len(result['items']),1);self.assertEqual(result['model_calls'],0)
        self.assertEqual(self.store.notes(1),before)

    def test_only_current_project_user_messages_and_literal_uncertainty_are_proposed(self):
        self.message('Soy ingeniero.',project=2)
        self.message('Soy ingeniero.',role='assistant')
        for text in ['"Prefiero ejemplos"','```\nSoy ingeniero.\n```','¿Soy ingeniero?', 'No guardes esto en memoria.', 'Traduce este texto.']:
            self.message(text)
        self.message('Mi proyecto quizá use Python, todavía no lo confirmo.')
        result=self.review.review({'project_id':1})
        self.assertEqual([item['body'] for item in result['items']],['Mi proyecto quizá use Python, todavía no lo confirmo.'])
        self.assertEqual(result['items'][0]['conversation_id'],'chat-local')

    def test_legacy_weekly_choice_migrates_to_monthly_without_calling_models(self):
        self.review.review({'project_id':1});self.message('Estudio IA.')
        self.stamp+=timedelta(days=8)
        self.assertEqual(self.review.review({'project_id':1})['scanned'],0)
        self.review.settings({'project_id':1,'frequency':'weekly'})
        self.assertEqual(self.review.review({'project_id':1})['frequency'],'monthly')
        self.assertEqual(self.review.review({'project_id':1})['scanned'],0)
        self.stamp=datetime(2026,12,31,18,tzinfo=timezone.utc)
        result=self.review.review({'project_id':1})
        self.assertEqual(result['scanned'],1);self.assertEqual(result['model_calls'],0)
        self.assertEqual(self.review.review({'project_id':1})['scanned'],0)

    def test_batches_resume_after_200_messages_and_limit_pending_to_20(self):
        for i in range(201):self.message('Texto común '+str(i))
        first=self.review.review({'project_id':1})
        self.assertEqual(first['scanned'],200);self.assertTrue(first['more'])
        self.assertEqual(self.review.review({'project_id':1})['scanned'],1)
        for i in range(21):self.message('Prefiero ejemplos '+str(i))
        first=self.review.review({'project_id':1,'force':True})
        self.assertEqual(len(first['items']),20);self.assertTrue(first['more']);self.assertEqual(first['scanned'],20)
        self.review.dismiss({'project_id':1,'id':first['items'][0]['id']})
        second=self.review.review({'project_id':1,'force':True})
        self.assertEqual(second['scanned'],1);self.assertEqual(len(second['items']),20)
        self.assertFalse(second['more'])

    def test_dismiss_is_idempotent_and_repeated_text_does_not_return(self):
        self.message('Prefiero ejemplos.')
        item=self.review.review({'project_id':1})['items'][0]
        with self.assertRaises(MemoryRequestError):self.review.dismiss({'project_id':2,'id':item['id']})
        self.review.dismiss({'project_id':1,'id':item['id']})
        self.review.dismiss({'project_id':1,'id':item['id']})
        self.message('Prefiero ejemplos.')
        self.assertEqual(self.review.review({'project_id':1,'force':True})['items'],[])

    def test_save_candidate_is_atomic_scoped_and_idempotent_and_deletion_does_not_resurrect(self):
        self.message('Prefiero ejemplos.')
        item=self.review.review({'project_id':1})['items'][0]
        request=self.request(candidate_id=item['id'],category='escuela',scope='global')
        with self.assertRaises(MemoryRequestError):self.memory.save({**request,'project_id':2})
        result=self.memory.save(request)
        self.assertEqual(self.memory.save(request),result)
        self.assertEqual(self.review.review({'project_id':1})['items'],[])
        note=next(n for n in self.store.notes(1) if n['id']==result['id'])
        self.assertIsNone(note['project_id']);self.assertEqual(note['category'],'escuela')
        self.assertIn('chat-local',note['source'])
        with self.assertRaises(MemoryRequestError):self.memory.save({**request,'id':str(uuid.uuid4())})
        self.store.delete_note(result['id'])
        self.message('Prefiero ejemplos.')
        self.assertEqual(self.review.review({'project_id':1,'force':True})['items'],[])

    def test_legacy_save_fingerprint_still_replays_after_category_support(self):
        request=self.request()
        first=self.memory.save(request)
        self.assertEqual(first,self.memory.save(request))
        with self.assertRaises(MemoryRequestError):self.memory.save({**request,'category':'escuela'})
        self.assertEqual(len([n for n in self.store.notes(1) if n['body']=='Prefiero ejemplos.']),1)

    def test_recategorizing_an_old_import_does_not_overrule_an_explicit_correction(self):
        result=self.memory.import_context([{'source_key':'old','title':'Ubicación anterior','body':'Vivo en Hull.','source':'Contexto revisado','always_use':True,'project_id':None}],reviewed=True)
        old=next(n for n in self.store.notes(1) if n['id']==result['inserted'][0])
        self.memory.save(self.request(title='Ubicación actual',body='Vivo en México.',scope='global',category='vida_personal'))
        self.store.save_note(None,old['title'],old['body'],True,old['id'],category='vida_personal')
        after=next(n for n in self.store.notes(1) if n['id']==old['id'])
        self.assertEqual(after['updated_at'],old['updated_at']);self.assertEqual(after['fact_priority'],0)
        prompt=self.store.prepare(1,'Dónde vivo actualmente')['prompt']
        self.assertIn('Vivo en México.',prompt);self.assertNotIn('Vivo en Hull.',prompt)

    def test_category_is_editable_and_does_not_change_scope_approval_or_auto_limits(self):
        identifier=self.store.save_note(None,'CV','Experiencia en CAD.',True,category='trabajo')
        self.store.save_note(None,'CV','Experiencia en CAD.',True,identifier)
        self.assertEqual(next(n for n in self.store.notes(1) if n['id']==identifier)['category'],'trabajo')
        with self.assertRaises(ValueError):self.store.save_note(None,'CV','x',category='inventada')
        draft=self.store.save_note(1,'Python secreto','No aprobado',False,category='escuela')
        foreign=self.store.save_note(2,'Python ajeno','Otro proyecto',True,category='escuela')
        result=self.store.prepare(1,'Explícame Python')
        self.assertNotIn(draft,result['note_ids']);self.assertNotIn(foreign,result['note_ids'])
        self.assertLessEqual(result['memory']['automatic_characters'],6000)

    def test_migration_adds_category_without_rewriting_legacy_notes(self):
        path=Path(self.tmp.name)/'legacy.sqlite3'
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("CREATE TABLE projects(id INTEGER PRIMARY KEY,name TEXT,goal TEXT);INSERT INTO projects VALUES(1,'App','Goal');CREATE TABLE notes(id INTEGER PRIMARY KEY,project_id INTEGER,title TEXT,body TEXT,approved INTEGER,updated_at TEXT);INSERT INTO notes VALUES(1,NULL,'Mis estudios','Estudio en la universidad',1,'2020-01-01');CREATE TABLE note_context(note_id INTEGER PRIMARY KEY,always_use INTEGER,source TEXT,fact_key TEXT,fact_priority INTEGER);INSERT INTO note_context VALUES(1,0,'Importada',NULL,0);")
        store=Store(path);note=store.notes(1)[0]
        self.assertEqual(note['category'],'escuela');self.assertEqual(note['updated_at'],'2020-01-01');self.assertEqual(note['fact_priority'],0)
        with store.connection() as db:self.assertIsNone(db.execute('SELECT category FROM note_context').fetchone()[0])

    def test_detection_never_truncates_a_large_message_or_reinterprets_code(self):
        self.assertIsNone(candidate(1,'Prefiero '+('x'*4000)))
        self.assertIsNone(candidate(1,'Prefiero `x = 1`'))
        self.assertEqual(candidate(1,'Prefiero no usar Python por ahora.'),'Prefiero no usar Python por ahora.')


if __name__=='__main__':unittest.main()
