from __future__ import annotations

from typing import Any

import pytest

from assistant.app import Assistant

URL_DENIED = "That website is not on your approved list."


def test_open_allowed_site(assistant: Assistant, platform: Any) -> None:
    assert (
        assistant.handle("go to nimc.gov.ng") == "Done. I have opened nimc.gov.ng in your browser."
    )
    assert platform.calls == [("open_url", "https://nimc.gov.ng")]


@pytest.mark.parametrize(
    "request_text",
    ["open javascript:alert(1)", "open file:///C:/", "go to evil.example", "open http://gov.ng"],
)
def test_bad_sites_open_nothing(assistant: Assistant, platform: Any, request_text: str) -> None:
    assert assistant.handle(request_text) == URL_DENIED
    assert platform.calls == []
