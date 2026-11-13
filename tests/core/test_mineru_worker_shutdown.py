from __future__ import annotations

import subprocess
import sys
import threading
import time

from langchain_app.services import parsing


def test_parser_budget_allows_complex_pdfs_and_honors_override(monkeypatch):
    monkeypatch.delenv("DOC_VERIFICATION_MINERU_PARSE_TIMEOUT_SECONDS", raising=False)
    assert parsing._mineru_subprocess_timeout_seconds() == 600
    monkeypatch.setenv("DOC_VERIFICATION_MINERU_PARSE_TIMEOUT_SECONDS", "240")
    assert parsing._mineru_subprocess_timeout_seconds() == 240
    monkeypatch.setenv("DOC_VERIFICATION_MINERU_PARSE_TIMEOUT_SECONDS", "invalid")
    assert parsing._mineru_subprocess_timeout_seconds() == 600


def test_shutdown_does_not_wait_for_a_pipe_held_by_a_descendant(monkeypatch):
    """Model a reader holding stdout's lock after the worker has exited."""
    entered = threading.Event()
    release = threading.Event()
    closed = threading.Event()

    class BlockedPipe:
        def close(self):
            entered.set()
            release.wait(3)
            closed.set()

    class ExitedWorker:
        stdin = None
        stdout = BlockedPipe()
        stderr = None

        def poll(self):
            return 1

    monkeypatch.setattr(parsing, "_MINERU_WORKER_PROCESS", ExitedWorker())
    monkeypatch.setattr(parsing, "_MINERU_WORKER_RESPONSES", object())
    try:
        started = time.monotonic()
        parsing._stop_mineru_worker()
        elapsed = time.monotonic() - started
        assert entered.wait(1)
        assert elapsed < 1
        assert not closed.is_set()
        assert parsing._MINERU_WORKER_PROCESS is None
        assert parsing._MINERU_WORKER_RESPONSES is None
    finally:
        release.set()
        assert closed.wait(1)


def test_shutdown_terminates_windows_worker_tree_before_closing_pipes(monkeypatch):
    calls = []

    class RunningWorker:
        pid = 12345
        stdin = stdout = stderr = None
        stopped = False

        def poll(self):
            return 0 if self.stopped else None

        def wait(self, timeout):
            assert self.stopped

        def terminate(self):
            calls.append("terminate")
            self.stopped = True

    worker = RunningWorker()

    def taskkill(command, **kwargs):
        assert command == ["taskkill", "/PID", "12345", "/T", "/F"]
        assert kwargs["timeout"] == 5
        calls.append("tree")
        worker.stopped = True

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    monkeypatch.setattr(subprocess, "run", taskkill)
    monkeypatch.setattr(parsing, "_MINERU_WORKER_PROCESS", worker)
    monkeypatch.setattr(parsing, "_MINERU_WORKER_RESPONSES", object())
    parsing._stop_mineru_worker()
    assert calls == ["tree"]
