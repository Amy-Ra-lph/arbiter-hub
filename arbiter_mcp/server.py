# arbiter_mcp/server.py
from fastmcp import FastMCP
from fastmcp.server.dependencies import get_http_headers

from arbiter_mcp.client import ArbiterClient


def _caller_client(api_url: str) -> ArbiterClient:
    """Build an API client carrying the caller's bearer token.

    The Hub API enforces OIDC bearer auth on every protected route. Tools that
    called the API anonymously got `401 Unauthorized` back inside an HTTP 200
    MCP response, so the token presented to the MCP endpoint is forwarded
    per-request instead. This keeps per-caller RBAC intact: the API authorizes
    the original caller, not the MCP service.
    """
    headers = get_http_headers(include={"authorization"})
    auth = headers.get("authorization")
    return ArbiterClient(base_url=api_url, headers={"Authorization": auth} if auth else {})


def create_mcp_server(api_url: str = "http://localhost:8400") -> FastMCP:
    mcp = FastMCP("arbiter-hub-mcp")

    @mcp.tool()
    async def check_workload_status(workload_id: str) -> dict:
        """Check attestation status and state of a workload."""
        return await _caller_client(api_url).get_workload(workload_id)

    @mcp.tool()
    async def list_workloads_by_state(state: str | None = None) -> dict:
        """List workloads, optionally filtered by state."""
        return await _caller_client(api_url).list_workloads(state=state)

    @mcp.tool()
    async def check_compliance(workload_id: str) -> dict:
        """Check if a workload is compliant with active policies."""
        return await _caller_client(api_url).check_compliance(workload_id)

    @mcp.tool()
    async def verify_artifact(artifact_ref: str) -> dict:
        """Verify a cosign signature on a container image or artifact."""
        return await _caller_client(api_url).verify_artifact(artifact_ref)

    @mcp.tool()
    async def gate_check(workload_id: str) -> dict:
        """Full gate evaluation: compliance + state + attestation currency."""
        client = _caller_client(api_url)
        workload = await client.get_workload(workload_id)
        compliance = await client.check_compliance(workload_id)
        return {
            "workload_id": workload_id,
            "gate_passed": (
                workload.get("current_state") == "healthy" and compliance.get("compliant", False)
            ),
            "state": workload.get("current_state"),
            "compliance": compliance,
        }

    @mcp.tool()
    async def query_audit_log(actor: str | None = None, action: str | None = None) -> dict:
        """Query the attestation audit log."""
        return await _caller_client(api_url).query_audit(actor=actor, action=action)

    @mcp.tool()
    async def backend_health() -> dict:
        """Check health status of all attestation backends."""
        return await _caller_client(api_url).backend_health()

    return mcp
