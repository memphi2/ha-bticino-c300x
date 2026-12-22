"""The C tests take the agent's modules from one archive, not from lists.

A test that named its agent sources stopped linking when one of them began to
call a module the list did not have; three test files were patched by hand for
eight new modules. tests/native_build.py builds every module once per run.
"""

import subprocess

import pytest
from native_build import (
    NATIVE,
    agent_archive,
    custom_host_agent,
    sources_naming,
    station_agent,
)


def members(archive) -> set[str]:
    listing = subprocess.run(["ar", "t", str(archive)], check=True, capture_output=True, text=True)
    return {name.removesuffix(".o") for name in listing.stdout.split()}


@pytest.mark.parametrize("sanitize", [False, True], ids=["host", "asan-ubsan"])
def test_the_archive_holds_every_module_but_main(sanitize):
    modules = {path.stem for path in (NATIVE / "src").glob("*.c")}
    assert members(agent_archive(sanitize=sanitize)) == (modules - {"main"}) | {"qrc_overlay_blob", "swipe_threshold_blob", "unchanged_save_blob"}


def test_a_test_can_replace_a_module():
    whole, without = agent_archive(), agent_archive(exclude=("media_bridge", "http_util"))
    assert members(whole) - members(without) == {"media_bridge", "http_util"}
    assert agent_archive(exclude=("http_util", "media_bridge")) == without
    with pytest.raises(AssertionError, match="no agent module"):
        agent_archive(exclude=("no_such_module",))


@pytest.mark.parametrize("sanitize", [False, True], ids=["host", "asan-ubsan"])
def test_a_program_links_what_it_reaches(tmp_path, sanitize):
    """No source list: the linker follows the calls, here into string_util.c."""
    source = tmp_path / "probe.c"
    source.write_text(
        '#include "string_util.h"\n#include <string.h>\n'
        "int main(void) { char out[8]; c300x_copy_string(out, sizeof(out), \"agent\"); return strcmp(out, \"agent\"); }\n"
    )
    flags = ["-fsanitize=address,undefined"] if sanitize else []
    subprocess.run(
        ["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", *flags, "-I", str(NATIVE / "src"), str(source),
         str(agent_archive(sanitize=sanitize)), "-pthread", "-ldl", "-o", str(tmp_path / "probe")],
        check=True, capture_output=True, text=True,
    )
    subprocess.run([str(tmp_path / "probe")], check=True, timeout=10)


def test_the_readers_of_an_overridden_macro_are_found():
    readers = sources_naming("C300X_DETACHED_COMMAND_WAIT_MS")
    assert readers == [str(NATIVE / "src/detached_command.c")]
    assert str(NATIVE / "src/main.c") not in sources_naming("C300X_NATIVE_AGENT_VERSION")
    with pytest.raises(AssertionError, match="no agent source reads"):
        sources_naming("C300X_NO_SUCH_MACRO")


def test_a_custom_agent_compiles_every_reader_of_its_macro(tmp_path):
    """main.c and the archive's readers of the macro: none keeps the sources' value."""
    defines = ('C300X_NATIVE_AGENT_VERSION="custom-probe"',)
    shared = custom_host_agent(defines)
    assert custom_host_agent(defines) == shared, "built once per run and argument set"
    own = custom_host_agent(defines, directory=tmp_path)
    assert own == tmp_path / "host/c300x-agent-native"
    for program in (shared, own):
        version = subprocess.run([str(program), "--version"], check=True, capture_output=True, text=True, timeout=10)
        assert version.stdout == "custom-probe\n"
        assert b"0.0.0-dev" not in program.read_bytes()


def test_a_station_agent_reads_its_identity_from_a_directory_of_the_run():
    program = station_agent("C100X", "1.5.8", markers=("BtClass100",))
    assert station_agent("C100X", "1.5.8", markers=["BtClass100"]) == program
    run = program.parents[2]
    [station] = [path for path in run.glob("native-station-*") if path.is_dir()
                 if str(path / "dbfiles_ws.xml").encode() in program.read_bytes()]
    assert "<webserver_type>C100X</webserver_type><ver_webserver>1.5.8</ver_webserver>" in (
        station / "dbfiles_ws.xml").read_text()
    assert (station / "BtClass100").exists() and not (station / "libQt5Core.so.5").exists()
