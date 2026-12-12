"""Tests for patches/apply-wasm-patches.py.

The patch script is run on every `pixi run build-pyqt` and again by
scripts/generate-patches.sh, both against source trees that may already be
patched, so every step must be idempotent.

These tests use the real sources that `pixi run build` downloads into
build/sources/ and are skipped when those are missing.

Run with: pixi run test-patches
"""

import filecmp
import re
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PATCH_SCRIPT = ROOT / "patches" / "apply-wasm-patches.py"
SOURCES = ROOT / "build" / "sources"


def _build_sh_var(name: str) -> str:
    text = (ROOT / "build.sh").read_text()
    m = re.search(rf'^{name}="([^"]+)"', text, re.M)
    assert m, f"{name} not found in build.sh"
    return m.group(1)


PYQT6_VERSION = _build_sh_var("PYQT6_VERSION")
PYQT6_TARBALL = SOURCES / f"pyqt6-{PYQT6_VERSION}.tar.gz"
PYODIDE_REPO = SOURCES / "pyodide"


def _run_patch_script(*args) -> str:
    result = subprocess.run(
        [sys.executable, str(PATCH_SCRIPT), *map(str, args)],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise AssertionError(
            f"patch script failed ({result.returncode}):\n"
            f"{result.stdout}\n{result.stderr}"
        )
    return result.stdout


def _extract_pyqt6(dest: Path) -> Path:
    with tarfile.open(PYQT6_TARBALL) as tf:
        tf.extractall(dest, filter="data")
    (src,) = [p for p in dest.iterdir() if p.is_dir()]
    return src


def _diff_trees(a: Path, b: Path) -> list[str]:
    """Return relative paths of files that differ between two trees."""
    diffs = []

    def walk(cmp: filecmp.dircmp, rel: Path):
        for name in cmp.diff_files + cmp.left_only + cmp.right_only:
            diffs.append(str(rel / name))
        for name, sub in cmp.subdirs.items():
            walk(sub, rel / name)

    walk(filecmp.dircmp(a, b), Path())
    return sorted(diffs)


@unittest.skipUnless(PYQT6_TARBALL.exists(), f"{PYQT6_TARBALL} not downloaded")
class PyQt6PatchTests(unittest.TestCase):
    def test_patching_twice_equals_patching_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            once = _extract_pyqt6(Path(tmp) / "once")
            twice = _extract_pyqt6(Path(tmp) / "twice")

            _run_patch_script(once)
            _run_patch_script(twice)
            _run_patch_script(twice)

            self.assertEqual(_diff_trees(once, twice), [])

    def test_no_warnings_on_clean_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = _extract_pyqt6(Path(tmp))
            out = _run_patch_script(src)
            self.assertNotIn("WARNING", out)

    def test_thread_references_guarded(self):
        """QThread is undefined when QtCore is built with -no-feature-thread."""
        with tempfile.TemporaryDirectory() as tmp:
            src = _extract_pyqt6(Path(tmp))
            _run_patch_script(src)
            qrhi = (src / "sip" / "QtGui" / "qrhi.sip").read_text()
            self.assertIn(
                "%If (PyQt_Thread)\n    QThread *thread() const;\n%End\n", qrhi
            )


@unittest.skipUnless(
    (PYODIDE_REPO / ".git").exists(), f"{PYODIDE_REPO} not cloned"
)
class PyodidePatchTests(unittest.TestCase):
    FILES = ["src/core/main.c", "Makefile.envs"]

    def _clean_pyodide(self, dest: Path) -> Path:
        """Write the unpatched (git HEAD) versions of the patched files."""
        for f in self.FILES:
            content = subprocess.run(
                ["git", "-C", str(PYODIDE_REPO), "show", f"HEAD:{f}"],
                capture_output=True,
                text=True,
                check=True,
            ).stdout
            (dest / f).parent.mkdir(parents=True, exist_ok=True)
            (dest / f).write_text(content)
        return dest

    def test_main_c_registers_pyqt6(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._clean_pyodide(Path(tmp) / "pyodide")
            _run_patch_script("--pyodide", repo, "--build-dir", Path(tmp))
            main_c = (repo / "src" / "core" / "main.c").read_text()

            self.assertEqual(main_c.count("static void register_pyqt6_modules"), 1)
            # Registration must happen before Python is initialized
            call = main_c.index("  register_pyqt6_modules();")
            self.assertLess(call, main_c.index("initialize_python(argc, argv);"))
            self.assertGreater(
                call,
                main_c.index(
                    'PyImport_AppendInittab("_pyodide_core", PyInit__pyodide_core);'
                ),
            )
            # No hardcoded Python version in the PyQt6 package __file__
            self.assertNotRegex(main_c, r"/lib/python3\.\d+/PyQt6")

    def test_patching_twice_equals_patching_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            once = self._clean_pyodide(Path(tmp) / "once")
            twice = self._clean_pyodide(Path(tmp) / "twice")
            build_dir = Path(tmp) / "build"

            _run_patch_script("--pyodide", once, "--build-dir", build_dir)
            _run_patch_script("--pyodide", twice, "--build-dir", build_dir)
            _run_patch_script("--pyodide", twice, "--build-dir", build_dir)

            self.assertEqual(_diff_trees(once, twice), [])


if __name__ == "__main__":
    unittest.main()
