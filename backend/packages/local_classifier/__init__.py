"""Local distilled ONNX classifier package for fast CPU inference."""
from .client import (
    build_local_raw_output,
    decide_alert_bloomberg,
    decide_alert_domain,
    decide_judge,
    decide_mixed_crypto,
    get_mode,
    predict_remote,
)
from .runtime import LocalClassifierEngine, default_model_dir

__all__ = [
    "LocalClassifierEngine",
    "build_local_raw_output",
    "decide_alert_bloomberg",
    "decide_alert_domain",
    "decide_judge",
    "decide_mixed_crypto",
    "default_model_dir",
    "get_mode",
    "predict_remote",
]
