"""Download and verify the models into models/.

uv run python scripts/fetch_models.py [--group llm stt tts] [--dest models]
"""

from assistant.models import main

if __name__ == "__main__":
    raise SystemExit(main())
