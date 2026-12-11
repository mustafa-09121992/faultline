"""Fault-injection engine: latency jitter, 429 rate limits, 503 outages, mid-stream drops, and JSON schema drift."""

from __future__ import annotations

import copy
import json
import random
import threading
from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%H:%M:%S.%f")[:-3] + "Z"


@dataclass
class ChaosConfig:
    enabled: bool = True
    latency_min_ms: int = 0
    latency_max_ms: int = 0
    rate_limit_prob: float = 0.0
    retry_after_sec: int = 3
    error_503_prob: float = 0.0
    drop_stream_prob: float = 0.0
    schema_drift_prob: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def update(self, patch: dict[str, Any]) -> None:
        for k, v in patch.items():
            if hasattr(self, k):
                field_type = type(getattr(self, k))
                if field_type is bool:
                    setattr(self, k, bool(v))
                elif field_type is int:
                    setattr(self, k, max(0, int(v)))
                elif field_type is float:
                    setattr(self, k, max(0.0, min(1.0, float(v))))


def mutate_json_schema(payload: Any, rng: random.Random) -> tuple[Any, str]:
    """Inject realistic JSON schema drift: drop a key, rename a key, or coerce a type."""
    obj = copy.deepcopy(payload)
    if isinstance(obj, dict) and obj:
        key = rng.choice(list(obj.keys()))
        mode = rng.choice(["drop", "rename", "coerce"])
        if mode == "drop":
            del obj[key]
            return obj, f"dropped key '{key}'"
        if mode == "rename":
            obj[f"{key}_v2"] = obj.pop(key)
            return obj, f"renamed '{key}' -> '{key}_v2'"
        val = obj[key]
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            obj[key] = str(val)
            return obj, f"coerced '{key}' number -> string"
        obj[key] = None
        return obj, f"nulled '{key}'"
    return obj, "noop"


class ChaosEngine:
    """Thread-safe fault decision & telemetry engine."""

    def __init__(self, config: ChaosConfig | None = None, *, seed: int | None = None, max_events: int = 100):
        self.config = config or ChaosConfig()
        self._rng = random.Random(seed)
        self._lock = threading.Lock()
        self._events: deque[dict[str, Any]] = deque(maxlen=max_events)

    def update_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self.config.update(patch)
            return self.config.to_dict()

    def get_config(self) -> dict[str, Any]:
        with self._lock:
            return self.config.to_dict()

    def sample_latency_ms(self) -> int:
        with self._lock:
            if not self.config.enabled or self.config.latency_max_ms <= 0:
                return 0
            lo = min(self.config.latency_min_ms, self.config.latency_max_ms)
            hi = max(self.config.latency_min_ms, self.config.latency_max_ms)
            return self._rng.randint(lo, hi)

    def decide_pre_fault(self) -> tuple[str | None, int]:
        """Decide whether to short-circuit before hitting upstream."""
        with self._lock:
            if not self.config.enabled:
                return None, 0
            if self.config.rate_limit_prob > 0 and self._rng.random() < self.config.rate_limit_prob:
                return "rate_limit_429", self.config.retry_after_sec
            if self.config.error_503_prob > 0 and self._rng.random() < self.config.error_503_prob:
                return "upstream_503", 0
            return None, 0

    def should_drop_stream(self) -> bool:
        with self._lock:
            return self.config.enabled and self.config.drop_stream_prob > 0 and self._rng.random() < self.config.drop_stream_prob

    def maybe_apply_schema_drift(self, body: bytes) -> tuple[bytes, str | None]:
        with self._lock:
            if not self.config.enabled or self.config.schema_drift_prob <= 0:
                return body, None
            if self._rng.random() >= self.config.schema_drift_prob:
                return body, None
            try:
                parsed = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return body, None
            mutated, desc = mutate_json_schema(parsed, self._rng)
            return json.dumps(mutated).encode("utf-8"), desc

    def record_event(self, *, method: str, path: str, status: int, latency_ms: int, fault: str | None) -> dict[str, Any]:
        ev = {
            "ts": utc_now_iso(),
            "method": method,
            "path": path,
            "status": status,
            "latency_ms": latency_ms,
            "fault": fault or "none",
        }
        with self._lock:
            self._events.appendleft(ev)
        return ev

    def list_events(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._events)
