import os

import pytest
from mcp import Client

from mcp_server.server import mcp


@pytest.mark.asyncio
async def test_empty_server_completes_initialize_and_lists_no_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("LOCUS_ACCESS_TOKEN", raising=False)

    async with Client(mcp, raise_exceptions=True) as client:
        assert client.server_info is not None
        assert client.server_info.name == "locus"
        listed = await client.list_tools()

    assert listed.tools == []
    assert "LOCUS_ACCESS_TOKEN" not in os.environ
