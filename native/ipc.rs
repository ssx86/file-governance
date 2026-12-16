//! The CLI, MCP and desktop share the same user-scoped pipe. No network listener.
use crate::{
    data, disk,
    engine::{self, Engine, Result},
    wide,
};
use serde_json::{Value, json};
use std::{
    fs::{File, OpenOptions},
    io::{BufRead, BufReader, Read, Write},
    os::windows::{
        fs::OpenOptionsExt,
        io::{AsRawHandle, FromRawHandle},
    },
    ptr,
    sync::atomic::Ordering,
    thread,
    time::Duration,
};
use windows_sys::Win32::{
    Foundation::*,
    Security::{Authorization::*, *},
    Storage::FileSystem::*,
    System::Pipes::*,
};
pub fn exe(name: &str) -> std::path::PathBuf {
    std::env::current_exe().unwrap().with_file_name(name)
}
fn name() -> String {
    use std::hash::{DefaultHasher, Hash, Hasher};
    let mut h = DefaultHasher::new();
    data().to_string_lossy().to_lowercase().hash(&mut h);
    std::env::var_os("USERPROFILE").hash(&mut h);
    format!(r"\\.\pipe\FileGovernance.V3.{:016x}", h.finish())
}
pub fn call(op: &str, args: Value) -> Result<Value> {
    let n = name();
    let mut started = false;
    for i in 0..100 {
        match OpenOptions::new()
            .read(true)
            .write(true)
            .security_qos_flags(SECURITY_IDENTIFICATION)
            .open(&n)
        {
            Ok(mut pipe) => {
                let req = json!({"op":op,"args":args}).to_string();
                if req.len() > 256000 {
                    return Err("请求过大".into());
                }
                writeln!(pipe, "{req}").map_err(|e| e.to_string())?;
                let start = std::time::Instant::now();
                loop {
                    let mut avail = 0;
                    if unsafe {
                        PeekNamedPipe(
                            pipe.as_raw_handle(),
                            ptr::null_mut(),
                            0,
                            ptr::null_mut(),
                            &mut avail,
                            ptr::null_mut(),
                        )
                    } == 0
                    {
                        return Err("引擎连接中断".into());
                    }
                    if avail != 0 {
                        break;
                    }
                    if start.elapsed().as_secs() >= 8 {
                        return Err("本机引擎响应超时，稍后会重试".into());
                    }
                    if start.elapsed().as_micros() < 600 {
                        thread::yield_now()
                    } else {
                        thread::sleep(Duration::from_millis(2))
                    }
                }
                let mut reply = String::new();
                BufReader::new(pipe.take(8 << 20))
                    .read_line(&mut reply)
                    .map_err(|e| e.to_string())?;
                let v: Value =
                    serde_json::from_str(&reply).map_err(|_| "引擎未返回有效数据".to_string())?;
                return if let Some(err) = v["error"].as_str() {
                    Err(err.into())
                } else {
                    Ok(v["data"].clone())
                };
            }
            Err(e) if e.raw_os_error() == Some(2) => {
                if op == "shutdown" {
                    return Ok(json!({"stopped":true}));
                }
                if !started || i == 60 {
                    launch("file-governance.exe", "engine")?;
                    started = true;
                }
            }
            Err(e) if e.raw_os_error() == Some(231) => {}
            Err(e) => return Err(format!("连接失败 {e}")),
        }
        thread::sleep(Duration::from_millis(40));
    }
    Err("引擎未就绪，请检查数据目录权限和剩余空间".into())
}
fn listener(first: bool) -> Result<File> {
    // Owner Rights and SYSTEM only. Reject remote pipe clients even with valid credentials.
    unsafe {
        let mut desc = ptr::null_mut();
        if ConvertStringSecurityDescriptorToSecurityDescriptorW(
            wide("D:P(A;;GA;;;OW)(A;;GA;;;SY)").as_ptr(),
            1,
            &mut desc,
            ptr::null_mut(),
        ) == 0
        {
            return Err(std::io::Error::last_os_error().to_string());
        }
        let sa = SECURITY_ATTRIBUTES {
            nLength: size_of::<SECURITY_ATTRIBUTES>() as _,
            lpSecurityDescriptor: desc,
            bInheritHandle: 0,
        };
        let h = CreateNamedPipeW(
            wide(&name()).as_ptr(),
            PIPE_ACCESS_DUPLEX
                | if first {
                    FILE_FLAG_FIRST_PIPE_INSTANCE
                } else {
                    0
                },
            PIPE_REJECT_REMOTE_CLIENTS,
            48,
            65536,
            65536,
            2000,
            &sa,
        );
        let err = std::io::Error::last_os_error();
        LocalFree(desc);
        if h == INVALID_HANDLE_VALUE {
            return Err(err.to_string());
        }
        if ConnectNamedPipe(h, ptr::null_mut()) == 0 && GetLastError() != ERROR_PIPE_CONNECTED {
            let e = std::io::Error::last_os_error();
            CloseHandle(h);
            return Err(e.to_string());
        }
        Ok(File::from_raw_handle(h))
    }
}
pub fn serve() -> Result<()> {
    let d = data();
    let parent = d.parent().ok_or("无效数据路径")?;
    if !parent.is_absolute() || parent.parent().is_none() {
        return Err("请指定独立的数据文件夹".into());
    }
    std::fs::create_dir_all(data()).map_err(|e| e.to_string())?;
    let _lock = OpenOptions::new()
        .create(true)
        .truncate(false)
        .write(true)
        .share_mode(0)
        .open(data().join("engine.lock"))
        .map_err(|e| format!("引擎已运行或目录不可写 {e}"))?;
    engine::init()?;
    let roots = match std::env::var_os("FG_SCOPE") {
        Some(p) => {
            let path = std::path::PathBuf::from(p);
            if !path.is_absolute() || !path.is_dir() {
                return Err("无效测试范围".into());
            }
            vec![path.to_string_lossy().into_owned()]
        }
        None => disk::roots(),
    };
    let eng = Engine::new(roots);
    let owner = eng.clone();
    let svc = thread::spawn(move || {
        let mut first = true;
        while !owner.stop.load(Ordering::Relaxed) {
            let pipe = match listener(first) {
                Ok(p) => p,
                Err(e) => {
                    owner.report(e);
                    if first {
                        owner.stop.store(true, Ordering::Relaxed);
                        break;
                    }
                    thread::sleep(Duration::from_millis(50));
                    continue;
                }
            };
            first = false;
            let eng = owner.clone();
            thread::spawn(move || {
                let mut pipe = BufReader::new(pipe);
                let mut input = String::new();
                if (&mut pipe).take(256016).read_line(&mut input).is_err() {
                    return;
                }
                let Ok(mut q) = serde_json::from_str::<Value>(&input) else {
                    return;
                };
                let a = q["args"].take();
                let op = q["op"].as_str().unwrap_or("");
                let result = crate::api::query(&eng, op, a);
                let reply = match result {
                    Ok(v) => json!({"data":v}),
                    Err(e) => json!({"error":e}),
                };
                let _ = writeln!(pipe.get_mut(), "{reply}");
                if op == "shutdown" {
                    eng.stop.store(true, Ordering::Relaxed);
                }
            });
        }
    });
    let workers = eng.workers();
    while !eng.stop.load(Ordering::Relaxed) {
        thread::sleep(Duration::from_millis(150));
    }
    for w in workers {
        let _ = w.join();
    }
    drop(svc);
    Ok(())
}

pub fn launch(name: &str, mode: &str) -> Result<()> {
    use windows_sys::Win32::System::Threading::*;
    let path = exe(name);
    let program = wide(&path.to_string_lossy());
    let mut args = wide(&format!("\"{}\" {mode}", path.display()));
    let info = STARTUPINFOW {
        cb: size_of::<STARTUPINFOW>() as _,
        ..Default::default()
    };
    let mut pi = PROCESS_INFORMATION::default();
    unsafe {
        if CreateProcessW(
            program.as_ptr(),
            args.as_mut_ptr(),
            ptr::null(),
            ptr::null(),
            0,
            CREATE_NO_WINDOW,
            ptr::null(),
            ptr::null(),
            &info,
            &mut pi,
        ) == 0
        {
            return Err(std::io::Error::last_os_error().to_string());
        }
        CloseHandle(pi.hThread);
        CloseHandle(pi.hProcess);
    }
    Ok(())
}
