"""Full-build apply admission using read-only originals and isolated temp copies."""

import hashlib
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from native_build import agent_archive

ROOT = Path(__file__).resolve().parents[1]
FIRMWARE_ROOT = Path(os.environ.get("C300X_FIRMWARE_WORK", ROOT.parent / "c300x-fwpatch/work"))
FIRMWARES = ("c100x-1.5.8", "1.7.19", "2.0.2", "3.0.6")
# The whole files this agent's patch makes. Agents before 3.0.0 removed
# themselves on these firmwares without restoring the file and deleted the
# backup (issue #134).
OWN_PATCHED_SHA256 = {
    "1.7.19": "8f6e45d4c5f94bab74fa1dc8bd9ce06ca76a3a499dc664a9c6dbd934943e1c13",
    "2.0.2": "93d7071fe2e4759bd03039ce282a918cc20be0f0ea33f88dc9e0a8d6a71eec0a",
}


@pytest.fixture(scope="module")
def apply_identity_binary(tmp_path_factory):
    binary = tmp_path_factory.mktemp("routing-apply-identity") / "probe"
    result = subprocess.run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-D_DEFAULT_SOURCE", "-D_POSIX_C_SOURCE=200809L",
        str(ROOT / "native_agent/test/device_routing_apply_identity_test.c"),
        str(agent_archive()), "-pthread", "-ldl", "-o", str(binary),
    ], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    return binary


def run(binary, target, backup, action, **env):
    return subprocess.run([str(binary), str(target.parent), str(backup.parent), action],
                          env={**os.environ, "C300X_DEVICE_PATCH_NO_REMOUNT": "1", **env},
                          capture_output=True, text=True, timeout=10)


@pytest.fixture(scope="module")
def routing_name(apply_identity_binary):
    return subprocess.check_output([apply_identity_binary, "name"], text=True, timeout=5).strip()


def stock_copy(tmp_path, routing_name, firmware="1.7.19"):
    original = FIRMWARE_ROOT / f"rootfs-{firmware}/home/bticino/bin" / routing_name
    if not original.is_file():
        pytest.skip(f"Extracted firmware unavailable: {original}")
    target = tmp_path / "bin" / routing_name
    backup = tmp_path / "backup" / routing_name
    target.parent.mkdir()
    backup.parent.mkdir()
    shutil.copy2(original, target)
    return target, backup


def test_running_program_tracks_replacement_and_exit(apply_identity_binary, tmp_path, routing_name):
    target = tmp_path / routing_name
    backup = tmp_path / "backup" / routing_name
    shutil.copy2(apply_identity_binary, target)
    with subprocess.Popen([target], stdin=subprocess.PIPE) as process:
        try:
            assert "running=1" in run(apply_identity_binary, target, backup, "status").stdout
            replacement = tmp_path / "replacement"
            shutil.copy2(target, replacement)
            os.replace(replacement, target)
            assert "running=-1" in run(apply_identity_binary, target, backup, "status").stdout
        finally:
            process.terminate()
    assert "running=0" in run(apply_identity_binary, target, backup, "status").stdout


def test_failed_sync_leaves_the_stock_binary(apply_identity_binary, tmp_path, routing_name):
    """A patched copy that fsync could not write out must not replace the vendor binary."""
    target, backup = stock_copy(tmp_path, routing_name)
    stock = target.read_bytes()
    result = run(apply_identity_binary, target, backup, "apply", C300X_TEST_FSYNC_FAIL="1")
    assert result.returncode != 0, result.stdout
    assert "error=routing_target_replace_failed" in result.stdout
    assert target.read_bytes() == stock
    assert not list(target.parent.glob("*.tmp"))
    assert run(apply_identity_binary, target, backup, "apply").returncode == 0


@pytest.mark.parametrize("firmware", FIRMWARES)
@pytest.mark.parametrize("case", [
    "roundtrip", "stock_trailer", "stock_outside", "patched_trailer",
    "patched_outside", "missing_backup", "corrupt_backup", "stock_symlink",
    "stale_backup", "foreign_backup",
])
def test_apply_whole_identity(apply_identity_binary, tmp_path, routing_name, firmware, case):
    target, backup = stock_copy(tmp_path, routing_name, firmware)
    stock = target.read_bytes()
    binary = apply_identity_binary
    if case in {"stale_backup", "foreign_backup"}:
        if case == "foreign_backup":
            other = FIRMWARES[(FIRMWARES.index(firmware) + 1) % len(FIRMWARES)]
            shutil.copy2(FIRMWARE_ROOT / f"rootfs-{other}/home/bticino/bin" / routing_name, backup)
        else:
            backup.write_bytes(b"stale recovery material")
        result = run(binary, target, backup, "apply")
        assert result.returncode == 0, result.stdout + result.stderr
        assert backup.read_bytes() == stock
        assert run(binary, target, backup, "restore").returncode == 0
        assert target.read_bytes() == stock
        return
    if case.startswith("patched") or case in {"roundtrip", "missing_backup", "corrupt_backup"}:
        result = run(binary, target, backup, "apply")
        assert result.returncode == 0, result.stdout + result.stderr
        assert backup.read_bytes() == stock
    else:
        backup.write_bytes(stock)
    if case.endswith("trailer"):
        target.write_bytes(target.read_bytes() + b"foreign-build-trailer")
    elif case.endswith("outside"):
        data = bytearray(target.read_bytes())
        data[0] ^= 1
        target.write_bytes(data)
    elif case == "missing_backup":
        backup.unlink()
    elif case == "corrupt_backup":
        backup.write_bytes(b"invalid recovery material")
    elif case == "stock_symlink":
        referent = tmp_path / "referent"
        target.rename(referent)
        target.symlink_to(referent)
    before = target.read_bytes()
    saved = backup.read_bytes() if backup.exists() else None
    result = run(binary, target, backup, "apply")
    assert target.read_bytes() == before
    assert (backup.read_bytes() if backup.exists() else None) == saved
    if case == "roundtrip":
        assert result.returncode == 0, result.stdout
        assert run(binary, target, backup, "restore").returncode == 0
        assert target.read_bytes() == stock
    elif case in {"missing_backup", "corrupt_backup"} and firmware in OWN_PATCHED_SHA256:
        # The agent's own patched file stands by its whole hash.
        assert result.returncode == 0, result.stdout
        assert "state=patched patched=1" in result.stdout
        restored = run(binary, target, backup, "restore")
        assert restored.returncode != 0
        assert ("routing_backup_missing" if case == "missing_backup" else "routing_backup_invalid") in restored.stdout
        assert target.read_bytes() == before
    else:
        assert result.returncode != 0, result.stdout
        assert "unsupported_routing_target_hash" in result.stdout
        if case != "stock_symlink":
            assert "state=unsupported" in run(binary, target, backup, "status").stdout
    assert not list(target.parent.glob("*.tmp"))


@pytest.mark.parametrize("firmware", FIRMWARES)
def test_own_patched_file_without_backup(apply_identity_binary, tmp_path, routing_name, firmware):
    """A station whose agent was removed by a version before 3.0.0 keeps the
    patched file without its backup. On 1.7.19 and 2.0.2 that exact file
    reads as patched and apply writes nothing; on other firmware, and with
    one byte changed, it stays unsupported."""
    target, backup = stock_copy(tmp_path, routing_name, firmware)
    assert run(apply_identity_binary, target, backup, "apply").returncode == 0
    backup.unlink()
    patched = target.read_bytes()
    own = OWN_PATCHED_SHA256.get(firmware)
    assert (hashlib.sha256(patched).hexdigest() == own) == (own is not None)
    for action in ("status", "apply"):
        result = run(apply_identity_binary, target, backup, action)
        if own is not None:
            assert result.returncode == 0, result.stdout
            assert "state=patched patched=1 error= " in result.stdout
        else:
            assert "state=unsupported" in result.stdout
        assert target.read_bytes() == patched and not backup.exists()
    result = run(apply_identity_binary, target, backup, "restore")
    assert result.returncode != 0 and "error=routing_backup_missing" in result.stdout
    data = bytearray(patched)
    data[-1] ^= 1
    target.write_bytes(data)
    result = run(apply_identity_binary, target, backup, "apply")
    assert result.returncode != 0 and "unsupported_routing_target_hash" in result.stdout
    assert target.read_bytes() == data and not backup.exists()


def test_apply_on_a_busy_root_is_done(apply_identity_binary, tmp_path, routing_name):
    """remount,ro fails while the daemon still runs the replaced binary.

    The patch is on disk; the apply must succeed (so the HA user setup goes
    on) and report root_writable instead of remount_ro_failed.
    """
    target, backup = stock_copy(tmp_path, routing_name)
    stock = target.read_bytes()
    result = run(apply_identity_binary, target, backup, "apply", C300X_DEVICE_PATCH_NO_REMOUNT="ro_busy")
    assert result.returncode == 0, result.stdout
    assert "state=patched" in result.stdout and "root_writable=1" in result.stdout
    assert target.read_bytes() != stock and backup.read_bytes() == stock
    result = run(apply_identity_binary, target, backup, "apply")
    assert result.returncode == 0 and "root_writable=0" in result.stdout
