"""Contract tests for LiquidAI d1-2B System-1 routing and box grounding."""

from __future__ import annotations

import numpy as np

from keyless.input.pointer import DryRunPointerBackend
from keyless.models.d1_system1 import SystemOneBoxResult, SystemOneRouteDecision
from keyless.routing.dispatcher import VoiceCommandRouter
from keyless.targeting.llm import LlmGrounding
from keyless.targeting.resolve import Evidence, TargetRequest, resolve_targets
from keyless.vision.ui_detector import GazeROISnapshot


class _FakeSystemOne:
    def __init__(
        self,
        *,
        route_decision: SystemOneRouteDecision | None = None,
        box_result: SystemOneBoxResult | None = None,
        threshold: float = 0.85,
    ) -> None:
        self.available = True
        self.chatter_threshold = threshold
        self._route = route_decision
        self._box = box_result
        self.route_calls: list[tuple[str, str]] = []
        self.box_calls: list[str] = []

    def route_voice(self, transcript: str, *, active_app: str = "") -> SystemOneRouteDecision | None:
        self.route_calls.append((transcript, active_app))
        return self._route

    def locate_box(
        self, query: str, image_bytes: bytes, *, context: str = ""
    ) -> SystemOneBoxResult | None:
        self.box_calls.append(query)
        return self._box


class _ExplodingLlmAgent:
    """Fails the test if System-2 LLM is called when System-1 should have handled it."""

    def route_voice_intent(self, *_args, **_kwargs):  # type: ignore[no-untyped-def]
        raise AssertionError("System-2 LLM should not be called")


def test_system1_rejects_casual_chatter_without_calling_system2() -> None:
    s1 = _FakeSystemOne(
        route_decision=SystemOneRouteDecision(
            is_command=0.31,
            intent="ask",
            intent_confidence=0.48,
        )
    )
    router = VoiceCommandRouter(
        DryRunPointerBackend(1440, 900),
        llm_agent=_ExplodingLlmAgent(),  # type: ignore[arg-type]
        system1=s1,
    )
    res = router.dispatch("Wait why is this thing so slow today")
    assert res.route == "ignored"
    assert res.payload is not None
    assert res.payload["via"] == "d1_system1"
    assert len(s1.route_calls) == 1


def test_system1_routes_command_with_zero_token_metadata() -> None:
    s1 = _FakeSystemOne(
        route_decision=SystemOneRouteDecision(
            is_command=0.96,
            intent="scroll",
            intent_confidence=0.94,
        )
    )
    router = VoiceCommandRouter(
        DryRunPointerBackend(1440, 900),
        llm_agent=_ExplodingLlmAgent(),  # type: ignore[arg-type]
        system1=s1,
    )
    res = router.dispatch("move the page down further")
    assert res.route == "deterministic"
    assert res.payload is not None
    assert res.payload["via"] == "d1_system1"
    assert res.payload["intent"] == "scroll"


def test_system1_box_grounding_hits_and_abstains_cleanly() -> None:
    raw = np.zeros((400, 600, 3), dtype=np.uint8)
    snap = GazeROISnapshot(
        crop_x=100,
        crop_y=50,
        crop_w=600,
        crop_h=400,
        stereo_feat=None,
        raw_bgr=raw,
        som_png_bytes=b"",
        boxes=[],
        all_text_boxes=[],
    )
    evidence = Evidence(candidates=(), snapshots=(snap,), screen=(1440, 900), app="chrome")

    # Present target -> exact global coords from normalized crop box
    s1_hit = _FakeSystemOne(
        box_result=SystemOneBoxResult(
            box={"top": 0.25, "bottom": 0.50, "left": 0.50, "right": 0.75},
            found=0.99,
            confidence=0.96,
        )
    )
    grounding = LlmGrounding(model_name="unused", system1=s1_hit)
    ranked = resolve_targets(TargetRequest("click", "Save Changes"), (400.0, 250.0), evidence, llm=grounding)
    assert len(ranked) == 1
    assert ranked[0].center == (100 + 375, 50 + 150)
    assert ranked[0].score == 96.0

    # Absent target -> clean abstention (empty list)
    s1_miss = _FakeSystemOne(
        box_result=SystemOneBoxResult(box=None, found=0.12, confidence=0.0)
    )
    grounding_miss = LlmGrounding(model_name="unused", system1=s1_miss)
    ranked_miss = resolve_targets(
        TargetRequest("click", "Nonexistent Button"), (400.0, 250.0), evidence, llm=grounding_miss
    )
    assert ranked_miss == []


def test_targeting_service_uses_d1_select_ax_on_paraphrased_query() -> None:
    from dataclasses import dataclass
    from keyless.targeting.service import TargetingService
    from keyless.vision.ui_detector import GazeUIDetector

    @dataclass
    class _Node:
        node_id: str
        role: str
        name: str
        cx: int
        cy: int
        w: int
        h: int

    class _FakeAx:
        available = True

        def get_active_window_info(self) -> tuple[str, str]:
            return ("Google Chrome", "Dashboard")

        def scan_active_window(self, max_nodes: int = 160) -> list[_Node]:
            return [
                _Node("ax-1", "push button", "Back", 20, 96, 40, 34),
                _Node("ax-2", "push button", "Reload", 95, 96, 34, 34),
                _Node("ax-3", "push button", "New Tab", 1278, 53, 28, 41),
            ]

    class _FakeS1Select(_FakeSystemOne):
        def select_ax(
            self,
            query: str,
            candidates: list[tuple[str, str]],
            *,
            active_app: str = "",
            min_confidence: float = 0.72,
        ) -> tuple[str, float] | None:
            return ("ax-2", 0.91)

    svc = TargetingService(
        detector=GazeUIDetector(),
        dom_bridge=None,
        desktop_atspi=_FakeAx(),
        llm=LlmGrounding(model_name="unused", system1=_FakeS1Select()),
    )
    # "refresh the page" does not keyword-match "Reload" (>= 82), so d1 select_ax disambiguates it
    # without touching screencapture/OCR.
    ranked = svc.resolve(TargetRequest("click", "refresh the page"), (500.0, 400.0), has_live_gaze=False)
    assert len(ranked) == 1
    assert ranked[0].candidate.id == "ax-2"
    assert ranked[0].center == (95, 96)
    svc.close()


def test_open_youtube_routes_to_open_url() -> None:
    s1 = _FakeSystemOne(
        route_decision=SystemOneRouteDecision(
            is_command=0.97,
            intent="open_web",
            intent_confidence=0.95,
            target="YouTube",
        )
    )
    router = VoiceCommandRouter(
        DryRunPointerBackend(1440, 900),
        llm_agent=_ExplodingLlmAgent(),  # type: ignore[arg-type]
        system1=s1,
    )
    res = router.dispatch("Open YouTube")
    assert res.route == "open_url"
    assert res.detail == "Opened https://www.youtube.com"
    assert res.payload is not None
    assert res.payload["url"] == "https://www.youtube.com"


def test_fullscreen_commands_are_browser_goals_not_terminal_commands() -> None:
    from keyless.routing.browser_policy import BrowserVoicePolicy

    policy = BrowserVoicePolicy(object(), None, None, None)  # type: ignore[arg-type]
    for text in (
        "make the youtube video full screen",
        "put it on theater mode",
        "go fullscreen",
    ):
        assert policy._is_agent_goal(text, text, text, True), text
