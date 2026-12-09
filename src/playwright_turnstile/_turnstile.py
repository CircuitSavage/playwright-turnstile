"""Turnstile-first Playwright helper.

Reads the Turnstile sitekey from the page, sends it to Peak for a token, then
injects the token so submit/navigation proceeds without a headless click.
"""

from __future__ import annotations

import asyncio
import re
import time

from ._peak import PeakError, request_token

# Elements that carry the sitekey as an attribute (implicit rendering).
_WIDGET_SELECTORS = (
    ".cf-turnstile[data-sitekey]",
    "[data-sitekey]",
)

# In-page lookup. Order: a turnstile.render() call recorded by
# watch_turnstile(), a data-sitekey attribute, an iframe the DOM can see.
_FIND_SITEKEY_JS = """() => {
  const seen = window.__ptWidgets || [];
  for (let i = seen.length - 1; i >= 0; i--) {
    if (seen[i] && seen[i].sitekey) return String(seen[i].sitekey);
  }
  const el = document.querySelector('[data-sitekey]');
  if (el) return el.getAttribute('data-sitekey');
  const frame = document.querySelector("iframe[src*='challenges.cloudflare.com']");
  if (frame) return frame.getAttribute('src');
  return null;
}"""

# Init script for watch_turnstile(). Wraps turnstile.render so the sitekey and
# the success callback of an explicitly rendered widget are kept on the page.
# Those widgets have no data-sitekey and no data-callback attribute.
_WATCH_RENDER_JS = """(() => {
  if (window.top !== window || window.__ptWatching) return;
  window.__ptWatching = true;
  window.__ptWidgets = [];
  const wrap = (ts) => {
    try {
      if (!ts || ts.__ptWrapped || typeof ts.render !== 'function') return ts;
      const render = ts.render;
      ts.render = function (container, params) {
        try {
          const p = params || {};
          window.__ptWidgets.push({ sitekey: p.sitekey, callback: p.callback });
        } catch (e) {}
        return render.apply(this, arguments);
      };
      ts.__ptWrapped = true;
    } catch (e) {}
    return ts;
  };
  // api.js refuses to start when "turnstile" is already a property of window,
  // so no setter trap. A script's load event fires before api.js runs the
  // site's onload callback, which is early enough to wrap render.
  const check = () => { try { wrap(window.turnstile); } catch (e) {} };
  document.addEventListener('load', check, true);
  document.addEventListener('readystatechange', check, true);
})()"""

_SRC_QUERY_RE = re.compile(r"[?&]sitekey=([^&#]+)")
_SRC_PATH_RE = re.compile(r"/([0-9]x[0-9A-Za-z_-]{16,})(?=[/?#]|$)")
_POLL_SECONDS = 0.25


def sitekey_from_src(src: str | None) -> str | None:
    """Pull the sitekey out of a Turnstile iframe URL.

    Cloudflare puts it in the path today
    (``.../turnstile/f/av0/rch/abcde/0x4AAAAAAA.../auto/...``). Older widgets
    used a ``?sitekey=`` parameter. Both forms are read.
    """
    if not src or "challenges.cloudflare.com" not in src:
        return None
    match = _SRC_QUERY_RE.search(src)
    if match:
        from urllib.parse import unquote

        return unquote(match.group(1))
    match = _SRC_PATH_RE.search(src)
    return match.group(1) if match else None


def _clean_sitekey(value) -> str | None:
    """Accept a bare sitekey or an iframe src that holds one."""
    if not value or not isinstance(value, str):
        return None
    if "challenges.cloudflare.com" in value:
        return sitekey_from_src(value)
    return value


def _sitekey_from_frames(page) -> str | None:
    """Read the sitekey from the widget's frame URL.

    turnstile.render() puts the iframe in a closed shadow root, so page
    JavaScript and selectors can't reach it. Playwright still lists the frame.
    """
    try:
        frames = list(page.frames)
    except Exception:
        return None
    for frame in frames:
        try:
            sitekey = sitekey_from_src(frame.url)
        except Exception:
            sitekey = None
        if sitekey:
            return sitekey
    return None


# JS run in the page to inject the solved token. Sets every Turnstile / reCAPTCHA
# style response field, creating a hidden input if the widget has not made one
# yet, then fires the widget's success callback so the host page's handler runs.
_INJECT_TOKEN_JS = """(token) => {
  const names = ['cf-turnstile-response', 'g-recaptcha-response'];
  const setField = (name) => {
    let fields = Array.from(document.querySelectorAll(
      `[name="${name}"], #${name.replace(/[^a-zA-Z0-9_-]/g, '')}`
    ));
    if (fields.length === 0) {
      const input = document.createElement('input');
      input.type = 'hidden';
      input.name = name;
      const form = document.querySelector('form');
      (form || document.body).appendChild(input);
      fields = [input];
    }
    for (const f of fields) {
      f.value = token;
      f.dispatchEvent(new Event('input', { bubbles: true }));
      f.dispatchEvent(new Event('change', { bubbles: true }));
    }
  };
  names.forEach(setField);

  let called = false;
  const fire = (cb) => {
    const fn = typeof cb === 'string' ? window[cb] : cb;
    if (typeof fn !== 'function') return;
    try { fn(token); called = true; } catch (e) {}
  };
  const widget = document.querySelector('.cf-turnstile[data-callback], [data-callback]');
  if (widget) fire(widget.getAttribute('data-callback'));
  // Callbacks passed to turnstile.render(), recorded by watch_turnstile().
  for (const w of (window.__ptWidgets || [])) fire(w && w.callback);
  return { injected: true, callbackInvoked: called };
}"""


async def _read_sitekey_once(page) -> str | None:
    for selector in _WIDGET_SELECTORS:
        try:
            element = await page.query_selector(selector)
            sitekey = await element.get_attribute("data-sitekey") if element else None
        except Exception:
            sitekey = None
        if sitekey:
            return sitekey
    try:
        sitekey = _clean_sitekey(await page.evaluate(_FIND_SITEKEY_JS))
    except Exception:
        sitekey = None
    return sitekey or _sitekey_from_frames(page)


async def _read_sitekey(page, wait: float = 0.0) -> str | None:
    """Read the Turnstile sitekey, polling for up to ``wait`` seconds."""
    deadline = time.monotonic() + max(wait, 0.0)
    while True:
        sitekey = await _read_sitekey_once(page)
        if sitekey or time.monotonic() >= deadline:
            return sitekey
        await asyncio.sleep(_POLL_SECONDS)


async def watch_turnstile(target) -> None:
    """Record ``turnstile.render()`` calls on a page or browser context.

    Call it before ``goto``. Sites that render the widget from JavaScript pass
    the sitekey and the success callback as arguments, so neither shows up as
    an attribute. With the watch in place ``solve_turnstile`` reads the sitekey
    from the recorded call and runs the recorded callback with the token.

    Args:
        target: a Playwright async ``Page`` or ``BrowserContext``.
    """
    await target.add_init_script(_WATCH_RENDER_JS)


def watch_turnstile_sync(target) -> None:
    """Sync-API version of :func:`watch_turnstile`."""
    target.add_init_script(_WATCH_RENDER_JS)


async def solve_turnstile(
    page,
    api_key: str | None = None,
    proxy: str | None = None,
    sitekey: str | None = None,
    timeout: float = 180.0,
    app_id: str | None = None,
    sitekey_wait: float = 10.0,
) -> str:
    """Solve the Cloudflare Turnstile challenge on ``page`` via Peak.

    Reads the sitekey from the page (unless one is passed), asks Peak for a
    token, then injects that token and fires the widget callback so the page's
    submit/navigation can proceed.

    Args:
        page: A Playwright async ``Page`` sitting on a Turnstile-protected page.
        api_key: Peak API key. Falls back to the ``PEAK_API_KEY`` env var.
        proxy: Optional proxy string passed to Peak, e.g.
            ``http://user:pass@ip:port``. Use the same egress IP as the browser.
        sitekey: Override the sitekey instead of reading it from the DOM.
        timeout: Seconds to wait for Peak to return a token.
        app_id: Optional Peak app ID (or the ``PEAK_APP_ID`` env var).
        sitekey_wait: Seconds to keep looking for the widget before giving
            up. ``0`` checks once.

    Returns:
        The solved Turnstile token (also injected into the page).

    Raises:
        PeakError: if no sitekey is found, or Peak fails to solve.
    """
    if sitekey is None:
        sitekey = await _read_sitekey(page, sitekey_wait)
    if not sitekey:
        raise PeakError(
            "No Turnstile sitekey found on the page. Is the widget loaded? "
            "You can pass sitekey=... explicitly, or call watch_turnstile() "
            "before goto for widgets drawn with turnstile.render()."
        )

    url = page.url

    token = await asyncio.to_thread(
        request_token,
        sitekey,
        url,
        api_key=api_key,
        proxy=proxy,
        timeout=timeout,
        app_id=app_id,
    )

    await page.evaluate(_INJECT_TOKEN_JS, token)
    return token


def solve_turnstile_sync(
    page,
    api_key: str | None = None,
    proxy: str | None = None,
    sitekey: str | None = None,
    timeout: float = 180.0,
    app_id: str | None = None,
    sitekey_wait: float = 10.0,
) -> str:
    """Blocking convenience wrapper around Turnstile solving for the sync API.

    Use this with Playwright's *sync* API (``sync_playwright``), where ``page``
    methods return values directly instead of awaitables.
    """
    if sitekey is None:
        sitekey = _read_sitekey_sync(page, sitekey_wait)
    if not sitekey:
        raise PeakError(
            "No Turnstile sitekey found on the page. Is the widget loaded? "
            "You can pass sitekey=... explicitly, or call watch_turnstile() "
            "before goto for widgets drawn with turnstile.render()."
        )

    token = request_token(
        sitekey,
        page.url,
        api_key=api_key,
        proxy=proxy,
        timeout=timeout,
        app_id=app_id,
    )
    page.evaluate(_INJECT_TOKEN_JS, token)
    return token


def _read_sitekey_sync_once(page) -> str | None:
    for selector in _WIDGET_SELECTORS:
        try:
            element = page.query_selector(selector)
            sitekey = element.get_attribute("data-sitekey") if element else None
        except Exception:
            sitekey = None
        if sitekey:
            return sitekey
    try:
        sitekey = _clean_sitekey(page.evaluate(_FIND_SITEKEY_JS))
    except Exception:
        sitekey = None
    return sitekey or _sitekey_from_frames(page)


def _read_sitekey_sync(page, wait: float = 0.0) -> str | None:
    deadline = time.monotonic() + max(wait, 0.0)
    while True:
        sitekey = _read_sitekey_sync_once(page)
        if sitekey or time.monotonic() >= deadline:
            return sitekey
        # wait_for_timeout keeps Playwright's sync loop pumping frame events.
        waiter = getattr(page, "wait_for_timeout", None)
        if callable(waiter):
            waiter(_POLL_SECONDS * 1000)
        else:
            time.sleep(_POLL_SECONDS)
