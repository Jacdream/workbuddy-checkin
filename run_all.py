#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""每日任务总入口：本机签到 + 续期 GitHub Secret + 断签告警。

设计原则：**低噪音**。单次失败不打扰你（缓存 token 还能顶 30 天），
只有真的连续两天没签到成功才弹通知 —— 那才是需要你动手的时刻。

每步结果都写进 %LOCALAPPDATA%\\wbcheckin\\run_all.log。
"""

import json
import os
import subprocess
import sys
import time
from datetime import date, datetime

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable
CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

LOG_DIR = os.path.join(os.environ.get('LOCALAPPDATA') or os.path.expanduser('~/.local/share'),
                       'wbcheckin')
os.makedirs(LOG_DIR, exist_ok=True)
LOG = os.path.join(LOG_DIR, 'run_all.log')
SUCCESS_MARK = os.path.join(LOG_DIR, 'last_success.dat')
NOTIFY_PS1 = os.path.join(HERE, 'notify.ps1')


def note(msg: str) -> None:
    try:
        new = not os.path.exists(LOG)
        with open(LOG, 'a', encoding='utf-8') as f:
            if new:
                f.write('\ufeff')
            f.write(f'[{datetime.now().strftime("%Y-%m-%d %H:%M:%S")}] {msg}\n')
    except OSError:
        pass


def notify(title: str, message: str) -> None:
    """弹一个 Windows 系统通知。失败不影响主流程。"""
    if not os.path.exists(NOTIFY_PS1):
        note(f'通知脚本缺失: {NOTIFY_PS1}')
        return
    try:
        subprocess.run(
            ['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', NOTIFY_PS1,
             '-Title', title, '-Message', message],
            timeout=40, creationflags=CREATE_NO_WINDOW,
            capture_output=True, text=True, errors='replace')
        note(f'已发送系统通知: {title} | {message}')
    except Exception as e:
        note(f'通知发送异常: {type(e).__name__}: {e}')


def days_since_success() -> int:
    try:
        with open(SUCCESS_MARK, encoding='utf-8') as f:
            last = datetime.strptime(f.read().strip()[:10], '%Y-%m-%d').date()
        return (date.today() - last).days
    except Exception:
        return 999


def run(script: str, *args: str) -> int:
    cmd = [PY, os.path.join(HERE, script), *args]
    env = os.environ.copy()
    # pythonw 下子进程 stdout 默认走 ANSI 代码页，打印中文会抛 UnicodeEncodeError
    env['PYTHONIOENCODING'] = 'utf-8'
    try:
        p = subprocess.run(cmd, cwd=HERE, timeout=600,
                           creationflags=CREATE_NO_WINDOW,
                           capture_output=True, text=True,
                           encoding='utf-8', errors='replace', env=env)
        tail = (p.stderr or p.stdout or '').strip().splitlines()[-3:]
        note(f'{script} rc={p.returncode} {("| " + " / ".join(tail)) if tail else ""}')
        return p.returncode
    except Exception as e:
        note(f'{script} 执行异常: {type(e).__name__}: {e}')
        return 99


def run_check_json() -> tuple[int, dict | None]:
    """跑一次 wb_checkin.py --json，拿到机器可读的签到状态。"""
    cmd = [PY, os.path.join(HERE, 'wb_checkin.py'), '--json']
    env = os.environ.copy()
    env['PYTHONIOENCODING'] = 'utf-8'
    try:
        p = subprocess.run(cmd, cwd=HERE, timeout=180,
                           creationflags=CREATE_NO_WINDOW,
                           capture_output=True, text=True,
                           encoding='utf-8', errors='replace', env=env)
        payload = None
        for line in (p.stdout or '').splitlines():
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                pass
        return p.returncode, payload
    except Exception as e:
        note(f'签到检查异常: {type(e).__name__}: {e}')
        return 99, None


def has_gh_creds() -> bool:
    if os.environ.get('GH_PAT') and os.environ.get('GH_REPO'):
        note('GitHub 凭据来源: 环境变量')
        return True
    try:
        import gh_creds
        c = gh_creds.load()
        if c:
            note(f'GitHub 凭据来源: 本地 DPAPI ({c[1]})')
            return True
        note('GitHub 凭据: 未找到')
    except Exception as e:
        note(f'GitHub 凭据读取异常: {type(e).__name__}: {e}')
    return False


def main() -> int:
    if '--test-notify' in sys.argv:
        notify('WorkBuddy 签到告警测试', '如果你看到这条通知，说明告警通道正常。')
        note('=== 测试通知已发送 ===')
        print('测试通知已发送')
        return 0

    note(f'=== 开始 (python={PY}) ===')
    if '--if-not-signed' in sys.argv:
        rc, payload = run_check_json()
        if rc == 0 and payload and payload.get('checked_in') and payload.get('action') != 'clicked':
            note(f'兜底巡检：今天已签到（连续 {payload.get("streak_days")} 天），无需继续。')
            return 0
        if rc == 0 and payload and payload.get('action') == 'clicked':
            note('兜底巡检：刚才已补签成功，继续续期云端凭据并体检。')
        else:
            note(f'兜底巡检：今天尚未签到或检查异常（rc={rc}），转入完整流程。')

    rc = run('wb_checkin.py', '--quiet')
    if rc != 0:
        # 客户端可能刚启动，内存里的令牌还没就绪；隔一会儿再试一次
        note('首次签到未成功，15 秒后重试一次。')
        time.sleep(15)
        rc = run('wb_checkin.py', '--quiet')

    # 关键：只有签到成功才续期 Secret。
    # 否则一次凭据失效就会把坏 token 推上云端，把小故障放大成两边都签不了。
    if has_gh_creds():
        if rc == 0:
            run('push_token_to_github.py')
        else:
            note('签到未成功，跳过 Secret 续期（避免把失效凭据推到云端）')
        # 保活和签到成败无关：定时任务被停用是另一条独立的失败路径
        run('repo_keepalive.py')
    elif rc != 0:
        note('签到未成功，且没有 GitHub 凭据，云端续期无从谈起')

    gap = days_since_success()
    if rc == 0:
        note(f'签到成功，距上次成功 {gap} 天')
    elif gap >= 2:
        # 真的断签了，必须让人知道
        notify('WorkBuddy 已连续 %d 天没签到成功' % gap,
               '可能是客户端未登录或 token 失效。打开 WorkBuddy 登录后运行 run_all.py 即可恢复。')
    else:
        # 单次失败不打扰：缓存 token 仍可支撑后续运行
        note(f'本次失败（rc={rc}），距上次成功 {gap} 天，暂不告警')

    # 顺手体检：云端是否还在跑、Secret 是否新鲜、令牌还剩多少天。
    # 体检结果不影响本脚本的返回码，签到本身成功就算成功。
    run('health_check.py', '--quiet')

    note(f'=== 结束 rc={rc} ===')
    return rc


if __name__ == '__main__':
    sys.exit(main())
