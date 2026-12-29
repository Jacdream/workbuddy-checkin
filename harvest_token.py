#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从运行中的 WorkBuddy 进程内存中定位当前有效的 accessToken（JWT）。

原理：WorkBuddy 客户端登录后会把 token 解密到内存里用于发请求，
        所以正在运行的进程内存中存在明文字符串。
        脚本用只读方式扫描自己机器上、自己账号的进程内存，
        取出来自用（替代"每天手动点一下签到"）。

仅在本机使用；不联网、不上传、不落盘明文（默认只返回给调用方）。
"""
from __future__ import annotations

import ctypes
import os
import re
import subprocess
import sys

IS_WIN = os.name == 'nt'

PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010
MEM_COMMIT = 0x1000
PAGE_READABLE = (0x02, 0x04, 0x20, 0x40)
PAGE_GUARD = 0x100

# 客户端升级后主进程名可能变化（WorkBuddy.exe -> WorkBuddy-app.exe），
# 因此不写死进程名，直接按前缀动态发现所有 WorkBuddy / CodeBuddy 进程。
PROCESS_PREFIXES = ('workbuddy', 'codebuddy')

# 匹配 RS256 / HS256 JWT（WorkBuddy 登录态是 RS256，长度 >1500）
JWT_RE = re.compile(rb'eyJhbGciOi[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]{10,}')

_k32 = None
if IS_WIN:
    try:
        _k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    except OSError:
        _k32 = None


if IS_WIN:
    import ctypes.wintypes as wt

    class MEMORY_BASIC_INFORMATION64(ctypes.Structure):
        _fields_ = [
            ('BaseAddress', ctypes.c_ulonglong),
            ('AllocationBase', ctypes.c_ulonglong),
            ('AllocationProtect', wt.DWORD),
            ('__alignment1', wt.DWORD),
            ('RegionSize', ctypes.c_ulonglong),
            ('State', wt.DWORD),
            ('Protect', wt.DWORD),
            ('Type', wt.DWORD),
            ('__alignment2', wt.DWORD),
        ]


def pids_of(name: str = 'WorkBuddy.exe') -> list[int]:
    """返回 WorkBuddy 相关进程号（含渲染进程、CLI 子进程）。"""
    if not IS_WIN:
        return []
    try:
        out = subprocess.run(
            ['tasklist', '/FO', 'CSV', '/NH', '/FI', f'IMAGENAME eq {name}'],
            capture_output=True, text=True, errors='replace', timeout=20,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        ).stdout
    except Exception:
        return []
    pids = []
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) >= 2 and parts[0].lower() == name.lower():
            try:
                pids.append(int(parts[1]))
            except ValueError:
                pass
    return pids


def scan_pid(pid: int, max_region: int = 64 * 1024 * 1024) -> list[str]:
    """只读扫描单个进程的可读内存区域，返回其中的 JWT 候选。"""
    if not IS_WIN or _k32 is None:
        return []
    h = _k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
    if not h:
        return []
    found: list[str] = []
    addr = 0
    mbi = MEMORY_BASIC_INFORMATION64()
    try:
        while _k32.VirtualQueryEx(ctypes.c_void_p(h), ctypes.c_void_p(addr),
                                  ctypes.byref(mbi), ctypes.sizeof(mbi)):
            base, size = mbi.BaseAddress, mbi.RegionSize
            if base == 0 and size == 0:
                break
            readable = (mbi.State == MEM_COMMIT
                        and (mbi.Protect & 0xFF) in PAGE_READABLE
                        and not (mbi.Protect & PAGE_GUARD)
                        and 0 < size <= max_region)
            if readable:
                buf = ctypes.create_string_buffer(size)
                read = ctypes.c_size_t(0)
                if _k32.ReadProcessMemory(ctypes.c_void_p(h), ctypes.c_void_p(base),
                                          buf, size, ctypes.byref(read)) and read.value:
                    for m in JWT_RE.finditer(buf.raw[:read.value]):
                        found.append(m.group(0).decode('ascii', 'ignore'))
            addr = base + size
            if addr <= base:
                break
    finally:
        _k32.CloseHandle(ctypes.c_void_p(h))
    return found


def running_process_pids() -> list[int]:
    """动态找出所有 WorkBuddy / CodeBuddy 相关进程，不依赖具体 exe 名称。"""
    if not IS_WIN:
        return []
    try:
        out = subprocess.run(
            ['tasklist', '/FO', 'CSV', '/NH'],
            capture_output=True, text=True, errors='replace', timeout=25,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        ).stdout
    except Exception:
        return []
    pids: list[int] = []
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) < 2:
            continue
        name = parts[0].lower()
        if not any(name.startswith(p) for p in PROCESS_PREFIXES):
            continue
        try:
            pids.append(int(parts[1]))
        except ValueError:
            pass
    return pids


def harvest() -> list[str]:
    """扫描所有 WorkBuddy 进程，返回去重后的 token 候选（长 token 优先）。"""
    seen: dict[str, int] = {}
    for pid in running_process_pids():
        for t in scan_pid(pid):
            seen[t] = seen.get(t, 0) + 1
    # 真实登录态是 RS256 长 JWT，短的（如设备 JWT）排在后面
    return sorted(seen, key=lambda t: (-len(t), -seen[t]))


def main() -> int:
    toks = harvest()
    print(f'找到 {len(toks)} 个候选 token')
    for t in toks[:6]:
        print(f'  len={len(t):5d}  {t[:16]}...{t[-8:]}')
    return 0 if toks else 1


if __name__ == '__main__':
    sys.exit(main())
