# Doubao Daily Check-in Auto

[简体中文](README.md)

A small automation tool that does **only the daily check-in**: it uses a headless browser channel by default and falls back to Windows desktop UI automation. It never clicks "Go to task", "Claim now", or any reward button, never fills in credentials, and never claims task rewards.

## 📝 Description

`doubao-daily-checkin` automates the repetitive "open client → find entry → click check-in → confirm credit" flow for individual users who claim Doubao's daily quota. Safety is the primary design goal: the scope is strictly limited to the daily check-in (no quests, invites, or milestone rewards); read-only deduplication plus a pending ledger guarantee never clicking twice in one day; the login session lives only in a local gitignored profile, with cookies, tokens, and phone numbers redacted from logs. Technically it uses a headless-browser-first, Windows-UI-fallback dual-channel architecture and emits structured JSON results, making it easy to wire into a daily scheduled task and summarize as a short report.

> Unofficial project, not affiliated with Doubao/ByteDance. Check the platform terms yourself; UI changes may break the script.

## ✨ Features

- **Check-in only**: strictly limited to the daily check-in — no quests, no reward claims.
- **Two channels**: headless browser first (no desktop occupation, works while locked), screen automation as fallback.
- **Idempotent**: read-only state check first; if already checked in, skip without clicking.
- **No double-claim**: an ambiguous click writes a "pending" ledger; later runs are read-only until confirmed.
- **Privacy first**: cookies stay in a local browser profile; logs and results are redacted; the profile is gitignored.

## 🧠 How it works

```
                       ┌─ "Already checked in" text / checkmark → already_signed (no click)
run ── headless ───────┼─ Not signed + click allowed → click once → re-read at 0/2/4/6s
                       └─ login expired / UI changed → fall back to screen UI
                                                  │
                                   locked / security dialog → blocked / locked
                                   client not running → autostart (never fills credentials)
                                   click unconfirmed → pending ledger → read-only next run
```

1. **Session**: a one-time QR login (or cookie import) creates a Playwright persistent profile. Headless then opens `https://www.doubao.com/pc/agent-explore` with that local session.
2. **Dedup**: page text is scanned for "already checked in / claimed today / come back tomorrow". The UI channel additionally template-matches a checkmark when `assets/signed_check.png` is provided (optional, see below); if the file is absent it is skipped and text-based dedup still applies.
3. **Click & verify**: only "Sign in now / Check in" buttons are matched, clicked once, then verified at 0/2/4/6 seconds. Ambiguous results become `clicked_unconfirmed` for a later read-only check.
4. **Fallback**: when headless is unavailable, it checks for a locked desktop and Windows security dialogs, locates the client window by process name, and uses the credit panel or main-card entry — still clicking only the check-in button.
5. **Logging**: results are printed as a single JSON line and written to `logs/`. `safe()` redacts cookie/token/JWT/phone-shaped content.

## 📁 Layout

```
doubao-daily-checkin/
├── SKILL.md                     # agent skill definition (behavior, boundaries, status semantics)
├── scripts/
│   ├── doubao_checkin.py        # main entry: headless first + screen fallback
│   └── doubao_checkin_web.py    # headless channel: login, query, check-in
└── .gitignore                   # excludes session profile, logs, caches
```

> Optional `assets/signed_check.png`: used only by the screen-fallback channel to template-match the "already checked in" checkmark. This binary is not included in the repo; when the file is missing, the script skips template matching and falls back to text-based dedup — the headless main channel is unaffected. To enable it, crop a grey checkmark icon from the UI into that path yourself (contains no personal data).

## 🚀 Usage

### 1. Prepare

- Windows 10/11, Python 3.10+, Microsoft Edge installed locally (no Chromium download needed).
- The screen fallback also needs the "Screen Automation Helper" CLI, pointed to by `DOUBAO_SAH_CLI`. Skip this if you only use headless.

```bash
git clone <your-repo-url>.git
cd doubao-daily-checkin
pip install playwright cryptography
```

### 2. One-time login

```bash
python scripts/doubao_checkin_web.py login
```

A visible browser opens; **you** complete the QR/phone login. The script only detects whether session cookies exist — it never reads or prints their values. The session is stored in `.signin_profile_v3/` (gitignored).

To import from an already logged-in Doubao desktop client (if its cookie encryption is supported):

```bash
python scripts/doubao_checkin_web.py import-client-cookies
```

### 3. Query and check in

```bash
python scripts/doubao_checkin_web.py query          # read-only, no clicks
python scripts/doubao_checkin.py run                # recommended: headless first, screen fallback
python scripts/doubao_checkin.py status             # read-only status, no clicks
python scripts/doubao_checkin.py doctor             # environment check
```

Sample `run` output:

```json
{"date": "2026-12-09", "status": "already_signed", "channel": "web_headless", "message": "Already checked in today; nothing was clicked"}
```

### 4. Scheduling (optional)

Create a daily agent task, e.g. 08:50 (Asia/Shanghai): run `python scripts/doubao_checkin.py run` and summarize `status` and `message` into one short report. On `blocked` / `failed`, explain the blocker; never handle login or security dialogs on the user's behalf. Extra catch-up runs are safe — an existing check-in simply returns `already_signed`.

## ⚙️ Environment variables

| Variable | Purpose | Default |
|---|---|---|
| `DOUBAO_WEB_PROFILE` | headless session directory | `.signin_profile_v3` in project |
| `DOUBAO_WEB_FIRST` | set `0` to disable headless priority | `1` |
| `DOUBAO_WEB_CLAIM` | set `0` to forbid all clicks | `1` |
| `DOUBAO_WEB_UA` | override browser User-Agent | built-in client UA |
| `DOUBAO_LOG_DIR` | logs and screenshots directory | `logs/` in project |
| `DOUBAO_CLIENT_EXE` | Doubao Work client path | common install path |
| `DOUBAO_AUTOSTART` | set `0` to disable client autostart | `1` |
| `DOUBAO_SAH_CLI` | Screen Automation Helper CLI path | common path under `%LOCALAPPDATA%` |
| `DOUBAO_ACCOUNT_HINT` | account nickname fragment for screen-channel entry lookup (optional) | empty |

## 📊 Status values

| status | Meaning |
|---|---|
| `signed` | Check-in succeeded or was confirmed on re-read |
| `already_signed` | Already checked in today; no duplicate click |
| `need_login` | Session missing/expired; one manual QR login is needed |
| `pending` | Read-only mode found a clickable button; nothing was clicked |
| `blocked` | Locked desktop / security dialog / not logged in / pending ledger; manual action needed |
| `locked` | Desktop locked; skipped quietly |
| `failed` | Runtime error; see the redacted `message` |

## 🔐 Security & privacy

- **Never commit the session**: `.signin_profile_v3/` contains session cookies, equivalent to account credentials. It is gitignored. If you suspect exposure, sign out of Doubao immediately to invalidate the session.
- **No stored credentials**: username/password and verification codes are entered by you in the browser. The script neither reads nor logs them.
- **No authorization clicks**: Windows Security / UAC dialogs result in `blocked` — they are never clicked by the script.
- **No private endpoints**: only visible page buttons are used, avoiding ambiguous receipts from private check-in APIs.
- This repository contains no real session, token, or personal identity data. If you generate a local profile, do not upload, share, or bundle it into backups.

## ⚠️ Disclaimer

For personal learning and automation practice only. Not an official Doubao product and no quota or reward is guaranteed. By using it you accept the risks around account security, platform changes, and automation itself.

## 📄 License

Released under the [MIT License](LICENSE), Copyright (c) 2026 Penicillin508. You may freely use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the software, provided the copyright and permission notices are retained. The software is provided "AS IS", without warranty of any kind. See [LICENSE](LICENSE) for details.

[中文文档](README.md)
