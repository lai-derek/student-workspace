# Validation: desktop shell

Check results for changes to the Tauri shell, as the owner asked for the 1.0.0 rehearsal fixes.

## 2026-12-22: the window opens the workspace again (Stage 1, 3.1)

Change: the shell loads the app with `window.navigate` again, and `replace_location_script` and its
test are gone. The `location.replace` launch of 2026-12-21 (below) ran as a script in the status
page, which is another site (`http://tauri.localhost`), so the redirect from the launch address
arrived without the SameSite=Strict session cookie and the window showed the 401 page. The cookie
and `web/security.py` are unchanged. Back on the app's first page is still held by the frontend
(`frontend/src/shell/backGuard.ts`).

New test: `packages/student-workspace/tests/test_desktop_launch.py` (Windows only, Chrome and
Edge): a status page on `http://tauri.localhost:PORT`, a real `serve --app`, and the launch
address opened as the shell opens it (200, the app) and from a script in the page (401, kept as
the case that must not come back).

| Command | Result |
| --- | --- |
| `cargo fmt --check` | Passed |
| `cargo clippy`, `cargo test` | Not run here (no WebKitGTK on the cloud Linux machine); CI's desktop job runs them |
| `pytest tests/test_desktop_launch.py` | 4 skipped on Linux; runs in Windows CI |

The Windows CI result for `tests/test_desktop_launch.py` is in PR 43's checks.

### Not verified (needs Windows)

- The real window: a development shell with an isolated `LOCALAPPDATA` opening a demo workspace,
  and Back, Alt+Left and the mouse back button never returning to "Opening your workspace…".
  This was not checked from the cloud machine.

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
