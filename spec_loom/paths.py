"""Packaged resource locations."""

from __future__ import annotations

from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parent
RESOURCES_DIR = PACKAGE_ROOT / "resources"
MIGRATIONS_DIR = RESOURCES_DIR / "migrations"
