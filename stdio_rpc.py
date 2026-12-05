import json
import os
import queue
import subprocess
import threading
from contextlib import contextmanager
from itertools import count
from pathlib import Path


@contextmanager
def rpc_connection(command, *, timeout=10, version=None):
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    with subprocess.Popen(
        command, cwd=Path(__file__).resolve().parent, stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="utf-8",
        errors="replace", creationflags=flags,
    ) as process:
        replies = queue.Queue()
        request_ids = count(1)

        def read_output():
            for line in process.stdout:
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                if isinstance(message, dict) and ("result" in message or "error" in message):
                    replies.put(message)
            replies.put(None)

        def call(method, params=None, *, notify=False):
            message = {"method": method}
            if version is not None:
                message["jsonrpc"] = version
            if params is not None:
                message["params"] = params
            if not notify:
                message["id"] = next(request_ids)
            process.stdin.write(json.dumps(message) + "\n")
            process.stdin.flush()
            if notify:
                return None

            try:
                reply = replies.get(timeout=timeout)
            except queue.Empty as error:
                raise RuntimeError(f"{method} timed out") from error
            if not reply or reply.get("id") != message["id"] or "error" in reply:
                raise RuntimeError(f"{method} did not return data")
            return reply["result"]

        reader = threading.Thread(target=read_output, daemon=True)
        reader.start()
        try:
            yield call
        finally:
            if process.poll() is None:
                process.kill()
            reader.join()
