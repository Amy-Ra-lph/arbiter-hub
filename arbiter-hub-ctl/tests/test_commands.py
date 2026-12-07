import json

import pytest
from arbiter_hub_ctl import cli
from arbiter_hub_ctl.client import HubAPIError
from click.testing import CliRunner

CONFIG_TEMPLATE = """
[hub]
url = "https://hub.example.test"

[auth]
idp_url = "https://idp.example.test/idp"
client_id = "arbiter-hub"
client_secret = "s3cret"
scopes = ["openid", "attestation-admin"]

[defaults]
backend_types = ["keylime", "falco"]
realm = "ARBITER.DEMO"
target_host = "agent.arbiter.demo"
"""


def make_config(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(CONFIG_TEMPLATE)
    return path


def workload(workload_id="11111111-1111-1111-1111-111111111111", **overrides):
    payload = {
        "id": workload_id,
        "ipa_principal": "agent/governed-agent@ARBITER.DEMO",
        "display_name": "governed-agent",
        "workload_type": "agentic",
        "current_state": "healthy",
        "backend_types": ["keylime", "falco"],
        "stale_ttl_seconds": 3600,
        "registered_at": "2026-12-05T01:43:00Z",
        "last_attested_at": None,
        "artifact_ref": None,
        "artifact_digest": None,
        "previous_artifact_digest": None,
        "metadata": {"target_host": "agent.arbiter.demo"},
    }
    payload.update(overrides)
    return payload


class FakeClient:
    def __init__(
        self, health=None, backends=None, workloads=None,
        enroll_result=None, revoke_result=None,
    ):
        self.health_data = health or {
            "status": "ok",
            "service": "arbiter-hub",
            "version": "0.1.0",
            "backends_healthy": True,
            "backend_count": 2,
        }
        self.backends_data = backends if backends is not None else {
            "keylime": {"healthy": True},
            "falco": {"healthy": True},
        }
        self.workloads = workloads if workloads is not None else [workload()]
        self.enroll_result = enroll_result or {
            "workload_id": "7a2b3c4d-0000-0000-0000-000000000000",
            "state": "registered",
            "attestation_triggered": True,
            "backends_registered": ["keylime", "falco"],
            "detail": {},
        }
        self.revoke_result = revoke_result or {"status": "revoked", "transition_id": "t-1"}
        self.calls = []
        self.enroll_kwargs = None
        self.revoke_args = None
        self.get_calls = []

    async def health(self):
        self.calls.append("health")
        return self.health_data

    async def backends(self):
        self.calls.append("backends")
        return self.backends_data

    async def list_workloads(self, state=None, workload_type=None, count=25):
        self.calls.append(("list", state, workload_type, count))
        return self.workloads

    async def enroll(self, **kwargs):
        self.calls.append("enroll")
        self.enroll_kwargs = kwargs
        return self.enroll_result

    async def revoke(self, workload_id, justification):
        self.calls.append("revoke")
        self.revoke_args = (workload_id, justification)
        return self.revoke_result

    async def get_workload(self, workload_id):
        self.get_calls.append(workload_id)
        return workload(workload_id)


@pytest.fixture
def fake_client(monkeypatch):
    client = FakeClient()
    monkeypatch.setattr(cli, "_hub_client", lambda cfg, verify: _FakeContext(client))
    return client


class _FakeContext:
    def __init__(self, client):
        self.client = client

    def __enter__(self):
        return self.client

    def __exit__(self, *exc):
        return False


def invoke(args, config_path):
    runner = CliRunner()
    return runner.invoke(cli.main, [*args, "--config", str(config_path)])


def test_help_lists_commands():
    result = CliRunner().invoke(cli.main, ["--help"])
    assert result.exit_code == 0
    assert "status" in result.output
    assert "workload" in result.output


def test_status_shows_health_and_backends(tmp_path, fake_client):
    result = invoke(["status"], make_config(tmp_path))

    assert result.exit_code == 0
    assert "Hub: https://hub.example.test" in result.output
    assert "OK" in result.output
    assert "v0.1.0" in result.output
    assert "keylime: healthy" in result.output
    assert "falco: healthy" in result.output
    assert "✓" in result.output
    assert "Error" not in result.output


def test_status_exits_one_when_backend_unhealthy(tmp_path, monkeypatch):
    unhealthy = FakeClient(
        health={"status": "ok", "version": "0.1.0", "backends_healthy": False, "backend_count": 1},
        backends={"falco": {"healthy": False, "detail": "connection refused"}},
    )
    monkeypatch.setattr(cli, "_hub_client", lambda cfg, verify: _FakeContext(unhealthy))

    result = invoke(["status"], make_config(tmp_path))

    assert result.exit_code == 1
    assert "falco: unhealthy" in result.output
    assert "✗" in result.output


def test_status_json_output(tmp_path, fake_client):
    result = invoke(["status", "--json"], make_config(tmp_path))

    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["health"]["status"] == "ok"
    assert payload["backends"]["keylime"]["healthy"] is True


def test_workload_list_renders_table(tmp_path, fake_client):
    result = invoke(["workload", "list"], make_config(tmp_path))

    assert result.exit_code == 0
    assert "11111111-1111-1111-1111-111111111111" in result.output
    assert "agent/governed-agent@ARBITER.DEMO" in result.output
    assert "healthy" in result.output
    assert "keylime,falco" in result.output


def test_workload_list_passes_filters_and_json(tmp_path, fake_client):
    result = invoke(
        ["workload", "list", "--state", "healthy", "--type", "agentic", "--count", "5", "--json"],
        make_config(tmp_path),
    )

    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload[0]["display_name"] == "governed-agent"
    assert fake_client.calls[-1] == ("list", "healthy", "agentic", 5)


def test_enroll_derives_principal_and_prints_details(tmp_path, fake_client):
    result = invoke(["workload", "enroll", "--name", "compliance-scanner"], make_config(tmp_path))

    assert result.exit_code == 0
    assert "Enrolled: compliance-scanner" in result.output
    assert "service/compliance-scanner@ARBITER.DEMO" in result.output
    assert "Attestation: triggered" in result.output
    assert fake_client.enroll_kwargs["principal"] == "service/compliance-scanner@ARBITER.DEMO"
    assert fake_client.enroll_kwargs["backend_types"] == ["keylime", "falco"]
    assert fake_client.enroll_kwargs["workload_type"] == "agentic"


def test_enroll_respects_overrides(tmp_path, fake_client):
    result = invoke(
        [
            "workload", "enroll", "--name", "scanner",
            "--principal", "svc/scanner@OTHER.TEST",
            "--type", "service",
            "--backends", "falco",
        ],
        make_config(tmp_path),
    )

    assert result.exit_code == 0
    assert "svc/scanner@OTHER.TEST" in result.output
    assert fake_client.enroll_kwargs["principal"] == "svc/scanner@OTHER.TEST"
    assert fake_client.enroll_kwargs["workload_type"] == "service"
    assert fake_client.enroll_kwargs["backend_types"] == ["falco"]


def test_enroll_reports_existing_workload_without_failure(tmp_path, monkeypatch):
    existing = FakeClient(
        enroll_result={
            "workload_id": "99999999-9999-9999-9999-999999999999",
            "state": "healthy",
            "attestation_triggered": False,
            "backends_registered": ["falco"],
            "detail": {"action": "existing_healthy"},
        }
    )
    monkeypatch.setattr(cli, "_hub_client", lambda cfg, verify: _FakeContext(existing))

    result = invoke(["workload", "enroll", "--name", "scanner"], make_config(tmp_path))

    assert result.exit_code == 0
    assert "already enrolled" in result.output.lower()
    assert "healthy" in result.output


def test_revoke_aborts_without_confirmation(tmp_path, fake_client):
    result = CliRunner().invoke(
        cli.main,
        [
            "workload", "revoke", "--id", "abc",
            "--justification", "done",
            "--config", str(make_config(tmp_path)),
        ],
        input="n\n",
    )

    assert result.exit_code == 0
    assert "Revoked" not in result.output
    assert "revoke" not in fake_client.calls


def test_revoke_with_yes_skips_prompt(tmp_path, fake_client):
    result = invoke(
        ["workload", "revoke", "--id", "abc", "--justification", "decommissioned", "--yes"],
        make_config(tmp_path),
    )

    assert result.exit_code == 0
    assert "Revoked: abc" in result.output
    assert "New state: revoked" in result.output
    assert fake_client.revoke_args == ("abc", "decommissioned")


def test_generate_env_writes_required_variables(tmp_path, fake_client, monkeypatch):
    monkeypatch.chdir(tmp_path)

    result = invoke(
        ["workload", "generate-env", "--id", "11111111-1111-1111-1111-111111111111"],
        make_config(tmp_path),
    )

    assert result.exit_code == 0
    env_file = tmp_path / "governed-agent.env"
    assert env_file.exists()
    content = env_file.read_text()
    assert f"Wrote {env_file}" in result.output
    for expected in (
        "HUB_URL=https://hub.example.test",
        "IDP_URL=https://idp.example.test/idp",
        "CLIENT_ID=arbiter-hub",
        "CLIENT_SECRET=s3cret",
        "MCP_URL=https://hub.example.test/mcp",
        "TARGET_HOST=agent.arbiter.demo",
        "LOOP=30",
        "AGENT_PRINCIPAL=agent/governed-agent@ARBITER.DEMO",
    ):
        assert expected in content


def test_generate_env_honours_output_flag(tmp_path, fake_client):
    out = tmp_path / "custom.env"

    result = invoke(
        ["workload", "generate-env", "--id", "abc", "--output", str(out)],
        make_config(tmp_path),
    )

    assert result.exit_code == 0
    assert out.exists()
    assert "CLIENT_SECRET=s3cret" in out.read_text()


def test_api_error_reports_status_and_body(tmp_path, monkeypatch):
    class Failing(FakeClient):
        async def health(self):
            raise HubAPIError(503, '{"detail":"unavailable"}')

    monkeypatch.setattr(cli, "_hub_client", lambda cfg, verify: _FakeContext(Failing()))

    result = invoke(["status"], make_config(tmp_path))

    assert result.exit_code == 1
    assert "503" in result.output
    assert "unavailable" in result.output


CONFIG_WITH_IDM = CONFIG_TEMPLATE + """
[idm]
url = "https://idm.example.test"
realm = "ARBITER.DEMO"
admin_user = "admin"
"""


def make_idm_config(tmp_path):
    path = tmp_path / "config-idm.toml"
    path.write_text(CONFIG_WITH_IDM)
    return path


class FakeIPAProvider:
    instances = []

    def __init__(self, url, verify=False):
        self.url = url
        self.logins = []
        self.ensure_calls = []
        FakeIPAProvider.instances.append(self)

    async def login(self, http, username, password):
        self.logins.append((username, password))

    async def ensure_service(self, http, principal):
        self.ensure_calls.append(principal)
        return {"created": True, "principal": principal}


def test_enroll_with_idm_config_creates_ipa_service(tmp_path, fake_client, monkeypatch):
    FakeIPAProvider.instances = []
    monkeypatch.setattr(cli, "IPAClient", FakeIPAProvider)
    monkeypatch.setenv("ARBITER_IDM_ADMIN_PASSWORD", "Secret123!")

    result = invoke(
        ["workload", "enroll", "--name", "compliance-scanner"],
        make_idm_config(tmp_path),
    )

    assert result.exit_code == 0
    assert "IPA: service/compliance-scanner@ARBITER.DEMO (created)" in result.output
    assert "Enrolled: compliance-scanner" in result.output
    provider = FakeIPAProvider.instances[0]
    assert provider.url == "https://idm.example.test"
    assert provider.logins == [("admin", "Secret123!")]
    assert provider.ensure_calls == ["service/compliance-scanner@ARBITER.DEMO"]


def test_enroll_without_idm_config_skips_ipa(tmp_path, fake_client):
    result = invoke(["workload", "enroll", "--name", "compliance-scanner"], make_config(tmp_path))

    assert result.exit_code == 0
    assert "IPA: skipped (no [idm] config)" in result.output
    assert "Enrolled: compliance-scanner" in result.output


def test_enroll_reports_existing_ipa_principal(tmp_path, fake_client, monkeypatch):
    class DuplicateIPA(FakeIPAProvider):
        async def ensure_service(self, http, principal):
            self.ensure_calls.append(principal)
            return {"created": False, "principal": principal, "detail": "already exists"}

    monkeypatch.setattr(cli, "IPAClient", DuplicateIPA)
    monkeypatch.setenv("ARBITER_IDM_ADMIN_PASSWORD", "Secret123!")

    result = invoke(["workload", "enroll", "--name", "scanner"], make_idm_config(tmp_path))

    assert result.exit_code == 0
    assert "IPA: service/scanner@ARBITER.DEMO (already exists)" in result.output


def test_missing_config_is_reported_gracefully():
    result = CliRunner().invoke(cli.main, ["status", "--config", "/dev/null"])

    assert result.exit_code != 0
    assert "Error" in result.output
    assert "config" in result.output.lower()
    assert "Traceback" not in result.output
