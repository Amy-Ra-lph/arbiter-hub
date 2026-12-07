"""Async Hub API client."""

from __future__ import annotations

import warnings

import httpx

from .auth import TokenProvider


class HubAPIError(Exception):
    """Raised when the Hub API returns a non-success status."""

    def __init__(self, status_code: int, body: str) -> None:
        self.status_code = status_code
        self.body = body
        super().__init__(f"HTTP {status_code}: {body}")


class HubClient:
    def __init__(
        self,
        hub_url: str,
        tokens: TokenProvider,
        http: httpx.AsyncClient | None = None,
        verify: bool = False,
    ) -> None:
        self.hub_url = hub_url.rstrip("/")
        self.tokens = tokens
        self.verify = verify
        self._http = http
        self._owns_http = http is None
        if verify is False:
            warnings.warn(
                "TLS verification is disabled (demo mode). Pass --verify for production.",
                DeprecationWarning,
                stacklevel=2,
            )

    def _client(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient(verify=self.verify)
        return self._http

    async def aclose(self) -> None:
        if self._http is not None and self._owns_http:
            await self._http.aclose()
            self._http = None

    async def __aenter__(self) -> HubClient:
        return self

    async def __aexit__(self, *exc) -> None:
        await self.aclose()

    async def _request(
        self, method: str, path: str, *, auth: bool = True, **kwargs,
    ) -> httpx.Response:
        client = self._client()
        headers = dict(kwargs.pop("headers", {}))
        if auth:
            headers["Authorization"] = f"Bearer {await self.tokens.get_token(client)}"
        response = await client.request(method, f"{self.hub_url}{path}", headers=headers, **kwargs)
        if response.status_code == 401 and auth:
            self.tokens.invalidate()
            headers["Authorization"] = f"Bearer {await self.tokens.get_token(client)}"
            response = await client.request(
                method, f"{self.hub_url}{path}", headers=headers, **kwargs
            )
        if response.status_code >= 400:
            raise HubAPIError(response.status_code, response.text)
        return response

    async def health(self) -> dict:
        response = await self._request("GET", "/health", auth=False)
        return response.json()

    async def backends(self) -> dict:
        response = await self._request("GET", "/backends")
        return response.json()

    async def list_workloads(
        self,
        state: str | None = None,
        workload_type: str | None = None,
        count: int = 25,
    ) -> list[dict]:
        items: list[dict] = []
        start_index = 1
        while True:
            params: dict[str, str | int] = {"count": count}
            if state:
                params["state"] = state
            if workload_type:
                params["workload_type"] = workload_type
            if start_index > 1:
                params["startIndex"] = start_index
            page = (await self._request("GET", "/workloads", params=params)).json()
            page_items = page.get("items", [])
            items.extend(page_items)
            total = int(page.get("total", len(items)))
            if not page_items or len(items) >= total:
                return items
            start_index += len(page_items)

    async def get_workload(self, workload_id: str) -> dict:
        response = await self._request("GET", f"/workloads/{workload_id}")
        return response.json()

    async def enroll(
        self,
        principal: str,
        display_name: str,
        workload_type: str,
        backend_types: list[str],
        auto_attest: bool = True,
        metadata: dict | None = None,
    ) -> dict:
        payload = {
            "ipa_principal": principal,
            "display_name": display_name,
            "workload_type": workload_type,
            "backend_types": backend_types,
            "auto_attest": auto_attest,
            "metadata": metadata or {"enrolled_by": "arbiter-hub-ctl"},
        }
        response = await self._request("POST", "/ci/enroll", json=payload)
        return response.json()

    async def revoke(self, workload_id: str, justification: str) -> dict:
        response = await self._request(
            "POST", f"/workloads/{workload_id}/revoke", json={"justification": justification}
        )
        return response.json()
