"""Contract tests for the deterministic browser skills and hooks.

These pin the behaviours the experiments selected: ads never selected, names
resolved by the user's own Google, failures classified, blocked pages stopped.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from keyless.browser.agent_prompt import site_name
from keyless.browser.skills import (
    action_sig,
    candidate_titles,
    classify,
    curate,
    dead_end,
    landed,
    pick_result,
    recovery_options,
    is_search_page,
    search_blocked,
    site_search_url,
    split_open_goals,
    wants_search,
)

GOOGLE_PAGE = """URL: https://www.google.com/search?q=the+verge
Title: the verge - Google Search
Interactive Elements:
  [e1] link "The Verge - Ad www.verge.com"
  [e2] textbox "Search"
  [e12] link "The Verge - Breaking news, tech, science, art"
  [e13] link "The Verge Apartments - Downtown Living"
"""


def test_curate_drops_ads_and_caps_elements():
    page = "\n".join(
        ["URL: https://x.test", "Title: X", "Interactive Elements:"]
        + ['[e1] link "Sponsored result"']
        + [f'[e{i}] link "Story {i}"' for i in range(2, 80)]
    )
    curated = curate(page, limit=10)
    assert "Sponsored" not in curated
    assert curated.count("[e") == 10
    assert curated.startswith("URL: https://x.test")


def test_pick_result_skips_the_ad_and_takes_the_first_matching_organic_result():
    ref, label, found = pick_result(GOOGLE_PAGE, "the verge")
    assert (ref, found) == ("e12", True)
    assert "Breaking news" in label


def test_pick_result_accepts_the_extension_tag_role():
    page = """Interactive Elements:
  [e1] a "The Verge - Ad www.verge.com"
  [e2] a "The Verge - Breaking news, tech, science, art"
"""
    assert pick_result(page, "the verge")[0] == "e2"


def test_pick_result_uses_google_order_not_the_model():
    page = """Interactive Elements:
  [e1] link "GitHub: Let’s build from here"
  [e2] link "GitHub - Wikipedia"
  [e3] link "Gist"
"""
    assert pick_result(page, "github")[0] == "e1"


def test_pick_result_defers_to_the_model_when_nothing_matches():
    page = 'Interactive Elements:\n  [e1] link "Best pizza in SF"\n  [e2] link "Weather"'
    assert pick_result(page, "the verge") == ("", "", False)
    assert candidate_titles(page) == ["Best pizza in SF", "Weather"]


def test_site_search_url_uses_a_known_domain_and_googles_everything_else():
    assert site_search_url("youtube.com", "gta 6 trailer").endswith("search_query=gta+6+trailer")
    fallback = site_search_url("youtube", "gta 6 trailer")
    assert "google.com/search" in fallback and "youtube" in fallback


def test_classify_taxonomy():
    assert classify("failed: domain does not exist") == "dns"
    assert classify("verge.com has an invalid certificate") == "wrong_site"
    assert classify("not_found: e7") == "not_found"
    assert classify("Clicked [e3]") == ""


def test_recovery_options_put_the_measured_winner_first_and_drop_tried():
    options = recovery_options("dns", ["search_web"])
    assert options and not any(o.startswith("search_web") for o in options)
    assert recovery_options("dns", [])[0].startswith("search_web")


def test_dead_end_sign_in_is_suppressed_for_auth_goals():
    page = 'Interactive Elements:\n  [e1] textbox "Email"\n  [e2] textbox "Password"\n  [e3] button "Sign in"'
    assert dead_end("Sign in to continue", page, "download the report") == "sign_in"
    assert dead_end("Sign in to continue", page, "sign in to github") == ""


def test_dead_end_ignores_a_logged_in_settings_page():
    page = ('Interactive Elements:\n  [e1] textbox "Password"\n  [e2] button "Save"\n'
            '  [e3] button "Sign out"')
    assert dead_end("Account settings", page, "turn off email notifications") == ""


def test_dead_end_out_of_stock_only_for_buy_goals():
    page = 'Interactive Elements:\n  [e9] button "Add to Cart" (disabled)\nOut of stock'
    assert dead_end("Product", page, "add this to cart") == "out_of_stock"
    assert dead_end("Product", page, "read the reviews") == ""


def test_site_name_drops_trailing_instructions():
    assert site_name("go to uOZone by clicking on the drop down") == "uOZone"
    assert site_name("go to the University of Ottawa's website") == "University of Ottawa"
    assert site_name("go to the verge in a new tab") == "verge"


def test_split_open_goals_only_when_every_clause_opens_a_site():
    assert split_open_goals("go to the University of Ottawa's website and go to a UOZone") == [
        "go to the University of Ottawa's website",
        "go to a UOZone",
    ]
    assert split_open_goals("open github and star the repo") == []
    assert split_open_goals("open the verge") == []


def test_landed_rejects_a_search_page():
    obs = SimpleNamespace(url="https://www.google.com/search?q=YouTube",
                          title="YouTube - Google Search")
    assert not landed(obs, "open youtube")


def test_landed_matches_host_or_title():
    obs = SimpleNamespace(url="https://www.theverge.com/", title="The Verge")
    assert landed(obs, "open the verge")
    miss = SimpleNamespace(url="https://example.com/", title="Something else")
    assert not landed(miss, "open the verge")


def test_search_blocked_is_detected_before_any_click():
    sorry = SimpleNamespace(url="https://www.google.com/sorry/index?continue=x",
                            title="https://www.google.com/search?q=code",
                            manifest='link "Our systems have detected unusual traffic"')
    assert search_blocked(sorry) == "captcha"
    consent = SimpleNamespace(url="https://consent.google.com/ml", title="Before you continue",
                              manifest="")
    assert search_blocked(consent) == "consent"
    ok = SimpleNamespace(url="https://www.google.com/search?q=x", title="x - Google Search",
                         manifest='[e1] link "X"')
    assert search_blocked(ok) == ""


def test_action_sig_is_stable_across_fields():
    a = SimpleNamespace(tool="click", ref="e12", key="", url="", text="")
    assert action_sig(a) == "click:e12"


def test_search_page_detection_and_intent():
    assert is_search_page("https://www.google.com/search?q=x")
    assert not is_search_page("https://example.com/search?q=x")
    assert wants_search("search for cats")
    assert not wants_search("open the docs")
