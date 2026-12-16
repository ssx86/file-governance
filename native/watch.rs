//! Bounded, loss-aware Win32 observation. Only read metadata after coalescing notifications.
use crate::{disk, now};
use serde::{Deserialize, Serialize};
use std::{
    collections::{HashMap, VecDeque},
    path::Path,
    ptr,
    sync::{
        Arc,
        atomic::{AtomicU64, Ordering},
        mpsc::{self, SyncSender},
    },
    thread,
    time::{Duration, Instant},
};
use windows_sys::Win32::{
    Foundation::*,
    Storage::FileSystem::*,
    System::{IO::*, Threading::*},
};

#[derive(Serialize, Deserialize, Clone, Debug)]
pub struct Event {
    pub ts: u64,
    pub path: String,
    pub kind: String,
    pub size: Option<u64>,
    pub delta: Option<i64>,
    pub source: String,
}
pub fn category(p: &str) -> &'static str {
    let p = format!("\\{}\\", p.to_lowercase());
    for (pattern, name) in [
        ("\\node_modules\\", "Node 依赖"),
        ("\\.pnpm-store\\", "pnpm 仓库"),
        ("\\go-build\\", "Go 编译缓存"),
        ("\\.cargo\\", "Rust 工具链"),
        ("\\target\\", "编译产物"),
        ("\\.venv\\", "Python 环境"),
        ("\\site-packages\\", "Python 依赖"),
        ("\\.codex\\worktrees\\", "Codex 工作树"),
        ("\\.codex\\", "Codex 数据"),
        ("\\.work\\", "项目工作目录"),
        ("\\dist\\", "构建目录"),
        ("\\build\\", "构建目录"),
        ("\\steamapps\\", "Steam 游戏"),
        ("\\downloads\\", "下载目录"),
        ("\\.git\\", "Git 仓库"),
        ("\\cache\\", "缓存线索"),
        ("\\temp\\", "临时目录"),
        ("\\logs\\", "日志目录"),
    ] {
        if p.contains(pattern) {
            return name;
        }
    }
    match Path::new(p.trim_end_matches('\\'))
        .extension()
        .and_then(|v| v.to_str())
        .unwrap_or("")
    {
        "vhdx" | "vdi" | "vmdk" => "虚拟磁盘",
        "onnx" | "safetensors" | "pt" | "gguf" => "模型文件",
        "msi" | "exe" => "应用程序",
        "log" => "日志",
        "mp4" | "mkv" | "avi" => "视频",
        "zip" | "7z" | "rar" => "压缩包",
        _ => "文件活动",
    }
}
pub struct Feed {
    pub events: VecDeque<Event>,
    pub seen: u64,
    pub gaps: Arc<AtomicU64>,
    pub active: bool,
    pub since: u64,
}
impl Default for Feed {
    fn default() -> Self {
        Self {
            events: VecDeque::new(),
            seen: 0,
            gaps: Arc::new(AtomicU64::new(0)),
            active: false,
            since: now(),
        }
    }
}
pub type Shared = Arc<std::sync::Mutex<Feed>>;
fn pump(
    root: &str,
    tx: SyncSender<(String, u32)>,
    gaps: &AtomicU64,
    live: &Shared,
    stop: &std::sync::atomic::AtomicBool,
) -> std::io::Result<()> {
    let h = disk::dir(Path::new(root), true)?;
    let mut buf = [0u32; 16384];
    let mut ov = OVERLAPPED::default();
    let event = disk::Handle(unsafe { CreateEventW(ptr::null(), 1, 0, ptr::null()) });
    if event.0.is_null() {
        return Err(std::io::Error::last_os_error());
    }
    ov.hEvent = event.0;
    let filter = FILE_NOTIFY_CHANGE_FILE_NAME
        | FILE_NOTIFY_CHANGE_DIR_NAME
        | FILE_NOTIFY_CHANGE_SIZE
        | FILE_NOTIFY_CHANGE_LAST_WRITE;
    let exclude = crate::data();
    let outside = exclude.parent().unwrap();
    while !stop.load(Ordering::Relaxed) {
        let mut n = 0;
        let res = unsafe {
            ResetEvent(event.0);
            ReadDirectoryChangesW(
                h.0,
                buf.as_mut_ptr().cast(),
                65536,
                1,
                filter,
                ptr::null_mut(),
                &mut ov,
                None,
            )
        };
        if res == 0 {
            return Err(std::io::Error::last_os_error());
        }
        live.lock().unwrap().active = true;
        while unsafe { WaitForSingleObject(event.0, 500) } == WAIT_TIMEOUT {
            if stop.load(Ordering::Relaxed) {
                unsafe {
                    CancelIoEx(h.0, &ov);
                    GetOverlappedResult(h.0, &ov, &mut n, 1);
                }
                return Ok(());
            }
        }
        if unsafe { GetOverlappedResult(h.0, &ov, &mut n, 1) } == 0 {
            return Err(std::io::Error::last_os_error());
        }
        if n == 0 {
            gaps.fetch_add(1, Ordering::Relaxed);
            continue;
        }
        let mut i = 0;
        while i + 3 <= n as usize / 4 {
            let len = buf[i + 2] as usize;
            if (i + 3) * 4 + len > n as usize || !len.is_multiple_of(2) {
                gaps.fetch_add(1, Ordering::Relaxed);
                break;
            }
            let path = String::from_utf16_lossy(unsafe {
                std::slice::from_raw_parts(buf.as_ptr().add(i + 3).cast(), len / 2)
            });
            let full = Path::new(root).join(&path);
            if !disk::excluded(&full, outside) && tx.try_send((path, buf[i + 1])).is_err() {
                gaps.fetch_add(1, Ordering::Relaxed);
            }
            if buf[i] == 0 {
                break;
            }
            i += buf[i] as usize / 4;
        }
    }
    Ok(())
}
pub fn start(root: String, live: Shared, stop: Arc<std::sync::atomic::AtomicBool>) {
    let (tx, rx) = mpsc::sync_channel(8192);
    let monitor = live.clone();
    let path = root.clone();
    let done = stop.clone();
    thread::spawn(move || {
        let gaps = monitor.lock().unwrap().gaps.clone();
        while !done.load(Ordering::Relaxed) {
            if pump(&path, tx.clone(), &gaps, &monitor, &done).is_err() {
                gaps.fetch_add(1, Ordering::Relaxed);
                monitor.lock().unwrap().active = false;
                thread::sleep(Duration::from_secs(15))
            }
        }
    });
    thread::spawn(move || {
        let mut sizes = HashMap::<String, u64>::new();
        while !stop.load(Ordering::Relaxed) {
            let Ok((p, kind)) = rx.recv_timeout(Duration::from_secs(1)) else {
                continue;
            };
            let mut block = HashMap::from([(p, kind)]);
            let start = Instant::now();
            while start.elapsed() < Duration::from_millis(350) && block.len() < 2048 {
                if let Ok((p, k)) = rx.recv_timeout(Duration::from_millis(40)) {
                    let action = block.entry(p).or_insert(k);
                    if !(*action == 1 && k == 3) {
                        *action = k;
                    }
                }
            }
            for (path, k) in block {
                let removed = k == 2 || k == 4;
                let size = if removed {
                    None
                } else {
                    let Ok(meta) = Path::new(&root).join(&path).symlink_metadata() else {
                        continue;
                    };
                    if !meta.is_file() || meta.file_type().is_symlink() {
                        continue;
                    }
                    Some(meta.len())
                };
                let before = sizes.remove(&path);
                let delta = match (k, before, size) {
                    (1, None, Some(a)) => Some(a as i64),
                    (2, Some(a), _) => Some(-(a as i64)),
                    (3, Some(a), Some(b)) => Some(b as i64 - a as i64),
                    _ => None,
                };
                if sizes.len() > 32000 {
                    sizes.clear()
                }
                if let Some(s) = size {
                    sizes.insert(path.clone(), s);
                }
                let e = Event {
                    ts: now(),
                    source: category(&path).into(),
                    path,
                    size,
                    delta,
                    kind: match k {
                        1 => "新增",
                        2 => "移除",
                        4 => "移出",
                        5 => "移入",
                        _ => "修改",
                    }
                    .into(),
                };
                let mut f = live.lock().unwrap();
                f.seen += 1;
                f.events.push_front(e);
                f.events.truncate(512);
            }
        }
    });
}
