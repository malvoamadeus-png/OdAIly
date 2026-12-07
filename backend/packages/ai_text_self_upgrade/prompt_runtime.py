from __future__ import annotations

from functools import lru_cache
from packages.common.paths import get_paths
from packages.common.storage import load_storage_settings
from packages.system_observability.runtime import system_observability_directory


@lru_cache(maxsize=1)
def _repository():
    settings = load_storage_settings()
    if settings.backend == "postgres":
        from .postgres_repository import PostgresAITextSelfUpgradeRepository

        return PostgresAITextSelfUpgradeRepository(recover_inflight=False)
    from .repository import AITextSelfUpgradeRepository

    paths = get_paths()
    directory = system_observability_directory(paths.runtime_dir or paths.data_dir / "runtime")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    return AITextSelfUpgradeRepository(directory / "ai_text_self_upgrade.sqlite", recover_inflight=False)


def resolve_prompt(target_key: str, default_content: str) -> tuple[str, str]:
    """Read the currently active Faust-managed prompt for the next review task."""
    return _repository().get_or_seed_prompt_override(target_key, default_content)


def fact_prompt_snapshot() -> tuple[dict[str, str], str, dict[str, str]]:
    """Load all fact-auditor stages together so one task uses one prompt revision set."""
    from packages.fact_auditor.prompts import POLICY_VERSION, comparison_prompt, screening_prompt, search_prompt

    defaults = {
        "fact_auditor.screening": screening_prompt("", "", _resolve_active=False).partition("\n待审快讯：")[0],
        "fact_auditor.comparison": comparison_prompt("", "", "", _resolve_active=False).partition("\n材料：")[0],
        "fact_auditor.search": search_prompt("", "", [], "", _resolve_active=False).partition("\n材料：")[0],
    }
    content: dict[str, str] = {}
    active_versions: dict[str, str] = {}
    versions: list[str] = []
    for target_key, default in defaults.items():
        active, version = resolve_prompt(target_key, default)
        content[target_key] = active
        active_versions[target_key.rsplit(".", 1)[-1]] = version
        versions.append(version)
    if all(version.endswith(":v1") for version in versions):
        policy_version = POLICY_VERSION
    else:
        import hashlib

        digest = hashlib.sha256("|".join(versions).encode("utf-8")).hexdigest()[:12]
        policy_version = f"{POLICY_VERSION}+faust-{digest}"
    return content, policy_version, active_versions


__all__ = ["fact_prompt_snapshot", "resolve_prompt"]
