#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""换用新的 GitHub 令牌（轮换）。

做四件事：
  1. 校验新令牌身份 + 权限（必须含 repo 与 workflow）
  2. 加密保存到本地 DPAPI（覆盖旧令牌）
  3. 用新令牌验证能否读到仓库并刷新一次 Actions Secret
  4. 提示你去 GitHub 删除旧令牌

用法：
    python rotate_token.py --pat ghp_xxxx
    python rotate_token.py            # 不带参数则校验本地已保存的令牌
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gh_creds  # noqa: E402

API = 'https://api.github.com'


def call(method: str, path: str, pat: str, payload=None):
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
            body = r.read().decode('utf-8', 'replace')
            return r.status, (json.loads(body) if body.strip() else {}), r.headers
    except urllib.error.HTTPError as e:
        body = e.read().decode('utf-8', 'replace')
        try:
            return e.code, json.loads(body), e.headers
        except json.JSONDecodeError:
            return e.code, {'raw': body[:300]}, e.headers
    except Exception as e:
        return 0, {'error': f'{type(e).__name__}: {e}'}, {}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--pat', default='')
    ap.add_argument('--repo', default='')
    a = ap.parse_args()

    old = gh_creds.load()
    pat = a.pat or (old[0] if old else '')
    repo = a.repo or (old[1] if old else '')

    if not pat:
        print('没有可用的令牌，请用 --pat 指定')
        return 1
    if not repo:
        print('不知道仓库名，请用 --repo owner/repo 指定')
        return 1

    # 1) 身份与权限
    code, me, headers = call('GET', '/user', pat)
    if code != 200:
        print(f'❌ 令牌无效 http={code} {str(me)[:200]}')
        return 2
    scopes = (headers.get('X-OAuth-Scopes') or '').replace(' ', '')
    print(f'✅ 身份：{me.get("login")}　权限：{scopes or "（无/细粒度令牌）"}')

    need = {'repo', 'workflow'}
    got = set(s for s in scopes.split(',') if s)
    if got and not need.issubset(got):
        print(f'❌ 权限不足，缺：{", ".join(sorted(need - got))}')
        print('   请重新生成，勾选 repo 和 workflow 两项')
        return 3

    # 2) 仓库可访问
    code, r, _ = call('GET', f'/repos/{repo}', pat)
    if code != 200:
        print(f'❌ 读不到仓库 {repo}（http={code}），可能权限范围不含该仓库')
        return 4
    print(f'✅ 可访问仓库：{r.get("full_name")}（私有={r.get("private")}）')

    # 3) 保存新令牌
    if not gh_creds.save(pat, repo):
        print('❌ 保存失败')
        return 5
    print('✅ 新令牌已加密保存到本地（DPAPI），已覆盖旧令牌')

    # 4) 用新令牌刷新一次 Secret，确认端到端可用
    try:
        from nacl.public import PublicKey, SealedBox
        from wb_checkin import resolve_token
    except ImportError as e:
        print(f'⚠️  缺少依赖：{e}')
        return 6

    token, source = resolve_token(None, no_harvest=False)
    if not token:
        print('⚠️  拿不到 WorkBuddy token（客户端没开？），Secret 未刷新，但令牌已更新')
        return 0

    code, keyinfo, _ = call('GET', f'/repos/{repo}/actions/secrets/public-key', pat)
    if code != 200:
        print(f'❌ 读公钥失败 http={code}')
        return 7
    sealed = SealedBox(PublicKey(base64.b64decode(keyinfo['key'])))
    enc = base64.b64encode(sealed.encrypt(token.encode())).decode()
    code, _, _ = call('PUT', f'/repos/{repo}/actions/secrets/WB_TOKEN', pat,
                      {'encrypted_value': enc, 'key_id': keyinfo['key_id']})
    if code not in (201, 204):
        print(f'❌ 写 Secret 失败 http={code}')
        return 8

    print(f'✅ 已用新令牌刷新 Secret WB_TOKEN（WorkBuddy token 来源：{source}）')
    print('')
    print('👉 现在可以去删除旧令牌了：https://github.com/settings/tokens')
    print('   列表里创建时间最早、备注含 wb-checkin 的那一条，点 Delete。')
    return 0


if __name__ == '__main__':
    sys.exit(main())
