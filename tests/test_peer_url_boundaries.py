"""Where a cluster token may be sent: peer address classes (audit H1)."""

import asyncio

import pytest
from netllm_agent.service import AgentService
from netllm_core.models import NetllmConfig
from netllm_discovery.lan import is_acceptable_peer_url, is_discovered_peer_url
from netllm_discovery.swarm import PeerRecord, SwarmRegistry

TOKEN = "cluster-secret-token"


@pytest.mark.parametrize(
    ("url", "acceptable", "discoverable"),
    [
        ("http://192.168.1.20:11400", True, True),
        ("http://10.0.0.5:11400/", True, True),
        ("http://100.64.0.2:11400", True, True),  # CGNAT / Tailscale
        (
            "http://box.lan:11400",
            True,
            False,
        ),  # fine for a configured peer, not for the LAN's word
        ("http://127.0.0.1:11400", False, False),
        ("http://localhost:11400", False, False),
        ("http://169.254.169.254:80", False, False),  # link-local / cloud metadata
        ("http://[fe80::1]:11400", False, False),
        ("file:///etc/passwd", False, False),
        ("ftp://192.168.1.20", False, False),
        ("http://8.8.8.8:11400", True, False),  # public address
        ("http://[::1]:11400", False, False),
        ("not a url", False, False),
    ],
)
def test_peer_url_classes(url, acceptable, discoverable):
    assert is_acceptable_peer_url(url) is acceptable
    assert is_discovered_peer_url(url) is discoverable


def test_swarm_never_sends_token_to_public_or_loopback_address(monkeypatch):
    cfg = NetllmConfig()
    cfg.swarm.cluster_token = TOKEN
    swarm = SwarmRegistry(cfg)
    sent = []

    class Trap:
        def __init__(self, *args, **kwargs): ...

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def get(self, url, **kwargs):
            sent.append(("GET", url))
            raise AssertionError("no request should be made")

        def post(self, url, **kwargs):
            sent.append(("POST", url))
            raise AssertionError("no request should be made")

    monkeypatch.setattr("netllm_discovery.swarm.httpx.AsyncClient", Trap)
    for url in (
        "http://8.8.8.8:11400",
        "http://127.0.0.1:11400",
        "http://169.254.169.254:80",
    ):
        assert asyncio.run(swarm.fetch_peer(url)) is None
        assert asyncio.run(swarm.send_heartbeat({"agent_id": "me"}, url)) is False
    assert sent == []


def test_register_peer_drops_unacceptable_listen_url():
    swarm = SwarmRegistry(NetllmConfig())
    swarm.register_peer(PeerRecord(agent_id="a", listen_url="http://localhost:11400"))
    swarm.register_peer(PeerRecord(agent_id="b", listen_url="ftp://x"))
    swarm.register_peer(PeerRecord(agent_id="c", listen_url="http://192.168.1.5:11400"))
    assert sorted(swarm.peers) == ["c"]


def test_handle_heartbeat_ignores_unacceptable_listen_url_and_bad_ints():
    svc = AgentService(NetllmConfig())
    asyncio.run(
        svc.handle_heartbeat(
            {
                "agent_id": "bad",
                "listen_url": "http://127.0.0.1:8080",
                "max_concurrency": "abc",
            }
        )
    )
    asyncio.run(
        svc.handle_heartbeat(
            {
                "agent_id": "ok",
                "listen_url": "http://192.168.1.5:11400",
                "max_concurrency": "3",
            }
        )
    )
    assert sorted(svc.swarm.peers) == ["ok"]
    assert svc.swarm.peers["ok"].max_concurrency == 3


def test_mdns_callback_bounds_where_the_token_goes(monkeypatch):
    cfg = NetllmConfig()
    cfg.swarm.cluster_token = TOKEN
    cfg.agent.advertise = True
    cfg.swarm.mdns = True
    cfg.swarm.subnet_scan = False
    cfg.agent.listen = "0.0.0.0:11400"
    svc = AgentService(cfg)
    fetched = []

    async def fake_fetch(url, **kwargs):
        fetched.append(url)
        return None

    async def noop():
        return None

    monkeypatch.setattr(svc.swarm, "fetch_peer", fake_fetch)
    monkeypatch.setattr(svc, "refresh_local_backends", noop)

    class Advertiser:
        def start(self): ...

        def stop(self): ...

    callbacks = []

    class Browser:
        def __init__(self, on_peer):
            callbacks.append(on_peer)

        def start(self): ...

        def stop(self): ...

    import netllm_discovery.mdns as mdns

    monkeypatch.setattr(mdns, "MdnsAdvertiser", lambda *a, **k: Advertiser())
    monkeypatch.setattr(mdns, "MdnsBrowser", Browser)

    async def run():
        svc._try_start_mdns()
        for url in (
            "http://8.8.8.8:11400",
            "http://127.0.0.1:11400",
            "http://192.168.1.44:11400",
        ):
            callbacks[0](url, {"agent_id": "x", "reachable": "true"})
        await asyncio.sleep(0)  # let the trampoline's call_soon spawn the coroutines
        await asyncio.gather(*svc._background_tasks)

    asyncio.run(run())
    assert fetched == ["http://192.168.1.44:11400"]
