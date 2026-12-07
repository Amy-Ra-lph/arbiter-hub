"""Load and validate the arbiter-hub-ctl configuration file."""

from __future__ import annotations

import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ENV_VAR = "ARBITER_HUB_CONFIG"
USER_PATH = "~/.config/arbiter-hub/config.toml"
SYSTEM_PATH = "/etc/arbiter-hub/config.toml"


class ConfigError(Exception):
    """Raised when configuration cannot be found or parsed."""


@dataclass(frozen=True)
class HubSettings:
    url: str


@dataclass(frozen=True)
class AuthSettings:
    idp_url: str
    client_id: str
    client_secret: str
    scopes: list[str] = field(default_factory=lambda: ["openid", "attestation-admin"])


@dataclass(frozen=True)
class DefaultSettings:
    workload_type: str = "agentic"
    backend_types: list[str] = field(default_factory=lambda: ["keylime", "falco"])
    stale_ttl: int = 3600
    realm: str = "ARBITER.DEMO"
    target_host: str = "agent.arbiter.demo"


@dataclass(frozen=True)
class IdMSettings:
    url: str
    realm: str
    auth_method: str = "password"
    admin_user: str = "admin"
    keytab: str | None = None
    principal: str | None = None


@dataclass(frozen=True)
class AppConfig:
    hub: HubSettings
    auth: AuthSettings
    defaults: DefaultSettings
    source: Path
    idm: IdMSettings | None = None


def _candidate_paths(explicit: Path | None, env: Mapping[str, str]) -> list[Path]:
    candidates: list[Path] = []
    if explicit is not None:
        candidates.append(Path(explicit))
    env_path = env.get(ENV_VAR)
    if env_path:
        candidates.append(Path(env_path))
    home = env.get("HOME")
    candidates.append(
        Path(home).expanduser() / ".config" / "arbiter-hub" / "config.toml"
        if home
        else Path(USER_PATH).expanduser()
    )
    candidates.append(Path(SYSTEM_PATH))
    return candidates


def _read_toml(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ConfigError(f"cannot read config file {path}: {exc}") from exc
    try:
        return tomllib.loads(raw.decode())
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise ConfigError(f"invalid TOML in {path}: {exc}") from exc


def _resolve_secret(auth: Mapping[str, Any], source: Path) -> str:
    inline = auth.get("client_secret")
    secret_file = auth.get("client_secret_file")
    if inline:
        return str(inline)
    if secret_file:
        try:
            return Path(str(secret_file)).expanduser().read_text().strip()
        except OSError as exc:
            raise ConfigError(
                f"cannot read client_secret_file {secret_file} from {source}: {exc}"
            ) from exc
    raise ConfigError(
        f"{source}: [auth] must set client_secret or client_secret_file"
    )


def _require(section: Mapping[str, Any], key: str, section_name: str, source: Path) -> str:
    value = section.get(key)
    if not value:
        raise ConfigError(f"{source}: [{section_name}] missing required key {key!r}")
    return str(value)


def _strip(value: str) -> str:
    return value.rstrip("/")


def load_config(path: Path | str | None = None, env: Mapping[str, str] | None = None) -> AppConfig:
    """Locate, parse, and validate the configuration.

    Search order: explicit path, ARBITER_HUB_CONFIG, ~/.config/arbiter-hub/config.toml,
    /etc/arbiter-hub/config.toml.
    """
    env = os.environ if env is None else env
    explicit = Path(path) if path is not None else None
    candidates = _candidate_paths(explicit, env)

    source = next((candidate for candidate in candidates if candidate.is_file()), None)
    if source is None:
        searched = ", ".join(str(c) for c in candidates)
        raise ConfigError(f"no configuration file found; searched: {searched}")

    data = _read_toml(source)

    if "hub" not in data:
        raise ConfigError(f"{source}: missing [hub] section")
    if "auth" not in data:
        raise ConfigError(f"{source}: missing [auth] section")

    hub_data = data["hub"]
    auth_data = data["auth"]
    defaults_data = data.get("defaults", {})

    hub = HubSettings(url=_strip(_require(hub_data, "url", "hub", source)))
    auth = AuthSettings(
        idp_url=_strip(_require(auth_data, "idp_url", "auth", source)),
        client_id=_require(auth_data, "client_id", "auth", source),
        client_secret=_resolve_secret(auth_data, source),
        scopes=list(auth_data.get("scopes", ["openid", "attestation-admin"])),
    )
    defaults = DefaultSettings(
        workload_type=str(defaults_data.get("workload_type", DefaultSettings().workload_type)),
        backend_types=list(defaults_data.get("backend_types", DefaultSettings().backend_types)),
        stale_ttl=int(defaults_data.get("stale_ttl", DefaultSettings().stale_ttl)),
        realm=str(defaults_data.get("realm", DefaultSettings().realm)),
        target_host=str(defaults_data.get("target_host", DefaultSettings().target_host)),
    )
    idm = _load_idm(data.get("idm"), source)
    return AppConfig(hub=hub, auth=auth, defaults=defaults, source=source, idm=idm)


def _load_idm(idm_data: Mapping[str, Any] | None, source: Path) -> IdMSettings | None:
    if idm_data is None:
        return None
    url = _strip(_require(idm_data, "url", "idm", source))
    realm = _require(idm_data, "realm", "idm", source)
    auth_method = str(idm_data.get("auth_method", "password"))
    if auth_method not in ("password", "keytab"):
        raise ConfigError(
            f"{source}: [idm] auth_method must be 'password' or 'keytab', got {auth_method!r}"
        )
    return IdMSettings(
        url=url,
        realm=realm,
        auth_method=auth_method,
        admin_user=str(idm_data.get("admin_user", "admin")),
        keytab=str(idm_data["keytab"]) if idm_data.get("keytab") else None,
        principal=str(idm_data["principal"]) if idm_data.get("principal") else None,
    )
