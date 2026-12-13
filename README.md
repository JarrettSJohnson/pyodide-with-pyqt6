# PyQt6 on Pyodide

Run PyQt6 widgets in the browser via [Pyodide](https://pyodide.org/) and Qt6's WebAssembly support.

![PyQt6 running in the browser](https://img.shields.io/badge/status-proof%20of%20concept-yellow)

## What this is

A build system that compiles Qt6 + PyQt6 to WebAssembly and links them into Pyodide, allowing Python GUI code like this to run in a browser:

```python
from PyQt6.QtWidgets import QApplication, QLabel
app = QApplication([])
label = QLabel("Hello from PyQt6!")
label.show()
```

Qt renders to a `<div>` container element via Emscripten's HTML5 canvas backend.

## Prerequisites

- [pixi](https://pixi.sh/) (package manager)
- ~10 GB disk space (Qt6 source + build artifacts)
- macOS 14+ or Linux (tested on macOS arm64); conda-forge's host Qt 6.12 needs macOS 14

## Quick start

```bash
pixi run build       # full build (~40 min first time)
pixi run test        # smoke test (verify PyQt6 imports)
pixi run serve       # serve on localhost:8080
# open http://localhost:8080/test.html
```

### Individual build phases

```bash
pixi run build-qt      # Phase 1: Qt6 for WASM (~25 min)
pixi run build-pyqt    # Phase 2: SIP + PyQt6 modules (~5 min)
pixi run build-pyodide # Phase 3: Link into Pyodide (~5 min)
pixi run test          # Smoke test (Node.js): PyQt6 imports, micropip loads
pixi run test-patches  # Unit tests: patch script (needs downloaded sources), lockfile script
pixi run package       # Create distributable zip
pixi run clean         # Remove all build artifacts
```

## How it works

```
┌─────────────────────────────────────────────────────┐
│ Browser                                             │
│  ┌───────────────┐  ┌────────────────────────────┐  │
│  │ Pyodide (JS)  │──│ Python 3.14 (WASM)         │  │
│  │               │  │  ├─ PyQt6.QtCore            │  │
│  │               │  │  ├─ PyQt6.QtGui             │  │
│  │               │  │  ├─ PyQt6.QtWidgets         │  │
│  │               │  │  └─ ...                     │  │
│  └───────────────┘  └─────────┬──────────────────┘  │
│                               │                     │
│  ┌────────────────────────────▼──────────────────┐  │
│  │ Qt6 (WASM) ──► <div> container ──► Canvas     │  │
│  └───────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────┘
```

1. **Qt6** is compiled from source to WebAssembly using Emscripten
2. **PyQt6** (SIP-generated C++ bindings) is compiled against the WASM Qt6
3. Everything is **statically linked** into a single Pyodide WASM binary
4. Python modules are registered via `PyImport_AppendInittab` as builtins

All WASM compilation uses **Pyodide's own Emscripten SDK** to ensure ABI compatibility (wasm exceptions, PIC relocations, longjmp mode).

## Browser usage

```html
<div id="qt-container" style="width: 800px; height: 600px;"></div>
<script type="module">
  import { loadPyodide } from "./pyodide/pyodide.mjs";
  const pyodide = await loadPyodide();
  pyodide._module.qtContainerElements = [document.getElementById("qt-container")];
  pyodide.runPython(`
    from PyQt6.QtWidgets import QApplication, QLabel
    app = QApplication([])
    label = QLabel("Hello World!")
    label.show()
  `);
</script>
```

Key points:
- Set `qtContainerElements` on the Pyodide module **before** creating `QApplication`
- Qt renders into the container `<div>` elements
- Don't call `app.exec()` — the browser event loop drives Qt

## Installing packages

[micropip](https://micropip.pyodide.org/) is bundled, so pure-Python packages
can be installed from PyPI. In `console.html`, `import micropip` loads it
automatically; from JavaScript, load it first:

```js
await pyodide.loadPackage("micropip");
await pyodide.runPythonAsync(`
  import micropip
  await micropip.install("six")
`);
```

micropip is the only package listed in `pyodide-lock.json`. The build copies
its wheel and lockfile entry from the official Pyodide release with the same
version (so the Pyodide phase needs access to `cdn.jsdelivr.net`). Pyodide's
prebuilt binary packages such as numpy are not listed, so `micropip.install`
and `loadPackage` cannot get them from the Pyodide distribution.

## Available modules

| Module | Status |
|--------|--------|
| QtCore | Working |
| QtGui | Working |
| QtWidgets | Working |
| QtSvg | Working |
| QtSvgWidgets | Working |
| QtXml | Working |
| sip | Working |

Threading classes (QThread, QMutex, etc.) are excluded — WASM is single-threaded.

## Version matrix

| Component | Version |
|-----------|---------|
| Qt6 | 6.12.1 |
| PyQt6 | 6.12.1 |
| Pyodide | 314.0.8 |
| Python | 3.14.2 |
| Emscripten | 5.0.3 |

Qt 6.12 recommends Emscripten 5.0.5 and refuses to configure with anything
older. Everything here has to use Pyodide's own Emscripten (5.0.3 for 314.x),
so `build.sh` turns that configure error into a warning.

## Project structure

```
├── build.sh                      # Build pipeline (qt → pyqt → pyodide)
├── pixi.toml                     # Host tool dependencies
├── test.html                     # Browser test page (signals/slots demo)
├── .github/workflows/build.yml   # CI: build + test + release
├── tests/
│   ├── test_apply_wasm_patches.py  # Patch script checks (idempotency, anchors)
│   └── test_write_lockfile.py    # Lockfile script checks (offline)
├── scripts/
│   ├── smoke-test.mjs            # Node.js smoke test
│   ├── write-lockfile.py         # Write pyodide-lock.json, bundle micropip
│   ├── generate-patches.sh       # Generate .patch files from clean sources
│   └── apply-patches.sh          # Apply .patch files
├── patches/
│   ├── apply-wasm-patches.py     # WASM patches for PyQt6 + Pyodide
│   ├── qt_plugin_import.cpp      # Qt static plugin registration
│   ├── qt_wasm_stubs.c           # No-op stubs for pthread/idb functions
│   ├── qtimezone_stub.sip        # Minimal QTimeZone for non-timezone builds
│   └── pyqt6_import_hook.py      # PyQt6 namespace import hook
└── build/                        # Build artifacts (gitignored)
    ├── qt6-wasm/                 # Qt6 WASM install
    ├── pyqt6-build/              # PyQt6 module .a libraries
    ├── pyqt6-sip-build/          # PyQt6-sip .a library
    └── sources/                  # Cloned sources (Qt6, Pyodide, PyQt6)
```

## Known limitations

- **No `app.exec()`** — the browser event loop must drive Qt; blocking calls will freeze the page
- **No threads** — Qt is built with `-no-feature-thread`; QThread/QMutex APIs unavailable
- **Single window** — Qt WASM renders to container elements; multi-window requires multiple containers
- **Large binary** - the WASM output is ~37 MB (could be reduced with `-Oz` and dead code stripping)
- **GPL v3** — PyQt6 is GPL-licensed

## CI/CD

Builds run on every push and PR via GitHub Actions. Tagged releases (`v*`) automatically publish a distributable zip.

## Acknowledgments

- [pyodide-with-pyqt5](https://github.com/viur-framework/pyodide-with-pyqt5) by viur-framework — proved this approach works
- [pyodide-recipes#183](https://github.com/pyodide/pyodide-recipes/issues/183) — the issue that inspired this project

## License

Build scripts and patches are MIT. PyQt6 itself is GPL v3.
