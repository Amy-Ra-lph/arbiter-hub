"""IPA JSON-RPC client using session-cookie authentication."""

from __future__ import annotations

import httpx

DUPLICATE_ENTRY = 4002


class IPAError(Exception):
    """Raised when IPA rejects a request."""


class IPAClient:
    def __init__(self, url: str, verify: bool = False) -> None:
        self.url = url.rstrip("/")
        self.verify = verify
        self._session_cookie: str | None = None

    async def login(self, http: httpx.AsyncClient, username: str, password: str) -> None:
        response = await http.post(
            f"{self.url}/ipa/session/login_password",
            data={"user": username, "password": password},
            headers={
                "Referer": f"{self.url}/ipa",
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )
        response.raise_for_status()
        self._session_cookie = response.cookies.get("ipa_session")

    async def _rpc(self, http: httpx.AsyncClient, method: str, args: list, options: dict) -> dict:
        headers = {
            "Content-Type": "application/json",
            "Referer": f"{self.url}/ipa",
        }
        if self._session_cookie:
            headers["Cookie"] = f"ipa_session={self._session_cookie}"
        response = await http.post(
            f"{self.url}/ipa/json",
            json={"method": method, "params": [args, options]},
            headers=headers,
        )
        response.raise_for_status()
        return response.json()

    async def ensure_service(self, http: httpx.AsyncClient, principal: str) -> dict:
        result = await self._rpc(http, "service_add", [principal], {"force": True})
        error = result.get("error")
        if error:
            if error.get("code") == DUPLICATE_ENTRY:
                return {
                    "created": False,
                    "principal": principal,
                    "detail": error.get("message", "already exists"),
                }
            raise IPAError(
                f"service_add failed for {principal}: "
                f"{error.get('code', '?')} {error.get('message', error)}"
            )
        return {"created": True, "principal": principal}

    async def service_exists(self, http: httpx.AsyncClient, principal: str) -> bool:
        result = await self._rpc(http, "service_show", [principal], {})
        return result.get("error") is None
