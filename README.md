# 豆包工作每日自动签到（Doubao Work Daily Check-in）

[English](README_EN.md)

一个只做「每日签到」的自动化小工具：默认走无界面的浏览器通道，失败时回退到 Windows 桌面屏幕自动化。不会点击任何「去完成 / 立即领 / 奖励」按钮，不填写账号密码，也不领取任务奖励。

## 📝 项目描述（Description）

`doubao-daily-checkin` 面向需要每天领取豆包工作额度的个人用户，把「打开客户端 → 找到签到入口 → 点击签到 → 确认到账」这一重复流程自动化。它以**安全边界**为第一设计目标：范围严格限定在每日签到，不触碰任务、邀请或里程碑奖励；只读判重与待确认台账确保同一天绝不重复点击；登录态只保存在本机 profile 并已被 `.gitignore` 排除，Cookie、Token 与手机号在日志中统一脱敏。技术上采用 headless 浏览器优先、Windows 屏幕自动化兜底的双通道架构，输出结构化 JSON 结果，便于接入每日定时任务并汇总为一条中文播报。

> 非官方项目，与豆包工作/字节跳动无关。请自行评估是否符合平台使用条款；页面改版可能导致失效。

## ✨ 特性

- **只签到**：范围严格限定为每日签到，不碰任务与奖励。
- **双通道**：headless 网页通道优先（不占桌面、锁屏也能跑），屏幕自动化兜底。
- **幂等**：先只读判断今日是否已签；已签一律跳过，绝不重复点击。
- **防重复领取**：点击后结果不明确时写「待确认台账」，后续运行只读复查。
- **隐私优先**：Cookie 只留在本地浏览器 profile；日志与结果统一脱敏；profile 已被 `.gitignore` 排除。

## 🧠 工作原理

```
                       ┌─ 已签到文案 / 勾选标记 → already_signed（不点击）
run ── headless 通道 ──┼─ 未签到 + 允许点击 → 点一次「立即签到」→ 0/2/4/6 秒回读
                       └─ 登录失效/页面改版 → 回退屏幕通道
                                                  │
                                   锁屏/安全弹窗 → blocked/locked
                                   客户端未启动 → 可自行启动（不代填凭据）
                                   点击未确认 → pending 台账 → 后续只读复查
```

1. **登录态**：一次性扫码（或由本机客户端导入 Cookie）生成一个 Playwright 持久化 profile。此后 headless 打开 `https://www.doubao.com/pc/agent-explore`，复用本地会话。
2. **判重**：读取页面文本，命中「已签到 / 今日已领 / 明日再来」或「有签到卡片但没有签到按钮」即判定今日已签；屏幕通道在提供 `assets/signed_check.png`（可自选，见下）时还会用模板匹配勾选标记，文件缺失时自动跳过、仍以文案判重。
3. **点击与回读**：只匹配「立即签到 / 去签到」按钮，点击一次后在 0、2、4、6 秒回读成功文案或按钮消失；模糊结果记为 `clicked_unconfirmed`，留给下次只读确认。
4. **兜底**：headless 不可用时检查锁屏与 Windows 安全弹窗，按进程名定位客户端窗口，再走额度面板或主界面签到卡片，同样只点签到行按钮。
5. **记录**：结果输出为单行 JSON，同时写入 `logs/`；`safe()` 会对 Cookie、Token、JWT、手机号等形态内容做脱敏。

## 📁 目录结构

```
doubao-daily-checkin/
├── SKILL.md                     # agent 技能定义（原理、边界、结果口径）
├── scripts/
│   ├── doubao_checkin.py        # 主入口：headless 优先 + 屏幕兜底
│   └── doubao_checkin_web.py    # headless 通道：登录态、查询、签到
└── .gitignore                   # 排除登录态 profile、日志、缓存
```

> 可选的 `assets/signed_check.png`：仅屏幕兜底通道用于模板匹配「已签到」勾选标记。仓库不含此二进制文件；代码检测到文件缺失时会自动跳过模板匹配，改用文案判重，不影响 headless 主通道。如需启用，自行从客户端界面裁剪一个灰色对勾图标放到该路径即可（不含任何个人信息）。

## 🚀 使用方法

### 1. 准备环境

- Windows 10/11，Python 3.10+，本机已安装 Microsoft Edge（无需下载 Chromium）。
- 屏幕兜底通道还需要「屏幕自动化小助手」CLI，并用 `DOUBAO_SAH_CLI` 指向其可执行文件；只用 headless 时可跳过。

```bash
git clone <your-repo-url>.git
cd doubao-daily-checkin
pip install playwright cryptography
```

### 2. 一次性建立登录态

```bash
python scripts/doubao_checkin_web.py login
```

会打开一个可见浏览器窗口，请**你自己**扫码或登录。脚本只检测会话 Cookie 是否出现，不读取或打印 Cookie 值。登录态保存在项目目录下的 `.signin_profile_v3/`（已被 `.gitignore` 排除）。

如果希望从已登录的豆包工作客户端导入（取决于客户端 Cookie 加密格式是否支持）：

```bash
python scripts/doubao_checkin_web.py import-client-cookies
```

### 3. 查询与签到

```bash
python scripts/doubao_checkin_web.py query          # 只读查询，不点任何按钮
python scripts/doubao_checkin.py run                # 推荐入口：headless 优先，失败回退屏幕
python scripts/doubao_checkin.py status             # 只读状态，不点击
python scripts/doubao_checkin.py doctor             # 环境自检
```

`run` 输出示例：

```json
{"date": "2026-12-09", "status": "already_signed", "channel": "web_headless", "message": "页面显示今日已签到，未点击任何按钮"}
```

### 4. 定时任务（可选）

在 agent 平台创建每日任务，例如每天 08:50（Asia/Shanghai），任务内容为：运行 `python scripts/doubao_checkin.py run`，把输出 JSON 的 `status` 与 `message` 汇总成一条中文结果；出现 `blocked` / `failed` 时说明阻塞点，不代替用户处理登录或安全弹窗。可另设若干补签时点；已签到时会直接返回 `already_signed`。

## ⚙️ 环境变量

| 变量 | 作用 | 默认值 |
|---|---|---|
| `DOUBAO_WEB_PROFILE` | headless 登录态目录 | 项目下 `.signin_profile_v3` |
| `DOUBAO_WEB_FIRST` | 设为 `0` 禁用 headless 优先 | `1` |
| `DOUBAO_WEB_CLAIM` | 设为 `0` 禁止任何点击 | `1` |
| `DOUBAO_WEB_UA` | 覆盖浏览器 User-Agent | 内置客户端 UA |
| `DOUBAO_LOG_DIR` | 日志与截图目录 | 项目下 `logs/` |
| `DOUBAO_CLIENT_EXE` | 豆包工作客户端路径 | 常见安装路径 |
| `DOUBAO_AUTOSTART` | 设为 `0` 禁止自动启动客户端 | `1` |
| `DOUBAO_SAH_CLI` | 屏幕自动化小助手 CLI 路径 | `%LOCALAPPDATA%` 下常见路径 |

## 📊 结果状态

| status | 含义 |
|---|---|
| `signed` | 本次签到成功或复查确认成功 |
| `already_signed` | 今日已签到，未重复点击 |
| `need_login` | 登录态缺失或失效，需人工扫码一次 |
| `pending` | 只读模式检测到可点击按钮，未点击 |
| `blocked` | 锁屏 / 安全弹窗 / 未登录 / 待确认未清，需人工处理 |
| `locked` | 桌面锁屏，本次安静跳过 |
| `failed` | 运行异常，见脱敏后的 `message` |

## 🔐 安全与隐私

- **绝不提交登录态**：`.signin_profile_v3/` 含会话 Cookie，等同于账号凭据，已由 `.gitignore` 排除；如怀疑泄露，请立即在豆包工作中退出登录使会话失效。
- **不保存凭据**：账号密码、验证码一律由用户本人在浏览器中操作；脚本不读取、不写日志、不输出到结果 JSON。
- **不代点授权**：遇到 Windows 安全中心 / UAC 弹窗直接报 `blocked`，不代用户点击。
- **不调用私有签到接口**：只操作页面上可见的签到按钮，避免模糊回执吃掉当天额度。
- 本仓库不含任何真实登录态、Token 或个人身份信息；如果你在自用环境生成了 profile，请勿上传、分享或打包进备份。

## ⚠️ 免责声明

本项目仅供个人学习与自动化实践，非豆包工作官方产品，不提供任何额度或奖励承诺。使用即表示你已了解并自行承担账号安全、平台规则变化及自动化操作带来的风险。

## 📄 许可证

本项目采用 [MIT License](LICENSE) 开源，Copyright (c) 2026 Penicillin508。你可以自由使用、复制、修改、合并、发布、分发、再许可和/或销售本软件，前提是保留版权声明与许可声明；软件按「原样」提供，不作任何明示或暗示的担保。详见 [LICENSE](LICENSE)。

[English documentation](README_EN.md)
