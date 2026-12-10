"""The language model runs in its own process.

faster-whisper (CTranslate2) and llama.cpp each bring a different OpenMP runtime, and the two
cannot share one process. A separate process also keeps a model crash away from the app.

Protocol over stdin and stdout, one JSON object per line:
  app -> worker:  {"id": 1, "text": "open notepad"}   or   {"cancel": 1}
                  or {"id": 2, "write": "a short letter to my landlord"} (D61: plain text)
  worker -> app:  {"ready": true} once, then {"id": 1, "output": "<raw JSON>" | null}
The worker never acts on anything. It only returns text, which the app validates.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import queue
import sys
import threading
import time
from typing import IO, Any

from assistant.brain.schemas import UNKNOWN, Intent, parse_intent
from assistant.platform_adapter import Platform

log = logging.getLogger(__name__)

WRITE_TIMEOUT_S = 120.0  # D61: up to 450 words of text on a 2-core laptop


def serve(stdin: IO[str], stdout: IO[str]) -> int:
    """Worker side."""
    from assistant.brain.llm import LlmIntentSource, ModelUnavailable, llama_models
    from assistant.config import load_allowlist, load_config, models_dir, resolve_model_path

    config = load_config()
    try:
        generator, writer = llama_models(
            config.llm, resolve_model_path(config.llm.model_path), models_dir() / "llama-runtime"
        )
    except ModelUnavailable as exc:
        print(json.dumps({"ready": False, "error": str(exc)}), file=stdout, flush=True)
        return 1
    # The worker's own limit is generous; the app enforces the real timeout and sends cancel.
    source = LlmIntentSource(generator, load_allowlist(), timeout_s=120, writer=writer)
    source.warm_up()
    print(json.dumps({"ready": True}), file=stdout, flush=True)

    jobs: queue.Queue[dict[str, Any] | None] = queue.Queue()
    current: list[int | None] = [None]

    def reader() -> None:
        for line in stdin:
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if "cancel" in message:
                if message["cancel"] == current[0]:
                    source.cancel()
            else:
                jobs.put(message)
        jobs.put(None)

    threading.Thread(target=reader, daemon=True).start()
    while (job := jobs.get()) is not None:
        current[0] = int(job["id"])
        if "write" in job:
            output = source.write(str(job["write"])[:200])
        else:
            output = source.raw(str(job.get("text", ""))[:300])
        current[0] = None
        print(json.dumps({"id": job["id"], "output": output}), file=stdout, flush=True)
    return 0


class WorkerIntentSource:
    """App side: sends a request to the worker and waits up to the timeout for its answer."""

    def __init__(
        self,
        platform: Platform,
        command: list[str],
        timeout_s: float,
        on_timeout: Any = None,
    ) -> None:
        self._process = platform.spawn_pipe(command)
        self._timeout_s = timeout_s
        self._on_timeout = on_timeout
        self._lock = threading.Lock()
        self._next_id = 0
        self._results: dict[int, str | None] = {}
        self._arrived = threading.Condition()
        self._cancelled: set[int] = set()
        self._active: int | None = None
        self.ready = threading.Event()
        self.failed: str | None = None
        threading.Thread(target=self._read, name="llm-worker-reader", daemon=True).start()

    def _read(self) -> None:
        assert self._process.stdout is not None
        for raw in self._process.stdout:
            try:
                message = json.loads(raw)
            except ValueError:
                continue
            if "ready" in message:
                if not message["ready"]:
                    self.failed = str(message.get("error", "model unavailable"))
                self.ready.set()
                continue
            with self._arrived:
                job = int(message["id"])
                if job in self._cancelled:
                    # The app gave up on this request (timeout or stop); nobody will collect it.
                    self._cancelled.discard(job)
                    continue
                self._results[job] = message.get("output")
                self._arrived.notify_all()
        if not self.ready.is_set():
            self.failed = "language model process ended"
        self.ready.set()
        with self._arrived:
            self._arrived.notify_all()

    def _send(self, message: dict[str, Any]) -> None:
        assert self._process.stdin is not None
        self._process.stdin.write((json.dumps(message) + "\n").encode())
        self._process.stdin.flush()

    def raw(self, text: str) -> str | None:
        return self._ask({"text": text}, text, self._timeout_s)

    def write(self, topic: str) -> str | None:
        """D61: plain text the model writes for the person; slower, so a longer wait."""
        return self._ask({"write": topic}, topic, WRITE_TIMEOUT_S)

    def _ask(self, request: dict[str, Any], text: str, timeout_s: float) -> str | None:
        if not self.ready.is_set() or self.failed or self._process.poll() is not None:
            return None
        with self._lock:
            self._next_id += 1
            job = self._active = self._next_id
            try:
                self._send({"id": job, **request})
            except OSError:
                return None
        deadline = time.monotonic() + timeout_s
        with self._arrived:
            while job not in self._results and job not in self._cancelled:
                left = deadline - time.monotonic()
                if left <= 0 or self._process.poll() is not None:
                    break
                self._arrived.wait(min(left, 0.05))
            output = self._results.pop(job, None)
            done = job not in self._cancelled and output is not None
            if self._active == job:
                # So a later stop does not "cancel" a request that has already finished.
                self._active = None
        if not done and job not in self._cancelled and time.monotonic() >= deadline:
            self._cancel_job(job)
            if self._on_timeout:
                self._on_timeout(text)
        return output if done else None

    def _cancel_job(self, job: int) -> None:
        with self._arrived:
            self._cancelled.add(job)
            self._arrived.notify_all()
        with contextlib.suppress(OSError):
            self._send({"cancel": job})

    def parse(self, text: str) -> Intent:
        output = self.raw(text)
        return UNKNOWN if output is None else parse_intent(output)

    def cancel(self) -> None:
        if self._active is not None:
            self._cancel_job(self._active)

    def close(self) -> None:
        self._process.kill()


def worker_command() -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "--llm-worker"]
    return [sys.executable, "-m", "assistant", "--llm-worker"]


def main() -> int:
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    # File descriptors 0 and 1 are the pipes from the app, also in the windowed build where
    # sys.stdin and sys.stdout may be None.
    stdin = open(0, encoding="utf-8", closefd=False)  # noqa: SIM115
    stdout = open(1, "w", encoding="utf-8", closefd=False)  # noqa: SIM115
    # Library output must never mix with the protocol.
    sys.stdout = sys.stderr or open(os.devnull, "w")  # noqa: SIM115
    return serve(stdin, stdout)
