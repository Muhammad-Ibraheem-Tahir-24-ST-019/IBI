"""Deterministic fast-path router: common commands must avoid the LLM entirely."""

from __future__ import annotations

import pytest

from ibi.core.router import DEFAULT_ROUTER, Router


@pytest.mark.parametrize(
    ("text", "tool", "args"),
    [
        ("what time is it?", "time_now", {}),
        ("What's the date?", "time_now", {}),
        ("hey ibi, what time is it", "time_now", {}),
        ("tell me the time", "time_now", {}),
        ("check battery status", "system_info", {}),
        ("how much ram do I have", "system_info", {}),
        ("show my reminders", "reminders_list", {}),
        ("remind me to buy milk", "reminders_add", {"text": "buy milk"}),
        ("remind me to call mom at 7pm", "reminders_add", {"text": "call mom", "due": "7pm"}),
        ("remind me to stretch in 10 minutes", "reminders_add", {"text": "stretch", "due": "in 10 minutes"}),
        ("Remind me in 10 minutes to take a break", "reminders_add", {"text": "take a break", "due": "in 10 minutes"}),
        ("remind me at 7pm to call mom", "reminders_add", {"text": "call mom", "due": "at 7pm"}),
        ("remind me tomorrow to water the plants", "reminders_add", {"text": "water the plants", "due": "tomorrow"}),
        ("search my documents for project deadline", "docs_search", {"query": "project deadline"}),
        ("find in my notes for budget", "docs_search", {"query": "budget"}),
        ("what's the weather in London", "weather_get", {"city": "London"}),
        ("what's the weather", "weather_get", {"city": ""}),
        ("take a screenshot", "desktop_screenshot", {}),
        ("take a screenshot!", "desktop_screenshot", {}),
        ("Take a screenshot of my screen", "desktop_screenshot", {}),
        ("capture a screenshot of the screen", "desktop_screenshot", {}),
        ("increase the volume", "desktop_volume", {"action": "up"}),
        ("lower the volume", "desktop_volume", {"action": "down"}),
        ("mute", "desktop_volume", {"action": "mute"}),
        ("turn the brightness up", "desktop_brightness", {"action": "up"}),
        ("dim the screen", "desktop_brightness", {"action": "down"}),
        ("play music", "desktop_media", {"action": "play"}),
        ("next song", "desktop_media", {"action": "next"}),
        ("pause the video", "desktop_media", {"action": "pause"}),
        ("open youtube", "web_open", {"url": "https://www.youtube.com"}),
        ("play lofi beats on youtube", "web_open", {"url": "https://www.youtube.com/results?search_query=lofi%20beats"}),
        ("search the web for python asyncio", "web_search", {"query": "python asyncio"}),
        ("open notepad", "desktop_open_app", {"name": "notepad"}),
        ("open https://example.com", "web_open", {"url": "https://example.com"}),
        ("type hello world", "desktop_type_text", {"text": "hello world"}),
    ],
)
def test_routes_match(text, tool, args):
    route = DEFAULT_ROUTER.route(text)
    assert route is not None, f"expected a router match for {text!r}"
    assert route.tool == tool
    assert route.args == args
    assert route.rule


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        "hello",
        "explain quantum computing",
        "write a poem about rain",
        "why is the sky blue?",
        "open the file report.txt",
        "open the folder documents",
        "what is the weather app I should install",  # excluded words
        "remind me",  # no body
        "x" * 600,
    ],
)
def test_non_routes_return_none(text):
    assert DEFAULT_ROUTER.route(text) is None


def test_unavailable_tool_is_not_routed():
    router = Router(available=lambda name: name != "time_now")
    assert router.route("what time is it?") is None
    route = router.route("take a screenshot")
    assert route is not None and route.tool == "desktop_screenshot"


def test_youtube_query_is_url_encoded():
    route = DEFAULT_ROUTER.route("play c++ & python on youtube")
    assert route is not None
    assert "search_query=c%2B%2B%20%26%20python" in route.args["url"]
