"""The cluster token never doubles as a cloud API key (audit M1)."""

from netllm_agent.service import AgentService
from netllm_agent.taxonomy import Surface
from netllm_core import health
from netllm_core.models import NetllmConfig

TOKEN = "cluster-secret-token"


def test_cluster_token_is_not_forwarded_as_cloud_api_key(monkeypatch):
    calls = []

    class Resp:
        status_code = 401
        text = ""

        def json(self):
            return {"data": []}

    class FakeClient:
        def get(self, url, **kwargs):
            calls.append((url, kwargs.get("headers")))
            return Resp()

    monkeypatch.setattr(health, "_sync_client", FakeClient())
    cfg = NetllmConfig()
    cfg.swarm.cluster_token = TOKEN
    cfg.swarm.require_token_for_inference = True
    cfg.cloud.enabled = True
    svc = AgentService(cfg)
    payload = {"model": "some-model", "messages": []}

    for headers in ({"authorization": f"Bearer {TOKEN}"}, {"x-api-key": TOKEN}):
        plan = svc.build_request_plan(payload, headers, surface=Surface.CHAT)
        assert plan.headers == {}
        extras = svc._legacy_openai_cloud_backend(svc._openai_api_key(plan.headers))
        assert extras == []

    # A real vendor key still goes through untouched.
    plan = svc.build_request_plan(
        payload, {"authorization": "Bearer sk-vendor"}, surface=Surface.CHAT
    )
    assert plan.headers == {"authorization": "Bearer sk-vendor"}
    assert calls == []


def test_overlong_hops_header_is_not_a_server_error():
    assert AgentService._incoming_hops({"x-netllm-hops": "9" * 5000}) == 0
