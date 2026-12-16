//! Windows directory metadata. Do not follow junctions or open file contents.
use crate::{now, wide};
use serde::{Deserialize, Serialize};
use std::{
    collections::{HashMap, HashSet, VecDeque},
    io,
    os::windows::fs::MetadataExt,
    path::{Path, PathBuf},
    ptr,
};
use windows_sys::Win32::{Foundation::*, Storage::FileSystem::*};
#[derive(Clone, Default, Debug, Serialize, Deserialize)]
pub struct Stat {
    pub bytes: u64,
    pub files: u64,
    pub logical: u64,
}
impl Stat {
    pub fn add(&mut self, s: &Stat) {
        self.bytes += s.bytes;
        self.files += s.files;
        self.logical += s.logical;
    }
}
#[derive(Clone, Default, Serialize, Deserialize)]
pub struct Snap {
    pub started: u64,
    pub finished: u64,
    pub total: Stat,
    pub dirs: u64,
    pub skipped: u64,
    pub errors: u64,
    pub linked: u64,
    pub tree: HashMap<String, Stat>,
    pub large: Vec<(String, u64)>,
    pub truncated: bool,
}
#[derive(Default, Serialize, Deserialize)]
pub struct Work {
    pub snap: Snap,
    pub queue: VecDeque<String>,
    #[serde(skip)]
    pub ids: HashSet<i64>,
}
impl Work {
    pub fn new() -> Self {
        let mut w = Self::default();
        w.snap.started = now();
        w.queue.push_back(String::new());
        w
    }
    pub fn step(&mut self, root: &str, exclude: &Path) -> bool {
        let Some(rel) = self.queue.pop_front() else {
            return false;
        };
        let path = Path::new(root).join(&rel);
        let mut stat = Stat::default();
        let mut top = Vec::new();
        let mut children = Vec::new();
        let mut errors = 0u64;
        let res = entries(&path, |e| {
            if e.attrs & FILE_ATTRIBUTE_REPARSE_POINT != 0 {
                self.snap.skipped += 1;
                return;
            }
            if e.attrs & FILE_ATTRIBUTE_DIRECTORY != 0 {
                if !excluded(&path.join(&e.name), exclude) {
                    children.push(join(&rel, &e.name))
                }
            } else {
                stat.files += 1;
                stat.logical += e.len;
                if e.id != 0 && !self.ids.insert(e.id) {
                    self.snap.linked += 1;
                    return;
                }
                stat.bytes += e.size;
                if e.size >= 16 * 1024 * 1024 {
                    top.push((join(&rel, &e.name), e.size));
                }
                if e.name.contains('\u{fffd}') {
                    errors += 1
                }
            }
        });
        self.snap.errors += errors + u64::from(res.is_err());
        children.sort_unstable();
        self.queue.extend(children);
        self.snap.dirs += 1;
        self.snap.total.add(&stat);
        if !top.is_empty() {
            self.snap.large.extend(top);
            self.snap
                .large
                .sort_unstable_by_key(|a| std::cmp::Reverse(a.1));
            self.snap.large.truncate(80);
        }
        let mut prefix = String::new();
        for (i, part) in rel
            .split('\\')
            .filter(|p| !p.is_empty())
            .take(6)
            .enumerate()
        {
            prefix = join(&prefix, part);
            if i > 1 && self.snap.tree.len() >= 60000 && !self.snap.tree.contains_key(&prefix) {
                self.snap.truncated = true;
                break;
            }
            self.snap.tree.entry(prefix.clone()).or_default().add(&stat);
        }
        if self.queue.is_empty() {
            self.snap.finished = now();
        }
        true
    }
}
pub fn join(p: &str, n: &str) -> String {
    if p.is_empty() {
        n.to_owned()
    } else {
        format!("{p}\\{n}")
    }
}
pub fn excluded(path: &Path, exclude: &Path) -> bool {
    let s = path.as_os_str().to_string_lossy().to_lowercase();
    let x = exclude
        .as_os_str()
        .to_string_lossy()
        .trim_end_matches('\\')
        .to_lowercase();
    s == x
        || s.strip_prefix(&x)
            .is_some_and(|rest| rest.starts_with('\\'))
}
pub fn local(root: &str, rel: &str) -> Result<PathBuf, String> {
    let mut p = PathBuf::from(root);
    for part in rel.split(['\\', '/']).filter(|s| !s.is_empty()) {
        if part == "." {
            continue;
        }
        if part == ".."
            || part.contains([':', '*', '?', '"', '<', '>', '|', '\0'])
            || part.ends_with([' ', '.'])
        {
            return Err("路径超出已登记范围".into());
        }
        p.push(part);
        let m = p.symlink_metadata().map_err(|e| e.to_string())?;
        if m.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT != 0 {
            return Err("不跟随目录联接或符号链接".into());
        }
    }
    Ok(p)
}
pub fn capacity(root: &str) -> Option<(u64, u64)> {
    let (mut free, mut total) = (0, 0);
    let ok =
        unsafe { GetDiskFreeSpaceExW(wide(root).as_ptr(), &mut free, &mut total, ptr::null_mut()) };
    (ok != 0 && total > 0).then_some((total, free))
}
pub fn roots() -> Vec<String> {
    let mask = unsafe { GetLogicalDrives() };
    (0..26)
        .filter(|i| mask & (1 << i) != 0)
        .map(|i| format!("{}:\\", (b'A' + i) as char))
        .filter(|r| {
            matches!(unsafe { GetDriveTypeW(wide(r).as_ptr()) }, 2 | 3) && capacity(r).is_some()
        })
        .collect()
}
pub struct Entry {
    pub name: String,
    pub attrs: u32,
    pub len: u64,
    pub size: u64,
    pub id: i64,
}
pub struct Handle(pub HANDLE);
impl Drop for Handle {
    fn drop(&mut self) {
        unsafe {
            CloseHandle(self.0);
        }
    }
}
pub fn dir(path: &Path, watch: bool) -> io::Result<Handle> {
    let mut s = path.to_string_lossy().to_string();
    if !s.starts_with(r"\\") {
        s = format!(r"\\?\{s}");
    }
    let h = unsafe {
        CreateFileW(
            wide(&s).as_ptr(),
            FILE_LIST_DIRECTORY,
            FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
            ptr::null(),
            OPEN_EXISTING,
            FILE_FLAG_BACKUP_SEMANTICS
                | FILE_FLAG_OPEN_REPARSE_POINT
                | if watch { FILE_FLAG_OVERLAPPED } else { 0 },
            ptr::null_mut(),
        )
    };
    if h == INVALID_HANDLE_VALUE {
        Err(io::Error::last_os_error())
    } else {
        Ok(Handle(h))
    }
}
pub fn entries(path: &Path, mut cb: impl FnMut(Entry)) -> io::Result<()> {
    let h = dir(path, false)?;
    let mut buf = [0u64; 8192];
    loop {
        let ok = unsafe {
            GetFileInformationByHandleEx(
                h.0,
                FileIdBothDirectoryInfo,
                buf.as_mut_ptr().cast(),
                65536,
            )
        };
        if ok == 0 {
            let err = io::Error::last_os_error();
            if matches!(err.raw_os_error(), Some(18 | 2)) {
                return Ok(());
            }
            return Err(err);
        }
        let mut off = 0usize;
        loop {
            if off + size_of::<FILE_ID_BOTH_DIR_INFO>() > 65536 || !off.is_multiple_of(8) {
                return Err(io::ErrorKind::InvalidData.into());
            }
            // The kernel provides 8-byte aligned records, with an inline variable-length UTF-16 name.
            let p = unsafe { buf.as_ptr().cast::<u8>().add(off) };
            let info = unsafe { &*p.cast::<FILE_ID_BOTH_DIR_INFO>() };
            let pos = std::mem::offset_of!(FILE_ID_BOTH_DIR_INFO, FileName);
            let bytes = info.FileNameLength as usize;
            if off + pos + bytes > 65536 || !bytes.is_multiple_of(2) {
                return Err(io::ErrorKind::InvalidData.into());
            }
            let name = String::from_utf16_lossy(unsafe {
                std::slice::from_raw_parts(p.add(pos).cast(), bytes / 2)
            });
            if name != "." && name != ".." {
                cb(Entry {
                    name,
                    attrs: info.FileAttributes,
                    len: info.EndOfFile.max(0) as u64,
                    size: info.AllocationSize.max(0) as u64,
                    id: info.FileId,
                });
            }
            if info.NextEntryOffset == 0 {
                break;
            }
            off += info.NextEntryOffset as usize;
        }
    }
}

/// Group drive letters sharing the same physical device. No raw disk reads.
pub fn device(root: &str) -> Option<u32> {
    use windows_sys::Win32::System::{
        IO::DeviceIoControl,
        Ioctl::{IOCTL_STORAGE_GET_DEVICE_NUMBER, STORAGE_DEVICE_NUMBER},
    };
    if root.len() != 3 || !root.ends_with(":\\") {
        return None;
    }
    let path = wide(&format!(r"\\.\{}", root.trim_end_matches('\\')));
    unsafe {
        let h = CreateFileW(
            path.as_ptr(),
            0,
            FILE_SHARE_READ | FILE_SHARE_WRITE,
            ptr::null(),
            OPEN_EXISTING,
            0,
            ptr::null_mut(),
        );
        if h == INVALID_HANDLE_VALUE {
            return None;
        }
        let guard = Handle(h);
        let mut d = STORAGE_DEVICE_NUMBER::default();
        let mut n = 0;
        let ok = DeviceIoControl(
            guard.0,
            IOCTL_STORAGE_GET_DEVICE_NUMBER,
            ptr::null(),
            0,
            (&mut d as *mut STORAGE_DEVICE_NUMBER).cast(),
            size_of_val(&d) as u32,
            &mut n,
            ptr::null_mut(),
        );
        (ok != 0 && n as usize == size_of_val(&d)).then_some(d.DeviceNumber)
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn sample() {
        let path = std::env::temp_dir().join(format!("fg-case-{}-{}", std::process::id(), now()));
        let root = path.to_str().unwrap();
        std::fs::create_dir(&path).unwrap();
        let sub = path.join("project");
        std::fs::create_dir(&sub).unwrap();
        let x = path.join("own");
        std::fs::create_dir(&x).unwrap();
        std::fs::write(x.join("db"), [3; 4096]).unwrap();
        let file = sub.join("example");
        std::fs::write(&file, [7; 8192]).unwrap();
        let mut w = Work::new();
        w.step(root, &x);
        let mut w: Work = serde_json::from_slice(&serde_json::to_vec(&w).unwrap()).unwrap();
        while w.step(root, &x) {}
        assert_eq!(w.snap.total.files, 1);
        assert_eq!(w.snap.tree["project"].bytes, 8192);
        std::fs::write(&file, [0; 16384]).unwrap();
        std::fs::hard_link(&file, sub.join("link")).unwrap();
        let mut w = Work::new();
        while w.step(root, &x) {}
        assert_eq!(w.snap.total.bytes, 16384);
        assert_eq!(w.snap.linked, 1);
        assert!(local(root, r"..\file").is_err());
        assert!(!excluded(&path.join("owner"), &x));
        std::fs::remove_file(&file).unwrap();
        std::fs::remove_file(sub.join("link")).unwrap();
        let mut w = Work::new();
        while w.step(root, &x) {}
        assert_eq!(w.snap.total.files, 0);
        std::fs::remove_file(x.join("db")).unwrap();
        std::fs::remove_dir(x).unwrap();
        std::fs::remove_dir(sub).unwrap();
        std::fs::remove_dir(path).unwrap();
    }
}
