// SPDX-License-Identifier: Apache-2.0 OR MIT

//! Blocking on an async client from synchronous code, on one tokio
//! runtime per process.
//!
//! The API-client crates are async, and much of what calls them is
//! not: a `cbspkg` command, a lookup deep in a report. Building a
//! runtime for each call costs a thread pool every time, so a run over
//! many issues would build many; [`runtime`] builds one on first use
//! and keeps it for the rest of the process.

use std::future::Future;
use std::sync::OnceLock;

use tokio::runtime::Runtime;

/// The process's runtime, built on first use. `Err` carries why it
/// could not be built, rendered for a message; asking again gives the
/// same answer rather than trying again.
pub fn runtime() -> Result<&'static Runtime, String> {
    static RUNTIME: OnceLock<Result<Runtime, String>> = OnceLock::new();
    RUNTIME
        .get_or_init(|| Runtime::new().map_err(|e| format!("cannot start a tokio runtime: {e}")))
        .as_ref()
        .map_err(Clone::clone)
}

/// Run `future` to completion on [`runtime`], from synchronous code.
///
/// Call it only outside a runtime: tokio refuses to block a thread
/// that is already driving one, and panics. Async code awaits the
/// future instead.
pub fn block_on<F: Future>(future: F) -> Result<F::Output, String> {
    Ok(runtime()?.block_on(future))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_future_runs_to_completion() {
        let answer = block_on(async {
            tokio::task::yield_now().await;
            41 + 1
        });
        assert_eq!(answer, Ok(42));
    }

    #[test]
    fn every_call_shares_one_runtime() {
        let first = runtime().unwrap() as *const Runtime;
        assert_eq!(block_on(async { 1 }), Ok(1));
        assert_eq!(block_on(async { 2 }), Ok(2));
        assert_eq!(runtime().unwrap() as *const Runtime, first);
    }

    #[test]
    fn spawned_tasks_run_on_it() {
        let joined = block_on(async { tokio::spawn(async { "done" }).await.unwrap() });
        assert_eq!(joined, Ok("done"));
    }
}
