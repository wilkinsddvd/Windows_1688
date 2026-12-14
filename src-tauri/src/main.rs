#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]
use std::{io::{BufRead, BufReader, Write}, process::{Child, ChildStdin, Command, Stdio}, sync::Mutex};
use tauri::{AppHandle, Emitter, Manager, State};
struct Collector(Mutex<Option<(Child, ChildStdin)>>);
fn collector_path(app: &AppHandle) -> Result<std::path::PathBuf, String> {
    #[cfg(windows)] { return Ok(app.path().resolve("1688-collector.exe", tauri::path::BaseDirectory::Resource).map_err(|e| e.to_string())?); }
    #[cfg(not(windows))] { Ok(app.path().resolve("collector/sourcing_collector.py", tauri::path::BaseDirectory::Resource).map_err(|e| e.to_string())?) }
}
#[tauri::command]
fn start_collector(app: AppHandle, state: State<Collector>, keyword: String, pages: u32, token: String, category_id: Option<i64>, category_name: Option<String>) -> Result<String,String> {
    let mut slot=state.0.lock().map_err(|e|e.to_string())?;
    if let Some((child,_))=slot.as_mut() { if child.try_wait().map_err(|e|e.to_string())?.is_none(){return Err("采集器已在运行".into())} }
    *slot=None;
    let path=collector_path(&app)?;
    #[cfg(windows)] let mut cmd=Command::new(path);
    #[cfg(not(windows))] let mut cmd={let mut c=Command::new("python3");c.arg(path);c};
    let mut child=cmd.stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::null()).spawn().map_err(|e|format!("启动采集器失败：{e}"))?;
    let stdin=child.stdin.take().ok_or("采集器标准输入不可用")?;
    let stdout=child.stdout.take().ok_or("采集器标准输出不可用")?;
    let handle=app.clone();
    std::thread::spawn(move||{for line in BufReader::new(stdout).lines().flatten(){if let Ok(value)=serde_json::from_str::<serde_json::Value>(&line){let _=handle.emit("collector-event",value);}}});
    *slot=Some((child,stdin));
    let msg=serde_json::json!({"action":"collect","keyword":keyword,"pages":pages,"token":token,"category_id":category_id,"category_name":category_name}).to_string()+"\n";
    slot.as_mut().unwrap().1.write_all(msg.as_bytes()).map_err(|e|e.to_string())?;
    Ok("采集任务已发送".into())
}
#[tauri::command]
fn start_login(state:State<Collector>)->Result<(),String>{let mut s=state.0.lock().map_err(|e|e.to_string())?;let (_,stdin)=s.as_mut().ok_or("请先启动采集器")?;stdin.write_all(b"{\"action\":\"start_login\"}\n").map_err(|e|e.to_string())}
#[tauri::command]
fn stop_collector(state:State<Collector>)->Result<(),String>{let mut s=state.0.lock().map_err(|e|e.to_string())?;if let Some((mut child,mut stdin))=s.take(){let _=stdin.write_all(b"{\"action\":\"stop\"}\n");let _=child.kill();}Ok(())}
fn main(){tauri::Builder::default().manage(Collector(Mutex::new(None))).invoke_handler(tauri::generate_handler![start_collector,start_login,stop_collector]).plugin(tauri_plugin_shell::init()).run(tauri::generate_context!()).expect("error while running tauri application");}
