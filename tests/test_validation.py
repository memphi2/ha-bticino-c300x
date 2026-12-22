"""Keep the local validation gate complete without repeating the test suite."""

import json
from types import SimpleNamespace

import pytest

from scripts import check_coverage, check_validate


@pytest.mark.parametrize("pytest_result", [0, 1, 2])
def test_validation_runs_pytest_once_with_coverage(monkeypatch, pytest_result):
    commands = []
    steps = []

    def run(command, **kwargs):
        commands.append(command)
        _write_report(command, _covered_modules())
        return SimpleNamespace(returncode=pytest_result)

    def run_step(step):
        steps.append(step.name)
        if "scripts/check_coverage.py" in step.command:
            return check_coverage.main()
        if "pytest" in step.command:
            return run(step.command).returncode
        return 0

    monkeypatch.setattr(check_validate, "_run_step", run_step)
    monkeypatch.setattr(check_coverage.subprocess, "run", run)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)

    assert check_validate.main() == pytest_result
    assert len(commands) == 1
    command = list(commands[0])
    assert command[:3] == [check_validate.sys.executable, "-m", "pytest"]
    assert "--numprocesses=logical" in command
    assert "--dist=worksteal" in command
    assert "--cov=custom_components/bticino_c300x" in command
    assert f"--cov-fail-under={check_coverage.MINIMUM_COVERAGE}" in command
    assert check_coverage.MINIMUM_COVERAGE == 95
    assert ("Python typing ratchet" in steps) is (pytest_result == 0)
    for name in ("TurboJPEG runtime", "Repository checks", "Legal/provenance audit", "Native agent ARMHF stack check", "Quality scale checks", "Ruff"):
        assert name in steps


def _covered_modules(**counts):
    modules = (check_coverage.ROOT / check_coverage.COMPONENT).rglob("*.py")
    files = {
        f"{check_coverage.COMPONENT}/{path.relative_to(check_coverage.ROOT / check_coverage.COMPONENT)}": (10, 10)
        for path in modules
    }
    files.update({f"{check_coverage.COMPONENT}/{name}.py": value for name, value in counts.items()})
    return {
        name: {"summary": {"covered_lines": covered, "num_statements": statements}}
        for name, (covered, statements) in files.items()
        if (covered, statements) != (None, None)
    }


def _write_report(command, files):
    option = next(part for part in command if part.startswith("--cov-report=json:"))
    with open(option.removeprefix("--cov-report=json:"), "w", encoding="utf-8") as out:
        json.dump({"files": files}, out)


@pytest.mark.parametrize(
    ("counts", "problem"),
    [
        ({"camera": (95, 100)}, "camera.py needs more than 95% coverage, has 95/100 lines"),
        ({"camera": (None, None)}, "camera.py needs more than 95% coverage, has no data"),
    ],
)
def test_each_module_needs_its_own_coverage(monkeypatch, tmp_path, counts, problem):
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary.md"))
    monkeypatch.setattr(
        check_coverage.subprocess,
        "run",
        lambda command, **kwargs: _write_report(command, _covered_modules(**counts)) or SimpleNamespace(returncode=0),
    )

    assert check_coverage.main() == 1
    assert check_coverage.module_problems(
        _covered_modules(**counts), sorted(check_coverage.modules())
    ) == [problem]
    summary = (tmp_path / "summary.md").read_text(encoding="utf-8")
    assert "## Home Assistant module coverage" in summary
    assert "| `camera.py` |" in summary


def test_module_floor_counts_above_95_percent_and_skips_listed_modules(monkeypatch):
    files = _covered_modules(camera=(951, 1000), media=(1, 1000), video=(2, 1000))
    monkeypatch.setattr(check_coverage, "BELOW_MODULE_FLOOR", frozenset({"media.py"}))

    assert check_coverage.module_problems(files, ["camera.py", "media.py", "video.py"]) == [
        "video.py needs more than 95% coverage, has 2/1000 lines"
    ]
    assert check_coverage.module_problems(files, ["camera.py"]) == [
        "media.py is listed but does not exist"
    ]


def test_listed_modules_above_the_floor_are_named_without_failing(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary.md"))
    monkeypatch.setattr(check_coverage, "BELOW_MODULE_FLOOR", frozenset({"media.py", "video.py"}))
    files = _covered_modules(media=(951, 1000), video=(2, 1000))
    names = sorted(check_coverage.modules())

    assert check_coverage.listed_above_floor(files, names) == ["media.py"]
    assert check_coverage.module_problems(files, names) == []
    check_coverage.write_summary(files, names)

    summary = (tmp_path / "summary.md").read_text(encoding="utf-8")
    assert summary == capsys.readouterr().out
    above = summary.split("Listed in BELOW_MODULE_FLOOR but above 95% now: 1.", 1)[1]
    assert "| `media.py` | 951/1000 lines |" in above
    assert "video.py" not in above


def test_validation_fails_before_suite_on_missing_turbojpeg(monkeypatch):
    steps = []

    def run_step(step):
        steps.append(step)
        return 1

    monkeypatch.setattr(check_validate, "_run_step", run_step)
    assert check_validate.main() == 1
    assert len(steps) == 1
    assert steps[0].command == (check_validate.sys.executable, "scripts/check_turbojpeg.py")


def test_armhf_checks_compile_on_every_cpu(monkeypatch, tmp_path):
    (tmp_path / "lib").mkdir()
    monkeypatch.setenv("C300X_DEVICE_SYSROOT", str(tmp_path))
    steps = []

    def run_step(step):
        steps.append(step)
        return 0

    monkeypatch.setattr(check_validate, "_run_step", run_step)
    monkeypatch.setattr(check_coverage, "main", lambda: 0)
    assert check_validate.main() == 0
    make = [step.command for step in steps if step.command[0] == "make"]
    jobs = f"-j{check_validate.os.cpu_count() or 1}"
    assert jobs == check_validate.MAKE_JOBS
    assert make == [
        ("make", "-C", "native_agent", "armhf-stack-check", jobs),
    ]


def test_validation_does_not_inherit_target_libraries(monkeypatch, tmp_path):
    names = ("C300X_DEVICE_SYSROOT", "C300X_ABI_SYSROOTS")
    for name in names:
        monkeypatch.setenv(name, str(tmp_path))

    def capture(command, *, cwd, env, check):
        assert not set(names).intersection(env)
        return check_validate.subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(check_validate.subprocess, "run", capture)
    assert check_validate._run_step(check_validate.ValidationStep("build", ("make",))) == 0
