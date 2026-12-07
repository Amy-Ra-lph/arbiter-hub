import asyncio
import json

import httpx
import pytest
from arbiter_hub_ctl.client import HubAPIError, HubClient

HUB = "https://hub.example.test"


class FakeTokens:
    def __init__(self, tokens=None):
        self.tokens = list(tokens or ["tok-1"])
        self.invalidations = 0

    async def get_token(self, _client):
        if len(self.tokens) > 1:
            return self.tokens.pop(0)
        return self.tokens[0]

    def invalidate(self):
        self.invalidations += 1


def run(coro):
    return asyncio.run(coro)


def make_client(httpx_mock, tokens=None):
    http = httpx.AsyncClient(verify=False)
    provider = tokens if isinstance(tokens, FakeTokens) else FakeTokens(tokens)
    return HubClient(HUB, provider, http=http, verify=False), http


def workload_payload(workload_id="11111111-1111-1111-1111-111111111111", **overrides):
    payload = {
        "id": workload_id,
        "ipa_principal": "agent/governed-agent@ARBITER.DEMO",
        "display_name": "governed-agent",
        "workload_type": "agentic",
        "current_state": "healthy",
        "backend_types": ["keylime", "falco"],
        "stale_ttl_seconds": 3600,
        "registered_at": "2026-12-05T01:43:00Z",
        "last_attested_at": "2026-12-05T01:44:00Z",
        "artifact_ref": None,
        "artifact_digest": None,
        "previous_artifact_digest": None,
        "metadata": {},
    }
    payload.update(overrides)
    return payload


def test_health_returns_payload(httpx_mock):
    httpx_mock.add_response(url=f"{HUB}/health", json={"status": "ok", "version": "0.1.0"})
    client, http = make_client(httpx_mock)

    async def scenario():
        try:
            return await client.health()
        finally:
            await http.aclose()

    assert run(scenario())["status"] == "ok"


def test_health_is_unauthenticated(httpx_mock):
    httpx_mock.add_response(url=f"{HUB}/health", json={"status": "ok"})
    client, http = make_client(httpx_mock)

    async def scenario():
        try:
            await client.health()
        finally:
            await http.aclose()

    run(scenario())
    assert "authorization" not in httpx_mock.get_requests()[0].headers


def test_backends_returns_payload(httpx_mock):
    httpx_mock.add_response(
        url=f"{HUB}/backends",
        json={"keylime": {"healthy": True, "backend": "keylime"}},
    )
    client, http = make_client(httpx_mock)

    async def scenario():
        try:
            return await client.backends()
        finally:
            await http.aclose()

    assert run(scenario())["keylime"]["healthy"] is True


def test_list_workloads_single_page(httpx_mock):
    httpx_mock.add_response(
        url=httpx.URL(f"{HUB}/workloads", params={"count": "25"}),
        json={"items": [workload_payload()], "total": 1, "start_index": 1, "count": 25},
    )
    client, http = make_client(httpx_mock)

    async def scenario():
        try:
            return await client.list_workloads()
        finally:
            await http.aclose()

    items = run(scenario())
    assert [item["display_name"] for item in items] == ["governed-agent"]


def test_list_workloads_sends_filters(httpx_mock):
    httpx_mock.add_response(
        url=httpx.URL(
            f"{HUB}/workloads",
            params={"state": "healthy", "workload_type": "agentic", "count": "5"},
        ),
        json={"items": [], "total": 0, "start_index": 1, "count": 5},
    )
    client, http = make_client(httpx_mock)

    async def scenario():
        try:
            return await client.list_workloads(state="healthy", workload_type="agentic", count=5)
        finally:
            await http.aclose()

    assert run(scenario()) == []


def test_list_workloads_paginates_until_total(httpx_mock):
    httpx_mock.add_response(
        url=httpx.URL(f"{HUB}/workloads", params={"count": "2"}),
        json={
            "items": [workload_payload("1"), workload_payload("2")],
            "total": 3,
            "start_index": 1,
            "count": 2,
        },
    )
    httpx_mock.add_response(
        url=httpx.URL(f"{HUB}/workloads", params={"count": "2", "startIndex": "3"}),
        json={"items": [workload_payload("3")], "total": 3, "start_index": 3, "count": 2},
    )
    client, http = make_client(httpx_mock)

    async def scenario():
        try:
            return await client.list_workloads(count=2)
        finally:
            await http.aclose()

    items = run(scenario())
    assert [item["id"] for item in items] == ["1", "2", "3"]


def test_get_workload_returns_payload(httpx_mock):
    wid = "22222222-2222-2222-2222-222222222222"
    httpx_mock.add_response(url=f"{HUB}/workloads/{wid}", json=workload_payload(wid))
    client, http = make_client(httpx_mock)

    async def scenario():
        try:
            return await client.get_workload(wid)
        finally:
            await http.aclose()

    assert run(scenario())["id"] == wid


def test_enroll_posts_expected_payload(httpx_mock):
    httpx_mock.add_response(
        url=f"{HUB}/ci/enroll",
        status_code=200,
        json={
            "workload_id": "33333333-3333-3333-3333-333333333333",
            "state": "registered",
            "attestation_triggered": True,
            "backends_registered": ["keylime", "falco"],
            "detail": {},
        },
    )
    client, http = make_client(httpx_mock)

    async def scenario():
        try:
            return await client.enroll(
                principal="service/compliance-scanner@ARBITER.DEMO",
                display_name="compliance-scanner",
                workload_type="agentic",
                backend_types=["keylime", "falco"],
            )
        finally:
            await http.aclose()

    result = run(scenario())
    assert result["state"] == "registered"

    body = json.loads(httpx_mock.get_requests()[0].content)
    assert body == {
        "ipa_principal": "service/compliance-scanner@ARBITER.DEMO",
        "display_name": "compliance-scanner",
        "workload_type": "agentic",
        "backend_types": ["keylime", "falco"],
        "auto_attest": True,
        "metadata": {"enrolled_by": "arbiter-hub-ctl"},
    }


def test_existing_workload_response_is_passed_through(httpx_mock):
    httpx_mock.add_response(
        url=f"{HUB}/ci/enroll",
        status_code=200,
        json={
            "workload_id": "33333333-3333-3333-3333-333333333333",
            "state": "healthy",
            "attestation_triggered": False,
            "backends_registered": ["falco"],
            "detail": {"action": "existing_healthy"},
        },
    )
    client, http = make_client(httpx_mock)

    async def scenario():
        try:
            return await client.enroll(
                principal="p",
                display_name="n",
                workload_type="agentic",
                backend_types=["falco"],
            )
        finally:
            await http.aclose()

    result = run(scenario())
    assert result["detail"]["action"] == "existing_healthy"


def test_revoke_posts_justification(httpx_mock):
    wid = "44444444-4444-4444-4444-444444444444"
    httpx_mock.add_response(
        url=f"{HUB}/workloads/{wid}/revoke",
        json={"status": "revoked", "transition_id": "t-1"},
    )
    client, http = make_client(httpx_mock)

    async def scenario():
        try:
            return await client.revoke(wid, "decommissioned")
        finally:
            await http.aclose()

    result = run(scenario())
    assert result["status"] == "revoked"
    body = json.loads(httpx_mock.get_requests()[0].content)
    assert body == {"justification": "decommissioned"}


def test_error_includes_status_and_body(httpx_mock):
    httpx_mock.add_response(
        url=f"{HUB}/workloads/missing",
        status_code=404,
        json={"detail": "workload not found"},
    )
    client, http = make_client(httpx_mock)

    async def scenario():
        try:
            await client.get_workload("missing")
        finally:
            await http.aclose()

    with pytest.raises(HubAPIError) as excinfo:
        run(scenario())

    message = str(excinfo.value)
    assert "404" in message
    assert "workload not found" in message


def test_401_refreshes_token_and_retries_once(httpx_mock):
    httpx_mock.add_response(url=f"{HUB}/backends", status_code=401, json={"detail": "expired"})
    httpx_mock.add_response(url=f"{HUB}/backends", json={"falco": {"healthy": True}})
    tokens = FakeTokens(["tok-1", "tok-2"])
    client, http = make_client(httpx_mock, tokens)

    async def scenario():
        try:
            return await client.backends()
        finally:
            await http.aclose()

    assert run(scenario())["falco"]["healthy"] is True
    assert tokens.invalidations == 1
    requests = httpx_mock.get_requests()
    assert requests[0].headers["authorization"] == "Bearer tok-1"
    assert requests[1].headers["authorization"] == "Bearer tok-2"
