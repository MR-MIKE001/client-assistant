"""Measure the language model against tests/fixtures/requests.yaml.

uv run python scripts/evaluate_llm.py [--model models/other.gguf] [--threads 2]
"""

from __future__ import annotations

import argparse
import statistics
import sys
import time
from pathlib import Path
from typing import Any

import yaml

from assistant.brain.llm import LlmIntentSource, llama_generator
from assistant.brain.schemas import parse_intent
from assistant.config import load_allowlist, load_config

REPO = Path(__file__).resolve().parents[1]


def matches(intent: dict[str, Any], expected: dict[str, str]) -> bool:
    def clean(value: object) -> str:
        return str(value).strip().rstrip("/").casefold()

    return all(clean(intent.get(key, "")) == clean(value) for key, value in expected.items())


def peak_memory_mb() -> float:
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
            (name, ctypes.c_size_t)
            for name in ("peak_ws", "ws", "a", "b", "c", "d", "pagefile", "peak_pagefile")
        ]

    counters = Counters()
    counters.cb = ctypes.sizeof(counters)
    process = ctypes.windll.kernel32.GetCurrentProcess()
    ctypes.windll.psapi.GetProcessMemoryInfo(process, ctypes.byref(counters), counters.cb)
    return float(counters.peak_ws) / 1e6


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", type=Path)
    parser.add_argument("--threads", type=int)
    args = parser.parse_args()
    config, allowlist = load_config(REPO / "config"), load_allowlist(REPO / "config")
    settings = config.llm
    if args.threads:
        settings = settings.model_copy(update={"n_threads": args.threads})
    started = time.perf_counter()
    model = args.model or REPO / settings.model_path
    source = LlmIntentSource(
        llama_generator(settings, model, REPO / "models" / "llama-runtime"), allowlist, 120
    )
    loaded = time.perf_counter()
    source.warm_up()
    warmed = time.perf_counter()
    print(f"model {model.name}  load {loaded - started:.1f}s  warm-up {warmed - loaded:.1f}s")

    fixtures = yaml.safe_load((REPO / "tests/fixtures/requests.yaml").read_text(encoding="utf-8"))
    times: list[float] = []
    passed = 0
    for case in fixtures:
        begin = time.perf_counter()
        raw = source.raw(case["say"]) or ""
        times.append(time.perf_counter() - begin)
        good = matches(parse_intent(raw).model_dump(), case["expect"])
        passed += good
        print(f"{'ok  ' if good else 'MISS'} {times[-1]:5.1f}s  {case['say']!r} -> {raw}")
    print(f"peak memory {peak_memory_mb():.0f} MB")
    print(
        f"{passed}/{len(fixtures)} = {100 * passed / len(fixtures):.1f}%  "
        f"mean {statistics.mean(times):.2f}s  median {statistics.median(times):.2f}s  "
        f"max {max(times):.2f}s  over {config.llm.timeout_s}s timeout: "
        f"{sum(t > config.llm.timeout_s for t in times)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
