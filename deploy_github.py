#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一键把 workbuddy-checkin 部署到 GitHub（私有仓库 + Actions Secret + 触发验证）。

做的事：
  1. 校验令牌身份
  2. 创建私有仓库（已存在则复用）
  3. 上传全部源码（含 .github/workflows/checkin.yml）
  4. 用当前有效 token 写入 Actions Secret: WB_TOKEN
  5. 手动触发一次工作流并等结果

需要的令牌权限（经典 PAT）：repo + workflow
    https://github.com/settings/tokens/new?scopes=repo,workflow
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

API = 'https://api.github.com'
SRC = os.path.dirname(os.path.abspath(__file__))
SKIP_DIRS = {'.git', '__pycache__', 'node_modules', '.idea', '.vscode'}
SKIP_FILES = {'token.bin', 'checkin.log', '.ghtok'}


def gh(method: str, path: str, pat: str, payload=None, timeout: int = 40):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers={
        'Authorization': 'Bearer ' + pat,
        'Accept': 'application/vnd.github+json',
        'X-GitHub-Api-Version': '2022-11-28',
        'User-Agent': 'wb-checkin-deploy',
        'Content-Type': 'application/json',
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read().decode('utf-8', 'replace')
            return r.status, (json.loads(body) if body.strip() else {})
    except urllib.error.HTTPError as e:
        body = e.read().decode('utf-8', 'replace')
        try:
            return e.code, json.loads(body)
        except json.JSONDecodeError:
            return e.code, {'raw': body[:400]}
    except Exception as e:
        return 0, {'error': f'{type(e).__name__}: {e}'}


def collect_files():
    out = []
    for dp, dn, fn in os.walk(SRC):
        dn[:] = [d for d in dn if d not in SKIP_DIRS and not d.startswith('_')]
        for f in fn:
            if f in SKIP_FILES or f.startswith('_'):
                continue
            full = os.path.join(dp, f)
            rel = os.path.relpath(full, SRC).replace('\\', '/')
            out.append((rel, full))
    return sorted(out)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--pat', default=os.environ.get('GH_PAT', ''))
    ap.add_argument('--repo-name', default='workbuddy-checkin')
    ap.add_argument('--wait-seconds', type=int, default=180)
    args = ap.parse_args()

    if not args.pat:
        print('缺少 --pat 或环境变量 GH_PAT')
        return 1

    code, me = gh('GET', '/user', args.pat)
    if code != 200:
        print(f'❌ 令牌无效 http={code} {str(me)[:200]}')
        return 2
    login = me.get('login')
    print(f'✅ 令牌身份：{login}')
    repo_full = f'{login}/{args.repo_name}'

    # 1) 仓库
    code, r = gh('GET', f'/repos/{repo_full}', args.pat)
    if code == 200:
        print(f'ℹ️  仓库已存在，复用：{r.get("html_url")}')
        if not r.get('private'):
            print('⚠️  注意：该仓库是公开的，建议改成私有！')
    else:
        code, r = gh('POST', '/user/repos', args.pat, {
            'name': args.repo_name,
            'private': True,
            'description': 'WorkBuddy 每日自动签到（GitHub Actions 云端定时）',
            'auto_init': False,
        })
        if code not in (200, 201):
            print(f'❌ 创建仓库失败 http={code} {str(r)[:300]}')
            return 3
        print(f'✅ 已创建私有仓库：{r.get("html_url")}')

    # 2) 上传文件
    files = collect_files()
    ok = fail = 0
    for rel, full in files:
        raw = open(full, 'rb').read()
        # 文件名可能含中文，URL 里必须百分号编码
        qrel = urllib.parse.quote(rel, safe='/')
        payload = {
            'message': f'add {rel}',
            'content': base64.b64encode(raw).decode(),
        }
        code, exist = gh('GET', f'/repos/{repo_full}/contents/{qrel}', args.pat)
        if code == 200 and isinstance(exist, dict) and exist.get('sha'):
            payload['sha'] = exist['sha']
            payload['message'] = f'update {rel}'
        code, res = gh('PUT', f'/repos/{repo_full}/contents/{qrel}', args.pat, payload)
        if code in (200, 201):
            ok += 1
            print(f'  ↑ {rel}')
        else:
            fail += 1
            print(f'  ✗ {rel}  http={code} {str(res)[:180]}')
    print(f'文件上传：成功 {ok}，失败 {fail}')
    if fail:
        return 4

    # 3) 写 Actions Secret
    try:
        from nacl.public import PublicKey, SealedBox
    except ImportError:
        print('缺少 PyNaCl：python -m pip install pynacl')
        return 5
    from wb_checkin import resolve_token
    token, source = resolve_token(None, no_harvest=False)
    if not token:
        print('❌ 拿不到有效 token（先登录 WorkBuddy 客户端）')
        return 6
    code, keyinfo = gh('GET', f'/repos/{repo_full}/actions/secrets/public-key', args.pat)
    if code != 200:
        print(f'❌ 读取仓库公钥失败 http={code} {str(keyinfo)[:200]}')
        return 7
    sealed = SealedBox(PublicKey(base64.b64decode(keyinfo['key'])))
    enc = base64.b64encode(sealed.encrypt(token.encode())).decode()
    code, res = gh('PUT', f'/repos/{repo_full}/actions/secrets/WB_TOKEN', args.pat,
                   {'encrypted_value': enc, 'key_id': keyinfo['key_id']})
    if code not in (201, 204):
        print(f'❌ 写入 Secret 失败 http={code} {str(res)[:200]}')
        return 8
    print(f'✅ 已写入 Secret WB_TOKEN（来源：{source}）')

    # 4) 触发一次验证
    code, info = gh('GET', f'/repos/{repo_full}', args.pat)
    branch = (info or {}).get('default_branch') or 'main'
    code, res = gh('POST', f'/repos/{repo_full}/actions/workflows/checkin.yml/dispatches',
                   args.pat, {'ref': branch})
    if code not in (204, 201, 200):
        print(f'⚠️  触发工作流失败 http={code} {str(res)[:200]}（可到 Actions 页手动点 Run workflow）')
        return 0
    print('🚀 已触发工作流，等待运行结果…')

    deadline = time.time() + args.wait_seconds
    run_id = None
    while time.time() < deadline:
        time.sleep(6)
        code, runs = gh('GET', f'/repos/{repo_full}/actions/runs?per_page=1', args.pat)
        if code == 200 and runs.get('workflow_runs'):
            run = runs['workflow_runs'][0]
            run_id = run['id']
            status, concl = run.get('status'), run.get('conclusion')
            if status == 'completed':
                icon = '✅' if concl == 'success' else '❌'
                print(f'{icon} 云端运行完成：{concl}')
                print(f'   运行详情：{run.get("html_url")}')
                if concl != 'success':
                    code, jobs = gh('GET', f'/repos/{repo_full}/actions/runs/{run_id}/jobs', args.pat)
                    for j in (jobs.get('jobs') or []):
                        for s in j.get('steps', []):
                            if s.get('conclusion') not in (None, 'success'):
                                print(f'   失败步骤：{s.get("name")} → {s.get("conclusion")}')
                return 0
    print(f'ℹ️  超时未拿到结果，去这里看：https://github.com/{repo_full}/actions')
    return 0


if __name__ == '__main__':
    sys.exit(main())
