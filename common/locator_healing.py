"""Locator self-healing stub.

Gemini Vision fallback and changed_locators.json have been removed from the
project. This module is retained as a no-op placeholder so that any residual
imports do not break.
"""

from __future__ import annotations

from typing import Dict, List


def load_entries() -> List[Dict[str, str]]:
    return []


def write_entries(entries: List[Dict[str, str]]) -> None:
    pass


def upsert_broke(key: str, platform: str, broke_locator: str, suggested_locator: str) -> None:
    pass


def remove(key: str, platform: str) -> None:
    pass


def reconcile_startup() -> None:
    pass


def heal_live(page, registry, key, params, description, vision=None) -> None:
    return None
