"""Client for the network core's Home Assistant API."""

import re

from aiohttp import ClientError, ClientSession, ClientTimeout
from yarl import URL

ACTIONS_PATH = "/v1/home-assistant/actions"
ACTION_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
TOKEN = re.compile(r"[a-fA-F0-9]{64}")


class ElementalError(Exception):
    """The core could not fulfill the request."""


class ElementalAuthError(ElementalError):
    """The core rejected the configured token."""


def parse_origin(value: str) -> URL:
    """Parse an HTTPS origin for the Elemental API."""
    url = URL(value.strip())
    if (
        url.scheme != "https"
        or not url.host
        or url.user is not None
        or url.password is not None
        or url.path != "/"
        or url.query_string
        or url.fragment
    ):
        raise ValueError("Expected an HTTPS origin")
    return url.origin()


class ElementalClient:
    """Send only catalog requests and configured button presses."""

    def __init__(self, session: ClientSession, origin: URL, token: str) -> None:
        self._session = session
        self._origin = origin
        self._headers = {"Authorization": f"Bearer {token}"}

    async def _request(self, method: str, path: str, expected: int) -> object:
        try:
            async with self._session.request(
                method,
                self._origin.with_path(path),
                headers=self._headers,
                timeout=ClientTimeout(total=8),
                allow_redirects=False,
            ) as response:
                if response.status == 401:
                    raise ElementalAuthError("Invalid Elemental Studio token")
                if response.status != expected:
                    raise ElementalError(f"Elemental Studio returned HTTP {response.status}")
                return await response.json() if expected == 200 else None
        except (ClientError, TimeoutError, ValueError) as err:
            raise ElementalError("Failed to communicate with Elemental Studio") from err

    async def async_actions(self) -> dict[str, str]:
        """Get the IDs and labels of configured actions."""
        data = await self._request("GET", ACTIONS_PATH, 200)
        if not isinstance(data, list):
            raise ElementalError("Invalid Elemental Studio action catalog")
        actions = {}
        for item in data:
            if (
                not isinstance(item, dict)
                or not isinstance(action_id := item.get("id"), str)
                or not ACTION_ID.fullmatch(action_id)
                or not isinstance(name := item.get("name"), str)
                or not name.strip()
                or action_id in actions
            ):
                raise ElementalError("Invalid Elemental Studio action catalog")
            actions[action_id] = name
        return actions

    async def async_press(self, action_id: str) -> None:
        """Press a button once and wait for the core acknowledgement."""
        if not ACTION_ID.fullmatch(action_id):
            raise ElementalError("Invalid Elemental Studio action ID")
        await self._request("POST", f"{ACTIONS_PATH}/{action_id}/press", 204)
