from __future__ import annotations

import ctypes
import hashlib
import os
import stat
import uuid
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

from file_governance.core.paths import file_identity
from file_governance.errors import AppError, ErrorCode

if os.name == "nt":
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
DELETE = 0x00010000
FILE_WRITE_ATTRIBUTES = 0x0100
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
OPEN_EXISTING = 3
FILE_ATTRIBUTE_DIRECTORY = 0x00000010
FILE_ATTRIBUTE_REPARSE_POINT = 0x00000400
FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value
FILE_RENAME_INFO_EX = 22
FILE_DISPOSITION_INFO_EX = 21
FILE_DISPOSITION_FLAG_DELETE = 0x00000001
FILE_DISPOSITION_FLAG_POSIX_SEMANTICS = 0x00000002
FILE_BASIC_INFO_CLASS = 0
FILE_STREAM_INFO = 7
CREATE_NEW = 1
FILE_BEGIN = 0
WRITE_DAC = 0x00040000
WRITE_OWNER = 0x00080000
SE_FILE_OBJECT = 1
OWNER_SECURITY_INFORMATION = 0x00000001
GROUP_SECURITY_INFORMATION = 0x00000002
DACL_SECURITY_INFORMATION = 0x00000004
PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000
SE_SACL_PRESENT = 0x0010
SDDL_REVISION_1 = 1
FILE_ATTRIBUTE_READONLY = 0x00000001
FILE_ATTRIBUTE_HIDDEN = 0x00000002
FILE_ATTRIBUTE_SYSTEM = 0x00000004
FILE_ATTRIBUTE_ARCHIVE = 0x00000020
FILE_ATTRIBUTE_NORMAL = 0x00000080
FILE_ATTRIBUTE_TEMPORARY = 0x00000100
FILE_ATTRIBUTE_NOT_CONTENT_INDEXED = 0x00002000
SUPPORTED_COPY_ATTRIBUTES = (
    FILE_ATTRIBUTE_READONLY | FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM | FILE_ATTRIBUTE_ARCHIVE
    | FILE_ATTRIBUTE_NORMAL | FILE_ATTRIBUTE_TEMPORARY | FILE_ATTRIBUTE_NOT_CONTENT_INDEXED
)
COPY_CHUNK_BYTES = 1024 * 1024
WINDOWS_EPOCH_DELTA_NS = 11644473600 * 1_000_000_000


class BY_HANDLE_FILE_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("dwFileAttributes", wintypes.DWORD), ("ftCreationTime", wintypes.FILETIME),
        ("ftLastAccessTime", wintypes.FILETIME), ("ftLastWriteTime", wintypes.FILETIME),
        ("dwVolumeSerialNumber", wintypes.DWORD), ("nFileSizeHigh", wintypes.DWORD),
        ("nFileSizeLow", wintypes.DWORD), ("nNumberOfLinks", wintypes.DWORD),
        ("nFileIndexHigh", wintypes.DWORD), ("nFileIndexLow", wintypes.DWORD),
    ]


@dataclass(frozen=True)
class HandleState:
    identity: str
    size_bytes: int
    mtime_ns: int
    hardlink_count: int
    attributes: int


@dataclass
class SecuritySnapshot:
    descriptor: int
    owner: int
    group: int
    dacl: int
    text: str
    has_sacl: bool

    def close(self) -> None:
        if self.descriptor:
            kernel32.LocalFree(wintypes.LPVOID(self.descriptor))
            self.descriptor = 0


class FILE_BASIC_INFO(ctypes.Structure):
    _fields_ = [
        ("CreationTime", ctypes.c_longlong), ("LastAccessTime", ctypes.c_longlong),
        ("LastWriteTime", ctypes.c_longlong), ("ChangeTime", ctypes.c_longlong),
        ("FileAttributes", wintypes.DWORD),
    ]


def _filetime_raw(value: wintypes.FILETIME) -> int:
    return (value.dwHighDateTime << 32) | value.dwLowDateTime


def _filetime_ns(value: wintypes.FILETIME) -> int:
    return _filetime_raw(value) * 100 - WINDOWS_EPOCH_DELTA_NS


def _long_path(path: Path) -> str:
    value = str(path.absolute())
    if value.startswith("\\\\?\\"):
        return value
    if value.startswith("\\\\"):
        return "\\\\?\\UNC\\" + value[2:]
    return "\\\\?\\" + value


def _raise(code: ErrorCode, message: str, *, operation: str | None = None) -> None:
    error = ctypes.get_last_error() if os.name == "nt" else 0
    details = {"windows_error": error}
    if operation:
        details["reconciliation_required"] = True
    raise AppError(code, message, details=details, exit_code=5)


class SafeHandle:
    def __init__(self, path: Path, handle: int, state: HandleState):
        self.path = path
        self.handle = handle
        self.state = state
        self.closed = False

    def close(self) -> None:
        if not self.closed:
            kernel32.CloseHandle(wintypes.HANDLE(self.handle))
            self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class SafeSource:
    """固定根、祖先和文件句柄；关闭前其他进程不能重命名或删除这些对象。"""

    def __init__(self, chain: list[SafeHandle], file: SafeHandle):
        self.chain = chain
        self.file = file
        self.parent = chain[-1]

    def close_file(self) -> None:
        self.file.close()

    def close(self) -> None:
        self.file.close()
        for handle in reversed(self.chain):
            handle.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class WindowsSafeIO:
    """仅实现绑定句柄的 NTFS 同卷移动与永久删除，不设置不安全路径回退。"""

    def __init__(self):
        if os.name != "nt":
            raise AppError(ErrorCode.SAFE_IO_UNSUPPORTED, "此位置暂不支持安全操作，文件没有被改动。", exit_code=5)
        self._declare_functions()

    @staticmethod
    def _declare_functions() -> None:
        kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                         wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        kernel32.CreateFileW.restype = wintypes.HANDLE
        kernel32.GetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.POINTER(BY_HANDLE_FILE_INFORMATION)]
        kernel32.GetFileInformationByHandle.restype = wintypes.BOOL
        kernel32.SetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
        kernel32.SetFileInformationByHandle.restype = wintypes.BOOL
        kernel32.FlushFileBuffers.argtypes = [wintypes.HANDLE]
        kernel32.FlushFileBuffers.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.GetFileInformationByHandleEx.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID,
                                                          wintypes.DWORD]
        kernel32.GetFileInformationByHandleEx.restype = wintypes.BOOL
        kernel32.ReadFile.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
                                      ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
        kernel32.ReadFile.restype = wintypes.BOOL
        kernel32.WriteFile.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
                                       ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
        kernel32.WriteFile.restype = wintypes.BOOL
        kernel32.SetFilePointerEx.argtypes = [wintypes.HANDLE, ctypes.c_longlong,
                                              ctypes.POINTER(ctypes.c_longlong), wintypes.DWORD]
        kernel32.SetFilePointerEx.restype = wintypes.BOOL
        advapi32.GetSecurityInfo.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.DWORD,
                                             wintypes.LPVOID, wintypes.LPVOID, wintypes.LPVOID, wintypes.LPVOID,
                                             ctypes.POINTER(wintypes.LPVOID)]
        advapi32.GetSecurityInfo.restype = wintypes.DWORD
        advapi32.SetSecurityInfo.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.DWORD,
                                             wintypes.LPVOID, wintypes.LPVOID, wintypes.LPVOID, wintypes.LPVOID]
        advapi32.SetSecurityInfo.restype = wintypes.DWORD
        advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(wintypes.LPVOID), wintypes.LPVOID
        ]
        advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
        advapi32.GetSecurityDescriptorControl.argtypes = [wintypes.LPVOID, ctypes.POINTER(wintypes.WORD),
                                                          ctypes.POINTER(wintypes.DWORD)]
        advapi32.GetSecurityDescriptorControl.restype = wintypes.BOOL
        advapi32.GetSecurityDescriptorOwner.argtypes = [wintypes.LPVOID, ctypes.POINTER(wintypes.LPVOID),
                                                        ctypes.POINTER(wintypes.BOOL)]
        advapi32.GetSecurityDescriptorOwner.restype = wintypes.BOOL
        advapi32.GetSecurityDescriptorGroup.argtypes = [wintypes.LPVOID, ctypes.POINTER(wintypes.LPVOID),
                                                        ctypes.POINTER(wintypes.BOOL)]
        advapi32.GetSecurityDescriptorGroup.restype = wintypes.BOOL
        advapi32.GetSecurityDescriptorDacl.argtypes = [wintypes.LPVOID, ctypes.POINTER(wintypes.BOOL),
                                                       ctypes.POINTER(wintypes.LPVOID),
                                                       ctypes.POINTER(wintypes.BOOL)]
        advapi32.GetSecurityDescriptorDacl.restype = wintypes.BOOL
        advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [
            wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(wintypes.LPWSTR), wintypes.LPVOID
        ]
        advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW.restype = wintypes.BOOL
        kernel32.LocalFree.argtypes = [wintypes.LPVOID]
        kernel32.LocalFree.restype = wintypes.LPVOID

    def _open(self, path: Path, *, directory: bool) -> SafeHandle:
        access = GENERIC_READ | GENERIC_WRITE
        if not directory:
            access |= DELETE | FILE_WRITE_ATTRIBUTES
        flags = FILE_FLAG_OPEN_REPARSE_POINT | (FILE_FLAG_BACKUP_SEMANTICS if directory else 0)
        share = FILE_SHARE_READ | FILE_SHARE_WRITE if directory else FILE_SHARE_READ
        handle = kernel32.CreateFileW(_long_path(path), access, share, None, OPEN_EXISTING, flags, None)
        if handle == INVALID_HANDLE_VALUE:
            error = ctypes.get_last_error()
            if error in (2, 3):
                _raise(ErrorCode.SOURCE_CHANGED if not directory else ErrorCode.PATH_ESCAPE,
                       "文件或所在文件夹已经变化，未继续处理。")
            if error in (5, 32, 33):
                _raise(ErrorCode.PERMISSION_DENIED, "文件正在使用或当前权限不足，未继续处理。")
            _raise(ErrorCode.SAFE_IO_UNSUPPORTED, "无法安全打开这个位置，文件没有被改动。")
        info = BY_HANDLE_FILE_INFORMATION()
        if not kernel32.GetFileInformationByHandle(handle, ctypes.byref(info)):
            kernel32.CloseHandle(handle)
            _raise(ErrorCode.SAFE_IO_UNSUPPORTED, "无法确认文件身份，未继续处理。")
        if bool(info.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) != directory:
            kernel32.CloseHandle(handle)
            _raise(ErrorCode.SOURCE_CHANGED, "文件类型已经变化，未继续处理。")
        if info.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT:
            kernel32.CloseHandle(handle)
            _raise(ErrorCode.PATH_ESCAPE, "文件位置包含链接或挂载变化，未继续处理。")
        file_index = (info.nFileIndexHigh << 32) | info.nFileIndexLow
        try:
            path_info = os.lstat(path)
        except OSError:
            kernel32.CloseHandle(handle)
            _raise(ErrorCode.SOURCE_CHANGED, "文件位置已经变化，未继续处理。")
        if path_info.st_ino != file_index:
            kernel32.CloseHandle(handle)
            _raise(ErrorCode.SOURCE_CHANGED, "打开的对象与所选文件不一致，未继续处理。")
        identity = f"{path_info.st_dev}:{file_index}"
        state = HandleState(identity, (info.nFileSizeHigh << 32) | info.nFileSizeLow,
                            _filetime_ns(info.ftLastWriteTime), info.nNumberOfLinks, info.dwFileAttributes)
        return SafeHandle(path, handle, state)

    def open_parent_chain(self, root: dict, relative_parent: str,
                          expected_identities: dict[str, str] | None = None) -> list[SafeHandle]:
        expected_identities = expected_identities or {}
        root_handle = self._open(Path(root["path"]), directory=True)
        chain = [root_handle]
        try:
            if root_handle.state.identity != root.get("root_identity"):
                _raise(ErrorCode.ROOT_CHANGED, "所选文件夹已经变化，未继续处理。")
            current = root_handle.path
            relative = "" if relative_parent in ("", ".") else relative_parent
            accumulated: list[str] = []
            for part in relative.split("/") if relative else []:
                accumulated.append(part)
                current = current / part
                handle = self._open(current, directory=True)
                chain.append(handle)
                key = "/".join(accumulated)
                expected = expected_identities.get(key)
                if expected is None or handle.state.identity != expected or handle.state.identity == root_handle.state.identity:
                    _raise(ErrorCode.PATH_ESCAPE, "所在文件夹与检查时不同，未继续处理。")
                if expected_identities.get(".") not in (None, root_handle.state.identity):
                    _raise(ErrorCode.ROOT_CHANGED, "所选文件夹已经变化，未继续处理。")
            if relative and "." not in expected_identities:
                # 执行必须携带检查时的祖先身份；空父目录只依赖根身份。
                _raise(ErrorCode.PATH_ESCAPE, "无法确认所在文件夹，未继续处理。")
            return chain
        except Exception:
            for handle in reversed(chain):
                handle.close()
            raise

    def open_source(self, root: dict, item: dict, expected_ancestors: dict[str, str]) -> SafeSource:
        parts = item["relative_path"].split("/")
        parent = "/".join(parts[:-1])
        chain = self.open_parent_chain(root, parent, expected_ancestors)
        try:
            file = self._open(chain[-1].path / parts[-1], directory=False)
            state = file.state
            if (state.identity != item["expected_identity"] or state.size_bytes != item["size_bytes"]
                    or state.mtime_ns != int(item["expected_mtime_ns"])
                    or state.hardlink_count != item["expected_hardlink_count"]):
                file.close()
                _raise(ErrorCode.SOURCE_CHANGED, "文件已变化，未继续处理；请重新扫描并生成计划。")
            if stat.S_ISREG(os.lstat(file.path).st_mode) is False:
                file.close()
                _raise(ErrorCode.SAFE_IO_UNSUPPORTED, "这里只支持普通文件，未继续处理。")
            return SafeSource(chain, file)
        except Exception:
            for handle in reversed(chain):
                handle.close()
            raise

    def ensure_destination_absent(self, parent: list[SafeHandle], name: str) -> None:
        if os.path.lexists(parent[-1].path / name):
            raise AppError(ErrorCode.CONFLICT, "目标位置已有内容，不会覆盖。", exit_code=5)

    def probe(self, root: dict) -> None:
        chain = self.open_parent_chain(root, "", {})
        try:
            if not kernel32.FlushFileBuffers(wintypes.HANDLE(chain[-1].handle)):
                _raise(ErrorCode.SAFE_IO_UNSUPPORTED, "此位置暂不支持安全保存操作，文件没有被改动。")
        finally:
            for handle in reversed(chain):
                handle.close()

    def rename_same_volume(self, source: SafeSource, destination_parent: list[SafeHandle], name: str) -> HandleState:
        self.ensure_destination_absent(destination_parent, name)
        target = _long_path(destination_parent[-1].path / name)
        name_bytes = target.encode("utf-16-le")
        buffer = ctypes.create_string_buffer(20 + len(name_bytes) + 2)
        ctypes.c_uint32.from_buffer(buffer, 0).value = 0  # 不覆盖、不替换
        ctypes.c_void_p.from_buffer(buffer, 8).value = None
        ctypes.c_uint32.from_buffer(buffer, 16).value = len(name_bytes)
        ctypes.memmove(ctypes.addressof(buffer) + 20, name_bytes, len(name_bytes))
        if not kernel32.SetFileInformationByHandle(wintypes.HANDLE(source.file.handle), FILE_RENAME_INFO_EX,
                                                   buffer, len(buffer)):
            _raise(ErrorCode.CONFLICT, "移动没有完成，需要核对原位置和目标位置。", operation="rename")
        if not kernel32.FlushFileBuffers(wintypes.HANDLE(destination_parent[-1].handle)):
            _raise(ErrorCode.INTERNAL_ERROR, "移动后无法确认保存状态，已停止后续操作。", operation="flush")
        if source.parent.handle != destination_parent[-1].handle and not kernel32.FlushFileBuffers(
                wintypes.HANDLE(source.parent.handle)):
            _raise(ErrorCode.INTERNAL_ERROR, "移动后无法确认原文件夹状态，已停止后续操作。", operation="flush")
        return source.file.state

    def preflight_cross_volume(self, source: SafeSource) -> None:
        """只读检查完整保真能力；不能满足时在创建目标副本前拒绝。"""
        attributes = source.file.state.attributes
        if attributes & ~SUPPORTED_COPY_ATTRIBUTES:
            raise AppError(ErrorCode.SAFE_IO_UNSUPPORTED,
                           "文件含有压缩、加密、稀疏或其他特殊属性，暂不支持跨盘完整移动；原文件未改动。", exit_code=5)
        if source.file.state.hardlink_count != 1:
            raise AppError(ErrorCode.SAFE_IO_UNSUPPORTED,
                           "文件还有其他硬链接名称，暂不支持跨盘完整移动；原文件未改动。", exit_code=5)
        self._require_only_main_stream(source.file.handle)
        security = self._security_snapshot(source.file.handle)
        try:
            if security.has_sacl:
                raise AppError(ErrorCode.SAFE_IO_UNSUPPORTED,
                               "文件含系统审核设置，暂不支持跨盘完整移动；原文件未改动。", exit_code=5)
        finally:
            security.close()

    def move_cross_volume(self, source: SafeSource, destination_parent: list[SafeHandle], name: str, *,
                          record_stage: Callable[[str, dict[str, object]], None],
                          checkpoint: Callable[[], None]) -> HandleState:
        """源句柄→排他临时副本→完整校验→不覆盖发布→最后删除源。"""
        self.preflight_cross_volume(source)
        self.ensure_destination_absent(destination_parent, name)
        original_info = self._info(source.file.handle)
        temporary_name = f".{name}.file-governance-{uuid.uuid4().hex}.tmp"
        temporary_path = destination_parent[-1].path / temporary_name
        final_path = destination_parent[-1].path / name
        record_stage("copying", {"temporary_path": str(temporary_path)})
        target = self._create_exclusive(temporary_path)
        published = False
        try:
            digest = self._copy_main_stream(source.file.handle, target.handle, source.file.state.size_bytes,
                                            checkpoint)
            self._copy_security(source.file.handle, target)
            self._verify_copy(source, target, original_info, digest)
            record_stage("copy_verified", {"verification_sha256": digest})

            self.ensure_destination_absent(destination_parent, name)
            self._assert_source_unchanged(source, original_info)
            self._rename_open_file(target.handle, destination_parent, name)
            published = True
            if not kernel32.FlushFileBuffers(wintypes.HANDLE(destination_parent[-1].handle)):
                _raise(ErrorCode.INTERNAL_ERROR, "目标文件已生成，但文件夹保存状态无法确认；原文件仍保留，请核对两个副本。",
                       operation="flush")
            final_info = os.lstat(final_path)
            if f"{final_info.st_dev}:{final_info.st_ino}" != target.state.identity:
                _raise(ErrorCode.INTERNAL_ERROR, "目标位置核验不一致；原文件仍保留，请核对两个副本。",
                       operation="publish")
            self._record_commit_stage(record_stage, "destination_committed",
                                      {"destination_identity": target.state.identity})

            self._assert_source_unchanged(source, original_info)
            self.delete_permanently(source)
            self._record_commit_stage(record_stage, "source_removed", {})
            return target.state
        except AppError as exc:
            if published and not exc.details.get("reconciliation_required"):
                raise AppError(exc.code, exc.message,
                               details={**exc.details, "reconciliation_required": True,
                                        "temporary_path": str(temporary_path)},
                               exit_code=exc.exit_code) from exc
            if not exc.details.get("temporary_path"):
                exc.details["temporary_path"] = str(temporary_path)
            raise
        except Exception as exc:
            raise AppError(ErrorCode.INTERNAL_ERROR,
                           "跨盘移动中断，请核对原位置和目标位置。" if published else
                           "跨盘复制没有完成，原文件仍在；临时副本位置已记录在任务中。",
                           details={"reconciliation_required": published, "temporary_path": str(temporary_path)},
                           exit_code=5) from exc
        finally:
            target.close()

    def _create_exclusive(self, path: Path) -> SafeHandle:
        access = (GENERIC_READ | GENERIC_WRITE | DELETE | FILE_WRITE_ATTRIBUTES | WRITE_DAC | WRITE_OWNER)
        handle = kernel32.CreateFileW(_long_path(path), access, FILE_SHARE_READ, None, CREATE_NEW,
                                      FILE_FLAG_OPEN_REPARSE_POINT, None)
        if handle == INVALID_HANDLE_VALUE:
            error = ctypes.get_last_error()
            code = ErrorCode.CONFLICT if error == 80 else ErrorCode.PERMISSION_DENIED if error in (5, 32, 33) else ErrorCode.SAFE_IO_UNSUPPORTED
            message = "临时副本位置已有内容，不会覆盖。" if error == 80 else "无法创建安全临时副本，原文件未改动。"
            raise AppError(code, message, details={"windows_error": error}, exit_code=5)
        info = BY_HANDLE_FILE_INFORMATION()
        if not kernel32.GetFileInformationByHandle(handle, ctypes.byref(info)):
            kernel32.CloseHandle(handle)
            _raise(ErrorCode.SAFE_IO_UNSUPPORTED, "无法确认临时副本身份，原文件未改动。")
        try:
            path_info = os.lstat(path)
        except OSError:
            kernel32.CloseHandle(handle)
            _raise(ErrorCode.INTERNAL_ERROR, "临时副本位置无法核验，原文件未改动。")
        file_index = (info.nFileIndexHigh << 32) | info.nFileIndexLow
        if path_info.st_ino != file_index or info.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT:
            kernel32.CloseHandle(handle)
            _raise(ErrorCode.PATH_ESCAPE, "临时副本位置发生异常变化，原文件未改动。")
        state = HandleState(f"{path_info.st_dev}:{file_index}",
                            (info.nFileSizeHigh << 32) | info.nFileSizeLow,
                            _filetime_ns(info.ftLastWriteTime), info.nNumberOfLinks, info.dwFileAttributes)
        return SafeHandle(path, handle, state)

    def _copy_main_stream(self, source_handle: int, target_handle: int, expected_size: int,
                          checkpoint: Callable[[], None]) -> str:
        self._seek_start(source_handle)
        self._seek_start(target_handle)
        digest = hashlib.sha256()
        buffer = ctypes.create_string_buffer(COPY_CHUNK_BYTES)
        remaining = expected_size
        while remaining:
            checkpoint()
            requested = min(remaining, COPY_CHUNK_BYTES)
            read = wintypes.DWORD()
            if not kernel32.ReadFile(wintypes.HANDLE(source_handle), buffer, requested, ctypes.byref(read), None):
                _raise(ErrorCode.PERMISSION_DENIED, "读取原文件失败，原文件未改动；临时副本已保留。")
            if read.value == 0:
                raise AppError(ErrorCode.SOURCE_CHANGED, "原文件读取长度发生变化，已停止；临时副本已保留。", exit_code=5)
            digest.update(buffer.raw[:read.value])
            offset = 0
            while offset < read.value:
                written = wintypes.DWORD()
                if not kernel32.WriteFile(wintypes.HANDLE(target_handle), ctypes.byref(buffer, offset),
                                          read.value - offset, ctypes.byref(written), None) or written.value == 0:
                    _raise(ErrorCode.INTERNAL_ERROR, "写入临时副本失败，原文件未改动；临时副本已保留。")
                offset += written.value
            remaining -= read.value
        if not kernel32.FlushFileBuffers(wintypes.HANDLE(target_handle)):
            _raise(ErrorCode.INTERNAL_ERROR, "临时副本无法确认保存状态，原文件未改动；临时副本已保留。")
        target_digest = self._hash_handle(target_handle, expected_size)
        if target_digest != digest.hexdigest():
            raise AppError(ErrorCode.INTERNAL_ERROR, "临时副本内容校验不一致，原文件未改动；临时副本已保留。", exit_code=5)
        return digest.hexdigest()

    def _hash_handle(self, handle: int, expected_size: int) -> str:
        self._seek_start(handle)
        digest = hashlib.sha256()
        buffer = ctypes.create_string_buffer(COPY_CHUNK_BYTES)
        remaining = expected_size
        while remaining:
            read = wintypes.DWORD()
            if not kernel32.ReadFile(wintypes.HANDLE(handle), buffer, min(remaining, COPY_CHUNK_BYTES),
                                     ctypes.byref(read), None) or read.value == 0:
                _raise(ErrorCode.INTERNAL_ERROR, "无法重新读取临时副本进行校验，原文件未改动。")
            digest.update(buffer.raw[:read.value])
            remaining -= read.value
        extra = wintypes.DWORD()
        if not kernel32.ReadFile(wintypes.HANDLE(handle), buffer, 1, ctypes.byref(extra), None) or extra.value:
            raise AppError(ErrorCode.INTERNAL_ERROR, "临时副本长度与源文件不一致，原文件未改动。", exit_code=5)
        return digest.hexdigest()

    def _verify_copy(self, source: SafeSource, target: SafeHandle,
                     original_info: BY_HANDLE_FILE_INFORMATION, digest: str) -> None:
        del digest  # 摘要已在复制阶段双向核对，这里复核元数据和权限。
        self._assert_source_unchanged(source, original_info)
        self._apply_basic_info(target.handle, original_info)
        if not kernel32.FlushFileBuffers(wintypes.HANDLE(target.handle)):
            _raise(ErrorCode.INTERNAL_ERROR, "临时副本属性无法确认保存状态，原文件未改动。")
        target_info = self._info(target.handle)
        for source_time, target_time in ((original_info.ftCreationTime, target_info.ftCreationTime),
                                         (original_info.ftLastAccessTime, target_info.ftLastAccessTime),
                                         (original_info.ftLastWriteTime, target_info.ftLastWriteTime)):
            if _filetime_raw(source_time) != _filetime_raw(target_time):
                raise AppError(ErrorCode.INTERNAL_ERROR, "临时副本时间信息校验不一致，原文件未改动。", exit_code=5)
        expected_attributes = original_info.dwFileAttributes & SUPPORTED_COPY_ATTRIBUTES
        actual_attributes = target_info.dwFileAttributes & SUPPORTED_COPY_ATTRIBUTES
        if expected_attributes != actual_attributes or target_info.dwFileAttributes & ~SUPPORTED_COPY_ATTRIBUTES:
            raise AppError(ErrorCode.SAFE_IO_UNSUPPORTED,
                           "目标位置改变了文件属性，无法完整保留；原文件未改动。", exit_code=5)
        if ((target_info.nFileSizeHigh << 32) | target_info.nFileSizeLow) != source.file.state.size_bytes:
            raise AppError(ErrorCode.INTERNAL_ERROR, "临时副本大小校验不一致，原文件未改动。", exit_code=5)
        self._require_only_main_stream(target.handle)
        source_security = self._security_snapshot(source.file.handle)
        target_security = self._security_snapshot(target.handle)
        try:
            if (source_security.has_sacl or target_security.has_sacl
                    or self._security_comparison_text(source_security.text)
                    != self._security_comparison_text(target_security.text)):
                raise AppError(ErrorCode.SAFE_IO_UNSUPPORTED,
                               "目标位置无法完整保留文件权限或审核设置，原文件未改动。",
                               details={"source_has_sacl": source_security.has_sacl,
                                        "target_has_sacl": target_security.has_sacl}, exit_code=5)
        finally:
            source_security.close()
            target_security.close()

    @staticmethod
    def _security_ace_text(value: str) -> str:
        """把继承而来的 ACE 实体化；ID 只记录来源，不改变当前文件的有效权限。"""
        marker = value.find("D:")
        if marker < 0:
            return value
        ace_start = value.find("(", marker)
        if ace_start < 0:
            return value
        result = [value[:ace_start]]
        remainder = value[ace_start:]
        while remainder:
            if not remainder.startswith("(") or ")" not in remainder:
                result.append(remainder)
                break
            ace, remainder = remainder[1:].split(")", 1)
            fields = ace.split(";")
            if len(fields) > 1:
                fields[1] = fields[1].replace("ID", "")
            result.append("(" + ";".join(fields) + ")")
        return "".join(result)

    @classmethod
    def _security_comparison_text(cls, value: str) -> str:
        # AI／P 描述 ACL 如何继承，ID 描述 ACE 来源；跨卷复制必须比较实体化后的有效权限。
        value = cls._security_ace_text(value)
        marker = value.find("D:")
        if marker < 0:
            return value
        ace_start = value.find("(", marker)
        if ace_start < 0:
            return value
        flags = value[marker + 2:ace_start].replace("AI", "").replace("P", "")
        return value[:marker + 2] + flags + value[ace_start:]

    @classmethod
    def _security_copy_text(cls, value: str) -> str:
        value = cls._security_ace_text(value)
        marker = value.find("D:")
        if marker < 0:
            raise AppError(ErrorCode.SAFE_IO_UNSUPPORTED, "无法完整转换文件权限，原文件未改动。", exit_code=5)
        ace_start = value.find("(", marker)
        if ace_start < 0:
            raise AppError(ErrorCode.SAFE_IO_UNSUPPORTED, "文件权限设置过于特殊，暂不支持跨盘完整移动。", exit_code=5)
        flags = value[marker + 2:ace_start].replace("AI", "")
        if "P" not in flags:
            flags += "P"
        # 禁止目标父目录重新注入另一套继承权限；源的有效 ACE 已逐项实体化。
        return value[:marker + 2] + flags + value[ace_start:]

    def _copy_security(self, source_handle: int, target: SafeHandle) -> None:
        security = self._security_snapshot(source_handle)
        descriptor = wintypes.LPVOID()
        try:
            copy_text = self._security_copy_text(security.text)
            if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
                    copy_text, SDDL_REVISION_1, ctypes.byref(descriptor), None) or not descriptor.value:
                _raise(ErrorCode.SAFE_IO_UNSUPPORTED, "无法完整转换文件权限，原文件未改动；临时副本已保留。")
            owner = wintypes.LPVOID()
            group = wintypes.LPVOID()
            dacl = wintypes.LPVOID()
            defaulted = wintypes.BOOL()
            present = wintypes.BOOL()
            if (not advapi32.GetSecurityDescriptorOwner(descriptor, ctypes.byref(owner), ctypes.byref(defaulted))
                    or not advapi32.GetSecurityDescriptorGroup(descriptor, ctypes.byref(group), ctypes.byref(defaulted))
                    or not advapi32.GetSecurityDescriptorDacl(
                        descriptor, ctypes.byref(present), ctypes.byref(dacl), ctypes.byref(defaulted))
                    or not owner.value or not group.value or not present.value):
                raise AppError(ErrorCode.SAFE_IO_UNSUPPORTED,
                               "无法核验转换后的文件权限，原文件未改动。", exit_code=5)
            result = advapi32.SetSecurityInfo(
                wintypes.HANDLE(target.handle), SE_FILE_OBJECT,
                OWNER_SECURITY_INFORMATION | GROUP_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION
                | PROTECTED_DACL_SECURITY_INFORMATION,
                owner, group, dacl, None)
            if result != 0:
                raise AppError(ErrorCode.PERMISSION_DENIED,
                               "无法完整复制文件权限，原文件未改动；临时副本已保留。",
                               details={"windows_error": result}, exit_code=5)
        finally:
            if descriptor.value:
                kernel32.LocalFree(descriptor)
            security.close()

    def _security_snapshot(self, handle: int) -> SecuritySnapshot:
        descriptor = wintypes.LPVOID()
        info = OWNER_SECURITY_INFORMATION | GROUP_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION
        result = advapi32.GetSecurityInfo(wintypes.HANDLE(handle), SE_FILE_OBJECT, info, None, None, None, None,
                                          ctypes.byref(descriptor))
        if result != 0 or not descriptor.value:
            raise AppError(ErrorCode.PERMISSION_DENIED, "无法读取完整的文件权限，未继续跨盘移动。",
                           details={"windows_error": result}, exit_code=5)
        try:
            control = wintypes.WORD()
            revision = wintypes.DWORD()
            owner = wintypes.LPVOID()
            group = wintypes.LPVOID()
            dacl = wintypes.LPVOID()
            defaulted = wintypes.BOOL()
            present = wintypes.BOOL()
            if not advapi32.GetSecurityDescriptorControl(descriptor, ctypes.byref(control), ctypes.byref(revision)):
                _raise(ErrorCode.SAFE_IO_UNSUPPORTED, "无法确认文件审核设置，未继续跨盘移动。")
            if (not advapi32.GetSecurityDescriptorOwner(descriptor, ctypes.byref(owner), ctypes.byref(defaulted))
                    or not advapi32.GetSecurityDescriptorGroup(descriptor, ctypes.byref(group), ctypes.byref(defaulted))
                    or not advapi32.GetSecurityDescriptorDacl(descriptor, ctypes.byref(present), ctypes.byref(dacl),
                                                              ctypes.byref(defaulted))
                    or not owner.value or not group.value or not present.value):
                raise AppError(ErrorCode.SAFE_IO_UNSUPPORTED,
                               "文件权限设置过于特殊，暂不支持跨盘完整移动。", exit_code=5)
            text_pointer = wintypes.LPWSTR()
            if not advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW(
                    descriptor, SDDL_REVISION_1, info, ctypes.byref(text_pointer), None) or not text_pointer.value:
                _raise(ErrorCode.SAFE_IO_UNSUPPORTED, "无法生成权限校验信息，未继续跨盘移动。")
            try:
                text = str(text_pointer.value)
            finally:
                kernel32.LocalFree(ctypes.cast(text_pointer, wintypes.LPVOID))
            return SecuritySnapshot(descriptor.value, owner.value, group.value, dacl.value, text,
                                    bool(control.value & SE_SACL_PRESENT))
        except Exception:
            kernel32.LocalFree(descriptor)
            raise

    def _require_only_main_stream(self, handle: int) -> None:
        buffer = ctypes.create_string_buffer(64 * 1024)
        if not kernel32.GetFileInformationByHandleEx(wintypes.HANDLE(handle), FILE_STREAM_INFO,
                                                     buffer, len(buffer)):
            _raise(ErrorCode.SAFE_IO_UNSUPPORTED, "无法完整检查文件附加数据，未继续跨盘移动。")
        offset = 0
        while True:
            next_offset = ctypes.c_uint32.from_buffer(buffer, offset).value
            name_length = ctypes.c_uint32.from_buffer(buffer, offset + 4).value
            stream_name = buffer.raw[offset + 24:offset + 24 + name_length].decode("utf-16-le")
            if stream_name != "::$DATA":
                raise AppError(ErrorCode.SAFE_IO_UNSUPPORTED,
                               "文件含附加数据流，当前跨盘移动会拒绝处理以保留全部信息；同盘移动不受影响。", exit_code=5)
            if not next_offset:
                break
            offset += next_offset

    def _assert_source_unchanged(self, source: SafeSource,
                                 original_info: BY_HANDLE_FILE_INFORMATION) -> None:
        current = self._info(source.file.handle)
        if (current.nFileSizeHigh != original_info.nFileSizeHigh or current.nFileSizeLow != original_info.nFileSizeLow
                or _filetime_raw(current.ftLastWriteTime) != _filetime_raw(original_info.ftLastWriteTime)
                or current.nNumberOfLinks != original_info.nNumberOfLinks
                or current.dwFileAttributes != original_info.dwFileAttributes):
            raise AppError(ErrorCode.SOURCE_CHANGED, "原文件在处理期间发生变化，已停止；请核对两个位置。", exit_code=5)
        self._require_only_main_stream(source.file.handle)

    @staticmethod
    def _info(handle: int) -> BY_HANDLE_FILE_INFORMATION:
        info = BY_HANDLE_FILE_INFORMATION()
        if not kernel32.GetFileInformationByHandle(wintypes.HANDLE(handle), ctypes.byref(info)):
            _raise(ErrorCode.SAFE_IO_UNSUPPORTED, "无法复核文件当前状态，已停止。")
        return info

    @staticmethod
    def _seek_start(handle: int) -> None:
        position = ctypes.c_longlong()
        if not kernel32.SetFilePointerEx(wintypes.HANDLE(handle), 0, ctypes.byref(position), FILE_BEGIN):
            _raise(ErrorCode.SAFE_IO_UNSUPPORTED, "无法定位文件读取位置，原文件未改动。")

    @staticmethod
    def _apply_basic_info(handle: int, source: BY_HANDLE_FILE_INFORMATION) -> None:
        basic = FILE_BASIC_INFO(_filetime_raw(source.ftCreationTime), _filetime_raw(source.ftLastAccessTime),
                                _filetime_raw(source.ftLastWriteTime), -1,
                                source.dwFileAttributes & SUPPORTED_COPY_ATTRIBUTES)
        if not kernel32.SetFileInformationByHandle(wintypes.HANDLE(handle), FILE_BASIC_INFO_CLASS,
                                                   ctypes.byref(basic), ctypes.sizeof(basic)):
            _raise(ErrorCode.PERMISSION_DENIED, "无法完整复制文件时间和属性，原文件未改动。")

    @staticmethod
    def _record_commit_stage(record_stage: Callable[[str, dict[str, object]], None], stage: str,
                             evidence: dict[str, object]) -> None:
        try:
            record_stage(stage, evidence)
        except AppError as exc:
            raise AppError(exc.code, exc.message, details={**exc.details, "reconciliation_required": True},
                           exit_code=exc.exit_code) from exc

    def _rename_open_file(self, handle: int, destination_parent: list[SafeHandle], name: str) -> None:
        target = _long_path(destination_parent[-1].path / name)
        name_bytes = target.encode("utf-16-le")
        buffer = ctypes.create_string_buffer(20 + len(name_bytes) + 2)
        ctypes.c_uint32.from_buffer(buffer, 0).value = 0
        ctypes.c_void_p.from_buffer(buffer, 8).value = None
        ctypes.c_uint32.from_buffer(buffer, 16).value = len(name_bytes)
        ctypes.memmove(ctypes.addressof(buffer) + 20, name_bytes, len(name_bytes))
        if not kernel32.SetFileInformationByHandle(wintypes.HANDLE(handle), FILE_RENAME_INFO_EX,
                                                   buffer, len(buffer)):
            _raise(ErrorCode.CONFLICT, "目标发布没有完成，需要核对原位置和临时副本。", operation="rename")

    def delete_permanently(self, source: SafeSource) -> None:
        flags = ctypes.c_uint32(FILE_DISPOSITION_FLAG_DELETE | FILE_DISPOSITION_FLAG_POSIX_SEMANTICS)
        if not kernel32.SetFileInformationByHandle(wintypes.HANDLE(source.file.handle), FILE_DISPOSITION_INFO_EX,
                                                   ctypes.byref(flags), ctypes.sizeof(flags)):
            _raise(ErrorCode.PERMISSION_DENIED, "删除没有完成，需要核对文件当前状态。", operation="delete")
        source_path = source.file.path
        source.close_file()
        if os.path.lexists(source_path):
            _raise(ErrorCode.INTERNAL_ERROR, "文件仍在原位置，已停止后续操作并等待核对。", operation="delete")
        if not kernel32.FlushFileBuffers(wintypes.HANDLE(source.parent.handle)):
            _raise(ErrorCode.INTERNAL_ERROR, "删除后无法确认文件夹保存状态，已停止后续操作。", operation="flush")


def expected_ancestors(root: Path, relative_path: str) -> dict[str, str]:
    """在预演中记录源/目标祖先身份；执行句柄必须与之完全一致。"""
    parts = relative_path.split("/")[:-1]
    result = {".": file_identity(os.lstat(root)) or ""}
    current = root
    walked: list[str] = []
    for part in parts:
        current = current / part
        walked.append(part)
        info = os.lstat(current)
        if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode):
            raise AppError(ErrorCode.PATH_ESCAPE, "文件位置包含链接或挂载变化，未继续处理。", exit_code=4)
        result["/".join(walked)] = file_identity(info) or ""
    if any(not value for value in result.values()):
        raise AppError(ErrorCode.SAFE_IO_UNSUPPORTED, "无法确认所在文件夹身份，未继续处理。", exit_code=5)
    return result
