"""The local language model. It only ever returns a validated intent (P2)."""

from __future__ import annotations

import ctypes
import logging
import os
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from assistant.brain.grammar import build_grammar
from assistant.brain.prompts import build_prompt, build_system_prompt, build_write_prompt
from assistant.brain.schemas import UNKNOWN, Intent, parse_intent
from assistant.config import Allowlist, LlmSection

log = logging.getLogger(__name__)

# Yields pieces of model output for a prompt.
Generator = Callable[[str], Iterator[str]]


class ModelUnavailable(Exception):
    pass


def use_runtime(runtime_dir: Path) -> None:
    """Point llama-cpp-python at the official llama.cpp build in ``runtime_dir``.

    The DLLs in the llama-cpp-python wheel crash on older CPUs (illegal instruction). The official
    build contains one CPU backend per CPU generation and picks the right one when it loads.
    """
    if not (runtime_dir / "llama.dll").is_file():
        raise ModelUnavailable(f"llama.cpp runtime not found in {runtime_dir}")
    os.environ["LLAMA_CPP_LIB_PATH"] = str(runtime_dir)
    os.add_dll_directory(str(runtime_dir))
    ggml = ctypes.CDLL(str(runtime_dir / "ggml.dll"))
    ggml.ggml_backend_load_all_from_path.argtypes = [ctypes.c_char_p]
    ggml.ggml_backend_load_all_from_path.restype = None
    ggml.ggml_backend_load_all_from_path(str(runtime_dir).encode("utf-8"))


def llama_generator(settings: LlmSection, model_path: Path, runtime_dir: Path) -> Generator:
    return llama_models(settings, model_path, runtime_dir)[0]


WRITE_TOKENS = 450  # D61: a short letter or a list of 36 states; never an essay


def llama_models(
    settings: LlmSection, model_path: Path, runtime_dir: Path
) -> tuple[Generator, Generator]:
    """(intent generator, writer). The intent generator can only produce an intent's JSON; the
    writer produces plain text for the person to read back and approve before it is typed."""
    if not model_path.is_file():
        raise ModelUnavailable(f"model file not found: {model_path}")
    use_runtime(runtime_dir)
    try:
        from llama_cpp import Llama, LlamaGrammar  # type: ignore[attr-defined]

        llama = Llama(
            model_path=str(model_path),
            n_ctx=settings.n_ctx,
            n_threads=settings.threads(),
            verbose=False,
        )
        grammar = LlamaGrammar.from_string(build_grammar(), verbose=False)
    except Exception as exc:
        raise ModelUnavailable(str(exc)) from exc

    def generate(prompt: str) -> Iterator[str]:
        stream: Any = llama.create_completion(
            prompt,
            max_tokens=settings.max_tokens,
            temperature=settings.temperature,
            grammar=grammar,
            stream=True,
        )
        for chunk in stream:
            yield chunk["choices"][0]["text"]

    def write(prompt: str) -> Iterator[str]:
        stream: Any = llama.create_completion(
            prompt,
            max_tokens=WRITE_TOKENS,
            temperature=0.3,
            repeat_penalty=1.3,  # small models loop ("Bida, Bida, Bida, ...")
            frequency_penalty=0.5,
            stop=["<|im_end|>", "<|im_start|>"],
            stream=True,
        )
        for chunk in stream:
            yield chunk["choices"][0]["text"]

    return generate, write


class LlmIntentSource:
    def __init__(
        self,
        generator: Generator,
        allowlist: Allowlist,
        timeout_s: float,
        on_timeout: Callable[[str], None] | None = None,
        writer: Generator | None = None,
    ) -> None:
        self._generate = generator
        self._writer = writer
        self._system = build_system_prompt(allowlist)
        self._timeout_s = timeout_s
        self._on_timeout = on_timeout
        self._model_lock = threading.Lock()
        self._cancel = threading.Event()

    def warm_up(self) -> None:
        """Process the long system prompt once, so later requests reuse it from the cache."""
        with self._model_lock:
            for _ in self._generate(build_prompt(self._system, "hello")):
                break

    def cancel(self) -> None:
        self._cancel.set()

    def raw(self, text: str) -> str | None:
        """Model output for a request, or None on timeout, cancel or failure."""
        cancel = self._cancel = threading.Event()
        deadline = time.monotonic() + self._timeout_s
        pieces: list[str] = []
        finished = threading.Event()
        ok = [False]

        def run() -> None:
            try:
                with self._model_lock:
                    for piece in self._generate(build_prompt(self._system, text)):
                        if cancel.is_set() or time.monotonic() > deadline:
                            return
                        pieces.append(piece)
                    ok[0] = True
            except Exception:
                log.exception("language model failed")
            finally:
                finished.set()

        threading.Thread(target=run, name="llm", daemon=True).start()
        while not finished.wait(0.02):
            if cancel.is_set():
                return None
            if time.monotonic() > deadline:
                break
        if finished.is_set() and ok[0]:
            return "".join(pieces)
        if time.monotonic() > deadline:
            cancel.set()
            log.warning("language model timed out after %s s", self._timeout_s)
            if self._on_timeout:
                self._on_timeout(text)
        return None

    def parse(self, text: str) -> Intent:
        raw = self.raw(text)
        return UNKNOWN if raw is None else parse_intent(raw)

    def write(self, topic: str, timeout_s: float = 120.0) -> str | None:
        """D61: plain text written for the person ("a short letter to my landlord"), or None."""
        if self._writer is None:
            return None
        cancel = self._cancel = threading.Event()
        deadline = time.monotonic() + timeout_s
        pieces: list[str] = []
        with self._model_lock:
            try:
                for piece in self._writer(build_write_prompt(topic)):
                    if cancel.is_set() or time.monotonic() > deadline:
                        return None
                    pieces.append(piece)
            except Exception:
                log.exception("language model failed to write")
                return None
        return "".join(pieces).strip() or None
