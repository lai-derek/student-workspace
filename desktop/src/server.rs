//! Starting and stopping the bundled Python server.
//!
//! The shell runs `python\python.exe -I -B -X utf8 -m student_workspace.cli serve <workspace> --app`
//! with no console window, inside a job object that ends Python if the shell dies. The server
//! prints one line on stdout: READY with its port and a per-launch token, or ERROR with what
//! failed. The token is read only here and is never logged or passed on a command line.

use serde::Deserialize;
use std::fs::{self, File};
use std::io::{self, BufRead, BufReader, Read, Write};
use std::net::{Ipv4Addr, SocketAddrV4, TcpStream};
use std::os::windows::io::AsRawHandle;
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::time::{Duration, Instant};

const READY: &str = "STUDENT-WORKSPACE-READY";
const FAILED: &str = "STUDENT-WORKSPACE-ERROR";
const CREATE_NO_WINDOW: u32 = 0x0800_0000;
/// The server finishes requests in progress for up to 30 s; this adds a margin.
const STOP_WAIT: Duration = Duration::from_secs(35);
const LOG_TAIL_LINES: usize = 20;

/// Isolated from the user's environment and site-packages, no bytecode written, UTF-8 output.
const PYTHON_FLAGS: [&str; 4] = ["-I", "-B", "-X", "utf8"];

#[derive(Debug, Deserialize, PartialEq, Eq)]
struct Ready {
    port: u16,
    token: String,
}

/// What the server reported instead of starting, or what the shell saw go wrong.
#[derive(Debug, Clone, Deserialize, PartialEq, Eq)]
pub struct Failure {
    /// `newer-data`, `earlier-version`, or `failed`.
    pub kind: String,
    pub message: String,
    /// For newer data: the backup made before that migration, if there is one.
    #[serde(default)]
    pub backup: Option<String>,
}

impl Failure {
    fn failed(message: impl Into<String>) -> Failure {
        Failure {
            kind: "failed".into(),
            message: message.into(),
            backup: None,
        }
    }
}

#[derive(Debug, PartialEq, Eq)]
enum Line {
    Ready(Ready),
    Failed(Failure),
    Other,
}

fn parse_line(line: &str) -> Line {
    let line = line.trim_end();
    if let Some(rest) = line.strip_prefix(READY) {
        if let Ok(ready) = serde_json::from_str(rest.trim()) {
            return Line::Ready(ready);
        }
    } else if let Some(rest) = line.strip_prefix(FAILED) {
        return Line::Failed(
            serde_json::from_str(rest.trim()).unwrap_or_else(|_| Failure::failed(rest.trim())),
        );
    }
    Line::Other
}

/// A launch that didn't produce a server: the failure and the last lines of the server's log.
#[derive(Debug)]
pub struct LaunchError {
    pub failure: Failure,
    pub log_tail: Vec<String>,
}

/// Runs the app's Python with no console window.
pub fn python_command(python: &Path) -> Command {
    let mut command = Command::new(python);
    command.args(PYTHON_FLAGS).creation_flags(CREATE_NO_WINDOW);
    command
}

/// Runs one `student_workspace.cli` command to the end and returns its standard output,
/// or the last lines of its error output.
pub fn run_cli(python: &Path, cwd: &Path, args: &[&std::ffi::OsStr]) -> Result<String, String> {
    let output = python_command(python)
        .args(["-m", "student_workspace.cli"])
        .args(args)
        .current_dir(cwd)
        .stdin(Stdio::null())
        .output()
        .map_err(|error| format!("Couldn't start the app's Python ({}): {error}", python.display()))?;
    if output.status.success() {
        Ok(String::from_utf8_lossy(&output.stdout).into_owned())
    } else {
        let errors = String::from_utf8_lossy(&output.stderr);
        Err(tail(&errors, LOG_TAIL_LINES).join("\n"))
    }
}

/// A running server for one workspace.
pub struct Server {
    child: Child,
    stdin: Option<ChildStdin>,
    _job: Job,
    pub port: u16,
    token: String,
}

/// Starts the server for `workspace` and waits for its ready line. Its error output goes to `log`.
pub fn start(python: &Path, workspace: &Path, cwd: &Path, log: &Path) -> Result<Server, LaunchError> {
    let shell_failure = |message: String| LaunchError {
        failure: Failure::failed(message),
        log_tail: read_tail(log),
    };
    if let Some(folder) = log.parent() {
        let _ = fs::create_dir_all(folder);
    }
    let _ = fs::rename(log, log.with_extension("previous.log"));
    let errors = File::create(log)
        .map_err(|error| shell_failure(format!("Couldn't write the log {}: {error}", log.display())))?;
    let job = Job::new().map_err(|error| shell_failure(format!("Couldn't create a job object: {error}")))?;
    let mut child = python_command(python)
        .args(["-m", "student_workspace.cli", "serve"])
        .arg(workspace)
        .arg("--app")
        .current_dir(cwd)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(errors)
        .spawn()
        .map_err(|error| {
            shell_failure(format!(
                "Couldn't start the app's Python ({}): {error}. Run Setup again to repair the app.",
                python.display()
            ))
        })?;
    if let Err(error) = job.assign(&child) {
        let _ = child.kill();
        return Err(shell_failure(format!("Couldn't create a job object: {error}")));
    }
    let stdin = child.stdin.take();
    let stdout = child.stdout.take().expect("stdout is piped");
    let mut lines = BufReader::new(stdout);
    let mut line = String::new();
    loop {
        line.clear();
        match lines.read_line(&mut line) {
            Ok(0) | Err(_) => {
                let _ = child.wait();
                return Err(shell_failure(
                    "The app's server stopped before it was ready.".to_string(),
                ));
            }
            Ok(_) => match parse_line(&line) {
                Line::Ready(ready) => {
                    // Keep reading so the server never blocks on a full stdout pipe.
                    std::thread::spawn(move || io::copy(&mut lines, &mut io::sink()));
                    return Ok(Server {
                        child,
                        stdin,
                        _job: job,
                        port: ready.port,
                        token: ready.token,
                    });
                }
                Line::Failed(failure) => {
                    let _ = child.wait();
                    return Err(LaunchError {
                        failure,
                        log_tail: read_tail(log),
                    });
                }
                Line::Other => {}
            },
        }
    }
}

/// What the app is doing that closing would interrupt.
#[derive(Debug, Default, Deserialize, PartialEq, Eq)]
pub struct Busy {
    pub busy: bool,
    pub ai_run: bool,
    pub form_filling: bool,
    /// Where the window has text not saved yet, such as "your cover letter".
    #[serde(default)]
    pub unsaved: String,
}

impl Server {
    /// The address that signs the window in and then shows the app.
    pub fn launch_url(&self) -> String {
        format!(
            "http://127.0.0.1:{}/api/session/start?token={}",
            self.port, self.token
        )
    }

    /// Asks the server whether an AI run or form filling is active. Unknown counts as not busy.
    pub fn busy(&self) -> Busy {
        let request = format!(
            "GET /api/app/busy HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nCookie: sw_session_{port}={token}\r\nConnection: close\r\n\r\n",
            port = self.port,
            token = self.token
        );
        get(self.port, &request)
            .and_then(|response| parse_busy(&response))
            .unwrap_or_default()
    }

    /// Closes stdin so the server stops, waits for the requests in progress, then ends what's left.
    pub fn stop(mut self) {
        drop(self.stdin.take());
        let deadline = Instant::now() + STOP_WAIT;
        while Instant::now() < deadline {
            if let Ok(Some(_)) = self.child.try_wait() {
                return;
            }
            std::thread::sleep(Duration::from_millis(100));
        }
        let _ = self.child.kill();
        let _ = self.child.wait();
        // Dropping the job ends any process the server started.
    }
}

fn get(port: u16, request: &str) -> Option<String> {
    let address = SocketAddrV4::new(Ipv4Addr::LOCALHOST, port).into();
    let mut stream = TcpStream::connect_timeout(&address, Duration::from_secs(2)).ok()?;
    stream.set_read_timeout(Some(Duration::from_secs(5))).ok()?;
    stream.write_all(request.as_bytes()).ok()?;
    let mut response = String::new();
    stream.read_to_string(&mut response).ok()?;
    Some(response)
}

fn parse_busy(response: &str) -> Option<Busy> {
    let (head, body) = response.split_once("\r\n\r\n")?;
    let status = head.lines().next()?;
    if status.split_whitespace().nth(1) != Some("200") {
        return None;
    }
    serde_json::from_str(body).ok()
}

fn tail(text: &str, count: usize) -> Vec<String> {
    let lines: Vec<String> = text
        .lines()
        .filter(|line| !line.trim().is_empty())
        .map(str::to_string)
        .collect();
    lines[lines.len().saturating_sub(count)..].to_vec()
}

fn read_tail(log: &Path) -> Vec<String> {
    fs::read(log)
        .map(|bytes| tail(&String::from_utf8_lossy(&bytes), LOG_TAIL_LINES))
        .unwrap_or_default()
}

/// The server's log for this launch.
pub fn log_path(data_folder: &Path) -> PathBuf {
    data_folder.join("logs").join("server.log")
}

/// A Windows job object that ends every process in it when the shell closes or dies.
struct Job(windows_sys::Win32::Foundation::HANDLE);

// The handle is owned by this value and used only through Windows calls that are thread-safe.
unsafe impl Send for Job {}

impl Job {
    fn new() -> io::Result<Job> {
        use windows_sys::Win32::System::JobObjects::{
            CreateJobObjectW, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
            JobObjectExtendedLimitInformation, SetInformationJobObject,
        };
        // SAFETY: both pointers may be null (no security attributes, no name).
        let handle = unsafe { CreateJobObjectW(std::ptr::null(), std::ptr::null()) };
        if handle.is_null() {
            return Err(io::Error::last_os_error());
        }
        let job = Job(handle);
        // SAFETY: a zeroed structure is a valid "no limits" value; one flag is then set.
        let mut limits: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = unsafe { std::mem::zeroed() };
        limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        // SAFETY: the pointer and size describe `limits`, which outlives the call.
        let set = unsafe {
            SetInformationJobObject(
                job.0,
                JobObjectExtendedLimitInformation,
                (&raw const limits).cast(),
                size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
            )
        };
        if set == 0 {
            return Err(io::Error::last_os_error());
        }
        Ok(job)
    }

    fn assign(&self, child: &Child) -> io::Result<()> {
        use windows_sys::Win32::System::JobObjects::AssignProcessToJobObject;
        // SAFETY: both handles are valid for the duration of the call.
        if unsafe { AssignProcessToJobObject(self.0, child.as_raw_handle()) } == 0 {
            return Err(io::Error::last_os_error());
        }
        Ok(())
    }
}

impl Drop for Job {
    fn drop(&mut self) {
        // SAFETY: the handle came from CreateJobObjectW and is closed once.
        unsafe { windows_sys::Win32::Foundation::CloseHandle(self.0) };
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_ready_line_gives_the_port_and_token() {
        assert_eq!(
            parse_line("STUDENT-WORKSPACE-READY {\"port\": 51234, \"token\": \"abc\"}\r\n"),
            Line::Ready(Ready {
                port: 51234,
                token: "abc".into()
            })
        );
        assert_eq!(parse_line("INFO something else"), Line::Other);
        assert_eq!(parse_line("STUDENT-WORKSPACE-READY not json"), Line::Other);
    }

    #[test]
    fn the_error_line_gives_the_kind_and_backup() {
        let line = r#"STUDENT-WORKSPACE-ERROR {"kind": "newer-data", "message": "Needs 0.7.0", "backup": "C:\\W\\b.zip"}"#;
        assert_eq!(
            parse_line(line),
            Line::Failed(Failure {
                kind: "newer-data".into(),
                message: "Needs 0.7.0".into(),
                backup: Some(r"C:\W\b.zip".into())
            })
        );
        assert_eq!(
            parse_line("STUDENT-WORKSPACE-ERROR broken"),
            Line::Failed(Failure::failed("broken"))
        );
    }

    #[test]
    fn busy_is_read_only_from_a_successful_response() {
        let ok = "HTTP/1.1 200 OK\r\ncontent-type: application/json\r\n\r\n{\"busy\":true,\"ai_run\":true,\"form_filling\":false,\"unsaved\":\"your profile\"}";
        assert_eq!(
            parse_busy(ok),
            Some(Busy {
                busy: true,
                ai_run: true,
                form_filling: false,
                unsaved: "your profile".into(),
            })
        );
        assert_eq!(
            parse_busy("HTTP/1.1 401 Unauthorized\r\n\r\n{\"detail\":\"not signed in\"}"),
            None
        );
        assert_eq!(parse_busy("garbage"), None);
    }

    #[test]
    fn the_log_tail_skips_blank_lines() {
        assert_eq!(tail("a\n\nb\nc\n", 2), vec!["b".to_string(), "c".to_string()]);
        assert_eq!(tail("", 5), Vec::<String>::new());
    }

    #[test]
    fn a_missing_python_is_a_readable_launch_error() {
        let folder = std::env::temp_dir().join(format!("sw-server-{}", std::process::id()));
        let log = folder.join("logs").join("server.log");
        let error = start(&folder.join("python.exe"), &folder, &std::env::temp_dir(), &log)
            .err()
            .expect("no Python there");
        assert_eq!(error.failure.kind, "failed");
        assert!(error.failure.message.contains("Run Setup again"));
        fs::remove_dir_all(&folder).unwrap();
    }
}
