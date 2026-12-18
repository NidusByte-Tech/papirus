"""Optional Rust accelerators (#41) and their pure-Python fallbacks.

CI runs this file twice: with the ``pavrelio_native`` module built, and with
``PAVRELIO_NATIVE=0`` (fallbacks only)."""

import random

import pytest

from pavrelio import native

try:
    import pavrelio_native
except ImportError:  # a source install without the Rust module
    pavrelio_native = None

needs_module = pytest.mark.skipif(
    pavrelio_native is None, reason="pavrelio_native is not built (pip install ./native)"
)


def apply(a, b, opcodes):
    """Check that ``opcodes`` is a valid edit script from ``a`` to ``b``; return the share of
    ``a`` kept as equal."""
    rebuilt, i_end, j_end = [], 0, 0
    for tag, i1, i2, j1, j2 in opcodes:
        assert tag in {"equal", "replace", "delete", "insert"}
        assert (i1, j1) == (i_end, j_end), "opcodes must be contiguous"
        if tag == "equal":
            assert a[i1:i2] == b[j1:j2]
        if tag == "delete":
            assert j1 == j2 and i2 > i1
        if tag == "insert":
            assert i1 == i2 and j2 > j1
        rebuilt += b[j1:j2]
        i_end, j_end = i2, j2
    assert (i_end, j_end) == (len(a), len(b))
    assert rebuilt == b
    kept = sum(i2 - i1 for tag, i1, i2, _j1, _j2 in opcodes if tag == "equal")
    return kept / max(1, len(a))


def edited(size: int, seed: int, every: int = 100):
    rng = random.Random(seed)
    a = [int(rng.paretovariate(1.1)) % 2000 for _ in range(size)]
    b = list(a)
    for _ in range(size // every):
        index = rng.randrange(len(b))
        roll = rng.random()
        if roll < 0.4:
            b[index] = rng.randrange(2000)
        elif roll < 0.7:
            del b[index]
        else:
            b.insert(index, rng.randrange(2000))
    return a, b


CASES = [
    ([], []),
    ([1, 2, 3], []),
    ([], [1, 2, 3]),
    ([1, 2, 3], [1, 2, 3]),
    ([1, 2, 3, 4], [1, 3, 4, 5]),
    ([1, 1, 1, 2], [2, 1, 1, 1]),
    ([5] * 50, [5] * 49 + [6]),
]


@pytest.mark.parametrize(("a", "b"), CASES)
def test_edit_scripts_are_valid(a, b):
    apply(a, b, native.diff_opcodes(a, b))


@pytest.mark.parametrize(("a", "b"), CASES)
def test_fallback_edit_scripts_are_valid(monkeypatch, a, b):
    monkeypatch.setenv("PAVRELIO_NATIVE", "0")
    assert not native.available()
    apply(a, b, native.diff_opcodes(a, b))


def test_identical_and_disjoint_sequences():
    assert native.diff_opcodes([1, 2, 3], [1, 2, 3]) == [("equal", 0, 3, 0, 3)]
    assert native.diff_opcodes([1, 2], [3, 4]) == [("replace", 0, 2, 0, 2)]


def test_switch_off(monkeypatch):
    monkeypatch.setenv("PAVRELIO_NATIVE", "0")
    assert native.status() == {"available": False, "version": None}


@needs_module
def test_module_status(monkeypatch):
    monkeypatch.delenv("PAVRELIO_NATIVE", raising=False)
    assert native.status() == {"available": True, "version": pavrelio_native.__version__}


@needs_module
def test_rust_diff_keeps_what_an_exact_diff_keeps(monkeypatch):
    monkeypatch.delenv("PAVRELIO_NATIVE", raising=False)
    a, b = edited(3000, seed=7)
    rust = apply(a, b, native.diff_opcodes(a, b))
    monkeypatch.setenv("PAVRELIO_NATIVE", "0")  # 6 000 words: difflib without autojunk
    exact = apply(a, b, native.diff_opcodes(a, b))
    assert rust >= exact - 0.005


@needs_module
def test_rust_diff_handles_whole_documents_quickly(monkeypatch):
    import time

    monkeypatch.delenv("PAVRELIO_NATIVE", raising=False)
    a, b = edited(200_000, seed=3, every=400)
    started = time.perf_counter()
    kept = apply(a, b, native.diff_opcodes(a, b))
    assert time.perf_counter() - started < 5  # difflib needs minutes here
    assert kept > 0.99


@needs_module
def test_rust_diff_accepts_large_ids_and_rejects_bad_input():
    assert pavrelio_native.diff_opcodes([2**40], [2**40]) == [("equal", 0, 1, 0, 1)]
    with pytest.raises((TypeError, OverflowError)):
        pavrelio_native.diff_opcodes([-1], [1])
    with pytest.raises(TypeError):
        pavrelio_native.diff_opcodes(["a"], [1])


def test_health_reports_the_module(monkeypatch):
    from fastapi.testclient import TestClient

    from pavrelio.app import app

    monkeypatch.delenv("PAVRELIO_NATIVE", raising=False)
    with TestClient(app) as client:
        body = client.get("/api/health").json()
    assert body["native"]["available"] is (pavrelio_native is not None)
