#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""豆包工作客户端每日签到（仅签到）。

用法：
    python doubao_checkin.py doctor   # 环境自检，不操作界面
    python doubao_checkin.py status   # 只读查看签到状态（不点击）
    python doubao_checkin.py run      # 执行签到并写日志

只使用屏幕自动化 CLI 的可见界面操作；不读取凭据、不填写密码、不点任务或奖励按钮。
经用户授权，客户端未启动时可自动启动，可用 DOUBAO_AUTOSTART=0 关闭。
"""

import argparse
import ctypes
import json
import os
import re
import subprocess
import sys
import time
from ctypes import wintypes
from datetime import datetime

CLI = os.environ.get(
    "DOUBAO_SAH_CLI",
    os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Xiaozs",
                 "ScreenAutomationHelper", "ScreenAutomationHelper.exe"),
)
SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATE = os.path.join(SKILL_DIR, "assets", "signed_check.png")
LOG_DIR = os.environ.get("DOUBAO_LOG_DIR", os.path.join(SKILL_DIR, "logs"))
SHOT_DIR = os.path.join(LOG_DIR, "screenshots")
PENDING_FILE = os.path.join(LOG_DIR, "doubao_checkin_pending.json")
CLIENT_EXE = os.environ.get("DOUBAO_CLIENT_EXE", r"C:\Program Files\DouBaoWork\DoubaoWork.exe")
AUTOSTART = os.environ.get("DOUBAO_AUTOSTART", "1") not in ("0", "false", "False")

PANEL_REGION = "1000,100,1920,1020"
MENU_REGION = "0,380,330,900"
ACCOUNT_REGION = "0,850,300,1020"
MAIN_REGION = "0,0,1920,1020"
MAIN_SIGNIN_REGION = "0,700,350,1020"

# 借鉴 L0NE-6/DoubaoWork-Daily：任务卡片在、按钮消失 = 今日已签（最可靠判据）
ALREADY_TEXTS = ("已签到", "今日已领", "明日再来", "今日已签到")
SUCCESS_TEXTS = ("签到成功", "领取成功", "今日已领", "明日再来")
# 仅用于从主界面卡片进入额度面板，绝不点击任务/奖励类按钮
PANEL_ENTRY_TEXTS = ("今日签到", "签到领额度")

_SENSITIVE_ASSIGNMENT = re.compile(
    r"(?i)\b(sessionid(?:_ss)?|cookie|authorization|access_token|refresh_token|token|password)\s*[:=]\s*\S+"
)
_JWT_TOKEN = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
_PHONE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")


def safe(text):
    """日志/结果内的文本脱敏，避免凭据形态内容外泄。"""
    value = str(text or "")
    value = _SENSITIVE_ASSIGNMENT.sub("[REDACTED]", value)
    value = _JWT_TOKEN.sub("[REDACTED_TOKEN]", value)
    value = _PHONE.sub("[REDACTED_PHONE]", value)
    return value[:400]


def call(*args, timeout=45):
    """调用屏幕自动化 CLI，返回解析后的 JSON。"""
    try:
        proc = subprocess.run(
            [CLI, "cli", *[str(a) for a in args]],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": safe(exc)}
    raw = (proc.stdout or "").strip()
    try:
        return json.loads(raw)
    except Exception:
        return {
            "ok": False,
            "error": "CLI 返回非 JSON",
            "raw": safe(raw[:400]),
            "stderr": safe((proc.stderr or "")[:400]),
        }


def find_text(text, region=None, target="task"):
    args = ["screen", "find", "--text", text, "--target", target]
    if region:
        args += ["--region", region]
    data = call(*args)
    return data.get("matches", []) if data.get("ok") else []


def recognize(region, target="task"):
    data = call("screen", "recognize", "--region", region, "--target", target, "--text-only")
    return data.get("text", "") if data.get("ok") else ""


def wait_text(texts, region=None, timeout=12, interval=0.5):
    deadline = time.time() + timeout
    while time.time() < deadline:
        for text in texts:
            matches = find_text(text, region=region)
            if matches:
                return matches
        time.sleep(interval)
    return []


def click_point(point):
    return call("task", "click", "--point", "{},{}".format(int(point[0]), int(point[1])))


def scroll(point, amount, direction):
    return call(
        "task", "scroll",
        "--point", "{},{}".format(point[0], point[1]),
        "--amount", str(amount),
        "--direction", direction,
    )


def enum_windows():
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def callback(hwnd, _):
        length = ctypes.windll.user32.GetWindowTextLengthW(hwnd)
        if length:
            buf = ctypes.create_unicode_buffer(length + 1)
            ctypes.windll.user32.GetWindowTextW(hwnd, buf, length + 1)
            pid = wintypes.DWORD()
            ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            found.append((hwnd, buf.value, pid.value))
        return True

    ctypes.windll.user32.EnumWindows(callback, 0)
    return found


def desktop_locked():
    """通过输入桌面是否可用判断锁屏；锁屏时返回 True。"""
    user32 = ctypes.windll.user32
    user32.OpenInputDesktop.argtypes = [ctypes.c_uint, ctypes.c_int, ctypes.c_uint]
    user32.OpenInputDesktop.restype = ctypes.c_void_p
    handle = user32.OpenInputDesktop(0, 0, 0x0001)  # DESKTOP_SWITCHDESKTOP
    if handle:
        user32.CloseDesktop(handle)
        return False
    return True


def security_dialog():
    data = call("window", "list-visible")
    for window in data.get("windows", []):
        title = window.get("title", "")
        if any(key in title for key in ("Windows Security", "Windows 安全中心", "用户账户控制")):
            return safe(title)
    return None


def find_client_window():
    def pick():
        data = call("window", "list-visible")
        for window in data.get("windows", []):
            process = str(window.get("process", "")).lower()
            # 只认客户端进程名，不能用标题包含「豆包工作」——浏览器标签/文档标题会误命中
            if process in ("doubaowork.exe", "doubaowork"):
                return window
        return None

    window = pick()
    if window:
        return window
    # 最小化时 list-visible 不返回，用 Win32 枚举并按进程名恢复、最大化
    restored = False
    k32 = ctypes.windll.kernel32
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
    ]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    for hwnd, _, pid in enum_windows():
        try:
            proc = k32.OpenProcess(0x1000, False, pid)
            if not proc:
                continue
            buf = ctypes.create_unicode_buffer(260)
            size = wintypes.DWORD(260)
            k32.QueryFullProcessImageNameW(proc, 0, buf, ctypes.byref(size))
            k32.CloseHandle(proc)
            name = os.path.basename(buf.value).lower()
        except Exception:  # noqa: BLE001
            continue
        if name in ("doubaowork.exe", "doubaowork"):
            ctypes.windll.user32.ShowWindow(hwnd, 9)
            ctypes.windll.user32.ShowWindow(hwnd, 3)
            ctypes.windll.user32.SetForegroundWindow(hwnd)
            restored = True
    if restored:
        time.sleep(1.5)
    return pick()


def ensure_client():
    """用户授权：客户端未启动时自行启动并等待窗口出现；不代填账号密码。"""
    if find_client_window():
        return True, ""
    if not AUTOSTART:
        return False, "未找到豆包工作客户端窗口（自动启动已关闭）"
    if not os.path.exists(CLIENT_EXE):
        return False, "未找到客户端窗口，且客户端程序不存在：{}".format(CLIENT_EXE)
    try:
        subprocess.Popen([CLIENT_EXE], close_fds=True)
    except Exception as exc:  # noqa: BLE001
        return False, "启动客户端失败：{}".format(safe(exc))

    deadline = time.time() + 90
    while time.time() < deadline:
        if desktop_locked():
            return False, "等待客户端时桌面锁屏，本次跳过"
        dialog = security_dialog()
        if dialog:
            return False, "检测到系统安全弹窗，需手动处理：{}".format(dialog)
        window = find_client_window()
        if window:
            time.sleep(3)
            if find_client_window():
                return True, "已自行启动豆包工作客户端"
        time.sleep(2)
    return False, "客户端已启动但 90 秒内未出现可操作窗口（可能未完成登录）"


def begin_task(window):
    data = call("task", "begin", "--handle", str(window["handle"]))
    if not data.get("ok"):
        return None, safe(data.get("error", "无法绑定窗口"))
    target_id = data.get("target", {}).get("target_id")
    if target_id:
        call("window", "ensure-visible", "--target", target_id, "--activate")
    return target_id, None


def open_credit_panel():
    """优先复用已打开的额度面板；其次走主界面签到卡片；最后才走账号菜单。"""
    panel_text = recognize(PANEL_REGION)
    if any(marker in panel_text for marker in ("累计获得额度", "做任务", "免费用豆包工作")):
        return True, "PANEL_READY"

    main_text = recognize(MAIN_SIGNIN_REGION)
    if "今日签到" in main_text or "立即签到" in main_text:
        return True, "MAIN_CARD"

    # 账号昵称片段可选配置，避免把个人账号名写死在代码里
    account_hint = os.environ.get("DOUBAO_ACCOUNT_HINT", "")
    account = find_text(account_hint, region=ACCOUNT_REGION) if account_hint else []
    if not account:
        account = find_text("免费体验", region=ACCOUNT_REGION)
    if account:
        point = max(account, key=lambda m: m["center"][1])["center"]
    else:
        point = (109, 970)  # 最大化窗口左下角账号入口，来自实测 UI 地图
    click_point(point)
    time.sleep(0.6)

    item = wait_text(["免费用豆包工作", "免费用豆包"], region=MENU_REGION, timeout=8)
    if item:
        click_point(item[0]["center"])
    else:
        # 历史实测：刚启动客户端时账号菜单流程可能失败，但主界面左下角签到卡片可直接签到
        entry = None
        for text in PANEL_ENTRY_TEXTS:
            matches = find_text(text, region=MAIN_SIGNIN_REGION)
            if matches:
                entry = matches[0]
                break
        if not entry:
            return False, "账号菜单和主界面签到卡片均未找到签到入口"
        return True, "MAIN_CARD"

    panel = wait_text(["做任务", "累计获得额度", "签到领额度", "每日签到"], region=PANEL_REGION, timeout=18)
    if not panel:
        return False, "额度面板未加载（可能登录态失效或被系统弹窗拦截）"
    return True, ""


def scroll_top():
    for _ in range(6):
        scroll((1600, 500), 500, "up")
        time.sleep(0.15)


def locate_signin_row():
    scroll_top()
    for _ in range(10):
        matches = find_text("每日签到", region=PANEL_REGION)
        if matches:
            return matches[0]
        scroll((1600, 500), 220, "down")
        time.sleep(0.35)
    return None


def row_button_region(row):
    """签到行右侧的按钮区域，避免误点到其他任务行。"""
    x1, y1, x2, y2 = row["box"]
    return "{},{},{},{}".format(
        max(0, int(x1) - 20), max(0, int(y1) - 15),
        min(1920, int(x2) + 430), min(1020, int(y2) + 45),
    )


def find_button(region=None):
    for text in ("立即签到", "去签到"):
        matches = find_text(text, region=region or PANEL_REGION)
        if matches:
            return matches
    return []


def signed_mark(row):
    """在「每日签到」行右侧用模板匹配灰色勾选标记。"""
    if not os.path.exists(TEMPLATE):
        return []
    x2, y1, y2 = row["box"][2], row["box"][1], row["box"][3]
    region = "{},{},{},{}".format(x2 + 290, max(0, y1 - 20), x2 + 460, min(1020, y2 + 25))
    data = call(
        "screen", "match",
        "--template", TEMPLATE,
        "--region", region,
        "--target", "task",
        "--threshold", "0.78",
    )
    return data.get("matches", []) if data.get("ok") else []


def read_points():
    text = recognize("1000,300,1910,1000")
    match = re.search(r"([\d,]+)\s*点", text)
    return int(match.group(1).replace(",", "")) if match else None


def screenshot(tag):
    """异常留证，仅截屏幕可见区域，不读取任何凭据。"""
    try:
        os.makedirs(SHOT_DIR, exist_ok=True)
        path = os.path.join(SHOT_DIR, "doubao_{}_{}.png".format(
            tag, datetime.now().strftime("%Y%m%d-%H%M%S")))
        data = call("screen", "capture", "--target", "task", "--output", path, timeout=30)
        return path if data.get("ok") or os.path.exists(path) else None
    except Exception:  # noqa: BLE001
        return None


def load_pending():
    """待确认台账：点击后、确认前保留，后续运行只读不重复点击。"""
    try:
        with open(PENDING_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if data.get("date") == datetime.now().strftime("%Y-%m-%d"):
            return data
        os.remove(PENDING_FILE)
    except (OSError, ValueError):
        pass
    return None


def save_pending(step):
    os.makedirs(LOG_DIR, exist_ok=True)
    payload = {
        "date": datetime.now().strftime("%Y-%m-%d"),
        "at": datetime.now().isoformat(timespec="seconds"),
        "step": step,
    }
    with open(PENDING_FILE, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False)


def clear_pending():
    try:
        os.remove(PENDING_FILE)
    except OSError:
        pass


def result(status, message, **extra):
    payload = {
        "date": datetime.now().strftime("%Y-%m-%d"),
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "status": status,
        "message": safe(message),
    }
    payload.update(extra)
    return payload


def save(payload):
    os.makedirs(LOG_DIR, exist_ok=True)
    day = payload["date"]
    with open(os.path.join(LOG_DIR, "doubao_checkin_{}.json".format(day)), "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    with open(os.path.join(LOG_DIR, "doubao_checkin_history.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(payload, ensure_ascii=False) + "\n")


def signin_from_main_card(pending, click_enabled):
    """主界面左下角签到卡片直接签到：少一步面板操作。"""
    text = recognize(MAIN_SIGNIN_REGION)
    if any(t in text for t in ALREADY_TEXTS):
        clear_pending()
        return result("already_signed", "今日已签到（主界面显示已签到标记），未重复点击")

    button = (find_text("立即签到", region=MAIN_SIGNIN_REGION)
              or find_text("去签到", region=MAIN_SIGNIN_REGION))
    if not button:
        shot = screenshot("main_card_button_missing")
        if pending:
            return result("blocked", "上次点击结果待确认，本次未找到签到按钮；为避免重复领取未点击",
                          evidence=shot)
        return result("blocked", "主界面未找到「立即签到」按钮，也未显示已签到；请人工确认",
                      evidence=shot)

    if pending:
        return result("blocked", "检测到待确认点击记录（{}），本次只读不点击".format(pending.get("at", "")))
    if not click_enabled:
        return result("pending", "主界面检测到「立即签到」按钮（status 模式未点击）")

    save_pending("before_click_main_card")
    clicked = click_point(button[0]["center"])
    if not clicked.get("ok"):
        clear_pending()
        return result("failed", "点击签到失败：{}".format(safe(clicked.get("error", "未知错误"))))

    for delay in (0, 2, 4, 6):
        if delay:
            time.sleep(delay)
        after = recognize(MAIN_SIGNIN_REGION)
        still = (find_text("立即签到", region=MAIN_SIGNIN_REGION)
                 or find_text("去签到", region=MAIN_SIGNIN_REGION))
        if not still or any(t in after for t in SUCCESS_TEXTS) or "已签到" in after:
            clear_pending()
            return result("signed", "签到成功（主界面签到按钮已消失或显示已签到）")

    shot = screenshot("main_card_unconfirmed")
    return result("blocked", "已点击签到按钮，但 12 秒内未确认到账；已留待确认记录，后续只读不重复点击",
                  evidence=shot, detail_status="clicked_unconfirmed")


def do_run(click_enabled=True):
    # 优先 headless 网页通道：不占用桌面、不依赖解锁；失败才回退到屏幕自动化
    if os.environ.get("DOUBAO_WEB_FIRST", "1") not in ("0", "false", "False"):
        try:
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            import doubao_checkin_web as web
            web_payload = web.checkin(headless=True, allow_claim=click_enabled, do_save=False)
            if web_payload.get("status") in ("signed", "already_signed"):
                return web_payload
        except Exception:  # noqa: BLE001
            pass

    if desktop_locked():
        return result("locked", "桌面处于锁屏状态，本次跳过；等待解锁后的补签任务")
    dialog = security_dialog()
    if dialog:
        return result("blocked", "检测到系统安全弹窗，需手动处理：{}".format(dialog))

    launched, note = ensure_client()
    if not launched:
        return result("blocked", note)

    window = find_client_window()
    if not window:
        return result("blocked", "未找到豆包工作客户端窗口；请确认客户端已启动且处于登录状态")

    pending = load_pending()
    target_id, error = begin_task(window)
    if error:
        return result("failed", "绑定窗口失败：{}".format(error))

    try:
        ok, message = open_credit_panel()
        if not ok:
            shot = screenshot("panel_error")
            return result("blocked", message, evidence=shot)
        if message == "MAIN_CARD":
            return signin_from_main_card(pending, click_enabled)

        before = read_points()
        panel_text = recognize(PANEL_REGION)
        row = locate_signin_row()
        if not row:
            shot = screenshot("row_missing")
            return result("failed", "额度面板中未找到「每日签到」卡片，界面可能改版",
                          points_before=before, evidence=shot)

        button = find_button(row_button_region(row)) or find_button()
        mark = signed_mark(row)
        already_hit = any(text in panel_text for text in ALREADY_TEXTS)

        if already_hit or (mark and not button):
            clear_pending()
            return result("already_signed", "今日已签到（已签到文案或勾选标记），未重复点击",
                          points_before=before, points_after=before)

        if not button:
            # 再多滚几屏找按钮；仍无按钮且有 pending 时绝不点击
            for _ in range(3):
                scroll((1600, 500), 220, "down")
                time.sleep(0.3)
                button = find_button()
                if button:
                    break
            if not button:
                shot = screenshot("button_missing")
                if pending:
                    return result("blocked", "上次点击结果待确认，本次未找到按钮且未确认已签到；"
                                  "为避免重复领取，本次未点击", points_before=before, evidence=shot)
                return result("blocked", "未找到「立即签到」按钮，也未检测到已签到标记；请人工确认页面状态",
                              points_before=before, evidence=shot)

        if pending:
            return result("blocked", "检测到待确认点击记录（{}），为避免重复领取本次只读不点击".format(
                pending.get("at", "")), points_before=before)

        if not click_enabled:
            return result("pending", "检测到可点击的「立即签到」按钮（status 模式未点击）",
                          points_before=before)

        save_pending("before_click")
        clicked = click_point(button[0]["center"])
        if not clicked.get("ok"):
            clear_pending()
            return result("failed", "点击签到失败：{}".format(safe(clicked.get("error", "未知错误"))),
                          points_before=before)

        # 借鉴两个参考仓库：点击后按 0/2/4/6 秒回读，不盲目重试
        for delay in (0, 2, 4, 6):
            if delay:
                time.sleep(delay)
            after_text = recognize(PANEL_REGION)
            still_button = find_button()
            mark_after = signed_mark(row)
            if not still_button or mark_after or any(t in after_text for t in SUCCESS_TEXTS):
                clear_pending()
                scroll_top()
                after = read_points()
                msg = "签到成功（按钮消失/出现已签到标记）"
                if note:
                    msg += "；" + note
                return result("signed", msg, points_before=before, points_after=after)

        shot = screenshot("unconfirmed")
        return result("blocked", "已点击签到按钮，但 12 秒内未确认到账；已留待确认记录，"
                      "后续运行只读查询、不会重复点击", points_before=before, evidence=shot,
                      detail_status="clicked_unconfirmed")
    finally:
        call("task", "end")


def main():
    parser = argparse.ArgumentParser(description="豆包工作每日签到")
    parser.add_argument("action", choices=["run", "status", "doctor"])
    args = parser.parse_args()

    if args.action == "doctor":
        payload = result("ok" if os.path.exists(CLI) else "failed",
                         "CLI {} {}".format(CLI, "可用" if os.path.exists(CLI) else "不存在"))
        payload["template_ok"] = os.path.exists(TEMPLATE)
        payload["client_exe_ok"] = os.path.exists(CLIENT_EXE)
        payload["autostart"] = AUTOSTART
        payload["window"] = bool(find_client_window())
        payload["security_dialog"] = security_dialog()
    elif args.action == "status":
        payload = do_run(click_enabled=False)
    else:
        payload = do_run(click_enabled=True)
        # 锁屏跳过属于正常兜底，不覆盖当天已有的签到结果
        if payload.get("status") != "locked":
            save(payload)

    print(json.dumps(payload, ensure_ascii=False))
    return 0 if payload.get("status") in ("signed", "already_signed", "ok", "pending", "locked") else 1


if __name__ == "__main__":
    sys.exit(main())
