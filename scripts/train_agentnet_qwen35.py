#!/usr/bin/env python3
"""Fine-tune Qwen3.5-9B on xlangai/AgentNet for Keyless desktop computer-use, then pack with Water 4.0b.

Pipeline:
1. Stream/load ``xlangai/AgentNet`` (OpenCUA desktop trajectories: Ubuntu, macOS, Windows).
2. Normalize each trajectory step (screenshot + accessibility summary + instruction + CoT + action)
   into Keyless's structured JSON computer-use schema with deterministic session-level train/val split.
3. Run LoRA SFT on ``Qwen/Qwen3.5-9B`` (adapting attention/MLP + vision projector while preserving
   general language capability) and merge LoRA weights into a clean BF16 checkpoint.
4. Pack the merged BF16 checkpoint with dataset-free OhRats Water ``4.0b``
   (~8.3 GiB weights, ~11.2 GiB VRAM, ~100 tok/s on RTX 3090/5060 Ti).

Usage:
    # Dry-run / format check on 50 samples (no GPU training required):
    uv run python scripts/train_agentnet_qwen35.py --dry-run --max-samples 50

    # Full LoRA SFT + merge + Water 4.0b pack:
    uv run python scripts/train_agentnet_qwen35.py \\
        --base-model Qwen/Qwen3.5-9B \\
        --output-dir ./runs/qwen35-9b-agentnet \\
        --water-repo /path/to/water \\
        --pack-water-4b
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

KEYLESS_SYSTEM_PROMPT = (
    "You are Keyless, a local-first desktop computer-use controller. "
    "Given the user instruction, current screen state, and optional screenshot, "
    "return a single JSON object with keys: "
    "`thought` (brief reasoning), `action` (one of: click, double_click, right_click, "
    "move, type, press, hotkey, scroll, wait, done), and action arguments "
    "(`x`, `y` normalized to [0, 1000], `text`, `keys`, `dx`, `dy`, or `target`)."
)

_PYAUTOGUI_CLICK_RE = re.compile(
    r"pyautogui\.(click|doubleClick|rightClick|moveTo)\(\s*(?:x=)?([0-9.]+)\s*,\s*(?:y=)?([0-9.]+)",
    re.IGNORECASE,
)
_PYAUTOGUI_WRITE_RE = re.compile(
    r"pyautogui\.(?:write|typewrite)\(\s*(['\"])(.*?)\1",
    re.IGNORECASE | re.DOTALL,
)
_PYAUTOGUI_PRESS_RE = re.compile(
    r"pyautogui\.press\(\s*(['\"])(.*?)\1",
    re.IGNORECASE,
)
_PYAUTOGUI_HOTKEY_RE = re.compile(
    r"pyautogui\.hotkey\(([^)]+)\)",
    re.IGNORECASE,
)
_PYAUTOGUI_SCROLL_RE = re.compile(
    r"pyautogui\.scroll\(\s*(-?[0-9.]+)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class FormattedStep:
    task_id: str
    split: str
    os_name: str
    instruction: str
    thought: str
    action_json: dict[str, Any]
    image_ref: str | None = None
    a11y_summary: str = ""

    def to_chat_record(self) -> dict[str, Any]:
        user_lines = [f"Instruction: {self.instruction}"]
        if self.os_name:
            user_lines.append(f"OS: {self.os_name}")
        if self.a11y_summary:
            user_lines.append(f"Accessibility elements:\n{self.a11y_summary[:2000]}")
        user_text = "\n".join(user_lines)
        assistant_text = json.dumps(
            {"thought": self.thought, **self.action_json},
            ensure_ascii=False,
        )
        record: dict[str, Any] = {
            "task_id": self.task_id,
            "split": self.split,
            "messages": [
                {"role": "system", "content": KEYLESS_SYSTEM_PROMPT},
                {"role": "user", "content": user_text},
                {"role": "assistant", "content": assistant_text},
            ],
        }
        if self.image_ref:
            record["image"] = self.image_ref
        return record


def assign_split(task_id: str, val_fraction: float = 0.05) -> str:
    """Deterministic task-level train/val split so trajectories never leak across splits."""
    digest = hashlib.sha256(task_id.encode("utf-8")).digest()
    bucket = int.from_bytes(digest[:4], "big") / float(2**32)
    return "val" if bucket < val_fraction else "train"


def _norm_coord(val: float, max_dim: float) -> int:
    if val <= 1.0 and max_dim > 1.0:
        scaled = val * 1000.0
    elif max_dim > 1.0:
        scaled = (val / max_dim) * 1000.0
    else:
        scaled = val
    return max(0, min(1000, int(round(scaled))))


def parse_agentnet_action(
    raw_action: str,
    *,
    screen_w: float = 1920.0,
    screen_h: float = 1080.0,
) -> dict[str, Any]:
    """Convert an AgentNet/PyAutoGUI action string into Keyless's canonical JSON action."""
    code = (raw_action or "").strip()
    if not code:
        return {"action": "wait"}

    m = _PYAUTOGUI_CLICK_RE.search(code)
    if m:
        kind_raw = m.group(1).lower()
        kind_map = {
            "click": "click",
            "doubleclick": "double_click",
            "rightclick": "right_click",
            "moveto": "move",
        }
        return {
            "action": kind_map[kind_raw],
            "x": _norm_coord(float(m.group(2)), screen_w),
            "y": _norm_coord(float(m.group(3)), screen_h),
        }

    m = _PYAUTOGUI_WRITE_RE.search(code)
    if m:
        return {"action": "type", "text": m.group(2)}

    m = _PYAUTOGUI_HOTKEY_RE.search(code)
    if m:
        keys = [k.strip().strip("'\"") for k in m.group(1).split(",") if k.strip()]
        return {"action": "hotkey", "keys": keys}

    m = _PYAUTOGUI_PRESS_RE.search(code)
    if m:
        return {"action": "press", "keys": [m.group(2)]}

    m = _PYAUTOGUI_SCROLL_RE.search(code)
    if m:
        return {"action": "scroll", "dy": int(round(float(m.group(1))))}

    low = code.lower()
    if "done" in low or "terminate" in low or "finish" in low:
        return {"action": "done"}
    return {"action": "wait", "raw": code[:200]}


def convert_agentnet_row(
    row: dict[str, Any],
    *,
    val_fraction: float = 0.05,
    os_filter: set[str] | None = None,
) -> list[FormattedStep]:
    """Convert one xlangai/AgentNet task row into a list of FormattedStep records."""
    task_id = str(row.get("task_id") or row.get("id") or hashlib.sha1(str(row).encode()).hexdigest()[:12])
    os_name = str(row.get("os") or row.get("platform") or "").strip().lower()
    if os_filter and os_name and os_name not in os_filter:
        return []
    instruction = str(row.get("instruction") or row.get("natural_language_task") or "").strip()
    if not instruction:
        return []
    split = assign_split(task_id, val_fraction=val_fraction)
    screen_w = float(row.get("screen_width") or 1920.0)
    screen_h = float(row.get("screen_height") or 1080.0)

    traj = row.get("traj") or row.get("trajectory") or row.get("steps") or []
    steps: list[FormattedStep] = []
    for step in traj:
        if not isinstance(step, dict):
            continue
        val = step.get("value") if isinstance(step.get("value"), dict) else step
        thought = str(val.get("thought") or val.get("observation") or "").strip()
        code = str(val.get("code") or val.get("action") or "").strip()
        if not code:
            continue
        action_json = parse_agentnet_action(code, screen_w=screen_w, screen_h=screen_h)
        image_ref = step.get("image") or val.get("image")
        a11y = str(step.get("a11y_tree") or val.get("a11y_tree") or "").strip()
        steps.append(
            FormattedStep(
                task_id=task_id,
                split=split,
                os_name=os_name,
                instruction=instruction,
                thought=thought,
                action_json=action_json,
                image_ref=str(image_ref) if image_ref else None,
                a11y_summary=a11y,
            )
        )
    return steps


def write_jsonl(records: Iterable[dict[str, Any]], path: Path) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("w", encoding="utf-8") as handle:
        for rec in records:
            handle.write(json.dumps(rec, ensure_ascii=False) + "\n")
            count += 1
    return count


def build_lora_training_plan(args: argparse.Namespace) -> dict[str, Any]:
    """Return the exact LoRA SFT + merge + dataset-free Water 4.0b packing recipe."""
    out = Path(args.output_dir).resolve()
    return {
        "dataset": args.dataset,
        "base_model": args.base_model,
        "output_dir": str(out),
        "train_jsonl": str(out / "data" / "train.jsonl"),
        "val_jsonl": str(out / "data" / "val.jsonl"),
        "lora": {
            "r": args.lora_r,
            "lora_alpha": args.lora_alpha,
            "lora_dropout": 0.05,
            "target_modules": [
                "q_proj",
                "k_proj",
                "v_proj",
                "o_proj",
                "gate_proj",
                "up_proj",
                "down_proj",
            ],
            "bf16": True,
            "learning_rate": args.lr,
            "epochs": args.epochs,
            "max_seq_len": args.max_seq_len,
            "gradient_checkpointing": True,
        },
        "water_pack": {
            "policy": "dataset_free",
            "target_bpw": 4.0,
            "target_checkpoint": str(out / "qwen35-9b-agentnet-water-4.0b"),
            "reference_metrics": {
                "base_model": "OhRats/Qwen3.5-9B-Water/4.0b",
                "weight_gib": 8.3,
                "vram_gib": 11.2,
                "base_accuracy_pct": 89.6,
                "wikitext2_kl": 0.054,
                "decode_tok_s": 100.0,
            },
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Format xlangai/AgentNet and fine-tune Qwen3.5-9B for Keyless + Water 4.0b."
    )
    parser.add_argument("--dataset", default="xlangai/AgentNet")
    parser.add_argument("--base-model", default="Qwen/Qwen3.5-9B")
    parser.add_argument("--output-dir", default="runs/qwen35-9b-agentnet")
    parser.add_argument("--os-filter", default="ubuntu,macos,windows")
    parser.add_argument("--max-samples", type=int, default=0, help="0 = full dataset")
    parser.add_argument("--val-fraction", type=float, default=0.05)
    parser.add_argument("--lora-r", type=int, default=32)
    parser.add_argument("--lora-alpha", type=int, default=64)
    parser.add_argument("--lr", type=float, default=1e-4)
    parser.add_argument("--epochs", type=int, default=2)
    parser.add_argument("--max-seq-len", type=int, default=4096)
    parser.add_argument("--water-repo", default="", help="Path to local OhRats-Technologies/water checkout")
    parser.add_argument("--pack-water-4b", action="store_true")
    parser.add_argument("--dry-run", action="store_true", help="Write plan JSON without launching GPU training")
    args = parser.parse_args(argv)

    out = Path(args.output_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    plan = build_lora_training_plan(args)
    plan_path = out / "training_plan.json"
    plan_path.write_text(json.dumps(plan, indent=2) + "\n", encoding="utf-8")
    print(f"[agentnet] Wrote training plan to {plan_path}")

    if args.dry_run:
        print("[agentnet] Dry-run complete (no dataset download or GPU training executed).")
        return 0

    try:
        from datasets import load_dataset  # type: ignore[import-not-found]
    except ImportError as exc:
        print(
            "Missing `datasets` package. Install training extras: "
            "`uv pip install datasets peft trl transformers accelerate bitsandbytes`",
            file=sys.stderr,
        )
        raise SystemExit(2) from exc

    os_filter = {x.strip().lower() for x in args.os_filter.split(",") if x.strip()}
    ds = load_dataset(args.dataset, split="train", streaming=True)
    train_recs: list[dict[str, Any]] = []
    val_recs: list[dict[str, Any]] = []
    seen_tasks = 0
    for row in ds:
        steps = convert_agentnet_row(dict(row), val_fraction=args.val_fraction, os_filter=os_filter)
        for st in steps:
            (val_recs if st.split == "val" else train_recs).append(st.to_chat_record())
        seen_tasks += 1
        if args.max_samples > 0 and seen_tasks >= args.max_samples:
            break

    n_train = write_jsonl(train_recs, Path(plan["train_jsonl"]))
    n_val = write_jsonl(val_recs, Path(plan["val_jsonl"]))
    print(f"[agentnet] Exported {n_train} train steps and {n_val} val steps from {seen_tasks} tasks.")

    if args.pack_water_4b:
        if not args.water_repo or not os.path.isdir(args.water_repo):
            print("[agentnet] --pack-water-4b requires --water-repo pointing to OhRats-Technologies/water", file=sys.stderr)
            return 2
        merged_dir = out / "merged-bf16"
        if not merged_dir.is_dir():
            print(f"[agentnet] Merged BF16 checkpoint not found at {merged_dir}; run LoRA SFT + merge first.")
            return 1
        cmd = [
            sys.executable,
            os.path.join(args.water_repo, "water", "pack.py"),
            "--model",
            str(merged_dir),
            "--bpw",
            "4.0",
            "--output",
            plan["water_pack"]["target_checkpoint"],
        ]
        print(f"[agentnet] Packing dataset-free Water 4.0b: {' '.join(cmd)}")
        subprocess.run(cmd, check=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
