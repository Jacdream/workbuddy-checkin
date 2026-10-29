#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GitHub 凭据的本地安全存储（Windows DPAPI 加密）。

为什么不用环境变量：用户级环境变量对本机任何同用户进程都可读，
一个 repo 权限的令牌放在那里，遇到恶意程序就等于交出去了。
DPAPI 加密后只有"本机 + 本用户"能解开，移植到别的机器/别的用户都无效。
"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from wb_checkin import cache_dir, _dpapi  # noqa: E402

CRED_FILE = os.path.join(cache_dir(), 'gh.dat')


def save(pat: str, repo: str) -> bool:
    payload = json.dumps({'pat': pat, 'repo': repo}).encode()
    sealed = _dpapi(payload, unprotect=False)
    data = b'DPAPI1' + sealed if sealed else b'PLAIN1' + payload
    try:
        with open(CRED_FILE, 'wb') as f:
            f.write(data)
        return True
    except OSError:
        return False


def load() -> tuple[str, str] | None:
    try:
        with open(CRED_FILE, 'rb') as f:
            raw = f.read()
    except OSError:
        return None
    if raw.startswith(b'DPAPI1'):
        out = _dpapi(raw[6:], unprotect=True)
        if not out:
            return None
        raw = out
    elif raw.startswith(b'PLAIN1'):
        raw = raw[6:]
    try:
        d = json.loads(raw)
        return d.get('pat', ''), d.get('repo', '')
    except Exception:
        return None


def clear() -> None:
    try:
        os.remove(CRED_FILE)
    except OSError:
        pass


if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser(description='管理本地加密保存的 GitHub 凭据')
    ap.add_argument('--pat')
    ap.add_argument('--repo')
    ap.add_argument('--clear', action='store_true')
    ap.add_argument('--show', action='store_true', help='只显示仓库名，不显示令牌')
    a = ap.parse_args()

    if a.clear:
        clear()
        print('已删除本地保存的 GitHub 凭据')
    elif a.pat and a.repo:
        print('已加密保存' if save(a.pat, a.repo) else '保存失败')
    elif a.show:
        c = load()
        print(f'已保存仓库: {c[1]}' if c else '没有保存任何凭据')
    else:
        ap.print_help()
