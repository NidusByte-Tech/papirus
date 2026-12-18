//! Optional Rust accelerators for Pavrelio (#41).
//!
//! The Python package works without this module: every function here has a Python fallback in
//! `pavrelio/native.py`, so a source install without a Rust toolchain still runs.

use std::time::{Duration, Instant};

use pyo3::prelude::*;
use similar::{capture_diff_slices_deadline, Algorithm, DiffOp};

type Opcode = (&'static str, usize, usize, usize, usize);

/// `difflib.SequenceMatcher.get_opcodes()`-style edit script between two sequences of word ids.
///
/// Patience diff (anchored on words that occur once in both texts, Myers in between) runs in
/// roughly O((N + M) D) instead of difflib's quadratic matching, so whole documents are compared
/// exactly instead of with difflib's "autojunk" shortcut. After `timeout` seconds (0: never) the
/// diff stops refining and returns a coarser but still valid script. The GIL is released while
/// the diff runs.
#[pyfunction]
#[pyo3(signature = (a, b, timeout = 10.0))]
fn diff_opcodes(py: Python<'_>, a: Vec<u64>, b: Vec<u64>, timeout: f64) -> Vec<Opcode> {
    let deadline = if timeout > 0.0 && timeout.is_finite() {
        Some(Instant::now() + Duration::from_secs_f64(timeout))
    } else {
        None
    };
    let ops = py.detach(|| capture_diff_slices_deadline(Algorithm::Patience, &a, &b, deadline));
    ops.iter().map(opcode).collect()
}

fn opcode(op: &DiffOp) -> Opcode {
    match *op {
        DiffOp::Equal { old_index, new_index, len } => {
            ("equal", old_index, old_index + len, new_index, new_index + len)
        }
        DiffOp::Delete { old_index, old_len, new_index } => {
            ("delete", old_index, old_index + old_len, new_index, new_index)
        }
        DiffOp::Insert { old_index, new_index, new_len } => {
            ("insert", old_index, old_index, new_index, new_index + new_len)
        }
        DiffOp::Replace { old_index, old_len, new_index, new_len } => {
            ("replace", old_index, old_index + old_len, new_index, new_index + new_len)
        }
    }
}

#[pymodule]
fn pavrelio_native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(diff_opcodes, m)?)?;
    m.add("__version__", env!("CARGO_PKG_VERSION"))?;
    Ok(())
}
