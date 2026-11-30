"""Admin routes refuse cross-site requests and rebound Host headers (audit H2)."""

import pytest
from fastapi.testclient import TestClient
from netllm_agent.admin import is_trusted_admin_host
from netllm_agent.app import create_app
from netllm_core.models import NetllmConfig

EVIL = {"Origin": "http://evil.example", "Referer": "http://evil.example/"}


def _app() -> TestClient:
    cfg = NetllmConfig()
    cfg.agent.listen = "127.0.0.1:11400"
    return TestClient(create_app(cfg))


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/netllm/v1/admin/drain", {"draining": True}),
        ("/netllm/v1/admin/config", {"swarm": {"cluster_token": "attacker"}}),
    ],
)
def test_admin_rejects_cross_origin_even_with_plain_text_body(path, body):
    client = _app()
    r = client.post(
        path,
        content=str(body).replace("'", '"'),
        headers={**EVIL, "Content-Type": "text/plain"},
    )
    assert r.status_code == 403
    assert not client.app.state.service.draining
    assert client.app.state.config.swarm.cluster_token == ""


def test_admin_rejects_cross_site_fetch_metadata():
    client = _app()
    r = client.get("/netllm/v1/config", headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403


def test_admin_rejects_rebound_host_header():
    client = _app()
    assert (
        client.get("/netllm/v1/config", headers={"Host": "evil.example"}).status_code
        == 403
    )
    assert (
        client.get("/netllm/v1/config", headers={"Host": "localhost:11400"}).status_code
        == 200
    )


def test_admin_json_routes_require_json_content_type():
    client = _app()
    r = client.post(
        "/netllm/v1/admin/drain",
        content='{"draining": true}',
        headers={"Content-Type": "text/plain"},
    )
    assert r.status_code == 415
    assert (
        client.post("/netllm/v1/admin/drain", json={"draining": True}).status_code
        == 200
    )


def test_heartbeat_requires_json_content_type():
    client = _app()
    r = client.post(
        "/netllm/v1/heartbeat",
        content='{"agent_id": "p", "listen_url": "http://192.168.1.9:11400"}',
        headers={"Content-Type": "text/plain"},
    )
    assert r.status_code == 415
    assert (
        client.post(
            "/netllm/v1/heartbeat",
            json={
                "agent_id": "p",
                "listen_url": "http://192.168.1.9:11400",
                "max_concurrency": "abc",
            },
        ).status_code
        == 204
    )


def test_same_origin_admin_request_still_allowed():
    client = _app()
    headers = {"Origin": "http://testserver", "Sec-Fetch-Site": "same-origin"}
    assert client.get("/netllm/v1/config", headers=headers).status_code == 200


@pytest.mark.parametrize(
    ("host", "trusted"),
    [
        ("127.0.0.1", True),
        ("::1", True),
        ("192.168.1.20", True),
        ("localhost", True),
        ("myhost.local", True),
        ("myhost.lan", True),
        ("evil.example", False),
        ("rebind.localhost.evil.example", False),
        ("", False),
    ],
)
def test_trusted_admin_hostnames(monkeypatch, host, trusted):
    monkeypatch.setattr("netllm_agent.admin._trusted_admin_hostnames", None)
    monkeypatch.setattr("socket.gethostname", lambda: "myhost")
    assert is_trusted_admin_host(host) is trusted
