from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import BaseModel, Field

from assistant.brain.grammar import MAX_GRAMMAR_STRING, build_grammar
from assistant.brain.schemas import KNOWN_ACTIONS

REPO = Path(__file__).resolve().parents[1]
RUNTIME = REPO / "models" / "llama-runtime"
MODEL = REPO / "models" / "qwen2.5-1.5b-instruct-q4_k_m.gguf"


def test_grammar_allows_exactly_the_known_actions() -> None:
    grammar = build_grammar()
    produced = set(re.findall(r'"\\"([a-z_]+)\\""', grammar))
    actions = {name for name in produced if name in KNOWN_ACTIONS}
    assert actions == KNOWN_ACTIONS


def test_grammar_limits_every_string() -> None:
    grammar = build_grammar()
    limits = [int(n) for n in re.findall(r"char\{\d+,(\d+)\}", grammar)]
    assert limits and max(limits) <= MAX_GRAMMAR_STRING
    assert "char*" not in grammar and "char+" not in grammar


def test_reply_is_never_requested_from_the_model() -> None:
    assert "reply" not in build_grammar()


def test_grammar_follows_schema_changes() -> None:
    from typing import Literal

    class Extra(BaseModel):
        action: Literal["extra_action"]
        note: str = Field(max_length=5)

    assert '"\\"extra_action\\""' in build_grammar((Extra,))
    assert "char{0,5}" in build_grammar((Extra,))


def test_unbounded_strings_are_refused() -> None:
    class Bad(BaseModel):
        text: str

    with pytest.raises(ValueError, match="maximum length"):
        build_grammar((Bad,))


def run_isolated(code: str) -> str:
    """llama.cpp must not load in the test process: its OpenMP clashes with Whisper's."""
    env = {**os.environ, "PYTHONPATH": str(REPO / "src")}
    done = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=900
    )
    assert done.returncode == 0, done.stderr[-2000:]
    return done.stdout


@pytest.mark.model
def test_llama_cpp_accepts_the_grammar() -> None:
    if not (RUNTIME / "llama.dll").is_file():
        pytest.skip("llama.cpp runtime not downloaded")
    code = "; ".join(
        [
            "from pathlib import Path",
            "from assistant.brain.llm import use_runtime",
            "from assistant.brain.grammar import build_grammar",
            f"use_runtime(Path({str(RUNTIME)!r}))",
            "from llama_cpp import LlamaGrammar",
            "assert LlamaGrammar.from_string(build_grammar(), verbose=False) is not None",
            "print('ok')",
        ]
    )
    assert run_isolated(code).strip().endswith("ok")


@pytest.mark.model
@pytest.mark.slow
def test_fixture_accuracy_is_at_least_85_percent() -> None:
    """Phase 2 acceptance. Runs the real model: about three minutes on a 2-core laptop."""
    if not MODEL.is_file() or not (RUNTIME / "llama.dll").is_file():
        pytest.skip("model or runtime not downloaded")
    script = str(REPO / "scripts" / "evaluate_llm.py")
    output = run_isolated(
        f"import runpy, sys; sys.argv = ['x']; runpy.run_path({script!r}, run_name='__main__')"
    )
    found = re.search(r"^(\d+)/40 = ", output, re.M)
    assert found is not None, output
    assert int(found.group(1)) / 40 >= 0.85, output
