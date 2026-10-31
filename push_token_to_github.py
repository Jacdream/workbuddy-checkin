#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把本机最新 token 推送到 GitHub 仓库的 Actions Secret（WB_TOKEN）。

用途：GitHub Actions 每天在云端签到（电脑关机也照跑），
      但 token 约 30 天过期，所以每次本机开机时顺手把新 token 推上去，
      云端就永远有新鲜凭据 —— 你只管正常开机，不用再管签到。

需要的环境变量
--------------
GH_PAT   GitHub 细粒度令牌，仓库权限勾 "Secrets: Read and write"
GH_REPO  owner/repo，例如 daier/my-checkin（必须是私有仓库）

用法
----
    python push_token_to_github.py
    python push_token_to_github.py --repo owner/repo --pat ghp_xxx
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from wb_checkin import resolve_token  # noqa: E402

SECRET_NAME = 'WB_TOKEN'
API = 'https://api.github.com'


def gh(method: str, path: str, pat: str, payload: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers={
        'Authorization': 'Bearer ' + pat,
        'Accept': 'application/vnd.github+json',
        'X-GitHub-Api-Version': '2022-11-28',
        'User-Agent': 'wb-checkin',
        'Content-Type': 'application/json',
    })
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read().decode('utf-8', 'replace') or '{}')
    except urllib.error.HTTPError as e:
        body = e.read().decode('utf-8', 'replace')
        try:
            return e.code, json.loads(body)
        except json.JSONDecodeError:
            return e.code, {'raw': body[:300]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--repo', default=os.environ.get('GH_REPO', ''), help='owner/repo')
    ap.add_argument('--pat', default=os.environ.get('GH_PAT', ''), help='GitHub 令牌')
    args = ap.parse_args()

    repo, pat = args.repo, args.pat
    if not repo or not pat:
        # 退回本地 DPAPI 加密凭据（比环境变量安全）
        import gh_creds
        c = gh_creds.load()
        if c:
            pat, repo = (pat or c[0]), (repo or c[1])

    if not repo or not pat:
        print('未配置 GitHub 凭据，跳过推送（本地签到不受影响）。')
        print('启用方法：python gh_creds.py --pat <令牌> --repo <owner/repo>')
        return 0

    PublicKey = SealedBox = None
    try:
        from nacl.public import PublicKey, SealedBox
    except ImportError:
        # WorkBuddy 自带的 python 升级、或换了运行环境之后，第三方包可能丢失。
        # 这里自己补装一次，别让云端续期无声无息地停掉。
        print('缺少 PyNaCl，尝试自动安装...')
        try:
            p = subprocess.run(
                [sys.executable, '-m', 'pip', 'install', 'pynacl',
                 '--disable-pip-version-check', '--no-input', '-q'],
                capture_output=True, text=True, timeout=240,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            detail = ((p.stdout or '') + (p.stderr or '')).strip().splitlines()[-2:]
            print(f'pip rc={p.returncode} {detail}')
        except Exception as e:
            print(f'自动安装异常: {type(e).__name__}: {e}')
        try:
            import importlib
            importlib.invalidate_caches()
            from nacl.public import PublicKey, SealedBox  # noqa: F811
            print('PyNaCl 已自动补齐。')
        except ImportError:
            print('自动安装 PyNaCl 失败，本次跳过云端续期（本地签到不受影响）。')
            print('手动修复：%s -m pip install pynacl' % sys.executable)
            return 1

    token, source = resolve_token(None, no_harvest=False)
    if not token:
        print('拿不到有效 token（请先登录 WorkBuddy 客户端）。')
        return 2
    print(f'token 来源：{source}')

    code, body = gh('GET', f'/repos/{repo}/actions/secrets/public-key', pat)
    if code != 200:
        print(f'读取仓库公钥失败 http={code}: {str(body)[:300]}')
        return 3
    key_b64, key_id = body.get('key'), body.get('key_id')

    sealed = SealedBox(PublicKey(base64.b64decode(key_b64)))
    encrypted = base64.b64encode(sealed.encrypt(token.encode())).decode()

    code, body = gh('PUT', f'/repos/{repo}/actions/secrets/{SECRET_NAME}', pat,
                    {'encrypted_value': encrypted, 'key_id': key_id})
    if code in (201, 204):
        print(f'✅ 已把最新 token 写入 {repo} 的 Secret {SECRET_NAME}，云端签到已续期。')
        return 0
    print(f'写入 Secret 失败 http={code}: {str(body)[:300]}')
    return 3


if __name__ == '__main__':
    sys.exit(main())
