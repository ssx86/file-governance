#![windows_subsystem = "windows"]
#![allow(clippy::too_many_arguments)]
mod canvas;
use canvas::*;
use governance::{VERSION, ipc, now, pretty, wide};
use serde_json::{Value, json};
use std::{
    cell::RefCell,
    ptr,
    sync::mpsc::{self, Receiver, Sender},
    thread,
    time::Duration,
};
use windows_sys::Win32::{
    Foundation::*,
    Graphics::Gdi::*,
    System::{DataExchange::*, LibraryLoader::GetModuleHandleW, Memory::*},
    UI::{HiDpi::*, Input::KeyboardAndMouse::*, WindowsAndMessaging::*},
};
fn s(v: &Value, key: &str) -> String {
    v[key].as_str().unwrap_or_default().to_string()
}
fn u(v: &Value, key: &str) -> u64 {
    v[key].as_u64().unwrap_or(0)
}
fn sign(n: i64) -> String {
    if n == 0 {
        "无变化".into()
    } else {
        format!(
            "{}{}",
            if n > 0 { "+" } else { "−" },
            pretty(n.unsigned_abs())
        )
    }
}
fn age(t: u64) -> String {
    match now().saturating_sub(t) {
        0..=4 => "刚刚".into(),
        x @ 5..=59 => format!("{x} 秒前"),
        x @ 60..=3599 => format!("{} 分钟前", x / 60),
        x => format!("{} 小时前", x / 3600),
    }
}
fn status(v: &Value) -> &'static str {
    match v["baseline_status"].as_str().unwrap_or("") {
        "completed" => "已完成",
        "running" => "扫描中",
        "paused" => "已暂停",
        "failed" => "异常",
        "cancelled" => "已取消",
        "offline" => "离线",
        _ => "准备中",
    }
}
fn risk(v: &Value) -> (&'static str, u32) {
    match v["risk"]["level"].as_str().unwrap_or("") {
        "critical" => ("紧张", RED),
        "elevated" => ("关注", AMBER),
        _ => ("充足", TEAL),
    }
}
fn arr<'a>(v: &'a Value, key: &str) -> &'a [Value] {
    v[key].as_array().map(|x| x.as_slice()).unwrap_or_default()
}
fn tail(p: &str, n: usize) -> String {
    let len = p.chars().count();
    if len > n {
        format!("…{}", p.chars().skip(len - n).collect::<String>())
    } else {
        p.to_owned()
    }
}
#[derive(Clone, PartialEq)]
enum Action {
    Tab(usize),
    Drive(usize),
    Folder(String),
    Open(String),
    Back,
    Pause(String, bool),
    Scan(String),
    Refresh,
    Mode(bool),
    Copy(String),
    Scroll(i32),
    Review,
    Stop,
}
struct Hit {
    rc: RECT,
    act: Action,
}
impl Hit {
    fn has(&self, x: i32, y: i32) -> bool {
        x >= self.rc.left && x < self.rc.right && y >= self.rc.top && y < self.rc.bottom
    }
}
type Request = (String, String, String);
struct Reply {
    brief: Value,
    detail: Value,
    path: String,
    parent: String,
    error: String,
}
fn backend(rx: Receiver<Request>, tx: Sender<Reply>) {
    let mut root = String::new();
    let mut parent = String::new();
    loop {
        let mut err = String::new();
        match rx.recv_timeout(Duration::from_millis(1800)) {
            Ok((cmd, id, p)) => {
                if !cmd.is_empty()
                    && let Err(e) = ipc::call(&cmd, json!({"root_id":id}))
                {
                    err = e
                }
                if cmd.is_empty() && !id.is_empty() {
                    root = id;
                    parent = p
                }
            }
            Err(mpsc::RecvTimeoutError::Disconnected) => break,
            _ => (),
        }
        let brief = ipc::call("workspace_brief", json!({})).unwrap_or_else(|e| {
            err = e;
            Value::Null
        });
        if (root.is_empty() || !arr(&brief, "volumes").iter().any(|v| v["root_id"] == root))
            && let Some(v) = arr(&brief, "volumes")
                .iter()
                .max_by_key(|x| (x["used_ratio"].as_f64().unwrap_or(0.) * 10000.) as i32)
        {
            root = s(v, "mountpoint")
        }
        let detail = if root.is_empty() || brief.is_null() {
            Value::Null
        } else {
            ipc::call(
                "detail",
                json!({"root_id":root,"relative_path":parent,"limit":80}),
            )
            .unwrap_or_else(|e| {
                err = e;
                Value::Null
            })
        };
        if tx
            .send(Reply {
                brief,
                detail,
                path: root.clone(),
                parent: parent.clone(),
                error: err,
            })
            .is_err()
        {
            break;
        }
    }
}
struct Ui {
    tx: Sender<Request>,
    rx: Receiver<Reply>,
    brief: Value,
    detail: Value,
    root: String,
    parent: String,
    tab: usize,
    offset: usize,
    large: bool,
    error: String,
    hits: Vec<Hit>,
    focus: Option<usize>,
    mouse: (i32, i32),
    scale: f64,
    toast: String,
    until: u64,
    first: usize,
}
impl Ui {
    fn new() -> Self {
        let (tx, cmd) = mpsc::channel();
        let (sender, rx) = mpsc::channel();
        thread::spawn(move || backend(cmd, sender));
        let _ = tx.send((String::new(), String::new(), String::new()));
        Self {
            tx,
            rx,
            brief: Value::Null,
            detail: Value::Null,
            root: String::new(),
            parent: String::new(),
            tab: 0,
            offset: 0,
            large: false,
            error: String::new(),
            hits: vec![],
            focus: None,
            mouse: (-1, -1),
            scale: 1.,
            toast: String::new(),
            until: 0,
            first: 0,
        }
    }
    fn update(&mut self) -> bool {
        let mut changed = false;
        while let Ok(msg) = self.rx.try_recv() {
            changed = true;
            self.error = msg.error;
            if !msg.brief.is_null() {
                self.brief = msg.brief;
            }
            if self.root.is_empty()
                || !arr(&self.brief, "volumes")
                    .iter()
                    .any(|v| v["root_id"] == self.root)
            {
                self.root = msg.path.clone()
            }
            if self.root == msg.path && self.parent == msg.parent && !msg.detail.is_null() {
                self.detail = msg.detail;
            }
        }
        if self.until != 0 && now() >= self.until {
            self.until = 0;
            changed = true
        }
        changed
    }
    fn hit(&mut self, c: &Canvas, rc: RECT, a: Action) -> bool {
        let h = Hit { rc, act: a };
        let hot = h.has(self.mouse.0, self.mouse.1);
        if self.focus == Some(self.hits.len()) {
            c.round(
                rc.left - 2,
                rc.top - 2,
                rc.right - rc.left + 4,
                rc.bottom - rc.top + 4,
                9,
                0x48c6af,
            )
        }
        self.hits.push(h);
        hot
    }
    fn button(
        &mut self,
        c: &mut Canvas,
        x: i32,
        y: i32,
        w: i32,
        name: &str,
        a: Action,
        primary: bool,
    ) {
        let hot = self.hit(c, bounds(x, y, w, 34), a);
        c.round(
            x,
            y,
            w,
            34,
            7,
            if primary {
                if hot { 0x005247 } else { TEAL }
            } else if hot {
                0xcceae4
            } else {
                0xd3dfe1
            },
        );
        if !primary {
            c.round(x + 1, y + 1, w - 2, 32, 6, if hot { MINT } else { WHITE })
        }
        c.text(
            name,
            x + 13,
            y,
            w - 20,
            34,
            14,
            600,
            if primary { WHITE } else { INK },
            false,
        )
    }
    fn send(&mut self, cmd: &str, id: String) {
        let _ = self.tx.send((cmd.into(), id, self.parent.clone()));
    }
    fn notify(&mut self, t: &str) {
        self.toast = t.into();
        self.until = now() + 3
    }
    fn act(&mut self, h: HWND, a: Action) {
        self.focus = None;
        match a {
            Action::Tab(i) => {
                self.tab = i;
                self.offset = 0;
                self.parent.clear();
                self.detail = Value::Null;
                self.send("", self.root.clone())
            }
            Action::Drive(i) => {
                self.root = s(&self.brief["volumes"][i], "mountpoint");
                self.parent.clear();
                self.offset = 0;
                self.detail = Value::Null;
                self.send("", self.root.clone())
            }
            Action::Folder(p) => {
                self.parent = p;
                self.offset = 0;
                self.detail = Value::Null;
                self.send("", self.root.clone())
            }
            Action::Back => self.act(
                h,
                Action::Folder(
                    self.parent
                        .rsplit_once('\\')
                        .map(|v| v.0)
                        .unwrap_or("")
                        .to_string(),
                ),
            ),
            Action::Open(p) => {
                let root = self.root.clone();
                thread::spawn(move || {
                    if let Ok(path) = governance::disk::local(&root, &p)
                        && path.is_dir()
                    {
                        let _ = std::process::Command::new("explorer.exe").arg(path).spawn();
                    } else {
                        unsafe {
                            MessageBoxW(
                                ptr::null_mut(),
                                wide("位置已变化，请重新检查").as_ptr(),
                                wide("File Governance").as_ptr(),
                                MB_OK | MB_ICONWARNING,
                            );
                        }
                    }
                });
            }
            Action::Pause(r, on) => {
                self.send(if on { "resume" } else { "pause" }, r);
                self.notify(if on {
                    "已请求继续扫描"
                } else {
                    "将于当前目录完成后暂停"
                })
            }
            Action::Scan(r) => {
                self.send("collection_start", r);
                self.notify("已请求更新，正在进行的检查将继续")
            }
            Action::Refresh => self.send("", self.root.clone()),
            Action::Mode(b) => {
                self.large = b;
                self.offset = 0
            }
            Action::Scroll(n) => self.offset = self.offset.saturating_add_signed(n as isize),
            Action::Copy(t) => {
                if clipboard(h, &t) {
                    self.notify("已复制到剪贴板")
                } else {
                    self.notify("剪贴板忙，请稍后重试")
                }
            }
            Action::Review => {
                thread::spawn(|| {
                    let title = wide("File Governance · 本机操作许可");
                    let msg = governance::plan::review(|q| unsafe {
                        MessageBoxW(
                            ptr::null_mut(),
                            wide(q).as_ptr(),
                            title.as_ptr(),
                            MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2 | MB_SETFOREGROUND,
                        ) == IDYES
                    })
                    .unwrap_or_else(|e| format!("操作未能确认完成，请核对文件状态。\n{e}"));
                    unsafe {
                        MessageBoxW(
                            ptr::null_mut(),
                            wide(&msg).as_ptr(),
                            title.as_ptr(),
                            MB_OK | MB_SETFOREGROUND,
                        );
                    }
                });
            }
            Action::Stop => {
                let hwnd = h as usize;
                thread::spawn(move || {
                    let _ = ipc::call("shutdown", json!({}));
                    unsafe {
                        PostMessageW(hwnd as _, WM_CLOSE, 0, 0);
                    }
                });
            }
        }
    }
    fn draw(&mut self, c: &mut Canvas) {
        self.hits.clear();
        let w = c.w;
        let h = c.h;
        c.rect(0, 0, w, h, BG);
        c.rect(0, 0, w, 66, DARK);
        for i in 0..3 {
            c.round(
                28,
                18 + i * 11,
                30,
                8,
                3,
                if i == 0 { AQUA } else { 0xa4eee0 },
            );
            c.rect(49, 21 + i * 11, 5, 2, DARK)
        }
        c.text("File Governance", 70, 0, 188, 66, 19, 700, WHITE, false);
        let tw = if w < 1060 { 101 } else { 120 };
        for (i, t) in ["磁盘概览", "增长分析", "扫描任务", "会话与设置"]
            .iter()
            .enumerate()
        {
            let x = 248 + tw * i as i32;
            let hot = self.hit(c, bounds(x, 8, tw - 6, 48), Action::Tab(i));
            if hot {
                c.round(x, 10, tw - 6, 46, 7, 0x22494d)
            }
            if i == self.tab {
                c.rect(x + 10, 62, if i == 3 { 81 } else { 66 }, 4, AQUA)
            }
            c.text(
                t,
                x + 11,
                0,
                tw - 10,
                66,
                16,
                if i == self.tab { 700 } else { 400 },
                if i == self.tab { WHITE } else { 0xc1d7d7 },
                false,
            )
        }
        let live = self.error.is_empty() && !self.brief.is_null();
        c.round(w - 124, 29, 9, 9, 5, if live { AQUA } else { 0xffb258 });
        c.label(
            if live { "引擎在线" } else { "正在连接" },
            w - 105,
            21,
            88,
            WHITE,
        );
        if self.brief.is_null() {
            c.title(
                if self.error.is_empty() {
                    "正在连接本机引擎…"
                } else {
                    "暂时无法连接，正在重试"
                },
                36,
                115,
                w - 72,
            );
            c.label(&self.error, 36, 155, w - 72, RED);
            self.button(c, 36, 203, 90, "重新连接", Action::Refresh, true);
            return;
        }
        let b = self.brief.clone();
        let vols = arr(&b, "volumes");
        let selected = vols
            .iter()
            .find(|x| x["root_id"] == self.root)
            .unwrap_or(&Value::Null);
        let paused = vols
            .iter()
            .any(|v| v["state"]["baseline_status"] == "paused");
        let titles = ["磁盘概览", "增长分析", "扫描任务", "会话与设置"];
        c.text(titles[self.tab], 30, 86, 150, 42, 26, 700, INK, false);
        let used: u64 = vols.iter().map(|v| u(v, "used_bytes")).sum();
        let free: u64 = vols.iter().map(|v| u(v, "free_bytes")).sum();
        let subtitle = match self.tab {
            0 => format!(
                "{} 个磁盘分区    ·    已用 {}    ·    可用 {}",
                vols.len(),
                pretty(used),
                pretty(free)
            ),
            1 => "分区净变化来自容量采样。目录差值需要两轮扫描。".to_string(),
            2 => "同一硬盘的分区轮流读取。暂停保留进度，文件变化仍会记录。".to_string(),
            _ => "本机服务与 CLI、MCP 共用当前索引。".to_string(),
        };
        c.label(&subtitle, 32, 131, w - 300, MUTED);
        if self.tab != 3 && !vols.is_empty() {
            self.button(c, w - 258, 100, 104, "刷新数据", Action::Refresh, false);
            self.button(
                c,
                w - 142,
                100,
                112,
                if paused {
                    "继续扫描"
                } else {
                    "暂停扫描"
                },
                Action::Pause(String::new(), paused),
                true,
            );
        }
        if vols.is_empty() && self.tab != 3 {
            c.title(
                "未检测到本机固定磁盘，请刷新或检查设备状态",
                32,
                185,
                w - 64,
            )
        } else if self.tab <= 1 {
            let count = vols.len().min(5);
            let idx = vols
                .iter()
                .position(|v| v["root_id"] == self.root)
                .unwrap_or_default();
            if idx < self.first || idx >= self.first + count {
                self.first = (idx / count) * count;
            }
            let width = (w - 60 - (count as i32 - 1) * 12) / count as i32;
            for (i, v) in vols.iter().enumerate().skip(self.first).take(count) {
                let x = 30 + (i - self.first) as i32 * (width + 12);
                let sel = v["root_id"] == self.root;
                let hot = self.hit(c, bounds(x, 171, width, 134), Action::Drive(i));
                let (hint, tint) = risk(v);
                c.round(
                    x,
                    171,
                    width,
                    134,
                    11,
                    if sel {
                        TEAL
                    } else if hot {
                        0x79b9b0
                    } else {
                        LINE
                    },
                );
                let pad = if sel { 2 } else { 1 };
                c.round(
                    x + pad,
                    171 + pad,
                    width - 2 * pad,
                    134 - 2 * pad,
                    10,
                    if sel { 0xf0fbf8 } else { WHITE },
                );
                c.disk(x + 16, 190, if sel { TEAL } else { MUTED });
                c.text(
                    &s(v, "mountpoint").replace('\\', ""),
                    x + 47,
                    181,
                    width - 118,
                    32,
                    19,
                    700,
                    INK,
                    false,
                );
                c.round(
                    x + width - 66,
                    186,
                    49,
                    25,
                    6,
                    match tint {
                        RED => 0xffe9e6,
                        AMBER => 0xfff1da,
                        _ => MINT,
                    },
                );
                c.label(hint, x + width - 56, 186, 40, tint);
                let ratio = v["used_ratio"].as_f64().unwrap_or(0.);
                c.text(
                    &format!("{:.1}%", ratio * 100.),
                    x + 16,
                    216,
                    106,
                    33,
                    23,
                    700,
                    INK,
                    false,
                );
                c.text("已用", x + width - 77, 220, 60, 30, 13, 400, MUTED, true);
                c.round(x + 16, 256, width - 32, 7, 4, 0xe4ebeb);
                c.round(
                    x + 16,
                    256,
                    ((width - 32) as f64 * ratio) as i32,
                    7,
                    4,
                    if tint == AMBER { 0xe6a03c } else { tint },
                );
                c.label(
                    &format!("可用 {}", pretty(u(v, "free_bytes"))),
                    x + 16,
                    271,
                    width - 24,
                    INK,
                );
            }
            self.panels(c, selected);
        } else if self.tab == 2 {
            self.jobs(c, vols)
        } else {
            self.settings(c)
        }
        c.rect(0, h - 39, w, 1, LINE);
        c.rect(0, h - 38, w, 38, WHITE);
        let message = if self.until != 0 {
            self.toast.clone()
        } else if !self.error.is_empty() {
            format!("正在重连 · 仍显示上次结果   {}", self.error)
        } else if !arr(&b, "errors").is_empty() {
            b["errors"][0].as_str().unwrap_or("引擎异常").to_string()
        } else if vols.len() > 5 || w < 1000 {
            "左右键切换磁盘   ·   Tab 选择   ·   Enter 打开   ·   Esc 返回".to_string()
        } else {
            format!(
                "仅采集文件信息    /    已记录 {} 次变化    /    上次更新{}",
                u(&b["collection"], "recorded_change_events"),
                age(u(&b, "generated_at"))
            )
        };
        c.label(
            &message,
            30,
            h - 31,
            w - 210,
            if self.error.is_empty() { MUTED } else { RED },
        );
        c.text(
            &format!("本机模式   ·   v{VERSION}"),
            w - 214,
            h - 38,
            184,
            38,
            13,
            400,
            MUTED,
            true,
        );
    }
    fn panels(&mut self, c: &mut Canvas, v: &Value) {
        let d = self.detail.clone();
        let st = &v["state"];
        let y = 325;
        let height = c.h - y - 61;
        let w = (c.w - 78) * 55 / 100;
        let x = 30;
        let r = x + w + 18;
        let rw = c.w - r - 30;
        c.panel(x, y, w, height);
        c.panel(r, y, rw, height);
        let growth = self.tab == 1;
        let drive = self.root.trim_end_matches('\\');
        let hints = growth && d["growth"]["status"] == "insufficient_history";
        let name = if hints {
            "近期变化线索"
        } else if growth {
            "目录增长"
        } else if self.large {
            "大文件"
        } else {
            "目录占用"
        };
        c.title(&format!("{drive}   {name}"), x + 20, y + 13, w - 225);
        if !self.parent.is_empty() {
            self.button(c, x + w - 198, y + 10, 80, "上一级", Action::Back, false)
        }
        if !growth {
            self.button(
                c,
                x + w - 106,
                y + 10,
                88,
                if self.large { "看目录" } else { "大文件" },
                Action::Mode(!self.large),
                false,
            )
        }
        let title = if self.parent.is_empty() {
            if growth {
                if d["growth"]["status"] == "ok" {
                    format!(
                        "两轮净变化  {}    ·    {}",
                        sign(d["growth"]["net_change_bytes"].as_i64().unwrap_or_default()),
                        if d["growth"]["comparable"] == true {
                            "两轮均完成"
                        } else {
                            "存在覆盖差异"
                        }
                    )
                } else {
                    "正在收集基线   ·   可测活动量不等于净增长".into()
                }
            } else {
                format!(
                    "{}    ·    已核算 {}    ·    {} 个文件",
                    if u(&d, "completed_at") > 0 && status(st) == "扫描中" {
                        "重扫中，列表为上轮"
                    } else {
                        status(st)
                    },
                    pretty(u(st, "measured")),
                    u(st, "files")
                )
            }
        } else {
            tail(
                &format!("{}{}", self.root, self.parent),
                ((w - 45) / 9) as usize,
            )
        };
        c.label(&title, x + 20, y + 49, w - 40, MUTED);
        c.rect(x + 1, y + 84, w - 2, 1, LINE);
        let rows = if hints {
            arr(&d["growth"]["observed"], "items")
        } else if growth {
            arr(&d["growth"], "items")
        } else if self.large {
            arr(&d, "large_files")
        } else {
            arr(&d, "directories")
        };
        let can = ((height - 138) / 43).max(1) as usize;
        self.offset = self.offset.min(rows.len().saturating_sub(can));
        let max = rows
            .first()
            .map(|row| u(row, "total_bytes").max(1))
            .unwrap_or(1);
        if rows.is_empty() {
            let a = if d.is_null() {
                "正在读取磁盘信息…"
            } else if growth {
                "还没有可比较的目录变化"
            } else if self.large {
                "此范围暂未发现大文件"
            } else {
                "暂时没有下级目录数据"
            };
            c.title(a, x + 22, y + 110, w - 44);
            let t = if growth {
                "完成两轮检查后在此显示，先查看右侧容量变化。"
            } else if self.large {
                "列出本盘前 80 个不小于 16 MiB 的文件。"
            } else {
                "可以查看扫描进度，或在资源管理器中打开该位置。"
            };
            c.label(t, x + 22, y + 148, w - 44, MUTED)
        }
        for (j, row) in rows.iter().skip(self.offset).take(can).enumerate() {
            let yy = y + 88 + 43 * j as i32;
            let file = !growth && self.large;
            let path = if file {
                row[0].as_str().unwrap_or("").to_owned()
            } else {
                s(row, "relative_path")
            };
            let label = path.rsplit('\\').next().unwrap_or(&path);
            let a = if file || row["file"] == true {
                Action::Open(path.rsplit_once('\\').map(|x| x.0).unwrap_or("").into())
            } else {
                Action::Folder(path.clone())
            };
            let hot = self.hit(c, bounds(x + 9, yy, w - 18, 41), a);
            c.round(x + 9, yy, w - 18, 41, 6, if hot { MINT } else { WHITE });
            if file {
                c.round(x + 22, yy + 10, 15, 20, 2, 0x8eb4c3);
                c.rect(x + 26, yy + 17, 7, 2, WHITE)
            } else {
                c.folder(x + 20, yy + 12)
            }
            let val = u(row, "total_bytes");
            let diff = row["byte_change"].as_i64().unwrap_or_default();
            let valtext = if growth {
                sign(diff)
            } else if file {
                pretty(row[1].as_u64().unwrap_or_default())
            } else {
                pretty(val)
            };
            c.text(
                label,
                x + 52,
                yy,
                if file || growth { w - 215 } else { w - 294 },
                41,
                14,
                500,
                INK,
                false,
            );
            if !file && !growth {
                let bw = 88;
                c.round(x + w - 239, yy + 18, bw, 6, 3, 0xe9f1f0);
                c.round(
                    x + w - 239,
                    yy + 18,
                    ((val as f64 / max as f64 * bw as f64) as i32).max(2),
                    6,
                    3,
                    0x389b8b,
                )
            }
            c.text(
                &valtext,
                x + w - 165,
                yy,
                125,
                41,
                14,
                600,
                if diff > 0 { RED } else { INK },
                true,
            );
            c.text("›", x + w - 29, yy, 18, 40, 22, 400, MUTED, false);
        }
        let bottom = y + height - 49;
        c.rect(x + 1, bottom - 5, w - 2, 1, LINE);
        self.button(
            c,
            x + 17,
            bottom,
            115,
            "打开此位置",
            Action::Open(self.parent.clone()),
            false,
        );
        let range = if rows.is_empty() {
            "无可显示项".into()
        } else {
            format!(
                "{} – {}  /  {}",
                self.offset + 1,
                (self.offset + can).min(rows.len()),
                rows.len()
            )
        };
        c.text(&range, x + 136, bottom, w - 266, 34, 13, 400, MUTED, true);
        if self.offset > 0 {
            self.button(
                c,
                x + w - 120,
                bottom,
                48,
                "↑",
                Action::Scroll(-(can as i32)),
                false,
            )
        }
        if self.offset + can < rows.len() {
            self.button(
                c,
                x + w - 65,
                bottom,
                48,
                "↓",
                Action::Scroll(can as i32),
                false,
            )
        }
        let net = v["net_bytes"].as_i64().unwrap_or(0);
        let secs = u(v, "sample_end").saturating_sub(u(v, "sample_start"));
        let t = if secs < 60 {
            format!("{secs} 秒")
        } else {
            format!("{} 分钟", secs / 60)
        };
        c.title(
            if self.parent.is_empty() {
                "近期文件活动"
            } else {
                "此目录近期活动"
            },
            r + 19,
            y + 13,
            rw - 145,
        );
        c.text(
            if st["observer_status"] == "active" {
                "正在监听"
            } else {
                "监听不可用"
            },
            r + rw - 142,
            y + 14,
            120,
            26,
            13,
            600,
            if st["observer_status"] == "active" {
                TEAL
            } else {
                RED
            },
            true,
        );
        c.round(r + 16, y + 48, rw - 32, 42, 7, PALE);
        c.text(
            &format!("近 {t} 已用空间净变化"),
            r + 27,
            y + 48,
            rw - 182,
            42,
            14,
            400,
            MUTED,
            false,
        );
        c.text(
            &sign(net),
            r + rw - 166,
            y + 48,
            138,
            42,
            16,
            700,
            if net > 0 { RED } else { TEAL },
            true,
        );
        let events = arr(&d, "changes");
        if events.is_empty() {
            c.title("还没有观测到文件变化", r + 21, y + 119, rw - 42);
            c.label(
                "新活动会自动出现，无需等待全盘扫描。",
                r + 21,
                y + 154,
                rw - 42,
                MUTED,
            )
        }
        for (i, a) in events
            .iter()
            .take(((height - 152) / 58).max(1) as usize)
            .enumerate()
        {
            let yy = y + 96 + i as i32 * 58;
            let p = s(a, "path");
            let kind = s(a, "kind");
            let parent = p.rsplit_once('\\').map(|x| x.0).unwrap_or("");
            let hot = self.hit(
                c,
                bounds(r + 12, yy, rw - 24, 57),
                Action::Open(parent.into()),
            );
            c.round(r + 12, yy, rw - 24, 57, 7, if hot { MINT } else { WHITE });
            let mut source = s(a, "source");
            if let Some(delta) = a["delta"].as_i64().filter(|x| *x != 0) {
                source += &format!("   {}", sign(delta))
            }
            c.round(
                r + 21,
                yy + 9,
                42,
                22,
                5,
                if kind == "移除" { 0xffede1 } else { MINT },
            );
            c.text(
                &kind,
                r + 29,
                yy + 9,
                34,
                22,
                12,
                600,
                if kind == "移除" { AMBER } else { TEAL },
                false,
            );
            c.text(&source, r + 74, yy + 5, rw - 193, 28, 14, 600, INK, false);
            c.text(
                &age(u(a, "ts")),
                r + rw - 112,
                yy + 6,
                90,
                26,
                13,
                400,
                MUTED,
                true,
            );
            c.text(
                &tail(&p, ((rw - 49) / 9) as usize),
                r + 22,
                yy + 31,
                rw - 44,
                22,
                13,
                400,
                MUTED,
                false,
            );
        }
        c.rect(r + 1, bottom - 5, rw - 2, 1, LINE);
        c.label(
            if u(st, "gap_count") > 0 {
                "记录有缺口，请结合下一轮检查判断。"
            } else {
                "活动仅作线索，文件大小不等于净增长。"
            },
            r + 18,
            bottom + 6,
            rw - 36,
            MUTED,
        );
    }
    fn jobs(&mut self, c: &mut Canvas, vols: &[Value]) {
        let w = c.w - 60;
        let n = ((c.h - 292) / 76).max(1) as usize;
        self.offset = self.offset.min(vols.len().saturating_sub(n));
        c.panel(30, 171, w, c.h - 232);
        c.title("本机扫描队列", 51, 184, w - 240);
        self.button(
            c,
            c.w - 165,
            182,
            112,
            "更新所有盘",
            Action::Scan("".into()),
            true,
        );
        for (i, v) in vols.iter().skip(self.offset).take(n).enumerate() {
            let st = &v["state"];
            let y = 231 + i as i32 * 76;
            let r = s(v, "root_id");
            c.rect(50, y - 5, w - 40, 1, LINE);
            c.disk(53, y + 21, TEAL);
            c.title(&r, 88, y + 15, 48);
            c.text(status(st), 145, y + 16, 75, 26, 14, 600, TEAL, false);
            c.label(
                &format!(
                    "已核算 {}  ·  {} 个目录  ·  {} 个文件  ·  {} 个待查目录",
                    pretty(u(st, "measured")),
                    u(st, "directories"),
                    u(st, "files"),
                    u(st, "pending")
                ),
                224,
                y + 2,
                w - 330,
                INK,
            );
            let line = format!(
                "跳过 {} 个链接   ·   {} 个访问错误   ·   {} 次记录缺口   {} ",
                u(st, "skipped"),
                u(st, "errors"),
                u(st, "gap_count"),
                if !s(st, "error").is_empty() {
                    s(st, "error")
                } else if status(st) == "扫描中" {
                    tail(&s(st, "cursor"), 29)
                } else if st["limited"] == true {
                    "目录索引已达上限".to_string()
                } else {
                    String::new()
                }
            );
            c.label(&line, 224, y + 30, w - 330, MUTED);
            let paused = status(st) == "已暂停";
            let done = status(st) == "已完成" || status(st) == "已取消";
            self.button(
                c,
                c.w - 146,
                y + 12,
                94,
                if done {
                    "重新检查"
                } else if paused {
                    "继续"
                } else {
                    "暂停"
                },
                if done {
                    Action::Scan(r)
                } else {
                    Action::Pause(r, paused)
                },
                false,
            );
        }
        if vols.len() > n {
            c.label("滚轮查看更多磁盘", 51, c.h - 96, w - 40, MUTED)
        }
    }
    fn settings(&mut self, c: &mut Canvas) {
        let w = c.w - 60;
        c.panel(30, 171, w, c.h - 232);
        let exe = ipc::exe("file-governance.exe").display().to_string();
        let cfg = json!({"mcpServers":{"file-governance":{"command":exe,"args":["mcp","serve"],"env":{"FILE_GOVERNANCE_DATA_DIR":governance::data().parent()}}}});
        let question = "请检查磁盘空间变化，区分占用、最近活动和可证实的净增长。只分析，不清理。";
        let items = [
            (
                "连接会话助手",
                "使用标准 MCP stdio 协议。调用返回的数据会与所用会话平台共享。".to_string(),
                "复制配置",
                Action::Copy(cfg.to_string()),
            ),
            (
                "开始一次诊断",
                question.to_string(),
                "复制问题",
                Action::Copy(question.into()),
            ),
            (
                "命令行工具",
                format!("\"{exe}\" status"),
                "复制命令",
                Action::Copy(format!("\"{exe}\" status")),
            ),
            (
                "索引与隐私",
                governance::data().display().to_string(),
                "复制路径",
                Action::Copy(governance::data().display().to_string()),
            ),
            (
                "本机操作许可",
                "只处理已预演的固定计划。助手无法代替你批准。".into(),
                "核对申请",
                Action::Review,
            ),
            (
                "停止后台采集",
                "关闭窗口后仍继续采集。完全退出将保存进度。".into(),
                "完全退出",
                Action::Stop,
            ),
        ];
        let row = ((c.h - 255) / 6).min(92);
        for (i, (head, body, t, a)) in items.into_iter().enumerate() {
            let y = 183 + row * i as i32;
            if i > 0 {
                c.rect(50, y, w - 40, 1, LINE)
            }
            c.title(head, 54, y + 5, w - 190);
            c.label(&body, 54, y + 32, w - 192, MUTED);
            self.button(c, c.w - 164, y + (row - 34) / 2, 110, t, a, i == 0);
        }
    }
}

fn clipboard(h: HWND, t: &str) -> bool {
    unsafe {
        let buf = wide(t);
        if OpenClipboard(h) == 0 {
            return false;
        }
        let mem = GlobalAlloc(GMEM_MOVEABLE, buf.len() * 2);
        let mut ok = false;
        if !mem.is_null() {
            let dest = GlobalLock(mem);
            if !dest.is_null() {
                ptr::copy_nonoverlapping(buf.as_ptr(), dest.cast(), buf.len());
                GlobalUnlock(mem);
                ok = EmptyClipboard() != 0 && !SetClipboardData(13, mem).is_null();
            }
            if !ok {
                GlobalFree(mem);
            }
        }
        CloseClipboard();
        ok
    }
}
thread_local! {static UI: RefCell<Ui>=RefCell::new(Ui::new());}
fn input(h: HWND, m: u32, w: WPARAM, l: LPARAM) {
    unsafe {
        UI.with(|cell| {
            let Ok(mut ui) = cell.try_borrow_mut() else {
                return;
            };
            let x = ((l as i16) as f64 / ui.scale) as i32;
            let y = (((l >> 16) as i16) as f64 / ui.scale) as i32;
            let ix = ui.hits.iter().position(|r| r.has(x, y));
            let a = match m {
                WM_MOUSEMOVE => {
                    let old = ui.hits.iter().position(|r| r.has(ui.mouse.0, ui.mouse.1));
                    ui.mouse = (x, y);
                    SetCursor(LoadCursorW(
                        ptr::null_mut(),
                        if ix.is_some() { IDC_HAND } else { IDC_ARROW },
                    ));
                    if old == ix {
                        return;
                    }
                    None
                }
                WM_MOUSEWHEEL => Some(Action::Scroll(if (w >> 16) as i16 > 0 { -3 } else { 3 })),
                WM_LBUTTONUP => ix.map(|i| ui.hits[i].act.clone()),
                _ => match w as u16 {
                    VK_TAB if !ui.hits.is_empty() => {
                        let n = ui.hits.len();
                        ui.focus = Some(if GetKeyState(VK_SHIFT as i32) < 0 {
                            (ui.focus.unwrap_or(0) + n - 1) % n
                        } else {
                            (ui.focus.map_or(0, |f| f + 1)) % n
                        });
                        None
                    }
                    VK_RETURN | VK_SPACE => {
                        ui.focus.and_then(|i| ui.hits.get(i).map(|r| r.act.clone()))
                    }
                    VK_F5 => Some(Action::Refresh),
                    VK_ESCAPE | VK_BACK if !ui.parent.is_empty() => Some(Action::Back),
                    VK_NEXT | VK_DOWN => Some(Action::Scroll(1)),
                    VK_PRIOR | VK_UP => Some(Action::Scroll(-1)),
                    VK_LEFT | VK_RIGHT if ui.tab <= 1 => {
                        let v = arr(&ui.brief, "volumes");
                        let i = v
                            .iter()
                            .position(|r| r["root_id"] == ui.root)
                            .unwrap_or_default();
                        if v.is_empty() {
                            None
                        } else {
                            Some(Action::Drive(
                                (i + if w == VK_RIGHT as usize {
                                    1
                                } else {
                                    v.len() - 1
                                }) % v.len(),
                            ))
                        }
                    }
                    _ => return,
                },
            };
            if let Some(a) = a {
                ui.act(h, a)
            }
            InvalidateRect(h, ptr::null(), 0);
        });
    }
}
unsafe extern "system" fn proc(h: HWND, m: u32, w: WPARAM, l: LPARAM) -> LRESULT {
    unsafe {
        match m {
            WM_CREATE => {
                SetTimer(h, 1, 90, None);
                UI.with(|_| ());
            }
            WM_TIMER => UI.with(|cell| {
                if let Ok(mut ui) = cell.try_borrow_mut()
                    && ui.update()
                {
                    if !ui.brief.is_null() {
                        let caption = format!(
                            "File Governance   ·   磁盘工作台   /   {} 个分区",
                            arr(&ui.brief, "volumes").len()
                        );
                        SetWindowTextW(h, wide(&caption).as_ptr());
                    }
                    InvalidateRect(h, ptr::null(), 0);
                }
            }),
            WM_MOUSEMOVE | WM_MOUSEWHEEL | WM_LBUTTONUP | WM_KEYDOWN => input(h, m, w, l),
            WM_GETMINMAXINFO => {
                let r = &mut *(l as *mut MINMAXINFO);
                r.ptMinTrackSize = POINT { x: 905, y: 690 };
            }
            WM_DPICHANGED => {
                let rc = &*(l as *const RECT);
                SetWindowPos(
                    h,
                    ptr::null_mut(),
                    rc.left,
                    rc.top,
                    rc.right - rc.left,
                    rc.bottom - rc.top,
                    SWP_NOZORDER | SWP_NOACTIVATE,
                );
            }
            WM_SIZE => {
                InvalidateRect(h, ptr::null(), 0);
            }
            WM_ERASEBKGND => return 1,
            WM_PAINT => {
                let mut ps = PAINTSTRUCT::default();
                let dc = BeginPaint(h, &mut ps);
                let mut rc = RECT::default();
                GetClientRect(h, &mut rc);
                let (width, height) = (rc.right, rc.bottom);
                if width > 0 && height > 0 {
                    UI.with(|cell| {
                        let Ok(mut ui) = cell.try_borrow_mut() else {
                            return;
                        };
                        let mem = CreateCompatibleDC(dc);
                        let bmp = CreateCompatibleBitmap(dc, width, height);
                        let old = SelectObject(mem, bmp);
                        let scale = (GetDpiForWindow(h) as f64 / 96.)
                            .min(width as f64 / 900.)
                            .min(height as f64 / 665.)
                            .max(0.25);
                        ui.scale = scale;
                        {
                            let mut c = Canvas::new(
                                mem,
                                (width as f64 / scale).ceil() as i32,
                                (height as f64 / scale).ceil() as i32,
                                scale,
                            );
                            ui.draw(&mut c);
                        }
                        SetMapMode(mem, MM_TEXT);
                        BitBlt(dc, 0, 0, width, height, mem, 0, 0, SRCCOPY);
                        SelectObject(mem, old);
                        DeleteObject(bmp);
                        DeleteDC(mem);
                    })
                }
                EndPaint(h, &ps);
            }
            WM_DESTROY => PostQuitMessage(0),
            _ => return DefWindowProcW(h, m, w, l),
        }
        0
    }
}
fn main() {
    unsafe {
        SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
        let name = wide("FileGovernanceNative03");
        let other = FindWindowW(name.as_ptr(), ptr::null());
        if !other.is_null() {
            if IsIconic(other) != 0 {
                ShowWindow(other, SW_RESTORE);
            }
            SetForegroundWindow(other);
            return;
        }
        let instance = GetModuleHandleW(ptr::null());
        let wc = WNDCLASSW {
            lpfnWndProc: Some(proc),
            hInstance: instance,
            lpszClassName: name.as_ptr(),
            hCursor: LoadCursorW(ptr::null_mut(), IDC_ARROW),
            hIcon: LoadIconW(instance, 1usize as _),
            ..Default::default()
        };
        RegisterClassW(&wc);
        let mut rc = RECT::default();
        SystemParametersInfoW(SPI_GETWORKAREA, 0, (&mut rc as *mut RECT).cast(), 0);
        let k = GetDpiForSystem() as f64 / 96.;
        let width = ((1220. * k) as i32).min(rc.right - rc.left - 16);
        let height = ((850. * k) as i32).min(rc.bottom - rc.top - 12);
        let h = CreateWindowExW(
            0,
            name.as_ptr(),
            wide("File Governance   ·   磁盘工作台").as_ptr(),
            WS_OVERLAPPEDWINDOW | WS_VISIBLE,
            (rc.right + rc.left - width) / 2,
            (rc.bottom + rc.top - height) / 2,
            width,
            height,
            ptr::null_mut(),
            ptr::null_mut(),
            instance,
            ptr::null(),
        );
        if h.is_null() {
            return;
        }
        let mut msg = MSG::default();
        while GetMessageW(&mut msg, ptr::null_mut(), 0, 0) > 0 {
            TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }
    }
}
