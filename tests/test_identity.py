"""0.1.100: names chosen by each person, and AI connections with an API key kept in .env."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError

from test_chat import FakeProvider
from workbench import api_keys, connections, identity
from workbench.chat import ChatError, ChatService
from workbench.core import Store


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class FakeWeb:
    """Answers like the three companies, without the internet. Remembers each request."""

    def __init__(self, status=200):
        self.status, self.requests = status, []

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        if self.status != 200:
            raise HTTPError(request.full_url, self.status, "no", {}, io.BytesIO(b'{"error":{"message":"bad key sk-abcdefghijklmnop"}}'))
        url = request.full_url
        if url.endswith("/v1/models"):
            body = {"data": [{"id": "gpt-5-mini"}, {"id": "gpt-5"}, {"id": "gpt-4o-mini-tts"}, {"id": "text-embedding-3-small"}]}
        elif "anthropic.com/v1/models" in url:
            body = {"data": [{"id": "claude-sonnet-9", "display_name": "Claude Sonnet 9"}, {"id": "claude-haiku-9", "display_name": "Claude Haiku 9"}]}
        elif url.endswith("pageSize=100"):
            body = {"models": [{"name": "models/gemini-9-pro", "supportedGenerationMethods": ["generateContent"]},
                               {"name": "models/gemini-9-flash", "displayName": "Gemini 9 Flash", "supportedGenerationMethods": ["generateContent"]},
                               {"name": "models/text-embedding-004", "supportedGenerationMethods": ["embedContent"]}]}
        elif url.endswith("/chat/completions"):
            body = {"choices": [{"message": {"content": "hola desde OpenAI"}}], "usage": {"prompt_tokens": 3, "completion_tokens": 4}}
        elif url.endswith("/v1/messages"):
            body = {"content": [{"type": "text", "text": "hola desde Claude"}], "usage": {"input_tokens": 3, "output_tokens": 4}}
        else:
            body = {"candidates": [{"content": {"parts": [{"text": "pensando", "thought": True}, {"text": "hola desde Gemini"}]}}]}
        return Response(json.dumps(body).encode("utf-8"))


OPENAI = "sk-test" + "A" * 30
ANTHROPIC = "sk-ant-test" + "B" * 30
GOOGLE = "AIzaTest" + "C" * 30


class Names(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        (Path(self.folder.name) / "data").mkdir()
        self.store = Store(Path(self.folder.name) / "data" / "workbench.sqlite3")
        self.store.seed()
        self.addCleanup(self.folder.cleanup)
        self.addCleanup(identity.reset)

    def test_a_new_install_asks_for_setup_and_fills_the_chosen_names(self):
        view = identity.load(self.store)
        self.assertFalse(view["setup_done"])
        self.assertEqual(view["assistant"], "DOBBY")
        self.assertEqual(view["free_mode"], "Modo libre")
        with self.assertRaises(identity.IdentityError):
            identity.save(self.store, {"assistant": "Nube"}, finish=True)  # No name yet.
        identity.save(self.store, {"owner": "  Ana   María ", "assistant": "Nube", "free_mode": "Modo taller"}, finish=True)
        self.assertTrue(identity.load(self.store)["setup_done"])
        self.assertEqual(identity.fill("{{owner}} habla con {{assistant}} en {{free_mode}}."), "Ana María habla con Nube en Modo taller.")
        self.assertEqual(json.loads('"' + identity.fill_json('di \\"{{owner}}\\"') + '"'), 'di "Ana María"')

    def test_names_are_checked(self):
        identity.load(self.store)
        for bad in ({"owner": ""}, {"owner": "x" * 41}, {"assistant": "{{owner}}"}, {"free_mode": "<b>"}, {"language": "xx"}):
            with self.subTest(bad=bad), self.assertRaises(identity.IdentityError):
                identity.save(self.store, bad)

    def test_an_install_with_chats_keeps_its_names_without_setup(self):
        chat = ChatService(self.store, provider=FakeProvider())
        with self.store.connection() as db:
            db.execute("INSERT INTO chat_conversations(id,project_id,title,created_at,updated_at) VALUES('c',1,'x','t','t')")
        profile = Path(self.folder.name) / "data" / "empleo"
        profile.mkdir(parents=True)
        (profile / "perfil.json").write_text(json.dumps({"person": {"full_name": "Lucía Pérez"}}), encoding="utf-8")
        view = identity.load(self.store)
        self.assertTrue(view["setup_done"])
        self.assertEqual((view["owner"], view["free_mode"]), ("Lucía", identity.LEGACY_FREE_MODE))
        self.assertIsNotNone(chat)

    def test_an_ai_receives_the_names_filled_in(self):
        identity.load(self.store)
        identity.save(self.store, {"owner": "Ana"})
        fake = FakeProvider()
        named = identity.Named(fake)
        named.complete("Hola {{owner}}", [{"role": "user", "content": "soy {{owner}}"}], "m", "e")
        self.assertEqual((fake.calls[-1]["prompt"], fake.calls[-1]["history"][0]["content"]), ("Hola Ana", "soy Ana"))
        self.assertEqual(named.config(), fake.config())  # Everything else is the connection's own.


class Keys(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.env = Path(self.folder.name) / ".env"

    def test_env_keeps_other_lines_and_removes_one(self):
        self.env.write_text("# mío\nOTRA=1\nOPENAI_API_KEY=viejo\n", encoding="utf-8")
        api_keys.write_env(self.env, "OPENAI_API_KEY", OPENAI)
        api_keys.write_env(self.env, "GEMINI_API_KEY", GOOGLE)
        self.assertEqual(api_keys.read_env(self.env), {"OTRA": "1", "OPENAI_API_KEY": OPENAI, "GEMINI_API_KEY": GOOGLE})
        api_keys.write_env(self.env, "OPENAI_API_KEY", None)
        self.assertEqual(api_keys.read_env(self.env), {"OTRA": "1", "GEMINI_API_KEY": GOOGLE})
        self.assertTrue(self.env.read_text(encoding="utf-8").startswith("# mío"))

    def test_a_bad_key_is_refused_before_any_request(self):
        web = FakeWeb()
        for provider, key in (("ChatGPT", "hola"), ("Claude", OPENAI), ("ChatGPT", "sk-a b" + "x" * 30), ("Grok", OPENAI)):
            with self.subTest(provider=provider), self.assertRaises(ValueError):
                api_keys.test_key(provider, key, web)
        self.assertEqual(web.requests, [])

    def test_test_lists_chat_models_only_and_never_shows_the_key(self):
        web = FakeWeb()
        result = api_keys.test_key("ChatGPT", OPENAI, web)
        self.assertEqual((result["models"], result["default_model"]), (2, "gpt-5-mini"))
        self.assertNotIn(OPENAI, json.dumps(result))
        self.assertEqual(web.requests[0].get_method(), "GET")  # Listing models sends no message.
        self.assertEqual(api_keys.test_key("Gemini", GOOGLE, web)["default_model"], "gemini-9-flash")
        self.assertNotIn(GOOGLE, web.requests[-1].full_url)  # The Google key travels in a header, not in the address.
        refused = FakeWeb(401)
        with self.assertRaises(api_keys.KeyError_) as error:
            api_keys.test_key("ChatGPT", OPENAI, refused)
        self.assertNotIn("abcdefghijklmnop", str(error.exception))

    def test_the_three_companies_answer_through_their_client(self):
        web = FakeWeb()
        api_keys.write_env(self.env, "OPENAI_API_KEY", OPENAI)
        api_keys.write_env(self.env, "ANTHROPIC_API_KEY", ANTHROPIC)
        api_keys.write_env(self.env, "GEMINI_API_KEY", GOOGLE)
        for provider, text in (("ChatGPT", "hola desde OpenAI"), ("Claude", "hola desde Claude"), ("Gemini", "hola desde Gemini")):
            client = api_keys.ApiKeyClient(provider, self.env, web)
            configuration = client.config()
            self.assertTrue(configuration["available"])
            self.assertEqual(configuration["auth_type"], api_keys.AUTH_TYPE)
            self.assertNotIn(api_keys.read_env(self.env)[api_keys.SERVICES[provider]["variable"]], json.dumps(configuration))
            answer = client.complete("hola", [{"role": "user", "content": "antes"}])
            self.assertEqual(answer["answer"], text)
            body = json.loads(web.requests[-1].data)
            self.assertIn("antes", json.dumps(body))
        with self.assertRaises(ChatError):
            api_keys.ApiKeyClient("Claude", self.env, web).complete("hola", [], "claude-que-no-existe")

    def test_without_a_key_the_connection_says_what_is_missing(self):
        configuration = api_keys.ApiKeyClient("Claude", self.env, FakeWeb()).config()
        self.assertFalse(configuration["available"])
        self.assertTrue(configuration["needs_key"])


class Switching(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.store = Store(Path(self.folder.name) / "workbench.sqlite3")
        self.store.seed()
        self.env = Path(self.folder.name) / ".env"
        self.chat = ChatService(self.store, providers={"ChatGPT": FakeProvider()})
        self.service = connections.Connections(self.store, self.chat, self.env)
        self.web = FakeWeb()
        api_keys.urlopen, self.real = self.web, api_keys.urlopen
        self.addCleanup(setattr, api_keys, "urlopen", self.real)

    def test_saving_a_key_switches_the_running_chat_and_removing_it_goes_back(self):
        with self.assertRaises(ValueError):
            self.service.set_method({"provider": "Gemini", "method": "api_key"})  # No key yet.
        view = self.service.save_key({"provider": "Gemini", "key": GOOGLE})
        gemini = next(item for item in view["connections"] if item["provider"] == "Gemini")
        self.assertEqual((gemini["method"], gemini["key_saved"], gemini["key_hint"]), ("api_key", True, "…" + GOOGLE[-4:]))
        self.assertNotIn(GOOGLE, json.dumps(view))
        self.assertIsInstance(self.chat.providers["Gemini"].adapter, api_keys.ApiKeyClient)
        self.assertEqual(api_keys.read_env(self.env)["GEMINI_API_KEY"], GOOGLE)
        self.service.set_method({"provider": "Gemini", "method": "off"})
        self.assertNotIn("Gemini", self.chat.providers)
        self.service.remove_key({"provider": "Gemini"})
        self.assertNotIn("GEMINI_API_KEY", api_keys.read_env(self.env))

    def test_a_key_that_fails_is_not_saved(self):
        api_keys.urlopen = FakeWeb(401)
        with self.assertRaises(ValueError):
            self.service.save_key({"provider": "Claude", "key": ANTHROPIC})
        self.assertFalse(self.env.exists())
        self.assertEqual(connections.method(self.store, "Claude"), "login")


if __name__ == "__main__":
    unittest.main()


class Routes(unittest.TestCase):
    """The page's side: names filled in every reply, and the setup routes never return a key."""
    request = __import__("test_chat").ChatTests.request

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.store = Store(Path(self.tmp.name) / "chat.sqlite3")
        self.store.seed()
        self.chat = ChatService(self.store, FakeProvider())
        identity.load(self.store)
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(identity.reset)

    def test_setup_routes_and_filled_replies(self):
        code, view = self.request("GET", "/api/setup")
        self.assertEqual(code, 200)
        self.assertFalse(view["identity"]["setup_done"])
        self.assertEqual([item["provider"] for item in view["connections"]], ["ChatGPT", "Claude", "Gemini"])
        self.assertEqual(self.request("POST", "/api/setup/identity", {"owner": "", "finish": True})[0], 400)
        code, saved = self.request("POST", "/api/setup/identity", {"owner": "Ana \"la\" jefa", "free_mode": "Taller", "finish": True})
        self.assertEqual((code, saved["identity"]["setup_done"]), (200, True))
        with self.store.connection() as db:
            db.execute("UPDATE projects SET name='Cosas de {{owner}} en {{free_mode}}' WHERE id=1")
        code, state = self.request("GET", "/api/state")
        self.assertIn('Cosas de Ana "la" jefa en Taller', [item["name"] for item in state["projects"]])
        code, refused = self.request("POST", "/api/setup/key/test", {"provider": "Claude", "key": "no-es-clave"})
        self.assertEqual(code, 400)
        self.assertNotIn("no-es-clave", refused["error"])
