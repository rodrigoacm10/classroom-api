import asyncio
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

logging.basicConfig(
    level=logging.INFO,
    stream=sys.stderr,
    format="%(levelname)s %(name)s: %(message)s",
)
logging.getLogger("mcp_server").info("Servidor MCP do Locus em stdio")


def main() -> None:
    from mcp_server.server import mcp

    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
