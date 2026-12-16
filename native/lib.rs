pub mod disk;
pub const VERSION: &str = env!("CARGO_PKG_VERSION");
pub fn now() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs()
}
pub fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain(Some(0)).collect()
}
fn profile_root() -> Option<std::ffi::OsString> {
    use std::os::windows::ffi::OsStringExt;
    use windows_sys::Win32::System::Registry::*;
    let mut path = [0u16; 1024];
    let mut size = size_of_val(&path) as u32;
    let rc = unsafe {
        RegGetValueW(
            HKEY_CURRENT_USER,
            wide("Environment").as_ptr(),
            wide("FILE_GOVERNANCE_DATA_DIR").as_ptr(),
            RRF_RT_REG_SZ,
            std::ptr::null_mut(),
            path.as_mut_ptr().cast(),
            &mut size,
        )
    };
    (rc == 0 && size > 2).then(|| std::ffi::OsString::from_wide(&path[..size as usize / 2 - 1]))
}
pub fn data() -> std::path::PathBuf {
    std::env::var_os("FILE_GOVERNANCE_DATA_DIR")
        .or_else(profile_root)
        .map(std::path::PathBuf::from)
        .unwrap_or_else(|| {
            std::path::PathBuf::from(std::env::var_os("LOCALAPPDATA").expect("LOCALAPPDATA"))
                .join("File Governance")
        })
        .join("native-v3")
}
pub fn pretty(bytes: u64) -> String {
    if bytes >= 1073741824 {
        format!("{:.2} GiB", bytes as f64 / 1073741824.)
    } else if bytes >= 1048576 {
        format!("{:.1} MiB", bytes as f64 / 1048576.)
    } else if bytes >= 1024 {
        format!("{:.1} KiB", bytes as f64 / 1024.)
    } else {
        format!("{bytes} B")
    }
}

pub mod engine;
pub mod watch;

pub mod api;
pub mod ipc;

pub mod plan;
#[test]
fn readable_delta() {
    for (n, expected) in [
        (0, "0 B"),
        (31, "31 B"),
        (1023, "1023 B"),
        (1024, "1.0 KiB"),
        (1048576, "1.0 MiB"),
        (1073741824, "1.00 GiB"),
    ] {
        assert_eq!(pretty(n), expected)
    }
}
