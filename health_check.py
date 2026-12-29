#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""签到系统体检：云端定时任务、Secret 新鲜度、令牌寿命。

本机每跑一次 run_all.py 就顺手体检一遍。三类问题性质不同：

1. 云端超过 40 小时没有成功记录   → 云端这条腿断了，一旦关机就彻底没人签到
2. Secret 超过 10 天没更新        → 本机很久没开机，云端攥着越来越旧的令牌
3. 令牌剩余不足 14 天             → 快过期，需要打开客户端重新登录续命

正常情况完全静默。只有需要人动手时才弹一次通知。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from wb_checkin import cache_dir, jwt_exp, load_token_cache  # noqa: E402

LOG = os.path.join(cache_dir(), 'health.log')
SNAPSHOT = os.path.join(cache_dir(), 'health.json')
NOTIFIED = os.path.join(cache_dir(), 'health_notified.json')
SUCCESS_MARK = os.path.join(cache_dir(), 'last_success.dat')
NOTIFY_PS1 = os.path.join(HERE, 'notify.ps1')

CLOUD_STALE_HOURS = 40      # GitHub 那边超过这个时长没有成功记录就算失灵
SECRET_STALE_DAYS = 10      # Secret 太久没续期，说明本机长期没跑
TOKEN_WARN_DAYS = 14        # 令牌剩余不足这个天数就提前提醒

# 同一个问题不要天天弹。真出事了每天提醒两次，一般提醒三天一次。
COOLDOWN = {'error': 12, 'warn': 72}

GH_API = 'https://api.github.com'


def note(msg: str) -> None:
    try:
        with open(LOG, 'a', encoding='utf-8') as f:
            f.write(f'[{datetime.now().strftime("%Y-%m-%d %H:%M:%S")}] {msg}\n')
    except OSError:
        pass


def notify(title: str, message: str) -> None:
    if not os.path.exists(NOTIFY_PS1):
        return
    try:
        subprocess.run(
            ['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', NOTIFY_PS1,
             '-Title', title, '-Message', message],
            timeout=40, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            capture_output=True, text=True, errors='replace')
        note(f'已通知: {title}')
    except Exception as e:
        note(f'通知失败: {type(e).__name__}: {e}')


def should_notify(level: str, title: str) -> bool:
    """同一个问题在冷却期内只提醒一次，免得每天开两次机就弹两次。"""
    now = time.time()
    try:
        with open(NOTIFIED, encoding='utf-8') as f:
            seen = json.load(f)
    except Exception:
        seen = {}
    key = f'{level}|{title}'
    last = float(seen.get(key, 0))
    if now - last < COOLDOWN.get(level, 72) * 3600:
        return False
    seen = {k: v for k, v in seen.items() if now - float(v) < 30 * 86400}
    seen[key] = now
    try:
        with open(NOTIFIED, 'w', encoding='utf-8') as f:
            json.dump(seen, f, ensure_ascii=False)
    except OSError:
        pass
    return True


def load_creds() -> tuple[str, str] | None:
    pat, repo = os.environ.get('GH_PAT', ''), os.environ.get('GH_REPO', '')
    if pat and repo:
        return pat, repo
    try:
        import gh_creds
        c = gh_creds.load()
        if c and c[0] and c[1]:
            return c[0], c[1]
    except Exception as e:
        note(f'GitHub 凭据读取失败: {type(e).__name__}: {e}')
    return None


def gh(path: str, pat: str):
    req = urllib.request.Request(
        GH_API + path,
        headers={'Authorization': 'Bearer ' + pat, 'User-Agent': 'wb-health',
                 'Accept': 'application/vnd.github+json'})
    last = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except Exception as e:
            last = e
            if attempt < 2:
                time.sleep(2 * (attempt + 1))
    raise last


def hours_ago(dt: datetime) -> float:
    return (datetime.now(timezone.utc) - dt).total_seconds() / 3600


def days_since_local_success() -> int:
    try:
        with open(SUCCESS_MARK, encoding='utf-8') as f:
            last = datetime.strptime(f.read().strip()[:10], '%Y-%m-%d').date()
        return (datetime.now().date() - last).days
    except Exception:
        return 999


def check_cloud(pat: str, repo: str) -> dict:
    """返回云端状态，异常写进 findings。"""
    out = {'repo': repo}
    try:
        runs = gh(f'/repos/{repo}/actions/runs?per_page=15', pat).get('workflow_runs', [])
    except Exception as e:
        out['error'] = f'{type(e).__name__}: {e}'
        note(f'查询云端运行记录失败: {out["error"]}')
        return out

    ok_runs = [r for r in runs if r.get('conclusion') == 'success']
    if ok_runs:
        last = datetime.fromisoformat(ok_runs[0]['created_at'].replace('Z', '+00:00'))
        out['last_success_utc'] = last.strftime('%Y-%m-%d %H:%M')
        out['last_success_local'] = (last.astimezone().strftime('%Y-%m-%d %H:%M'))
        out['hours_since_success'] = round(hours_ago(last), 1)
    failed = [r for r in runs[:3] if r.get('conclusion') == 'failure']
    out['recent_failures'] = len(failed)

    try:
        secrets = gh(f'/repos/{repo}/actions/secrets', pat).get('secrets', [])
        s = next((x for x in secrets if x['name'] == 'WB_TOKEN'), None)
        if s:
            upd = datetime.fromisoformat(s['updated_at'].replace('Z', '+00:00'))
            out['secret_updated_local'] = upd.astimezone().strftime('%Y-%m-%d %H:%M')
            out['secret_age_days'] = round(hours_ago(upd) / 24, 1)
    except Exception as e:
        note(f'查询 Secret 信息失败: {type(e).__name__}: {e}')
    return out


def main() -> int:
    findings: list[tuple[str, str, str]] = []
    status: dict = {'checked_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S')}

    # ---- 1. 本机令牌寿命
    tok = load_token_cache()
    exp = jwt_exp(tok) if tok else None
    if exp:
        left = (exp - time.time()) / 86400
        status['token_expires'] = datetime.fromtimestamp(exp).strftime('%Y-%m-%d %H:%M')
        status['token_days_left'] = round(left, 1)
        if left <= 0:
            findings.append((
                'error', 'WorkBuddy 令牌已过期',
                '本机令牌已于 %s 过期，签到会失败。打开 WorkBuddy 客户端登录后运行一次 run_all.py 即可恢复。'
                % status['token_expires']))
        elif left < TOKEN_WARN_DAYS:
            findings.append((
                'warn', 'WorkBuddy 令牌还剩 %d 天' % left,
                '令牌 %s 到期。到期前打开一次 WorkBuddy 客户端，本机会自动换取新令牌并同步到云端。'
                % status['token_expires']))
    else:
        status['token_expires'] = None
        findings.append(('error', '本机没有可用的签到令牌',
                         '打开 WorkBuddy 客户端确认已登录，然后运行一次 run_all.py。'))

    # ---- 2. 云端定时任务
    local_gap = days_since_local_success()
    status['local_days_since_success'] = local_gap
    creds = load_creds()
    if not creds:
        findings.append(('warn', 'GitHub 凭据丢失',
                         '找不到仓库凭据，云端续期已停。运行 gh_creds.py --show 确认。'))
    else:
        cloud = check_cloud(*creds)
        status['cloud'] = cloud
        if cloud.get('error'):
            findings.append(('warn', '查不到云端签到状态',
                             '网络或令牌权限问题，详见 health.log。'))
        else:
            h = cloud.get('hours_since_success')
            if h is not None and h > CLOUD_STALE_HOURS:
                if local_gap >= 1:
                    findings.append((
                        'error', '云端和本机都没签到',
                        '云端已 %d 小时没有成功记录，本机也 %d 天没签到。请打开 WorkBuddy 登录后运行 run_all.py。'
                        % (h, local_gap)))
                else:
                    findings.append((
                        'warn', '云端签到已失灵，本机还在顶',
                        '云端 %d 小时没有成功记录，目前靠本机每天签到撑着。关机期间会漏签，建议检查仓库 Actions 是否被停用。'
                        % h))
            if cloud.get('recent_failures'):
                findings.append((
                    'warn', '云端最近有 %d 次运行失败' % cloud['recent_failures'],
                    '多半是 Secret 里的令牌过期了。本机开机运行 run_all.py 会自动换新的。'))
            age = cloud.get('secret_age_days')
            if age is not None and age > SECRET_STALE_DAYS:
                findings.append((
                    'warn', '云端令牌已 %d 天没更新' % age,
                    '说明本机很久没开机跑过。云端仍在用旧令牌，趁早开机续一次更稳。'))

    # ---- 3. 落盘 + 通知
    status['findings'] = [{'level': lv, 'title': t, 'message': m} for lv, t, m in findings]
    try:
        with open(SNAPSHOT, 'w', encoding='utf-8') as f:
            json.dump(status, f, ensure_ascii=False, indent=2)
    except OSError:
        pass

    if not findings:
        note('体检通过：令牌有效，云端正常')
        if sys.stdout:
            print('体检通过')
        return 0

    for lv, title, msg in findings:
        note(f'[{lv}] {title} | {msg}')

    # 优先报最严重的，只弹一条，且遵守冷却期
    errors = [f for f in findings if f[0] == 'error']
    for lv, title, msg in (errors or findings):
        if should_notify(lv, title):
            notify(title, msg)
            break
    else:
        note('本次发现的问题都在冷却期内，不重复通知')

    if sys.stdout:
        for lv, title, msg in findings:
            print(f'[{lv}] {title}: {msg}')
    return 1 if errors else 0


if __name__ == '__main__':
    sys.exit(main())
