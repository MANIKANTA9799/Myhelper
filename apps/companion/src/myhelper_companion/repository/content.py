from __future__ import annotations

import os
from pathlib import Path
import stat
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myhelper_companion.repository.scanner import FileEntry


def _windows_handle_path(fd: int) -> str:
    import ctypes
    from ctypes import wintypes
    import msvcrt
    import ntpath

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    get_path = kernel.GetFinalPathNameByHandleW
    get_path.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
    get_path.restype = wintypes.DWORD
    buffer = ctypes.create_unicode_buffer(32768)
    length = get_path(msvcrt.get_osfhandle(fd), buffer, len(buffer), 0)
    if not length or length >= len(buffer):
        raise OSError("Cannot verify file handle")
    path = buffer.value
    slash = chr(92)
    prefix = slash * 2 + "?" + slash
    if path.startswith(prefix + "UNC" + slash):
        path = slash * 2 + path[len(prefix) + 4:]
    elif path.startswith(prefix):
        path = path[len(prefix):]
    return ntpath.normcase(ntpath.normpath(path))


def _open_project_file(root: Path, relative: str) -> int:
    parts = relative.split("/")
    if any(part in ("", ".", "..") or chr(92) in part for part in parts):
        raise OSError("Invalid project path")

    if os.name == "nt":
        fd = os.open(root.joinpath(*parts), os.O_RDONLY | os.O_BINARY)
        try:
            expected = os.path.normcase(os.path.normpath(str(root.joinpath(*parts))))
            if _windows_handle_path(fd) != expected:
                raise OSError("File handle points outside the expected path")
            return fd
        except BaseException:
            os.close(fd)
            raise

    # Open each directory relative to the preceding handle without following links.
    if os.open not in os.supports_dir_fd or not hasattr(os, "O_NOFOLLOW"):
        raise OSError("Safe file access is unavailable on this platform")
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open(root, directory_flags)
    try:
        for part in parts[:-1]:
            child = os.open(part, directory_flags, dir_fd=directory)
            os.close(directory)
            directory = child
        return os.open(
            parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
        )
    finally:
        os.close(directory)


def read_project_text(root: Path, entry: FileEntry, max_bytes: int) -> str | None:
    """Read a verified, bounded UTF-8 file, or return None if it is unavailable."""
    if entry.size_bytes > max_bytes:
        return None
    try:
        fd = _open_project_file(root, entry.path)
        try:
            before = os.fstat(fd)
            if (not stat.S_ISREG(before.st_mode) or before.st_size != entry.size_bytes
                    or before.st_mtime_ns != entry.modified_time_ns):
                return None
            with os.fdopen(fd, "rb", closefd=False) as stream:
                data = stream.read(max_bytes + 1)
            after = os.fstat(fd)
            if (len(data) > max_bytes or len(data) != before.st_size
                    or after.st_size != before.st_size or after.st_mtime_ns != before.st_mtime_ns
                    or b"\x00" in data):
                return None
            return data.decode("utf-8-sig")
        finally:
            os.close(fd)
    except (OSError, UnicodeError, ValueError):
        return None


def read_ignore_text(root: Path, relative: str) -> str:
    """Read bounded ignore rules through a verified file handle."""
    fd = _open_project_file(root, relative)
    try:
        before = os.fstat(fd)
        limit = 1_000_000
        if not stat.S_ISREG(before.st_mode) or before.st_size > limit:
            raise OSError("Ignore file is not a supported regular file")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            data = stream.read(limit + 1)
        after = os.fstat(fd)
        if (len(data) > limit or len(data) != before.st_size
                or after.st_size != before.st_size or after.st_mtime_ns != before.st_mtime_ns):
            raise OSError("Ignore file changed while reading")
        return data.decode("utf-8-sig")
    finally:
        os.close(fd)
