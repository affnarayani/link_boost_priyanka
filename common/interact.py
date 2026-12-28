"""Interaction layer: DOM-first locator resolution and interaction.

Every action goes through this module. Locators are resolved strictly through
the declared DOM expressions in ``locators/<platform>_locators.txt``. There is
no vision fallback: if a DOM locator cannot be resolved or acted upon, the
action fails and the caller handles the error.
"""

from __future__ import annotations

import time
from typing import Optional, Sequence

from playwright.sync_api import Locator, Page

from common import config
from common.locator_registry import LINKEDIN, LocatorFileError, LocatorRegistry


class LocatorResolutionError(RuntimeError):
    """Raised when the DOM locator cannot act."""


def _log(message: str) -> None:
    print(message, flush=True)


class PageActions:
    """Platform-bound locator resolution and interaction helpers."""

    def __init__(
        self,
        registry: LocatorRegistry,
        default_timeout_ms: Optional[int] = None,
    ) -> None:
        self.registry = registry
        self.default_timeout_ms = default_timeout_ms or config.DEFAULT_DOM_TIMEOUT_MS

    # ------------------------------------------------------------- internals
    def _timeout(self, timeout_ms: Optional[int]) -> int:
        return int(timeout_ms if timeout_ms is not None else self.default_timeout_ms)

    def _fail(self, key: str, description: str, reason: str) -> LocatorResolutionError:
        return LocatorResolutionError(
            f"Could not resolve or act on {key!r} ({description!r}) via DOM: {reason}"
        )

    # ------------------------------------------------------------ resolution
    def describe(self, key: str, **params: str) -> str:
        return self.registry.describe(key, params or None)

    def locator(self, page: Page, key: str, **params: str) -> Optional[Locator]:
        """Evaluate the primary DOM locator expression declared for ``key``."""
        try:
            return self.registry.locator(page, key, **params)
        except LocatorFileError:
            return None

    def _wait_first(self, locator: Locator, state: str, budget_ms: int) -> Optional[Locator]:
        """Return a candidate from ``locator`` that reaches ``state`` within ``budget_ms``."""
        try:
            total = locator.count()
        except Exception:
            total = 0
        if total <= 0:
            try:
                locator.first.wait_for(state=state, timeout=budget_ms)
                return locator
            except Exception:
                return None

        candidates: Sequence[Locator] = [locator.nth(index) for index in range(total)]
        deadline = time.monotonic() + budget_ms / 1000.0

        for position, candidate in enumerate(candidates):
            remaining_ms = int((deadline - time.monotonic()) * 1000)
            if remaining_ms <= 0:
                break
            untried = len(candidates) - position
            slice_ms = max(1, remaining_ms // untried)
            try:
                candidate.wait_for(state=state, timeout=slice_ms)
                return candidate
            except Exception:
                continue
        return None

    def resolve(
        self,
        page: Page,
        key: str,
        *,
        timeout_ms: Optional[int] = None,
        state: str = "visible",
        **params: str,
    ) -> Optional[Locator]:
        """Return the DOM locator once it reaches ``state``, or ``None``."""
        try:
            locators = self.registry.locators(page, key, **params)
        except LocatorFileError:
            return None
        if not locators:
            return None

        budget_ms = self._timeout(timeout_ms)
        slice_ms = max(1, budget_ms // len(locators))
        for locator in locators:
            resolved = self._wait_first(locator, state, slice_ms)
            if resolved is not None:
                return resolved
        return None

    def count(self, page: Page, key: str, **params: str) -> int:
        """Number of elements matched by the expression for ``key``."""
        locator = self.locator(page, key, **params)
        if locator is None:
            return 0
        try:
            return locator.count()
        except Exception:
            return 0

    def is_visible(self, page: Page, key: str, **params: str) -> bool:
        locator = self.resolve(page, key, **params)
        if locator is not None:
            try:
                if locator.first.is_visible():
                    return True
            except Exception:
                pass
        return False

    # --------------------------------------------------------------- actions
    def wait_visible(
        self,
        page: Page,
        key: str,
        *,
        timeout_ms: Optional[int] = None,
        required: bool = False,
        **params: str,
    ) -> bool:
        locator = self.resolve(page, key, timeout_ms=timeout_ms, **params)
        if locator is not None:
            return True
        if required:
            description = self.describe(key, **params)
            raise self._fail(key, description, "element never appeared")
        return False

    def click(
        self,
        page: Page,
        key: str,
        *,
        timeout_ms: Optional[int] = None,
        required: bool = True,
        scroll: bool = True,
        **params: str,
    ) -> bool:
        description = self.describe(key, **params)
        locator = self.resolve(page, key, timeout_ms=timeout_ms, **params)

        if locator is not None:
            try:
                target = locator.first
                if scroll:
                    target.scroll_into_view_if_needed(timeout=config.ACTION_TIMEOUT_MS)
                target.click(timeout=config.ACTION_TIMEOUT_MS)
                return True
            except Exception as exc:
                _log(f"[FALLBACK] DOM click failed for {key!r}: {exc}")

        if required:
            raise self._fail(key, description, "DOM could not locate a click target")
        return False

    def fill(
        self,
        page: Page,
        key: str,
        text: str,
        *,
        timeout_ms: Optional[int] = None,
        required: bool = True,
        **params: str,
    ) -> bool:
        description = self.describe(key, **params)
        locator = self.resolve(page, key, timeout_ms=timeout_ms, **params)

        if locator is not None:
            try:
                locator.first.fill(text, timeout=config.ACTION_TIMEOUT_MS)
                return True
            except Exception as exc:
                _log(f"[FALLBACK] DOM fill failed for {key!r}: {exc}")

        if required:
            raise self._fail(key, description, "DOM could not locate a fill target")
        return False

    def read_text(
        self,
        page: Page,
        key: str,
        *,
        timeout_ms: Optional[int] = None,
        required: bool = True,
        **params: str,
    ) -> Optional[str]:
        description = self.describe(key, **params)
        locator = self.resolve(page, key, timeout_ms=timeout_ms, **params)

        if locator is not None:
            try:
                text = locator.first.inner_text(timeout=config.ACTION_TIMEOUT_MS)
                if text and text.strip():
                    return text.strip()
            except Exception as exc:
                _log(f"[FALLBACK] DOM text read failed for {key!r}: {exc}")

        if required:
            raise self._fail(key, description, "no readable text found")
        return None


# --------------------------------------------------------------------------
# Platform-bound helpers
# --------------------------------------------------------------------------
LINKEDIN_UI = PageActions(LINKEDIN, default_timeout_ms=config.DEFAULT_DOM_TIMEOUT_MS)
