# Validation: desktop shell

Check results for changes to the Tauri shell, as the owner asked for the 1.0.0 rehearsal fixes.

## 2026-12-21: 1.0.0 rehearsal fixes (branch `claude/1.0.0-rehearsal-fixes`)

Change: when the server is ready, the shell loads the app with `location.replace`, so the
"Opening your workspace…" page doesn't stay in the window's history; navigating is the fallback.

| Command | Result |
| --- | --- |
| `cargo fmt --check` | Passed |
| `cargo clippy --all-targets -- -D warnings` | Not run: the cloud Linux machine has no WebKitGTK, so the crate doesn't build there |
| `cargo test` | Not run, for the same reason; adds `the_app_replaces_the_status_page_in_history` |

### Not verified (needs Windows)

- `cargo clippy` and `cargo test` (CI's desktop job runs them).
- After launch, Back, Alt+Left and the mouse back button never return to the status page.
