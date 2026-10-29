# WorkBuddy 每日自动签到（自动领取积分）

一套完整的自动签到方案：**开机自动领** + **关机也能领**（GitHub 云端）。

## 当前状态：已全部部署并验证通过（2026-10-29）

| 项目 | 状态 |
|---|---|
| 本机计划任务 | ✅ `WorkBuddy签到-登录时`、`WorkBuddy签到-每日 09:30` 已注册，实测结果码 0 |
| GitHub 私有仓库 | ✅ https://github.com/Jacdream/workbuddy-checkin |
| Actions 定时工作流 | ✅ active，北京时间每天 09:30（cron `30 1 * * *`） |
| Secret `WB_TOKEN` | ✅ 已写入，并已实测通过自动续期脚本刷新 |
| 云端首次运行 | ✅ success — https://github.com/Jacdream/workbuddy-checkin/actions |
| 本机签到实测 | ✅ 连续 4 天，今日 +100 积分 |

---

## 它做了什么

| 步骤 | 说明 |
|---|---|
| 1 | 拿到你本机已登录的 accessToken（不写死、不用手抄） |
| 2 | 先查签到状态：今天已签 → 直接退出，绝不重复提交 |
| 3 | 未签 → 调用官方签到接口，领取当日积分 |
| 4 | 结果写日志：`C:\Users\daier\AppData\Local\wbcheckin\checkin.log` |

安全护栏（写在代码里，不是口头承诺）：

- **接口白名单**：只允许访问 `/v2/billing/meter/checkin-activity-status` 和 `/v2/billing/meter/daily-checkin` 两个地址。
- **扣分黑名单**：URL 命中 `consume / deduct / pay / redeem / order / purchase / refund / transfer` 直接拒绝——这个脚本物理上不可能花你的积分。
- **幂等**：先查后签，重复运行无副作用。
- **凭据本地加密**：token 缓存用 Windows DPAPI 加密（`token.bin`），换用户/换机器解不开。
- **纯标准库**：签到主流程零第三方依赖（只有推送 GitHub Secret 用到 PyNaCl）。

---

## 方案一：开机自动领取（已生效）

两个 Windows 计划任务（用 `pythonw.exe` 静默运行，不弹黑框），执行的是 `run_all.py`：

| 任务名 | 触发时机 | 实际动作 |
|---|---|---|
| `WorkBuddy签到-登录时` | 登录 Windows 后 1 分钟 | 本机签到 + 把新 token 推给 GitHub |
| `WorkBuddy签到-每日` | 每天 09:30，错过时间自动补跑 | 同上 |

验证 / 手动跑一次：

```powershell
Start-ScheduledTask -TaskName 'WorkBuddy签到-每日'
Get-Content "$env:LOCALAPPDATA\wbcheckin\checkin.log" -Tail 5
```

卸载（恢复原状）：

```powershell
powershell -ExecutionPolicy Bypass -File .\install_tasks.ps1 -Uninstall
```

---

## 方案二：关机也能领（GitHub Actions，已部署）

GitHub 的服务器每天北京时间 09:30 替你调一次签到接口。电脑关着、断网、出差都不影响。

### token 为什么会自动续期

登录态 JWT 约 30 天过期。设计上做了自愈：

```
每次开机/每天 09:30  →  本机签到  →  用 PyNaCl sealed box 加密当前 token
                                   →  PUT 到仓库 Actions Secret（WB_TOKEN）
GitHub 每天 09:30    →  读 Secret  →  签到
```

只要**每 30 天内开过一次机**，云端凭据就一直是新鲜的，签到永不断。

> 本机环境变量 `GH_PAT` / `GH_REPO` 已设好，所以这条链路是全自动的。

### 日常维护清单

| 场景 | 要做的事 |
|---|---|
| 什么都不做 | 正常开机即可，全自动 |
| 想改云端签到时间 | 改 `checkin.yml` 的 cron（GitHub 用 UTC，北京时间减 8 小时；`09:30 北京` = `30 1 * * *`） |
| 想立即跑一次 | 仓库 `Actions` → `WorkBuddy 每日签到` → `Run workflow` |
| 令牌到期/想换令牌 | https://github.com/settings/tokens 新建，然后更新 `GH_PAT` 环境变量 |
| 超过 30 天没开机 | 云端会 401 失败，开机后跑一次 `run_all.py` 即恢复 |
| 彻底停用 | 本机跑 `install_tasks.ps1 -Uninstall`；GitHub 删仓库或禁用工作流 |

### 重新部署（换账号 / 换机器时）

```powershell
python deploy_github.py --pat <repo+workflow 权限的令牌>
```

脚本会：建私有仓库 → 上传全部文件 → 写 Secret → 触发一次并等结果。

---

## 排错

| 现象 | 原因 / 处理 |
|---|---|
| 退出码 2，提示"没拿到有效登录凭据" | WorkBuddy 客户端没运行或没登录。打开登录后再跑 |
| HTTP 401 | token 过期，客户端重新登录一次（本机会自动重新取） |
| `今天已签到，请明天再来`（code 10001） | 正常，脚本当成功处理 |
| 计划任务结果码非 0 | 客户端升级导致 python 路径变化时，用 `-Python` 参数重装任务 |
| Actions 报 401 | Secret 里的 token 过期了，本机跑一次 `run_all.py` 续期 |

查看日志：

```powershell
Get-Content "$env:LOCALAPPDATA\wbcheckin\checkin.log" -Tail 20
```

---

## 文件说明

| 文件 | 作用 |
|---|---|
| `wb_checkin.py` | 主程序：取凭据 → 查状态 → 签到（幂等 + 白名单） |
| `run_all.py` | 计划任务入口：本机签到 + 推送 token 续期 |
| `harvest_token.py` | 从运行中的客户端进程内存读取当前 token（只读、仅本机） |
| `install_tasks.ps1` | 注册 / 卸载 Windows 计划任务（方案一） |
| `push_token_to_github.py` | 把最新 token 加密写入 GitHub Actions Secret |
| `deploy_github.py` | 一键部署到 GitHub（建库 + 上传 + 写 Secret + 触发验证） |
| `.github/workflows/checkin.yml` | GitHub Actions 每日定时签到（方案二） |

---

## 安全提示

- 仓库是 **Private**，Secret 里只放 token，不放账号密码。
- `GH_PAT` 存在本机用户环境变量里（不会上传仓库）；如果电脑多人共用，建议用完删掉该变量，改为手动续期。
- 令牌如曾在任何对话/截图里明文出现过，建议部署稳定后到 https://github.com/settings/tokens 轮换一次。

---

## 边界声明

本项目只操作**你自己的账号**，等价于"到点了替你点一下签到按钮"。
请勿用于多账号刷分或代签他人账号；使用即表示你接受平台服务条款。
