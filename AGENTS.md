# File Governance 主线

当前实现以 Cargo.toml 中的二进制定义和 Cargo.lock 为准。产品交互和技术预算见 design.md，使用、命令和限制见 README.md，正式发布身份以 GitHub Releases 的标签及 SHA256SUMS.txt 为准。活动工作只在 .goal 维护，终态及验证证据只在 .done 保留简短回执。临时输出限 .work/<goal-id>/，真实索引、许可、私有路径、用户材料和截图不得提交。

## 开发环境

Windows x64，Rust 1.96.1 stable-x86_64-pc-windows-msvc，MSVC C++ 编译工具，Windows SDK 10.0.22621.0 的 x64 rc.exe 在 PATH 中。SQLite 随 rusqlite 编译。安装包使用 NSIS 3.13 Unicode，makensis.exe 在 PATH，或为脚本提供 -MakeNSIS 参数。本版没有 Python、Node 环境或安装脚本放行名单。旧版仅在 v0.2.0 标签，禁止恢复第二套默认入口。

```powershell
cargo fetch --locked
cargo fmt --all -- --check
cargo clippy --locked --release --all-targets -- -D warnings
cargo test --release --locked -- --nocapture
cargo build --locked --release
.\installer\package.ps1
```

压力测试在运行 cargo test 前设置 `$env:FG_STRESS='1'`，仅合成一千万条旧库记录并独占锁定。测试进程自行设置 FG_SCOPE 和 FILE_GOVERNANCE_DATA_DIR。不要在真实卷上运行修改文件的用例。人工测试使用全新空目录和独立数据目录，验证窗口、命令行、助手、安装与便携包身份。测试窗口前先退出原生主窗口，避免单窗口激活到已运行的实例。不要把测试范围设为持久环境变量。

## 维护约束

- 窗口不可等待全盘扫描或实时查询旧库。记录访问错误、监测缺口和截断范围。不要把事件大小等同于净增长。
- 任何新文件处置都需本机许可和单独执行确认。不可把批准或执行路径接入 MCP 或 CLI。恢复需再次核验，禁止覆盖。
- 每次发布核对远端主线、构建文件与安装文件，公开下载后独立校验。不纳入用户路径或真实活动记录。
