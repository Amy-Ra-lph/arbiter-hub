"""Command line entry point for arbiter-hub-ctl."""

from __future__ import annotations

import asyncio
import json
import os
from contextlib import contextmanager

import click
import httpx
from rich.console import Console

from .auth import AuthError, TokenProvider
from .client import HubAPIError, HubClient
from .commands import enroll as enroll_cmd
from .commands import generate_env as generate_env_cmd
from .commands import list_cmd
from .commands import quick_enroll as quick_enroll_cmd
from .commands import revoke as revoke_cmd
from .commands import status as status_cmd
from .config import AppConfig, ConfigError, load_config
from .providers.ipa import IPAClient, IPAError

HANDLED_ERRORS = (ConfigError, AuthError, HubAPIError, IPAError, httpx.HTTPError)


@contextmanager
def _hub_client(cfg: AppConfig, verify: bool):
    tokens = TokenProvider(
        idp_url=cfg.auth.idp_url,
        client_id=cfg.auth.client_id,
        client_secret=cfg.auth.client_secret,
        scopes=cfg.auth.scopes,
        verify=verify,
    )
    http = httpx.AsyncClient(verify=verify)
    client = HubClient(cfg.hub.url, tokens, http=http, verify=verify)
    # The HTTP client lives for the duration of the one-shot CLI process; the
    # interpreter reclaims it on exit, so there is no explicit close here.
    yield client


def common_options(command):
    command = click.option("--config", "config_path", type=click.Path())(command)
    command = click.option("--json", "json_output", is_flag=True, default=False)(command)
    command = click.option("--verify/--no-verify", "verify", default=False)(command)
    return command


def _effective(ctx, config_path, json_output, verify):
    parent = ctx.obj or {}
    path = config_path or parent.get("config_path")
    as_json = json_output or parent.get("json_output", False)
    do_verify = verify or parent.get("verify", False)
    cfg = load_config(path)
    return cfg, as_json, do_verify


def _fail(ctx, exc: Exception) -> None:
    label = "Error loading config" if isinstance(exc, ConfigError) else "Error"
    click.echo(f"{label}: {exc}", err=True)
    ctx.exit(1)


def _is_healthy(payload: dict) -> bool:
    health = payload.get("health", {})
    backends = payload.get("backends", {})
    return bool(health.get("backends_healthy", True)) and all(
        info.get("healthy") for info in backends.values()
    )


@click.group()
@click.option(
    "--config", "config_path", type=click.Path(),
    default=None, help="Path to config.toml",
)
@click.option("--json", "json_output", is_flag=True, default=False, help="Machine-readable output")
@click.option("--verify/--no-verify", "verify", default=False, help="Verify TLS certificates")
@click.pass_context
def main(ctx, config_path, json_output, verify):
    """Manage Arbiter Hub workloads."""
    ctx.ensure_object(dict)
    ctx.obj["config_path"] = config_path
    ctx.obj["json_output"] = json_output
    ctx.obj["verify"] = verify


@main.command()
@common_options
@click.pass_context
def status(ctx, config_path, json_output, verify):
    """Show Hub and backend health."""
    try:
        cfg, as_json, do_verify = _effective(ctx, config_path, json_output, verify)
        with _hub_client(cfg, do_verify) as client:
            payload = asyncio.run(status_cmd.collect(client))
    except HANDLED_ERRORS as exc:
        _fail(ctx, exc)
        return

    if as_json:
        click.echo(json.dumps(payload, indent=2))
        healthy = _is_healthy(payload)
    else:
        healthy = status_cmd.render(payload, cfg.hub.url, Console())
    ctx.exit(0 if healthy else 1)


@main.group()
def workload():
    """Workload lifecycle commands."""


@workload.command("list")
@common_options
@click.option("--state", default=None, help="Filter by workload state")
@click.option("--type", "workload_type", default=None, help="Filter by workload type")
@click.option("--count", default=25, show_default=True, help="Page size")
@click.pass_context
def workload_list(ctx, config_path, json_output, verify, state, workload_type, count):
    """List workloads."""
    try:
        cfg, as_json, do_verify = _effective(ctx, config_path, json_output, verify)
        with _hub_client(cfg, do_verify) as client:
            items = asyncio.run(list_cmd.collect(client, state, workload_type, count))
    except HANDLED_ERRORS as exc:
        _fail(ctx, exc)
        return

    if as_json:
        click.echo(json.dumps(items, indent=2))
    else:
        list_cmd.render(items, Console())


@workload.command("enroll")
@common_options
@click.option("--name", required=True, help="Display name for the workload")
@click.option("--principal", default=None, help="IPA principal (default: service/<name>@<realm>)")
@click.option("--type", "workload_type", default=None, help="Workload type")
@click.option("--backends", "backends", default=None, help="Comma-separated backend list")
@click.pass_context
def workload_enroll(
    ctx, config_path, json_output, verify, name, principal,
    workload_type, backends,
):
    """Enroll a workload via /ci/enroll."""
    try:
        cfg, as_json, do_verify = _effective(ctx, config_path, json_output, verify)
        principal = principal or enroll_cmd.derive_principal(name, cfg.defaults.realm)
        workload_type = workload_type or cfg.defaults.workload_type
        backend_types = (
            [part.strip() for part in backends.split(",") if part.strip()]
            if backends
            else cfg.defaults.backend_types
        )
        idm_password = None
        if cfg.idm is not None:
            if cfg.idm.auth_method != "password":
                raise IPAError(
                    "keytab authentication is not supported by the IPA session provider "
                    "(P2); set [idm] auth_method = \"password\""
                )
            idm_password = os.environ.get("ARBITER_IDM_ADMIN_PASSWORD") or click.prompt(
                f"IPA password for {cfg.idm.admin_user}@{cfg.idm.realm}", hide_input=True
            )

        with _hub_client(cfg, do_verify) as client:

            async def flow():
                ipa_client = None
                ipa_http = None
                if cfg.idm is not None:
                    ipa_client = IPAClient(cfg.idm.url, verify=do_verify)
                    ipa_http = httpx.AsyncClient(verify=do_verify)
                    await ipa_client.login(ipa_http, cfg.idm.admin_user, idm_password)
                return await enroll_cmd.enroll(
                    client,
                    name,
                    principal,
                    workload_type,
                    backend_types,
                    ipa_client=ipa_client,
                    http=ipa_http,
                )

            result = asyncio.run(flow())
    except HubAPIError as exc:
        if exc.status_code == 409:
            click.echo(f"⚠ Already enrolled: {name}")
            click.echo(f"  {exc}")
            ctx.exit(0)
            return
        _fail(ctx, exc)
        return
    except HANDLED_ERRORS as exc:
        _fail(ctx, exc)
        return

    if as_json:
        click.echo(json.dumps(result, indent=2))
        return
    enroll_cmd.render(result, name, principal, Console())


@workload.command("quick-enroll")
@common_options
@click.option("--name", required=True, help="Display name for the workload")
@click.option("--principal", default=None, help="IPA principal (default: service/<name>@<realm>)")
@click.option("--type", "workload_type", default=None, help="Workload type")
@click.option("--backends", "backends", default=None, help="Override auto-detect: comma-separated backend list")
@click.pass_context
def workload_quick_enroll(
    ctx, config_path, json_output, verify, name, principal,
    workload_type, backends,
):
    """Auto-detect healthy backends and enroll a workload in one step."""
    try:
        cfg, as_json, do_verify = _effective(ctx, config_path, json_output, verify)
        principal = principal or enroll_cmd.derive_principal(name, cfg.defaults.realm)
        workload_type = workload_type or cfg.defaults.workload_type
        backend_override = (
            [part.strip() for part in backends.split(",") if part.strip()]
            if backends
            else None
        )
        idm_password = None
        if cfg.idm is not None:
            if cfg.idm.auth_method != "password":
                raise IPAError(
                    "keytab authentication is not supported by the IPA session provider "
                    "(P2); set [idm] auth_method = \"password\""
                )
            idm_password = os.environ.get("ARBITER_IDM_ADMIN_PASSWORD") or click.prompt(
                f"IPA password for {cfg.idm.admin_user}@{cfg.idm.realm}", hide_input=True
            )

        with _hub_client(cfg, do_verify) as client:

            async def flow():
                ipa_client = None
                ipa_http = None
                if cfg.idm is not None:
                    ipa_client = IPAClient(cfg.idm.url, verify=do_verify)
                    ipa_http = httpx.AsyncClient(verify=do_verify)
                    await ipa_client.login(ipa_http, cfg.idm.admin_user, idm_password)
                return await quick_enroll_cmd.detect_and_enroll(
                    client,
                    name,
                    principal,
                    workload_type,
                    backend_override,
                    ipa_client=ipa_client,
                    http=ipa_http,
                )

            result = asyncio.run(flow())
    except HubAPIError as exc:
        if exc.status_code == 409:
            click.echo(f"⚠ Already enrolled: {name}")
            click.echo(f"  {exc}")
            ctx.exit(0)
            return
        _fail(ctx, exc)
        return
    except HANDLED_ERRORS as exc:
        _fail(ctx, exc)
        return

    if "error" in result:
        click.echo(f"Error: {result['error']}", err=True)
        ctx.exit(1)
        return

    if as_json:
        click.echo(json.dumps(result, indent=2))
        return
    quick_enroll_cmd.render(result, name, principal, Console())


@workload.command("revoke")
@common_options
@click.option("--id", "workload_id", required=True, help="Workload ID")
@click.option("--justification", required=True, help="Reason for revocation")
@click.option("--yes", is_flag=True, default=False, help="Skip confirmation prompt")
@click.pass_context
def workload_revoke(ctx, config_path, json_output, verify, workload_id, justification, yes):
    """Revoke a workload."""
    try:
        cfg, as_json, do_verify = _effective(ctx, config_path, json_output, verify)
        with _hub_client(cfg, do_verify) as client:

            async def flow():
                prior = await revoke_cmd.previous_state(client, workload_id)
                if not yes and not click.confirm(f"Revoke {workload_id}?"):
                    return None
                return prior, await revoke_cmd.revoke(client, workload_id, justification)

            outcome = asyncio.run(flow())
    except HANDLED_ERRORS as exc:
        _fail(ctx, exc)
        return

    if outcome is None:
        click.echo("Aborted.")
        return
    prior, result = outcome
    if as_json:
        click.echo(json.dumps({"previous_state": prior, **result}, indent=2))
        return
    revoke_cmd.render(result, workload_id, prior, Console())


@workload.command("generate-env")
@common_options
@click.option("--id", "workload_id", required=True, help="Workload ID")
@click.option("--output", default=None, help="Output path (default ./<name>.env)")
@click.pass_context
def workload_generate_env(ctx, config_path, json_output, verify, workload_id, output):
    """Write a .env file for governed_agent.py."""
    try:
        cfg, as_json, do_verify = _effective(ctx, config_path, json_output, verify)
        with _hub_client(cfg, do_verify) as client:
            fetched = asyncio.run(client.get_workload(workload_id))
    except HANDLED_ERRORS as exc:
        _fail(ctx, exc)
        return

    path = generate_env_cmd.write_env(cfg, fetched, output)
    if as_json:
        click.echo(json.dumps({"path": str(path)}, indent=2))
        return
    click.echo(f"Wrote {path}")


@main.group()
def cluster():
    """Cluster lifecycle operations (install, upgrade, migrate, rollback)."""


def _run_cluster_command(ctx, action, inventory, **kwargs):
    from .commands import cluster as cluster_cmd

    try:
        runner = action(cluster_cmd, inventory, **kwargs)
    except cluster_cmd.ClusterError as exc:
        click.echo(f"Error: {exc}", err=True)
        ctx.exit(1)
        return
    ctx.exit(0 if cluster_cmd.succeeded(runner) else 1)


@cluster.command()
@click.option("--inventory", required=True, type=click.Path(exists=True))
@click.option("--tags", default=None, help="Limit to roles: idm,hub,agent")
@click.pass_context
def install(ctx, inventory, tags):
    """Install the Arbiter Hub cluster."""

    _run_cluster_command(ctx, lambda mod, inv, **kw: mod.install(inv, **kw), inventory, tags=tags)


@cluster.command()
@click.option("--inventory", required=True, type=click.Path(exists=True))
@click.option("--version", default=None, help="Target version tag")
@click.pass_context
def upgrade(ctx, inventory, version):
    """Upgrade the Arbiter Hub cluster."""

    _run_cluster_command(
        ctx, lambda mod, inv, **kw: mod.upgrade(inv, **kw), inventory, version=version
    )


@cluster.command()
@click.option("--inventory", required=True, type=click.Path(exists=True))
@click.pass_context
def rollback(ctx, inventory):
    """Roll back the last upgrade."""

    _run_cluster_command(ctx, lambda mod, inv, **kw: mod.rollback(inv, **kw), inventory)


@cluster.command()
@click.option("--inventory", required=True, type=click.Path(exists=True))
@click.pass_context
def migrate(ctx, inventory):
    """Apply schema migrations."""

    _run_cluster_command(ctx, lambda mod, inv, **kw: mod.migrate(inv, **kw), inventory)


@cluster.command()
@click.option("--inventory", required=True, type=click.Path(exists=True))
@click.pass_context
def health(ctx, inventory):
    """Run the cluster health check."""

    _run_cluster_command(ctx, lambda mod, inv, **kw: mod.health(inv, **kw), inventory)


@cluster.command()
@click.option("--inventory", required=True, type=click.Path(exists=True))
@click.option("--output", default=None, help="Backup output directory")
@click.pass_context
def backup(ctx, inventory, output):
    """Back up the Hub database."""

    _run_cluster_command(
        ctx, lambda mod, inv, **kw: mod.backup(inv, **kw),
        inventory, output=output,
    )


if __name__ == "__main__":
    main()
