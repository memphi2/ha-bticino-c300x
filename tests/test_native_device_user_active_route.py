"""Known forwarding modes versus foreign/Companion active routes, without devices."""

import subprocess
from pathlib import Path

import pytest
from native_build import agent_archive

NATIVE = Path(__file__).resolve().parents[1] / "native_agent"
OFFICIAL = "<sip:alluser@plant.example> <sip:app@plant.example>, <sip:companion@plant.example>\n"
HA = "homeassistant-11111111-1111-1111-1111-111111111111@plant.example"


@pytest.fixture(scope="module", params=[False, True], ids=["host", "asan-ubsan"])
def active_route_binary(request, tmp_path_factory):
    binary = tmp_path_factory.mktemp("active-route") / "probe"
    flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"] if request.param else []
    result = subprocess.run([
        "cc", "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror",
        "-D_DEFAULT_SOURCE", "-D_POSIX_C_SOURCE=200809L", *flags,
        str(NATIVE / "test/device_user_active_route_test.c"),
        str(agent_archive(sanitize=request.param)), "-pthread", "-ldl",
        "-o", str(binary),
    ], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    return binary


def run(binary, path, action):
    return subprocess.run([str(binary), str(path), action], capture_output=True, text=True, timeout=10)


def snapshot(path):
    return {p.name: (p.read_bytes() if p.exists() else None,
                     str(p.readlink()) if p.is_symlink() else None)
            for p in path.iterdir()}


@pytest.mark.parametrize("mode", [
    "internal", "external", "internal_dot", "internal_absolute", "external_absolute", "regular", "regular_ha",
    "unknown", "unknown_missing", "missing", "internal_missing", "external_missing",
])
@pytest.mark.parametrize("existing", [False, True])
def test_active_route_modes(active_route_binary, tmp_path, mode, existing):
    users = tmp_path / "users"
    users.mkdir()
    (users / "users.db.txt").write_text(
        "version:1\nc100x@plant.example md5:synthetic ;\ncompanion@plant.example md5:synthetic ;\n"
        + (f"{HA} md5:synthetic ;\n" if existing else ""))
    (users / "accounts.txt").write_text(
        "App|app\nCompanion|companion\n" + ("Home Assistant|homeassistant\n" if existing else ""))
    (users / "route_int.conf").write_text(
        OFFICIAL.rstrip() + (f", <sip:{HA}>" if existing else "") + "\n")
    (users / "route_ext.conf").write_text(OFFICIAL)
    active = users / "route.conf"
    if mode in {"regular", "regular_ha"}:
        active.write_text(OFFICIAL + (f"<sip:other@plant.example> <sip:{HA}>\n" if mode == "regular_ha" else ""))
    elif mode.startswith("unknown"):
        active.symlink_to("companion.conf")
        if mode == "unknown":
            (users / "companion.conf").write_text(OFFICIAL)
    elif mode != "missing":
        target = "route_ext.conf" if mode.startswith("external") else "route_int.conf"
        active.symlink_to(users / target if mode.endswith("absolute")
                          else ("./" if mode == "internal_dot" else "") + target)
        if mode.endswith("missing"):
            (users / target).unlink()
    before = snapshot(users)
    status = run(active_route_binary, tmp_path, "status")
    assert status.returncode == 0, status.stderr
    assert snapshot(users) == before
    blocked = mode.startswith(("regular", "unknown"))
    # Only a regular file proves another tool replaced the vendor link; a link
    # elsewhere is a route the agent does not know, no proof of a foreign tool.
    refusal = "foreign_active_route" if mode.startswith("regular") else "unsupported_active_route"
    if blocked:
        assert "supported=0 consistent=0" in status.stdout
        assert f"status_error={refusal}" in status.stdout
    elif existing and mode in {"internal", "external", "internal_dot", "internal_absolute", "external_absolute"}:
        assert "supported=1 consistent=1" in status.stdout
    result = run(active_route_binary, tmp_path, "ensure")
    if blocked:
        assert result.returncode == 1, result.stdout + result.stderr
        assert f"error={refusal} " in result.stdout
        assert snapshot(users) == before
        response = run(active_route_binary, tmp_path, "http")
        assert response.returncode == 0, response.stdout + response.stderr
        assert snapshot(users) == before
        return
    assert result.returncode == 0, result.stdout + result.stderr
    assert "supported=1 consistent=1" in result.stdout
    assert f"active_ha={0 if mode.startswith('external') else 1}" in result.stdout
    assert active.is_symlink()
    for name, (content, _) in before.items():
        if name == "route.conf" or content is None:
            continue
        after = (users / name).read_text()
        # Provisioning retains official/Companion users, labels and destinations.
        for token in ("companion@plant.example", "Companion|companion", "app@plant.example", "App|app"):
            if token.encode() in content:
                assert token in after
    assert "homeassistant" not in (users / "route_ext.conf").read_text()
    ensured = snapshot(users)
    assert run(active_route_binary, tmp_path, "ensure").returncode == 0
    assert snapshot(users) == ensured


ALLUSER = "<sip:alluser@plant.example>"
PHONE = "<sip:app-1@plant.example>"
SECOND = "<sip:app-2@plant.example>"
UPSTREAM = "<sip:cloud.example;transport=tls>"
MARKER = "# c300x smartphone + Home Assistant\n"


def phone_files(root, external, active="route_ext.conf"):
    users = root / "users"
    users.mkdir()
    (users / "users.db.txt").write_text(f"version:1\nc100x@plant.example md5:synthetic ;\n{HA} md5:synthetic ;\n")
    (users / "accounts.txt").write_text("App|app\nHome Assistant|homeassistant\n")
    (users / "route_int.conf").write_text(f"{ALLUSER} <sip:c100x@plant.example>, <sip:{HA}>\n")
    (users / "route_ext.conf").write_bytes(external.encode())
    (users / "route.conf").symlink_to(active)
    return users


def probe(binary, root, action, *, ok=True):
    result = run(binary, root, action)
    assert result.returncode == (0 if ok else 1), result.stdout + result.stderr
    return dict(field.split("=", 1) for field in result.stdout.split())


@pytest.mark.parametrize("active", ["route_ext.conf", "route_int.conf"])
@pytest.mark.parametrize("targets", [(PHONE,), (PHONE, SECOND)], ids=["one-phone", "two-phones"])
def test_smartphone_route_round_trip(active_route_binary, tmp_path, active, targets):
    # Keep the vendor bytes, including CRLF, indentation, and an unterminated last mapping.
    prefix = "# smartphone forwarding\r\n\n"
    row = f"  {ALLUSER}\t" + ", ".join(targets)
    rest = " \t\r\n" + "\n".join(f"{alias} {UPSTREAM}" for alias in reversed(targets))
    users = phone_files(tmp_path, prefix + row + rest, active)
    before = snapshot(users)
    external = active == "route_ext.conf"
    for action in ("status", "ensure", "off"):
        state = probe(active_route_binary, tmp_path, action)
        assert (state["phone_supported"], state["phone"], state["reloads"]) == ("1", "0", "0")
        assert snapshot(users) == before

    managed = (prefix + MARKER + row + f", <sip:{HA}>" + rest).encode()
    expected = before | {"route_ext.conf": (managed, None)}
    if external:
        expected["route.conf"] = (managed, active)
    for index, action in enumerate(("on", "status", "on", "preserve", "ensure")):
        state = probe(active_route_binary, tmp_path, action)
        assert (state["phone_supported"], state["phone"], state["consistent"]) == ("1", "1", "1")
        assert state["effective"] == str(int(external))
        assert snapshot(users) == expected
        if index == 0:
            assert state["reloads"] == str(int(external))
            inode = (users / "route_ext.conf").stat().st_ino
        else:
            assert state["reloads"] == "0"
            assert (users / "route_ext.conf").stat().st_ino == inode

    for action, reloads in (("off", int(external)), ("off", 0), ("remove", 0)):
        state = probe(active_route_binary, tmp_path, action)
        assert (state["phone"], state["effective"], state["consistent"], state["reloads"]) == ("0", "0", "1", str(reloads))
        assert snapshot(users) == before


@pytest.mark.parametrize("text", [
    pytest.param(f"{ALLUSER} {PHONE}\n", id="missing-mapping"),
    pytest.param(f"{ALLUSER} {PHONE}, {SECOND}\n{PHONE} {UPSTREAM}\n", id="second-unmapped"),
    pytest.param(f"{ALLUSER} {PHONE}, {PHONE}\n{PHONE} {UPSTREAM}\n", id="duplicate-phone"),
    pytest.param(f"{ALLUSER} {PHONE}\n{PHONE} {UPSTREAM}\n{PHONE} {UPSTREAM}\n", id="duplicate-mapping"),
    pytest.param(f"{ALLUSER} {PHONE}\n{ALLUSER} {PHONE}\n{PHONE} {UPSTREAM}\n", id="duplicate-alluser"),
    pytest.param(f"{ALLUSER} {PHONE}\n{PHONE} <sip:cloud.example;transport=udp>\n", id="not-tls"),
    pytest.param(f"{ALLUSER} {PHONE}\n<sip:app-1@other.example> {UPSTREAM}\n", id="foreign-mapping"),
    pytest.param(f"<sip:alluser@other.example> {PHONE}\n{PHONE} {UPSTREAM}\n", id="foreign-alluser"),
    pytest.param(f"{ALLUSER} <sip:app-1@other.example>\n{PHONE} {UPSTREAM}\n", id="foreign-recipient"),
    pytest.param(f"{ALLUSER} {PHONE}, <sip:{HA}>\n{PHONE} {UPSTREAM}\n", id="unmanaged-ha"),
    pytest.param(f"{ALLUSER} {PHONE}\n{PHONE} {UPSTREAM}\n<sip:{HA}> {UPSTREAM}\n", id="ha-mapped-to-cloud"),
    pytest.param(f"{ALLUSER} {PHONE},\n{PHONE} {UPSTREAM}\n", id="malformed-list"),
])
def test_unsupported_smartphone_route_does_not_write(active_route_binary, tmp_path, text):
    users = phone_files(tmp_path, text)
    before = snapshot(users)
    state = probe(active_route_binary, tmp_path, "status")
    assert (state["phone_supported"], state["phone"], state["effective"]) == ("0", "0", "0")
    state = probe(active_route_binary, tmp_path, "on", ok=False)
    assert (state["error"], state["reloads"]) == ("unsupported_smartphone_route", "0")
    response = run(active_route_binary, tmp_path, "http-on")
    assert response.returncode == 0, response.stderr
    assert snapshot(users) == before


@pytest.mark.parametrize("missing", ["route_ext.conf", "route.conf"])
def test_missing_phone_route_is_not_reported_supported(active_route_binary, tmp_path, missing):
    users = phone_files(tmp_path, f"{ALLUSER} {PHONE}\n{PHONE} {UPSTREAM}\n", "route_int.conf")
    (users / missing).unlink()
    before = snapshot(users)
    state = probe(active_route_binary, tmp_path, "status")
    assert (state["supported"], state["phone_supported"], state["phone"], state["effective"]) == ("1", "0", "0", "0")
    state = probe(active_route_binary, tmp_path, "on", ok=False)
    assert (state["error"], state["reloads"]) == ("unsupported_smartphone_route", "0")
    response = run(active_route_binary, tmp_path, "http-on")
    assert response.returncode == 0, response.stderr
    assert snapshot(users) == before


def test_off_preserves_changed_phone_mapping_without_trusting_it_for_on(active_route_binary, tmp_path):
    row = f"{ALLUSER} {PHONE}"
    mapping = f"\n{PHONE} {UPSTREAM}\n"
    users = phone_files(tmp_path, row + mapping)
    before = snapshot(users)
    probe(active_route_binary, tmp_path, "on")
    ext = users / "route_ext.conf"
    vendor_change = f"\n{PHONE} <sip:new-cloud.example;transport=tcp>\n"
    ext.write_text(ext.read_text().replace(mapping, vendor_change))
    changed = snapshot(users)
    state = probe(active_route_binary, tmp_path, "status")
    assert (state["phone_supported"], state["phone"]) == ("1", "1")  # Still removable.
    assert (state["effective"], state["consistent"]) == ("0", "0")
    assert probe(active_route_binary, tmp_path, "on", ok=False)["reloads"] == "0"
    response = run(active_route_binary, tmp_path, "http-on")
    assert snapshot(users) == changed

    state = probe(active_route_binary, tmp_path, "off")
    assert (state["phone"], state["effective"], state["phone_supported"], state["reloads"]) == ("0", "0", "0", "1")
    retained = (row + vendor_change).encode()
    assert snapshot(users) == before | {"route_ext.conf": (retained, None), "route.conf": (retained, "route_ext.conf")}
    assert response.returncode == 0, response.stderr


def test_restore_removes_only_a_proven_managed_route(active_route_binary, tmp_path):
    row = f"{ALLUSER} {PHONE}"
    mapping = f"\n{PHONE} {UPSTREAM}\n"
    users = phone_files(tmp_path, row + mapping)
    before = snapshot(users)
    probe(active_route_binary, tmp_path, "on")
    assert probe(active_route_binary, tmp_path, "remove")["reloads"] == "1"
    assert snapshot(users) == before

    ext = users / "route_ext.conf"
    ext.write_text(row + f", <sip:{HA}>" + mapping)
    unmanaged = snapshot(users)
    assert probe(active_route_binary, tmp_path, "remove")["reloads"] == "0"
    assert snapshot(users) == unmanaged
    ext.write_text(MARKER + "# vendor row inserted\n" + ext.read_text())
    conflicted = snapshot(users)
    state = probe(active_route_binary, tmp_path, "remove", ok=False)
    assert (state["error"], state["reloads"]) == ("unsupported_smartphone_route", "0")
    assert snapshot(users) == conflicted


def test_failed_active_reload_restores_previous_route(active_route_binary, tmp_path, monkeypatch):
    users = phone_files(tmp_path, f"{ALLUSER} {PHONE}\n{PHONE} {UPSTREAM}\n")
    before = snapshot(users)
    monkeypatch.setenv("TEST_REFUSE_RELOAD", "1")
    state = probe(active_route_binary, tmp_path, "on", ok=False)
    assert (state["error"], state["reloads"]) == ("smartphone_route_reload_failed", "1")
    assert snapshot(users) == before


def test_smartphone_opt_in_refuses_a_foreign_active_link(active_route_binary, tmp_path):
    route = f"{ALLUSER} {PHONE}\n{PHONE} {UPSTREAM}\n"
    users = phone_files(tmp_path, route, "companion.conf")
    (users / "companion.conf").write_text(route)
    before = snapshot(users)
    state = probe(active_route_binary, tmp_path, "on", ok=False)
    assert (state["error"], state["reloads"]) == ("unsupported_active_route", "0")
    assert snapshot(users) == before
