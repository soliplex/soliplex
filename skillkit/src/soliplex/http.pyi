"""The host API of skillkit skill scripts: 'from soliplex import http'."""

from typing import TypedDict

class Response(TypedDict):
    status: int
    url: str
    content_type: str
    text: str

async def get(
    url: str, params: dict[str, str | int | float | bool] | None = None
) -> Response:
    """GET a URL under the skill's 'network' prefixes."""
