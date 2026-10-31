#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""仓库保活：防止 GitHub 因长期无提交而自动停用定时任务。

规则很安静：仓库连续 60 天没有任何提交，schedule 会被自动停用，
不报错也不通知。等到发现积分断了，早就过了几十天。

这个仓库的 Actions 默认权限是只读，让 workflow 自己提交会失败，
所以由本机每次运行顺手判断一次：距上次提交超过 25 天就补一次时间戳提交。
用 PAT 走 Contents API，不依赖本地 git，也不改仓库的权限策略。
"""

from __future__ import annotations

import base64
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from wb_checkin import cache_dir  # noqa: E402

KEEPALIVE_PATH = '.github/last-keepalive'
STALE_DAYS = 25
GH_API = 'https://api.github.com'


def note(msg: str) -> None:
    path = os.path.join(cache_dir(), 'run_all.log')
    try:
        with open(path, 'a', encoding='utf-8') as f:
            f.write(f'[{datetime.now().strftime("%Y-%m-%d %H:%M:%S")}] {msg}\n')
    except OSError:
        pass


def load_creds() -> tuple[str, str] | None:
    pat, repo = os.environ.get('GH_PAT', ''), os.environ.get('GH_REPO', '')
    if pat and repo:
        return pat, repo
    try:
        import gh_creds
        c = gh_creds.load()
        if c and c[0] and c[1]:
            return c[0], c[1]
    except Exception:
        pass
    return None


def api(path: str, pat: str, method: str = 'GET', body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        GH_API + path, data=data, method=method,
        headers={'Authorization': 'Bearer ' + pat, 'User-Agent': 'wb-keepalive',
                 'Accept': 'application/vnd.github+json',
                 'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


def main() -> int:
    creds = load_creds()
    if not creds:
        note('保活跳过：没有 GitHub 凭据')
        return 0
    pat, repo = creds

    try:
        commits = api(f'/repos/{repo}/commits?per_page=1', pat)
        if not commits:
            return 0
        last = commits[0]['commit']['committer']['date']
        last_dt = datetime.fromisoformat(last.replace('Z', '+00:00'))
        age = (datetime.now(timezone.utc) - last_dt).days
    except Exception as e:
        note(f'保活跳过：读取提交记录失败 {type(e).__name__}: {e}')
        return 0

    if age < STALE_DAYS:
        return 0

    stamp = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    try:
        sha = api(f'/repos/{repo}/contents/{KEEPALIVE_PATH}', pat).get('sha')
    except urllib.error.HTTPError as e:
        sha = None if e.code == 404 else None
    except Exception:
        sha = None

    body = {
        'message': f'keepalive {stamp[:7]}（防止定时任务被自动停用）',
        'content': base64.b64encode((stamp + '\n').encode()).decode(),
    }
    if sha:
        body['sha'] = sha

    try:
        api(f'/repos/{repo}/contents/{KEEPALIVE_PATH}', pat, 'PUT', body)
        note(f'保活成功：距上次提交 {age} 天，已补一次提交')
        return 0
    except urllib.error.HTTPError as e:
        detail = e.read().decode()[:200]
        note(f'保活失败 http={e.code} {detail}')
        return 1
    except Exception as e:
        note(f'保活异常 {type(e).__name__}: {e}')
        return 1


if __name__ == '__main__':
    sys.exit(main())
