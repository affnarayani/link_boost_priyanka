"""LinkedIn session bootstrap.

Establishes an authenticated Playwright context, preferring a stored ``li_at``
cookie and falling back to email/password credentials. Every locator is
resolved through the shared registry.
"""

from __future__ import annotations

import sys
import time

from playwright.sync_api import Page, sync_playwright
from playwright_stealth import Stealth

from common import config
from common.cookies import (
    _read_session_cookie_from_disk,
    _write_session_cookie_to_disk,
)
from common.interact import LINKEDIN_UI, LocatorResolutionError


def _handle_challenge_if_present(page: Page) -> None:
    """Block until a LinkedIn checkpoint challenge is solved by a human."""
    if config.CHALLENGE_PREFIX in page.url or config.CHALLENGE_V2_PREFIX in page.url:
        print("[CAPTCHA] Human verification required. Please solve it in the browser.", flush=True)
        page.wait_for_url(
            lambda url: config.CHALLENGE_PREFIX not in url and config.CHALLENGE_V2_PREFIX not in url,
            timeout=0,
        )
        print("[CAPTCHA] Challenge completed.", flush=True)


def _verify_login(page: Page, timeout_ms: int) -> bool:
    """Return True when the account menu becomes visible, i.e. the session is valid."""
    try:
        LINKEDIN_UI.wait_visible(
            page,
            "me_account_button",
            timeout_ms=timeout_ms,
            required=True,
        )
        return True
    except LocatorResolutionError as exc:
        print(f"[LOGIN] Could not verify the session: {exc}", flush=True)
        return False


def _launch_browser(playwright_instance, headless: bool):
    """Launch a fresh browser context and return (browser, context, page)."""
    browser = playwright_instance.chromium.launch(
        headless=headless,
        args=config.BROWSER_LAUNCH_ARGS,
    )
    context = browser.new_context(no_viewport=config.NO_VIEWPORT, user_agent=config.USER_AGENT)
    page = context.new_page()
    return browser, context, page


def _teardown(playwright_instance, browser):
    """Close browser and stop playwright."""
    if browser:
        try:
            browser.close()
        except Exception:
            pass
    if playwright_instance:
        try:
            playwright_instance.stop()
        except Exception:
            pass


def _credential_login(page, context) -> bool:
    """Perform email/password login and verify. Return True on success."""
    email = config.env_str("EMAIL")
    password = config.env_str("PASSWORD")
    if not email or not password:
        print("[LOGIN] Missing EMAIL or PASSWORD in the environment/.env file", flush=True)
        return False

    page.goto(config.LINKEDIN_LOGIN_URL, timeout=config.ACTION_TIMEOUT_MS)
    LINKEDIN_UI.fill(page, "login_email_input", email)
    LINKEDIN_UI.fill(page, "login_password_input", password)
    LINKEDIN_UI.click(page, "login_sign_in_button")

    try:
        page.wait_for_load_state("domcontentloaded")
        _handle_challenge_if_present(page)
    except Exception:
        pass

    if _verify_login(page, config.LOGIN_DOM_TIMEOUT_MS):
        print("[LOGIN] Success via credentials.", flush=True)
        all_cookies = context.cookies()
        session = next(
            (item for item in all_cookies if item["name"] == config.SESSION_COOKIE_NAME),
            None,
        )
        if session:
            _write_session_cookie_to_disk(session)
        return True

    print("[LOGIN] Could not verify login via the account menu.", flush=True)
    return False


def login_and_get_context(is_headless: bool = config.HEADLESS):
    """Return ``(playwright, browser, context, page)`` for an authenticated session.

    Flow:

    1. Try cookie-based session reuse. If it verifies, return immediately.
    2. If cookie fails or is missing, close the browser, delete the encrypted
       cookie file, launch a FRESH browser, and log in with email/password.
    3. If credential login also fails to verify, raise ``RuntimeError`` so the
       caller never proceeds with an invalid session.
    """
    # ------------------------------------------------------------------ attempt 1: cookie
    playwright_instance = None
    browser = None
    try:
        stealth = Stealth()
        playwright_cm = stealth.use_sync(sync_playwright())
        playwright_instance = playwright_cm.__enter__()

        browser, context, page = _launch_browser(playwright_instance, is_headless)

        cookie, expired = _read_session_cookie_from_disk()
        if cookie and not expired:
            page.goto(config.LINKEDIN_BASE_URL, timeout=config.ACTION_TIMEOUT_MS)
            clean_cookie = {
                "name": config.SESSION_COOKIE_NAME,
                "value": cookie["value"],
                "domain": cookie.get("domain", config.LINKEDIN_COOKIE_DOMAIN),
                "path": cookie.get("path", "/"),
                "secure": True,
                "sameSite": "Lax",
            }
            if "expires" in cookie:
                clean_cookie["expires"] = float(cookie["expires"])

            context.add_cookies([clean_cookie])
            page.goto(config.LINKEDIN_HOME_URL, timeout=config.ACTION_TIMEOUT_MS)

            if _verify_login(page, config.LOGIN_DOM_TIMEOUT_MS):
                print("[COOKIE] Login successful.", flush=True)
                return playwright_instance, browser, context, page

            print("[COOKIE] Session invalid. Discarding cookie and starting fresh.", flush=True)

        # Cookie missing, expired, or invalid: tear down this browser entirely.
        _teardown(playwright_instance, browser)
        playwright_instance = None
        browser = None

        # Delete the bad encrypted cookie file so it is not reused.
        if config.ENCRYPTED_COOKIE_FILE.exists():
            try:
                config.ENCRYPTED_COOKIE_FILE.unlink()
                print("[COOKIE] Deleted invalid encrypted cookie file.", flush=True)
            except OSError as exc:
                print(f"[WARNING] Could not delete encrypted cookie file: {exc}", flush=True)

    except Exception:
        _teardown(playwright_instance, browser)
        raise

    # ------------------------------------------------------------------ attempt 2: fresh credential login
    try:
        stealth = Stealth()
        playwright_cm = stealth.use_sync(sync_playwright())
        playwright_instance = playwright_cm.__enter__()

        browser, context, page = _launch_browser(playwright_instance, is_headless)

        if _credential_login(page, context):
            return playwright_instance, browser, context, page

        # Credential login failed to verify.
        _teardown(playwright_instance, browser)
        raise RuntimeError("Credential login failed: could not verify LinkedIn session.")

    except Exception:
        _teardown(playwright_instance, browser)
        raise


def main() -> int:
    playwright_instance = None
    browser_instance = None
    try:
        playwright_instance, browser_instance, _context, _page = login_and_get_context()
        print("\n--- Browser Active ---", flush=True)

        is_active = [True]
        browser_instance.on("disconnected", lambda: is_active.clear())

        while is_active:
            time.sleep(1)

    except KeyboardInterrupt:
        print("\nExiting via Ctrl+C...", flush=True)
    except Exception as exc:
        print(f"CRITICAL ERROR: {exc}", flush=True)
        return 1
    finally:
        try:
            if browser_instance:
                browser_instance.close()
        except Exception:
            pass

        try:
            if playwright_instance:
                playwright_instance.stop()
        except Exception:
            pass

        print("Process finished cleanly.", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
