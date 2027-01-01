"""Leaves switched-off features out of the build, and optionally compiles the
vendored delta calculator with Cython.

Every build (OS image, desktop app) goes through ``build_py`` below, which
applies the compile time flags of src/instrument_cluster/features.py.

The delta calculator (core/delta_calculator) ships as vendored pure-Python
source so it can never skew against the interpreter, but its per-frame
math benefits from compilation. The OS image build opts in by setting

    CYTHONIZE_DELTA_CALCULATOR=1

(see instrument-cluster-os: package/python-instrument-cluster.mk, which
also provides host-python-cython): the modules are then compiled with the
image's own toolchain and interpreter — same performance as the old
prebuilt delta-calculator tarball, none of its ABI pinning. Python's
import system prefers the built .so over the .py sitting next to it, and
falls back to source wherever the flag was off (dev machines, tests).

Everything else about the package build is declarative (pyproject.toml).
"""

import os
import re
import sys
from pathlib import Path

from setuptools import setup
from setuptools.command.build_py import build_py as _build_py

PACKAGE = Path("src/instrument_cluster")
FEATURES: dict = {}
exec((PACKAGE / "features.py").read_text(encoding="utf-8"), FEATURES)


class build_py(_build_py):
    """Applies the compile time flags to the built copy, never to the source.

    The value of each flag replaces its name, and Python's compiler drops the
    code behind an ``if False``. Line numbers stay the same. An editable
    install runs the source, where the flags are ordinary values.
    """

    def _left_out(self, module_file) -> bool:
        file = Path(module_file).relative_to(PACKAGE).as_posix()
        return FEATURES["is_left_out"](file)

    def find_package_modules(self, package, package_dir):
        modules = super().find_package_modules(package, package_dir)
        if self.editable_mode:
            return modules
        return [m for m in modules if not self._left_out(m[2])]

    def build_module(self, module, module_file, package):
        # A build directory may hold the result of other flag values.
        self.force = True
        outfile, copied = super().build_module(module, module_file, package)
        if not self.editable_mode and Path(module_file) != PACKAGE / "features.py":
            source = Path(outfile).read_text(encoding="utf-8")
            built = re.sub(
                r"\bfeatures\.(CT_\w+)", lambda m: repr(FEATURES[m[1]]), source
            )
            if built != source:
                Path(outfile).write_text(built, encoding="utf-8")
        return outfile, copied

    def run(self):
        super().run()
        if not self.editable_mode:
            for module_file in PACKAGE.rglob("*.py"):
                if self._left_out(module_file):
                    built = Path(self.build_lib) / module_file.relative_to("src")
                    built.unlink(missing_ok=True)


ext_modules = []
if os.environ.get("CYTHONIZE_DELTA_CALCULATOR") == "1":
    from Cython.Build import cythonize
    from setuptools import Extension

    extra_link_args = []
    if sys.platform.startswith("linux"):
        extra_link_args = ["-Wl,--strip-debug"]

    # Same module set as upstream delta-calculator's setup.py: everything
    # except the pure-NumPy math_lite stand-in.
    _MODULES = ["calculator", "core", "projection", "recorder", "reference"]
    ext_modules = cythonize(
        [
            Extension(
                name=f"instrument_cluster.core.delta_calculator.{mod}",
                sources=[f"src/instrument_cluster/core/delta_calculator/{mod}.py"],
                extra_compile_args=["-O3", "-g0"],
                extra_link_args=extra_link_args,
            )
            for mod in _MODULES
        ],
        compiler_directives={"language_level": "3"},
    )

setup(cmdclass={"build_py": build_py}, ext_modules=ext_modules)
