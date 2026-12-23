#!/usr/bin/env python3
"""Computer-use grounding & action evaluation harness for Keyless × Water (Qwen3.5-9B-Water 4.0b).

Evaluates any Keyless-compatible endpoint (default: local Water server on 127.0.0.1:8000)
against held-out AgentNet JSONL trajectories, measuring:
  - JSON schema validity rate
  - Action-type exact match rate
  - Normalized click-grounding accuracy within tolerance radii (r <= 25, r <= 50 on [0..1000] grid)
  - Median and p95 end-to-end latency (ms)
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from keyless.models.providers.water import DEFAULT_WATER_MODEL, DEFAULT_WATER_URL, WaterProvider


@dataclass(frozen=True)
class EvalMetrics:
    total: int
    valid_json: int
    action_match: int
    click_total: int
    click_hit_25: int
    click_hit_50: int
    median_ms: float
    p95_ms: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "total": self.total,
            "valid_json_rate": round(self.valid_json / max(1, self.total), 4),
            "action_match_rate": round(self.action_match / max(1, self.total), 4),
            "click_hit_25_rate": round(self.click_hit_25 / max(1, self.click_total), 4),
            "click_hit_50_rate": round(self.click_hit_50 / max(1, self.click_total), 4),
            "median_ms": round(self.median_ms, 1),
            "p95_ms": round(self.p95_ms, 1),
        }


def score_prediction(gold: dict[str, Any], pred: dict[str, Any] | None) -> tuple[bool, bool, float | None]:
    """Return `(valid_json, action_match, click_dist_1000)`."""
    if not isinstance(pred, dict) or "action" not in pred:
        return False, False, None
    gold_act = str(gold.get("action") or "").strip().lower()
    pred_act = str(pred.get("action") or "").strip().lower()
    act_ok = gold_act == pred_act
    dist: float | None = None
    if gold_act in ("click", "double_click", "right_click", "move"):
        try:
            gx, gy = float(gold["x"]), float(gold["y"])
            px, py = float(pred["x"]), float(pred["y"])
            dist = math.hypot(px - gx, py - gy)
        except (KeyError, TypeError, ValueError):
            dist = 10_000.0
    return True, act_ok, dist


def evaluate_jsonl(
    val_path: Path,
    provider: WaterProvider,
    *,
    limit: int = 100,
) -> EvalMetrics:
    total = 0
    valid_json = 0
    action_match = 0
    click_total = 0
    click_hit_25 = 0
    click_hit_50 = 0
    latencies: list[float] = []

    with val_path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if limit > 0 and total >= limit:
                break
            rec = json.loads(line)
            msgs = rec["messages"]
            system_msg = msgs[0]["content"]
            user_msg = msgs[1]["content"]
            gold = json.loads(msgs[2]["content"])

            images: tuple[bytes, ...] = ()
            img_path = rec.get("image")
            if isinstance(img_path, str) and Path(img_path).is_file():
                images = (Path(img_path).read_bytes(),)

            t0 = time.perf_counter()
            raw = provider.complete(system_msg, user_msg, json=True, images=images)
            latencies.append((time.perf_counter() - t0) * 1000.0)

            try:
                pred = json.loads(raw)
            except Exception:
                pred = None

            ok_json, ok_act, dist = score_prediction(gold, pred)
            total += 1
            if ok_json:
                valid_json += 1
            if ok_act:
                action_match += 1
            if dist is not None:
                click_total += 1
                if dist <= 25.0:
                    click_hit_25 += 1
                if dist <= 50.0:
                    click_hit_50 += 1

    med = statistics.median(latencies) if latencies else 0.0
    p95 = (
        sorted(latencies)[min(len(latencies) - 1, int(round(0.95 * (len(latencies) - 1))))]
        if latencies
        else 0.0
    )
    return EvalMetrics(
        total=total,
        valid_json=valid_json,
        action_match=action_match,
        click_total=click_total,
        click_hit_25=click_hit_25,
        click_hit_50=click_hit_50,
        median_ms=med,
        p95_ms=p95,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate Keyless × Water on held-out AgentNet JSONL.")
    parser.add_argument("--val-jsonl", required=True)
    parser.add_argument("--water-url", default=DEFAULT_WATER_URL)
    parser.add_argument("--model", default=DEFAULT_WATER_MODEL)
    parser.add_argument("--limit", type=int, default=100)
    args = parser.parse_args(argv)

    provider = WaterProvider(args.model, base_url=args.water_url)
    metrics = evaluate_jsonl(Path(args.val_jsonl), provider, limit=args.limit)
    print(json.dumps(metrics.as_dict(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
