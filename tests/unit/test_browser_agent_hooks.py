"""The hooks that make the agent self-correct without a smarter model.

Pinned here: a named open-goal is Googled in the user's browser (skipping the
ad) and its landing is verified; a new-tab goal searches in the new tab, not
the current one; a repeated failed action is rejected and bounded; a login wall
stops the run.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from keyless.browser import agent as agent_mod
from keyless.browser.agent import AgentAction, VoiceBrowserAgent
from keyless.browser.surface import PageObservation

VERGE_RESULTS = """URL: https://www.google.com/search?q=verge
Title: the verge - Google Search
Interactive Elements:
  [e1] link "The Verge - Ad www.verge.com"
  [e2] textbox "Search"
  [e12] link "The Verge - Breaking news, tech, science, art"
"""

YOUTUBE_RESULTS = """URL: https://www.google.com/search?q=youtube
Title: youtube - Google Search
Interactive Elements:
  [e1] link "YouTube - Ad"
  [e5] link "YouTube - Enjoy the videos and music you love"
"""

VERGE = """URL: https://www.theverge.com/
Title: The Verge
Interactive Elements:
  [e1] link "Tech"
"""

YOUTUBE = """URL: https://www.youtube.com/
Title: YouTube
Interactive Elements:
  [e1] link "Trending"
"""

COCOMELON_RESULTS = """URL: https://www.youtube.com/results?search_query=cocoa+melon
Title: cocoa melon - YouTube
Interactive Elements:
  [e1] a "Home"
  [e2] a "Shorts"
  [e9] a "Cocomelon - Nursery Rhymes | Kids Songs"
  [e10] a "Cocomelon - Wheels on the Bus"
  [e13] a "Nick Eh 30 Plays GTA 6 for the First Time"
  [e17] a "Defunctland - The Absolute Debacle of Person of the Century"
"""

BLANK = """URL: about:blank
Title: New Tab
Interactive Elements:
  [e1] textbox "Search Google or type a URL"
"""


class Surface:
    """Minimal BrowserSurface: the URL decides which manifest observe() returns."""

    def __init__(self, click_result: str = "Clicked [e12]") -> None:
        self.url = "about:blank"
        self.navigated: list[str] = []
        self.clicks: list[str] = []
        self.keys: list[str] = []
        self.theater = False
        self.fullscreen = False
        self.click_result = click_result

    async def start(self) -> None:
        return None

    async def observe(self) -> PageObservation:
        url = self.url
        if "google.com/search" in url:
            if "youtube" in url:
                manifest, title = YOUTUBE_RESULTS, "youtube - Google Search"
            else:
                manifest, title = VERGE_RESULTS, "the verge - Google Search"
        elif "youtube.com/results" in url:
            manifest, title = COCOMELON_RESULTS, "cocoa melon - YouTube"
        elif "watch?v=" in url:
            theater = "Default view (t)" if self.theater else "Theater mode (t)"
            full = "Exit full screen (f)" if self.fullscreen else "Full screen (f)"
            manifest = (
                f'URL: {url}\nTitle: Video\nInteractive Elements:\n'
                f'  [e1] a "Trending"\n  [e81] button "{theater}"\n  [e82] button "{full}"'
            )
            title = "Video"
        elif "youtube" in url:
            manifest, title = YOUTUBE, "YouTube"
        elif "theverge" in url:
            manifest, title = VERGE, "The Verge"
        else:
            manifest, title = BLANK, "New Tab"
        return PageObservation(url=url, title=title, tabs=[title], manifest=manifest,
                               text_excerpt="")

    async def navigate(self, url: str) -> str:
        self.navigated.append(url)
        self.url = url
        return f"Navigated to {url}"

    async def new_tab(self, url: str = "") -> str:
        self.navigated.append("NEWTAB " + url)
        self.url = url or "about:blank"
        return "Opened new tab"

    async def scroll(self, direction: str = "down", amount: int = 600) -> str:
        return f"Scrolled {direction}"

    async def go_back(self) -> str:
        return "back"

    async def press_key(self, key: str) -> str:
        self.keys.append(key)
        return f"Pressed {key}"

    async def click_ref(self, ref: str, fallback_text: str = "") -> str:
        self.clicks.append(ref)
        if ref == "e81":
            self.theater = True
        elif ref == "e82":
            self.fullscreen = True
        elif ref == "e17":
            self.url = "https://www.youtube.com/watch?v=defunct"
        elif ref == "e13":
            self.url = "https://www.youtube.com/watch?v=nick"
        elif ref == "e9":
            self.url = "https://www.youtube.com/watch?v=abc"
        elif ref == "e5":
            self.url = "https://www.youtube.com/"
        elif "google" in self.url:
            self.url = "https://www.theverge.com/"
        return self.click_result


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    async def ok(url: str, name: str) -> str:
        return ""

    async def resolvable(url: str) -> str:
        return ""

    monkeypatch.setattr(agent_mod.site_check, "mismatch", ok)
    monkeypatch.setattr(agent_mod, "_unresolvable_host", resolvable)


def _planner(action: AgentAction):
    async def plan(_system, _prompt, _image):
        return action

    return plan


def _sequence(*actions: AgentAction):
    queue = list(actions)

    async def plan(_system, _prompt, _image):
        return queue.pop(0) if len(queue) > 1 else queue[0]

    return plan


def test_open_goal_is_googled_ad_free_and_the_landing_is_verified():
    surface = Surface()
    agent = VoiceBrowserAgent(session=surface, planner=_planner(AgentAction(tool="done")),
                              run_log=None)
    final = asyncio.run(agent.run_goal("open the verge"))
    assert any("google.com/search" in target for target in surface.navigated)
    assert surface.clicks == ["e12"]           # organic result, never the ad (e1)
    assert "theverge.com" in final             # landing confirmed, not the search page


def test_new_tab_goal_googles_in_the_new_tab_not_the_current_one():
    surface = Surface()
    agent = VoiceBrowserAgent(session=surface, planner=_planner(AgentAction(tool="done")),
                              run_log=None)
    final = asyncio.run(agent.run_goal("open youtube in a new tab"))
    assert any(t.startswith("NEWTAB") and "google.com/search" in t for t in surface.navigated)
    assert not any("google.com" in t and not t.startswith("NEWTAB") for t in surface.navigated)
    assert surface.clicks == ["e5"]
    assert "youtube.com" in final


def test_google_block_asks_the_user_instead_of_calling_the_model():
    class BlockedSurface(Surface):
        async def observe(self) -> PageObservation:
            manifest = 'link "Our systems have detected unusual traffic"'
            return PageObservation(url="https://www.google.com/sorry/index?continue=x",
                                   title="https://www.google.com/search?q=verge", tabs=[],
                                   manifest=manifest, text_excerpt="")

    surface = BlockedSurface()
    planner = _planner(AgentAction(tool="done"))
    agent = VoiceBrowserAgent(session=surface, planner=planner, run_log=None)
    final = asyncio.run(agent.run_goal("open the verge"))
    assert "captcha" in final.lower()
    assert surface.clicks == []


def test_open_goal_with_no_matching_result_asks_instead_of_clicking():
    class NoMatchSurface(Surface):
        async def observe(self) -> PageObservation:
            if "google.com/search" in self.url:
                manifest = 'Interactive Elements:\n  [e1] a "Pizza"\n  [e2] a "Weather"'
                return PageObservation(url=self.url, title="x - Google Search", tabs=[],
                                       manifest=manifest, text_excerpt="")
            return await super().observe()

    surface = NoMatchSurface()
    planner = _planner(AgentAction(tool="click", ref="e1"))
    agent = VoiceBrowserAgent(session=surface, planner=planner, run_log=None)
    final = asyncio.run(agent.run_goal("open the verge"))
    assert "couldn't find" in final.lower()
    assert surface.clicks == []


def test_navigate_that_does_not_load_is_rejected_by_the_hook():
    class IgnoringSurface(Surface):
        async def navigate(self, url: str) -> str:
            self.navigated.append(url)          # acked, but the tab never moved
            return f"Navigated to {url}"

    surface = IgnoringSurface()
    planner = _planner(AgentAction(tool="navigate", url="https://bunjs.org"))
    agent = VoiceBrowserAgent(session=surface, planner=planner, max_steps=6, run_log=None)
    final = asyncio.run(agent.run_goal("check the bunjs website"))
    assert final == "Stopped repeating the same browser action."
    assert surface.navigated == ["https://bunjs.org"]


def test_dead_domain_on_a_multi_step_goal_is_reported_not_searched(monkeypatch):
    async def dead(url: str) -> str:
        return "bunjs.org" if "bunjs.org" in url else ""

    monkeypatch.setattr(agent_mod, "_unresolvable_host", dead)
    surface = Surface()
    planner = _sequence(
        AgentAction(tool="navigate", url="https://bunjs.org"),
        AgentAction(tool="done", text="That domain does not exist."),
    )
    agent = VoiceBrowserAgent(session=surface, planner=planner, max_steps=4, run_log=None)
    final = asyncio.run(agent.run_goal("check the bunjs website"))
    assert final == "That domain does not exist."
    assert not any("google.com/search" in target for target in surface.navigated)


def test_done_on_a_search_page_is_rejected_once():
    surface = Surface()
    surface.url = "https://www.google.com/search?q=bunjs"
    calls = {"n": 0}

    async def plan(_system, _prompt, _image):
        calls["n"] += 1
        return AgentAction(tool="done", text="The page is open.")

    agent = VoiceBrowserAgent(session=surface, planner=plan, max_steps=4, run_log=None)
    final = asyncio.run(agent.run_goal("check the bunjs website"))
    assert final == "The page is open."
    assert calls["n"] == 2


def test_repeated_failed_action_is_rejected_and_bounded():
    surface = Surface(click_result="click e1 -> failed: stale_ref")
    planner = _planner(AgentAction(tool="click", ref="e1"))
    agent = VoiceBrowserAgent(session=surface, planner=planner, max_steps=6, run_log=None)
    final = asyncio.run(agent.run_goal("click the login button"))
    assert final == "Stopped repeating the same browser action."
    assert surface.clicks == ["e1"]            # attempted once, then rejected by the hook


def test_dead_end_stops_instead_of_clicking_a_login_wall():
    class LoginSurface(Surface):
        async def observe(self) -> PageObservation:
            manifest = ('URL: https://example.com/reports\nTitle: Sign in to continue\n'
                        'Interactive Elements:\n  [e1] textbox "Email"\n'
                        '  [e2] textbox "Password"\n  [e3] button "Sign in"')
            return PageObservation(url=self.url, title="Sign in to continue", tabs=[],
                                   manifest=manifest, text_excerpt="")

    surface = LoginSurface()
    agent = VoiceBrowserAgent(session=surface, planner=_planner(AgentAction(tool="click", ref="e3")),
                              run_log=None)
    final = asyncio.run(agent.run_goal("download the report"))
    assert "sign in" in final.lower()
    assert surface.clicks == []


def test_steer_adds_the_follow_up_to_the_running_goal():
    class SteerPlanner:
        def __init__(self) -> None:
            self.prompts: list[str] = []
            self.agent: VoiceBrowserAgent | None = None

        async def __call__(self, _system, prompt, _image):
            self.prompts.append(prompt)
            if len(self.prompts) == 1:
                assert self.agent is not None
                assert self.agent.steer("unsubscribe from Veritasium")
                return AgentAction(tool="scroll")
            return AgentAction(tool="done", text="Unsubscribed.")

    planner = SteerPlanner()
    agent = VoiceBrowserAgent(session=Surface(), planner=planner, max_steps=4, run_log=None)
    planner.agent = agent
    final = asyncio.run(agent.run_goal("check the verge"))
    assert final == "Unsubscribed."
    assert "User additions: unsubscribe from Veritasium" in planner.prompts[1]


def test_steer_when_idle_is_a_no_op():
    agent = VoiceBrowserAgent(session=Surface(), planner=_planner(AgentAction(tool="done")),
                              run_log=None)
    assert agent.steer("unsubscribe from Veritasium") is False


def test_play_on_youtube_searches_youtube_and_clicks_a_video():
    calls = {"n": 0}

    async def plan(_system, _prompt, _image):
        calls["n"] += 1
        return AgentAction(tool="done", text="planner should not run")

    surface = Surface()
    agent = VoiceBrowserAgent(session=surface, planner=plan, max_steps=4, run_log=None)
    final = asyncio.run(agent.run_goal("open youtube and play cocoa melon"))
    assert calls["n"] == 0
    assert surface.navigated[0].startswith("https://www.youtube.com/results?search_query=cocoa+melon")
    assert surface.clicks == ["e9"]
    assert final.startswith("Playing Cocomelon")


def test_search_web_that_names_youtube_is_sent_to_youtube():
    surface = Surface()
    planner = _planner(AgentAction(tool="search_web", text="YouTube Cocomelon"))
    agent = VoiceBrowserAgent(session=surface, planner=planner, max_steps=4, run_log=None)
    asyncio.run(agent.run_goal("check youtube cocomelon"))
    assert any("youtube.com/results" in target for target in surface.navigated)
    assert not any("google.com/search" in target for target in surface.navigated)


def test_repeated_search_is_rejected_and_bounded():
    surface = Surface()
    planner = _planner(AgentAction(tool="search_web", text="cats"))
    agent = VoiceBrowserAgent(session=surface, planner=planner, max_steps=6, run_log=None)
    final = asyncio.run(agent.run_goal("check cats"))
    assert final == "Stopped repeating the same browser action."
    assert len(surface.navigated) == 1


def test_harness_feedback_is_logged_and_the_run_continues(tmp_path):
    prompts: list[str] = []
    actions = [
        AgentAction(tool="harness_feedback", feedback_kind="missing_info", text="No search box."),
        AgentAction(tool="done", text="ok"),
    ]

    async def plan(_system, prompt, _image):
        prompts.append(prompt)
        return actions.pop(0) if len(actions) > 1 else actions[0]

    agent = VoiceBrowserAgent(session=Surface(), planner=plan, run_log=None,
                              feedback_log=tmp_path / "feedback.jsonl")
    final = asyncio.run(agent.run_goal("check the verge"))
    assert final == "ok"
    rows = [json.loads(line) for line in (tmp_path / "feedback.jsonl").read_text().splitlines()]
    assert rows[0]["kind"] == "missing_info"
    assert "search box" in rows[0]["text"]
    assert "harness_feedback" in prompts[1]


def test_harness_feedback_is_bounded(tmp_path):
    async def plan(_system, _prompt, _image):
        return AgentAction(tool="harness_feedback", text="I need the element list.")

    agent = VoiceBrowserAgent(session=Surface(), planner=plan, max_steps=6, run_log=None,
                              feedback_log=tmp_path / "feedback.jsonl")
    final = asyncio.run(agent.run_goal("check the verge"))
    assert final == "I need the element list."
    rows = (tmp_path / "feedback.jsonl").read_text().splitlines()
    assert len(rows) == 2


def test_play_and_theater_are_deterministic():
    calls = {"n": 0}

    async def plan(_system, _prompt, _image):
        calls["n"] += 1
        return AgentAction(tool="done", text="planner should not run")

    surface = Surface()
    agent = VoiceBrowserAgent(session=surface, planner=plan, max_steps=4, run_log=None)
    final = asyncio.run(agent.run_goal(
        "play a Nick Eh 30 video of him playing GTA 6 and watch it in theatre mode on YouTube"))
    assert calls["n"] == 0
    assert surface.navigated[0].startswith(
        "https://www.youtube.com/results?search_query=Nick+Eh+30+GTA+6")
    assert surface.clicks == ["e13", "e81"]
    assert surface.keys == []
    assert "in theater mode" in final


def test_checkpoint_and_catalog_appear_in_the_next_prompt():
    prompts: list[str] = []
    actions = [AgentAction(tool="scroll"), AgentAction(tool="done", text="ok")]

    async def plan(_system, prompt, _image):
        prompts.append(prompt)
        return actions.pop(0) if len(actions) > 1 else actions[0]

    agent = VoiceBrowserAgent(session=Surface(), planner=plan, run_log=None)
    asyncio.run(agent.run_goal("check the verge"))
    assert "youtube-play (" in prompts[0]
    assert "Done: scroll" in prompts[1]


def test_read_skill_loads_the_playbook_into_history():
    prompts: list[str] = []
    actions = [AgentAction(tool="read_skill", text="youtube-play"),
               AgentAction(tool="done", text="ok")]

    async def plan(_system, prompt, _image):
        prompts.append(prompt)
        return actions.pop(0) if len(actions) > 1 else actions[0]

    agent = VoiceBrowserAgent(session=Surface(), planner=plan, run_log=None)
    asyncio.run(agent.run_goal("check the verge"))
    assert "theater mode" in prompts[1]


def test_fullscreen_uses_the_player_button_and_confirms():
    calls = {"n": 0}

    async def plan(_system, _prompt, _image):
        calls["n"] += 1
        return AgentAction(tool="done", text="planner should not run")

    surface = Surface()
    agent = VoiceBrowserAgent(session=surface, planner=plan, max_steps=4, run_log=None)
    final = asyncio.run(agent.run_goal(
        "play the latest defunct land video and put it on full screen."))
    assert calls["n"] == 0
    assert surface.clicks == ["e17", "e82"]
    assert "in full screen" in final


def test_fullscreen_alone_clicks_the_player_button():
    surface = Surface()
    surface.url = "https://www.youtube.com/watch?v=abc"

    async def plan(_system, _prompt, _image):
        return AgentAction(tool="done", text="planner should not run")

    agent = VoiceBrowserAgent(session=surface, planner=plan, run_log=None)
    final = asyncio.run(agent.run_goal("make the YouTube video full screen."))
    assert surface.clicks == ["e82"]
    assert "in full screen" in final
