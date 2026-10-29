#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""每日任务总入口：本机签到 + （可选）把新 token 推送到 GitHub Secret。

计划任务调用这个脚本即可，两步都跑：
  1. wb_checkin.py            —— 本机自动签到（幂等）
  2. push_token_to_github.py  —— 有 GitHub 凭据时，把当前 token 续期到 Secret，
                                 保证电脑关机时云端也能签到

每步的结果都会写进 %LOCALAPPDATA%\\wbcheckin\\run_all.log，方便事后排查。
"""

import os
import subprocess
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable
CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

LOG_DIR = os.path.join(os.environ.get('LOCALAPPDATA') or os.path.expanduser('~/.local/share'),
                       'wbcheckin')
os.makedirs(LOG_DIR, exist_ok=True)
LOG = os.path.join(LOG_DIR, 'run_all.log')


def note(msg: str) -> None:
    try:
        new = not os.path.exists(LOG)
        with open(LOG, 'a', encoding='utf-8') as f:
            if new:
                f.write('\ufeff')
            f.write(f'[{datetime.now().strftime("%Y-%m-%d %H:%M:%S")}] {msg}\n')
    except OSError:
        pass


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
    note(f'=== 开始 (python={PY}) ===')
    rc = run('wb_checkin.py', '--quiet')
    # token 续期失败不影响本地签到结果
    if has_gh_creds():
        run('push_token_to_github.py')
    note(f'=== 结束 rc={rc} ===')
    return rc


if __name__ == '__main__':
    sys.exit(main())
