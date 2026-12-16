use std::{path::PathBuf, process::Command};
fn main() {
    let out = PathBuf::from(std::env::var_os("OUT_DIR").unwrap()).join("desktop.res");
    let version = env!("CARGO_PKG_VERSION");
    let rc = format!(
        r#"1 ICON "assets\\brand.ico"
1 VERSIONINFO
 FILEVERSION {},0
 PRODUCTVERSION {},0
 FILEOS 0x40004
 FILETYPE 1
BEGIN
 BLOCK "StringFileInfo"
 BEGIN
  BLOCK "040904b0"
  BEGIN
    VALUE "FileDescription", "File Governance\0"
    VALUE "ProductName", "File Governance\0"
    VALUE "ProductVersion", "{version}\0"
    VALUE "FileVersion", "{version}\0"
  END
 END
 BLOCK "VarFileInfo"
 BEGIN
  VALUE "Translation", 0x409, 1200
 END
END
"#,
        version.replace('.', ","),
        version.replace('.', ",")
    );
    let file = out.with_extension("rc");
    std::fs::write(&file, rc).unwrap();
    assert!(
        Command::new("rc.exe")
            .args(["/nologo", "/fo"])
            .arg(&out)
            .arg(file)
            .status()
            .expect("Windows SDK rc.exe must be on PATH")
            .success()
    );
    println!("cargo:rustc-link-arg-bins={}", out.display());
    println!("cargo:rerun-if-changed=assets/brand.ico");
    println!("cargo:rerun-if-changed=Cargo.toml");
}
