import os
import socket
import subprocess
import time
from threading import Thread

import pytest
import uvicorn

from apps.api.main import create_app


@pytest.mark.parametrize("file", ["api.test.mjs", "mobile.test.mjs", "llm-mobile.test.mjs"])
def test_original_suite(engine, file):
    server = uvicorn.Server(uvicorn.Config(create_app(engine), log_level="warning"))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(200):
                if server.started:
                    break
                time.sleep(0.05)
            assert server.started
            env = {**os.environ, "TEST_API": f"http://127.0.0.1:{port}"}
            env.pop("DATABASE_URL", None)
            env.pop("ZHIJING_VAULT_KEY", None)
            subprocess.run(["node", "--test", "tests/" + file], env=env, check=True, timeout=100)
        finally:
            server.should_exit = True
            thread.join(timeout=10)
