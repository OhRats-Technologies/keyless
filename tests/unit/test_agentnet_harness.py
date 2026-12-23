"""Unit tests for the xlangai/AgentNet formatting and computer-use grounding eval harness."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import httpx

from keyless.models.providers.water import WaterProvider

_ROOT = Path(__file__).resolve().parents[2]


def _load_script(name: str):
    path = _ROOT / "scripts" / name
    spec = importlib.util.spec_from_file_location(name.replace(".py", ""), path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    import sys
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_parse_agentnet_actions_and_row_conversion() -> None:
    train_mod = _load_script("train_agentnet_qwen35.py")

    assert train_mod.parse_agentnet_action("pyautogui.click(960, 540)", screen_w=1920, screen_h=1080) == {
        "action": "click",
        "x": 500,
        "y": 500,
    }
    assert train_mod.parse_agentnet_action("pyautogui.hotkey('ctrl', 'c')") == {
        "action": "hotkey",
        "keys": ["ctrl", "c"],
    }
    assert train_mod.parse_agentnet_action("pyautogui.write('hello world')") == {
        "action": "type",
        "text": "hello world",
    }

    row = {
        "task_id": "ubuntu-task-001",
        "task_completed": True,
        "alignment_score": 9,
        "instruction": "Click the Deploy button",
        "traj": [
            {
                "index": 0,
                "image": "30a6f01b.png",
                "value": {
                    "thought": "Deploy is at normalized (0.018, 0.508).",
                    "code": "pyautogui.click(x=0.018, y=0.508)",
                    "last_step_correct": True,
                    "last_step_redundant": False,
                },
            },
            {
                "index": 1,
                "image": "redundant.png",
                "value": {
                    "thought": "Redundant click should be filtered out.",
                    "code": "pyautogui.click(x=0.5, y=0.5)",
                    "last_step_correct": True,
                    "last_step_redundant": True,
                },
            },
        ],
    }
    steps = train_mod.convert_agentnet_row(row, val_fraction=0.05)
    assert len(steps) == 1
    chat = steps[0].to_chat_record()
    assert chat["task_id"] == "ubuntu-task-001"
    assistant = json.loads(chat["messages"][2]["content"])
    assert assistant["action"] == "click"
    assert assistant["x"] == 18 and assistant["y"] == 508


def test_eval_agentnet_grounding_against_mock_water(tmp_path: Path) -> None:
    train_mod = _load_script("train_agentnet_qwen35.py")
    eval_mod = _load_script("eval_agentnet_grounding.py")

    rec = train_mod.FormattedStep(
        task_id="t1",
        split="val",
        os_name="ubuntu",
        instruction="Click Deploy",
        thought="Target is at (500, 500).",
        action_json={"action": "click", "x": 500, "y": 500},
    ).to_chat_record()
    val_file = tmp_path / "val.jsonl"
    val_file.write_text(json.dumps(rec) + "\n", encoding="utf-8")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/chat/completions":
            reply = json.dumps({"thought": "Clicking Deploy", "action": "click", "x": 510, "y": 495})
            return httpx.Response(200, json={"choices": [{"message": {"content": reply}}]})
        return httpx.Response(404)

    provider = WaterProvider("OhRats/Qwen3.5-9B-Water", transport=httpx.MockTransport(handler))
    metrics = eval_mod.evaluate_jsonl(val_file, provider, limit=10)
    assert metrics.total == 1
    assert metrics.valid_json == 1
    assert metrics.action_match == 1
    assert metrics.click_hit_25 == 1
    assert metrics.click_hit_50 == 1
