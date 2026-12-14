"""Only disposable local files and fake Codex RPC; no accounts, model calls or user data."""
import io
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
import uuid
from unittest.mock import patch

from test_chat import FakeRpc, FakeProvider
from workbench import elf
from workbench.core import Store
from workbench.chat import ChatService, ChatError
from workbench.codex_client import CodexClient, JsonRpcProcess, DISABLED_FEATURES
from workbench.local_files import LocalFiles, TOOLS


class FilesTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix="dobby-files-",dir=Path(__file__).parent)
        self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name).resolve()
        self.app=self.root/'app';self.app.mkdir();self.folder=self.root/'documents';self.folder.mkdir()
        self.workshop=elf.Workshop(self.app,self.app/'data',seconds=0.1)
        self.session=self.workshop.session(str(uuid.uuid4()),'conversation',automatic=True,provider='ChatGPT')
        self.files=LocalFiles(self.session)
        self.sample=self.folder/'assignment.py';self.sample.write_text('print("hello")\n',encoding='utf-8')

    def call(self,name,args,identity=None):
        return self.files.call({'callId':identity or str(uuid.uuid4()),'tool':'dobby_'+name,'arguments':args})

    def test_ordinary_listing_read_and_search_have_no_approval(self):
        with patch.object(self.session.approvals,'wait',side_effect=AssertionError('Should not ask')):
            listed=self.call('list_directory',{'path':str(self.folder)})
            self.assertIn('assignment.py',listed['contentItems'][0]['text'])
            read=self.call('read_file',{'path':str(self.sample),'offset':0,'limit':5})
            self.assertEqual(json.loads(read['contentItems'][0]['text'])['text'],'print')
            search=self.call('search_files',{'path':str(self.folder),'query':'hello','contents':True})
            self.assertIn('assignment.py',search['contentItems'][0]['text'])
        self.assertTrue(all(row['outcome']=='allowed' and row['ok'] for row in self.session.public_actions()))

    def test_credentials_data_backups_and_symlinks_are_not_listed_or_read(self):
        for folder in (self.folder/'.ssh',self.folder/'DOBBY-respaldo',self.app/'data'):
            folder.mkdir(parents=True,exist_ok=True);(folder/'private.txt').write_text('SECRET',encoding='utf-8')
            self.assertFalse(self.call('read_file',{'path':str(folder/'private.txt')})['success'])
        (self.folder/'.env').write_text('SECRET',encoding='utf-8')
        listing=self.call('list_directory',{'path':str(self.folder)})['contentItems'][0]['text']
        self.assertNotIn('.ssh',listing);self.assertNotIn('DOBBY-respaldo',listing);self.assertNotIn('.env',listing)
        found=self.call('search_files',{'path':str(self.folder),'query':'SECRET','contents':True})
        self.assertNotIn('SECRET',found['contentItems'][0]['text'])
        link=self.folder/'alias.txt'
        try:link.symlink_to(self.folder/'.env')
        except OSError:return  # Creating symlinks may require Windows developer mode; policy tests cover realpath too.
        self.assertFalse(self.call('read_file',{'path':str(link)})['success'])

    def test_automatic_text_changes_can_be_undone_without_a_prompt(self):
        with patch.object(self.session.approvals,'wait',side_effect=AssertionError('Should not ask')):
            result=self.call('edit_file',{'path':str(self.sample),'old':'hello','new':'goodbye'})
            self.assertTrue(result['success']);self.assertIn('goodbye',self.sample.read_text())
            created=self.folder/'notes.txt'
            self.assertTrue(self.call('create_file',{'path':str(created),'content':'local notes'})['success'])
        self.assertTrue(self.session.acted);self.assertEqual(len(self.session.changes.changed()),2)
        restored=self.workshop.undo(self.session.request_id)
        self.assertEqual(len(restored['restored']),2);self.assertIn('hello',self.sample.read_text());self.assertFalse(created.exists())
        self.assertIn('assignment.py',self.session.summary())

    def test_claude_hook_path_also_copies_before_automatic_write(self):
        action=elf.Action(elf.WRITE,'Edit',path=str(self.sample),old='hello',new='bye',key='hook')
        self.assertEqual(self.session.screen(action)[0],elf.ALLOW)
        self.sample.write_text('print("bye")\n',encoding='utf-8');self.session.finished('hook',True)
        self.assertEqual(self.session.changes.changed(),[str(self.sample)])
        self.assertTrue(self.workshop.undo(self.session.request_id)['restored'])

    def test_failed_backup_manifest_prevents_writes(self):
        with patch.object(self.session.changes,'_save',return_value=False):
            result=self.call('edit_file',{'path':str(self.sample),'old':'hello','new':'bye'})
        self.assertFalse(result['success']);self.assertIn('hello',self.sample.read_text())

    def test_dangerous_write_command_and_web_still_wait_and_can_be_denied(self):
        command=elf.Action(elf.COMMAND,'Bash',command='echo local',key='cmd')
        page=elf.Action(elf.WEB,'WebSearch',command='public docs',key='web')
        risky=self.folder/'run.ps1'
        with patch.object(self.session.approvals,'wait',return_value='deny') as wait:
            self.assertFalse(self.session.authorize(command).allowed);self.assertFalse(self.session.authorize(page).allowed)
            self.assertFalse(self.call('create_file',{'path':str(risky),'content':'echo test'})['success'])
        self.assertEqual(wait.call_count,3);self.assertFalse(risky.exists())

    def test_legacy_session_asks_before_reading_another_folder(self):
        legacy=self.workshop.session(str(uuid.uuid4()),'legacy')
        with patch.object(legacy.approvals,'wait',return_value='deny'):
            result=LocalFiles(legacy).call({'callId':'r','tool':'dobby_read_file','arguments':{'path':str(self.sample)}})
        self.assertFalse(result['success']);self.assertNotIn('hello',result['contentItems'][0]['text'])

    def test_deduplication_bad_arguments_and_relative_paths(self):
        args={'path':str(self.sample),'old':'hello','new':'bye'}
        first=self.call('edit_file',args,'same');second=self.call('edit_file',args,'same')
        self.assertEqual(first,second);self.assertEqual(len(self.session.public_actions()),1)
        with self.assertRaises(ValueError):self.call('edit_file',{**args,'new':'other'},'same')
        for name,args in [('read_file',{'path':'relative.txt'}),('read_file',{'path':str(self.sample),'limit':True}),('shell',{'command':'whoami'}),('read_file',{'path':str(self.sample),'unknown':True})]:
            self.assertFalse(self.call(name,args)['success'])

    def test_limits_stop_and_binary_input(self):
        self.sample.write_bytes(b'\0binary')
        self.assertFalse(self.call('read_file',{'path':str(self.sample)})['success'])
        self.files.used=60000
        self.assertFalse(self.call('list_directory',{'path':str(self.folder)})['success'])
        self.files.used=0;self.session.approvals.stop(self.session.request_id)
        self.assertFalse(self.call('list_directory',{'path':str(self.folder)})['success'])

    def test_images_and_documents_use_existing_extractors(self):
        document=self.folder/'task.pdf';document.write_bytes(b'fake PDF fixture')
        with patch('workbench.local_files.extract_pdf',return_value='Assessment requirements'):
            self.assertIn('Assessment requirements',self.call('read_file',{'path':str(document)})['contentItems'][0]['text'])
        from PIL import Image
        picture=self.folder/'sample.png';Image.new('RGB',(8,8)).save(picture)
        self.assertFalse(self.call('read_file',{'path':str(picture)})['success'])
        self.files.images=True;self.assertEqual(self.call('read_file',{'path':str(picture)})['contentItems'][1]['type'],'inputImage')


class ToolsRpc(FakeRpc):
    def __init__(self,path,**kwargs):super().__init__(**kwargs);self.path=path;self.sent=[]
    def send(self,message):self.sent.append(message)
    def call(self,method,params,timeout=None):
        result=super().call(method,params,timeout)
        if method=='turn/start':
            tool={'threadId':'test-thread','turnId':'test-turn','callId':'read-1','tool':'dobby_read_file','arguments':{'path':str(self.path)}}
            self.events[:0]=[{'method':'item/started','params':{'threadId':'test-thread','turnId':'test-turn','item':{'type':'dynamicToolCall','id':'read-1','tool':'dobby_read_file'}}},
                            {'method':'item/tool/call','id':99,'params':tool}]
        return result


class CodexFileToolsTests(unittest.TestCase):
    setUp=FilesTests.setUp
    def test_codex_turn_uses_only_controlled_tools_and_normal_chat_still_has_none(self):
        rpc=ToolsRpc(self.sample);client=CodexClient(self.root/'runtime',transport_factory=lambda:rpc)
        answer=client.complete('Read assignment',[],tools=self.session)
        self.assertEqual(answer['answer'],'OK');self.assertTrue(rpc.sent[0]['result']['success'])
        self.assertIn('hello',rpc.sent[0]['result']['contentItems'][0]['text'])
        thread=next(p for m,p in rpc.calls if m=='thread/start')
        self.assertEqual(thread['dynamicTools'],TOOLS);self.assertEqual(thread['sandbox'],'read-only')
        self.assertEqual(set(thread['config']['features']),set(DISABLED_FEATURES)-{'code_mode','code_mode_host'})
        self.assertEqual(thread['config']['web_search'],'disabled');self.assertIn('shell_tool',thread['config']['features'])
        normal=FakeRpc();CodexClient(self.root/'runtime',transport_factory=lambda:normal).complete('Hi',[])
        self.assertEqual(next(p for m,p in normal.calls if m=='thread/start')['dynamicTools'],[])

    def test_protected_read_returns_no_content_and_native_command_is_rejected(self):
        private=self.app/'data'/'secret.txt';private.write_text('NEVER SEND',encoding='utf-8')
        rpc=ToolsRpc(private);CodexClient(self.root/'runtime',transport_factory=lambda:rpc).complete('Read',[],tools=self.session)
        self.assertFalse(rpc.sent[0]['result']['success']);self.assertNotIn('NEVER SEND',json.dumps(rpc.sent))
        with self.assertRaises(ChatError):
            CodexClient(self.root/'runtime',transport_factory=lambda:FakeRpc(tool=True)).complete('Run',[],tools=self.session)

    def test_transport_handles_callback_before_rpc_reply_and_denies_other_requests(self):
        rpc=JsonRpcProcess(self.root/'runtime');sent=[];rpc.send=sent.append
        rpc.request_handler=lambda params:{'success':False,'contentItems':[{'type':'inputText','text':'denied'}]}
        rpc.messages.put({'id':99,'method':'item/tool/call','params':{}});rpc.messages.put({'id':1,'result':{'turn':{'id':'t'}}})
        self.assertEqual(rpc.call('turn/start',{}),{'turn':{'id':'t'}});self.assertFalse(sent[1]['result']['success'])
        rpc.messages.put({'id':100,'method':'item/commandExecution/requestApproval','params':{}})
        with self.assertRaises(ChatError):rpc._next(time.monotonic()+1)
        self.assertIn('error',sent[-1])

    def test_activation_is_bound_to_conversation_and_expires_on_restart(self):
        store=Store(self.root/'chat.sqlite3');store.seed();provider=FakeProvider();chat=ChatService(store,provider)
        conversation=str(uuid.uuid4());spec={'project_id':1,'conversation_id':conversation,'id':str(uuid.uuid4()),'task':'Hi','persona':'elfo'}
        grant=chat.elf_activate({'project_id':1,'conversation_id':conversation,'policy':'local-v1'})['proof']
        request=chat._request({**spec,'elf_access':grant});self.assertEqual(request['elf_access'],grant)
        for service,data in [(chat,{**spec,'conversation_id':str(uuid.uuid4())}),(ChatService(store,provider),spec)]:
            with self.assertRaises(ChatError):service.plan({**data,'elf_access':grant})
        self.assertEqual(provider.calls,[])

    def test_completed_request_can_be_recovered_with_an_expired_grant(self):
        store=Store(self.root/'chat.sqlite3');store.seed();provider=FakeProvider();chat=ChatService(store,provider)
        conversation=str(uuid.uuid4());spec={'project_id':1,'conversation_id':conversation,'id':str(uuid.uuid4()),'task':'Hi','persona':'elfo','provider':'ChatGPT'}
        grant=chat.elf_activate({'project_id':1,'conversation_id':conversation,'policy':'local-v1'})['proof']
        result=chat.send({**spec,'elf_access':grant});restarted=ChatService(store,provider)
        self.assertTrue(restarted.plan({**spec,'elf_access':grant})['cached'])
        self.assertEqual(restarted.send({**spec,'elf_access':grant})['id'],result['id'])
        new_grant=restarted.elf_activate({'project_id':1,'conversation_id':conversation,'policy':'local-v1'})['proof']
        self.assertEqual(restarted.send({**spec,'elf_access':new_grant})['id'],result['id'])
        self.assertEqual(len(provider.calls),1);self.assertNotIn(grant,provider.calls[0]['prompt'])

    def test_stop_interrupts_an_idle_transport_without_waiting_for_events(self):
        rpc=JsonRpcProcess(self.root/'runtime');sent=[];rpc.send=sent.append
        stopped=threading.Event();rpc.stop_requested=stopped.is_set;rpc.interrupt_params=lambda:{'threadId':'t','turnId':'u'}
        failures=[]
        def wait():
            try:rpc._next(time.monotonic()+1800)
            except ChatError as error:failures.append(error)
        worker=threading.Thread(target=wait);worker.start();stopped.set();worker.join(1)
        self.assertFalse(worker.is_alive());self.assertEqual(len(failures),1);self.assertEqual(sent[0]['method'],'turn/interrupt')

    def test_a_partial_failed_write_still_has_an_undo_copy(self):
        original=Path.write_bytes
        def fail(path,data):
            if path==self.sample:
                original(path,data[:5]);raise OSError('simulated disk failure')
            return original(path,data)
        with patch.object(Path,'write_bytes',fail):
            result=self.files.call({'callId':'partial','tool':'dobby_edit_file','arguments':{'path':str(self.sample),'old':'hello','new':'goodbye'}})
        self.assertFalse(result['success']);self.assertTrue(self.session.changes.changed())
        self.assertTrue(self.workshop.undo(self.session.request_id)['restored']);self.assertIn('hello',self.sample.read_text())


if __name__=='__main__':unittest.main()
