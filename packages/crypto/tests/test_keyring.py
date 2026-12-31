from __future__ import annotations

import base64
import subprocess
import sys
from pathlib import Path

import pytest

from juris_crypto import (
    KeyConfigurationError,
    KeyRing,
    UnknownKeyError,
    load_keyring,
    new_key_line,
    parse_keyring,
    require_distinct,
)

LINE_1 = new_key_line("k1")
LINE_2 = new_key_line("k2")


def _secret(line: str) -> str:
    return line.split()[1]


def test_the_first_line_is_active_and_the_others_still_read() -> None:
    ring = parse_keyring(f"# rotated in June\n{LINE_2}\n\n{LINE_1}\n", purpose="content")

    assert ring.active_id == "k2"
    assert ring.ids == ("k2", "k1")
    assert ring.active == ring.get("k2") == base64.b64decode(_secret(LINE_2))
    assert "k1" in ring and "k3" not in ring


def test_a_variable_can_hold_several_keys_on_one_line() -> None:
    assert parse_keyring(f"{LINE_2};{LINE_1}", purpose="content").ids == ("k2", "k1")


def test_an_unknown_key_is_named_with_its_purpose() -> None:
    ring = parse_keyring(LINE_1, purpose="content")

    with pytest.raises(UnknownKeyError, match="content key 'k9' is not loaded"):
        ring.get("k9")


@pytest.mark.parametrize(
    "text",
    [
        "",
        "# only a comment",
        "k1",
        f"k1 {_secret(LINE_1)} extra",
        "k1 not-base64!",
        "k1 " + base64.b64encode(b"short").decode(),
        "k1 " + base64.b64encode(bytes(32)).decode(),
        "k1 " + base64.b64encode(b"change-me change-me change-me ch").decode(),
        f"K_1 {_secret(LINE_1)}",
        f"{LINE_1}\nk1 {_secret(LINE_2)}",
        f"{LINE_1}\nk2 {_secret(LINE_1)}",
    ],
)
def test_a_bad_key_is_refused_without_showing_it(text: str) -> None:
    with pytest.raises(KeyConfigurationError) as caught:
        parse_keyring(text, purpose="content")

    shown = str(caught.value) + repr(caught.value.__cause__)
    assert _secret(LINE_1) not in shown
    assert "not-base64" not in shown


def test_repr_never_shows_a_key() -> None:
    ring = parse_keyring(LINE_1, purpose="content")

    assert repr(ring) == "KeyRing(purpose='content', active_id='k1', ids=('k1',))"


def test_loading_from_a_file_or_a_value_but_not_both(tmp_path: Path) -> None:
    file = tmp_path / "keys"
    file.write_text(LINE_1)

    from_file = load_keyring(purpose="content", file=file, value=None)
    from_value = load_keyring(purpose="content", file=None, value=LINE_1)

    assert from_file is not None and from_value is not None
    assert from_file.active == from_value.active
    assert load_keyring(purpose="content", file=None, value=None) is None
    with pytest.raises(KeyConfigurationError, match="given twice"):
        load_keyring(purpose="content", file=file, value=LINE_1)


def test_a_named_file_that_cannot_be_read_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(KeyConfigurationError, match="can't be read"):
        load_keyring(purpose="content", file=tmp_path / "missing", value=None)


def test_each_purpose_needs_its_own_key() -> None:
    content = parse_keyring(LINE_1, purpose="content")
    index = parse_keyring(LINE_2, purpose="index")
    # An old key of another purpose counts too.
    chain = parse_keyring(f"{new_key_line('k3')}\nold {_secret(LINE_1)}", purpose="chain")

    require_distinct(content, index)
    with pytest.raises(KeyConfigurationError, match="chain and content keys are the same"):
        require_distinct(content, index, chain)


def test_a_ring_needs_a_key() -> None:
    with pytest.raises(KeyConfigurationError, match="No content key"):
        KeyRing(purpose="content", keys=[])


def test_the_command_prints_a_usable_line() -> None:
    command = [sys.executable, "-m", "juris_crypto"]
    lines = {
        subprocess.run([*command, "k1"], capture_output=True, text=True, check=True).stdout
        for _ in range(2)
    }

    assert len(lines) == 2
    for line in lines:
        assert parse_keyring(line, purpose="content").ids == ("k1",)
    assert subprocess.run([*command, "Not Valid"], capture_output=True).returncode == 2
    assert subprocess.run(command, capture_output=True).returncode == 2
