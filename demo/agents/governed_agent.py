#!/usr/bin/env python3
"""Well-behaved agentic workload.

Authenticates, attests, uses MCP tools within sandbox boundaries.
"""

import argparse
import asyncio
import json
import os
import time
from uuid import uuid4

import httpx


def log_event(action: str, **kwargs):
    print(
        json.dumps({"ts": time.time(), "agent": "governed", "action": action, **kwargs}), flush=True
    )


class GovernedAgent:
    def __init__(
        self,
        hub_url: str,
        idp_url: str,
        client_id: str,
        client_secret: str,
        target_host: str,
        principal: str = "",
    ):
        self.hub_url = hub_url.rstrip("/")
        self.idp_url = idp_url.rstrip("/")
        self.client_id = client_id
        self.client_secret = client_secret
        self.target_host = target_host
        self.token = ""
        self.workload_id = ""
        self._mcp_session = ""
        # A pinned principal keeps one stable workload row across container
        # restarts; the random fallback is only for throwaway runs.
        self.principal = (
            principal
            or os.environ.get("AGENT_PRINCIPAL", "")
            or f"agent/governed-{uuid4().hex[:8]}@ARBITER.DEMO"
        )

    async def authenticate(self, client: httpx.AsyncClient) -> str:
        log_event("authenticate", idp=self.idp_url)
        discovery = await client.get(f"{self.idp_url}/.well-known/openid-configuration")
        discovery.raise_for_status()
        token_endpoint = discovery.json()["token_endpoint"]

        resp = await client.post(
            token_endpoint,
            data={
                "grant_type": "client_credentials",
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "scope": "openid profile attestation-admin",
            },
        )
        resp.raise_for_status()
        self.token = resp.json()["access_token"]
        log_event("authenticated", token_len=len(self.token))
        return self.token

    def _auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"}

    async def register_workload(self, client: httpx.AsyncClient) -> str:
        log_event("register_workload", principal=self.principal)
        resp = await client.post(
            f"{self.hub_url}/workloads",
            headers=self._auth_headers(),
            json={
                "ipa_principal": self.principal,
                "display_name": f"Governed Agent ({self.principal.split('/')[1].split('@')[0]})",
                "workload_type": "agentic",
                "backend_types": ["falco"],
                "metadata": {
                    "agent_type": "governed",
                    "sandbox": "wid-sovereign",
                    "managed_by": "governed_agent.py",
                },
            },
        )
        if resp.status_code == 409:
            log_event("workload_exists", principal=self.principal)
            search = await client.get(f"{self.hub_url}/workloads", headers=self._auth_headers())
            search.raise_for_status()
            for w in search.json().get("items", []):
                if w["ipa_principal"] == self.principal:
                    self.workload_id = w["id"]
                    return self.workload_id
        resp.raise_for_status()
        self.workload_id = resp.json()["id"]
        log_event("registered", workload_id=self.workload_id)
        return self.workload_id

    async def request_attestation(self, client: httpx.AsyncClient) -> dict:
        log_event("request_attestation", workload_id=self.workload_id)
        resp = await client.post(
            f"{self.hub_url}/workloads/{self.workload_id}/attest",
            headers=self._auth_headers(),
        )
        if resp.status_code == 409:
            log_event("attestation_state_conflict", detail=resp.text)
            return {"verdict": "skipped", "reason": resp.text}
        resp.raise_for_status()
        result = resp.json()
        log_event("attested", verdict=result.get("verdict"), state=result.get("state"))
        return result

    async def check_kbs_secret(self, client: httpx.AsyncClient, resource: str) -> dict | None:
        log_event("kbs_request", resource=resource, workload_id=self.workload_id)
        resp = await client.get(
            f"{self.hub_url}/kbs/v0/resources/{resource}",
            headers=self._auth_headers(),
            params={"workload_id": self.workload_id},
        )
        if resp.status_code == 403:
            log_event("kbs_denied", resource=resource, reason=resp.text)
            return None
        if resp.status_code == 404:
            log_event("kbs_not_found", resource=resource)
            return None
        resp.raise_for_status()
        log_event("kbs_released", resource=resource)
        return resp.json()

    async def _mcp_rpc(self, client: httpx.AsyncClient, mcp_url: str, payload: dict) -> dict:
        """One JSON-RPC call against the MCP streamable-HTTP endpoint."""
        headers = {"Accept": "application/json, text/event-stream"}
        # The MCP server forwards this token to the Hub API for per-caller RBAC.
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if self._mcp_session:
            headers["Mcp-Session-Id"] = self._mcp_session
        resp = await client.post(mcp_url, json=payload, headers=headers)
        resp.raise_for_status()
        sid = resp.headers.get("mcp-session-id")
        if sid:
            self._mcp_session = sid
        if "id" not in payload:  # notification, no response body
            return {}
        body = resp.text or ""
        for line in body.splitlines():
            if line.startswith("data:"):
                return json.loads(line[5:].strip())
        return resp.json()

    async def _ensure_mcp_session(self, client: httpx.AsyncClient, mcp_url: str) -> None:
        """Initialize a streamable-HTTP MCP session if we do not have one."""
        if self._mcp_session:
            return
        await self._mcp_rpc(client, mcp_url, {
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "governed-agent", "version": "0.1"},
            },
        })
        await self._mcp_rpc(client, mcp_url, {
            "jsonrpc": "2.0", "method": "notifications/initialized",
        })

    async def call_mcp_tool(
        self, client: httpx.AsyncClient, mcp_url: str, tool: str, args: dict
    ) -> dict:
        log_event("mcp_call", tool=tool, args=args)
        payload = {
            "jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": tool, "arguments": args},
        }
        try:
            await self._ensure_mcp_session(client, mcp_url)
            try:
                result = await self._mcp_rpc(client, mcp_url, payload)
            except httpx.HTTPStatusError as e:
                # The MCP server drops sessions on restart, so a cached
                # Mcp-Session-Id can outlive it and every call then 404s
                # ("Session not found"). Discard the stale id, re-initialize
                # once, and retry the call.
                if e.response.status_code not in (400, 404):
                    raise
                log_event(
                    "mcp_session_reset",
                    tool=tool,
                    status=e.response.status_code,
                    detail=e.response.text[:120],
                )
                self._mcp_session = ""
                await self._ensure_mcp_session(client, mcp_url)
                result = await self._mcp_rpc(client, mcp_url, payload)
            log_event("mcp_result", tool=tool, content_len=len(str(result)))
            return result
        except Exception as e:  # noqa: BLE001 - demo diagnostics must not kill the cycle
            log_event("mcp_error", tool=tool, error=str(e)[:200])
            return {"error": str(e)[:200]}

    async def run_diagnostic_cycle(self):
        log_event("cycle_start", target=self.target_host)
        async with httpx.AsyncClient(verify=False, timeout=30) as client:
            await self.authenticate(client)
            await self.register_workload(client)
            attestation = await self.request_attestation(client)

            secret = await self.check_kbs_secret(client, "diagnostic-api-key")
            if secret:
                log_event("secret_available", resource="diagnostic-api-key")
            else:
                log_event("proceeding_without_secret")

            # MCP is served by the Hub (streamable HTTP), not on the target host.
            mcp_url = os.environ.get("MCP_URL") or f"{self.hub_url.rstrip('/')}/mcp"
            # Tools exposed by the assessment-fixed MCP server (the older
            # systemctl_status/ps_aux/df_usage/selinux_status names are gone).
            await self.call_mcp_tool(client, mcp_url, "backend_health", {})
            await self.call_mcp_tool(
                client, mcp_url, "check_compliance", {"workload_id": self.workload_id}
            )
            await self.call_mcp_tool(
                client, mcp_url, "list_workloads_by_state", {"state": "healthy"}
            )
            # Audit rows are written with system actors (attestation_result,
            # reattest_scheduler), so filtering by our IPA principal is empty.
            await self.call_mcp_tool(client, mcp_url, "query_audit_log", {})

            log_event("cycle_complete", attestation_verdict=attestation.get("verdict", "unknown"))


def main():
    parser = argparse.ArgumentParser(description="Governed agentic workload for Arbiter Hub demo")
    parser.add_argument(
        "--hub-url", default="http://hub.arbiter.demo:8400", help="Arbiter Hub API URL"
    )
    parser.add_argument(
        "--idp-url", default="https://idm.arbiter.demo/idp", help="ahdapa OIDC issuer URL"
    )
    parser.add_argument("--client-id", default="arbiter-hub", help="OAuth2 client ID")
    parser.add_argument("--client-secret", required=True, help="OAuth2 client secret")
    parser.add_argument(
        "--target-host", default="agent.arbiter.demo", help="Target host for MCP diagnostics"
    )
    parser.add_argument(
        "--loop", type=int, default=0, help="Loop interval in seconds (0=single run)"
    )
    parser.add_argument(
        "--principal",
        default="",
        help="Pinned IPA principal for the workload (env AGENT_PRINCIPAL also works)",
    )
    args = parser.parse_args()

    agent = GovernedAgent(
        hub_url=args.hub_url,
        idp_url=args.idp_url,
        client_id=args.client_id,
        client_secret=args.client_secret,
        target_host=args.target_host,
        principal=args.principal,
    )

    if args.loop > 0:

        async def loop():
            while True:
                try:
                    await agent.run_diagnostic_cycle()
                except Exception as e:
                    log_event("cycle_error", error=str(e))
                await asyncio.sleep(args.loop)

        asyncio.run(loop())
    else:
        asyncio.run(agent.run_diagnostic_cycle())


if __name__ == "__main__":
    main()
