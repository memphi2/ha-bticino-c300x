"""Execute the actual device transaction on copies of the original firmware only."""

import fcntl
import hashlib
import json
import os
import shutil
import subprocess

import pytest
from test_c100x_qml_adapter import ROOT, builder
from test_native_routing_firmware_restore import FIRMWARE_ROOT, original

SCRIPT = ROOT / "native_agent/scripts/c100x_display.sh"
BOOT_ID = "0f6c1a52-3b7e-4d2a-9c11-5e8f2a7b4c90"


@pytest.fixture
def tree(tmp_path):
    original("c100x-1.5.8")
    firmware = FIRMWARE_ROOT / "rootfs-c100x-1.5.8/home/bticino"
    gui = tmp_path / "gui"
    gui.mkdir()
    stock = {}
    for name in ("main.qml", "MainPage.qml", "EventManager.qml"):
        shutil.copy2(firmware / "bin/gui/skins/default" / name, gui / name)
        (gui / name).chmod(0o640)
        stock[name] = (gui / name).read_bytes()
    for source, name in (("bin/gui/BtClass100", "binary"), ("bin/BtClass100_qws", "wrapper")):
        shutil.copy2(firmware / source, tmp_path / name)
    source = tmp_path / "source"
    builder.build(source)
    tools = tmp_path / "tools"
    tools.mkdir()
    # Record persistence barriers without flushing the developer's entire host.
    sync = tools / "sync"
    sync.write_text('#!/bin/sh\nprintf "sync\\n" >> "$SYNC_LOG"\n')
    sync.chmod(0o700)
    # Activation records the boot it ran in; tests flip this file to "reboot".
    (tmp_path / "boot_id").write_text(BOOT_ID + "\n")
    env = {**os.environ, "PATH": str(tools) + os.pathsep + os.environ["PATH"],
           "SYNC_LOG": str(tmp_path / "sync.log"), "C100X_GUI_DIR": str(gui), "C100X_SOURCE_DIR": str(source),
           "C100X_BACKUP_DIR": str(tmp_path / "backup"), "C100X_GUI_BIN": str(tmp_path / "binary"),
           "C100X_GUI_WRAPPER": str(tmp_path / "wrapper"), "C100X_NO_REMOUNT": "1",
           "C100X_BOOT_ID_FILE": str(tmp_path / "boot_id"),
           "C100X_IDENTITY_SCRIPT": str(ROOT / "native_agent/scripts/c100x_display_identity.sh"),
           "C100X_TRIAL_SCRIPT": str(ROOT / "native_agent/scripts/c100x_display_trial.sh"),
           "C100X_PROBE_SCRIPT": str(ROOT / "native_agent/scripts/c100x_display_probe.sh"),
           "C100X_HOOKS_AWK": str(ROOT / "native_agent/scripts/c100x_hooks.awk"), "TMPDIR": str(tmp_path)}
    return tmp_path, gui, stock, env


def run(tree, action, success=True):
    result = subprocess.run(["sh", str(SCRIPT), action], env=tree[3], capture_output=True, text=True, timeout=20)
    assert (result.returncode == 0) == success, result.stdout + result.stderr
    return result


def assert_original(tree):
    _, gui, stock, _ = tree
    for name, content in stock.items():
        assert (gui / name).read_bytes() == content
        assert (gui / name).stat().st_mode & 0o777 == 0o640


def installed(tree):
    return next(tree[1].glob(".c100x-*"))


def advance_source(tree):
    source = tree[0] / "source"
    page = source / "C100XBridge.qml"
    page.write_text(page.read_text() + "\n// Next adapter generation\n")
    rehash_source(source)


def rehash_source(source):
    (source / "SHA256SUMS").write_text("".join(
        f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.relative_to(source).as_posix()}\n"
        for path in sorted(source.rglob("*")) if path.is_file() and path.name != "SHA256SUMS"
    ))


@pytest.mark.parametrize("action", ["apply", "restore"])
@pytest.mark.parametrize("recipe", ["original", "chrome", "presence", "alerts", "fullscreen"])
def test_original_hook_recipe_can_be_upgraded_or_restored_after_chrome_fix(tree, action, recipe):
    source = tree[0] / "source"
    hook = source / "hooks/main.inc"
    current = hook.read_bytes()
    previous = (ROOT / "tests/fixtures/c100x_main_hook_alerts.inc").read_bytes()
    if recipe == "original":
        legacy = (ROOT / "tests/fixtures/c100x_main_hook_v1.inc").read_bytes()
        expected = "e69c0dc115759e4b1593fd324e8619ff516d66f5aa3fcc6e459417cc9bbdcd5b"
    elif recipe == "fullscreen":
        legacy = (ROOT / "tests/fixtures/c100x_main_hook_fullscreen.inc").read_bytes()
        expected = "7c26f5c928906ef34c11dd357a7ea76c81de414b7f6ac0b7c2d8f509a65bc136"
    elif recipe == "alerts":
        legacy = previous
        expected = "7e4fbabb252eb1a404af4a5d48ed7bbc896bf7d6b2986962b8e994d91cb11a67"
    else:
        legacy = previous.replace(b'            item.normalState = ScreenState.Normal\n'
                                 b'            item.offState = ScreenState.ScreenOff\n'
                                 b'            item.focusWindow = window\n', b"")
        start = legacy.index(b"    Loader {\n        id: c100xAlerts\n")
        end = legacy.index(b"    Component {\n", start)
        legacy = legacy[:start] + legacy[end:]
        if recipe == "chrome":
            legacy = legacy.replace(b'            item.generation = "@RELEASE@".substring(7)\n', b"")
            expected = "3c2b1bfcae4cea8fa4a901f3cc9133d64250931ae346423137cbda72851529ad"
        else:
            expected = "ec6b59e4f2f3224daca7151ce09719a0675c02f5df4a135631363ca2c8738851"
    assert hashlib.sha256(legacy).hexdigest() == expected
    hook.write_bytes(legacy)
    rehash_source(source)
    run(tree, "apply")
    assert (b"item.displayReady" in (tree[1] / "main.qml").read_bytes()) == (recipe == "fullscreen")
    assert b"c100xSyncSettings" not in (tree[1] / "main.qml").read_bytes()
    hook.write_bytes(current)
    rehash_source(source)
    run(tree, action)
    if action == "apply":
        assert b"c100xFullScreen" in (tree[1] / "main.qml").read_bytes()
        assert b"item.generation" in (tree[1] / "main.qml").read_bytes()
        assert b"c100xSyncSettings" in (tree[1] / "main.qml").read_bytes()
        run(tree, "restore")
    assert_original(tree)


def test_ringer_volume_hook_upgrades_from_mute_only_and_restores_stock(tree):
    source = tree[0] / "source"
    hook = source / "hooks/main.inc"
    current = hook.read_bytes()
    assignment = b"            item.ringVolumeType = AudioState.RingtoneVolume\n"
    assert current.count(assignment) == 1
    previous = current.replace(assignment, b"")
    assert hashlib.sha256(previous).hexdigest() == "bc271c727a667c3672f5eabdf3d742575a0bd87c9fbaddf1aa60bee5162c794d"
    hook.write_bytes(previous)
    rehash_source(source)
    run(tree, "apply")
    assert assignment not in (tree[1] / "main.qml").read_bytes()
    hook.write_bytes(current)
    rehash_source(source)
    run(tree, "apply")
    assert assignment in (tree[1] / "main.qml").read_bytes()
    run(tree, "restore")
    assert_original(tree)


@pytest.mark.parametrize("action", ["apply", "restore"])
def test_sub_menu_hook_recipe_can_be_upgraded_or_restored(tree, action):
    source = tree[0] / "source"
    current = {name: (source / "hooks" / name).read_bytes() for name in ("main.inc", "menu.inc")}
    legacy = {"main.inc": (ROOT / "tests/fixtures/c100x_main_hook_fullscreen.inc").read_bytes(),
              "menu.inc": (ROOT / "tests/fixtures/c100x_menu_hook_v1.inc").read_bytes()}
    assert hashlib.sha256(legacy["menu.inc"]).hexdigest() == (
        "eb832ca9fa5f70d8904033a06303e9be5139a70c07822aad0b088635a437e8be")
    for name, content in legacy.items():
        (source / "hooks" / name).write_bytes(content)
    rehash_source(source)
    run(tree, "apply")
    assert b"c100xMenuItem" in (tree[1] / "MainPage.qml").read_bytes()
    for name, content in current.items():
        (source / "hooks" / name).write_bytes(content)
    rehash_source(source)
    run(tree, action)
    if action == "apply":
        menu = (tree[1] / "MainPage.qml").read_bytes()
        assert b"c100xMenuItem" not in menu and b"ListModel { id: c100xMenu }" in menu
        run(tree, "restore")
    assert_original(tree)


@pytest.mark.parametrize("action", ["apply", "restore"])
def test_upgrade_killed_between_the_two_stock_files_can_be_repeated_or_restored(tree, action):
    source = tree[0] / "source"
    current = (source / "hooks/menu.inc").read_bytes()
    (source / "hooks/menu.inc").write_bytes((ROOT / "tests/fixtures/c100x_menu_hook_v1.inc").read_bytes())
    rehash_source(source)
    run(tree, "apply")
    old_main = (tree[1] / "main.qml").read_bytes()
    (source / "hooks/menu.inc").write_bytes(current)
    rehash_source(source)
    fault_mv(tree, "kill_before")
    run(tree, "apply", False)
    # The menu file already carries the new generation, the main file still the old one.
    assert (tree[1] / "main.qml").read_bytes() == old_main
    assert b"ListModel { id: c100xMenu }" in (tree[1] / "MainPage.qml").read_bytes()
    run(tree, action)
    if action == "apply":
        assert (tree[1] / "main.qml").read_bytes() != old_main
        run(tree, "restore")
    assert_original(tree)


def test_unknown_menu_hook_recipe_is_refused(tree):
    source = tree[0] / "source"
    hook = source / "hooks/menu.inc"
    hook.write_bytes(hook.read_bytes() + b"    property bool unreviewed: true\n")
    rehash_source(source)
    run(tree, "apply", False)
    assert_original(tree)


@pytest.mark.parametrize("action", ["apply", "restore"])
def test_upgrade_or_restore_after_source_generation_changes(tree, action):
    run(tree, "apply")
    before = (tree[1] / "main.qml").read_bytes()
    advance_source(tree)
    run(tree, action)
    if action == "apply":
        assert (tree[1] / "main.qml").read_bytes() != before
        run(tree, "restore")
    assert_original(tree)


@pytest.mark.parametrize("damage", ["deleted", "corrupt"])
def test_restore_does_not_depend_on_current_package_source(tree, damage):
    run(tree, "apply")
    if damage == "deleted":
        shutil.rmtree(tree[0] / "source")
    else:
        (tree[0] / "source/C100XBridge.qml").write_text("broken package")
    run(tree, "restore")
    assert_original(tree)


def test_restore_survives_missing_package_transform_and_installed_payload(tree):
    root, _, _, env = tree
    transform = root / "transform.awk"
    shutil.copy2(env["C100X_HOOKS_AWK"], transform)
    env["C100X_HOOKS_AWK"] = str(transform)
    run(tree, "apply")
    shutil.rmtree(root / "source")
    shutil.rmtree(installed(tree))
    transform.unlink()
    run(tree, "restore")
    assert_original(tree)


@pytest.mark.parametrize("file", ["main.inc", "menu.inc", "transform.awk", "SHA256SUMS"])
def test_tampered_generation_record_cannot_authorize_restoration(tree, file):
    run(tree, "apply")
    record = next((tree[0] / "backup/generations").glob(".c100x-*"))
    (record / file).write_text((record / file).read_text() + "\ncorrupt\n")
    before = (tree[1] / "main.qml").read_bytes()
    run(tree, "restore", False)
    assert (tree[1] / "main.qml").read_bytes() == before


def test_legacy_generation_is_migrated_from_known_hooks_not_current_package(tree):
    run(tree, "apply")
    shutil.rmtree(tree[0] / "backup/generations")
    shutil.rmtree(tree[0] / "source")
    run(tree, "restore")
    assert_original(tree)


def test_legacy_generation_with_modified_hooks_is_not_trusted(tree):
    run(tree, "apply")
    shutil.rmtree(tree[0] / "backup/generations")
    (installed(tree) / "hooks/main.inc").write_text("unreviewed hook")
    before = (tree[1] / "main.qml").read_bytes()
    run(tree, "restore", False)
    assert (tree[1] / "main.qml").read_bytes() == before


def test_roundtrip_identity_modes_idempotence_and_stock_handlers(tree):
    root, gui, stock, _ = tree
    assert json.loads(run(tree, "status").stdout)["state"] == "stock"
    assert not (root / "backup").exists(), "stock status must be read-only"
    assert not (root / "sync.log").exists()
    run(tree, "apply")
    assert (root / "sync.log").read_text().count("sync\n") >= 5
    assert json.loads(run(tree, "status").stdout)["state"] == "installed"
    before = {name: (gui / name).read_bytes() for name in stock}
    run(tree, "apply")
    assert before == {name: (gui / name).read_bytes() for name in stock}
    assert before["EventManager.qml"] == stock["EventManager.qml"]
    assert b"Keys.forwardTo: [eventManager]" in before["main.qml"]
    assert b"Commissioning.Commissioned" in before["main.qml"]
    assert b'AudioState.RingtoneMute' in before["main.qml"]
    release = installed(tree)
    assert release.name == ".c100x-" + hashlib.sha256((root / "source/SHA256SUMS").read_bytes()).hexdigest()
    assert b"BtClass_qws" not in before["main.qml"]
    run(tree, "restore")
    assert_original(tree)
    run(tree, "restore")
    assert_original(tree)
    assert (root / "backup/main.qml").read_bytes() == stock["main.qml"]
    assert release.is_dir(), "do not remove assets still referenced by an old GUI process"


@pytest.mark.parametrize("part", ["binary", "wrapper", "gui/EventManager.qml", "gui/main.qml",
                                  "gui/MainPage.qml", "source/C100XBridge.qml"])
def test_rejects_unknown_or_corrupt_sources_without_target_mutation(tree, part):
    path = tree[0] / part
    path.write_bytes(path.read_bytes() + b"\ncorrupt\n")
    before = {name: (tree[1] / name).read_bytes() for name in tree[2]}
    run(tree, "apply", False)
    assert before == {name: (tree[1] / name).read_bytes() for name in tree[2]}


@pytest.mark.parametrize("part", ["gui/main.qml", "source/C100XBridge.qml", "backup/main.qml", "binary"])
def test_rejects_symlinks_and_preserves_referent(tree, part):
    run(tree, "apply")
    run(tree, "restore")
    path = tree[0] / part
    sentinel = tree[0] / "sentinel"
    sentinel.write_bytes(path.read_bytes())
    before = sentinel.read_bytes()
    path.unlink()
    path.symlink_to(sentinel)
    run(tree, "apply", False)
    assert sentinel.read_bytes() == before


def test_corrupt_backup_cannot_overwrite_target(tree):
    run(tree, "apply")
    main = (tree[1] / "main.qml").read_bytes()
    (tree[0] / "backup/main.qml").write_text("invalid")
    run(tree, "restore", False)
    assert (tree[1] / "main.qml").read_bytes() == main


@pytest.mark.parametrize("version", ["1.7.19", "2.0.2", "3.0.6"])
def test_foreign_gui_binary_is_rejected(tree, version):
    binary = FIRMWARE_ROOT / f"rootfs-{version}/home/bticino/bin/gui/BtClass"
    if not binary.is_file():
        pytest.skip("Optional comparison firmware absent")
    shutil.copy2(binary, tree[0] / "binary")
    run(tree, "apply", False)
    assert_original(tree)


@pytest.mark.parametrize("kind", ["duplicate", "traversal", "extra_file", "hardlink", "directory_link"])
def test_manifest_and_path_integrity(tree, kind):
    root, _, _, env = tree
    source = root / "source"
    manifest = source / "SHA256SUMS"
    if kind == "duplicate":
        manifest.write_text(manifest.read_text() + manifest.read_text().splitlines()[0] + "\n")
    elif kind == "traversal":
        manifest.write_text(manifest.read_text() + "0" * 64 + "  ../sentinel.qml\n")
    elif kind == "extra_file":
        (source / "extra.qml").write_text("unmanifested")
    elif kind == "hardlink":
        os.link(root / "gui/main.qml", root / "sentinel")
    else:
        (root / "linked-source").symlink_to(source, target_is_directory=True)
        env["C100X_SOURCE_DIR"] = str(root / "linked-source")
    run(tree, "apply", False)
    assert_original(tree)


def test_unknown_current_target_is_not_clobbered_during_recovery(tree):
    run(tree, "apply")
    main = tree[1] / "main.qml"
    main.write_text(main.read_text() + "\n// independent change\n")
    before = main.read_bytes()
    run(tree, "recover", False)
    assert main.read_bytes() == before


def test_original_firmware_flock_supports_readonly_inode_lock(tree):
    qemu = shutil.which("qemu-arm")
    if not qemu:
        pytest.skip("Optional ARM emulator absent")
    rootfs = FIRMWARE_ROOT / "rootfs-c100x-1.5.8"
    binary = rootfs / "usr/bin/flock.util-linux"
    if not binary.is_file():
        pytest.skip("Original flock unavailable")
    with (tree[0] / "binary").open("rb") as descriptor:
        result = subprocess.run([qemu, "-L", str(rootfs), str(binary), "-n", str(descriptor.fileno())],
                                pass_fds=(descriptor.fileno(),), capture_output=True, timeout=5)
        assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("damage", ["corrupt", "missing", "symlink"])
def test_restore_works_with_failed_adapter_without_trusting_or_deleting_it(tree, damage):
    run(tree, "apply")
    page = installed(tree) / "C100XBridge.qml"
    if damage == "corrupt":
        page.write_text("invalid QML")
    else:
        page.unlink()
        if damage == "symlink":
            page.symlink_to(tree[0] / "wrapper")
    run(tree, "restore")
    assert_original(tree)


def fault_mv(tree, mode):
    root, gui, _, env = tree
    tools = root / "tools"
    tools.mkdir(exist_ok=True)
    script = tools / "mv"
    script.write_text('''#!/bin/sh
for target do :; done
if [ "$target" = "$FAULT_TARGET" ] && [ ! -e "$FAULT_ONCE" ]; then
    : > "$FAULT_ONCE"
    case "$FAULT_MODE" in
        fail) exit 1 ;;
        kill_before) kill -KILL "$PPID"; exit 1 ;;
        kill_after) /bin/mv "$@"; kill -KILL "$PPID"; exit 1 ;;
    esac
fi
exec /bin/mv "$@"
''')
    script.chmod(0o700)
    env.update(PATH=str(tools) + os.pathsep + env["PATH"], FAULT_TARGET=str(gui / "main.qml"),
               FAULT_ONCE=str(root / "failed-once"), FAULT_MODE=mode)


def test_write_failure_rolls_back_both_stock_files(tree):
    fault_mv(tree, "fail")
    run(tree, "apply", False)
    assert_original(tree)
    assert (tree[0] / "backup/main.qml").exists()


def test_failed_upgrade_retains_previous_generation_not_factory_state(tree):
    run(tree, "apply")
    before = {name: (tree[1] / name).read_bytes() for name in tree[2]}
    advance_source(tree)
    fault_mv(tree, "fail")
    run(tree, "apply", False)
    assert before == {name: (tree[1] / name).read_bytes() for name in tree[2]}
    assert json.loads(run(tree, "status").stdout)["state"] == "installed"
    run(tree, "restore")
    assert_original(tree)


@pytest.mark.parametrize("mode", ["kill_before", "kill_after"])
def test_process_interruption_recovery_at_main_switch(tree, mode):
    fault_mv(tree, mode)
    run(tree, "apply", False)
    run(tree, "recover")
    assert_original(tree)


def test_partial_backup_creation_can_resume_from_verified_stock(tree):
    (tree[0] / "backup").mkdir()
    shutil.copy2(tree[1] / "main.qml", tree[0] / "backup/main.qml")
    run(tree, "apply")
    run(tree, "restore")
    assert_original(tree)


def test_concurrent_transaction_is_rejected(tree):
    run(tree, "apply")
    with (tree[0] / "binary").open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        run(tree, "restore", False)
    run(tree, "restore")
    assert_original(tree)


def test_readonly_remount_failure_rolls_back_and_reports_failure(tree):
    root, _, _, env = tree
    tools = root / "tools"
    tools.mkdir(exist_ok=True)
    mount = tools / "mount"
    mount.write_text('''#!/bin/sh
if [ "$2" = remount,ro ] && [ ! -e "$MOUNT_FAILED" ]; then
    : > "$MOUNT_FAILED"
    exit 1
fi
exit 0
''')
    mount.chmod(0o700)
    env.update(PATH=str(tools) + os.pathsep + env["PATH"], C100X_NO_REMOUNT="0", MOUNT_FAILED=str(root / "mount-failed"))
    run(tree, "apply", False)
    assert_original(tree)
