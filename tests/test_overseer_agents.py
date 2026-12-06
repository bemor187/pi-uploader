"""Free-cloud agent parsing, quota cooldown, and pinned routing. No network."""
import asyncio
import logging
import os
import tempfile
import unittest

os.environ["OVERSEER_DATA"] = tempfile.mkdtemp(prefix="overseer-agents-")
os.environ["AGENTS"] = "local=ollama:http://127.0.0.1:11434|qwen2.5:1.5b"
os.environ.setdefault("TASK_TOKEN", "unit-test-token")

from overseer import app, routing  # noqa: E402


SPEC = (
    "garlic=openai:http://192.168.1.200:8080|Qwen3.5-9B,"
    "msi=openai:http://msi:1234/v1|qwen,"
    "local=ollama:http://127.0.0.1:11434|qwen2.5:1.5b,"
    "groq=openai:https://api.groq.com/openai/v1|key=GROQ_API_KEY,"
    "cloudflare=openai:https://api.cloudflare.com/client/v4/accounts/ACCOUNT/ai/v1"
    "|@cf/meta/llama-3.3-70b-instruct-fp8-fast|key=CLOUDFLARE_API_TOKEN,"
    "gemini=openai:https://generativelanguage.googleapis.com/v1beta/openai"
    "|gemini-flash-latest|key=GEMINI_API_KEY,"
    "nvidia=openai:https://integrate.api.nvidia.com/v1"
    "|nvidia/nemotron-3.5-super-vl-120b-a12b|key=NVIDIA_API_KEY,"
    "openrouter=openai:https://openrouter.ai/api/v1"
    "|google/gemma-4-26b-a4b-it:free|key=OPENROUTER_API_KEY"
)


class ParseTests(unittest.TestCase):
    def test_key_and_model_either_order(self):
        agents = {a["name"]: a for a in routing.parse_agents(SPEC)}
        self.assertIsNone(agents["groq"]["model"])
        self.assertEqual(agents["groq"]["key_env"], "GROQ_API_KEY")
        self.assertEqual(agents["groq"]["url"], "https://api.groq.com/openai")
        self.assertEqual(agents["gemini"]["model"], "gemini-flash-latest")
        self.assertEqual(
            agents["gemini"]["url"],
            "https://generativelanguage.googleapis.com/v1beta/openai")
        self.assertTrue(agents["openrouter"]["free_only"])
        self.assertFalse(agents["garlic"]["free_only"])
        self.assertIsNone(agents["garlic"]["key_env"])
        # local openai still strips one trailing /v1
        self.assertEqual(agents["msi"]["url"], "http://msi:1234")

    def test_endpoints_gemini_has_no_extra_v1(self):
        agents = {a["name"]: a for a in routing.parse_agents(SPEC)}
        chat, models = routing.openai_endpoints(agents["gemini"]["url"])
        self.assertTrue(chat.endswith("/v1beta/openai/chat/completions"), chat)
        self.assertNotIn("/openai/v1/", chat)
        self.assertTrue(models.endswith("/v1beta/openai/models"), models)
        chat, models = routing.openai_endpoints(agents["groq"]["url"])
        self.assertEqual(chat, "https://api.groq.com/openai/v1/chat/completions")
        self.assertEqual(models, "https://api.groq.com/openai/v1/models")
        chat, _ = routing.openai_endpoints(agents["msi"]["url"])
        self.assertEqual(chat, "http://msi:1234/v1/chat/completions")

    def test_cloudflare_and_nvidia_stay_on_the_openai_path(self):
        agents = {a["name"]: a for a in routing.parse_agents(SPEC)}
        cf = agents["cloudflare"]
        nv = agents["nvidia"]
        self.assertEqual(cf["model"], "@cf/meta/llama-3.3-70b-instruct-fp8-fast")
        self.assertEqual(cf["key_env"], "CLOUDFLARE_API_TOKEN")
        self.assertFalse(cf["free_only"])
        self.assertEqual(
            cf["url"],
            "https://api.cloudflare.com/client/v4/accounts/ACCOUNT/ai")
        chat, models = routing.openai_endpoints(cf["url"])
        self.assertEqual(
            chat,
            "https://api.cloudflare.com/client/v4/accounts/ACCOUNT/ai/v1/chat/completions")
        self.assertEqual(
            models,
            "https://api.cloudflare.com/client/v4/accounts/ACCOUNT/ai/models/search"
            "?task=Text%20Generation&per_page=100")
        self.assertNotIn("/v1/models", models)
        self.assertEqual(nv["model"], "nvidia/nemotron-3.5-super-vl-120b-a12b")
        self.assertEqual(nv["key_env"], "NVIDIA_API_KEY")
        self.assertFalse(nv["free_only"])
        self.assertEqual(nv["url"], "https://integrate.api.nvidia.com")
        chat, models = routing.openai_endpoints(nv["url"])
        self.assertEqual(chat, "https://integrate.api.nvidia.com/v1/chat/completions")
        self.assertEqual(models, "https://integrate.api.nvidia.com/v1/models")

    def test_bad_key_is_dropped_and_not_logged(self):
        with self.assertLogs("overseer.routing", level=logging.WARNING) as caught:
            agents = routing.parse_agents(
                "groq=openai:https://api.groq.com/openai/v1|key=sk-not-a-name")
        self.assertEqual(agents, [])
        blob = "\n".join(caught.output)
        self.assertNotIn("sk-not-a-name", blob)
        self.assertIn("groq", blob)

    def test_openrouter_rejects_paid_model(self):
        agent = routing.parse_agents(
            "openrouter=openai:https://openrouter.ai/api/v1|gpt-4o|key=OPENROUTER_API_KEY")[0]
        self.assertEqual(routing.reject_model(agent, "gpt-4o"), "model not free")
        self.assertEqual(
            routing.reject_model(agent, "google/gemma-4-26b-a4b-it:free"), "")

    def test_gemini_model_ids_drop_models_prefix(self):
        ids = routing.list_model_ids({"data": [{"id": "models/gemini-flash-latest"}]})
        self.assertEqual(ids, ["gemini-flash-latest"])

    def test_cloudflare_search_ids_keep_the_at_name(self):
        ids = routing.list_model_ids({
            "result": [{
                "id": "00000000-0000-4000-8000-000000000001",
                "name": "@cf/meta/llama-3.3-70b-instruct-fp8-fast",
            }]
        })
        self.assertEqual(ids, ["@cf/meta/llama-3.3-70b-instruct-fp8-fast"])
        self.assertEqual(routing.list_model_ids({"result": None, "success": False}), [])
        ids = routing.list_model_ids({
            "data": [{"id": "models/gemini-flash-latest", "name": "Gemini Flash"}],
            "result": [{"id": "ignored", "name": "@cf/nope"}],
        })
        self.assertEqual(ids, ["gemini-flash-latest"])


class QuotaTests(unittest.TestCase):
    def test_429_and_quota_codes_cool_but_403_does_not(self):
        self.assertTrue(routing.is_quota(429, ""))
        self.assertTrue(routing.is_quota(400, '{"error":{"code":"insufficient_quota"}}'))
        self.assertTrue(routing.is_quota(400, '{"error":{"status":"RESOURCE_EXHAUSTED"}}'))
        self.assertTrue(routing.is_quota(400, '{"error":{"code":"rate_limit_exceeded"}}'))
        self.assertFalse(routing.is_quota(403, "error 1010"))
        self.assertFalse(routing.is_quota(403, '{"error":{"code":"insufficient_quota"}}'))
        self.assertFalse(routing.is_quota(500, "nope"))

    def test_exhaustion_status(self):
        self.assertEqual(routing.task_exhaustion(["groq: AgentBusy", "gemini: AgentBusy"]), 409)
        self.assertEqual(routing.task_exhaustion(["groq: AgentCooling"]), 429)
        self.assertEqual(
            routing.task_exhaustion(["groq: AgentBusy", "gemini: AgentCooling"]), 429)
        self.assertEqual(
            routing.task_exhaustion(["groq: AgentCooling", "gemini: RuntimeError"]), 503)
        self.assertEqual(routing.task_exhaustion(["groq: no model known"]), 503)
        self.assertEqual(routing.task_exhaustion([]), 503)


class RouteTests(unittest.TestCase):
    def test_cloud_agents_are_not_the_sticky_fallback(self):
        agents = routing.parse_agents(SPEC)
        state = {"agent:local": {"ok": False}, "agent:garlic": {"ok": False}}
        names = [a["name"] for a in routing.select_agents(agents, state)]
        self.assertEqual(names, ["msi", "local"])
        self.assertNotIn("openrouter", names)
        self.assertNotIn("gemini", names)
        self.assertNotIn("groq", names)
        self.assertNotIn("cloudflare", names)
        self.assertNotIn("nvidia", names)

    def test_healthy_local_order_unchanged(self):
        agents = routing.parse_agents(SPEC)
        names = [a["name"] for a in routing.select_agents(agents, {})]
        self.assertEqual(names, ["garlic", "msi", "local"])

    def test_cloud_slots_and_local_stays_one(self):
        agents = {a["name"]: a for a in routing.parse_agents(SPEC)}
        self.assertEqual(routing.agent_slots(agents["garlic"]), 1)
        self.assertEqual(routing.agent_slots(agents["msi"]), 1)
        self.assertEqual(routing.agent_slots(agents["groq"]), 5)
        self.assertEqual(routing.agent_slots(agents["nvidia"]), 2)
        self.assertEqual(routing.agent_slots(agents["cloudflare"]), 2)
        self.assertEqual(routing.agent_slots(agents["gemini"]), 2)
        self.assertEqual(routing.agent_slots(agents["openrouter"]), 2)
        previous = os.environ.get("AGENT_SLOTS")
        os.environ["AGENT_SLOTS"] = "garlic=9,groq=4,nvidia=0,openrouter=99"
        try:
            self.assertEqual(routing.agent_slots(agents["garlic"]), 1)
            self.assertEqual(routing.agent_slots(agents["groq"]), 4)
            self.assertEqual(routing.agent_slots(agents["nvidia"]), 2)
            self.assertEqual(
                routing.agent_slots(agents["openrouter"]), routing.MAX_CLOUD_SLOTS)
        finally:
            if previous is None:
                os.environ.pop("AGENT_SLOTS", None)
            else:
                os.environ["AGENT_SLOTS"] = previous


class AskTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        routing.reset_cooldowns()
        self._client = app.httpx.AsyncClient
        os.environ["UNIT_GEMINI_KEY"] = "unit-test-key"

    def tearDown(self):
        app.httpx.AsyncClient = self._client
        os.environ.pop("UNIT_GEMINI_KEY", None)
        routing.reset_cooldowns()

    def _agent(self):
        return routing.parse_agents(
            "gemini=openai:https://generativelanguage.googleapis.com/v1beta/openai"
            "|gemini-flash-latest|key=UNIT_GEMINI_KEY")[0]

    def _client_returning(self, status, body="{}"):
        captured = {}

        class Response:
            status_code = status
            text = body

            def json(self):
                return {"choices": [{"message": {"content": "ok"}}]}

        class Client:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def post(self, url, headers=None, json=None):
                captured["url"] = url
                captured["headers"] = headers or {}
                captured["json"] = json
                return Response()

        app.httpx.AsyncClient = Client
        return captured

    async def test_gemini_chat_sends_key_and_no_extra_v1(self):
        captured = self._client_returning(200)
        text = await app._ask(self._agent(), "gemini-flash-latest", "hi", "", 5)
        self.assertEqual(text, "ok")
        self.assertTrue(
            captured["url"].endswith("/v1beta/openai/chat/completions"), captured["url"])
        self.assertNotIn("/openai/v1/", captured["url"])
        self.assertEqual(captured["headers"].get("Authorization"), "Bearer unit-test-key")
        self.assertEqual(captured["json"]["model"], "gemini-flash-latest")

    async def test_cloudflare_chat_posts_the_at_name(self):
        os.environ["UNIT_CF_KEY"] = "unit-test-key"
        try:
            agent = routing.parse_agents(
                "cloudflare=openai:https://api.cloudflare.com/client/v4/accounts/ACCOUNT/ai/v1"
                "|@cf/meta/llama-3.3-70b-instruct-fp8-fast|key=UNIT_CF_KEY")[0]
            captured = self._client_returning(200)
            text = await app._ask(agent, agent["model"], "hi", "", 5)
        finally:
            os.environ.pop("UNIT_CF_KEY", None)
        self.assertEqual(text, "ok")
        self.assertEqual(
            captured["url"],
            "https://api.cloudflare.com/client/v4/accounts/ACCOUNT/ai/v1/chat/completions")
        self.assertEqual(
            captured["json"]["model"], "@cf/meta/llama-3.3-70b-instruct-fp8-fast")
        self.assertEqual(captured["headers"].get("Authorization"), "Bearer unit-test-key")
        self.assertNotIn("max_tokens", captured["json"])

    async def test_429_cools_and_does_not_keep_the_body(self):
        self._client_returning(429, '{"error":{"message":"unit-secret-body"}}')
        with self.assertRaises(app.AgentCooling) as caught:
            await app._ask(self._agent(), "gemini-flash-latest", "hi", "", 5)
        self.assertNotIn("unit-secret-body", str(caught.exception))
        self.assertGreater(routing.cooling_left("gemini"), 0)
        with self.assertRaises(app.AgentCooling):
            await app.ask(self._agent(), "gemini-flash-latest", "hi", "", 5, wait=False)

    async def test_403_is_a_real_failure(self):
        self._client_returning(403, "error 1010")
        with self.assertRaises(RuntimeError) as caught:
            await app._ask(self._agent(), "gemini-flash-latest", "hi", "", 5)
        self.assertEqual(str(caught.exception), "HTTP 403")
        self.assertLessEqual(routing.cooling_left("gemini"), 0)

    async def test_task_429_when_any_tried_agent_is_cooling(self):
        agents = routing.parse_agents(
            "garlic=openai:http://192.168.1.200:8080|Qwen3.5-9B,"
            "msi=openai:http://msi:1234|qwen")
        saved = app.AGENTS
        app.AGENTS = agents

        async def fake_ask(a, model, prompt, system="", timeout=30, wait=True):
            if a["name"] == "garlic":
                raise app.AgentBusy(a["name"])
            raise app.AgentCooling(a["name"])

        old_ask = app.ask
        app.ask = fake_ask
        try:
            with self.assertRaises(app.HTTPException) as caught:
                await app.task(app.Task(prompt="hi", wait=False))
        finally:
            app.ask = old_ask
            app.AGENTS = saved
        self.assertEqual(caught.exception.status_code, 429)
        self.assertIn("AgentCooling", str(caught.exception.detail))

    async def test_pinned_busy_is_409_and_unpinned_skips_cloud(self):
        agents = routing.parse_agents(SPEC)
        saved = app.AGENTS
        app.AGENTS = agents
        called = []

        async def fake_ask(a, model, prompt, system="", timeout=30, wait=True):
            called.append(a["name"])
            raise app.AgentBusy(a["name"])

        old_ask = app.ask
        app.ask = fake_ask
        try:
            with self.assertRaises(app.HTTPException) as pinned:
                await app.task(app.Task(prompt="hi", agent="garlic", wait=False))
            self.assertEqual(pinned.exception.status_code, 409)
            called.clear()
            app.init_db()
            with self.assertRaises(app.HTTPException) as unpinned:
                await app.task(app.Task(prompt="hi", wait=False))
        finally:
            app.ask = old_ask
            app.AGENTS = saved
        self.assertEqual(unpinned.exception.status_code, 409)
        self.assertEqual(called, ["garlic", "msi", "local"])

    async def test_groq_holds_five_chats_and_garlic_holds_one(self):
        app.AGENT_GATES.clear()
        groq = routing.parse_agents(
            "groq=openai:https://api.groq.com/openai/v1|key=GROQ_API_KEY")[0]
        garlic = routing.parse_agents(
            "garlic=openai:http://192.168.1.200:8080|Qwen3.5-9B")[0]
        release = asyncio.Event()
        started = []

        async def slow(a, model, prompt, system, timeout):
            started.append(a["name"])
            await release.wait()
            return "ok"

        old = app._ask
        app._ask = slow
        jobs = []
        try:
            jobs = [asyncio.create_task(app.ask(groq, "m", "hi", "", 5, wait=False))
                    for _ in range(5)]
            for _ in range(50):
                if started.count("groq") >= 5:
                    break
                await asyncio.sleep(0.01)
            self.assertEqual(started.count("groq"), 5)
            with self.assertRaises(app.AgentBusy):
                await app.ask(groq, "m", "hi", "", 5, wait=False)
            garlic_job = asyncio.create_task(
                app.ask(garlic, "m", "hi", "", 5, wait=False))
            jobs.append(garlic_job)
            for _ in range(50):
                if started.count("garlic") >= 1:
                    break
                await asyncio.sleep(0.01)
            self.assertEqual(started.count("garlic"), 1)
            with self.assertRaises(app.AgentBusy):
                await app.ask(garlic, "m", "hi", "", 5, wait=False)
            release.set()
            for job in jobs:
                self.assertEqual(await asyncio.wait_for(job, 1), "ok")
        finally:
            release.set()
            app._ask = old
            for job in jobs:
                job.cancel()
            app.AGENT_GATES.clear()

    async def test_paid_openrouter_model_is_not_sent(self):
        agents = routing.parse_agents(
            "openrouter=openai:https://openrouter.ai/api/v1|gpt-4o|key=UNIT_GEMINI_KEY")
        saved = app.AGENTS
        app.AGENTS = agents

        async def fake_ask(*args, **kwargs):
            raise AssertionError("paid model was sent")

        old_ask = app.ask
        app.ask = fake_ask
        try:
            app.init_db()
            with self.assertRaises(app.HTTPException) as caught:
                await app.task(app.Task(prompt="hi", agent="openrouter", model="gpt-4o"))
        finally:
            app.ask = old_ask
            app.AGENTS = saved
        self.assertEqual(caught.exception.status_code, 503)
        self.assertIn("model not free", str(caught.exception.detail))


if __name__ == "__main__":
    unittest.main(verbosity=2)
