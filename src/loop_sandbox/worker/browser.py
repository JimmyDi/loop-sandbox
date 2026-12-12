"""Per-worker Chromium state, serialized actions, and cleanup."""

import asyncio
import base64
import json
import os
import shutil
import uuid
from pathlib import Path

from fastapi import HTTPException
from playwright.async_api import async_playwright

from loop_sandbox.contracts.models import BrowserAction

browser_lock = asyncio.Lock()

_CHROMIUM_ARGS = [
    "--disable-dev-shm-usage",
    "--disable-blink-features=AutomationControlled",
    "--deny-permission-prompts",
    "--disable-session-crashed-bubble",
    "--hide-crash-restore-bubble",
    "--noerrdialogs",
    "--test-type",
    "--disable-features=Translate",
    "--no-first-run",
    "--no-default-browser-check",
]


def _configure_profile_preferences(profile_dir: Path) -> None:
    """Clear crash-restore flags and suppress native prompts in the persistent profile."""
    prefs_dir = profile_dir / "Default"
    prefs_dir.mkdir(parents=True, exist_ok=True)
    prefs_path = prefs_dir / "Preferences"
    data = {}
    if prefs_path.exists():
        try:
            loaded = json.loads(prefs_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except (OSError, ValueError):
            return
    profile = data.setdefault("profile", {})
    if not isinstance(profile, dict):
        return
    defaults = profile.setdefault("default_content_setting_values", {})
    if not isinstance(defaults, dict):
        return
    changed = False
    if profile.get("exit_type") != "Normal":
        profile["exit_type"] = "Normal"
        changed = True
    if profile.get("exited_cleanly") is not True:
        profile["exited_cleanly"] = True
        changed = True
    if profile.get("password_manager_enabled") is not False:
        profile["password_manager_enabled"] = False
        changed = True
    if data.get("credentials_enable_service") is not False:
        data["credentials_enable_service"] = False
        changed = True
    translate = data.setdefault("translate", {})
    if isinstance(translate, dict) and translate.get("enabled") is not False:
        translate["enabled"] = False
        changed = True
    for key in ("geolocation", "notifications", "media_stream_mic", "media_stream_camera"):
        if defaults.get(key) != 2:
            defaults[key] = 2
            changed = True
    if changed or not prefs_path.exists():
        try:
            prefs_path.write_text(json.dumps(data), encoding="utf-8")
        except OSError:
            pass


async def _xdotool(*args: str) -> bool:
    if os.getenv("ECHO_DESKTOP") != "1" or not shutil.which("xdotool"):
        return False
    proc = await asyncio.create_subprocess_exec(
        "xdotool",
        *args,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        await asyncio.wait_for(proc.wait(), 5)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    return proc.returncode == 0


async def _desktop_screen_point(page, x: float, y: float) -> tuple[int, int] | None:
    if os.getenv("ECHO_DESKTOP") != "1" or not shutil.which("xdotool"):
        return None
    try:
        metrics = await page.evaluate(
            """() => {
                const frameX = Math.max(0, (window.outerWidth - window.innerWidth) / 2);
                const frameY = Math.max(0, window.outerHeight - window.innerHeight);
                return {
                    originX: window.screenX + frameX,
                    originY: window.screenY + frameY,
                    screenWidth: window.screen.width,
                    screenHeight: window.screen.height,
                };
            }"""
        )
    except Exception:
        return None
    if not isinstance(metrics, dict):
        return None
    sw = int(metrics.get("screenWidth", 1280))
    sh = int(metrics.get("screenHeight", 800))
    sx = max(0, min(sw - 1, round(float(metrics.get("originX", 0)) + x)))
    sy = max(0, min(sh - 1, round(float(metrics.get("originY", 0)) + y)))
    # Calibrate once against actual browser pointer coordinates to eliminate WM frame/titlebar drift.
    try:
        await page.evaluate(
            """() => {
                window.__echoLastMove = null;
                window.__echoMoveHandler = (e) => {
                    window.__echoLastMove = { x: e.clientX, y: e.clientY };
                };
                window.addEventListener("mousemove", window.__echoMoveHandler, { capture: true });
            }"""
        )
        await _xdotool("mousemove", "--sync", str(max(0, sx - 1)), str(max(0, sy - 1)))
        await _xdotool("mousemove", "--sync", str(sx), str(sy))
        await asyncio.sleep(0.03)
        observed = await page.evaluate(
            """() => {
                if (window.__echoMoveHandler) {
                    window.removeEventListener("mousemove", window.__echoMoveHandler, { capture: true });
                    delete window.__echoMoveHandler;
                }
                const pt = window.__echoLastMove;
                delete window.__echoLastMove;
                return pt;
            }"""
        )
        if isinstance(observed, dict) and "x" in observed and "y" in observed:
            dx = round(x - float(observed["x"]))
            dy = round(y - float(observed["y"]))
            cx = sx + dx
            cy = sy + dy
            if 0 <= cx < sw and 0 <= cy < sh:
                return cx, cy
            return None
    except Exception:
        pass
    if 0 <= sx < sw and 0 <= sy < sh:
        return sx, sy
    return None


def _tabs(state) -> dict:
    tabs = getattr(state, "tabs", None)
    if tabs is None:
        tabs = {}
        state.tabs = tabs
    return tabs


def _prune_tabs(state):
    tabs = _tabs(state)
    for tab_id in [key for key, page in tabs.items() if page.is_closed()]:
        tabs.pop(tab_id, None)
    active = getattr(state, "active_tab", None)
    if active not in tabs:
        state.active_tab = next(reversed(tabs), None) if tabs else None
        state.page = tabs[state.active_tab] if state.active_tab else None


def _register_page(state, page) -> str:
    tabs = _tabs(state)
    for existing_id, existing_page in tabs.items():
        if existing_page is page:
            state.active_tab = existing_id
            state.page = page
            return existing_id
    tab_id = str(uuid.uuid4())
    tabs[tab_id] = page
    state.active_tab = tab_id
    state.page = page
    return tab_id


def _is_alive(state) -> bool:
    if os.getenv("ECHO_WORKER") == "1":
        context = getattr(state, "context", None)
        if context is None:
            return False
        try:
            browser = context.browser
            if browser is not None and not browser.is_connected():
                return False
            # Probe context pages to ensure the persistent context is still open.
            _ = context.pages
            return True
        except Exception:
            return False
    browser = getattr(state, "browser", None)
    return bool(browser and browser.is_connected())


def _cleanup_stale_locks(profile_dir: Path) -> None:
    for name in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
        target = profile_dir / name
        try:
            if target.exists() or target.is_symlink():
                target.unlink()
        except OSError:
            pass


async def close_browser(state):
    _tabs(state).clear()
    state.active_tab = None
    state.page = None
    context = getattr(state, "context", None)
    browser = getattr(state, "browser", None)
    pw = getattr(state, "pw", None)
    state.context = None
    state.browser = None
    state.pw = None
    if context:
        try:
            await context.close()
        except Exception:
            pass
    if browser:
        try:
            await browser.close()
        except Exception:
            pass
    if pw:
        try:
            await pw.stop()
        except Exception:
            pass


async def _ensure_browser(state):
    if _is_alive(state):
        _prune_tabs(state)
        return
    await close_browser(state)
    state.pw = await async_playwright().start()
    if os.getenv("ECHO_WORKER") == "1":
        profile_dir = Path(os.environ.get("HOME", "/home/worker")) / ".echo" / "browser"
        profile_dir.mkdir(parents=True, exist_ok=True)
        _cleanup_stale_locks(profile_dir)
        _configure_profile_preferences(profile_dir)
        tz = os.getenv("TZ") or None
        is_desktop = os.getenv("ECHO_DESKTOP") == "1"
        args = list(_CHROMIUM_ARGS)
        if is_desktop:
            args.append("--start-maximized")
        context_kwargs = {
            "headless": not is_desktop,
            "executable_path": os.getenv("CHROMIUM_EXECUTABLE"),
            "args": args,
            "ignore_default_args": ["--enable-automation"],
            "viewport": None if is_desktop else {"width": 1280, "height": 800},
        }
        if tz:
            context_kwargs["timezone_id"] = tz
        state.context = await state.pw.chromium.launch_persistent_context(
            str(profile_dir),
            **context_kwargs,
        )
        if hasattr(state.context, "clear_permissions"):
            await state.context.clear_permissions()
        state.browser = state.context.browser
        for existing in state.context.pages:
            if not existing.is_closed():
                existing.set_default_timeout(10000)
                _register_page(state, existing)
        if not _tabs(state):
            page = await state.context.new_page()
            page.set_default_timeout(10000)
            _register_page(state, page)
    else:
        state.browser = await state.pw.chromium.launch(
            headless=True, executable_path=os.getenv("CHROMIUM_EXECUTABLE")
        )
        tz = os.getenv("TZ") or None
        if tz:
            state.context = await state.browser.new_context(timezone_id=tz)
            page = await state.context.new_page()
        else:
            page = await state.browser.new_page()
        page.set_default_timeout(10000)
        _register_page(state, page)


async def _new_tab(state):
    context = getattr(state, "context", None)
    if context is not None:
        page = await context.new_page()
    else:
        page = await state.browser.new_page()
    page.set_default_timeout(10000)
    _register_page(state, page)
    return page


def _active_page(state):
    _prune_tabs(state)
    page = getattr(state, "page", None)
    if page is None or page.is_closed():
        raise HTTPException(409, "No active browser tab")
    return page


async def run_browser(state, body: BrowserAction):
    async with browser_lock:
        await _ensure_browser(state)
        timeout = body.timeout_ms or 10000

        if body.action == "list_tabs":
            _prune_tabs(state)
            return {
                "active": getattr(state, "active_tab", None),
                "tabs": [
                    {"id": tab_id, "url": page.url}
                    for tab_id, page in _tabs(state).items()
                    if not page.is_closed()
                ],
            }

        if body.action == "select_tab":
            _prune_tabs(state)
            tabs = _tabs(state)
            if not body.tab_id or body.tab_id not in tabs:
                raise HTTPException(404, "Browser tab not found")
            state.active_tab = body.tab_id
            state.page = tabs[body.tab_id]
            await state.page.bring_to_front()
            return {"selected": body.tab_id, "url": state.page.url}

        if body.action == "close_tab":
            _prune_tabs(state)
            tabs = _tabs(state)
            target_id = body.tab_id or getattr(state, "active_tab", None)
            if not target_id or target_id not in tabs:
                raise HTTPException(404, "Browser tab not found")
            page = tabs.pop(target_id)
            await page.close()
            _prune_tabs(state)
            return {"closed": target_id}

        if body.action == "open":
            if not body.url or not body.url.startswith(("http://", "https://")):
                raise HTTPException(400, "HTTP(S) URL required")
            _prune_tabs(state)
            if body.new_tab or not _tabs(state):
                page = await _new_tab(state)
            else:
                page = _active_page(state)
            await page.goto(body.url, wait_until="domcontentloaded", timeout=max(timeout, 20000))
            return {
                "tab_id": state.active_tab,
                "url": page.url,
                "title": await page.title(),
                "text": (await page.locator("body").inner_text())[:12000],
            }

        page = _active_page(state)

        if body.action == "inspect":
            return {"tab_id": state.active_tab, "url": page.url, "title": await page.title()}

        if body.action == "reload":
            await page.reload(wait_until="domcontentloaded", timeout=max(timeout, 15000))
            return {"performed": "reload", "url": page.url}

        if body.action == "evaluate":
            if not body.script:
                raise HTTPException(400, "script required")
            value = await asyncio.wait_for(page.evaluate(body.script), timeout=timeout / 1000)
            return {"value": value, "url": page.url}

        if body.action == "mouse_click":
            if body.x is None or body.y is None:
                raise HTTPException(400, "x and y required")
            await page.bring_to_front()
            screen_point = await _desktop_screen_point(page, body.x, body.y)
            if screen_point and await _xdotool(
                "mousemove",
                "--sync",
                str(screen_point[0]),
                str(screen_point[1]),
                "mousedown",
                "1",
                "sleep",
                "0.05",
                "mouseup",
                "1",
            ):
                return {"performed": "clickAt"}
            await page.mouse.move(body.x, body.y, steps=8)
            await page.mouse.down()
            await asyncio.sleep(0.05)
            await page.mouse.up()
            return {"performed": "clickAt"}

        if body.action == "mouse_move":
            if body.x is None or body.y is None:
                raise HTTPException(400, "x and y required")
            await page.bring_to_front()
            screen_point = await _desktop_screen_point(page, body.x, body.y)
            if screen_point and await _xdotool(
                "mousemove",
                "--sync",
                str(screen_point[0]),
                str(screen_point[1]),
            ):
                return {"performed": "hover"}
            await page.mouse.move(body.x, body.y, steps=8)
            return {"performed": "hover"}

        if body.action == "set_content":
            await page.set_content(body.text or "", wait_until="domcontentloaded")
        elif body.action == "click":
            if not body.selector:
                raise HTTPException(400, "selector required")
            await page.locator(body.selector).click(timeout=timeout)
        elif body.action == "fill":
            if not body.selector:
                raise HTTPException(400, "selector required")
            await page.locator(body.selector).fill(body.text or "", timeout=timeout)
        elif body.action == "screenshot":
            kwargs = {"full_page": False, "type": body.image_format, "timeout": timeout}
            if body.image_format == "jpeg":
                kwargs["quality"] = body.quality or 75
            data = await page.screenshot(**kwargs)
            mime = "image/jpeg" if body.image_format == "jpeg" else "image/png"
            return {"mime_type": mime, "base64": base64.b64encode(data).decode()}
        elif body.action != "snapshot":
            raise HTTPException(400, "Unknown browser action")

        return {
            "url": page.url,
            "title": await page.title(),
            "text": (await page.locator("body").inner_text())[:12000],
        }
