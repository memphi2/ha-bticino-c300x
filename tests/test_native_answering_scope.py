"""The C100X has no answering machine: its routes are refused before any device I/O."""

import subprocess
from pathlib import Path

from native_build import agent_archive

ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT / "native_agent"


def test_c100x_refuses_answering_routes_and_c300x_keeps_them(tmp_path: Path) -> None:
    binary = tmp_path / "answering-scope-test"
    subprocess.run(
        ["cc", "-std=c11", "-D_DEFAULT_SOURCE", "-Wall", "-Wextra", "-Werror",
         NATIVE / "test/answering_scope_test.c", str(agent_archive()), "-pthread", "-ldl",
         "-Wl,--wrap=c300x_device_model,--wrap=c300x_http_send_json", "-o", binary],
        check=True,
    )
    subprocess.run([binary], check=True, timeout=5)


def test_the_gate_runs_before_every_answering_and_voice_memo_handler() -> None:
    source = (NATIVE / "src/http.c").read_text(encoding="utf-8")
    gate = source.index("if (c300x_answering_route_refused(client_fd, request)) return;")
    for handler in ("handle_answering_get(client_fd", "handle_answering_messages_get(client_fd",
                    "handle_answering_message_video_get(client_fd", "handle_answering_message_delete(client_fd",
                    "handle_memo_audio_get(client_fd", "handle_memos_delete(client_fd",
                    "handle_answering_post(client_fd"):
        calls = [index for index in range(len(source)) if source.startswith(handler, index)]
        assert calls and all(index > gate for index in calls), handler
    assert source.count("c300x_answering_route_refused(") == 1


def test_no_folder_of_the_answering_machine_is_watched_without_one() -> None:
    """The memo and message folders follow the rule of the capabilities and the routes."""
    source = (NATIVE / "src/http_messages.c").read_text(encoding="utf-8")
    for init, setting in (("void voicemail_init(", "config->answering_machine_messages_enabled"),
                          ("void memos_init(", "config->memos_enabled")):
        body = source[source.index(init):]
        body = body[:body.index("\n}\n")]
        assert f"int enabled = {setting} && c300x_device_answering_machine();" in body
        assert body.count("config->memos_enabled") + body.count("config->answering_machine_messages_enabled") == 1
