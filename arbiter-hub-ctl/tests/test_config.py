import pytest

from arbiter_hub_ctl.config import ConfigError, load_config

BASE_CONFIG = """
[hub]
url = "https://hub.example.test"

[auth]
idp_url = "https://idp.example.test/idp"
client_id = "arbiter-hub"
client_secret = "inline-secret"
scopes = ["openid", "attestation-admin"]

[defaults]
workload_type = "agentic"
backend_types = ["keylime", "falco"]
stale_ttl = 3600
realm = "EXAMPLE.TEST"
target_host = "agent.example.test"
"""


def write(tmp_path, text, name="config.toml"):
    path = tmp_path / name
    path.write_text(text)
    return path


def test_loads_config_from_explicit_path(tmp_path, monkeypatch):
    monkeypatch.delenv("ARBITER_HUB_CONFIG", raising=False)
    path = write(tmp_path, BASE_CONFIG)

    cfg = load_config(path, env={})

    assert cfg.hub.url == "https://hub.example.test"
    assert cfg.auth.idp_url == "https://idp.example.test/idp"
    assert cfg.auth.client_id == "arbiter-hub"
    assert cfg.auth.client_secret == "inline-secret"
    assert cfg.auth.scopes == ["openid", "attestation-admin"]
    assert str(cfg.source) == str(path)


def test_env_var_selects_config_path(tmp_path):
    path = write(tmp_path, BASE_CONFIG, "from-env.toml")

    cfg = load_config(env={"ARBITER_HUB_CONFIG": str(path)})

    assert cfg.auth.client_id == "arbiter-hub"
    assert cfg.source == path


def test_explicit_path_beats_env_var(tmp_path):
    explicit = write(tmp_path, BASE_CONFIG, "explicit.toml")
    env_path = write(tmp_path, BASE_CONFIG, "env.toml")

    cfg = load_config(explicit, env={"ARBITER_HUB_CONFIG": str(env_path)})

    assert cfg.source == explicit


def test_user_config_directory_is_default(tmp_path):
    config_dir = tmp_path / ".config" / "arbiter-hub"
    config_dir.mkdir(parents=True)
    path = config_dir / "config.toml"
    path.write_text(BASE_CONFIG)

    cfg = load_config(env={"HOME": str(tmp_path)})

    assert cfg.source == path


def test_missing_config_raises_with_searched_paths(tmp_path):
    with pytest.raises(ConfigError) as excinfo:
        load_config(env={"HOME": str(tmp_path)})

    message = str(excinfo.value)
    assert "arbiter-hub/config.toml" in message
    assert "/etc/arbiter-hub/config.toml" in message


def test_invalid_toml_raises_config_error(tmp_path):
    path = write(tmp_path, "[hub\nurl = broken")

    with pytest.raises(ConfigError) as excinfo:
        load_config(path, env={})

    assert "invalid TOML" in str(excinfo.value)


def test_missing_required_section_raises(tmp_path):
    path = write(tmp_path, '[hub]\nurl = "https://hub.example.test"\n')

    with pytest.raises(ConfigError) as excinfo:
        load_config(path, env={})

    assert "[auth]" in str(excinfo.value)


def test_secret_read_from_file(tmp_path):
    secret = tmp_path / "client-secret"
    secret.write_text("file-secret\n")
    text = BASE_CONFIG.replace('client_secret = "inline-secret"', "")
    text = text.replace(
        'client_id = "arbiter-hub"',
        f'client_id = "arbiter-hub"\nclient_secret_file = "{secret}"',
    )
    path = write(tmp_path, text)

    cfg = load_config(path, env={})

    assert cfg.auth.client_secret == "file-secret"


def test_missing_secret_file_raises(tmp_path):
    text = BASE_CONFIG.replace('client_secret = "inline-secret"', "")
    text = text.replace(
        'client_id = "arbiter-hub"',
        'client_id = "arbiter-hub"\nclient_secret_file = "/nonexistent/secret"',
    )
    path = write(tmp_path, text)

    with pytest.raises(ConfigError) as excinfo:
        load_config(path, env={})

    assert "client_secret_file" in str(excinfo.value)


def test_auth_section_requires_secret_or_secret_file(tmp_path):
    text = BASE_CONFIG.replace('client_secret = "inline-secret"', "")
    path = write(tmp_path, text)

    with pytest.raises(ConfigError) as excinfo:
        load_config(path, env={})

    assert "client_secret" in str(excinfo.value)


def test_defaults_have_documented_fallbacks(tmp_path):
    text = """
[hub]
url = "https://hub.example.test"

[auth]
idp_url = "https://idp.example.test/idp"
client_id = "arbiter-hub"
client_secret = "s"
"""
    path = write(tmp_path, text)

    cfg = load_config(path, env={})

    assert cfg.defaults.workload_type == "agentic"
    assert cfg.defaults.backend_types == ["keylime", "falco"]
    assert cfg.defaults.stale_ttl == 3600
    assert cfg.defaults.realm == "ARBITER.DEMO"
    assert cfg.defaults.target_host == "agent.arbiter.demo"


def test_trailing_slashes_are_stripped(tmp_path):
    text = BASE_CONFIG.replace("https://hub.example.test", "https://hub.example.test/").replace(
        "https://idp.example.test/idp", "https://idp.example.test/idp/"
    )
    path = write(tmp_path, text)

    cfg = load_config(path, env={})

    assert cfg.hub.url == "https://hub.example.test"
    assert cfg.auth.idp_url == "https://idp.example.test/idp"
