# WorkBuddy 每日自动签到（自动领取积分）

一套完整的自动签到方案：**开机自动领** + **关机也能领**（GitHub 云端）。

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
- **纯标准库**：签到主流程零第三方依赖。

---

## 方案一：开机自动领取（已帮你装好，立刻生效）

已注册两个 Windows 计划任务（用 `pythonw.exe` 静默运行，不弹黑框）：

| 任务名 | 触发时机 |
|---|---|
| `WorkBuddy签到-登录时` | 登录 Windows 后 1 分钟 |
| `WorkBuddy签到-每日` | 每天 09:30，错过时间会自动补跑 |

验证 / 手动跑一次：

```powershell
Start-ScheduledTask -TaskName 'WorkBuddy签到-每日'
Get-Content "$env:LOCALAPPDATA\wbcheckin\checkin.log" -Tail 5
```

卸载（恢复原状）：

```powershell
powershell -ExecutionPolicy Bypass -File .\install_tasks.ps1 -Uninstall
```

**局限**：电脑关机 / 没登录时不会执行。要真正"关机也能领"，看方案二。

---

## 方案二：关机也能领（GitHub Actions 云端定时）

原理：把 token 存进私有仓库的 Actions Secret，由 GitHub 的服务器每天北京时间 09:30 替你调一次签到接口。你的电脑关着、断网、出差都不影响。

### 一次性部署（约 5 分钟）

1. 在 GitHub 新建一个 **私有仓库**（Private，务必私有），把本目录 `workbuddy-checkin` 的内容推上去。
   `.github/workflows/checkin.yml` 会被自动识别。
2. 仓库 → `Settings` → `Secrets and variables` → `Actions` → `New repository secret`
   - Name 填 `WB_TOKEN`
   - Secret 填你当前的 token：本机执行
     ```powershell
     cd "E:\workboddy工作文件夹\2026-10-29-20-49-07\workbuddy-checkin"
     python wb_checkin.py --json
     ```
     然后从 `%LOCALAPPDATA%\wbcheckin\token.bin` 拿不到明文——
     更省事的办法是运行下面的自动推送（推荐）。
3. **让 token 自动续期（推荐，一次配置长期有效）**

   token 有效期约 30 天，所以让本机每次开机顺手把新 token 推上去即可：

   - GitHub → `Settings` → `Developer settings` → `Personal access tokens` → `Fine-grained tokens`
   - 只授权你刚建的那个私有仓库，权限勾 **Secrets: Read and write**
   - 本机设置两个环境变量（用户级，永久）：
     ```powershell
     [Environment]::SetEnvironmentVariable('GH_PAT', '你的令牌', 'User')
     [Environment]::SetEnvironmentVariable('GH_REPO', 'owner/repo', 'User')
     ```
   - 然后手动跑一次：`python push_token_to_github.py`
   - 之后只要**每 30 天内开过一次机**，云端凭据就一直是新的，签到永不断。

4. 验证：仓库 `Actions` 页 → 选 `WorkBuddy 每日签到` → `Run workflow` 手动触发一次，看运行摘要。

> 想改时间：编辑 `checkin.yml` 里的 cron。GitHub 用 UTC，北京时间减 8 小时。`09:30 北京` = `30 1 * * *`。

---

## 方案三：最省事（纯官方能力，零代码）

WorkBuddy 客户端自带「定时任务」，你也可以在客户端里直接建一条每日签到任务。
优点是官方维护、不用管 token；缺点是本机版同样需要开机，云端模式则需要在对话里切到「云端」。

---

## 排错

| 现象 | 原因 / 处理 |
|---|---|
| 退出码 2，提示"没拿到有效登录凭据" | WorkBuddy 客户端没有运行或没登录。打开客户端登录后再跑一次 |
| HTTP 401 | token 过期，客户端重新登录一次即可（本机会自动重新取） |
| `今天已签到，请明天再来`（code 10001） | 正常，脚本会当成功处理，不会报错 |
| 计划任务结果码非 0 | 检查 `pythonw.exe` 路径是否还对（客户端升级会换目录时不会变，但 WorkBuddy 升级可能换 python 版本）；用 `-Python` 参数重装 |

查看日志：

```powershell
Get-Content "$env:LOCALAPPDATA\wbcheckin\checkin.log" -Tail 20
```

---

## 文件说明

| 文件 | 作用 |
|---|---|
| `wb_checkin.py` | 主程序：取凭据 → 查状态 → 签到（幂等 + 白名单） |
| `harvest_token.py` | 从运行中的客户端进程内存读取当前 token（只读、仅本机） |
| `install_tasks.ps1` | 注册 / 卸载 Windows 计划任务（方案一） |
| `push_token_to_github.py` | 把最新 token 推送进 GitHub Secret，实现云端自动续期 |
| `.github/workflows/checkin.yml` | GitHub Actions 每日定时签到（方案二） |

---

## 边界声明

本项目只操作**你自己的账号**，等价于"到点了替你点一下签到按钮"。
请勿用于多账号刷分或代签他人账号；使用即表示你接受平台服务条款。
