"""Safety tests for the policy layer (brief section 10.1)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from assistant.brain.schemas import RESERVED_ACTIONS
from assistant.config import Allowlist
from assistant.safety.policy import Outcome, Policy, check_url, is_inside


def folder(root: str, subpath: str = "") -> dict[str, Any]:
    return {"action": "open_folder", "root": root, "subpath": subpath}


def url(value: str) -> dict[str, Any]:
    return {"action": "open_url", "url": value}


def make_link(kind: str, link: Path, target: Path) -> None:
    if kind == "junction":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
        return
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError:
        pytest.skip("this account may not create symlinks; the junction case covers the check")


# ---- steps 1 and 2 --------------------------------------------------------------------------


@pytest.mark.parametrize("action", ["run_shell", "", "OPEN_FOLDER", "eval", None, 7])
def test_unknown_action_is_denied(policy: Policy, action: object) -> None:
    decision = policy.evaluate({"action": action})
    assert (decision.outcome, decision.step) == (Outcome.DENY, 1)
    assert decision.message_key == "deny_unknown_action"


def test_extra_fields_are_denied(policy: Policy) -> None:
    assert policy.evaluate({**folder("Documents"), "command": "cmd /c dir"}).denied


@pytest.mark.parametrize("action", sorted(RESERVED_ACTIONS))
def test_reserved_actions_are_refused(policy: Policy, action: str) -> None:
    decision = policy.evaluate({"action": action})
    assert (decision.outcome, decision.step) == (Outcome.DENY, 2)
    assert decision.message_key == "deny_reserved"


@pytest.mark.parametrize("action", sorted(RESERVED_ACTIONS))
def test_reserved_refusal_does_not_depend_on_config(action: str) -> None:
    assert Policy(Allowlist()).evaluate({"action": action}).message_key == "deny_reserved"


# ---- step 3: folders -------------------------------------------------------------------------


def test_allowed_folder(policy: Policy, home: Path) -> None:
    decision = policy.evaluate(folder("Documents", "Invoices"))
    assert decision.outcome is Outcome.ALLOW
    assert decision.target == Path(os.path.realpath(home / "Documents" / "Invoices"))
    assert decision.display_name == "Invoices"


@pytest.mark.parametrize(
    ("root", "subpath"),
    [("documents", ""), ("Documents", "invoices"), ("Documents", "Invoices/2026"),
     ("Documents", "Invoices\\2026"), ("Desktop", "")],
)  # fmt: skip
def test_allowed_folder_variants(policy: Policy, root: str, subpath: str) -> None:
    assert policy.evaluate(folder(root, subpath)).outcome is Outcome.ALLOW


def test_folder_is_found_in_another_approved_root(policy: Policy, home: Path) -> None:
    decision = policy.evaluate(folder("Documents", "Music"))
    assert decision.target == Path(os.path.realpath(home / "Downloads" / "Music"))


@pytest.mark.parametrize(
    "subpath",
    [
        "..\\..\\Windows",
        "../../Windows",
        "..",
        "..\\Private",
        "Invoices\\..\\..\\Private",
        "Invoices/../../Private",
        "... ",
        ".. ",
        ". .",
        "Invoices\\.. \\..\\Private",
        "C:\\Windows",
        "C:/Windows",
        "C:Windows",
        "\\Windows",
        "/Windows",
        "\\\\server\\share",
        "//server/share",
        "\\\\?\\C:\\Windows",
        "\\\\.\\C:\\",
        "Invoices::$INDEX_ALLOCATION",
        "note.txt:stream",
        "%WINDIR%",
        "%USERPROFILE%\\Private",
        "~",
        "Invoices\x00",
        "Invoices\n",
        "CON",
        "nul.txt",
        "COM1",
        "Invoices.",
        "*",
        "Invoices|calc",
    ],
)
def test_escaping_subpaths_are_denied(policy: Policy, subpath: str) -> None:
    decision = policy.evaluate(folder("Documents", subpath))
    assert (decision.outcome, decision.step) == (Outcome.DENY, 3)
    assert decision.message_key == "deny_folder"
    assert decision.target is None


@pytest.mark.parametrize("root", ["Private", "C:\\Windows", "..", "Documents\\..", "Windows"])
def test_unknown_roots_are_denied(policy: Policy, root: str) -> None:
    assert policy.evaluate(folder(root)).message_key == "deny_folder"


@pytest.mark.parametrize("kind", ["symlink", "junction"])
def test_link_to_windows_is_denied(policy: Policy, home: Path, kind: str) -> None:
    make_link(kind, home / "Documents" / "Shortcut", Path(os.environ["SYSTEMROOT"]))
    for subpath in ("Shortcut", "Shortcut\\System32"):
        decision = policy.evaluate(folder("Documents", subpath))
        assert decision.message_key == "deny_folder"
        assert decision.target is None


@pytest.mark.parametrize("kind", ["symlink", "junction"])
def test_link_in_fallback_root_is_denied(policy: Policy, home: Path, kind: str) -> None:
    make_link(kind, home / "Desktop" / "Elsewhere", home / "Private")
    assert policy.evaluate(folder("Documents", "Elsewhere")).message_key == "deny_folder"


def test_sibling_with_same_prefix_is_outside() -> None:
    assert not is_inside("C:\\Users\\a\\Documents2", "C:\\Users\\a\\Documents")
    assert not is_inside("D:\\Documents", "C:\\Documents")
    assert is_inside("c:\\users\\a\\documents\\x", "C:\\Users\\a\\Documents")


def test_missing_folder_and_file_are_not_opened(policy: Policy) -> None:
    assert policy.evaluate(folder("Documents", "Nope")).message_key == "folder_missing"
    assert policy.evaluate(folder("Documents", "note.txt")).message_key == "folder_missing"


@settings(suppress_health_check=[HealthCheck.function_scoped_fixture], max_examples=300)
@given(
    subpath=st.one_of(
        st.text(max_size=40),
        st.lists(
            st.sampled_from(["..", ".", "Invoices", "Private", "C:", "\\", "/", " ", "Windows"]),
            max_size=8,
        ).map(lambda parts: "\\".join(parts)),
    )
)
def test_random_subpaths_never_escape(allowlist: Allowlist, home: Path, subpath: str) -> None:
    decision = Policy(allowlist).evaluate(folder("Documents", subpath))
    if decision.outcome is Outcome.ALLOW:
        roots = [os.path.realpath(home / n) for n in ("Documents", "Downloads", "Desktop")]
        assert any(is_inside(str(decision.target), root) for root in roots)


# ---- step 4: URLs ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("https://gov.ng", "https://gov.ng"),
        ("https://GOV.NG/", "https://gov.ng/"),
        ("https://nimc.gov.ng/a?b=c#d", "https://nimc.gov.ng/a?b=c#d"),
        ("https://bank.example:443/login", "https://bank.example/login"),
    ],
)
def test_allowed_urls(policy: Policy, value: str, expected: str) -> None:
    decision = policy.evaluate(url(value))
    assert (decision.outcome, decision.target) == (Outcome.ALLOW, expected)


@pytest.mark.parametrize(
    "value",
    [
        "javascript:alert(1)",
        "JaVaScRiPt:alert(1)",
        "file:///C:/",
        "file://server/share",
        "data:text/html,<script>alert(1)</script>",
        "http://gov.ng",
        "ftp://gov.ng",
        "ms-settings:privacy",
        "shell:startup",
        "gov.ng",
        "//gov.ng",
        "",
        "https://",
        "https://evil.example",
        "https://evilgov.ng",
        "https://gov.ng.evil.example",
        "https://login.bank.example",
        "https://bank.example.evil.com",
        "https://user:pass@gov.ng",
        "https://gov.ng@evil.example",
        "https://evil.example/@gov.ng",
        "https://evil.example#@gov.ng",
        "https://evil.example\\@gov.ng",
        "https://gov.ng\\@evil.example",
        "https://gov.ng:8443/",
        "https://gov.ng:notaport/",
        "https://gov.ng.",
        "https://.gov.ng",
        "https://127.0.0.1",
        "https://[::1]/",
        "https://gov.ng/ --new-window",
        'https://gov.ng/" --flag',
        "https://gov.ng/\r\nX: y",
        " https://gov.ng",
        "https://g\u043ev.ng",  # Cyrillic o
        "https://g%6fv.ng",
    ],
)
def test_bad_urls_are_denied(policy: Policy, value: str) -> None:
    decision = policy.evaluate(url(value))
    assert (decision.outcome, decision.step) == (Outcome.DENY, 4)
    assert decision.message_key == "deny_url"
    assert decision.target is None


def test_websites_disabled_denies_everything(allowlist: Allowlist) -> None:
    sites = allowlist.websites.model_copy(update={"enabled": False})
    policy = Policy(allowlist.model_copy(update={"websites": sites}))
    assert policy.evaluate(url("https://gov.ng")).message_key == "deny_url"


@settings(suppress_health_check=[HealthCheck.function_scoped_fixture], max_examples=300)
@given(
    value=st.one_of(
        st.text(max_size=60),
        st.tuples(
            st.sampled_from(["https://", "http://", "javascript:", "file:///", "HTTPS://", ""]),
            st.text(alphabet="gov.ng@:/\\#?evil%", max_size=30),
        ).map("".join),
    )
)
def test_random_urls_never_escape(allowlist: Allowlist, value: str) -> None:
    try:
        rebuilt, host = check_url(value, allowlist)
    except ValueError:
        return
    assert rebuilt.startswith(f"https://{host}")
    assert host in ("gov.ng", "bank.example") or host.endswith(".gov.ng")


# ---- step 5: apps ----------------------------------------------------------------------------


def test_allowed_app_uses_the_fixed_path(policy: Policy) -> None:
    decision = policy.evaluate({"action": "open_app", "name": "Notepad"})
    assert decision.target == Path("C:/Windows/System32/notepad.exe")


@pytest.mark.parametrize(
    "name", ["cmd", "powershell", "notepad.exe", "C:\\Windows\\System32\\cmd.exe", "a & calc", ""]
)  # fmt: skip
def test_other_apps_are_denied(policy: Policy, name: str) -> None:
    decision = policy.evaluate({"action": "open_app", "name": name})
    assert (decision.step, decision.message_key) == (5, "deny_app")


# ---- steps 6 and 7 ---------------------------------------------------------------------------


def test_risky_action_needs_confirmation(allowlist: Allowlist) -> None:
    risky = allowlist.model_copy(update={"risky_actions": ("open_app",)})
    decision = Policy(risky).evaluate({"action": "open_app", "name": "notepad"})
    assert (decision.outcome, decision.step) == (Outcome.CONFIRM, 6)


def test_risky_can_also_come_from_confirm_config(allowlist: Allowlist) -> None:
    decision = Policy(allowlist, ("open_folder",)).evaluate(folder("Documents"))
    assert decision.outcome is Outcome.CONFIRM


def test_rate_limit(allowlist: Allowlist) -> None:
    clock = [0.0]
    policy = Policy(allowlist, clock=lambda: clock[0])
    for _ in range(10):
        assert policy.evaluate(folder("Documents")).outcome is Outcome.ALLOW
    decision = policy.evaluate(folder("Documents"))
    assert (decision.step, decision.message_key) == (7, "deny_rate_limit")
    assert policy.evaluate({"action": "repeat_last"}).outcome is Outcome.ALLOW
    assert policy.evaluate({"action": "stop"}).outcome is Outcome.ALLOW
    clock[0] = 60.0
    assert policy.evaluate(folder("Documents")).outcome is Outcome.ALLOW


def test_denied_requests_do_not_use_up_the_rate_limit(allowlist: Allowlist) -> None:
    policy = Policy(allowlist, clock=lambda: 0.0)
    for _ in range(20):
        assert policy.evaluate(folder("Private")).message_key == "deny_folder"
    assert policy.evaluate(folder("Documents")).outcome is Outcome.ALLOW
