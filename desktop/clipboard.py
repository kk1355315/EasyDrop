"""Windows clipboard support for text, original files and bitmap pasting."""
from __future__ import annotations

import io
import logging
import os
from pathlib import Path
import struct
import time


def file_drop_payload(paths: list[Path]) -> bytes:
    if not paths:
        raise ValueError("没有可复制的文件")
    names = "\0".join(str(path.resolve()) for path in paths) + "\0\0"
    # DROPFILES: pFiles, POINT.x/y, fNC, fWide. Unicode paths, double NUL terminator.
    return struct.pack("<IiiII", 20, 0, 0, 0, 1) + names.encode("utf-16-le")


def copy_files(paths: list[Path]) -> None:
    if not paths:
        return
    if os.name != "nt":
        raise OSError("文件剪贴板只支持 Windows")
    for path in paths:
        if not path.is_file():
            raise FileNotFoundError(path)

    # A locked desktop can deny access. Avoid decoding a large photo on each retry.
    import ctypes as c
    user = c.WinDLL("user32", use_last_error=True)
    if user.OpenClipboard(None):
        user.CloseClipboard()
    elif c.get_last_error() == 5:
        raise PermissionError("当前桌面暂不可用")
    images = []
    if len(paths) == 1:
        try:
            images = image_formats(paths[0])
        except Exception:
            logging.exception("无法生成位图，仍复制原始图片文件")
    try:
        _write(file_drop_payload(paths), False, images)
    except (MemoryError, OSError):
        if not images:
            raise
        _write(file_drop_payload(paths), False)


def image_formats(path: Path) -> list[tuple[int | str, bytes]]:
    """CF_DIB for editors, PNG for transparency. Never modify the saved file."""
    from PIL import Image, ImageOps
    with Image.open(path) as source:
        if source.width * source.height > 40_000_000:
            return []
        image = ImageOps.exif_transpose(source)
        alpha = "A" in image.getbands() or "transparency" in image.info
        result = []
        if alpha:
            rgba = image.convert("RGBA")
            png = io.BytesIO()
            rgba.save(png, "PNG")
            result.append(("PNG", png.getvalue()))
            rgb = Image.new("RGB", image.size, "white")
            rgb.paste(rgba, mask=rgba.getchannel("A"))
        else:
            rgb = image.convert("RGB")
        bmp = io.BytesIO()
        rgb.save(bmp, "BMP")
        result.append((8, bmp.getvalue()[14:]))  # omit the BMP file header
        return result


def copy_text(text: str) -> None:
    if not text or "\0" in text:
        raise ValueError("无法复制空文字或包含空字符的内容")
    _write((text + "\0").encode("utf-16-le"), True)


def _write(data: bytes, is_text: bool, images=()) -> None:
    import ctypes as c
    from ctypes import wintypes as w
    user = c.WinDLL("user32", use_last_error=True)
    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.GlobalAlloc.argtypes = [w.UINT, c.c_size_t]
    kernel.GlobalAlloc.restype = w.HANDLE
    kernel.GlobalLock.argtypes = [w.HANDLE]
    kernel.GlobalLock.restype = c.c_void_p
    kernel.GlobalUnlock.argtypes = [w.HANDLE]
    kernel.GlobalFree.argtypes = [w.HANDLE]
    kernel.GlobalFree.restype = w.HANDLE
    kernel.GetModuleHandleW.argtypes = [w.LPCWSTR]
    kernel.GetModuleHandleW.restype = w.HINSTANCE
    user.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, c.c_int, c.c_int, c.c_int, c.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]
    user.CreateWindowExW.restype = w.HWND
    user.DestroyWindow.argtypes = [w.HWND]
    user.OpenClipboard.argtypes = [w.HWND]
    user.OpenClipboard.restype = w.BOOL
    user.CloseClipboard.argtypes = []
    user.EmptyClipboard.argtypes = []
    user.EmptyClipboard.restype = w.BOOL
    user.SetClipboardData.argtypes = [w.UINT, w.HANDLE]
    user.SetClipboardData.restype = w.HANDLE
    user.RegisterClipboardFormatW.argtypes = [w.LPCWSTR]
    user.RegisterClipboardFormatW.restype = w.UINT

    if is_text:
        entries = [(13, data)]  # CF_UNICODETEXT
    else:
        effect_format = user.RegisterClipboardFormatW("Preferred DropEffect")
        if not effect_format:
            raise c.WinError(c.get_last_error())
        entries = []
        for fmt, payload in images:
            code = user.RegisterClipboardFormatW(fmt) if isinstance(fmt, str) else fmt
            if code:
                entries.append((code, payload))
        entries.extend([(15, data), (effect_format, struct.pack("<I", 1))])
    allocated = []
    window = None
    try:
        # Prepare all memory before replacing the clipboard's current content.
        formats = []
        for format_id, payload in entries:
            handle = kernel.GlobalAlloc(0x42, len(payload))  # GMEM_MOVEABLE | GMEM_ZEROINIT
            if not handle:
                raise MemoryError("剪贴板内存分配失败")
            allocated.append(handle)
            address = kernel.GlobalLock(handle)
            if not address:
                raise c.WinError(c.get_last_error())
            try:
                c.memmove(address, payload, len(payload))
            finally:
                kernel.GlobalUnlock(handle)
            formats.append((format_id, handle))
        # pythonw has no console window. Use a hidden owner window so that
        # EmptyClipboard does not leave a NULL owner (which breaks SetClipboardData).
        window = user.CreateWindowExW(0, "STATIC", "EasyDrop Clipboard", 0, 0, 0, 0, 0, None, None, kernel.GetModuleHandleW(None), None)
        if not window:
            raise c.WinError(c.get_last_error())
        for _ in range(20):
            if user.OpenClipboard(window):
                break
            if c.get_last_error() == 5:
                raise PermissionError("当前进程无法访问 Windows 剪贴板")
            time.sleep(0.05)
        else:
            raise OSError("剪贴板正被其他程序占用")
        try:
            if not user.EmptyClipboard():
                raise c.WinError(c.get_last_error())
            for format_id, handle in formats:
                if not user.SetClipboardData(format_id, handle):
                    raise c.WinError(c.get_last_error())
                allocated.remove(handle)  # Windows now owns this memory.
            if not is_text:
                logging.info("剪贴板格式验证：位图=%s，文件=%s",
                             bool(user.IsClipboardFormatAvailable(8)), bool(user.IsClipboardFormatAvailable(15)))
        finally:
            user.CloseClipboard()
    finally:
        for handle in allocated:
            kernel.GlobalFree(handle)
        if window:
            user.DestroyWindow(window)
