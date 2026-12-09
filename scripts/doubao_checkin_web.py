#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""豆包工作每日签到：headless 网页/登录态通道（优先，不占用桌面）。

命令：
    python doubao_checkin_web.py login   # 一次性扫码建立本地持久化登录态（需人工，仅一次）
    python doubao_checkin_web.py query   # 只读查询，不点任何按钮
    python doubao_checkin_web.py run     # headless 签到（默认允许点击签到按钮）

设计参考：
  - liu841/doubao-daily-checkin1：SamanthaDoubao UA、已签文案幂等、异常截图。
  - L0NE-6/DoubaoWork-Daily：候选按钮文案、点击后回读、pending 台账、日志脱敏、
    710010702 风险提示（故只走浏览器点击，不主动调 landing/checkin）。

安全边界：
  - Cookie 只存在于本地 profile 目录，不打印、不写入日志/结果 JSON。
  - 只点签到类按钮，不点「去完成 / 立即领 / 立即领奖」等任务或奖励按钮。
  - 先只读判重；已签到一律跳过；点击后模糊结果只记待确认，不盲目重试。
"""

import json
import os
import re
import sys
from datetime import datetime

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG_DIR = os.environ.get("DOUBAO_LOG_DIR", os.path.join(SKILL_DIR, "logs"))
SHOT_DIR = os.path.join(LOG_DIR, "screenshots")
PROFILE = os.environ.get("DOUBAO_WEB_PROFILE", os.path.join(SKILL_DIR, ".signin_profile_v3"))
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
if not os.path.exists(EDGE):
    EDGE = r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"

LANDING_PAGE = "https://www.doubao.com/pc/agent-explore"
LOGIN_PAGE = "https://www.doubao.com/"
NORMAL_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36"
)
CLIENT_UA = os.environ.get(
    "DOUBAO_WEB_UA", NORMAL_UA + " SamanthaDoubao/2.34.12"
)

CLICK_TEXTS = ("立即签到", "去签到")
ALREADY_TEXTS = ("已签到", "今日已领", "明日再来", "今日已签到")
SUCCESS_TEXTS = ("签到成功", "领取成功", "今日已领", "明日再来")
CLIENT_ONLY_TEXTS = ("仅支持在豆包电脑版", "仅支持豆包电脑版", "下载电脑版", "版本过低")

_SESSION_COOKIES = ("sessionid", "sessionid_ss")
_SENSITIVE = re.compile(
    r"(?i)\b(sessionid(?:_ss)?|cookie|authorization|access_token|refresh_token|token|password)\s*[:=]\s*\S+"
)


def safe(text):
    value = str(text or "")
    value = _SENSITIVE.sub("[REDACTED]", value)
    return value[:300]


def result(status, message, **extra):
    payload = {
        "date": datetime.now().strftime("%Y-%m-%d"),
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "status": status,
        "channel": "web_headless",
        "message": safe(message),
    }
    payload.update(extra)
    return payload


def save(payload):
    os.makedirs(LOG_DIR, exist_ok=True)
    day = payload["date"]
    with open(os.path.join(LOG_DIR, "doubao_checkin_web_{}.json".format(day)), "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    with open(os.path.join(LOG_DIR, "doubao_checkin_web_history.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(payload, ensure_ascii=False) + "\n")


def cookie_shape(cookies):
    """只返回登录态是否存在，绝不输出 Cookie 值。"""
    names = {str(c.get("name", "")) for c in cookies}
    if "sessionid" in names and "sessionid_ss" in names:
        return "both"
    if "sessionid" in names or "sessionid_ss" in names:
        return "partial"
    return "missing"


def playwright_context(playwright, *, headless, ua):
    return playwright.chromium.launch_persistent_context(
        PROFILE,
        executable_path=EDGE if os.path.exists(EDGE) else None,
        headless=headless,
        user_agent=ua,
        viewport={"width": 1366, "height": 900},
        locale="zh-CN",
        args=["--disable-blink-features=AutomationControlled"],
    )


def _dpapi_unprotect(blob):
    """Windows DPAPI 解密，仅用于本机客户端登录态导入。"""
    import ctypes
    from ctypes import wintypes

    class DataBlob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]

    buf = ctypes.create_string_buffer(blob, len(blob))
    src = DataBlob(len(blob), ctypes.cast(buf, ctypes.POINTER(ctypes.c_byte)))
    dst = DataBlob(0, None)
    crypt32 = ctypes.windll.crypt32
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(DataBlob), ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DataBlob)
    ]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    if not crypt32.CryptUnprotectData(ctypes.byref(src), None, None, None, None, 0, ctypes.byref(dst)):
        raise RuntimeError("DPAPI 解密失败")
    try:
        return ctypes.string_at(dst.pbData, dst.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(dst.pbData)


def _client_cookie_key():
    import base64
    state_path = os.path.join(os.environ["LOCALAPPDATA"], "DoubaoWork", "User Data", "Local State")
    with open(state_path, "r", encoding="utf-8") as fh:
        state = json.load(fh)
    enc = base64.b64decode(state["os_crypt"]["encrypted_key"])
    if enc.startswith(b"DPAPI"):
        enc = enc[5:]
    return _dpapi_unprotect(enc)


def _decrypt_cookie(raw, key):
    if raw.startswith((b"v10", b"v20")):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        return AESGCM(key).decrypt(raw[3:15], raw[15:], None).decode("utf-8", "replace")
    return _dpapi_unprotect(raw).decode("utf-8", "replace")


def import_client_cookies():
    """一次性把客户端 doubao.com 登录态导入 headless profile；不输出 Cookie 值。"""
    import base64
    import shutil
    import sqlite3
    import tempfile

    try:
        key = _client_cookie_key()
        base = os.path.join(os.environ["LOCALAPPDATA"], "DoubaoWork", "User Data", "Default")
        sources = [os.path.join(base, "Network", "Cookies"), os.path.join(base, "Cookies")]
        source = next((p for p in sources if os.path.exists(p)), None)
        if not source:
            raise FileNotFoundError("未找到客户端 Cookie 数据库")
        tmp = os.path.join(tempfile.gettempdir(), "doubao_cookies_import.db")
        shutil.copy2(source, tmp)
        conn = sqlite3.connect(tmp)
        rows = conn.execute(
            "SELECT host_key,name,encrypted_value,path,expires_utc,is_secure,is_httponly "
            "FROM cookies WHERE host_key LIKE '%doubao.com%'"
        ).fetchall()
        conn.close()
        os.remove(tmp)

        cookies = []
        failed = 0
        for host, name, raw, path, expires, secure, httponly in rows:
            try:
                value = _decrypt_cookie(bytes(raw), key)
                unix_exp = expires / 1000000 - 11644473600 if expires else -1
                item = {
                    "name": name, "value": value,
                    "domain": host.lstrip(".") if host.startswith(".") else host,
                    "path": path or "/",
                    "secure": bool(secure), "httpOnly": bool(httponly),
                }
                if 0 < unix_exp < 4102444800:
                    item["expires"] = unix_exp
                cookies.append(item)
            except Exception:  # noqa: BLE001
                failed += 1
        if not cookies:
            raise RuntimeError("没有可导入的 doubao.com Cookie（可能已过期或加密格式不支持）")

        os.makedirs(PROFILE, exist_ok=True)
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            ctx = playwright_context(p, headless=True, ua=CLIENT_UA)
            accepted = 0
            for start in range(0, len(cookies), 20):
                batch = cookies[start:start + 20]
                try:
                    ctx.add_cookies(batch)
                    accepted += len(batch)
                except Exception:  # noqa: BLE001
                    for item in batch:
                        try:
                            ctx.add_cookies([item])
                            accepted += 1
                        except Exception:  # noqa: BLE001
                            failed += 1
            shape = cookie_shape(ctx.cookies())
            ctx.close()
        payload = result("ok", "已从本机客户端导入 {} 条 doubao.com Cookie（{} 条跳过或解密失败），本地 profile 登录态形态：{}".format(
            accepted, failed, shape))
        save(payload)
        print(json.dumps(payload, ensure_ascii=False))
        return 0 if shape != "missing" else 1
    except Exception as exc:  # noqa: BLE001
        payload = result("failed", "导入客户端登录态失败：{}".format(safe(exc)))
        save(payload)
        print(json.dumps(payload, ensure_ascii=False))
        return 1


def login():
    """一次性扫码登录：打开可见浏览器，检测到 doubao.com 会话 Cookie 即退出。"""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print(json.dumps(result("failed", "缺少 playwright，请先 pip install playwright"), ensure_ascii=False))
        return 1

    os.makedirs(PROFILE, exist_ok=True)
    with sync_playwright() as p:
        ctx = playwright_context(p, headless=False, ua=NORMAL_UA)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(LOGIN_PAGE, wait_until="domcontentloaded", timeout=60000)
        print("请在打开的浏览器中完成登录（扫码或手机号），程序会自动检测登录态。", flush=True)
        deadline = datetime.now().timestamp() + 300
        shape = "missing"
        while datetime.now().timestamp() < deadline:
            shape = cookie_shape(ctx.cookies())
            if shape != "missing":
                break
            page.wait_for_timeout(2000)
        ctx.close()
    payload = result("ok" if shape != "missing" else "blocked",
                     "登录态已建立（session cookie 形态：{}）".format(shape) if shape != "missing"
                     else "5 分钟内未检测到登录态，请重试")
    save(payload)
    print(json.dumps(payload, ensure_ascii=False))
    return 0 if shape != "missing" else 1


def checkin(headless=True, allow_claim=True, do_save=False):
    """headless 查询/签到；返回结构化结果字典。"""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return result("failed", "缺少 playwright，请先 pip install playwright（无需下载 Chromium，使用本机 Edge）")

    if not os.path.isdir(PROFILE):
        return result("need_login", "本地登录态不存在，请先运行 login 子命令（一次性）")

    shot = None
    try:
        with sync_playwright() as p:
            ctx = playwright_context(p, headless=headless, ua=CLIENT_UA)
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(LANDING_PAGE, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(6000)
            shape = cookie_shape(ctx.cookies())
            if shape == "missing":
                ctx.close()
                return result("need_login", "未检测到登录态，请先运行 login 子命令（一次性）")

            body = page.inner_text("body")
            if any(text in body for text in CLIENT_ONLY_TEXTS):
                ctx.close()
                return result("need_login_or_ua", "活动页提示仅支持电脑版或版本过低，未提交任何操作")

            already = any(text in body for text in ALREADY_TEXTS) or (
                "每日签到" in body and not any(text in body for text in CLICK_TEXTS)
            )
            if already:
                ctx.close()
                return result("already_signed", "页面显示今日已签到，未点击任何按钮")

            button = None
            used_text = None
            for text in CLICK_TEXTS:
                try:
                    loc = page.get_by_role("button", name=text, exact=False)
                    if loc.count() == 0:
                        loc = page.get_by_text(text, exact=False)
                    if loc.count() and loc.first.is_visible():
                        button = loc.first
                        used_text = text
                        break
                except Exception:  # noqa: BLE001
                    continue

            if button is None:
                os.makedirs(SHOT_DIR, exist_ok=True)
                shot = os.path.join(SHOT_DIR, "doubao_web_no_button_{}.png".format(
                    datetime.now().strftime("%Y%m%d-%H%M%S")))
                try:
                    page.screenshot(path=shot)
                except Exception:  # noqa: BLE001
                    shot = None
                ctx.close()
                return result("no_button", "页面未找到签到按钮（可能改版或登录失效），未点击", evidence=shot)

            if not allow_claim:
                ctx.close()
                return result("pending", "检测到「{}」按钮；只读模式未点击".format(used_text))

            button.click(timeout=10000)
            # 借鉴参考仓库：点击后回读，最多 12 秒，不重复点击
            for delay in (0, 2, 4, 6):
                if delay:
                    page.wait_for_timeout(delay * 1000)
                after = page.inner_text("body")
                if any(text in after for text in SUCCESS_TEXTS) or (
                    "每日签到" in after and not any(t in after for t in CLICK_TEXTS)
                ):
                    ctx.close()
                    return result("signed", "已点击「{}」，页面回读确认签到成功".format(used_text))

            os.makedirs(SHOT_DIR, exist_ok=True)
            shot = os.path.join(SHOT_DIR, "doubao_web_unconfirmed_{}.png".format(
                datetime.now().strftime("%Y%m%d-%H%M%S")))
            try:
                page.screenshot(path=shot)
            except Exception:  # noqa: BLE001
                shot = None
            ctx.close()
            return result("blocked", "已点击「{}」，但 12 秒内未确认到账；未重复点击，请只读复查".format(used_text),
                          evidence=shot, detail_status="clicked_unconfirmed")
    except Exception as exc:  # noqa: BLE001
        return result("failed", "网页签到异常：{}".format(safe(exc)))
    finally:
        pass


def main():
    action = sys.argv[1] if len(sys.argv) > 1 else "run"
    if action == "import-client-cookies":
        return import_client_cookies()
    if action == "login":
        return login()
    allow_claim = os.environ.get("DOUBAO_WEB_CLAIM", "1") not in ("0", "false", "False")
    payload = checkin(headless=True, allow_claim=(allow_claim and action != "query"), do_save=True)
    if action == "query":
        payload["message"] += "（只读查询）"
    save(payload)
    print(json.dumps(payload, ensure_ascii=False))
    return 0 if payload.get("status") in ("signed", "already_signed", "ok", "pending") else 1


if __name__ == "__main__":
    sys.exit(main())
