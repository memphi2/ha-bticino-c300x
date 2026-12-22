"""The published 3.7.0 agent takes this package as its update.

Its update reader, compiled from the 3.7.0 sources, gets the package the stager
builds now. All changes are in temporary copies; the staged agent is never run.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from test_native_agent_update_legacy_bootstrap import _compile_updater

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module", params=[False, True], ids=["host", "asan-ubsan"])
def updater(request, tmp_path_factory):
    return _compile_updater(tmp_path_factory.mktemp("updater-370"), False, request.param, release="v3.7.0")


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    with pytest.MonkeyPatch.context() as context:
        context.syspath_prepend(str(ROOT / "scripts"))
        import stage_device_agent_bundle as stager

    directory = tmp_path_factory.mktemp("update-bundle")
    if os.environ.get("C300X_TEST_ARMHF_BUNDLE") == "1":
        binary = stager.AGENT_BINARY
        assert binary.read_bytes()[:4] == b"\x7fELF"
    else:
        binary = directory / "never-executed"
        binary.write_bytes(b"synthetic agent, never executed")
    version = stager.integration_version(ROOT / "custom_components/bticino_c300x")
    stager.stage_bundle(directory / "bundle", version=version, skip_build=True, agent_binary=binary)
    return directory / "bundle"


@pytest.fixture
def station(tmp_path, bundle):
    """The agent folder of 3.7.0 on firmware 3.0.6, with its display overlay."""
    agent = tmp_path / "agent"
    shutil.copytree(bundle, agent / ".update")
    for name, content in {
        "c300x-agent-native": b"3.7.0 runtime",
        "qml_patch.sh": b"3.7.0 display script",
        "config.json": b'{"retained":true}',
        "bundle.json": b'{"bundle_hash":"previous"}',
        "init-script": b"previous init",
        "display-qt5.rcc": b"3.7.0 display resource",
        "c300x-qrc-overlay.so": b"3.7.0 display library",
    }.items():
        (agent / name).write_bytes(content)
    (agent / "init-link").symlink_to(agent / "init-script")
    return agent


def apply(updater, agent, *, qt5, c100x=False):
    env = {k: v for k, v in os.environ.items() if k != "C100X_TEST_MODEL"}
    if c100x:
        env["C100X_TEST_MODEL"] = "1"
    result = subprocess.run([str(updater), str(agent), str(agent / ".update/device_agent/bundle.json"), "1"],
                            capture_output=True, text=True, timeout=15,
                            env={**env, "C300X_TEST_QT5": "1" if qt5 else "0"})
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)


@pytest.mark.parametrize(("qt5", "c100x"), [(True, False), (False, False), (False, True)],
                         ids=["3.0.6", "1.7.19-2.0.2", "C100X-1.5.8"])
def test_the_3_7_0_agent_installs_this_package(updater, station, qt5, c100x):
    """On 3.0.6 it refuses a package that does not declare its display recovery."""
    staged = (station / ".update/device_agent/bundle.json").read_bytes()
    runtime = (station / ".update/device_agent/armhf/c300x-agent-native").read_bytes()
    previous_config = (station / "config.json").read_bytes()
    body = apply(updater, station, qt5=qt5, c100x=c100x)
    assert body["changed_files"] > 0
    adapter = station / "qml/c100x_bundle.sh"
    if c100x:
        assert adapter.read_bytes() == (station / ".update/device_agent/qml/c100x_bundle.sh").read_bytes()
    else:
        assert not adapter.exists()
    assert (station / "bundle.json").read_bytes() == staged
    assert (station / "c300x-agent-native").read_bytes() == runtime
    assert (station / "config.json").read_bytes() == previous_config


def test_the_package_keeps_what_the_3_7_0_agent_checks(bundle):
    body = json.loads((bundle / "device_agent/bundle.json").read_text())
    assert body["qt5_recovery_version"] == 1
    assert body["update_file_set_version"] == 7
