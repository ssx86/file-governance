//! Reversible sibling rename only. Approval is deliberately absent from the pipe.
use crate::{
    api::text,
    data,
    disk::{self, Handle},
    engine::{Engine, Result, db},
    now, wide,
};
use rusqlite::{Connection, OptionalExtension, params};
use serde_json::{Value, json};
use std::{
    path::{Path, PathBuf},
    ptr,
};
use windows_sys::Win32::{Foundation::*, Storage::FileSystem::*};
fn err<E: ToString>(e: E) -> String {
    e.to_string()
}
fn os() -> String {
    std::io::Error::last_os_error().to_string()
}
fn connect() -> Result<Connection> {
    let c = db().map_err(err)?;
    c.execute_batch("CREATE TABLE IF NOT EXISTS plans(id TEXT PRIMARY KEY,src TEXT,dst TEXT,identity TEXT,state TEXT,original TEXT,ts INTEGER)").map_err(err)?;
    Ok(c)
}
struct Locked {
    file: Handle,
    _parents: Vec<Handle>,
    identity: String,
}
fn lock(path: &Path) -> Result<Locked> {
    let raw = path.to_str().ok_or("路径无法表示")?;
    if raw.len() > 230
        || raw.starts_with('\\')
        || !path.is_absolute()
        || path.components().count() < 4
        || raw
            .chars()
            .any(|c| c.is_control() || matches!(c,'\u{202a}'..='\u{202e}'|'\u{2066}'..='\u{2069}'))
    {
        return Err("只支持短路径的子目录普通文件".into());
    }
    let mut parents = vec![];
    let mut dir = path.parent().unwrap().ancestors().collect::<Vec<_>>();
    dir.reverse();
    for d in dir.into_iter().skip(1) {
        if matches!(
            d.file_name()
                .unwrap_or_default()
                .to_string_lossy()
                .to_lowercase()
                .as_str(),
            "windows"
                | "program files"
                | "program files (x86)"
                | "programdata"
                | "appdata"
                | "system volume information"
                | "$recycle.bin"
                | ".git"
                | ".ssh"
                | ".codex"
        ) || disk::excluded(d, data().parent().unwrap())
        {
            return Err("受保护位置".into());
        }
        let h = open(d, true)?;
        let meta = info(&h)?;
        if meta.dwFileAttributes & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_SYSTEM) != 0 {
            return Err("禁止进入链接或系统目录".into());
        }
        parents.push(h);
    }
    let file = open(path, false)?;
    let i = info(&file)?;
    if i.nNumberOfLinks != 1
        || i.dwFileAttributes
            & (FILE_ATTRIBUTE_DIRECTORY
                | FILE_ATTRIBUTE_REPARSE_POINT
                | FILE_ATTRIBUTE_READONLY
                | FILE_ATTRIBUTE_HIDDEN
                | FILE_ATTRIBUTE_SYSTEM
                | FILE_ATTRIBUTE_OFFLINE)
            != 0
    {
        return Err("仅支持单一链接且可写的本地普通文件".into());
    }
    let identity = format!(
        "{:08x}-{:08x}{:08x}-{:08x}{:08x}-{:08x}{:08x}",
        i.dwVolumeSerialNumber,
        i.nFileIndexHigh,
        i.nFileIndexLow,
        i.nFileSizeHigh,
        i.nFileSizeLow,
        i.ftLastWriteTime.dwHighDateTime,
        i.ftLastWriteTime.dwLowDateTime
    );
    Ok(Locked {
        file,
        _parents: parents,
        identity,
    })
}
fn open(path: &Path, dir: bool) -> Result<Handle> {
    let h = unsafe {
        CreateFileW(
            wide(&path.to_string_lossy()).as_ptr(),
            FILE_READ_ATTRIBUTES | if dir { 0 } else { DELETE },
            FILE_SHARE_READ | if dir { FILE_SHARE_WRITE } else { 0 },
            ptr::null(),
            OPEN_EXISTING,
            FILE_FLAG_OPEN_REPARSE_POINT | if dir { FILE_FLAG_BACKUP_SEMANTICS } else { 0 },
            ptr::null_mut(),
        )
    };
    if h == INVALID_HANDLE_VALUE {
        Err(os())
    } else {
        Ok(Handle(h))
    }
}
fn info(h: &Handle) -> Result<BY_HANDLE_FILE_INFORMATION> {
    let mut i = BY_HANDLE_FILE_INFORMATION::default();
    if unsafe { GetFileInformationByHandle(h.0, &mut i) } == 0 {
        Err(os())
    } else {
        Ok(i)
    }
}
fn rename(f: &Locked, dst: &Path) -> Result<()> {
    let mut name = wide(&dst.to_string_lossy());
    name.pop();
    let mut buf = vec![0u64; (size_of::<FILE_RENAME_INFO>() + name.len() * 2).div_ceil(8)];
    unsafe {
        let p = buf.as_mut_ptr().cast::<FILE_RENAME_INFO>();
        (*p).FileNameLength = (name.len() * 2) as u32;
        ptr::copy_nonoverlapping(
            name.as_ptr(),
            ptr::addr_of_mut!((*p).FileName).cast(),
            name.len(),
        );
        // ReplaceIfExists remains false. Rename the validated open handle, never reopen by name.
        if SetFileInformationByHandle(f.file.0, FileRenameInfo, p.cast(), (buf.len() * 8) as u32)
            == 0
        {
            return Err(os());
        }
    }
    Ok(())
}
fn read(c: &Connection, id: &str) -> Result<Value> {
    c.query_row("SELECT * FROM plans WHERE id=?",[id],|r|Ok(json!({"plan_id":id,"source":r.get::<_,String>(1)?,"destination":r.get::<_,String>(2)?,"identity":r.get::<_,String>(3)?,"state":r.get::<_,String>(4)?,"original":r.get::<_,String>(5)?,"ts":r.get::<_,u64>(6)?}))).map_err(err)
}
fn verify(q: &Value) -> Result<Locked> {
    let src = Path::new(text(q, "source"));
    let dst = Path::new(text(q, "destination"));
    if src.parent() != dst.parent()
        || dst.to_string_lossy().len() > 230
        || dst.try_exists().map_err(err)?
    {
        return Err("目标冲突或路径过长".into());
    }
    let f = lock(src)?;
    if f.identity != q["identity"] {
        return Err("源文件已变化，请重新创建计划".into());
    }
    Ok(f)
}
fn transition(c: &Connection, id: &str, from: &str, to: &str) -> Result<()> {
    if c.execute(
        "UPDATE plans SET state=?,ts=? WHERE id=? AND state=?",
        params![to, now(), id, from],
    )
    .map_err(err)?
        != 1
    {
        return Err("计划状态已变更".into());
    }
    Ok(())
}
pub fn query(e: &Engine, op: &str, a: &Value) -> Result<Value> {
    let c = connect()?;
    let id = text(a, "plan_id");
    match op {
        "cleanup_plan_create" | "recovery_create_plan" => {
            let new: String = c
                .query_row("SELECT lower(hex(randomblob(12)))", [], |r| r.get(0))
                .map_err(err)?;
            let (src, dst, original) = if op == "recovery_create_plan" {
                let q = read(&c, id)?;
                if q["state"] != "isolated" {
                    return Err("该计划无法恢复".into());
                }
                let src = PathBuf::from(text(&q, "destination"));
                if lock(&src)?.identity != q["identity"] {
                    return Err("隔离文件已变化".into());
                }
                (src, PathBuf::from(text(&q, "source")), id)
            } else {
                let root = e.volume(text(a, "root_id"))?;
                let p = text(a, "relative_path");
                if p.is_empty()
                    || p.contains('/')
                    || p.split('\\').any(|s| s.is_empty() || s == "." || s == "..")
                {
                    return Err("需要磁盘内相对文件路径".into());
                }
                let src = disk::local(&root.path, p)?;
                let dst = src.with_file_name(format!(".fg-{new}.hold"));
                (src, dst, "")
            };
            let f = lock(&src)?;
            c.execute(
                "INSERT INTO plans VALUES(?,?,?,?,'draft',?,?)",
                params![new, src.to_str(), dst.to_str(), f.identity, original, now()],
            )
            .map_err(err)?;
            read(&c, &new)
        }
        "cleanup_plan_dry_run" | "authorization_request_create" => {
            let q = read(&c, id)?;
            let _f = verify(&q)?;
            if op == "cleanup_plan_dry_run" {
                transition(&c, id, "draft", "previewed")?
            } else {
                transition(&c, id, "previewed", "pending")?
            }
            read(&c, id)
        }
        "cleanup_plan_get" | "authorization_request_get" => read(&c, id),
        "recovery_list" => {
            let mut st=c.prepare("SELECT id FROM plans WHERE state IN ('isolated','executing') ORDER BY ts DESC LIMIT 100").map_err(err)?;
            let mut items = vec![];
            for id in st.query_map([], |r| r.get::<_, String>(0)).map_err(err)? {
                items.push(read(&c, &id.map_err(err)?)?)
            }
            Ok(json!({"items":items}))
        }
        _ => Err("无此操作".into()),
    }
}
fn apply(q: &Value) -> Result<()> {
    let mut c = connect()?;
    let id = text(q, "plan_id");
    let f = verify(q)?;
    transition(&c, id, "approved", "executing")?;
    if let Err(e) = rename(&f, Path::new(text(q, "destination"))) {
        transition(&c, id, "executing", "failed")?;
        return Err(e);
    }
    let tx = c.transaction().map_err(err)?;
    let orig = text(q, "original");
    if !orig.is_empty() {
        transition(&tx, orig, "isolated", "restored")?
    }
    transition(
        &tx,
        id,
        "executing",
        if orig.is_empty() {
            "isolated"
        } else {
            "recovered"
        },
    )?;
    tx.commit().map_err(err)
}
pub fn review(ask: impl Fn(&str) -> bool) -> Result<String> {
    let c = connect()?;
    let id: Option<String> = c
        .query_row(
            "SELECT id FROM plans WHERE state='pending' ORDER BY ts LIMIT 1",
            [],
            |r| r.get(0),
        )
        .optional()
        .map_err(err)?;
    let Some(id) = id else {
        return Ok("没有待核对的申请。".into());
    };
    let q = read(&c, &id)?;
    let kind = if text(&q, "original").is_empty() {
        "同目录改名隔离（不会释放空间）"
    } else {
        "恢复原名"
    };
    let label = format!(
        "{}\n\n原位置\n{}\n\n目标\n{}\n\n计划 {}",
        kind,
        text(&q, "source"),
        text(&q, "destination"),
        id
    );
    if !ask(&format!(
        "是否许可这一次操作？选择否将拒绝申请。\n\n{label}"
    )) {
        transition(&c, &id, "pending", "denied")?;
        return Ok("已拒绝。".into());
    }
    transition(&c, &id, "pending", "approved")?;
    if !ask(&format!("是否立即执行？选择否将撤销许可。\n\n{label}")) {
        transition(&c, &id, "approved", "revoked")?;
        return Ok("已撤销。".into());
    }
    apply(&q)?;
    Ok(format!("已完成\n{label}"))
}
