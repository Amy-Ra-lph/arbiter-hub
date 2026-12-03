"""Test configuration and basic setup."""

import pytest

from server.config import Settings
from server.main import create_app


def test_settings_defaults():
    """Test that settings have correct default values."""
    settings = Settings()
    assert settings.api_port == 8400
    assert settings.kbs_port == 8085
    assert settings.mcp_port == 8401
    assert settings.otel_service_name == "arbiter-hub"


def test_settings_env_prefix():
    """Test that settings use ARBITER_ env prefix."""
    settings = Settings()
    assert settings.model_config["env_prefix"] == "ARBITER_"


def test_create_app():
    """Test that app factory creates a FastAPI instance."""
    app = create_app()
    assert app.title == "Arbiter Hub"
    assert app.version == "0.1.0"
    assert app.description == "Federation hub for workload attestation"


@pytest.mark.asyncio
async def test_app_with_client(client):
    """Test that async client fixture works."""
    # Just verify we can get a 404 on a non-existent route
    # This proves the app is running and the client fixture works
    response = await client.get("/nonexistent")
    assert response.status_code == 404


def test_dsn_uses_secret_file(tmp_path, monkeypatch):
    monkeypatch.delenv("ARBITER_DATABASE_URL", raising=False)
    (tmp_path / "arbiter_db_password").write_text("a/b+c=")
    settings = Settings(_secrets_dir=str(tmp_path))
    assert settings.dsn == ("postgresql+asyncpg://arbiter:a%2Fb%2Bc%3D@arbiter-hub-db:5432/arbiter")


def test_explicit_database_url_wins(tmp_path, monkeypatch):
    monkeypatch.setenv("ARBITER_DATABASE_URL", "postgresql+asyncpg://u:p@h:5432/db")
    settings = Settings(_secrets_dir=str(tmp_path))
    assert settings.dsn == "postgresql+asyncpg://u:p@h:5432/db"


def test_dsn_raises_without_url_or_secret(tmp_path, monkeypatch):
    monkeypatch.delenv("ARBITER_DATABASE_URL", raising=False)
    settings = Settings(_secrets_dir=str(tmp_path))  # empty dir, no secret file
    with pytest.raises(ValueError):
        settings.dsn


def test_db_module_imports_without_db_config(tmp_path, monkeypatch):
    """Import must not resolve the DSN; the engine is created lazily."""
    monkeypatch.delenv("ARBITER_DATABASE_URL", raising=False)
    import importlib

    import server.models.db as db

    importlib.reload(db)
    assert callable(db.async_session)


def test_empty_auth_mode_rejected():
    """Server must refuse to start without ARBITER_AUTH_MODE set."""
    from server.auth.dependencies import validate_auth_mode

    with pytest.raises(SystemExit):
        validate_auth_mode("")


def test_unknown_auth_mode_rejected():
    """An unrecognized auth_mode value must fail at startup."""
    from server.auth.dependencies import validate_auth_mode

    with pytest.raises(SystemExit):
        validate_auth_mode("odic")


def test_valid_auth_modes_accepted():
    """All known auth modes must be accepted without raising."""
    from server.auth.dependencies import validate_auth_mode

    for mode in ("dev", "proxy", "local", "oidc"):
        validate_auth_mode(mode)


def test_create_app_calls_validate_on_startup(monkeypatch):
    """create_app() calls validate_auth_mode — if auth_mode is empty, startup fails."""
    monkeypatch.setattr("server.config.settings.auth_mode", "")
    with pytest.raises(SystemExit):
        create_app()
