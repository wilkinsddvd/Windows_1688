#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]
use std::{process::{Child,Command,Stdio},sync::Mutex};
use tauri::{Manager,State};
struct Collector(Mutex<Option<Child>>);
#[tauri::command]
fn start_collector(state:State<Collector>, keyword:String, pages:u32)->Result<String,String>{let mut guard=state.0.lock().map_err(|e|e.to_string())?;if guard.is_some(){return Err("采集器已在运行".into())};let child=Command::new(if cfg!(windows){"1688-collector.exe"}else{"python3"}).args(if cfg!(windows){vec!["--keyword",&keyword,"--pages",&pages.to_string()]}else{vec!["src-tauri/collector/sourcing_collector.py","--keyword",&keyword,"--pages",&pages.to_string()]}).stdout(Stdio::piped()).spawn().map_err(|e|e.to_string())?;*guard=Some(child);Ok("采集器已启动".into())}
#[tauri::command]
fn stop_collector(state:State<Collector>)->Result<(),String>{let mut guard=state.0.lock().map_err(|e|e.to_string())?;if let Some(mut c)=guard.take(){c.kill().map_err(|e|e.to_string())?};Ok(())}
fn main(){tauri::Builder::default().manage(Collector(Mutex::new(None))).invoke_handler(tauri::generate_handler![start_collector,stop_collector]).plugin(tauri_plugin_shell::init()).run(tauri::generate_context!()).expect("error while running tauri application");}
