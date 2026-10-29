#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""每日任务总入口：本机签到 + （可选）把新 token 推送到 GitHub Secret。

计划任务调用这个脚本即可，两步都跑：
  1. wb_checkin.py         —— 本机自动签到（幂等）
  2. push_token_to_github.py —— 有 GH_PAT 时，把当前 token 续期到 GitHub，
                                保证电脑关机时云端也能签到
"""

import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable
CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def run(script: str, *args: str) -> int:
    cmd = [PY, os.path.join(HERE, script), *args]
    try:
        p = subprocess.run(cmd, cwd=HERE, timeout=600,
                           creationflags=CREATE_NO_WINDOW,
                           capture_output=True, text=True,
                           encoding='utf-8', errors='replace')
        return p.returncode
    except Exception as e:
        print(f'{script} 执行异常: {type(e).__name__}: {e}')
        return 99


def main() -> int:
    rc = run('wb_checkin.py', '--quiet')
    # token 续期失败不影响本地签到结果
    if os.environ.get('GH_PAT') and os.environ.get('GH_REPO'):
        run('push_token_to_github.py')
    return rc


if __name__ == '__main__':
    sys.exit(main())
