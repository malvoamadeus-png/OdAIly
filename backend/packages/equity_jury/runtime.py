"""ONNX Runtime inference engine for the 3-model equity news jury."""
from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np


def _softmax(x: np.ndarray) -> np.ndarray:
    shifted = x - np.max(x)
    exp_x = np.exp(np.clip(shifted, -40.0, 40.0))
    return exp_x / np.sum(exp_x)


def compose_jury_verdict(
    juror_probs: dict[str, dict[str, float]],
    *,
    weights: dict[str, float],
    threshold: float = 0.75,
    vote_charge_cutoff: float = 0.50,
    direction_juror: str = "fb",
) -> dict[str, Any]:
    """Combine per-juror POS/NEG/NEU probabilities into HEAT, votes, and direction hint."""
    total_weight = sum(weights.get(k, 0.0) for k in juror_probs) or 1.0
    heat = 0.0
    votes = 0
    jurors_out: dict[str, dict[str, float]] = {}

    for key, pmap in juror_probs.items():
        pos = float(pmap.get("positive", 0.0))
        neg = float(pmap.get("negative", 0.0))
        neu = float(pmap.get("neutral", 0.0))
        charge = max(0.0, min(1.0, 1.0 - neu))
        heat += (weights.get(key, 0.0) / total_weight) * charge
        if charge >= vote_charge_cutoff:
            votes += 1
        jurors_out[key] = {
            "pos": round(pos, 4),
            "neg": round(neg, 4),
            "neu": round(neu, 4),
            "charge": round(charge, 4),
        }

    # Only trust the designated direction juror (ProsusAI/finbert) for directional hint.
    dir_pmap = juror_probs.get(direction_juror) or {}
    direction_hint = "neutral"
    if dir_pmap:
        direction_hint = max(("positive", "negative", "neutral"), key=lambda c: float(dir_pmap.get(c, 0.0)))

    return {
        "heat": round(heat, 4),
        "passed": heat >= threshold,
        "threshold": round(float(threshold), 4),
        "votes": votes,
        "direction_hint": direction_hint,
        "jurors": jurors_out,
    }


@dataclass(slots=True)
class _LoadedJuror:
    key: str
    weight: float
    id2label: dict[int, str]
    session: Any
    tokenizer: Any
    input_names: set[str]
    max_length: int
    lock: threading.Lock

    def score(self, text: str) -> dict[str, float]:
        with self.lock:
            enc = self.tokenizer.encode(text)
        ids = np.asarray([enc.ids[: self.max_length]], dtype=np.int64)
        mask = np.asarray([enc.attention_mask[: self.max_length]], dtype=np.int64)
        feeds: dict[str, np.ndarray] = {"input_ids": ids, "attention_mask": mask}
        if "token_type_ids" in self.input_names:
            feeds["token_type_ids"] = np.zeros_like(ids)
        logits = self.session.run(None, feeds)[0][0]
        probs = _softmax(np.asarray(logits, dtype=np.float32))
        return {self.id2label[i]: float(probs[i]) for i in range(len(probs))}


class EquityJuryEngine:
    """Thread-safe shared 3-model ONNX jury engine."""

    def __init__(self, model_dir: str | Path, *, intra_op_threads: int = 2) -> None:
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.model_dir = Path(model_dir).expanduser().resolve()
        manifest_path = self.model_dir / "manifest.json"
        if not manifest_path.exists():
            raise FileNotFoundError(f"missing manifest.json under {self.model_dir}")
        self.manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.version = str(self.manifest.get("version") or "equity-jury-v1")
        self.max_length = int(self.manifest.get("max_length") or 256)
        self.default_threshold = float(self.manifest.get("default_threshold") or 0.75)
        self.vote_charge_cutoff = float(self.manifest.get("vote_charge_cutoff") or 0.50)
        self.direction_juror = str(self.manifest.get("direction_juror") or "fb")

        self.jurors: dict[str, _LoadedJuror] = {}
        self.weights: dict[str, float] = {}
        # Run one request at a time with all intra-op threads. Concurrent requests on a
        # small CPU box otherwise thrash each other and every request in a burst gets slow.
        self._score_lock = threading.Lock()
        for cfg in self.manifest.get("jurors") or []:
            key = str(cfg["key"])
            so = ort.SessionOptions()
            so.intra_op_num_threads = max(1, int(intra_op_threads))
            so.inter_op_num_threads = 1
            # Do not busy-spin idle intra-op threads; the box is shared with other services.
            so.add_session_config_entry("session.intra_op.allow_spinning", "0")
            so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            sess = ort.InferenceSession(
                str(self.model_dir / str(cfg["onnx_path"])),
                so,
                providers=["CPUExecutionProvider"],
            )
            tok = Tokenizer.from_file(str(self.model_dir / str(cfg["tokenizer_path"])))
            if hasattr(tok, "enable_truncation"):
                tok.enable_truncation(max_length=self.max_length)
            id2label = {int(k): str(v).lower() for k, v in (cfg.get("id2label") or {}).items()}
            weight = float(cfg.get("weight") or 1.0)
            self.jurors[key] = _LoadedJuror(
                key=key,
                weight=weight,
                id2label=id2label,
                session=sess,
                tokenizer=tok,
                input_names={i.name for i in sess.get_inputs()},
                max_length=self.max_length,
                lock=threading.Lock(),
            )
            self.weights[key] = weight

        if not self.jurors:
            raise ValueError(f"no jurors defined in {manifest_path}")

        # Single warmup pass across all jurors.
        _ = self.score("Warmup: Merck and Moderna announce Phase 2 results.")

    def score(self, text: str, *, threshold: float | None = None) -> dict[str, Any]:
        t0 = time.perf_counter()
        cleaned = (text or "").strip()
        eff_thr = self.default_threshold if threshold is None else float(threshold)
        with self._score_lock:
            juror_probs = {key: juror.score(cleaned) for key, juror in self.jurors.items()}
        verdict = compose_jury_verdict(
            juror_probs,
            weights=self.weights,
            threshold=eff_thr,
            vote_charge_cutoff=self.vote_charge_cutoff,
            direction_juror=self.direction_juror,
        )
        verdict["model_version"] = self.version
        verdict["latency_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
        return verdict

    def health(self) -> dict[str, Any]:
        return {
            "status": "ok",
            "version": self.version,
            "jurors": sorted(self.jurors.keys()),
            "weights": self.weights,
            "default_threshold": self.default_threshold,
            "max_length": self.max_length,
        }


def default_jury_model_dir() -> Path:
    raw = (os.getenv("ODAILY_EQUITY_JURY_MODEL_DIR") or "/data/OdAIly/local_models/equity_jury/v1").strip()
    return Path(raw)
