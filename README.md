# WorkBuddy 每日自动签到（自动领取积分）

一套完整的自动签到方案：**开机自动领** + **关机也能领**（GitHub 云端）。

## 当前状态：已部署并加固（2026-10-31 更新）

| 项目 | 状态 |
|---|---|
| 本机计划任务 | ✅ `WorkBuddy签到-登录时`、`WorkBuddy签到-每日 09:30`，实测结果码 0 |
| GitHub 私有仓库 | ✅ https://github.com/Jacdream/workbuddy-checkin |
| Actions 定时 | ✅ 每天 **6 个时间点**兜底，每 4 小时一次 |
| Secret `WB_TOKEN` | ✅ 已写入，2026-10-31 续期实测通过 |
| 云端运行 | ✅ 最近多次 success |
| 本机签到实测 | ✅ 连续 6 天，今日 +100 积分 |
| 令牌寿命 | ✅ 2026-12-28 到期，剩 58 天 |
| 体检机制 | ✅ 每次运行自动体检云端、Secret、令牌三项 |

> 为什么排 6 个时间点：GitHub 的 `schedule` 只是「尽力而为」。实测延迟经常超过 5 小时，
> 偶尔整天跳过而且不报错。脚本是幂等的（先查后签），多跑几次只多花二十秒机器时间，
> 却能把漏签概率压到接近 0。分钟数刻意避开 00 和 30，那两个时刻最拥挤。
>
> 为什么要保活：仓库连续 60 天没有提交，GitHub 会自动停用定时任务，而且不通知。
> 所以每月 1 号 workflow 自动提交一个时间戳文件，让定时任务一直活着。

---

## 它做了什么

| 步骤 | 说明 |
|---|---|
| 1 | 拿到本机已登录的 accessToken（不写死、不用手抄） |
| 2 | 先查签到状态：今天已签 → 直接退出，绝不重复提交 |
| 3 | 未签 → 调用官方签到接口，领取当日积分 |
| 4 | 结果写两份日志：`checkin.log`（签到）+ `run_all.log`（整条链路诊断） |

安全护栏（写在代码里）：

- **接口白名单**：只允许访问 `/v2/billing/meter/checkin-activity-status` 和 `/v2/billing/meter/daily-checkin`。
- **扣分黑名单**：URL 命中 `consume / deduct / pay / redeem / order / purchase / refund / transfer` 直接拒绝——物理上不可能花掉积分。
- **幂等**：先查后签，重复运行无副作用。
- **凭据本地加密**：WorkBuddy token 与 GitHub 令牌都用 Windows DPAPI 加密存本地，换用户/换机器解不开。
- **纯标准库**：签到主流程零第三方依赖（仅推送 Secret 用到 PyNaCl）。

---

## 方案一：开机自动领取（已生效）

两个 Windows 计划任务（`pythonw.exe` 静默运行，不弹黑框），执行 `run_all.py`：

| 任务名 | 触发时机 | 动作 |
|---|---|---|
| `WorkBuddy签到-登录时` | 登录后 1 分钟 | 本机签到 + 续期 GitHub Secret |
| `WorkBuddy签到-每日` | 每天 09:30，错过自动补跑 | 同上 |

- Python 解释器路径**自动探测**（取 `~/.workbuddy/binaries/python/versions` 下最高版本），WorkBuddy 升级换版本也不会失效。
- 手动跑：`Start-ScheduledTask -TaskName 'WorkBuddy签到-每日'`
- 看日志：`Get-Content "$env:LOCALAPPDATA\wbcheckin\run_all.log" -Tail 10`
- 卸载：`powershell -ExecutionPolicy Bypass -File .\install_tasks.ps1 -Uninstall`

### 异常告警（低噪音设计）

单次失败**不打扰你**——缓存 token 还能顶 30 天，多数失败下次自己就好了。
只有真的连续 2 天以上没签到成功，才弹 Windows 系统通知：

- 触发条件：本次失败 **且** 距上次成功 ≥ 2 天
- 通知标题：`WorkBuddy 已连续 N 天没签到成功`
- 同时写进 `run_all.log`，方便回查

测试告警通道是否可用：`python run_all.py --test-notify`

> 另一条安全规则：**签到失败时绝不续期 Secret**。
> 否则一次凭据失效就会把坏 token 推上云端，把小故障放大成"本机和云端全废"。

---

## 方案二：关机也能领（GitHub Actions，已部署）

### token 自动续期机制

登录态 JWT 实测寿命约 58 天（本次令牌 2026-12-28 到期），所以设计成自愈：

```
每次开机 / 每天 09:30  →  本机签到  →  PyNaCl sealed box 加密当前 token
                                    →  PUT 到仓库 Actions Secret（WB_TOKEN）
GitHub 每天 6 个时间点  →  读 Secret  →  签到（幂等，重复跑自动跳过）
```

只要**每 40 天内开过一次机**，云端凭据就一直是新鲜的。缺 PyNaCl 时脚本会自己装一次，
不会像 10-30 到 10-31 那样静默断掉三天。

### 三道防线各管一件事

| 防线 | 防的问题 | 出问题时的现象 |
|---|---|---|
| 本机计划任务 | 日常签到 | 日志里直接看到 |
| GitHub Actions | 关机期间兜底 | 体检报「云端签到已失灵」 |
| 本机体检 | 上面的防线悄悄失灵 | 系统通知弹出来 |

体检（`health_check.py`）每次运行都做，只看三件事：云端最近一次成功距今多久、
Secret 多久没更新、令牌还剩几天。同一个问题不会天天弹窗，出事了 12 小时提醒一次，
一般提醒 72 小时一次。

### GitHub 凭据管理

令牌**不再放环境变量**（同用户任何进程都能读），改存 DPAPI 加密文件：

```powershell
python gh_creds.py --pat <令牌> --repo owner/repo   # 保存
python gh_creds.py --show                            # 只看仓库名，不显示令牌
python gh_creds.py --clear                           # 删除
```

### 维护清单

| 场景 | 要做的事 |
|---|---|
| 日常 | 正常开机即可，全自动 |
| 改签到时间 | 改 `checkin.yml` 的 cron（UTC，北京时间 −8h；`09:13 北京` = `13 1 * * *`） |
| 立即跑一次 | 仓库 `Actions` → `WorkBuddy 每日签到` → `Run workflow` |
| 换令牌 | 见下方「轮换令牌」，或直接 `python rotate_token.py --pat <新令牌>` |
| 超 40 天没开机 | 云端 401（GitHub 会发失败邮件），开机跑一次 `run_all.py` 即恢复 |
| 看体检结论 | `python health_check.py`，详细数据在 `%LOCALAPPDATA%\wbcheckin\health.json` |
| 测试告警通道 | `python run_all.py --test-notify`，屏幕上应弹出系统通知 |
| 彻底停用 | 本机 `install_tasks.ps1 -Uninstall`；GitHub 删仓库或 Disable workflow |

### 轮换令牌（建议定期做）

顺序很重要：**先建新令牌并验证可用，再删旧的**。反过来会出现"新的还没生效、旧的已经作废"的尴尬。

1. 打开 https://github.com/settings/tokens/new?scopes=repo,workflow&description=wb-checkin-2
   （这个链接已经预填好 `repo` + `workflow` 两项权限）
2. 有效期选 **90 days**，点页面底部 **Generate token**，复制出现的 `ghp_...`（只显示这一次）
3. 本机执行：

   ```powershell
   python rotate_token.py --pat ghp_你刚复制的令牌
   ```

   脚本会：校验身份与权限 → 验证能读到仓库 → 加密保存覆盖旧令牌 → 用新令牌刷新一次 Secret。
4. 上面全部 ✅ 之后，回到 https://github.com/settings/tokens ，把**旧的那条**（创建时间较早、备注含 `wb-checkin`）点 **Delete**。

> 90 天到期前换一次即可。忘记换也没事：到期后云端会 401，GitHub 会给仓库主发失败邮件，本机断签 ≥2 天也会弹系统通知。

### 重新部署

```powershell
python deploy_github.py --pat <repo+workflow 权限的令牌>
```

---

## 已知风险与边界（重要）

这些是这个方案真实的软肋，按影响排序：

| # | 风险 | 影响 | 现状 / 缓解 |
|---|---|---|---|
| 1 | GitHub cron 延迟或跳跑 | 当天可能没跑 | 已用 3 个时间点兜底 + 幂等；仍非 100% 保证 |
| 2 | token 约 30 天过期 | 云端 401 | 每次开机自动续期；超 30 天不开机会断 |
| 3 | 客户端升级改内存结构 | 本机抓不到 token | 靠缓存（30 天）顶住；真失效表现为退出码 2，需适配 |
| 4 | 客户端未登录 | 无有效凭据 | 重登一次即可恢复 |
| 5 | 安全软件拦内存读取 | 抓取失败 | 只读、仅本进程所属用户；被拦截时退回缓存 |
| 6 | PAT 泄露 | 可改 workflow 窃 token | 已迁到 DPAPI；令牌曾在对话中明文出现，建议轮换一次 |
| 7 | 平台风控 / 条款 | 理论上有判定违规风险 | 脚本只做「查状态 + 签到」，无扣分、无批量、无多账号 |
| 8 | Actions 额度 | 私有仓库消耗免费分钟 | 约 45 分钟/月，免费额度 2000 分钟/月，可忽略 |
| 9 | 本地失败无主动告警 | 可能几天后才发现 | ✅ 已加：断签 ≥2 天才弹系统通知（`--test-notify` 可自测） |
| 10 | 失败时误推坏 token | 本机失效连带云端失效 | ✅ 已修：签到未成功时跳过续期（已实测） |

---

## 文件说明

| 文件 | 作用 |
|---|---|
| `wb_checkin.py` | 主程序：取凭据 → 查状态 → 签到（幂等 + 白名单） |
| `run_all.py` | 计划任务入口：签到 + 续期 + 保活 + 体检，记录全流程日志 |
| `health_check.py` | 体检：云端运行状态、Secret 新鲜度、令牌剩余寿命 |
| `repo_keepalive.py` | 保活：距上次提交超 25 天就补一次，防止定时任务被停用 |
| `notify.ps1` | 弹 Windows 系统通知（Toast，失败时兜底用气泡提示） |
| `harvest_token.py` | 从运行中的客户端进程内存读取 token（只读、仅本机） |
| `gh_creds.py` | GitHub 令牌的 DPAPI 加密存取 |
| `install_tasks.ps1` | 注册 / 卸载计划任务，自动探测 Python 路径 |
| `push_token_to_github.py` | 把最新 token 加密写入 Actions Secret（缺 PyNaCl 会自己装） |
| `deploy_github.py` | 一键部署：建库 + 上传 + 写 Secret + 触发验证 |
| `.github/workflows/checkin.yml` | 云端定时签到，6 个时间点 + 失败重试 |

---

## 边界声明

只操作**你自己的账号**，等价于"到点了替你点一下签到按钮"。
请勿用于多账号刷分或代签他人账号；使用即表示你接受平台服务条款。
