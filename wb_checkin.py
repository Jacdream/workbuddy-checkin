#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WorkBuddy 每日签到（自动领取积分）。

设计原则
--------
1. 幂等：先查签到状态，今天已签到就直接退出，绝不重复提交。
2. 白名单：只允许访问下面白名单里的两个官方接口。
3. 黑名单：URL 命中 consume/deduct/pay/redeem/order 等词一律拒绝，
   确保这个脚本永远不可能花掉积分，只可能"领"。
4. 凭据来源（按优先级）：
      --token 参数  →  环境变量 WB_TOKEN  →  本机 DPAPI 加密缓存
      →  从正在运行的 WorkBuddy 进程内存里读取（仅 Windows）
5. 纯标准库，零第三方依赖。

退出码
------
0 = 签到成功 / 今天已签到（都算正常）
2 = 拿不到有效凭据（需要在客户端里登录一下）
3 = 接口返回异常
"""

from __future__ import annotations

import argparse
import base64
import ctypes
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime

# ---------------------------------------------------------------- 常量与白名单

API_HOST = 'https://www.codebuddy.cn'
PATH_STATUS = '/v2/billing/meter/checkin-activity-status'
PATH_CHECKIN = '/v2/billing/meter/daily-checkin'

ALLOWED_PATHS = {PATH_STATUS, PATH_CHECKIN}
FORBIDDEN_WORDS = ('consume', 'deduct', 'pay', 'redeem', 'order', 'purchase', 'refund', 'transfer')

UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 WorkBuddy/5.8.3'

APP_DIR = os.path.dirname(os.path.abspath(__file__))
IS_WIN = os.name == 'nt'


def cache_dir() -> str:
    base = os.environ.get('LOCALAPPDATA') or os.path.expanduser('~/.local/share')
    d = os.path.join(base, 'wbcheckin')
    os.makedirs(d, exist_ok=True)
    return d


TOKEN_CACHE = os.path.join(cache_dir(), 'token.bin')
LOG_FILE = os.path.join(cache_dir(), 'checkin.log')
SUCCESS_MARK = os.path.join(cache_dir(), 'last_success.dat')


def record_success() -> None:
    """记录最近一次成功签到的日期，供告警逻辑判断是否真的断签。"""
    try:
        with open(SUCCESS_MARK, 'w', encoding='utf-8') as f:
            f.write(datetime.now().strftime('%Y-%m-%d'))
    except OSError:
        pass


def echo(text: str) -> None:
    """pythonw.exe 下 sys.stdout 为 None，直接 print 会抛异常。"""
    if sys.stdout is not None:
        try:
            print(text)
        except Exception:
            pass


def log(msg: str) -> None:
    line = f'[{datetime.now().strftime("%Y-%m-%d %H:%M:%S")}] {msg}'
    echo(line)
    try:
        is_new = not os.path.exists(LOG_FILE)
        with open(LOG_FILE, 'a', encoding='utf-8') as f:
            if is_new:
                f.write('\ufeff')  # BOM：让 Windows 记事本/PowerShell 正确识别中文
            f.write(line + '\n')
    except OSError:
        pass


# ---------------------------------------------------------------- DPAPI 加密缓存

class _DATA_BLOB(ctypes.Structure):
    _fields_ = [('cbData', ctypes.c_uint32), ('pbData', ctypes.POINTER(ctypes.c_char))]


def _dpapi(data: bytes, unprotect: bool) -> bytes | None:
    """用户级 DPAPI 加/解密（只有本机本用户能解开）。"""
    if not IS_WIN:
        return None
    try:
        crypt32 = ctypes.WinDLL('crypt32', use_last_error=True)
        kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    except OSError:
        return None

    buf_in = ctypes.create_string_buffer(data, len(data))
    blob_in = _DATA_BLOB(len(data), ctypes.cast(buf_in, ctypes.POINTER(ctypes.c_char)))
    blob_out = _DATA_BLOB()
    fn = crypt32.CryptUnprotectData if unprotect else crypt32.CryptProtectData
    ok = fn(ctypes.byref(blob_in), None, None, None, None,
            0x1,  # CRYPTPROTECT_UI_FORBIDDEN
            ctypes.byref(blob_out))
    if not ok:
        return None
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def save_token_cache(token: str) -> None:
    sealed = _dpapi(token.encode(), unprotect=False)
    try:
        if sealed:
            with open(TOKEN_CACHE, 'wb') as f:
                f.write(b'DPAPI1' + sealed)
        else:
            with open(TOKEN_CACHE, 'wb') as f:
                f.write(b'PLAIN1' + token.encode())
    except OSError:
        pass


def load_token_cache() -> str | None:
    try:
        with open(TOKEN_CACHE, 'rb') as f:
            raw = f.read()
    except OSError:
        return None
    if raw.startswith(b'DPAPI1'):
        out = _dpapi(raw[6:], unprotect=True)
        return out.decode() if out else None
    if raw.startswith(b'PLAIN1'):
        return raw[6:].decode()
    return None


# ---------------------------------------------------------------- JWT 工具

def jwt_exp(token: str) -> int | None:
    parts = token.split('.')
    if len(parts) != 3:
        return None
    payload = parts[1] + '=' * (-len(parts[1]) % 4)
    try:
        claims = json.loads(base64.urlsafe_b64decode(payload))
    except Exception:
        return None
    exp = claims.get('exp')
    return int(exp) if isinstance(exp, (int, float)) else None


def token_usable(token: str | None, min_hours: int = 2) -> bool:
    if not token or len(token) < 100:
        return False
    exp = jwt_exp(token)
    if exp is None:
        return False
    return exp - time.time() > min_hours * 3600


# ---------------------------------------------------------------- HTTP

def api(path: str, token: str, timeout: int = 25, retries: int = 3) -> tuple[int, dict | str]:
    if path not in ALLOWED_PATHS:
        raise SystemExit(f'拒绝访问未授权接口: {path}')
    if any(w in path.lower() for w in FORBIDDEN_WORDS):
        raise SystemExit(f'拒绝访问疑似扣积分接口: {path}')

    url = API_HOST + path
    req = urllib.request.Request(url, data=b'{}', method='POST', headers={
        'Authorization': 'Bearer ' + token,
        'Content-Type': 'application/json',
        'Accept': 'application/json',
        'User-Agent': UA,
    })
    # 签到接口是幂等的，网络闪断或服务端 5xx 时重试安全；401/400 直接返回。
    last: tuple[int, dict | str] = (0, 'no attempt')
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read().decode('utf-8', 'replace')
                try:
                    return r.status, json.loads(body)
                except json.JSONDecodeError:
                    return r.status, body
        except urllib.error.HTTPError as e:
            body = e.read().decode('utf-8', 'replace')
            try:
                parsed = json.loads(body)
            except json.JSONDecodeError:
                parsed = body
            last = (e.code, parsed)
            if e.code < 500 or attempt == retries - 1:
                return last
        except Exception as e:  # 网络异常
            last = (0, f'{type(e).__name__}: {e}')
            if attempt == retries - 1:
                return last
        time.sleep(1.5 * (attempt + 1))
    return last


# ---------------------------------------------------------------- 凭据解析

def fresh_token_from_memory() -> str | None:
    """从运行中的客户端进程内存取令牌，并用状态接口逐个校验。"""
    try:
        sys.path.insert(0, APP_DIR)
        import harvest_token
        toks = harvest_token.harvest()
    except Exception as e:
        log(f'内存抓取失败: {type(e).__name__}: {e}')
        return None
    for t in toks:
        if not token_usable(t, min_hours=0):
            continue
        code, body = api(PATH_STATUS, t)
        if code == 200 and isinstance(body, dict) and body.get('code') == 0:
            save_token_cache(t)
            return t
    return None


def resolve_token(cli_token: str | None, no_harvest: bool) -> tuple[str | None, str]:
    if cli_token:
        return cli_token, '--token 参数'
    env = os.environ.get('WB_TOKEN')
    if token_usable(env, min_hours=0):
        return env, '环境变量 WB_TOKEN'

    cached = load_token_cache()
    if token_usable(cached):
        return cached, '本地加密缓存'

    if not no_harvest:
        fresh = fresh_token_from_memory()
        if fresh:
            return fresh, 'WorkBuddy 进程内存（已通过接口校验）'

    if token_usable(cached, min_hours=0):
        return cached, '本地加密缓存（即将过期）'
    return None, '未找到'


# ---------------------------------------------------------------- 主流程

def main() -> int:
    ap = argparse.ArgumentParser(description='WorkBuddy 每日自动签到')
    ap.add_argument('--token', help='直接指定 accessToken（一般用不到）')
    ap.add_argument('--no-harvest', action='store_true', help='禁止从进程内存读取凭据')
    ap.add_argument('--json', action='store_true', help='输出机器可读 JSON')
    ap.add_argument('--quiet', action='store_true', help='仅在异常时输出')
    ap.add_argument('--show-token', action='store_true',
                    help='仅打印当前有效 token 后退出（用于手动填 GitHub Secret）')
    args = ap.parse_args()

    def out(payload: dict) -> None:
        if args.json:
            echo(json.dumps(payload, ensure_ascii=False))

    token, source = resolve_token(args.token, args.no_harvest)
    if not token:
        log('❌ 没拿到有效登录凭据。请先打开 WorkBuddy 客户端并确认已登录，然后重试。')
        out({'ok': False, 'error': 'no_credential', 'action': 'need_login'})
        return 2

    if not args.quiet:
        log(f'凭据来源：{source}')

    if args.show_token:
        echo(token)
        return 0

    # 第 1 步：查状态（幂等保护）
    code, body = api(PATH_STATUS, token)
    if code == 401 and not args.token:
        # 缓存或环境变量里的令牌可能已被服务端注销，重新从运行中的客户端内存取一次
        log('缓存凭据已失效（401），重新从客户端内存获取新令牌。')
        fresh = fresh_token_from_memory()
        if fresh:
            token, source = fresh, 'WorkBuddy 进程内存（401 后重新获取）'
            if not args.quiet:
                log(f'凭据来源：{source}')
            code, body = api(PATH_STATUS, token)
    if code == 401:
        log('❌ 凭据已失效（401）。请在 WorkBuddy 客户端重新登录后重试。')
        out({'ok': False, 'error': '401', 'action': 'need_login'})
        return 2
    if code != 200 or not isinstance(body, dict) or body.get('code') != 0:
        log(f'❌ 查询签到状态失败: http={code} body={str(body)[:300]}')
        out({'ok': False, 'error': 'status_failed', 'http': code, 'body': str(body)[:300]})
        return 3

    data = body.get('data') or {}
    streak = data.get('streak_days')
    credit = data.get('daily_credit')

    if data.get('today_checked_in'):
        log(f'✅ 今天已签到（连续 {streak} 天，今日 +{credit} 积分），无需重复领取。')
        record_success()
        out({'ok': True, 'action': 'skip_already_signed', 'streak_days': streak,
             'today_credit': credit, 'checked_in': True})
        return 0

    # 第 2 步：签到
    code, body = api(PATH_CHECKIN, token)
    msg = ''
    if isinstance(body, dict):
        msg = str(body.get('msg') or '')
        bcode = body.get('code')
    else:
        bcode = None

    if code == 200 and bcode == 0:
        d = (body or {}).get('data') or {}
        vcode, vbody = api(PATH_STATUS, token)
        vdata = (vbody.get('data') or {}) if isinstance(vbody, dict) else {}
        if vcode == 200 and vdata.get('today_checked_in'):
            d = {**d, **vdata}
            log(f'🎉 签到成功！+{d.get("today_credit", credit)} 积分，'
                f'连续 {d.get("streak_days", streak)} 天（已二次确认到账）。')
            record_success()
            out({'ok': True, 'action': 'clicked', 'streak_days': d.get('streak_days', streak),
                 'today_credit': d.get('today_credit', credit), 'checked_in': True,
                 'total_credits': d.get('total_credits'), 'verified': True})
            return 0
        log(f'❌ 签到提交成功但状态未确认: http={vcode} body={str(vbody)[:300]}')
        out({'ok': False, 'error': 'verify_failed', 'http': vcode,
             'body': str(vbody)[:300], 'checked_in': False})
        return 3

    if bcode == 10001 or '已签到' in msg:
        log(f'✅ 今天已签到（{msg}），无需重复领取。')
        record_success()
        out({'ok': True, 'action': 'skip_already_signed', 'msg': msg,
             'streak_days': streak, 'checked_in': True})
        return 0

    log(f'❌ 签到失败: http={code} body={str(body)[:300]}')
    out({'ok': False, 'error': 'checkin_failed', 'http': code, 'body': str(body)[:300]})
    return 3


if __name__ == '__main__':
    sys.exit(main())
