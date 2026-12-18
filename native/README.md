# pavrelio-native

Optional Rust accelerators for Pavrelio (roadmap #41), built with [PyO3](https://pyo3.rs) and
[maturin](https://www.maturin.rs) as the Python module `pavrelio_native`.

| Function | Used by | Why |
|---|---|---|
| `diff_opcodes(a, b, timeout=10.0)` | Compare PDFs (`compare_service`) | Word-level patience diff ([`similar`](https://github.com/mitsuhiko/similar)) with `difflib`-style opcodes. `difflib`'s exact matching is quadratic (about 100 s for two 25-page documents), so whole documents are now compared exactly in milliseconds; the GIL is released while it runs. |

The module is **optional**: `src/pavrelio/native.py` falls back to pure Python when it is not
installed (or when `PAVRELIO_NATIVE=0`), so a source install without Rust still works. Release
packages always contain it, and the packaged-app smoke test fails without it.

```bash
uv sync --extra dev --extra native      # or: pip install ./native   (needs a Rust toolchain)
uv run pytest tests/test_native.py
PAVRELIO_NATIVE=0 uv run pytest tests/test_native.py tests/test_compare.py   # fallbacks
```

`NOTICE` lists the licences of the crates linked into the module (all MIT / Apache-2.0); it
ships in the wheel and so appears in the app's licence inventory. Regenerate it after changing
dependencies: `python native/notice.py` (CI runs `--check`).
