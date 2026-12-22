"""Door level and fine adjustment in the agent: gain curve, chip hook, software share."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from native_build import agent_archive

ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT / "native_agent"
# Derive both test hashes from the synthetic hook and profile below.
STUB = b'#!/bin/bash\ncase "$1" in\n*) ;;\nesac\nexit 1\n'
PROFILE = b"profile\n"


def build_level_binary(binary: Path, *, sanitize: bool = False) -> Path:
    flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if sanitize else []
    subprocess.run(
        ["cc", "-std=c11", "-O2", "-g", "-Wall", "-Wextra", "-Werror",
         "-D_DEFAULT_SOURCE", "-D_POSIX_C_SOURCE=200809L", *flags,
         f'-DSTOCK_HOOK_SHA256="{hashlib.sha256(STUB).hexdigest()}"',
         f'-DIP_PROFILE_SHA256="{hashlib.sha256(PROFILE).hexdigest()}"',
         str(NATIVE / "test/audio_level_test.c"),
         str(agent_archive(sanitize=sanitize, exclude=("audio_gain", "audio_chip", "audio_level"))),
         "-pthread", "-ldl", "-o", str(binary)],
        check=True, capture_output=True, text=True, timeout=60,
    )
    return binary


def render_hook(level_binary: Path, steps: int, hum: int = 0) -> bytes:
    return subprocess.run(
        [str(level_binary), "render", str(steps), str(hum)], capture_output=True, check=True, timeout=10,
    ).stdout


@pytest.fixture(scope="module", params=[False, True], ids=["host", "asan-ubsan"])
def level_binary(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_level_binary(tmp_path_factory.mktemp("audio-level") / "audio-level", sanitize=request.param)


CASES = ["gain", "gain_bounds", "chip", "level", "timing", "refresh", "hum", "hum_start", "notch", "parse"]


@pytest.mark.parametrize("case", CASES)
def test_gain_curve_chip_hook_and_software_share(level_binary: Path, tmp_path: Path, case: str) -> None:
    result = subprocess.run(
        [str(level_binary), str(tmp_path), case], capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == "ok\n"


def _hook(level_binary: Path, steps: int, tmp_path: Path, hum: int = 0) -> Path:
    hook = tmp_path / "Audio_State.sh"
    hook.write_bytes(render_hook(level_binary, steps, hum))
    hook.chmod(0o755)
    return hook


# The states of the vendor stub that load a profile with its own gain.
PROFILE_STATES = (
    "EN_AUDIO_BEEP", "EN_AUDIO_PASSTHR", "EN_AUDIO_PASSTHR_INT", "EN_AUDIO_IP", "EN_AUDIO_RINGING",
    "EN_AUDIO_RINGING_LOC", "EN_AUDIO_PLAY_LOC", "EN_AUDIO_PLAY_LOC_SCS", "EN_AUDIO_REC_SCS",
    "EN_AUDIO_REC_MIC",
)
SHELLS = {"sh": ["sh"], "bash": ["bash"], "busybox-ash": ["busybox", "ash"]}


def _shell(shell: str) -> list[str]:
    argv = SHELLS[shell]
    if shutil.which(argv[0]) is None:
        pytest.skip(f"{shell} missing")
    return argv


@pytest.mark.parametrize("shell", sorted(SHELLS))
def test_hook_raises_only_the_app_state_and_puts_the_profile_value_back(
    level_binary: Path, tmp_path: Path, shell: str
) -> None:
    argv = _shell(shell)
    hook = _hook(level_binary, 3, tmp_path)
    log = tmp_path / "amixer.log"
    amixer = tmp_path / "amixer"
    mark = tmp_path / "raised"
    seen = tmp_path / "seen"
    # Also notes the mark as it is at each write.
    amixer.write_text(
        f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{log}"\n'
        f'cat "{mark}" >> "{seen}" 2>/dev/null || echo none >> "{seen}"\n'
    )
    amixer.chmod(0o755)
    env = {**os.environ, "C300X_AMIXER": str(amixer), "C300X_SOUT_MARK": str(mark),
           "C300X_HUM_MARK": str(tmp_path / "hum"), "C300X_ZL_TOOL": str(tmp_path / "zl")}

    def run(state: str) -> list[str]:
        log.unlink(missing_ok=True)
        result = subprocess.run([*argv, str(hook), state], env=env, capture_output=True, timeout=10)
        # The HAL gets the stub's exit status for every state.
        assert result.returncode == 1
        return log.read_text().splitlines() if log.exists() else []

    assert run("EN_AUDIO_OFF") == []
    assert run("EN_AUDIO_IP_EU") == ["-q -c 0 cset name='ZL0 Sout Gain Volume' 14"]
    assert mark.read_text() == "14\n"
    # The mark was there, whole, before the gain went up, and nothing is left over.
    assert seen.read_text() == "14\n"
    assert sorted(path.name for path in tmp_path.iterdir() if path.name.startswith("raised")) == ["raised"]
    # No profile of its own: the value of IP_PE.cr comes back.
    assert run("EN_AUDIO_IP_IU") == ["-q -c 0 cset name='ZL0 Sout Gain Volume' 11"]
    assert not mark.exists()
    assert run("EN_AUDIO_IP_IU") == []
    run("EN_AUDIO_IP_EU")
    assert run("EN_AUDIO_OFF") == ["-q -c 0 cset name='ZL0 Sout Gain Volume' 11"]
    # A state with its own profile has its own value already: only the mark goes.
    run("EN_AUDIO_IP_EU")
    assert run("EN_AUDIO_RINGING") == []
    assert not mark.exists()
    assert run("EN_AUDIO_IP") == []
    # Every state the vendor stub lists with a profile of its own.
    for state in PROFILE_STATES:
        run("EN_AUDIO_IP_EU")
        assert run(state) == [], state
        assert not mark.exists()
    # Anything else, an empty argument included, never leaves the gain raised.
    for state in ("EN_AUDIO_FAKE", "EN_AUDIO_STBY", "", "garbage"):
        run("EN_AUDIO_IP_EU")
        assert run(state) == ["-q -c 0 cset name='ZL0 Sout Gain Volume' 11"], state
        assert not mark.exists()
        assert run(state) == [], state
    # A failed write leaves no mark: nothing counts as raised.
    amixer.write_text("#!/bin/sh\nexit 1\n")
    run("EN_AUDIO_IP_EU")
    assert not mark.exists()
    assert not (tmp_path / "raised.new").exists()
    # Without a mark the agent could not know: no raise then.
    amixer.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{log}"\n')
    env["C300X_SOUT_MARK"] = str(tmp_path / "missing" / "raised")
    assert run("EN_AUDIO_IP_EU") == []


FILTER_WORDS = ("05ED", "0560", "0561", "0562", "0563")


def _chip_tool(tmp_path: Path, words: dict[str, str]) -> tuple[Path, Path]:
    """The chip tool as a script: data memory one file a word, every call
    logged with its library path, RD printed as the tool prints it."""
    chip = tmp_path / "chip"
    chip.mkdir()
    for address, value in words.items():
        (chip / address).write_text(value + "\n")
    log = tmp_path / "zl.log"
    tool = tmp_path / "zl"
    tool.write_text(
        "#!/bin/sh\n"
        f'echo "$LD_LIBRARY_PATH $*" >> "{log}"\n'
        '[ "$1" != -v ] || shift\n'
        'case "$1" in\n'
        f'RD) [ -e "{chip}/$2" ] || exit 1\n'
        f"printf 'RD ADDR = %s\\n<Zarlink-Microsemi>\\tDATA    = %X\\n' \"$2\" \"$((0x$(cat \"{chip}/$2\")))\";;\n"
        f'WR) echo "$3" > "{chip}/$2";;\n'
        "*) exit 2;;\n"
        "esac\n"
    )
    tool.chmod(0o755)
    return chip, log


@pytest.mark.parametrize("shell", sorted(SHELLS))
def test_hook_sets_the_hum_filter_in_the_app_state_and_puts_the_words_back(
    level_binary: Path, tmp_path: Path, shell: str
) -> None:
    argv = _shell(shell)
    original = {"05ED": "0040", "0560": "1A2B", "0561": "0003", "0562": "FFFF", "0563": "0100"}
    chip, log = _chip_tool(tmp_path, original)
    amixer = tmp_path / "amixer"
    amixer.write_text("#!/bin/sh\n")
    amixer.chmod(0o755)
    hum = tmp_path / "hum"
    env = {**os.environ, "C300X_AMIXER": str(amixer), "C300X_SOUT_MARK": str(tmp_path / "raised"),
           "C300X_HUM_MARK": str(hum), "C300X_ZL_TOOL": str(tmp_path / "zl")}

    def run(hook: Path, state: str) -> list[str]:
        log.unlink(missing_ok=True)
        result = subprocess.run([*argv, str(hook), state], env=env, capture_output=True, timeout=10)
        assert result.returncode == 1
        assert result.stdout == b""
        return log.read_text().splitlines() if log.exists() else []

    def words() -> dict[str, str]:
        return {address: (chip / address).read_text().strip().upper().zfill(4) for address in FILTER_WORDS}

    saved = "".join(f"{address} {original[address]}\n" for address in FILTER_WORDS)
    lib = "/home/bticino/lib"

    # Strong: the five words saved whole, then the high-pass bit and the
    # lowest bands off. Reads and writes of these words only.
    hook = _hook(level_binary, 0, tmp_path, hum=2)
    assert run(hook, "EN_AUDIO_IP_EU") == [
        *(f"{lib} -v RD {address}" for address in FILTER_WORDS),
        f"{lib} WR 05ED 0050", f"{lib} WR 0560 0000", f"{lib} WR 0561 0000",
        f"{lib} WR 0562 0000", f"{lib} WR 0563 0000",
    ]
    assert hum.read_text() == saved
    assert words() == {"05ED": "0050", "0560": "0000", "0561": "0000", "0562": "0000", "0563": "0000"}
    assert not (tmp_path / "raised").exists()
    assert sorted(path.name for path in tmp_path.iterdir() if path.name.startswith("hum")) == ["hum"]
    # The state again: the saved words go back first, so the mark keeps the
    # values from before the filter.
    run(hook, "EN_AUDIO_IP_EU")
    assert hum.read_text() == saved
    assert words()["05ED"] == "0050"
    # A state without a profile of its own puts the saved words back and
    # drops the mark.
    for state in ("EN_AUDIO_OFF", "EN_AUDIO_IP_IU", "EN_AUDIO_FAKE", ""):
        run(hook, "EN_AUDIO_IP_EU")
        assert run(hook, state) == [f"{lib} WR {address} {original[address]}" for address in FILTER_WORDS], state
        assert not hum.exists()
        assert words() == original
        assert run(hook, state) == [], state
    # A state that loads its own profile has its own words already: writing
    # the saved ones would overwrite them. Only the mark goes.
    for state in PROFILE_STATES:
        run(hook, "EN_AUDIO_IP_EU")
        assert run(hook, state) == [], state
        assert not hum.exists() and not (tmp_path / "hum.new").exists()
        assert run(hook, "EN_AUDIO_OFF") == [], state
        for address in FILTER_WORDS:
            (chip / address).write_text(original[address] + "\n")

    # Mild: the high-pass bit only, the bit kept when it is set already.
    hook = _hook(level_binary, 2, tmp_path, hum=1)
    assert run(hook, "EN_AUDIO_IP_EU") == [f"{lib} -v RD 05ED", f"{lib} WR 05ED 0050"]
    assert hum.read_text() == "05ED 0040\n"
    assert (tmp_path / "raised").read_text() == "13\n"
    assert run(hook, "EN_AUDIO_OFF") == [f"{lib} WR 05ED 0040"]
    (chip / "05ED").write_text("1D\n")
    assert run(hook, "EN_AUDIO_IP_EU") == [f"{lib} -v RD 05ED", f"{lib} WR 05ED 001D"]
    run(hook, "EN_AUDIO_OFF")
    (chip / "05ED").write_text("40\n")

    # Off: nothing written; a mark a filter left is undone in the app state too.
    hook = _hook(level_binary, 1, tmp_path, hum=2)
    run(hook, "EN_AUDIO_IP_EU")
    hook = _hook(level_binary, 1, tmp_path, hum=0)
    assert run(hook, "EN_AUDIO_IP_EU") == [f"{lib} WR {address} {original[address]}" for address in FILTER_WORDS]
    assert not hum.exists() and words() == original
    assert run(hook, "EN_AUDIO_IP_EU") == []

    # A mark with anything else than the five words and four hex digits:
    # only what fits is written.
    hum.write_text("05ED 0040\n0000 FFFF\n05EE 0001\n0560 12345\n0561 zz\n0562 0007\n")
    assert run(hook, "EN_AUDIO_OFF") == [f"{lib} WR 05ED 0040", f"{lib} WR 0562 0007"]
    assert not hum.exists()
    (chip / "0562").write_text(original["0562"] + "\n")

    # A word that cannot be read: no mark, nothing written, the level still
    # raised and the hook ends as always.
    hook = _hook(level_binary, 1, tmp_path, hum=2)
    (chip / "0562").unlink()
    assert run(hook, "EN_AUDIO_IP_EU") == [f"{lib} -v RD {address}" for address in FILTER_WORDS[:4]]
    assert not hum.exists() and not (tmp_path / "hum.new").exists()
    assert (tmp_path / "raised").read_text() == "12\n"
    (chip / "0562").write_text(original["0562"] + "\n")
    # Output the tool never gives (no data line, two of them, too long).
    for output in ("", "DATA    = 40\\nDATA    = 41", "DATA    = 12345", "DATA    = 4G"):
        tool = tmp_path / "zl"
        tool.write_text(f'#!/bin/sh\necho "$*" >> "{log}"\nprintf "{output}\\n"\n')
        assert run(hook, "EN_AUDIO_IP_EU") == ["-v RD 05ED"], output
        assert not hum.exists() and not (tmp_path / "hum.new").exists()
    # No tool at all.
    (tmp_path / "zl").unlink()
    assert run(hook, "EN_AUDIO_IP_EU") == []
    assert not hum.exists() and not (tmp_path / "hum.new").exists()
    assert run(hook, "EN_AUDIO_OFF") == []


@pytest.mark.parametrize("shell", sorted(SHELLS))
def test_hook_starts_only_the_programs_a_state_needs(level_binary: Path, tmp_path: Path, shell: str) -> None:
    """It runs at every audio state change: the chip tool once per word, the
    rest with the shell's own means."""
    argv = _shell(shell)
    _chip_tool(tmp_path, {"05ED": "0040", "0560": "1A2B", "0561": "0003", "0562": "FFFF", "0563": "0100"})
    started = tmp_path / "started"
    tools = tmp_path / "tools"
    tools.mkdir()
    for name in ("mv", "rm", "sed", "tr", "printf", "expr", "head", "tail", "cut"):
        real = shutil.which(name)
        if real is not None:
            (tools / name).write_text(f'#!/bin/sh\necho {name} >> "{started}"\nexec "{real}" "$@"\n')
            (tools / name).chmod(0o755)
    amixer = tmp_path / "amixer"
    amixer.write_text(f'#!/bin/sh\necho amixer >> "{started}"\n')
    amixer.chmod(0o755)
    zl = tmp_path / "zl"
    zl.write_text(f'#!/bin/sh\necho zl >> "{started}"\n' + zl.read_text().split("\n", 1)[1])
    env = {**os.environ, "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}", "C300X_AMIXER": str(amixer),
           "C300X_SOUT_MARK": str(tmp_path / "raised"), "C300X_HUM_MARK": str(tmp_path / "hum"),
           "C300X_ZL_TOOL": str(zl)}
    hook = _hook(level_binary, 3, tmp_path, hum=2)

    def run(state: str) -> dict[str, int]:
        started.unlink(missing_ok=True)
        result = subprocess.run([*argv, str(hook), state], env=env, capture_output=True, timeout=10)
        assert result.returncode == 1
        names = started.read_text().split() if started.exists() else []
        return {name: names.count(name) for name in sorted(set(names))}

    def only(counts: dict[str, int]) -> dict[str, int]:
        # This host's busybox runs its own mv and rm without PATH; the station's does not.
        return {name: count for name, count in counts.items()
                if shell != "busybox-ash" or name not in ("mv", "rm")}

    # Mark, gain, five words read, their mark, five words written.
    assert run("EN_AUDIO_IP_EU") == only({"amixer": 1, "mv": 2, "zl": 10})
    # Back: gain, five words, both marks.
    assert run("EN_AUDIO_OFF") == only({"amixer": 1, "rm": 2, "zl": 5})
    for state in ("EN_AUDIO_OFF", "EN_AUDIO_RINGING", "EN_AUDIO_IP", ""):
        assert run(state) == {}, state
    run("EN_AUDIO_IP_EU")
    assert run("EN_AUDIO_RINGING") == only({"rm": 1})
