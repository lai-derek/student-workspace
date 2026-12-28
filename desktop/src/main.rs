//! The Student Workspace desktop shell.
//!
//! It does four things: starts the bundled Python server, shows it in one window, keeps one
//! instance, and installs updates the student approves after checking their signature. It never
//! reads or writes workspace files and gives the page no shell commands; workspace logic lives
//! only in Python.

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod server;
mod settings;

use server::{Busy, Failure, LaunchError, Server};
use settings::Settings;
use std::ffi::OsStr;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU16, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, SystemTime, UNIX_EPOCH};
use tauri::menu::{CheckMenuItemBuilder, MenuBuilder, MenuEvent, MenuItemBuilder, SubmenuBuilder};
use tauri::webview::NewWindowResponse;
use tauri::{AppHandle, Manager, Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder, WindowEvent};
use tauri_plugin_dialog::{DialogExt, MessageDialogButtons, MessageDialogKind, MessageDialogResult};
use tauri_plugin_opener::OpenerExt;
use tauri_plugin_updater::UpdaterExt;

const WINDOW: &str = "main";
const TITLE: &str = "Student Workspace";
/// The page that shows progress and errors, with no server behind it. On Windows the app's own
/// pages are served from this address (the window's URL can't be read until it has loaded).
const STATUS_PAGE: &str = "http://tauri.localhost/index.html";

struct Shell {
    /// `%LOCALAPPDATA%\Student Workspace`.
    data: PathBuf,
    python: PathBuf,
    settings: Mutex<Settings>,
    server: Mutex<Option<Server>>,
    /// The running server's port: the only origin besides the app's own pages the window may show.
    port: Arc<AtomicU16>,
    /// A workspace is being opened (a data migration may be running).
    opening: AtomicBool,
    closing: AtomicBool,
    /// Taken while a workspace opens or an update is offered and installed: one at a time.
    exclusive: Arc<AtomicBool>,
}

/// The right to open a workspace or install an update. Only one exists at a time, so an update
/// never ends the app while a workspace is opening (and perhaps migrating), and two opens never
/// overlap.
struct Exclusive(Arc<AtomicBool>);

impl Exclusive {
    fn try_take(flag: &Arc<AtomicBool>) -> Option<Self> {
        flag.compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
            .ok()
            .map(|_| Exclusive(flag.clone()))
    }

    fn wait(flag: &Arc<AtomicBool>) -> Self {
        loop {
            if let Some(taken) = Self::try_take(flag) {
                return taken;
            }
            std::thread::sleep(Duration::from_millis(250));
        }
    }
}

impl Drop for Exclusive {
    fn drop(&mut self) {
        self.0.store(false, Ordering::SeqCst);
    }
}

const STILL_BUSY: &str =
    "Student Workspace is still opening a workspace or installing an update. Try again once that's done.";

impl Shell {
    fn save_settings(&self, change: impl FnOnce(&mut Settings)) {
        let mut settings = self.settings.lock().unwrap();
        change(&mut settings);
        let _ = settings.save(&self.data);
    }
}

fn main() {
    let data = settings::data_folder();
    let shell = Shell {
        settings: Mutex::new(Settings::load(&data)),
        python: python_path(),
        data,
        server: Mutex::new(None),
        port: Arc::new(AtomicU16::new(0)),
        opening: AtomicBool::new(false),
        closing: AtomicBool::new(false),
        exclusive: Arc::new(AtomicBool::new(false)),
    };
    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| focus(app)))
        .plugin(tauri_plugin_dialog::init())
        // The plugin's own click script would cancel each link and call a command the app's page isn't
        // allowed to use, so nothing would open. `open_outside` opens them instead.
        .plugin(
            tauri_plugin_opener::Builder::new()
                .open_js_links_on_click(false)
                .build(),
        )
        .plugin(tauri_plugin_updater::Builder::new().build())
        .manage(shell)
        .setup(|app| {
            create_window(app.handle())?;
            let handle = app.handle().clone();
            let first = Exclusive::try_take(&app.state::<Shell>().exclusive).expect("nothing else runs yet");
            std::thread::spawn(move || open_workspace(&handle, None, &first));
            let handle = app.handle().clone();
            let now = unix_now();
            if app
                .state::<Shell>()
                .settings
                .lock()
                .unwrap()
                .update_check_due(now)
            {
                std::thread::spawn(move || check_for_updates(&handle, false));
            }
            Ok(())
        })
        .on_menu_event(menu_event)
        .run(tauri::generate_context!())
        .expect("Student Workspace couldn't start its window");
}

/// The app's own Python, found next to the program. Development builds may point elsewhere.
fn python_path() -> PathBuf {
    if cfg!(debug_assertions)
        && let Some(python) = std::env::var_os("STUDENT_WORKSPACE_PYTHON")
    {
        return PathBuf::from(python);
    }
    let exe = std::env::current_exe().unwrap_or_default();
    exe.parent()
        .unwrap_or(Path::new("."))
        .join("python")
        .join("python.exe")
}

fn create_window(app: &AppHandle) -> tauri::Result<WebviewWindow> {
    let shell = app.state::<Shell>();
    let automatic = shell.settings.lock().unwrap().check_updates;
    let menu = MenuBuilder::new(app)
        .item(
            &SubmenuBuilder::new(app, "Workspace")
                .item(&MenuItemBuilder::with_id("open-workspace", "Open workspace…").build(app)?)
                .build()?,
        )
        .item(
            &SubmenuBuilder::new(app, "Updates")
                .item(&MenuItemBuilder::with_id("check-updates", "Check for updates").build(app)?)
                .item(
                    &CheckMenuItemBuilder::with_id("auto-updates", "Check for updates automatically")
                        .checked(automatic)
                        .build(app)?,
                )
                .build()?,
        )
        .build()?;
    let port = shell.port.clone();
    let opener = app.clone();
    let new_window_opener = app.clone();
    let window = WebviewWindowBuilder::new(app, WINDOW, WebviewUrl::App("index.html".into()))
        .title(TITLE)
        .inner_size(1280.0, 860.0)
        .min_inner_size(720.0, 520.0)
        .menu(menu)
        .data_directory(shell.data.join("WebView2"))
        // Without this, Windows file drops never reach the page's own drop areas.
        .disable_drag_drop_handler()
        .on_navigation(move |url| match navigation(url, port.load(Ordering::SeqCst)) {
            Navigation::Allow => true,
            Navigation::Outside => {
                open_outside(&opener, url);
                false
            }
            Navigation::Block => false,
        })
        .on_new_window(move |url, _features| {
            if navigation(&url, 0) == Navigation::Outside {
                open_outside(&new_window_opener, &url);
            }
            NewWindowResponse::Deny
        })
        .build()?;
    let app = app.clone();
    window.on_window_event(move |event| {
        if let WindowEvent::CloseRequested { api, .. } = event {
            api.prevent_close();
            let app = app.clone();
            std::thread::spawn(move || close(&app));
        }
    });
    Ok(window)
}

#[derive(Debug, PartialEq, Eq)]
enum Navigation {
    Allow,
    /// Shown in the default browser instead.
    Outside,
    Block,
}

/// The window shows only the app: its own status page and the running server.
fn navigation(url: &Url, port: u16) -> Navigation {
    let host = url.host_str().unwrap_or_default();
    match url.scheme() {
        "tauri" => Navigation::Allow,
        "http" if host == "tauri.localhost" => Navigation::Allow,
        "http" if host == "127.0.0.1" && port != 0 && url.port() == Some(port) => Navigation::Allow,
        "http" | "https" if host == "127.0.0.1" || host == "localhost" => Navigation::Block,
        "http" | "https" | "mailto" => Navigation::Outside,
        _ => Navigation::Block,
    }
}

/// Opens a link in the default browser, on a thread of its own so the window never waits for it.
fn open_outside(app: &AppHandle, url: &Url) {
    let app = app.clone();
    let url = url.to_string();
    std::thread::spawn(move || {
        if let Err(error) = app.opener().open_url(&url, None::<&str>) {
            app.dialog()
                .message(format!(
                    "Windows couldn't open this link in your browser ({error}).\n\n{url}"
                ))
                .title(TITLE)
                .show(|_| {});
        }
    });
}

fn focus(app: &AppHandle) {
    if let Some(window) = app.get_webview_window(WINDOW) {
        let _ = window.unminimize();
        let _ = window.show();
        let _ = window.set_focus();
    }
}

fn menu_event(app: &AppHandle, event: MenuEvent) {
    let app = app.clone();
    match event.id().as_ref() {
        "open-workspace" => {
            std::thread::spawn(move || {
                let Some(exclusive) = Exclusive::try_take(&app.state::<Shell>().exclusive) else {
                    message(&app, MessageDialogKind::Info, STILL_BUSY);
                    return;
                };
                if let Some(workspace) = choose_workspace(&app)
                    && confirm_interrupt(&app, "Switch workspaces")
                {
                    stop_server(&app);
                    open_workspace(&app, Some(workspace), &exclusive);
                }
            });
        }
        "check-updates" => {
            std::thread::spawn(move || check_for_updates(&app, true));
        }
        "auto-updates" => {
            app.state::<Shell>()
                .save_settings(|settings| settings.check_updates = !settings.check_updates);
        }
        _ => {}
    }
}

/// What the status page shows. It's passed in the page's address, so the page needs no commands.
fn show_status(app: &AppHandle, title: &str, detail: &str, lines: &[String], log: Option<&Path>) {
    let mut url = Url::parse(STATUS_PAGE).expect("the status page's address is valid");
    let status = serde_json::json!({
        "title": title,
        "detail": detail,
        "lines": lines,
        "log": log.map(|path| path.display().to_string()),
    });
    url.set_fragment(Some(&encode_component(&status.to_string())));
    if let Some(window) = app.get_webview_window(WINDOW) {
        let _ = window.navigate(url);
    }
}

fn encode_component(text: &str) -> String {
    text.bytes()
        .map(|byte| match byte {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'~' => (byte as char).to_string(),
            _ => format!("%{byte:02X}"),
        })
        .collect()
}

/// Opens `workspace`, or the remembered one, or asks for one; handles launch failures.
fn open_workspace(app: &AppHandle, mut workspace: Option<PathBuf>, _exclusive: &Exclusive) {
    let shell = app.state::<Shell>();
    loop {
        let Some(root) = workspace
            .take()
            .or_else(|| shell.settings.lock().unwrap().workspace.clone())
            .or_else(|| {
                show_status(
                    app,
                    "Welcome to Student Workspace",
                    "Create a workspace or open one you have.",
                    &[],
                    None,
                );
                choose_workspace(app)
            })
        else {
            show_status(
                app,
                "No workspace is open",
                "Use Workspace → Open workspace… to choose one.",
                &[],
                None,
            );
            return;
        };
        show_status(
            app,
            "Opening your workspace…",
            &root.display().to_string(),
            &[],
            None,
        );
        shell.opening.store(true, Ordering::SeqCst);
        let log = server::log_path(&shell.data);
        let launch = server::start(&shell.python, &root, &shell.data, &log);
        shell.opening.store(false, Ordering::SeqCst);
        match launch {
            Ok(server) => {
                if shell.closing.load(Ordering::SeqCst) {
                    server.stop();
                    quit(app);
                    return;
                }
                shell.save_settings(|settings| settings.workspace = Some(root.clone()));
                shell.port.store(server.port, Ordering::SeqCst);
                let url = Url::parse(&server.launch_url()).expect("the launch address is valid");
                *shell.server.lock().unwrap() = Some(server);
                if let Some(window) = app.get_webview_window(WINDOW) {
                    // A navigation the shell starts, not a script in the status page: the status
                    // page is another site (tauri.localhost), so a page-started move would arrive
                    // without the session's SameSite=Strict cookie and the app would answer 401.
                    // The app page keeps Back from returning to the status page (backGuard.ts).
                    let _ = window.navigate(url);
                }
                return;
            }
            Err(_) if shell.closing.load(Ordering::SeqCst) => {
                quit(app);
                return;
            }
            Err(LaunchError { failure, log_tail }) => match failure.kind.as_str() {
                "newer-data" => {
                    if offer_restore(app, &root, &failure) {
                        workspace = Some(root);
                        continue;
                    }
                    show_status(
                        app,
                        "This workspace needs a newer Student Workspace",
                        &failure.message,
                        &[],
                        None,
                    );
                    return;
                }
                "missing-package" => {
                    // A damaged install: repairing the app fixes it, so no backup is offered.
                    show_status(
                        app,
                        "Student Workspace needs to be repaired",
                        &failure.message,
                        &[],
                        None,
                    );
                    return;
                }
                "earlier-version" => {
                    message(app, MessageDialogKind::Warning, &failure.message);
                    forget_workspace(&shell, &root);
                    continue;
                }
                _ => {
                    show_status(
                        app,
                        "Student Workspace couldn't open the workspace",
                        &format!("{}\n\nWorkspace: {}", failure.message, root.display()),
                        &log_tail,
                        Some(&log),
                    );
                    return;
                }
            },
        }
    }
}

fn forget_workspace(shell: &Shell, root: &Path) {
    shell.save_settings(|settings| {
        if settings.workspace.as_deref() == Some(root) {
            settings.workspace = None;
        }
    });
}

/// For a workspace migrated by a newer app: offer the backup made before that migration.
fn offer_restore(app: &AppHandle, root: &Path, failure: &Failure) -> bool {
    let Some(backup) = &failure.backup else {
        message(app, MessageDialogKind::Warning, &failure.message);
        return false;
    };
    let restore = "Restore the backup";
    let text = format!(
        "{}\n\nYou can restore the backup made before that update. Changes made since then will be \
         lost, though a copy of the current workspace is saved first.\n\n{backup}",
        failure.message
    );
    if !ask(app, MessageDialogKind::Warning, &text, restore, "Don't restore") {
        return false;
    }
    let args = [OsStr::new("restore"), root.as_os_str(), OsStr::new(backup)];
    match server::run_cli(&app.state::<Shell>().python, &app.state::<Shell>().data, &args) {
        Ok(_) => true,
        Err(error) => {
            message(
                app,
                MessageDialogKind::Error,
                &format!("The backup couldn't be restored.\n\n{error}"),
            );
            false
        }
    }
}

/// Asks whether to create a workspace or open one, then where. Returns the workspace to open.
fn choose_workspace(app: &AppHandle) -> Option<PathBuf> {
    let (create, open) = ("Create a workspace", "Open a workspace");
    let answer = app
        .dialog()
        .message(
            "Your workspace is a folder that holds your personal files. Create one, or open one you \
             already have.",
        )
        .title(TITLE)
        .buttons(MessageDialogButtons::YesNoCancelCustom(
            create.into(),
            open.into(),
            "Cancel".into(),
        ))
        .blocking_show_with_result();
    match answer {
        MessageDialogResult::Yes => create_workspace(app),
        MessageDialogResult::Custom(label) if label == create => create_workspace(app),
        MessageDialogResult::No => pick_folder(app, "Open a workspace"),
        MessageDialogResult::Custom(label) if label == open => pick_folder(app, "Open a workspace"),
        _ => None,
    }
}

fn pick_folder(app: &AppHandle, title: &str) -> Option<PathBuf> {
    let mut picker = app.dialog().file().set_title(title);
    if let Ok(documents) = app.path().document_dir() {
        picker = picker.set_directory(documents);
    }
    picker.blocking_pick_folder()?.into_path().ok()
}

/// Creates a workspace with `init`, after showing any warning about the folder (Git, OneDrive).
fn create_workspace(app: &AppHandle) -> Option<PathBuf> {
    let shell = app.state::<Shell>();
    let default = app
        .path()
        .document_dir()
        .ok()
        .map(|documents| documents.join("Student Workspace"));
    loop {
        let folder = match &default {
            Some(default)
                if ask(
                    app,
                    MessageDialogKind::Info,
                    &format!("Create your workspace here?\n\n{}", default.display()),
                    "Create here",
                    "Choose another folder…",
                ) =>
            {
                default.clone()
            }
            _ => pick_folder(app, "Choose a folder for your workspace")?,
        };
        let check = [
            OsStr::new("--json"),
            OsStr::new("init"),
            folder.as_os_str(),
            OsStr::new("--warnings-only"),
        ];
        let warnings = server::run_cli(&shell.python, &shell.data, &check)
            .ok()
            .and_then(|output| serde_json::from_str::<serde_json::Value>(&output).ok())
            .and_then(|value| value["warnings"].as_array().cloned())
            .unwrap_or_default();
        let warnings: Vec<&str> = warnings.iter().filter_map(|warning| warning.as_str()).collect();
        if !warnings.is_empty()
            && !ask(
                app,
                MessageDialogKind::Warning,
                &format!("{}\n\n{}", folder.display(), warnings.join("\n\n")),
                "Use this folder anyway",
                "Choose another folder",
            )
        {
            continue;
        }
        return match server::run_cli(
            &shell.python,
            &shell.data,
            &[OsStr::new("init"), folder.as_os_str()],
        ) {
            Ok(_) => Some(folder),
            Err(error) => {
                message(
                    app,
                    MessageDialogKind::Error,
                    &format!("The workspace couldn't be created.\n\n{error}"),
                );
                None
            }
        };
    }
}

fn message(app: &AppHandle, kind: MessageDialogKind, text: &str) {
    app.dialog().message(text).title(TITLE).kind(kind).blocking_show();
}

fn ask(app: &AppHandle, kind: MessageDialogKind, text: &str, yes: &str, no: &str) -> bool {
    app.dialog()
        .message(text)
        .title(TITLE)
        .kind(kind)
        .buttons(MessageDialogButtons::OkCancelCustom(yes.into(), no.into()))
        .blocking_show()
}

/// Asks before interrupting an AI run or form filling, or losing unsaved text. True to go on.
fn confirm_interrupt(app: &AppHandle, action: &str) -> bool {
    let busy = app
        .state::<Shell>()
        .server
        .lock()
        .unwrap()
        .as_ref()
        .map(Server::busy)
        .unwrap_or_default();
    match busy_text(&busy) {
        None => true,
        Some(what) => ask(
            app,
            MessageDialogKind::Warning,
            &format!("{what}\n\n{action} anyway?"),
            &format!("{action} anyway"),
            "Keep working",
        ),
    }
}

fn busy_text(busy: &Busy) -> Option<String> {
    let running = match (busy.ai_run, busy.form_filling) {
        (true, true) => Some("An AI run and form filling are still running and will stop."),
        (true, false) => Some("An AI run is still running and will stop."),
        (false, true) => Some("Form filling is still running and will stop."),
        (false, false) if busy.busy => Some("Something is still running and will stop."),
        _ => None,
    };
    let unsaved = (!busy.unsaved.is_empty())
        .then(|| format!("You have unsaved changes in {}. They will be lost.", busy.unsaved));
    let parts: Vec<String> = running.map(str::to_string).into_iter().chain(unsaved).collect();
    (!parts.is_empty()).then(|| parts.join(" "))
}

/// Stops the server, letting requests in progress finish.
fn stop_server(app: &AppHandle) {
    let shell = app.state::<Shell>();
    let server = shell.server.lock().unwrap().take();
    if let Some(server) = server {
        show_status(app, "Closing…", "Finishing what was in progress.", &[], None);
        shell.port.store(0, Ordering::SeqCst);
        server.stop();
    }
}

/// Ends the app once the server has stopped and everything is saved. Closing the browser view can
/// stall on a busy computer, and a process left behind would keep the app from opening again.
fn quit(app: &AppHandle) {
    app.exit(0);
    std::thread::sleep(Duration::from_secs(2));
    std::process::exit(0);
}

fn close(app: &AppHandle) {
    let shell = app.state::<Shell>();
    if shell.closing.load(Ordering::SeqCst) || !confirm_interrupt(app, "Close") {
        return;
    }
    shell.closing.store(true, Ordering::SeqCst);
    if let Some(window) = app.get_webview_window(WINDOW) {
        let _ = window.hide();
    }
    if shell.opening.load(Ordering::SeqCst) {
        // Opening may be migrating data; the opening thread stops and exits when it's done.
        return;
    }
    stop_server(app);
    quit(app);
}

fn unix_now() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|elapsed| elapsed.as_secs())
        .unwrap_or_default()
}

/// Looks for an update and offers it. Nothing installs until the student chooses Install.
fn check_for_updates(app: &AppHandle, asked: bool) {
    let shell = app.state::<Shell>();
    let current = app.package_info().version.to_string();
    let found = app
        .updater()
        .and_then(|updater| tauri::async_runtime::block_on(updater.check()));
    shell.save_settings(|settings| settings.last_update_check = Some(unix_now()));
    let update = match found {
        Ok(Some(update)) => update,
        Ok(None) => {
            if asked {
                message(
                    app,
                    MessageDialogKind::Info,
                    &format!("Student Workspace {current} is the latest version."),
                );
            }
            return;
        }
        Err(error) => {
            if asked {
                message(
                    app,
                    MessageDialogKind::Error,
                    &format!("Couldn't check for updates.\n\n{error}"),
                );
            }
            return;
        }
    };
    // A workspace that is opening may be migrating its data: the automatic check waits for it, and
    // a check the student asked for says to try again. Nothing else opens until this is done.
    let exclusive = if asked {
        match Exclusive::try_take(&shell.exclusive) {
            Some(taken) => taken,
            None => {
                message(app, MessageDialogKind::Info, STILL_BUSY);
                return;
            }
        }
    } else {
        Exclusive::wait(&shell.exclusive)
    };
    let offer = format!(
        "Student Workspace {} is available. You have {current}.\n\nInstalling closes the app, updates \
         the program and opens it again. Your workspace isn't changed until the new version opens it.",
        update.version
    );
    if !ask(app, MessageDialogKind::Info, &offer, "Install", "Later") {
        return;
    }
    // The download is refused unless its signature matches the public key built into the app.
    let bytes = match tauri::async_runtime::block_on(update.download(|_, _| {}, || {})) {
        Ok(bytes) => bytes,
        Err(error) => {
            message(
                app,
                MessageDialogKind::Error,
                &format!("The update couldn't be downloaded or verified, so nothing was changed.\n\n{error}"),
            );
            return;
        }
    };
    if !confirm_interrupt(app, "Install the update") {
        return;
    }
    shell.closing.store(true, Ordering::SeqCst);
    stop_server(app);
    // On success this starts the installer and ends the app.
    if let Err(error) = update.install(bytes) {
        shell.closing.store(false, Ordering::SeqCst);
        message(
            app,
            MessageDialogKind::Error,
            &format!("The update couldn't start.\n\n{error}"),
        );
        open_workspace(app, None, &exclusive);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn url(text: &str) -> Url {
        Url::parse(text).unwrap()
    }

    #[test]
    fn the_window_shows_only_the_app() {
        assert_eq!(navigation(&url(STATUS_PAGE), 0), Navigation::Allow);
        assert_eq!(
            navigation(&url("http://127.0.0.1:5123/applications"), 5123),
            Navigation::Allow
        );
        assert_eq!(
            navigation(&url("http://127.0.0.1:5124/"), 5123),
            Navigation::Block
        );
        assert_eq!(navigation(&url("http://127.0.0.1:5123/"), 0), Navigation::Block);
        assert_eq!(
            navigation(&url("http://localhost:5123/"), 5123),
            Navigation::Block
        );
        assert_eq!(
            navigation(&url("https://example.org/job"), 5123),
            Navigation::Outside
        );
        assert_eq!(
            navigation(&url("mailto:someone@example.org"), 5123),
            Navigation::Outside
        );
        assert_eq!(
            navigation(&url("https://127.0.0.1:8765/job"), 5123),
            Navigation::Block
        );
        assert_eq!(navigation(&url("https://localhost/"), 5123), Navigation::Block);
        assert_eq!(navigation(&url("file:///C:/Windows/"), 5123), Navigation::Block);
        assert_eq!(navigation(&url("javascript:alert(1)"), 5123), Navigation::Block);
    }

    #[test]
    fn only_one_open_or_update_runs_at_a_time() {
        let flag = Arc::new(AtomicBool::new(false));
        let first = Exclusive::try_take(&flag).expect("free at first");
        assert!(Exclusive::try_take(&flag).is_none(), "a second open must wait");
        drop(first);
        let again = Exclusive::try_take(&flag);
        assert!(again.is_some(), "free again once the first is done");
    }

    #[test]
    fn status_text_is_encoded_for_the_address() {
        assert_eq!(encode_component("a b/é"), "a%20b%2F%C3%A9");
        assert_eq!(encode_component("Az09-_.~"), "Az09-_.~");
    }

    #[test]
    fn closing_names_what_it_would_interrupt() {
        let busy = |ai_run, form_filling| Busy {
            busy: ai_run || form_filling,
            ai_run,
            form_filling,
            unsaved: String::new(),
        };
        assert_eq!(busy_text(&busy(false, false)), None);
        let text = |ai_run, form_filling| busy_text(&busy(ai_run, form_filling)).unwrap();
        assert!(text(true, false).starts_with("An AI run is"));
        assert!(text(false, true).starts_with("Form filling is"));
        assert!(text(true, true).starts_with("An AI run and form filling are"));
        let unsaved = Busy {
            unsaved: "your cover letter".into(),
            ..Busy::default()
        };
        assert_eq!(
            busy_text(&unsaved).unwrap(),
            "You have unsaved changes in your cover letter. They will be lost."
        );
    }
}
