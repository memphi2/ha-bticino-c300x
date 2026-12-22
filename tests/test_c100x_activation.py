"""The agent's reading of the C100X display's answer."""

import json
import subprocess

import pytest
from native_build import default_host_agent


@pytest.fixture(scope="module")
def activation_binary(tmp_path_factory):
    return default_host_agent(tmp_path_factory)


@pytest.mark.parametrize("mode", ["challenge", "ready", "idle"])
def test_native_response_parser_rejects_ambiguous_or_unbounded_input(activation_binary, mode):
    generation, probe = "a" * 64, "b" * 32
    body = {"ok": True, "gui_ready": True, "idle": True, "generation": generation, "probe": probe}
    arguments = [str(activation_binary), "--c100x-gui-response", mode, generation, probe]
    for value, success in [(json.dumps(body), True), ("{}", False), (json.dumps({**body, "ok": "true"}), False),
                           (json.dumps(body)[:-1] + ', "ok":false}', False),
                           (json.dumps(body) + "garbage", False), (json.dumps(body) + " " * 512, False),
                           (json.dumps(body) + "\0", False)]:
        result = subprocess.run(arguments, input=value, capture_output=True, text=True, timeout=3)
        assert (result.returncode == 0) == success, result.stderr
