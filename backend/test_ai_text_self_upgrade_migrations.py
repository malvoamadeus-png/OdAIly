from packages.ai_text_self_upgrade.postgres_repository import PROMPT_UPGRADES_SQL, SCHEMA_SQL


def test_postgres_prompt_proposal_columns_stay_in_versioned_migration() -> None:
    proposal_columns = ("analysis_completed_at", "prompt_proposal_run_key")

    for column in proposal_columns:
        assert column not in SCHEMA_SQL
        assert f"ADD COLUMN IF NOT EXISTS {column}" in PROMPT_UPGRADES_SQL
