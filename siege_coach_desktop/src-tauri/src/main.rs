// Siege Coach desktop shell. All application logic lives in the Python sidecar; this window
// spawns it, waits for the port it publishes, and navigates to it. Killing the sidecar is
// enough for full cleanup: the sidecar holds a kill-on-close Windows job that takes the
// embedded Postgres down with it.

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::fs;
use std::net::TcpStream;
use std::path::PathBuf;
use std::process::{Child, Command};
use std::sync::Mutex;
use std::time::Duration;

use tauri::{Manager, WindowEvent};

struct Sidecar(Mutex<Option<Child>>);

const PROXY_URL: &str = "https://siege-coach-proxy.fly.dev";

fn data_dir() -> PathBuf {
    let base = std::env::var("LOCALAPPDATA").expect("LOCALAPPDATA is always set on Windows");
    PathBuf::from(base).join("SiegeCoach")
}

// resource_dir() comes back in extended-length form (\\?\C:\...), which initdb and
// friends reject; the plain form is equivalent for paths this short.
fn strip_unc(path: PathBuf) -> PathBuf {
    let text = path.to_string_lossy();
    match text.strip_prefix(r"\\?\") {
        Some(rest) => PathBuf::from(rest),
        None => path,
    }
}

fn spawn_sidecar(resource_dir: &PathBuf, version: &str) -> std::io::Result<Child> {
    let exe = resource_dir
        .join("sidecar")
        .join("siege-coach-backend")
        .join("siege-coach-backend.exe");
    let mut cmd = Command::new(exe);
    cmd.env("SIEGE_COACH_PG_BIN", resource_dir.join("postgres").join("bin"))
        .env("SIEGE_COACH_SEED", resource_dir.join("seed").join("siege-coach-seed.tar"))
        .env("SIEGE_COACH_STATIC_DIR", resource_dir.join("frontend"))
        .env("PROXY_URL", PROXY_URL)
        .env("SIEGE_COACH_APP_VERSION", version);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    cmd.spawn()
}

fn read_ready_port(port_file: &PathBuf) -> Option<u16> {
    let text = fs::read_to_string(port_file).ok()?;
    let port: u16 = text.trim().parse().ok()?;
    // The file is written before uvicorn binds; only hand the port over once it accepts.
    TcpStream::connect(("127.0.0.1", port)).ok()?;
    Some(port)
}

// Mirror of the sidecar's winjob.py, one level up: the shell assigns itself to a
// kill-on-close job, so even a crashed or task-killed shell takes the sidecar (and through
// the sidecar's own job, Postgres) down with it. The handle leaks deliberately; the OS
// closing it at process exit is the mechanism.
#[cfg(windows)]
fn assign_self_to_kill_on_close_job() {
    use windows_sys::Win32::System::JobObjects::{
        AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation,
        SetInformationJobObject, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    };
    use windows_sys::Win32::System::Threading::GetCurrentProcess;
    unsafe {
        let job = CreateJobObjectW(std::ptr::null(), std::ptr::null());
        if job.is_null() {
            return;
        }
        let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = std::mem::zeroed();
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        let ok = SetInformationJobObject(
            job,
            JobObjectExtendedLimitInformation,
            &info as *const _ as *const std::ffi::c_void,
            std::mem::size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
        );
        if ok != 0 {
            AssignProcessToJobObject(job, GetCurrentProcess());
        }
    }
}

fn main() {
    #[cfg(windows)]
    assign_self_to_kill_on_close_job();
    tauri::Builder::default()
        .manage(Sidecar(Mutex::new(None)))
        .setup(|app| {
            let resource_dir = strip_unc(app.path().resource_dir()?);
            let version = app.package_info().version.to_string();
            let port_file = data_dir().join("port");
            // A stale file from the previous run would point at a dead port.
            let _ = fs::remove_file(&port_file);

            let child = spawn_sidecar(&resource_dir, &version)?;
            *app.state::<Sidecar>().0.lock().unwrap() = Some(child);

            let window = app
                .get_webview_window("main")
                .expect("main window is declared in tauri.conf.json");
            std::thread::spawn(move || {
                // First run includes initdb plus the seed restore; give it ten minutes.
                for tick in 0..2400u32 {
                    if let Some(port) = read_ready_port(&port_file) {
                        let _ = window.eval(&format!(
                            "window.location.replace('http://127.0.0.1:{port}/')"
                        ));
                        return;
                    }
                    if tick == 40 {
                        let _ = window.eval(
                            "window.__setStatus && window.__setStatus('First run: preparing the local database\\u2026')",
                        );
                    }
                    std::thread::sleep(Duration::from_millis(250));
                }
                let _ = window.eval(
                    "window.__setStatus && window.__setStatus('Siege Coach failed to start. See the logs folder in %LOCALAPPDATA%\\\\SiegeCoach.')",
                );
            });
            Ok(())
        })
        .on_window_event(|window, event| {
            if matches!(event, WindowEvent::Destroyed) {
                if let Some(mut child) = window
                    .app_handle()
                    .state::<Sidecar>()
                    .0
                    .lock()
                    .unwrap()
                    .take()
                {
                    let _ = child.kill();
                }
            }
        })
        .run(tauri::generate_context!())
        .expect("failed to run the Siege Coach shell");
}
