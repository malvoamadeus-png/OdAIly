"""Shared X Agent analysis primitives.

The package has no dependency on the main X newsflash pipeline.  Its caller
owns collection and persistence, while this package only decides whether an
X post is worth sending to the low-cost structured extractor.
"""

from .account_audit import (
    ACCOUNT_AUDIT_DISMISS_COOLDOWN,
    ACCOUNT_AUDIT_INTERVAL,
    ACCOUNT_AUDIT_MAX_RATIO_PERCENT,
    ACCOUNT_AUDIT_MIN_CONTENT_COUNT,
    ACCOUNT_AUDIT_PROMPT_VERSION,
    ACCOUNT_AUDIT_RETRY_COOLDOWN,
    ACCOUNT_AUDIT_SAMPLE_MAX_POSTS,
    ACCOUNT_AUDIT_SAMPLE_MIN_POSTS,
    ACCOUNT_AUDIT_WORKERS,
    VALID_AUDIT_FILTERS,
    VALID_REVIEW_SCOPES,
    AccountAuditVerdict,
    XAgentAccountAuditor,
    audit_filter_sql_clause,
    audit_payload_from_row,
    audit_run_payload_from_row,
    build_account_post_samples,
    extract_raw_samples_from_sources,
    subscription_patch_from_audit,
)
from .analysis import XAgentAnalyzer, XAgentModelFailure, is_relevant

__all__ = [
    "ACCOUNT_AUDIT_DISMISS_COOLDOWN",
    "ACCOUNT_AUDIT_INTERVAL",
    "ACCOUNT_AUDIT_MAX_RATIO_PERCENT",
    "ACCOUNT_AUDIT_MIN_CONTENT_COUNT",
    "ACCOUNT_AUDIT_PROMPT_VERSION",
    "ACCOUNT_AUDIT_RETRY_COOLDOWN",
    "ACCOUNT_AUDIT_SAMPLE_MAX_POSTS",
    "ACCOUNT_AUDIT_SAMPLE_MIN_POSTS",
    "ACCOUNT_AUDIT_WORKERS",
    "AccountAuditVerdict",
    "VALID_AUDIT_FILTERS",
    "VALID_REVIEW_SCOPES",
    "XAgentAccountAuditor",
    "XAgentAnalyzer",
    "XAgentModelFailure",
    "audit_filter_sql_clause",
    "audit_payload_from_row",
    "audit_run_payload_from_row",
    "build_account_post_samples",
    "extract_raw_samples_from_sources",
    "is_relevant",
    "subscription_patch_from_audit",
]
