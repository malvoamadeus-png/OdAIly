from __future__ import annotations

import os


def module_active(module: str) -> bool:
    if module not in {"project_promotion", "investment_leads"}:
        return True
    value = os.getenv(f"X_AGENT_{module.upper()}_ACTIVE", "true").strip().lower()
    return value in {"1", "true", "yes", "on"}
