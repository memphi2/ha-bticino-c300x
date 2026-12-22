"""The overlay keeps a patch as its changes to the station's original."""

from __future__ import annotations

import random
import subprocess
from pathlib import Path

import pytest

NATIVE = Path(__file__).resolve().parents[1] / "native_agent"


@pytest.fixture(scope="module")
def delta(tmp_path_factory: pytest.TempPathFactory) -> Path:
    binary = tmp_path_factory.mktemp("delta") / "overlay-delta-test"
    subprocess.run(
        ["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-pedantic", "-D_DEFAULT_SOURCE",
         "-I", str(NATIVE / "src"), str(NATIVE / "test/overlay_delta_test.c"), str(NATIVE / "src/overlay_delta.c"),
         "-o", str(binary)],
        check=True, capture_output=True, text=True,
    )
    return binary


def edit_size(delta: Path, folder: Path, original: bytes, patched: bytes, edit: Path | None = None) -> str:
    (folder / "original").write_bytes(original)
    (folder / "patched").write_bytes(patched)
    result = subprocess.run([str(delta), str(folder / "original"), str(folder / "patched"),
                             *([str(edit)] if edit else [])],
                            capture_output=True, text=True, timeout=60, check=False)
    assert result.returncode == 0, result.stdout
    return result.stdout.strip()


def steps(edit: bytes) -> list[tuple[str, int, bytes]]:
    found, at = [], 0
    while at < len(edit):
        kind, count = chr(edit[at]), int.from_bytes(edit[at + 1:at + 5], "big")
        data = edit[at + 5:at + 5 + count] if kind == "I" else b""
        found.append((kind, count, data))
        at += 5 + len(data)
    return found


def page(lines: int, seed: int) -> list[bytes]:
    chance = random.Random(seed)
    return [f"    property int value{index}: {chance.randrange(10**6)}\n".encode() for index in range(lines)]


def test_a_few_bytes_changed_in_a_large_binary_are_a_few_bytes(delta: Path, tmp_path: Path) -> None:
    original = random.Random(1).randbytes(4 << 20)
    patched = bytearray(original)
    for at in (17, 1 << 20, 3 << 20):
        patched[at:at + 4] = b"\0\1\2\3"
    assert int(edit_size(delta, tmp_path, original, bytes(patched))) < 100


def test_a_binary_edit_carries_none_of_the_originals_bytes(delta: Path, tmp_path: Path) -> None:
    original = random.Random(3).randbytes(1 << 16)
    patched = bytearray(original)
    # Changes a few equal bytes apart, as in a changed instruction or address.
    for at in (100, 103, 106, 4000, 4001, 4009, 60000):
        patched[at] ^= 0xFF
    edit_size(delta, tmp_path, original, bytes(patched), tmp_path / "edit")
    position = 0
    for kind, count, data in steps((tmp_path / "edit").read_bytes()):
        if kind == "I":
            assert all(data[i] != original[position - count + i] for i in range(count)), position
        else:
            position += count
    assert position == len(original)


@pytest.mark.parametrize("seed", range(40))
def test_lines_added_removed_and_changed_come_back_exactly(delta: Path, tmp_path: Path, seed: int) -> None:
    chance = random.Random(seed)
    original = page(chance.randrange(0, 600), seed)
    patched = list(original)
    for _ in range(chance.randrange(1, 30)):
        at = chance.randrange(len(patched) + 1)
        action = chance.choice(("add", "remove", "change"))
        if action == "add" or not patched or at == len(patched):
            patched[at:at] = [f"    // ours {chance.random()}\n".encode()] * chance.randrange(1, 4)
        elif action == "remove":
            del patched[at:at + chance.randrange(1, 4)]
        else:
            patched[at] = b"    changed\n"
    if chance.random() < 0.3 and patched:
        patched[-1] = patched[-1].rstrip(b"\n")
    size = edit_size(delta, tmp_path, b"".join(original), b"".join(patched))
    assert size != "none"
    if len(original) > 200:
        assert int(size) < len(b"".join(patched))


def test_a_page_rewritten_from_scratch_is_still_kept_as_its_changes(delta: Path, tmp_path: Path) -> None:
    """Never the patched file itself: it would carry the original's text."""
    patched = b"".join(page(300, 2)) + b"x\n"
    assert int(edit_size(delta, tmp_path, b"".join(page(300, 1)), patched)) > len(patched)


def test_changes_too_many_to_find_are_no_edit(delta: Path, tmp_path: Path) -> None:
    assert edit_size(delta, tmp_path, b"".join(page(1500, 1)), b"".join(page(1500, 2))) == "none"
