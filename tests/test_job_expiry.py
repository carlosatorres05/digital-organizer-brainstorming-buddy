"""Vacancy expiry uses only disposable local data and a controlled clock."""
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import threading
import unittest

from test_jobs import PROFILE
from test_chat import FakeProvider
from workbench.chat import ChatService
from workbench.core import Store
from workbench.jobs import JobSearch, london


class JobExpiryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='job-expiry-',dir=Path(__file__).parent)
        self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name);self.store=Store(root/'test.sqlite3');self.store.seed()
        folder=root/'empleo';folder.mkdir();(folder/'perfil.json').write_text(json.dumps(PROFILE),encoding='utf8')
        self.moment=datetime(2026,12,13,23,59,59,tzinfo=timezone.utc)
        self.provider=FakeProvider();chat=ChatService(self.store,providers={'ChatGPT':self.provider})
        def no_network(*args,**kwargs):raise AssertionError('Expiry must stay local')
        self.jobs=JobSearch(self.store,chat,folder,fetch=no_network,clock=lambda:self.moment)

    def item(self,name,closing):
        return {'title':name,'url':'https://example.org/jobs/'+name,'source':'Prueba local','closing':closing,
                'employer':'Empresa ficticia','location':'Hull','description':'Part time PLC technician, 15 hours per week.'}

    def add(self,name,closing,state='nueva'):
        identifiers,_=self.jobs._store_found('fixture',[self.item(name,closing)],self.jobs.criteria(),london(self.moment).date())
        identifier=identifiers[0]
        if state!='nueva':self.jobs.update_vacancy(identifier,state,'Evidencia ficticia de la prueba')
        return identifier

    def raw(self,identifier):
        with self.store.connection() as db:return dict(db.execute('SELECT * FROM job_vacancies WHERE id=?',(identifier,)).fetchone())

    def test_closing_day_stays_active_and_next_day_archives_all_unsent_states(self):
        identifiers=[self.add(name,'2026-12-13',state) for name,state in [('new','nueva'),('liked','interesa'),('prepared','preparada')]]
        self.assertEqual(len(self.jobs.state()['vacancies']),3)
        self.moment=datetime(2026,12,14,tzinfo=timezone.utc)
        state=self.jobs.state()
        self.assertEqual(state['vacancies'],[]);self.assertEqual(state['counts']['caducada'],3)
        archived=self.jobs.state(include_discarded=True)['vacancies']
        self.assertEqual({item['id'] for item in archived},set(identifiers))
        self.assertTrue(all(item['state']=='caducada' for item in archived))
        self.assertEqual(self.provider.calls,[])

    def test_sent_and_followup_survive_without_losing_evidence_or_drafts(self):
        sent=self.add('sent','2026-12-01','enviada');follow=self.add('follow','2026-12-01','seguimiento')
        expired=self.add('prepared','2026-12-01','preparada')
        with self.store.connection() as db:
            db.execute("INSERT INTO job_drafts(id,kind,title,content,vacancy_id,created_at) VALUES('draft','cover_letter','Carta ficticia','Texto conservado',?,?)",(expired,self.moment.isoformat()))
        before={identifier:self.raw(identifier) for identifier in (sent,follow,expired)}
        state=self.jobs.state()
        self.assertEqual({item['id'] for item in state['vacancies']},{sent,follow})
        self.assertEqual(state['drafts'][0]['content'],'Texto conservado')
        self.assertEqual(self.raw(sent),before[sent]);self.assertEqual(self.raw(follow),before[follow])
        for key in ('notes','description','closing','first_seen','last_seen'):self.assertEqual(self.raw(expired)[key],before[expired][key])
        self.assertEqual(self.provider.calls,[])

    def test_missing_invalid_and_future_dates_are_not_guessed(self):
        for index,closing in enumerate((None,'','por confirmar','2026-02-30','13/12/2026','2026-12-14')):self.add(str(index),closing)
        self.assertEqual(len(self.jobs.state()['vacancies']),6)
        self.assertNotIn('caducada',self.jobs.state()['counts'])

    def test_day_boundary_uses_london_summer_time(self):
        self.moment=datetime(2026,6,13,22,59,59,tzinfo=timezone.utc)
        identifier=self.add('summer','2026-06-13')
        self.assertEqual(self.jobs.state()['vacancies'][0]['id'],identifier)
        self.moment=datetime(2026,6,13,23,tzinfo=timezone.utc)  # 14 June 00:00 in London.
        self.assertEqual(self.jobs.state()['vacancies'],[])
        self.assertEqual(self.raw(identifier)['state'],'caducada')

    def test_repeated_and_concurrent_refreshes_append_only_one_automatic_event(self):
        identifier=self.add('old','2026-12-01','interesa')
        failures=[]
        def refresh():
            try:self.jobs.state()
            except Exception as error:failures.append(error)
        threads=[threading.Thread(target=refresh) for _ in range(3)]
        for thread in threads:thread.start()
        for thread in threads:thread.join(10);self.assertFalse(thread.is_alive())
        self.assertEqual(failures,[])
        self.jobs.state();history=json.loads(self.raw(identifier)['history'])
        self.assertEqual(len(history),2);self.assertEqual(history[0]['state'],'interesa')
        self.assertEqual(history[1]['reason'],'closing_date_passed');self.assertEqual(history[1]['previous_state'],'interesa')

    def test_reimport_cannot_resurrect_expired_vacancy_or_rewrite_its_audit(self):
        identifier=self.add('repeated','2026-12-01')
        self.jobs.state();history=self.raw(identifier)['history']
        new,seen=self.jobs._store_found('next',[self.item('repeated','2026-12-01')],self.jobs.criteria(),london(self.moment).date())
        self.assertEqual(new,[]);self.assertEqual(seen,[identifier]);self.assertEqual(self.jobs.state()['vacancies'],[])
        self.assertEqual(self.raw(identifier)['history'],history)

    def test_expiry_precedes_display_limit_counts_and_saved_featured_selection(self):
        items=[self.item('old-'+str(i),'2026-12-01') for i in range(305)]
        identifiers,_=self.jobs._store_found('fixture',items,self.jobs.criteria(),london(self.moment).date())
        report={'selection':{'items':[{'id':identifiers[0],'origin':'ChatGPT','reason':'Selección ficticia'}]}}
        with self.store.connection() as db:
            db.execute("INSERT INTO job_runs(id,trigger,started_at,status,report) VALUES('old-run','manual',?,'done',?)",(self.moment.isoformat(),json.dumps(report)))
        state=self.jobs.state()
        self.assertEqual(state['vacancies'],[]);self.assertEqual(state['counts']['caducada'],305)
        self.assertEqual(state['featured']['items'],[])
        with self.store.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM job_vacancies').fetchone()[0],305)
            self.assertEqual(json.loads(db.execute("SELECT report FROM job_runs WHERE id='old-run'").fetchone()[0]),report)


if __name__=='__main__':unittest.main()
