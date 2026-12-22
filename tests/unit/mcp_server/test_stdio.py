import json
import subprocess
import sys
import threading
from pathlib import Path

_API_ROOT = Path(__file__).resolve().parents[3]
_STARTUP_LOG = "Servidor MCP do Locus em stdio"


def test_stdio_initialize_is_json_and_logs_stay_on_stderr() -> None:
    request = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "locus-test", "version": "0"},
        },
    }
    process = subprocess.Popen(
        [sys.executable, "src/mcp_server/__main__.py"],
        cwd=_API_ROOT,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    stdout = ""
    stderr = ""
    try:
        assert process.stdin is not None
        assert process.stdout is not None
        assert process.stderr is not None
        process.stdin.write(json.dumps(request) + "\n")
        process.stdin.flush()

        box: list[str] = []

        def _read_stdout() -> None:
            assert process.stdout is not None
            box.append(process.stdout.readline())

        reader = threading.Thread(target=_read_stdout)
        reader.start()
        reader.join(timeout=20)
        assert not reader.is_alive()
        stdout = box[0]
    finally:
        process.kill()
        process.wait(timeout=5)
        if process.stderr is not None:
            stderr = process.stderr.read()

    payload = json.loads(stdout)
    assert payload["jsonrpc"] == "2.0"
    assert payload["id"] == 1
    assert payload["result"]["serverInfo"]["name"] == "locus"
    assert _STARTUP_LOG not in stdout
    assert "INFO" not in stdout
    assert _STARTUP_LOG in stderr
