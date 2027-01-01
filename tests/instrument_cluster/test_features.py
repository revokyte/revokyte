"""The feature flags (features.py), and that a build really leaves out what is
switched off at compile time."""

import ast
import dis
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from instrument_cluster import features

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "src/instrument_cluster"
FLAGS = [name for name in vars(features) if name.startswith(("CT_", "RT_"))]


def test_every_flag_is_on_or_off():
    assert FLAGS
    for name in FLAGS:
        assert isinstance(getattr(features, name), bool), name


def test_what_people_can_use_goes_by_its_plain_name(monkeypatch):
    for name in FLAGS:
        monkeypatch.setattr(features, name, False)
    assert features.available() == []
    monkeypatch.setattr(features, "CT_SHIFT_LIGHTS", True)
    monkeypatch.setattr(features, "RT_ACCEL_TEST", True)
    assert features.available() == ["accel_test", "shift_lights"]


def test_the_code_uses_flags_the_way_the_build_needs_it():
    """The build finds ``features.CT_NAME`` only. A flag imported by its name
    would stay a variable, and its code would stay in the software."""
    used = set()
    for path in SOURCE.rglob("*.py"):
        if path == SOURCE / "features.py":
            continue
        text = path.read_text(encoding="utf-8")
        names = re.findall(r"\b[CR]T_[A-Z0-9_]+\b", text)
        qualified = re.findall(r"\bfeatures\.([CR]T_[A-Z0-9_]+)\b", text)
        assert names == qualified, path
        used.update(names)
    assert used == set(FLAGS)


def test_files_belong_to_a_compile_time_flag():
    for flag, files in features.FILES.items():
        assert flag in FLAGS and flag.startswith("CT_")
        for file in files:
            assert (SOURCE / file).is_file(), file


@pytest.fixture(scope="module", params=[False, True], ids=["off", "on"])
def build(request, tmp_path_factory):
    """The package as it ends up in the software, with every compile time flag
    off or on. Returns (flag value, directory)."""
    tmp = tmp_path_factory.mktemp("build")
    for name in ("setup.py", "pyproject.toml", "README.md", "LICENSE"):
        shutil.copy(ROOT / name, tmp / name)
    shutil.copytree(ROOT / "LICENSES", tmp / "LICENSES")
    shutil.copytree(
        SOURCE,
        tmp / "src/instrument_cluster",
        ignore=shutil.ignore_patterns("__pycache__", "assets"),
    )
    config = tmp / "src/instrument_cluster/features.py"
    config.write_text(
        re.sub(r"(?m)^(CT_\w+) = \w+", rf"\1 = {request.param}", config.read_text())
    )
    subprocess.run(
        [sys.executable, "setup.py", "-q", "build_py", "--build-lib", "out"],
        cwd=tmp,
        check=True,
        env={**os.environ, "SETUPTOOLS_SCM_PRETEND_VERSION": "0"},
    )
    return request.param, tmp / "out/instrument_cluster"


def _without_dropped_code(path: Path) -> ast.Module:
    """The syntax tree without what stands behind an ``if False``."""

    class Drop(ast.NodeTransformer):
        def visit_If(self, node):
            test = node.test.values[0] if isinstance(node.test, ast.BoolOp) else node.test
            if isinstance(test, ast.Constant) and test.value is False:
                return node.orelse
            return self.generic_visit(node)

    return Drop().visit(ast.parse(path.read_text(encoding="utf-8")))


def _used(code) -> set[str]:
    """Every name and text the compiled instructions work with. Not co_names:
    Python lists a name there even when it drops the code that used it."""
    found = {code.co_name}
    for instruction in dis.get_instructions(code):
        if isinstance(instruction.argval, str):
            found.add(instruction.argval)
    for const in code.co_consts:
        if hasattr(const, "co_code"):
            found |= _used(const)
        elif isinstance(const, str):
            found.add(const)
    return found


# What gives a feature away: names and texts only its own code uses.
TRACES = {
    "CT_STATUS_LIGHTS": {
        "Status Lights",
        "STATUS_LIGHTS_TOGGLED",
        "StatusLightsWidget",
        "_sync_status_lights",
        "status_lights_toggle",
    },
    "CT_SHIFT_LIGHTS": {
        "Shift Lights",
        "SHIFT_LIGHTS_TOGGLED",
        "ShiftLightsPlugin",
        "set_shift_lights",
        "shift_lights_toggle",
    },
    "CT_FORZA": {
        "Forza Horizon 6",
        "Fh6DirectReader",
        "LISTENER_CONTINUE_RELEASED",
        "ListenerSetupState",
        "ListenerSetupView",
    },
}


def test_every_compile_time_flag_is_checked_in_a_build():
    assert set(TRACES) == {name for name in FLAGS if name.startswith("CT_")}


def test_a_build_contains_a_compile_time_feature_or_nothing_of_it(build):
    on, out = build
    compiled = {
        path: _used(compile(path.read_text(encoding="utf-8"), str(path), "exec"))
        for path in out.rglob("*.py")
        if path != out / "features.py"
    }
    everything = set().union(*compiled.values())

    for flag, traces in TRACES.items():
        for file in features.FILES[flag]:
            assert (out / file).exists() is on, file
        assert everything & traces == (traces if on else set())

    # No flag is left to decide anything in the finished software.
    assert not {name for name in everything if name.startswith("CT_")}


def test_what_is_left_of_a_build_does_not_import_what_is_gone(build):
    _, out = build
    for path in out.rglob("*.py"):
        package = ["instrument_cluster", *path.relative_to(out).parts[:-1]]
        for node in ast.walk(_without_dropped_code(path)):
            if not isinstance(node, ast.ImportFrom) or not node.level:
                continue
            base = package[: len(package) - node.level + 1]
            module = [*base, *(node.module or "").split(".")]
            target = out.joinpath(*[part for part in module[1:] if part])
            assert target.is_dir() or target.with_suffix(".py").exists(), (
                f"{path.name}:{node.lineno}"
            )
