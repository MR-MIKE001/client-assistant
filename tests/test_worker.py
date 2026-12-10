"""The language model worker process (separate because of an OpenMP clash)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from assistant.brain.worker import WorkerIntentSource

REPO = Path(__file__).resolve().parents[1]

# A stand-in worker: answers "slow" after 5 s, anything else at once, and honours cancel.
FAKE_WORKER = r"""
import json, sys, threading, time
print(json.dumps({"ready": True}), flush=True)
cancelled = set()
def answer(job):
    if job["text"] == "slow":
        for _ in range(50):
            if job["id"] in cancelled:
                print(json.dumps({"id": job["id"], "output": None}), flush=True)
                return
            time.sleep(0.1)
    out = json.dumps({"action": "open_app", "name": job["text"]})
    print(json.dumps({"id": job["id"], "output": out}), flush=True)
for line in sys.stdin:
    message = json.loads(line)
    if "cancel" in message:
        cancelled.add(message["cancel"])
    else:
        threading.Thread(target=answer, args=(message,)).start()
"""


class PipePlatform:
    def spawn_pipe(self, command: list[str]) -> subprocess.Popen[bytes]:
        return subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE)


@pytest.fixture
def worker() -> Any:
    timeouts: list[str] = []
    source = WorkerIntentSource(
        PipePlatform(),  # type: ignore[arg-type]
        [sys.executable, "-c", FAKE_WORKER],
        timeout_s=1.0,
        on_timeout=timeouts.append,
    )
    assert source.ready.wait(10)
    source.timeouts = timeouts
    yield source
    source.close()


def test_answer(worker: Any) -> None:
    assert worker.parse("notepad").model_dump() == {
        "action": "open_app", "name": "notepad", "reply": ""
    }  # fmt: skip


def test_timeout_is_unknown_and_reported(worker: Any) -> None:
    started = time.monotonic()
    assert worker.parse("slow").action == "unknown"
    assert time.monotonic() - started < 1.5
    assert worker.timeouts == ["slow"]
    assert worker.parse("calculator").action == "open_app"  # still works afterwards


def test_cancel(worker: Any) -> None:
    threading.Timer(0.2, worker.cancel).start()
    started = time.monotonic()
    assert worker.parse("slow").action == "unknown"
    assert time.monotonic() - started < 0.8
    assert worker.timeouts == []


def test_late_answers_are_not_kept(worker: Any) -> None:
    """A reply that arrives after a timeout or cancel is dropped, not held for ever."""
    for _ in range(3):
        assert worker.parse("slow").action == "unknown"
    threading.Timer(0.2, worker.cancel).start()
    assert worker.parse("slow").action == "unknown"
    assert worker.parse("notepad").action == "open_app"
    deadline = time.monotonic() + 3
    while (worker._results or worker._cancelled) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert worker._results == {}
    assert worker._cancelled == set()


def test_cancel_after_finishing_is_a_no_op(worker: Any) -> None:
    assert worker.parse("notepad").action == "open_app"
    worker.cancel()
    assert worker._cancelled == set()


def test_dead_worker_gives_unknown() -> None:
    source = WorkerIntentSource(
        PipePlatform(),  # type: ignore[arg-type]
        [sys.executable, "-c", 'print(\'{"ready": false, "error": "no model"}\')'],
        timeout_s=1,
    )
    assert source.ready.wait(10)
    assert source.failed == "no model"
    assert source.parse("notepad").action == "unknown"


@pytest.mark.model
@pytest.mark.slow
def test_real_worker_with_whisper_in_the_same_app() -> None:
    """The real worker answers while CTranslate2 (Whisper) is loaded in this process."""
    if not (REPO / "models" / "qwen2.5-1.5b-instruct-q4_k_m.gguf").is_file():
        pytest.skip("model not downloaded")
    from assistant.audio.stt import Transcriber
    from assistant.config import load_config

    Transcriber(REPO / "models" / "faster-whisper-base", load_config(REPO / "config").speech_input)
    env = {**os.environ, "PYTHONPATH": str(REPO / "src")}
    process = subprocess.Popen(
        [sys.executable, "-m", "assistant", "--llm-worker"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env,
    )  # fmt: skip
    assert process.stdin and process.stdout
    assert json.loads(process.stdout.readline()) == {"ready": True}
    process.stdin.write(b'{"id": 1, "text": "open notepad"}\n')
    process.stdin.flush()
    reply = json.loads(process.stdout.readline())
    process.kill()
    assert json.loads(reply["output"]) == {"action": "open_app", "name": "notepad"}
