"""Tests for widgets drawn with turnstile.render() (no data-sitekey attribute)."""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from playwright_turnstile import (  # noqa: E402
    PeakError,
    sitekey_from_src,
    solve_turnstile,
    solve_turnstile_sync,
    watch_turnstile,
    watch_turnstile_sync,
)
from playwright_turnstile import _turnstile  # noqa: E402

KEY = "0x4AAAAAAGSWI6OU6d73zgSI"
PATH_SRC = (
    "https://challenges.cloudflare.com/cdn-cgi/challenge-platform/h/g/turnstile"
    "/f/av0/rch/yf69u/" + KEY + "/auto/fbE/new/normal?lang=auto"
)
QUERY_SRC = "https://challenges.cloudflare.com/turnstile/v0/widget?sitekey=" + KEY + "&theme=light"


class FakeFrame:
    def __init__(self, url):
        self.url = url


class RenderPage:
    """Async page with no data-sitekey element. The widget is a frame only."""

    def __init__(self, frame_urls=(), evaluate_result=None, frames_after=0):
        self.url = "https://protected.example/login"
        self._frame_urls = list(frame_urls)
        self._evaluate_result = evaluate_result
        self._frames_after = frames_after
        self.frame_reads = 0
        self.injected = []
        self.init_scripts = []

    @property
    def frames(self):
        self.frame_reads += 1
        urls = ["https://protected.example/login"]
        if self.frame_reads > self._frames_after:
            urls += self._frame_urls
        return [FakeFrame(u) for u in urls]

    async def query_selector(self, selector):
        return None

    async def evaluate(self, js, *args):
        if args:
            self.injected.append(args[0])
            return {"injected": True, "callbackInvoked": False}
        return self._evaluate_result

    async def add_init_script(self, script):
        self.init_scripts.append(script)


class SyncRenderPage:
    def __init__(self, frame_urls=(), frames_after=0):
        self.url = "https://protected.example/login"
        self._frame_urls = list(frame_urls)
        self._frames_after = frames_after
        self.frame_reads = 0
        self.injected = []
        self.init_scripts = []
        self.waits = []

    @property
    def frames(self):
        self.frame_reads += 1
        if self.frame_reads > self._frames_after:
            return [FakeFrame(u) for u in self._frame_urls]
        return []

    def query_selector(self, selector):
        return None

    def evaluate(self, js, *args):
        if args:
            self.injected.append(args[0])
        return None

    def wait_for_timeout(self, ms):
        self.waits.append(ms)

    def add_init_script(self, script):
        self.init_scripts.append(script)


class SitekeyFromSrcTests(unittest.TestCase):
    def test_path_form(self):
        self.assertEqual(sitekey_from_src(PATH_SRC), KEY)

    def test_query_form(self):
        self.assertEqual(sitekey_from_src(QUERY_SRC), KEY)

    def test_test_keys(self):
        src = PATH_SRC.replace(KEY, "1x00000000000000000000AA")
        self.assertEqual(sitekey_from_src(src), "1x00000000000000000000AA")

    def test_other_hosts_and_empty(self):
        self.assertIsNone(sitekey_from_src(None))
        self.assertIsNone(sitekey_from_src(""))
        self.assertIsNone(sitekey_from_src("https://example.com/a/" + KEY + "/b"))
        self.assertIsNone(
            sitekey_from_src("https://challenges.cloudflare.com/turnstile/v0/api.js")
        )


class ExplicitRenderAsyncTests(unittest.IsolatedAsyncioTestCase):
    async def test_sitekey_read_from_frame_url(self):
        page = RenderPage(frame_urls=[PATH_SRC])
        with mock.patch.object(_turnstile, "request_token", return_value="TOK") as rt:
            token = await solve_turnstile(page, api_key="pk_x")
        self.assertEqual(token, "TOK")
        self.assertEqual(rt.call_args.args[0], KEY)
        self.assertEqual(page.injected, ["TOK"])

    async def test_sitekey_read_from_recorded_render_call(self):
        page = RenderPage(evaluate_result=KEY)
        with mock.patch.object(_turnstile, "request_token", return_value="TOK") as rt:
            await solve_turnstile(page, api_key="pk_x", sitekey_wait=0)
        self.assertEqual(rt.call_args.args[0], KEY)

    async def test_iframe_src_from_page_js_is_parsed(self):
        page = RenderPage(evaluate_result=QUERY_SRC)
        with mock.patch.object(_turnstile, "request_token", return_value="TOK") as rt:
            await solve_turnstile(page, api_key="pk_x", sitekey_wait=0)
        self.assertEqual(rt.call_args.args[0], KEY)

    async def test_waits_for_a_late_widget(self):
        page = RenderPage(frame_urls=[PATH_SRC], frames_after=2)
        with mock.patch.object(_turnstile, "_POLL_SECONDS", 0.01), mock.patch.object(
            _turnstile, "request_token", return_value="TOK"
        ) as rt:
            await solve_turnstile(page, api_key="pk_x", sitekey_wait=2)
        self.assertEqual(rt.call_args.args[0], KEY)
        self.assertGreaterEqual(page.frame_reads, 3)

    async def test_no_wait_raises_at_once(self):
        page = RenderPage(frame_urls=[PATH_SRC], frames_after=2)
        with self.assertRaises(PeakError) as ctx:
            await solve_turnstile(page, api_key="pk_x", sitekey_wait=0)
        self.assertIn("watch_turnstile", str(ctx.exception))
        self.assertEqual(page.frame_reads, 1)

    async def test_watch_adds_the_init_script(self):
        page = RenderPage()
        await watch_turnstile(page)
        self.assertEqual(len(page.init_scripts), 1)
        script = page.init_scripts[0]
        self.assertIn("__ptWidgets", script)
        # api.js stops when "turnstile" is already a window property.
        self.assertNotIn("defineProperty", script)


class ExplicitRenderSyncTests(unittest.TestCase):
    def test_sync_sitekey_from_frame_url(self):
        page = SyncRenderPage(frame_urls=[PATH_SRC])
        with mock.patch.object(_turnstile, "request_token", return_value="TOK") as rt:
            solve_turnstile_sync(page, api_key="pk_x")
        self.assertEqual(rt.call_args.args[0], KEY)
        self.assertEqual(page.injected, ["TOK"])

    def test_sync_wait_uses_wait_for_timeout(self):
        page = SyncRenderPage(frame_urls=[PATH_SRC], frames_after=2)
        with mock.patch.object(_turnstile, "request_token", return_value="TOK"):
            solve_turnstile_sync(page, api_key="pk_x", sitekey_wait=5)
        self.assertEqual(len(page.waits), 2)

    def test_sync_watch_adds_the_init_script(self):
        page = SyncRenderPage()
        watch_turnstile_sync(page)
        self.assertEqual(len(page.init_scripts), 1)

    def test_inject_script_runs_recorded_callbacks(self):
        self.assertIn("__ptWidgets", _turnstile._INJECT_TOKEN_JS)


if __name__ == "__main__":
    unittest.main()
