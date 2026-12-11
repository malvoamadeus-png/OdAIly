from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from packages.common.paths import get_paths

from . import fast_evidence, fast_narrative


PATHS = get_paths()
DEFAULT_AUDIT_DIR = PATHS.exports_dir / "meme_scanner"


def _run(factory: Any) -> Any:
    return factory()


def _settings(audit_output: Path | None, timeout: int, chain: str) -> Any:
    output = audit_output or DEFAULT_AUDIT_DIR / "narrative-v2.json"
    return type("NarrativeArgs", (), {
        "chain": chain,
        "contract": "",
        "output_dir": str(output.parent),
        "output": str(output),
        "gpt_model": os.getenv("MEME_FAST_WRITER_MODEL") or "gpt-6-luna",
        "gpt_timeout": timeout,
        "writer_base_url": os.getenv("MEME_FAST_WRITER_BASE_URL") or os.getenv("ODAILY_LLM_BASE_URL") or "",
        "writer_api_key": os.getenv("MEME_FAST_WRITER_API_KEY") or os.getenv("ODAILY_LLM_API_KEY") or "",
        "writer_reasoning_effort": (os.getenv("MEME_FAST_WRITER_REASONING_EFFORT") or "none").strip(),
        "writer_fallback_model": (os.getenv("MEME_FAST_WRITER_FALLBACK_MODEL") or "").strip(),
        "writer_fallback_base_url": (
            os.getenv("MEME_FAST_WRITER_FALLBACK_BASE_URL") or os.getenv("ODAILY_LLM_BASE_URL") or ""
        ).strip(),
        "writer_fallback_api_key": (
            os.getenv("MEME_FAST_WRITER_FALLBACK_API_KEY")
            or os.getenv("LITELLM_MASTER_KEY")
            or os.getenv("ODAILY_LLM_API_KEY")
            or ""
        ).strip(),
        "writer_fallback_reasoning_effort": (
            os.getenv("MEME_FAST_WRITER_FALLBACK_REASONING_EFFORT") or ""
        ).strip(),
        "symbol": "",
    })()


def generate_reader_text(
    *,
    address: str,
    symbol: str,
    chain: str = "bsc",
    trigger_kind: str,
    database_path: Path,
    evidence: dict[str, Any] | None,
    timeout: int,
    audit_output: Path | None = None,
) -> dict[str, Any]:
    del database_path
    args = _settings(audit_output, timeout, chain)
    args.contract = address
    args.symbol = symbol
    args.trigger_kind = trigger_kind
    args.grok_routine = (evidence or {}).get("grok_routine", {})
    provider = fast_evidence.LocalFastEvidenceAdapter(
        timeout_seconds=int(os.getenv("MEME_LOCAL_EVIDENCE_TIMEOUT") or min(timeout, 45)),
        token_profile=(evidence or {}).get("gmgn_token_profile"),
    )
    try:
        result = _run(lambda: fast_narrative.run(args, provider=provider))
    except Exception as exc:
        stage = str(getattr(exc, "stage", "narrative_pipeline") or "narrative_pipeline")
        message = str(exc) or exc.__class__.__name__
        return {
            "status": "error",
            "failure_stage": stage,
            "failure_code": "stage_failed",
            "failure_message": message[:1000],
            "material_counts": {},
            "decision_code": "final_validation_error" if stage == "final_validation" else "narrative_error",
            "decision_reason": f"叙事流程在 {stage} 阶段失败：{message[:500]}",
            "reader_text": "",
            "telegram_contexts": [],
            "telegram_messages": [],
            "x_posts": [],
            "gmgn_supplement": [],
            "fomo_materials": [],
            "fast_evidence": {},
            "gmgn_diagnostic": {"stage": "gmgn_narrative", "status": "disabled"},
            "grok_research": {},
            "grok_diagnostics": [],
            "grok_text": "",
            "grok_error": str(exc),
            "transient_error": f"narrative_{stage}_failed",
        }

    if result.get("status") == "error":
        stage = str(result.get("failure_stage") or "narrative_pipeline")
        result = {
            **result,
            "transient_error": f"narrative_{stage}_failed",
        }
    elif not str(result.get("reader_text") or "").strip() and _fomo_login_required(result):
        # Keep an otherwise empty job alive briefly after notifying the
        # operator, so a newly refreshed profile can be used by a retry.
        result = {**result, "transient_error": "narrative_fomo_login_required"}

    return {
        **result,
        "grok_text": str((getattr(args, "grok_routine", {}).get("result") or {}).get("summary") or ""),
        "grok_error": None,
    }


def _fomo_login_required(result: dict[str, Any]) -> bool:
    bundle = result.get("fast_evidence")
    if not isinstance(bundle, dict):
        return False
    diagnostics = bundle.get("diagnostics") if isinstance(bundle.get("diagnostics"), dict) else {}
    sources = bundle.get("sourceDiagnostics") if isinstance(bundle.get("sourceDiagnostics"), dict) else {}
    candidates = (
        sources.get("fomo_thesis"),
        diagnostics.get("fomo_thesis"),
        diagnostics.get("errors", {}).get("fomo_thesis") if isinstance(diagnostics.get("errors"), dict) else None,
    )
    return any(
        isinstance(candidate, dict)
        and str(candidate.get("code") or candidate.get("status") or "").strip().lower() == "login_required"
        for candidate in candidates
    )
