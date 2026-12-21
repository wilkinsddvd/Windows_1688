#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]
mod ozon;
use std::{io::{BufRead, BufReader, Write}, process::{Child, ChildStdin, Command, Stdio}, sync::Mutex};
use tauri::{AppHandle, Emitter, Manager, State};
struct Collector(Mutex<Option<(Child, ChildStdin)>>);
fn collector_path(app: &AppHandle) -> Result<std::path::PathBuf, String> {
    #[cfg(windows)] { return Ok(app.path().resolve("1688-collector.exe", tauri::path::BaseDirectory::Resource).map_err(|e| e.to_string())?); }
    #[cfg(not(windows))] { Ok(app.path().resolve("collector/sourcing_collector.py", tauri::path::BaseDirectory::Resource).map_err(|e| e.to_string())?) }
}
fn spawn_collector(app: &AppHandle) -> Result<Child, String> {
    let path=collector_path(app)?;
    #[cfg(windows)] let mut cmd=Command::new(path);
    #[cfg(not(windows))] let mut cmd={
        let check=Command::new("python3").args(["-c","import selenium; print(selenium.__version__)"]).output()
            .map_err(|_| "找不到 python3。请安装 Python 3 后重启桌面端。".to_string())?;
        if !check.status.success() {
            return Err("当前 python3 环境没有 Selenium。请运行 `python3 -m pip install selenium==4.29.0`，然后重启桌面端。".into());
        }
        let mut c=Command::new("python3");c.arg("-u").arg(path);c
    };
    #[cfg(windows)] { use std::os::windows::process::CommandExt; cmd.creation_flags(0x08000000); }
    cmd.stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::piped()).spawn().map_err(|e|format!("启动采集器失败：{e}"))
 }
#[cfg(windows)]
fn check_collector(app: &AppHandle) -> Result<(), String> {
    let mut child = spawn_collector(app)?;
    let result = (|| {
        let mut stdout = BufReader::new(child.stdout.take().ok_or("missing stdout")?);
        let (tx, rx) = std::sync::mpsc::channel();
        std::thread::spawn(move || {
            let mut line = String::new();
            let _ = tx.send(stdout.read_line(&mut line).map(|_| line));
        });
        let line = rx.recv_timeout(std::time::Duration::from_secs(20)).map_err(|e| e.to_string())?.map_err(|e| e.to_string())?;
        let event: serde_json::Value = serde_json::from_str(&line).map_err(|e| e.to_string())?;
        if event["event"].as_str() != Some("ready") { return Err("invalid collector handshake".into()); }
        child.stdin.take().ok_or("missing stdin")?.write_all(b"{\"action\":\"shutdown\"}\n").map_err(|e| e.to_string())?;
        let deadline = std::time::Instant::now() + std::time::Duration::from_secs(15);
        loop {
            if let Some(status) = child.try_wait().map_err(|e| e.to_string())? {
                return if status.success() { Ok(()) } else { Err(format!("collector exited: {status}")) };
            }
            if std::time::Instant::now() >= deadline { return Err("collector shutdown timed out".into()); }
            std::thread::sleep(std::time::Duration::from_millis(50));
        }
    })();
    if result.is_err() { let _ = child.kill(); let _ = child.wait(); }
    result
}
fn send_command(app: AppHandle, state: State<Collector>, command: serde_json::Value) -> Result<(), String> {
    let mut slot = state.0.lock().map_err(|e| e.to_string())?;
    if let Some((child, _)) = slot.as_mut() {
        if child.try_wait().map_err(|e| e.to_string())?.is_some() { *slot = None; }
    }
    if slot.is_none() {
        let mut child = spawn_collector(&app)?;
        let stdin = child.stdin.take().ok_or("采集器标准输入不可用")?;
        let stdout = child.stdout.take().ok_or("采集器标准输出不可用")?;
        let stderr = child.stderr.take().ok_or("采集器错误输出不可用")?;
        let error_app=app.clone();
        std::thread::spawn(move || {
            for line in BufReader::new(stderr).lines().map_while(Result::ok) {
                let message=line.trim();
                if !message.is_empty() { let _=error_app.emit("collector-event",serde_json::json!({"event":"collector_error","message":message.chars().take(700).collect::<String>()})); }
            }
        });
        std::thread::spawn(move || {
            for line in BufReader::new(stdout).lines().map_while(Result::ok) {
                if let Ok(value) = serde_json::from_str::<serde_json::Value>(&line) { let _ = app.emit("collector-event", value); }
            }
            let _ = app.emit("collector-event", serde_json::json!({"event":"exited","message":"采集器进程已退出。请查看上方错误信息后重试。"}));
        });
        *slot = Some((child, stdin));
    }
    let (_, stdin) = slot.as_mut().ok_or("采集器未启动")?;
    writeln!(stdin, "{command}").map_err(|e| e.to_string())
}
#[tauri::command]
fn prepare_driver(app: AppHandle, state: State<Collector>) -> Result<(), String> {
    send_command(app, state, serde_json::json!({"action":"prepare_driver"}))
}
#[tauri::command]
fn start_login(app: AppHandle, state: State<Collector>, browser: String) -> Result<(), String> {
    if browser != "edge" { return Err("当前 Windows 版本支持 Microsoft Edge".into()); }
    send_command(app, state, serde_json::json!({"action":"start_login"}))
}
#[tauri::command]
fn start_collector(app: AppHandle, state: State<Collector>, keyword: String, pages: u32, delay: f64, max_items: u32, token: String, category_id: Option<i64>, category_name: Option<String>, offer_id: Option<String>) -> Result<(), String> {
    send_command(app, state, serde_json::json!({"action":"collect","offer_id":offer_id,"keyword":keyword,"pages":pages,"delay":delay,"max_items":max_items,"token":token,"category_id":category_id,"category_name":category_name.unwrap_or_default()}))
}
#[tauri::command]
fn resume_collector(app: AppHandle, state: State<Collector>, token: String) -> Result<(), String> {
    send_command(app, state, serde_json::json!({"action":"resume","token":token}))
}
#[tauri::command]
fn stop_collector(state: State<Collector>) -> Result<(), String> {
    let mut slot = state.0.lock().map_err(|e| e.to_string())?;
    if let Some((_, stdin)) = slot.as_mut() { stdin.write_all(b"{\"action\":\"stop\"}\n").map_err(|e| e.to_string())?; }
    Ok(())
}
#[tauri::command]
#[allow(deprecated)]
fn open_1688_offer(app: AppHandle, offer_id: String) -> Result<(), String> {
    use tauri_plugin_shell::ShellExt;
    if !(5..=20).contains(&offer_id.len()) || offer_id.starts_with('0')
        || !offer_id.bytes().all(|b| b.is_ascii_digit())
    {
        return Err("商品编号无效，无法打开 1688 页面".into());
    }
    app.shell()
        .open(format!("https://detail.1688.com/offer/{offer_id}.html"), None)
        .map_err(|e| format!("无法打开默认浏览器：{e}"))
}
fn main(){tauri::Builder::default().setup(|app| {
    #[cfg(windows)] {
        let args: Vec<_> = std::env::args_os().collect();
        if args.get(1).is_some_and(|arg| arg == "--check-collector") {
            let result = check_collector(app.handle());
            let code = if result.is_ok() { 0 } else { 1 };
            if let Some(report) = args.get(2) {
                let _ = std::fs::write(report, result.err().unwrap_or_else(|| "ready / shutdown OK".into()));
            }
            std::process::exit(code);
        }
    }
    let _ = app;
    Ok(())
}).manage(Collector(Mutex::new(None))).invoke_handler(tauri::generate_handler![prepare_driver,start_collector,resume_collector,start_login,stop_collector,open_1688_offer,ozon::ozon_catalog,ozon::ozon_publish]).plugin(tauri_plugin_shell::init()).run(tauri::generate_context!()).expect("error while running tauri application");}
