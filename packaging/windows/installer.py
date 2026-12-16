from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
import winreg
from pathlib import Path

APP_NAME = "File Governance"
APP_ID = "FileGovernance"
VERSION = "0.2.0"
MARKER = ".file-governance-installation"


def payload_dir() -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "payload"


def default_target() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / "Programs" / APP_NAME


def validate_target(target: Path) -> None:
    target = target.resolve()
    if len(target.parts) < 3 or target == Path.home().resolve():
        raise ValueError("请选择一个独立的程序文件夹。")
    if target.exists() and any(target.iterdir()) and not (target / MARKER).is_file():
        raise ValueError("这个文件夹不是由本安装程序创建的。请选择一个新的空文件夹，避免影响其他文件。")


def stop_installed_app(target: Path) -> None:
    commands = [
        "Get-CimInstance Win32_Process | Where-Object { "
        "($_.Name -eq 'python.exe' -or $_.Name -eq 'pythonw.exe') -and "
        "$_.ExecutablePath -and $_.ExecutablePath.StartsWith($env:FG_INSTALL_DIR, "
        "[System.StringComparison]::OrdinalIgnoreCase) } | "
        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }",
    ]
    env = os.environ.copy()
    env["FG_INSTALL_DIR"] = str(target.resolve())
    subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", *commands],
        env=env, capture_output=True, timeout=20,
    )


def create_shortcut(path: Path, target: Path, arguments: str, workdir: Path, icon: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update({
        "FG_SHORTCUT": str(path), "FG_SHORTCUT_TARGET": str(target),
        "FG_SHORTCUT_ARGS": arguments, "FG_SHORTCUT_WORKDIR": str(workdir),
        "FG_SHORTCUT_ICON": str(icon),
    })
    script = (
        "$shell=New-Object -ComObject WScript.Shell; "
        "$link=$shell.CreateShortcut($env:FG_SHORTCUT); "
        "$link.TargetPath=$env:FG_SHORTCUT_TARGET; "
        "$link.Arguments=$env:FG_SHORTCUT_ARGS; "
        "$link.WorkingDirectory=$env:FG_SHORTCUT_WORKDIR; "
        "$link.IconLocation=$env:FG_SHORTCUT_ICON; $link.Save()"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        env=env, check=True, capture_output=True, timeout=20,
    )


def create_shortcuts(target: Path, desktop: bool, start_menu: bool) -> None:
    pythonw = target / "runtime" / "pythonw.exe"
    arguments = "-m file_governance.adapters.cli ui"
    start_dir = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming"))) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / APP_NAME
    if desktop:
        create_shortcut(Path.home() / "Desktop" / f"{APP_NAME}.lnk", pythonw, arguments, target, pythonw)
    if start_menu:
        create_shortcut(start_dir / f"{APP_NAME}.lnk", pythonw, arguments, target, pythonw)
        create_shortcut(start_dir / f"退出 {APP_NAME}.lnk", target / "关闭 File Governance.cmd", "", target, target / "关闭 File Governance.cmd")
        create_shortcut(start_dir / f"卸载 {APP_NAME}.lnk", target / "Uninstall.exe", "--uninstall", target, target / "Uninstall.exe")


def register_uninstall(target: Path) -> None:
    key_path = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{APP_ID}"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path) as key:
        values = {
            "DisplayName": APP_NAME, "DisplayVersion": VERSION,
            "Publisher": APP_NAME, "InstallLocation": str(target),
            "DisplayIcon": str(target / "runtime" / "pythonw.exe"),
            "UninstallString": f'"{target / "Uninstall.exe"}" --uninstall',
            "NoModify": 1, "NoRepair": 1,
        }
        for name, value in values.items():
            kind = winreg.REG_DWORD if isinstance(value, int) else winreg.REG_SZ
            winreg.SetValueEx(key, name, 0, kind, value)


def remove_registration_and_shortcuts() -> None:
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{APP_ID}")
    except FileNotFoundError:
        pass
    start_dir = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming"))) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / APP_NAME
    for path in (Path.home() / "Desktop" / f"{APP_NAME}.lnk", start_dir):
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        elif path.exists():
            path.unlink()


def install(target: Path, *, desktop: bool = True, start_menu: bool = True, launch: bool = False) -> dict:
    target = target.resolve()
    validate_target(target)
    if (target / MARKER).exists():
        stop_installed_app(target)
    if target.exists():
        shutil.rmtree(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    source = payload_dir()
    if not (source / "runtime" / "python.exe").is_file():
        raise RuntimeError("安装包内容不完整，请重新下载安装包。")
    shutil.copytree(source, target)
    (target / MARKER).write_text(json.dumps({"product": APP_ID, "version": VERSION}, indent=2), encoding="utf-8")
    shutil.copy2(Path(sys.executable).resolve(), target / "Uninstall.exe")
    create_shortcuts(target, desktop, start_menu)
    if desktop or start_menu:
        register_uninstall(target)
    if launch:
        subprocess.Popen([
            str(target / "runtime" / "pythonw.exe"), "-m", "file_governance.adapters.cli", "ui",
        ], cwd=target)
    return {"installed": True, "location": str(target), "data_preserved": True}


def uninstall(target: Path) -> dict:
    target = target.resolve()
    if not (target / MARKER).is_file():
        raise RuntimeError("没有找到本程序的安装记录，未删除任何文件夹。")
    stop_installed_app(target)
    remove_registration_and_shortcuts()
    escaped = str(target).replace("'", "''")
    subprocess.Popen([
        "powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command",
        f"Start-Sleep -Seconds 2; Remove-Item -LiteralPath '{escaped}' -Recurse -Force",
    ], close_fds=True)
    return {"uninstalled": True, "management_data_preserved": True}


def run_gui() -> None:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root = tk.Tk()
    root.title("安装 File Governance")
    root.geometry("620x410")
    root.minsize(560, 360)
    root.configure(padx=28, pady=20)
    # 先安置底部操作区，避免高 DPI 或较大系统字体把主按钮挤出窗口。
    actions = tk.Frame(root)
    actions.pack(side="bottom", fill="x", pady=(8, 0))
    progress = ttk.Progressbar(root, mode="indeterminate")
    progress.pack(side="bottom", fill="x", pady=(8, 8))
    target_var = tk.StringVar(value=str(default_target()))
    desktop_var = tk.BooleanVar(value=True)
    start_menu_var = tk.BooleanVar(value=True)
    launch_var = tk.BooleanVar(value=True)
    status_var = tk.StringVar(value="安装位置只保存程序；你的管理数据和规则会保留。")

    tk.Label(root, text="File Governance", font=("Microsoft YaHei UI", 20, "bold")).pack(anchor="w")
    tk.Label(root, text="文件与磁盘管理 · 会话诊断与本机安全操作", font=("Microsoft YaHei UI", 11)).pack(anchor="w", pady=(3, 16))
    tk.Label(root, text="安装到这个文件夹", font=("Microsoft YaHei UI", 10)).pack(anchor="w")
    row = tk.Frame(root)
    row.pack(fill="x", pady=(7, 14))
    tk.Entry(row, textvariable=target_var).pack(side="left", fill="x", expand=True)
    tk.Button(row, text="浏览…", command=lambda: target_var.set(filedialog.askdirectory() or target_var.get())).pack(side="left", padx=(8, 0))
    tk.Checkbutton(root, text="创建桌面快捷方式", variable=desktop_var).pack(anchor="w")
    tk.Checkbutton(root, text="添加到开始菜单", variable=start_menu_var).pack(anchor="w")
    tk.Checkbutton(root, text="安装完成后打开", variable=launch_var).pack(anchor="w", pady=(0, 12))
    tk.Label(root, textvariable=status_var, wraplength=560, justify="left", fg="#42605a").pack(anchor="w", fill="x")
    button = tk.Button(actions, text="立即安装", font=("Microsoft YaHei UI", 11, "bold"), bg="#087f5b", fg="white", padx=24, pady=8)
    button.pack(side="right")

    def worker() -> None:
        try:
            result = install(Path(target_var.get()), desktop=desktop_var.get(), start_menu=start_menu_var.get(), launch=launch_var.get())
        except Exception as exc:
            message = str(exc)
            root.after(0, lambda: (progress.stop(), button.configure(state="normal"), status_var.set(message), messagebox.showerror("安装未完成", message)))
        else:
            root.after(0, lambda: (progress.stop(), status_var.set("安装完成，可以从桌面或开始菜单打开。"), messagebox.showinfo("安装完成", f"已安装到：\n{result['location']}"), root.destroy()))

    def start() -> None:
        button.configure(state="disabled")
        status_var.set("正在安装全部组件，请稍候……")
        progress.start(12)
        threading.Thread(target=worker, daemon=True).start()

    button.configure(command=start)
    root.mainloop()


def main() -> None:
    parser = argparse.ArgumentParser(description="File Governance 安装程序")
    parser.add_argument("--install", action="store_true")
    parser.add_argument("--uninstall", action="store_true")
    parser.add_argument("--target", type=Path)
    parser.add_argument("--no-shortcuts", action="store_true")
    parser.add_argument("--no-launch", action="store_true")
    args = parser.parse_args()
    if args.uninstall:
        result = uninstall(args.target or Path(sys.executable).resolve().parent)
        if sys.stdout:
            print(json.dumps(result, ensure_ascii=False))
        return
    if args.install:
        result = install(args.target or default_target(), desktop=not args.no_shortcuts,
                         start_menu=not args.no_shortcuts, launch=not args.no_launch)
        if sys.stdout:
            print(json.dumps(result, ensure_ascii=False))
        return
    run_gui()


if __name__ == "__main__":
    main()
