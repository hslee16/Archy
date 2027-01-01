"""A running tool does not stop `archy mcp` answering (#1955)."""

import json
import queue
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path

# The server with one extra tool that holds its thread until a file appears.
_SERVER = """
import sys, time
from pathlib import Path
import archy.mcp as mcp

def wait_for_file(path: str) -> str:
    while not Path(path).exists():
        time.sleep(0.01)
    return "released"

row = mcp._TOOLS[0].model_copy(update={"function": wait_for_file, "name": "wait_for_file"})
mcp._TOOLS = (row,)
mcp.create_server().run()
"""


def _until(answered: Callable[[], dict], wanted: int) -> list[dict]:
    """The responses up to and including the one to request `wanted`."""
    seen = [answered()]
    while seen[-1]["id"] != wanted:
        seen.append(answered())
    return seen


def test_ping_is_answered_and_a_cancelled_call_sends_nothing(tmp_path: Path):
    release = tmp_path / "release"
    server = subprocess.Popen(
        [sys.executable, "-c", _SERVER],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    stdin, stdout = server.stdin, server.stdout
    assert stdin is not None and stdout is not None
    lines: queue.Queue[str] = queue.Queue()
    threading.Thread(target=lambda: [lines.put(line) for line in stdout], daemon=True).start()

    def send(**message: object) -> None:
        stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
        stdin.flush()

    def answered() -> dict:
        while True:
            message = json.loads(lines.get(timeout=30))
            if "id" in message:
                return message

    call = {"name": "wait_for_file", "arguments": {"path": str(release)}}
    try:
        client = {"name": "t", "version": "0"}
        hello = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": client}
        send(id=1, method="initialize", params=hello)
        assert answered()["id"] == 1
        send(method="notifications/initialized")
        send(id=2, method="tools/call", params=call)
        send(id=3, method="ping")
        assert answered()["id"] == 3, "the ping waited for the running tool"
        # Both pings are read while the tool holds its thread, so the cancellation
        # between them was read too. mcp 1.x refuses the cancelled call with an error,
        # 2.x sends nothing; neither may send its result.
        send(method="notifications/cancelled", params={"requestId": 2})
        send(id=4, method="ping")
        refused = _until(answered, 4)
        release.write_text("")
        send(id=5, method="tools/call", params=call)
        after = _until(answered, 5)
        late = [*refused[:-1], *after[:-1]]
        assert all(m["id"] == 2 and "error" in m for m in late), late
        assert len(late) <= 1, late
        assert "released" in json.dumps(after[-1]["result"])
    finally:
        server.kill()
        server.wait()
