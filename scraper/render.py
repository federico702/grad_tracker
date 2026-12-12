"""Headless Chromium for career sites that only show jobs after JavaScript runs.

Started lazily, used from the main thread only (Playwright's sync API is not thread-safe)."""
from __future__ import annotations

from .util import UA, RobotsDisallowed, robots_ok


class Renderer:
    def __init__(self):
        self._pw = None
        self._browser = None

    def _ensure(self):
        if self._browser is None:
            from playwright.sync_api import sync_playwright
            self._pw = sync_playwright().start()
            self._browser = self._pw.chromium.launch(args=[])

    def new_page(self):
        """(page, close) for adapters that need to click through a site themselves."""
        self._ensure()
        ctx = self._browser.new_context(user_agent=UA, locale="en-GB", viewport={"width": 1366, "height": 900})
        return ctx.new_page(), ctx.close

    def html(self, url: str, src: dict | None = None) -> str:
        src = src or {}
        if not robots_ok(url):
            raise RobotsDisallowed(f"robots.txt disallows {url}")
        self._ensure()
        ctx = self._browser.new_context(user_agent=UA, locale="en-GB", viewport={"width": 1366, "height": 900})
        page = ctx.new_page()
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            try:
                page.wait_for_load_state("networkidle", timeout=15000)
            except Exception:
                pass
            if src.get("wait_for"):
                try:
                    page.wait_for_selector(src["wait_for"], timeout=15000)
                except Exception:
                    pass
            for _ in range(int(src.get("scrolls", 3))):
                page.mouse.wheel(0, 20000)
                page.wait_for_timeout(700)
            if src.get("click_more"):  # "Load more" buttons
                for _ in range(int(src.get("max_clicks", 15))):
                    btn = page.locator(src["click_more"]).first
                    if not btn.count() or not btn.is_visible():
                        break
                    btn.click()
                    page.wait_for_timeout(1200)
            return page.content()
        finally:
            ctx.close()

    def close(self):
        if self._browser:
            self._browser.close()
        if self._pw:
            self._pw.stop()
