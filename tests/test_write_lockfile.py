"""Tests for scripts/write-lockfile.py.

These run offline against a fake upstream Pyodide release in a temp
directory, served to the script as a file:// URL.

Run with: pixi run test-patches
"""

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "write-lockfile.py"

INFO = {
    "arch": "wasm32",
    "platform": "emscripten_5_0_3",
    "python": "3.14.2",
    "abi_version": "2026_0",
}


def _entry(name: str, version: str, data: bytes, depends=()) -> dict:
    return {
        "name": name,
        "version": version,
        "file_name": f"{name}-{version}-py3-none-any.whl",
        "install_dir": "site",
        "sha256": hashlib.sha256(data).hexdigest(),
        "package_type": "package",
        "imports": [name],
        "depends": list(depends),
        "unvendored_tests": False,
        "tool": {},
    }


class WriteLockfileTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.upstream = Path(tmp.name) / "upstream"
        self.dist = Path(tmp.name) / "dist"
        self.upstream.mkdir()
        self.dist.mkdir()

        self.wheels = {
            "micropip": b"micropip wheel",
            "packaging": b"packaging wheel",
            "numpy": b"numpy wheel",
            "needs-packaging": b"needs-packaging wheel",
        }
        self.packages = {
            "micropip": _entry("micropip", "0.11.1", self.wheels["micropip"]),
            "packaging": _entry("packaging", "26.1", self.wheels["packaging"]),
            "numpy": _entry("numpy", "2.4.0", self.wheels["numpy"]),
            "needs-packaging": _entry(
                "needs-packaging",
                "1.0",
                self.wheels["needs-packaging"],
                depends=["packaging"],
            ),
        }
        self._write_upstream(INFO)

    def _write_upstream(self, info: dict) -> None:
        lock = {"info": info, "packages": self.packages}
        (self.upstream / "pyodide-lock.json").write_text(json.dumps(lock))
        for name, entry in self.packages.items():
            (self.upstream / entry["file_name"]).write_bytes(self.wheels[name])

    def _run(self, *extra: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                str(self.dist),
                "--pyodide-version", "314.0.8",
                "--python", INFO["python"],
                "--abi-version", INFO["abi_version"],
                "--platform", INFO["platform"],
                "--upstream-url", self.upstream.as_uri(),
                *extra,
            ],
            capture_output=True,
            text=True,
        )

    def _lock(self) -> dict:
        return json.loads((self.dist / "pyodide-lock.json").read_text())

    def test_bundles_micropip_by_default(self):
        result = self._run()
        self.assertEqual(result.returncode, 0, result.stderr)

        lock = self._lock()
        self.assertEqual(lock["info"], {**INFO, "version": "314.0.8"})
        self.assertEqual(lock["packages"], {"micropip": self.packages["micropip"]})
        wheel = self.dist / self.packages["micropip"]["file_name"]
        self.assertEqual(wheel.read_bytes(), self.wheels["micropip"])
        self.assertEqual(sorted(p.name for p in self.dist.glob("*.whl")), [wheel.name])

    def test_pulls_in_dependencies(self):
        result = self._run("--package", "needs-packaging")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sorted(self._lock()["packages"]), ["needs-packaging", "packaging"])
        self.assertTrue((self.dist / self.packages["packaging"]["file_name"]).is_file())

    def test_replaces_stale_lockfile(self):
        # An earlier build left an empty lockfile behind; it must be rewritten.
        (self.dist / "pyodide-lock.json").write_text(
            json.dumps({"info": {**INFO, "version": "314.0.8"}, "packages": {}})
        )
        result = self._run()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("micropip", self._lock()["packages"])

    def test_reuses_wheel_already_in_dist(self):
        self.assertEqual(self._run().returncode, 0)
        # With the upstream wheel gone, a rerun only works if it skips the download.
        (self.upstream / self.packages["micropip"]["file_name"]).unlink()
        result = self._run()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("already present", result.stdout)

    def test_replaces_corrupt_wheel_in_dist(self):
        wheel = self.dist / self.packages["micropip"]["file_name"]
        wheel.write_bytes(b"truncated")
        result = self._run()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(wheel.read_bytes(), self.wheels["micropip"])

    def test_rejects_hash_mismatch(self):
        (self.upstream / self.packages["micropip"]["file_name"]).write_bytes(b"tampered")
        result = self._run()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("sha256", result.stderr)
        self.assertFalse((self.dist / self.packages["micropip"]["file_name"]).exists())
        self.assertFalse((self.dist / "pyodide-lock.json").exists())

    def test_rejects_incompatible_upstream(self):
        self._write_upstream({**INFO, "abi_version": "2025_0"})
        result = self._run()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("abi_version", result.stderr)
        self.assertFalse((self.dist / "pyodide-lock.json").exists())

    def test_rejects_unknown_package(self):
        result = self._run("--package", "not-a-package")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not-a-package", result.stderr)

    def test_reports_unreachable_upstream(self):
        (self.upstream / "pyodide-lock.json").unlink()
        result = self._run()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("could not fetch", result.stderr)


if __name__ == "__main__":
    unittest.main()
