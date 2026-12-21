"""Offline browser routing and foreground UI Automation tests."""
import asyncio
import unittest
from unittest.mock import patch, Mock

from app.services.skydive_browser import (parse_browser, choose_link, repository_link,
                                          safe_destination, parse_youtube_play, choose_youtube_video)


def control(name, y, role="hyperlink", **extra):
    return dict(name=name, source="foreground", control_type=role, norm_x=350, norm_y=y, **extra)


class RoutingTests(unittest.TestCase):
    def test_sites(self):
        for text, url in (
            ("open Chrome and open Gemini", "https://gemini.google.com/"),
            ("open a new tab for ChatGPT", "https://chatgpt.com/"),
            ("open edge and then search for rain", "https://www.google.com/search?q=rain"),
            ("Hey Skydive, could you please take me to Chat GPT?", "https://chatgpt.com/"),
            ("Google Drive", "https://drive.google.com/"),
            ("open GitHub and go to my repositories", "https://github.com/repos"),
            ("open my repo called demo on GitHub", "https://github.com/repos?q=demo"),
            ("open GitHub repo owner slash project", "https://github.com/owner/project"),
            ("visit example dot org", "https://example.org"),
            ("find bird songs on You Tube", "https://www.youtube.com/results?search_query=bird+songs"),
            ("Chat GPT", "https://chatgpt.com/"),
            ("open Gemini", "https://gemini.google.com/"),
            ("X", "https://x.com/"),
            ("Open Twitter in Chrome", "https://x.com/"),
            ("open chrome and search for chatgpt", "https://chatgpt.com/"),
            ("open the YouTube website", "https://www.youtube.com/"),
            ("go to github.com/A/B", "https://github.com/A/B"),
            ("open a new tab in Edge and visit example.org", "https://example.org"),
            ("open my GitHub repository", "https://github.com/repos"),
            ("open my git hub repos", "https://github.com/repos"),
            ("open my GitHub repository windows-skydive", "https://github.com/repos?q=windows-skydive"),
            ("open my GitHub repositories and search for my project", "https://github.com/repos?q=my+project"),
            ("open GitHub repository Chandan-14r/windows-skydive", "https://github.com/Chandan-14r/windows-skydive"),
            ("open GitHub and search for my project", "https://github.com/search?type=repositories&q=my+project"),
            ("search on YouTube for C++", "https://www.youtube.com/results?search_query=C%2B%2B"),
            ("search for C++ tutorials on YouTube", "https://www.youtube.com/results?search_query=C%2B%2B+tutorials"),
            ("search for Gemini news in a new tab", "https://www.google.com/search?q=Gemini+news"),
            ("look up x + y", "https://www.google.com/search?q=x+%2B+y"),
        ):
            with self.subTest(text=text):
                self.assertEqual(parse_browser(text)["url"], url)

    def test_leave_local_and_unsupported_commands_alone(self):
        for goal in ("open notepad", "open notes.txt", "open downloads", "search for Mom in WhatsApp",
                     "search for hello on this page", "open chrome and type hello",
                     "open chatgpt and send a message", "search for quotes and click save",
                     "click the X button in the search bar", "click cancel", "open file:///a"):
            with self.subTest(goal=goal):
                self.assertIsNone(parse_browser(goal))

    def test_followup(self):
        result = parse_browser("search for music on youtube and click the first result")
        self.assertEqual(result["search_term"], "music")
        self.assertEqual(result["follow"], "first result")
        for goal, label in (("click on the 2nd link", "2nd link"), ("go to the next page", "next page"),
                           ("click the Python link", "Python"), ("open the first website", "first website")):
            self.assertEqual(parse_browser(goal), {"kind": "browser_link", "label": label})

    def test_voice_followup(self):
        self.assertEqual(parse_browser("the second one")["label"], "second result")
        self.assertEqual(parse_browser("click result number three")["label"], "3 result")
        self.assertEqual(parse_browser("go to the previous page")["label"], "previous page")

    def test_youtube_play_intent_and_visible_video(self):
        for command in ("play what you are seeing in the youtube to click on it",
                        "play this video", "click on the video i am seeing on youtube",
                        "play what you see on You Tube"):
            self.assertEqual(parse_youtube_play(command)["kind"], "youtube_play")
        self.assertIsNone(parse_youtube_play("play pause"))
        first = control("First video", 300, href="https://www.youtube.com/watch?v=abc")
        second = control("Second video", 420, href="https://www.youtube.com/watch?v=xyz")
        items = [control("YouTube", 40, "tab"),
                 control("Search", 130, href="https://www.youtube.com/results?search_query=x"),
                 first, second]
        self.assertEqual(choose_youtube_video(items), first)
        self.assertEqual(choose_youtube_video(items, "second"), second)
        self.assertIsNone(choose_youtube_video(items, "", "missing"))
        self.assertIsNone(choose_youtube_video([control("Fake video", 300, href="https://evil.com/watch?v=abc")]))

    def test_youtube_grid_deduplicates_title_and_thumbnail(self):
        left = control("First thumbnail", 290, norm_bounds=[120, 170, 310, 410],
                       href="https://www.youtube.com/watch?v=one&t=3")
        title = dict(left, name="First official video", norm_y=435, norm_bounds=[120, 415, 310, 455],
                     href="https://www.youtube.com/watch?v=one")
        right = dict(left, name="Second", norm_x=620, norm_y=255, norm_bounds=[420, 167, 820, 343],
                     href="https://www.youtube.com/watch?v=two")
        items = [right, title, left]
        self.assertEqual(choose_youtube_video(items, "first"), left)
        self.assertEqual(choose_youtube_video(items, "second"), right)
        self.assertIsNone(choose_youtube_video(items, "third"))
        self.assertEqual(choose_youtube_video(items, "", "official"), title)

    def test_repository_selection(self):
        first = control("alice / Windows Skydive", 300, href="https://github.com/alice/windows-skydive")
        second = control("bob / Windows Skydive", 400, href="https://github.com/bob/windows-skydive")
        self.assertEqual(repository_link([first], "windows-skydive"), first)
        self.assertIsNone(repository_link([first, second], "windows-skydive"))
        self.assertIsNone(repository_link([dict(first, href="https://example.org/a/windows-skydive")], "windows-skydive"))

    def test_link_destinations(self):
        for url in ("javascript:open()", "https://user:pass@github.com", "file:///tmp", "https://a:99999", "https://"):
            self.assertFalse(safe_destination(url))
        first = control("Python", 300, href="https://python.org/")
        second = control("Tutorial", 410, href="https://docs.python.org/")
        items = [control("Go to Google Home", 80), control("More options", 90, href="https://www.google.com/search?q=X"),
                 control("Bad", 111, href="javascript:open()"), first, dict(first, norm_y=320), second]
        self.assertEqual(choose_link(items, "first result", search_page=True), first)
        self.assertEqual(choose_link(items, "second result", search_page=True), second)

    def test_results(self):
        items = [control("Python", 42, "tab"), control("Python", 110, "edit"), control("All", 142),
                 control("Images", 143), control("Python tutorial", 512), control("Python", 240),
                 control("Next", 888), control("Hidden", 155, enabled=False)]
        for label, name in [("first result", "Python"), ("2nd link", "Python tutorial"),
                            ("Python", "Python"), ("tutorial", "Python tutorial"), ("next page", "Next")]:
            self.assertEqual(choose_link(items, label, search_page=True)["name"], name)
        for label in ("fourth result", "0th result", "missing", "Hidden"):
            self.assertIsNone(choose_link(items, label, search_page=True))
        self.assertIsNone(choose_link(items + [control("Another tutorial", 710)], "tutorial", search_page=True))


class DesktopTests(unittest.TestCase):
    def setUp(self):
        from app.services import skydive_engine as engine
        self.e = engine
        self.runtime = engine.ActiveSessionRuntime("browser-test", None)
        self.runtime.abort_flag.wait = Mock(return_value=False)
        self.win = self.enterContext(patch.object(engine, "skydive_win32"))
        self.scan = self.enterContext(patch.object(engine, "capture_uia_controls_sync"))
        self.enterContext(patch.object(engine, "_async_abortable_sleep", return_value=False))
        self.fg = {"hwnd": 123, "process_name": "chrome.exe", "title": "Windows Skydive \u2014 Open-Source Windows Desktop Autopilot"}
        self.result = dict(self.fg, title="Python - Google Search")
        self.url = "https://chatgpt.com/"

    def test_router(self):
        for command in ("please open my github repository", "open ChatGPT", "Gemini", "X",
                        "search for Python and click the first result"):
            self.assertEqual(self.e._parse_fast_path_intent(command)["kind"], "browser_search")
        self.assertEqual(self.e._parse_fast_path_intent("click on the second link")["kind"], "browser_link")
        self.assertEqual(self.e._parse_fast_path_intent("click the X button in the search bar")["kind"], "search_clear_x")
        self.assertEqual(self.e._parse_fast_path_intent("play what you are seeing in the youtube to click on it")["kind"], "youtube_play")
        self.win.get_foreground_window_info.return_value = dict(self.fg, title="YouTube")
        for command in ("click the second video on the YouTube page", "Click on the second video on YouTube",
                        "click the second video on the screen", "play video number two", "tap the second one"):
            self.assertEqual(self.e._parse_fast_path_intent(command),
                             {"kind": "youtube_play", "ordinal": "second", "title": ""})

    def test_youtube_play_clicks_current_tab_without_opening_url(self):
        youtube = dict(self.fg, title="Search results - YouTube")
        self.win.get_foreground_window_info.return_value = youtube
        video = control("First video", 330, href="https://www.youtube.com/watch?v=abc")
        self.scan.return_value = [video]
        with patch.object(self.e, "_open_browser_tab") as launch:
            hit = asyncio.run(self.e._play_visible_youtube_video(self.runtime, "first", "", 1920, 1080))
        self.assertEqual(hit["name"], "First video")
        self.assertNotIn("href", hit)
        self.scan.assert_called_once()
        self.e._async_abortable_sleep.assert_not_called()
        self.win.click_mouse.assert_called_once_with(672, 356, "left", 1, 0.0)
        launch.assert_not_called()
        self.win.send_hotkey.assert_not_called()
        self.win.key_down.assert_not_called()

    def test_video_click_stops_if_window_changed(self):
        self.win.get_foreground_window_info.side_effect = [dict(self.fg, title="YouTube"), self.fg]
        self.scan.return_value = [control("First", 330, href="https://www.youtube.com/watch?v=abc")]
        self.assertIsNone(asyncio.run(self.e._play_visible_youtube_video(self.runtime, "first", "", 1920, 1080)))
        self.win.click_mouse.assert_not_called()

    def test_youtube_play_rejects_dashboard_and_ambiguous_title(self):
        self.win.get_foreground_window_info.return_value = self.fg
        self.assertIsNone(asyncio.run(self.e._play_visible_youtube_video(self.runtime, "first", "", 1920, 1080)))
        self.win.get_foreground_window_info.return_value = dict(self.fg, title="Search - YouTube")
        self.scan.return_value = [control("Demo One", 300, href="https://www.youtube.com/watch?v=a"),
                                  control("Demo Two", 400, href="https://www.youtube.com/watch?v=b")]
        self.assertIsNone(asyncio.run(self.e._play_visible_youtube_video(self.runtime, "", "Demo", 1920, 1080)))
        self.win.click_mouse.assert_not_called()

    def test_tab_before_input(self):
        new = dict(self.fg, title="New Tab - Google Chrome")
        self.win.get_foreground_window_info.side_effect = [self.fg, new, new]
        self.scan.return_value = [control("Address and search bar", 42, "edit", focused=True, editable=True)]
        self.e._open_browser_tab("chrome.exe", self.url, self.fg, self.runtime)
        self.win.send_hotkey.assert_called_once_with(["ctrl", "t"])
        self.win.send_unicode_text.assert_called_once_with(self.url, press_enter=True, clear_before=True, abort_flag=self.runtime.abort_flag)
        self.win.launch_target.assert_not_called()

    def test_no_typing_after_focus_change(self):
        self.win.get_foreground_window_info.side_effect = [self.fg, dict(self.fg, hwnd=567)]
        self.e._open_browser_tab("chrome.exe", self.url, self.fg, self.runtime)
        self.win.send_unicode_text.assert_not_called()
        self.win.launch_target.assert_called_once_with("chrome.exe", self.url)

    def test_open_destination_without_clicking(self):
        self.win.get_foreground_window_info.return_value = self.result
        self.scan.return_value = [control("Python", 300, href="https://python.org/")]
        with patch.object(self.e, "_open_browser_tab", return_value={"launched": True}) as launch:
            hit = asyncio.run(self.e._open_result_link(self.runtime, "first result", "Python", 1920, 1080))
            self.assertNotIn("href", hit)
            launch.assert_called_once_with("chrome.exe", "https://python.org/", self.result, self.runtime)
        self.win.click_mouse.assert_not_called()

    def test_dashboard_history_guard(self):
        self.assertFalse(self.e._browser_history("back", self.fg, 1920, 1080, self.runtime)["ok"])
        self.win.send_hotkey.assert_not_called()
        self.win.click_mouse.assert_not_called()

    def test_wait_for_stable_link(self):
        self.win.get_foreground_window_info.return_value = self.result
        self.scan.side_effect = [[], [control("Python", 300)], [control("Python", 340)], [control("Python", 340)]]
        hit = asyncio.run(self.e._open_result_link(self.runtime, "first result", "Python", 1920, 1080))
        self.assertEqual(hit["norm_y"], 340)
        self.win.click_mouse.assert_called_once()
        self.assertEqual(self.win.key_up.call_count, 2)

    def test_return_from_skydive(self):
        self.win.get_foreground_window_info.side_effect = [self.fg, self.fg, self.result, self.result, self.result]
        self.scan.side_effect = [[control("Python - Google Search", 15, "tab")],
                                 [control("Python", 300)], [control("Python", 300)]]
        hit = asyncio.run(self.e._open_result_link(self.runtime, "first result", "", 1920, 1080))
        self.assertEqual(hit["name"], "Python")
        self.assertEqual(self.win.click_mouse.call_count, 2)

    def test_multiple_search_tabs(self):
        self.win.get_foreground_window_info.return_value = self.fg
        self.scan.return_value = [control("Python - Google Search", 15, "tab"),
                                  control("Rust - Google Search", 15, "tab")]
        self.assertIsNone(asyncio.run(self.e._open_result_link(self.runtime, "first result", "", 1920, 1080)))
        self.win.click_mouse.assert_not_called()

    def test_abandon_stale_link(self):
        self.win.get_foreground_window_info.side_effect = [self.result, self.result, self.fg]
        self.scan.return_value = [control("Python", 300)]
        self.assertIsNone(asyncio.run(self.e._open_result_link(self.runtime, "first result", "", 1920, 1080)))
        self.win.click_mouse.assert_not_called()

    def test_release_after_failure(self):
        self.win.click_mouse.side_effect = RuntimeError("interrupted")
        with self.assertRaises(RuntimeError):
            self.e._activate_link(400, 300)
        self.assertEqual(self.win.key_up.call_count, 2)

    def test_click_twitter_post_clicks_in_place_without_new_tab(self):
        x_tab = {"hwnd": 7, "title": "Home / X - Google Chrome", "process_name": "chrome.exe"}
        self.win.get_foreground_window_info.return_value = x_tab
        sidebar_post_btn = {
            "name": "Post",
            "control_type": "hyperlink",
            "source": "foreground",
            "enabled": True,
            "norm_x": 110,
            "norm_y": 620,
            "href": "https://x.com/compose/post",
        }
        feed_author = {
            "name": "OpenAI Official Account",
            "control_type": "hyperlink",
            "source": "foreground",
            "enabled": True,
            "norm_x": 380,
            "norm_y": 280,
            "href": "https://x.com/OpenAI",
        }
        feed_permalink = {
            "name": "2h",
            "control_type": "hyperlink",
            "source": "foreground",
            "enabled": True,
            "norm_x": 490,
            "norm_y": 282,
            "href": "https://x.com/OpenAI/status/1234567890",
        }
        second_post = {
            "name": "4h",
            "control_type": "hyperlink",
            "source": "foreground",
            "enabled": True,
            "norm_x": 490,
            "norm_y": 540,
            "href": "https://x.com/someone/status/9876543210",
        }
        # Capture signature check: enforce keyword-only browser_links=True!
        captured_kwargs = {}
        def fake_scan(max_items=24, timeout_sec=1.3, *, browser_links=False, **kw):
            captured_kwargs["browser_links"] = browser_links
            return [sidebar_post_btn, feed_author, feed_permalink, second_post]

        self.scan.side_effect = fake_scan

        parsed = self.e._parse_fast_path_intent("Click on the post")
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["kind"], "screen_click")
        self.assertEqual(parsed["target_text"], "post")

        parsed_this = self.e._parse_fast_path_intent("Click on this post")
        self.assertIsNotNone(parsed_this)
        self.assertEqual(parsed_this["kind"], "screen_click")

        with patch.object(self.e, "_open_browser_tab") as open_tab, \
             patch.object(self.e, "_activate_link") as activate_link, \
             patch.object(self.e, "capture_desktop_frame", return_value=Mock(png_bytes=b"png", sha256="abc")), \
             patch.object(self.e, "_persist_skydive_step_record", return_value={"step_index": 1}):
            res = asyncio.run(self.e._try_fast_path_v2(
                "test-x-post", self.runtime,
                goal="Click on the post", mode="act",
                screen_w=1920, screen_h=1080,
                verify_against_vault=False, require_safety_confirmations=True,
                show_overlay=False,
            ))
            self.assertIsNotNone(res)
            self.assertTrue(captured_kwargs.get("browser_links"))
            self.assertEqual(res["step_count"], 1)
            open_tab.assert_not_called()
            activate_link.assert_not_called()
            self.win.click_mouse.assert_called_once()
            # Must click the feed permalink (norm_x=490, norm_y=282), NOT sidebar Post (norm_x=110)
            cx, cy = self.win.click_mouse.call_args.args[:2]
            self.assertAlmostEqual(cx, int(490 * 1920 / 1000), delta=2)
            self.assertAlmostEqual(cy, int(282 * 1080 / 1000), delta=2)

            # Direct VLM click on a browser hyperlink must also click in place, never Ctrl+T / Ctrl+Shift+Click
            self.win.click_mouse.reset_mock()
            self.win.get_cursor_pos.return_value = (cx, cy)
            out, _, _ = self.e._execute_windows_action_sync(
                "click", {"x": 490, "y": 282}, 1920, 1080, self.runtime,
                "Click on the post", x_tab,
            )
            self.assertNotIn("error", out)
            self.assertNotIn("blocked", out)
            open_tab.assert_not_called()
            activate_link.assert_not_called()
            self.win.click_mouse.assert_called_once()
