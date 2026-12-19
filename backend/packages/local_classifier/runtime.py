"""Minimal ONNX Runtime + NumPy inference engine for distilled OdAIly classifiers."""
from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .features import (
    META_FEATURE_NAMES,
    build_model_text,
    compute_tfidf_dot,
    extract_meta_features,
    tokenize_for_tfidf,
)


def _sigmoid(x: np.ndarray) -> np.ndarray:
    x_clipped = np.clip(x, -40.0, 40.0)
    return 1.0 / (1.0 + np.exp(-x_clipped))


def _softmax(x: np.ndarray) -> np.ndarray:
    shifted = x - np.max(x)
    exp_x = np.exp(np.clip(shifted, -40.0, 40.0))
    return exp_x / np.sum(exp_x)


@dataclass(slots=True)
class LoadedHead:
    name: str
    head_type: str  # "binary" | "multiclass" | "multilabel"
    classes: list[str]
    vocab: dict[str, int]
    idf: np.ndarray
    w_emb: np.ndarray  # (K, D_emb)
    w_tfidf: np.ndarray  # (K, D_tfidf)
    w_meta: np.ndarray  # (K, D_meta)
    bias: np.ndarray  # (K,)
    meta_mean: np.ndarray  # (D_meta,)
    meta_scale: np.ndarray  # (D_meta,)
    thresholds: dict[str, Any]
    meta_names: list[str]

    def predict_probs(self, emb: np.ndarray, tokens: list[str], meta: np.ndarray) -> dict[str, float]:
        meta_scaled = np.clip((meta - self.meta_mean) / self.meta_scale, -3.5, 3.5)
        logits = (
            (self.w_emb @ emb)
            + compute_tfidf_dot(tokens, self.vocab, self.idf, self.w_tfidf)
            + (self.w_meta @ meta_scaled)
            + self.bias
        )
        if self.head_type == "binary":
            p1 = float(_sigmoid(logits[0]))
            if len(self.classes) == 2:
                return {self.classes[0]: 1.0 - p1, self.classes[1]: p1}
            return {"negative": 1.0 - p1, "positive": p1}
        if self.head_type == "multilabel":
            probs = _sigmoid(logits)
            return {cls: float(probs[i]) for i, cls in enumerate(self.classes)}
        probs = _softmax(logits)
        return {cls: float(probs[i]) for i, cls in enumerate(self.classes)}


class LocalClassifierEngine:
    """Thread-safe shared ONNX encoder + pure-NumPy linear heads."""

    def __init__(self, model_dir: str | Path, *, intra_op_threads: int = 2) -> None:
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.model_dir = Path(model_dir).expanduser().resolve()
        manifest_path = self.model_dir / "manifest.json"
        if not manifest_path.exists():
            raise FileNotFoundError(f"missing manifest.json under {self.model_dir}")
        self.manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.version = str(self.manifest.get("version") or self.model_dir.name)
        enc_cfg = self.manifest["encoder"]
        self.pooling = str(enc_cfg.get("pooling") or "cls")
        self.prefix = str(enc_cfg.get("prefix") or "")
        self.max_length = int(enc_cfg.get("max_length") or 256)
        self.max_chars = int(enc_cfg.get("max_chars") or 1800)

        model_path = self.model_dir / str(enc_cfg["onnx_path"])
        tok_path = self.model_dir / str(enc_cfg["tokenizer_path"])
        so = ort.SessionOptions()
        so.intra_op_num_threads = max(1, int(intra_op_threads))
        so.inter_op_num_threads = 1
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self._session = ort.InferenceSession(str(model_path), so, providers=["CPUExecutionProvider"])
        self._input_names = {i.name for i in self._session.get_inputs()}
        self._tokenizer = Tokenizer.from_file(str(tok_path))
        self._tokenizer.enable_truncation(max_length=self.max_length)
        self._lock = threading.Lock()
        self.heads: dict[str, LoadedHead] = {}
        for head_name, head_meta in (self.manifest.get("heads") or {}).items():
            self.heads[head_name] = self._load_head(head_name, head_meta)

        # Warm up once so the first production item hits steady-state latency.
        _ = self._encode("warmup btc etf 比特币")

    def _load_head(self, name: str, meta: dict[str, Any]) -> LoadedHead:
        spec_path = self.model_dir / str(meta["spec_path"])
        weights_path = self.model_dir / str(meta["weights_path"])
        spec = json.loads(spec_path.read_text(encoding="utf-8"))
        arrays = np.load(weights_path)
        meta_scale = np.asarray(arrays["meta_scale"], dtype=np.float32)
        meta_scale = np.where(np.abs(meta_scale) < 1e-8, 1.0, meta_scale)
        return LoadedHead(
            name=name,
            head_type=str(spec["head_type"]),
            classes=list(spec["classes"]),
            vocab={str(k): int(v) for k, v in spec["vocab"].items()},
            idf=np.asarray(arrays["idf"], dtype=np.float32),
            w_emb=np.asarray(arrays["w_emb"], dtype=np.float32),
            w_tfidf=np.asarray(arrays["w_tfidf"], dtype=np.float32),
            w_meta=np.asarray(arrays["w_meta"], dtype=np.float32),
            bias=np.asarray(arrays["bias"], dtype=np.float32),
            meta_mean=np.asarray(arrays["meta_mean"], dtype=np.float32),
            meta_scale=meta_scale,
            thresholds=dict(spec.get("thresholds") or {}),
            meta_names=list(spec.get("meta_names") or META_FEATURE_NAMES),
        )

    def _encode(self, text: str) -> np.ndarray:
        full_text = f"{self.prefix}{text}" if self.prefix else text
        with self._lock:
            enc = self._tokenizer.encode(full_text)
        ids = np.asarray([enc.ids], dtype=np.int64)
        mask = np.asarray([enc.attention_mask], dtype=np.int64)
        feeds: dict[str, np.ndarray] = {"input_ids": ids, "attention_mask": mask}
        if "token_type_ids" in self._input_names:
            feeds["token_type_ids"] = np.zeros_like(ids)
        hidden = self._session.run(None, feeds)[0]  # (1, L, D)
        if self.pooling == "mean":
            mask_f = mask[:, :, None].astype(np.float32)
            pooled = (hidden * mask_f).sum(axis=1) / np.maximum(mask_f.sum(axis=1), 1e-6)
        else:
            pooled = hidden[:, 0, :]
        vec = pooled[0].astype(np.float32)
        norm = float(np.linalg.norm(vec))
        if norm > 1e-8:
            vec /= norm
        return vec

    def predict(self, task: str, record: dict[str, Any]) -> dict[str, Any]:
        if task not in self.heads:
            raise KeyError(f"unknown head: {task}")
        t0 = time.perf_counter()
        head = self.heads[task]
        text = build_model_text(record, max_chars=self.max_chars)
        emb = self._encode(text)
        tokens = tokenize_for_tfidf(record)
        meta = extract_meta_features(record)
        probs = head.predict_probs(emb, tokens, meta)
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "task": task,
            "model_version": self.version,
            "head_type": head.head_type,
            "probs": {k: round(float(v), 6) for k, v in probs.items()},
            "thresholds": head.thresholds,
            "latency_ms": latency_ms,
        }

    def health(self) -> dict[str, Any]:
        return {
            "status": "ok",
            "version": self.version,
            "encoder": self.manifest.get("encoder", {}).get("name"),
            "heads": sorted(self.heads.keys()),
        }


def default_model_dir() -> Path:
    raw = (os.getenv("ODAILY_LOCAL_MODEL_DIR") or "/data/OdAIly/local_models/current").strip()
    return Path(raw)
