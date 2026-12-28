"""Shared building blocks for the LinkedIn automation suite.

Submodules:
    config            Paths, URLs, environment tunables
    locator_registry  KEY=selector locator files and the parser
    browser           Randomised waits, screenshot upload, JSON helpers
    cookies           PBKDF2/AES-GCM cookie encryption and session loading
    interact          DOM-first interaction (no vision fallback)
"""

from common import (
    browser,
    config,
    cookies,
    interact,
    locator_registry,
)

__all__ = [
    "browser",
    "config",
    "cookies",
    "interact",
    "locator_registry",
]
