"""suppress_stdout must not affect other threads (the MCP transport lives on one)."""

import io
import sys
import threading

from zotero_mcp.utils import suppress_stdout


def test_suppression_is_thread_local(monkeypatch):
    real = io.TextIOWrapper(io.BytesIO(), write_through=True)
    monkeypatch.setattr(sys, "stdout", real)
    inside, release = threading.Event(), threading.Event()

    def worker():
        with suppress_stdout():
            print("hidden")
            inside.set()
            release.wait(5)

    thread = threading.Thread(target=worker)
    thread.start()
    try:
        assert inside.wait(5)
        assert sys.stdout.buffer is real.buffer
        print("visible")
    finally:
        release.set()
        thread.join()

    assert sys.stdout is real
    assert real.buffer.getvalue() == b"visible\n"


def test_nested_suppression_restores_stdout(monkeypatch):
    real = io.TextIOWrapper(io.BytesIO(), write_through=True)
    monkeypatch.setattr(sys, "stdout", real)
    with suppress_stdout():
        with suppress_stdout():
            print("hidden")
        print("still hidden")
    print("visible")
    assert sys.stdout is real
    assert real.buffer.getvalue() == b"visible\n"
