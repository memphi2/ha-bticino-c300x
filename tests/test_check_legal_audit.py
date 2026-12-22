"""The legal audit finds code and text of station software without the firmware at hand."""

from __future__ import annotations

import hashlib
import importlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def checker(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    module = importlib.import_module("check_legal_audit")
    yield module
    sys.modules.pop("check_legal_audit", None)


def _scan(checker, tmp_path: Path, files: dict[str, str]) -> list[str]:
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    return checker._check_foreign_content([Path(name) for name in files], root=tmp_path)


def test_panel_inputs_name_no_local_image():
    assert "rootfs" not in (ROOT / "panel/build-lock.json").read_text().lower()
    assert "rootfs-" not in (ROOT / "panel/Makefile").read_text()


def test_the_tracked_files_hold_no_foreign_content(checker) -> None:
    tracked = checker._tracked_files()
    assert tracked
    assert checker._check_foreign_content(tracked) == []


def test_cxx_symbol_names_other_than_qt_are_found(checker, tmp_path: Path) -> None:
    failures = _scan(checker, tmp_path, {
        "native_agent/test/probe.c": 'int f(void) __asm__("_Z7examplev");\nint g(void) __asm__("_ZN6widget4drawEv");\n',
        "tests/qml/qt_probe.c": 'sym(core, "_ZN7QString8fromUtf8EPKci"); sym(core, "_Z8qVersionv");\n'
                                'sym(core, "_ZNK9QResource4sizeEv");\n',
    })
    assert failures == [
        "foreign content (C++ symbol name of another program (_Z7examplev)): native_agent/test/probe.c",
        "foreign content (C++ symbol name of another program (_ZN6widget4drawEv)): native_agent/test/probe.c",
    ]


def test_searches_in_station_programs_and_password_files_are_found(checker, tmp_path: Path) -> None:
    failures = _scan(checker, tmp_path, {
        "tests/test_a.py": 'assert b"\\0" + marker + b"\\0" in program\n',
        "tests/test_b.py": 'data = (root / "home/bticino/bin/example").read_bytes()\n',
        "tests/test_c.py": 'shadow = root / "etc/shadow"\n',
        "tests/test_d.py": 'frame = b"\\0" + bytes(3) * 4\npacket = b"AB" + channel + b"\\0"\n',
    })
    assert failures == [
        "foreign content (search for strings inside a program): tests/test_a.py",
        "foreign content (reads a station program's bytes): tests/test_b.py",
        "foreign content (compares with the station's password file): tests/test_c.py",
    ]


def test_known_lines_and_names_are_found_by_their_hash(checker, tmp_path: Path, monkeypatch) -> None:
    line = "property int standInValue: standInSource.count * 3"
    monkeypatch.setattr(checker, "FOREIGN_LINES", {(len(line), hashlib.sha256(line.encode()).hexdigest())})
    monkeypatch.setattr(checker, "FOREIGN_TOKENS", {(10, hashlib.sha256(b"libexample").hexdigest())})
    failures = _scan(checker, tmp_path, {
        "tests/test_fixture.py": f'PAGE = "\\n".join([\n    "Item {{",\n    "    {line}",\n    "}}",\n])\n',
        "device_qml/Page.qml": f"Item {{\n    {line}\n}}\n",
        "docs/page.md": "Loads /home/x/lib/LibExample.so.0 at start.\n",
        "tests/test_other.py": 'TEXT = "property int otherValue: 3"\n',
    })
    assert failures == [
        "foreign content (line of a station page): tests/test_fixture.py",
        "foreign content (line of a station page): device_qml/Page.qml",
        "foreign content (name of a station library): docs/page.md",
    ]


def test_the_check_and_its_test_are_exempt(checker) -> None:
    assert {"scripts/check_legal_audit.py", "tests/test_check_legal_audit.py"} == checker.FOREIGN_CONTENT_EXEMPT


def test_reads_of_station_programs_are_found_through_variables_and_masked_names(checker, tmp_path: Path) -> None:
    failures = _scan(checker, tmp_path, {
        # A program of the firmware root, read through a variable and searched.
        "tests/test_a.py": 'ROOTFS = Path(os.environ.get("EXAMPLE_FIRMWARE", ROOT / "work/rootfs-9.9"))\n'
                           'program = ROOTFS / "usr/lib/example/libwidget.so"\n'
                           'data = program.read_bytes()\n'
                           'assert b"widget-mode" in data\n',
        # A masked name in a glob below the firmware's bin/.
        "tests/test_b.py": 'paths = list((FIRMWARE_ROOT / "rootfs-9.9/home/x/bin").glob("ex?mp*le"))\n'
                           'image = paths[0].read_bytes()\n',
        # open() of a library, the patterns in a tuple.
        "tests/test_c.py": 'root = firmware_root / "rootfs-9.9"\n'
                           'with open(root / "lib/libexample.so.1", "rb") as handle:\n'
                           '    lib = handle.read()\n'
                           'blob = (root / "bin/example").read_bytes()\n'
                           'for name in (b"first", b"second"):\n'
                           '    assert name in blob\n',
        # The path is forbidden even without a byte read.
        "tests/test_d.py": 'text = (ROOT / "native_agent/lib/helper.c").read_bytes()\n'
                           'shutil.copyfile(FIRMWARE_ROOT / "rootfs-9.9/home/x/bin/example", tmp_path / "example")\n'
                           'own = (tmp_path / "bin/example").read_bytes()\n'
                           'config = (FIRMWARE_ROOT / "rootfs-9.9/etc/example.conf").read_bytes()\n'
                           'assert b"x" in own and b"y" in config\n',
    })
    assert failures == [
        "foreign content (external test input): tests/test_a.py",
        "foreign content (reads a station program's bytes): tests/test_a.py",
        "foreign content (search for strings inside a program): tests/test_a.py",
        "foreign content (external test input): tests/test_b.py",
        "foreign content (masked name of a station program): tests/test_b.py",
        "foreign content (reads a station program's bytes): tests/test_b.py",
        "foreign content (external test input): tests/test_c.py",
        "foreign content (reads a station program's bytes): tests/test_c.py",
        "foreign content (search for strings inside a program): tests/test_c.py",
        "foreign content (external test input): tests/test_d.py",
    ]


def test_emulators_register_walkthroughs_and_cxx_method_names_are_found(checker, tmp_path: Path) -> None:
    failures = _scan(checker, tmp_path, {
        "tests/test_emulated.py": 'machine = pytest.importorskip("unicorn").Uc(1, 2)\nmachine.mem_map(0, 4096)\n',
        "tests/test_run.py": "def run(cpu):\n    cpu.emu_start(0x1000, 0x2000)\n",
        "tests/test_comment.py": "VALUE = 3  # 0x1a2c loads the width into r3 and returns through lr\n",
        "native_agent/src/walk.c": "/* At 0x4c10 the caller keeps\n * the count in r5. */\nint x;\n",
        "tests/qml/range.cjs": "// 1d2a..1d40 copy sp+8 to the object\n",
        "docs/inside.md": "The page calls Widget::refreshState() on every tick.\n",
        "device_qml/qmldir": "# Example::start( is the entry\nmodule Example\n",
        "device_qml/icon.svg": "<svg><!-- Panel::draw(int) --></svg>\n",
        "native_agent/patch": "# offsets 0x1200 and 0x1208, 4 bytes each\n",
        "tests/test_own.py": "# QObject::connect( and std::move( are Qt and the standard library\nMASK = 0xFFFF  # sp\n"
                             "SIZE = 0x400  # bytes per register page\n",
        "native_agent/src/own.c": "int pc = 0x1000; /* a counter, not a walk */\n",
    })
    assert failures == [
        "foreign content (runs machine code in an emulator): tests/test_emulated.py",
        "foreign content (runs machine code in an emulator): tests/test_run.py",
        "foreign content (machine code addresses with register names): tests/test_comment.py",
        "foreign content (machine code addresses with register names): native_agent/src/walk.c",
        "foreign content (machine code addresses with register names): tests/qml/range.cjs",
        "foreign content (C++ method name of another program (Widget::refreshState)): docs/inside.md",
        "foreign content (C++ method name of another program (Example::start)): device_qml/qmldir",
        "foreign content (C++ method name of another program (Panel::draw)): device_qml/icon.svg",
    ]


def test_private_firmware_and_lab_paths_are_found(checker, tmp_path: Path) -> None:
    failures = _scan(checker, tmp_path, {
        "panel/Makefile": "SYSROOT := $(firstword $(wildcard ../../private/work/rootfs-9.9))\n",
        "native_agent/build.mk": "ROOT ?= $(HOME)/work/rootfs-9.9\n",
        "scripts/run.sh": 'export C300X_DEVICE_SYSROOT=/home/someone/firmware/rootfs-9.9\n',
        "docs/build.md": "Run the build with `~/Git/lab/rootfs-9.9` first.\n",
        "tests/test_a.py": 'SETTINGS = "-L/home/someone/x\\n-L/opt/rootfs/lib"\n',
        "panel/README.md": "C300X_DEVICE_SYSROOT=/path/to/rootfs-9.9 make -C panel armhf-check\n",
        "tests/test_b.py": 'settings = "-L/private/rootfs/lib"\nroot = tmp_path / "rootfs"\n',
    })
    assert failures == [
        "foreign content (private firmware or lab path): panel/Makefile",
        "foreign content (private firmware or lab path): native_agent/build.mk",
        "foreign content (external test input): scripts/run.sh",
        "foreign content (private firmware or lab path): scripts/run.sh",
        "foreign content (private firmware or lab path): docs/build.md",
        "foreign content (external test input): tests/test_a.py",
        "foreign content (external test input): tests/test_b.py",
    ]


@pytest.mark.parametrize(("path", "source"), [
    ("tests/example.py", "path = os.getenv('EXAMPLE_ROOTFS')"),
    ("tests/example.py", "path = os.environ['EXAMPLE_' + 'FIRMWARE']"),
    ("tests/fixtures/example.py", "shutil.copytree(firmware_skin, dest)"),
    ("scripts/render.py", "parser.add_argument('--stock-skin')"),
    ("scripts/check_tree.py", "path = args.rootfs"),
    ("native_agent/test/run.sh", "test -d /tmp/rootfs-9.9"),
    (".github/workflows/test.yml", "run: qemu-arm-static demo"),
    ("tests/test_sample.py", "from lab_firmware import ROOT"),
    ("tests/sample.py", "program = base / 'usr' / 'bin' / 'example'\nprogram.read_bytes()"),
])
def test_external_inputs_are_refused(checker, tmp_path, path, source):
    assert _scan(checker, tmp_path, {path: source})


def test_synthetic_backup_in_temporary_storage_is_allowed(checker, tmp_path):
    source = "saved = tmp_path / 'original/usr/lib/example.so'\nsaved.read_bytes()"
    assert not _scan(checker, tmp_path, {"tests/example.py": source})


def test_compiled_programs_and_kernel_modules_are_refused_whatever_their_name(checker, tmp_path: Path) -> None:
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools/helper").write_bytes(b"\x7fELF\x01\x01\x01" + bytes(57))
    (tmp_path / "wlan.ko").write_bytes(b"not even an ELF")
    (tmp_path / "notes.txt").write_text("plain text\n", encoding="utf-8")
    failures = checker._check_tracked_payloads(
        [Path("tools/helper"), Path("wlan.ko"), Path("notes.txt")], tmp_path)
    assert failures == [
        "compiled program must not be tracked: tools/helper",
        "forbidden binary/archive/payload must not be tracked: wlan.ko",
    ]
