"""Subgroups and project relevance use only reviewed disposable notes."""
import json
from pathlib import Path
import tempfile
import unittest
import uuid

from workbench.core import Store
from workbench.memory import MemoryService, MemoryRequestError
from workbench.memory_context import select, subgroup_for, MAX_AUTO_CHARACTERS


class MemoryOrganizationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='memory-organization-',dir=Path(__file__).parent)
        self.addCleanup(self.tmp.cleanup)
        self.store=Store(Path(self.tmp.name)/'test.sqlite3');self.store.seed()
        self.memory=MemoryService(self.store)

    def note(self,identifier):return next(n for n in self.store.notes(1) if n['id']==identifier)

    def save(self,**extra):
        data={'id':str(uuid.uuid4()),'project_id':1,'scope':'global','title':'Python','body':'Prefiero ejemplos de Python.',**extra}
        return self.memory.save(data),data

    def test_school_subgroups_need_explicit_study_evidence_and_multiple_schools_are_shared(self):
        self.assertEqual(subgroup_for('escuela','Máster','Estudio en University of Hull.'),'Hull')
        self.assertEqual(subgroup_for('escuela','Mecatrónica','Ingeniería en el Tec de Monterrey.'),'Tec')
        self.assertEqual(subgroup_for('escuela','Estudios','Tec de Monterrey y University of Hull.'),'Compartidas')
        self.assertEqual(subgroup_for('escuela','Ubicación','Vivo en Hull.'),'')
        self.assertEqual(subgroup_for('escuela','Estudios','Estudio en el Tec. Vivo en Hull.'),'Tec')
        self.assertEqual(subgroup_for('escuela','Estudios','Estudio en el Tec y vivo en Hull.'),'Tec')
        self.assertEqual(subgroup_for('escuela','Máster','Curso un máster en IA en Hull.'),'Hull')
        self.assertEqual(subgroup_for('vida_personal','Ubicación','Vivo en Hull.'),'')

    def test_project_subgroups_use_names_and_shared_notes_without_changing_scope(self):
        projects=self.store.projects()
        self.assertEqual(subgroup_for('proyectos','DOBBY: diseño','Interfaz',projects),'DOBBY')
        self.assertEqual(subgroup_for('proyectos','Rythym Runner','Prototipo',projects),'Rhythm Runner')
        self.assertEqual(subgroup_for('proyectos','Compartir','DOBBY y Rhythm Runner',projects),'Compartidas')
        self.assertEqual(subgroup_for('proyectos','DOBBY','Relación con Rhythm Runner.',projects),'Compartidas')
        self.assertEqual(subgroup_for('proyectos','Música','I like rhythm and blues.',projects),'')
        self.assertEqual(subgroup_for('proyectos','Proyecto: Tractor','Control PID',projects),'Tractor')
        identifier=self.store.save_note(2,'Prototipo','Control PID.',True,category='proyectos')
        self.assertNotIn(identifier,[n['id'] for n in self.store.notes(1)])

    def test_metadata_edits_and_explicit_general_preserve_fact_date_priority_and_omitted_fields(self):
        result=self.memory.import_context([{'source_key':'old','title':'Residencia','body':'Vivo en Hull.','source':'Revisado','always_use':True}],reviewed=True)
        identifier=result['inserted'][0];before=self.note(identifier)
        self.store.save_note(None,'Residencia','Vivo en Hull.',True,identifier,subgroup='',project_relevance={'1':'low'})
        after=self.note(identifier)
        self.assertEqual(after['subgroup'],'');self.assertEqual(after['project_relevance'],{'1':'low'})
        self.assertEqual(after['updated_at'],before['updated_at']);self.assertEqual(after['fact_priority'],0)
        self.store.save_note(None,'Residencia','Vivo en Hull.',True,identifier)
        self.assertEqual(self.note(identifier)['project_relevance'],{'1':'low'})
        self.store.save_note(None,'Residencia','Vivo en Hull.',True,identifier,project_relevance={})
        self.assertEqual(self.note(identifier)['project_relevance'],{})

    def test_new_metadata_is_saved_idempotently_and_legacy_fingerprints_still_replay(self):
        result,data=self.save(subgroup=' Hull ',project_relevance={'1':'off'},category='escuela')
        self.assertEqual(self.memory.save(data),result)
        self.assertEqual(self.note(result['id'])['subgroup'],'Hull')
        with self.assertRaises(MemoryRequestError):self.memory.save({**data,'subgroup':'Tec'})
        old,request=self.save();self.assertEqual(self.memory.save(request),old)

    def test_invalid_metadata_is_rejected_before_creating_a_note(self):
        before=len(self.store.notes(1))
        for extra in ({'subgroup':'x'*81},{'subgroup':'Hull\nTec'},{'project_relevance':{'999':'high'}},{'project_relevance':{'1':'unknown'}},{'project_relevance':[]},{'subgroup':123}):
            with self.subTest(extra=extra),self.assertRaises(ValueError):self.save(**extra)
        self.assertEqual(len(self.store.notes(1)),before)

    def test_project_affinity_changes_ranking_but_never_adds_notes_to_a_greeting(self):
        for index in range(8):self.store.save_note(None,'Python','Ejemplos Python con pruebas y funciones.',True,subgroup='Rhythm Runner')
        dobby=self.store.save_note(None,'Python','Ejemplos Python con pruebas y funciones.',True,subgroup='DOBBY')
        packet=self.store.prepare(1,'Explícame Python con pruebas y funciones')
        self.assertEqual(packet['memory']['items'][0]['id'],dobby)
        self.assertIn('proyecto actual',packet['memory']['items'][0]['reason'])
        self.assertLessEqual(packet['memory']['automatic_characters'],MAX_AUTO_CHARACTERS)
        self.assertLessEqual(len(packet['memory']['items']),6)
        self.assertNotIn(dobby,self.store.prepare(1,'Hola')['note_ids'])
        rhythm=self.store.prepare(1,'Explícame Python de Rhythm Runner')['memory']['items'][0]
        self.assertNotEqual(rhythm['id'],dobby);self.assertIn('nombrado',rhythm['reason'])

    def test_high_low_and_off_are_task_scoped_and_manual_pins_override_off(self):
        high=self.store.save_note(None,'Python','Ejemplos Python.',True,project_relevance={'1':'high'})
        low=self.store.save_note(None,'Python','Ejemplos Python.',True,project_relevance={'1':'low'})
        off=self.store.save_note(None,'Python','Ejemplos Python.',True,project_relevance={'1':'off'})
        packet=self.store.prepare(1,'Explica Python')
        self.assertIn(high,packet['note_ids']);self.assertNotIn(off,packet['note_ids'])
        if low in packet['note_ids']:self.assertGreater(packet['memory']['items'].index(next(n for n in packet['memory']['items'] if n['id']==low)),0)
        self.assertIn(off,self.store.prepare(1,'Explica Python',note_ids=[off])['note_ids'])
        self.assertNotIn(high,self.store.prepare(1,'Hola')['note_ids'])

    def test_excluding_latest_fact_never_resurrects_old_location(self):
        old,_=self.save(title='Residencia',body='Vivo en Hull.')
        current,_=self.save(title='Residencia',body='Vivo en México.',project_relevance={'1':'off'})
        packet=self.store.prepare(1,'Dónde vivo actualmente')
        self.assertNotIn(old['id'],packet['note_ids']);self.assertNotIn(current['id'],packet['note_ids'])
        self.assertIn(current['id'],self.store.prepare(1,'Dónde vivo',note_ids=[current['id']])['note_ids'])

    def test_relevance_metadata_never_widens_scope_or_enters_the_prompt(self):
        foreign=self.store.save_note(2,'Python','PROYECTO AJENO',True,project_relevance={'1':'high'})
        self.assertNotIn(foreign,self.store.prepare(1,'Python')['note_ids'])
        note=self.store.save_note(None,'Python','Ejemplos Python.',True,subgroup='SUBGRUPO-METADATO',project_relevance={'1':'high'})
        result=self.store.prepare(1,'Python')
        self.assertIn(note,result['note_ids']);self.assertNotIn('SUBGRUPO-METADATO',result['prompt']);self.assertNotIn('project_relevance',result['prompt'])


if __name__=='__main__':unittest.main()
