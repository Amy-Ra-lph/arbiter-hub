import asyncio
import json

import httpx
import pytest
from arbiter_hub_ctl.config import ConfigError, load_config
from arbiter_hub_ctl.providers.ipa import IPAClient, IPAError

IDM = "https://idm.example.test"


def run(coro):
    return asyncio.run(coro)


def make_client():
    return IPAClient(IDM, verify=False)


async def with_http(fn):
    async with httpx.AsyncClient(verify=False) as http:
        return await fn(http)


def test_login_success_gets_session_cookie(httpx_mock):
    def handler(request):
        assert request.url == f"{IDM}/ipa/session/login_password"
        body = request.content.decode()
        assert "user=admin" in body
        assert "password=Secret123%21" in body
        return httpx.Response(200, headers={"Set-Cookie": "ipa_session=sess-abc; Path=/ipa"})

    httpx_mock.add_callback(handler, url=f"{IDM}/ipa/session/login_password")

    client = make_client()

    async def scenario(http):
        await client.login(http, "admin", "Secret123!")
        return client._session_cookie

    assert run(with_http(scenario)) == "sess-abc"


def test_login_failure_raises(httpx_mock):
    httpx_mock.add_response(url=f"{IDM}/ipa/session/login_password", status_code=401, text="denied")
    client = make_client()

    async def scenario(http):
        await client.login(http, "admin", "wrong")

    with pytest.raises(httpx.HTTPStatusError):
        run(with_http(scenario))


def service_show_requests(httpx_mock):
    return httpx_mock.get_requests()


def test_ensure_service_created(httpx_mock):
    httpx_mock.add_response(
        url=f"{IDM}/ipa/json",
        json={"error": None, "result": {"result": {"value": "svc"}}, "id": 0},
    )
    client = make_client()

    async def scenario(http):
        return await client.ensure_service(http, "service/compliance-scanner@ARBITER.DEMO")

    result = run(with_http(scenario))
    assert result == {"created": True, "principal": "service/compliance-scanner@ARBITER.DEMO"}

    body = json.loads(service_show_requests(httpx_mock)[0].content)
    assert body["method"] == "service_add"
    assert body["params"] == [["service/compliance-scanner@ARBITER.DEMO"], {"force": True}]
    headers = service_show_requests(httpx_mock)[0].headers
    assert headers["referer"] == f"{IDM}/ipa"


def test_ensure_service_duplicate_is_success(httpx_mock):
    httpx_mock.add_response(
        url=f"{IDM}/ipa/json",
        json={
            "error": {
                "code": 4002,
                "message": 'service with name "service/x@ARBITER.DEMO" already exists',
                "name": "DuplicateEntry",
            }
        },
    )
    client = make_client()

    async def scenario(http):
        return await client.ensure_service(http, "service/x@ARBITER.DEMO")

    result = run(with_http(scenario))
    assert result["created"] is False
    assert result["principal"] == "service/x@ARBITER.DEMO"
    assert "already exists" in result["detail"]


def test_ensure_service_other_error_raises(httpx_mock):
    httpx_mock.add_response(
        url=f"{IDM}/ipa/json",
        json={"error": {"code": 4001, "message": "no such realm", "name": "NotFound"}},
    )
    client = make_client()

    async def scenario(http):
        await client.ensure_service(http, "service/x@NOPE.TEST")

    with pytest.raises(IPAError) as excinfo:
        run(with_http(scenario))

    message = str(excinfo.value)
    assert "4001" in message
    assert "no such realm" in message


def test_rpc_sends_session_cookie_when_logged_in(httpx_mock):
    httpx_mock.add_response(
        url=f"{IDM}/ipa/session/login_password",
        status_code=200,
        headers={"Set-Cookie": "ipa_session=sess-abc; Path=/ipa"},
    )
    httpx_mock.add_response(url=f"{IDM}/ipa/json", json={"error": None, "result": {}})
    client = make_client()

    async def scenario(http):
        await client.login(http, "admin", "pw")
        await client._rpc(http, "service_show", ["service/x@ARBITER.DEMO"], {})

    run(with_http(scenario))
    rpc_request = [r for r in httpx_mock.get_requests() if r.url.path == "/ipa/json"][0]
    assert "ipa_session=sess-abc" in rpc_request.headers.get("cookie", "")


def test_service_exists_true_and_false(httpx_mock):
    httpx_mock.add_response(url=f"{IDM}/ipa/json", json={"error": None, "result": {}})
    httpx_mock.add_response(
        url=f"{IDM}/ipa/json",
        json={"error": {"code": 4001, "message": "not found", "name": "NotFound"}},
    )
    client = make_client()

    async def scenario(http):
        first = await client.service_exists(http, "service/a@ARBITER.DEMO")
        second = await client.service_exists(http, "service/b@ARBITER.DEMO")
        return first, second

    assert run(with_http(scenario)) == (True, False)


# ── config ────────────────────────────────────────────────────────────────

BASE = """
[hub]
url = "https://hub.example.test"

[auth]
idp_url = "https://idp.example.test/idp"
client_id = "arbiter-hub"
client_secret = "s"
"""


def write(tmp_path, text):
    path = tmp_path / "config.toml"
    path.write_text(text)
    return path


def test_config_with_idm(tmp_path):
    path = write(
        tmp_path,
        BASE
        + """
[idm]
url = "https://idm.arbiter.demo/"
realm = "ARBITER.DEMO"
auth_method = "keytab"
admin_user = "admin"
keytab = "/etc/krb5.keytab"
principal = "HTTP/hub.arbiter.demo@ARBITER.DEMO"
""",
    )

    cfg = load_config(path, env={})

    assert cfg.idm is not None
    assert cfg.idm.url == "https://idm.arbiter.demo"
    assert cfg.idm.realm == "ARBITER.DEMO"
    assert cfg.idm.auth_method == "keytab"
    assert cfg.idm.admin_user == "admin"
    assert cfg.idm.keytab == "/etc/krb5.keytab"
    assert cfg.idm.principal == "HTTP/hub.arbiter.demo@ARBITER.DEMO"


def test_config_without_idm(tmp_path):
    cfg = load_config(write(tmp_path, BASE), env={})

    assert cfg.idm is None


def test_config_idm_defaults(tmp_path):
    cfg = load_config(
        write(
            tmp_path,
            BASE + '\n[idm]\nurl = "https://idm.example.test"'
            '\nrealm = "EXAMPLE.TEST"\n',
        ),
        env={},
    )

    assert cfg.idm.auth_method == "password"
    assert cfg.idm.admin_user == "admin"
    assert cfg.idm.keytab is None
    assert cfg.idm.principal is None


def test_config_idm_requires_url_and_realm(tmp_path):
    with pytest.raises(ConfigError) as excinfo:
        load_config(write(tmp_path, BASE + "\n[idm]\nurl = \"https://idm.example.test\"\n"), env={})

    assert "realm" in str(excinfo.value)


def test_config_idm_rejects_unknown_auth_method(tmp_path):
    text = (
        BASE
        + '\n[idm]\nurl = "https://idm.example.test"'
        '\nrealm = "X.TEST"\nauth_method = "magic"\n'
    )
    with pytest.raises(ConfigError) as excinfo:
        load_config(write(tmp_path, text), env={})

    assert "auth_method" in str(excinfo.value)


# ── enroll orchestration ──────────────────────────────────────────────────

class FakeIPA:
    def __init__(self, result=None):
        self.ensure_calls = []
        self.result = result or {"created": True, "principal": "service/x@ARBITER.DEMO"}

    async def ensure_service(self, http, principal):
        self.ensure_calls.append(principal)
        return self.result


class FakeHub:
    def __init__(self):
        self.enroll_kwargs = None

    async def enroll(self, **kwargs):
        self.enroll_kwargs = kwargs
        return {
            "workload_id": "id-1",
            "state": "registered",
            "attestation_triggered": True,
            "backends_registered": ["keylime", "falco"],
            "detail": {},
        }


def test_enroll_with_ipa_calls_both():
    from arbiter_hub_ctl.commands.enroll import enroll

    ipa = FakeIPA()
    hub = FakeHub()

    result = run(
        enroll(
            hub,
            name="scanner",
            principal="service/scanner@ARBITER.DEMO",
            workload_type="agentic",
            backend_types=["falco"],
            ipa_client=ipa,
            http=object(),
        )
    )

    assert ipa.ensure_calls == ["service/scanner@ARBITER.DEMO"]
    assert hub.enroll_kwargs["principal"] == "service/scanner@ARBITER.DEMO"
    assert result["ipa"]["created"] is True
    assert result["hub"]["state"] == "registered"


def test_enroll_without_ipa_is_hub_only():
    from arbiter_hub_ctl.commands.enroll import enroll

    hub = FakeHub()

    result = run(
        enroll(
            hub,
            name="scanner",
            principal="service/scanner@ARBITER.DEMO",
            workload_type="agentic",
            backend_types=["falco"],
        )
    )

    assert result["ipa"] is None
    assert hub.enroll_kwargs["display_name"] == "scanner"
