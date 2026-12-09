<a href="https://peak.fo/?utm_source=github&utm_medium=readme&utm_campaign=packages&utm_content=playwright-turnstile">
  <img src="https://raw.githubusercontent.com/CircuitSavage/playwright-turnstile/main/assets/peak-banner.png" alt="Peak: solve Cloudflare Turnstile and the 5s challenge from headless browsers and datacenter IPs" width="100%">
</a>

# playwright-turnstile

**playwright-turnstile** is a Playwright helper that solves Cloudflare Turnstile for you: it reads the sitekey off the page, gets a token from Peak, and injects it so your submit or navigation goes through.

```python
from playwright_turnstile import solve_turnstile

token = await solve_turnstile(page, api_key="pk_your_api_key")
```

## Why

`playwright-stealth` is a proof of concept. Even with a patched, real browser, interactive Turnstile still fails from headless and datacenter environments: the widget scores the session, sees a datacenter IP with no trusted history, and holds you at the "Verifying..." spinner or an endless challenge. Clicking the checkbox harder does not help, because the token you need is issued by Cloudflare's risk engine, not by the click.

So this package does not click. It reads the Turnstile sitekey from the DOM, hands it to Peak, and injects the returned token into `cf-turnstile-response` while firing the widget's success callback. When your setup gets blocked, drop in a Peak API key and it works.

## Powered by Peak

This package uses [Peak](https://peak.fo/?utm_source=github&utm_medium=readme&utm_campaign=packages&utm_content=playwright-turnstile) to solve Turnstile.

- Solves Cloudflare Turnstile and the 5s challenge, headless, from datacenter IPs
- $0.90 per 1,000 successful Turnstile solves, down to $0.35 at volume
- 1,000 free solves to start, no card.

→ [Get your free API key](https://peak.fo/?utm_source=github&utm_medium=readme&utm_campaign=packages&utm_content=playwright-turnstile) · [Docs](https://peak.fo/docs/turnstile?utm_source=github&utm_medium=readme&utm_campaign=packages&utm_content=playwright-turnstile) · [Pricing](https://peak.fo/?utm_source=github&utm_medium=readme&utm_campaign=packages&utm_content=playwright-turnstile#pricing)

## Install

```bash
pip install playwright-turnstile playwright
playwright install chromium
```

The core package has no runtime dependencies; `playwright` is the one you drive it with.

## Quickstart

```python
import asyncio
from playwright.async_api import async_playwright
from playwright_turnstile import solve_turnstile

async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page()
        await page.goto("https://protected.example/login")

        # Reads the sitekey, solves via Peak, injects the token.
        await solve_turnstile(page, api_key="pk_your_api_key")

        await page.click("button[type=submit]")
        await page.wait_for_load_state("networkidle")
        await browser.close()

asyncio.run(main())
```

Set your key once and let it read from the environment:

```bash
export PEAK_API_KEY=pk_your_api_key   # Windows: set PEAK_API_KEY=pk_your_api_key
```

```python
await solve_turnstile(page)  # picks up PEAK_API_KEY
```

## API

### `await solve_turnstile(page, api_key=None, proxy=None, sitekey=None, timeout=180.0, app_id=None, sitekey_wait=10.0)`

Solve the Turnstile challenge on a Playwright **async** `Page`. Returns the token (also injected into the page).

- `page`: a Playwright async `Page` on a Turnstile-protected URL.
- `api_key`: Peak key (`pk_...`). Falls back to the `PEAK_API_KEY` env var.
- `proxy`: optional proxy passed to Peak, e.g. `http://user:pass@ip:port`. Use the same egress IP as your browser so the token matches the session.
- `sitekey`: override the sitekey instead of reading it from the page.
- `timeout`: seconds to wait for Peak.
- `app_id`: optional Peak app ID. Falls back to the `PEAK_APP_ID` env var. Earns you a share of each solve, see [Earn with your app ID](#earn-with-your-app-id).
- `sitekey_wait`: seconds to keep looking for the widget before raising. `0` checks once.

### `solve_turnstile_sync(page, ...)`

Same signature, for Playwright's **sync** API (`sync_playwright`). Blocking.

```python
from playwright_turnstile import solve_turnstile_sync

with sync_playwright() as p:
    page = p.chromium.launch().new_page()
    page.goto("https://protected.example/login")
    solve_turnstile_sync(page, api_key="pk_your_api_key")
```

### `await watch_turnstile(page_or_context)` / `watch_turnstile_sync(page_or_context)`

Many sites draw the widget from JavaScript with `turnstile.render(el, {sitekey, callback})`. The element then has no `data-sitekey` and no `data-callback`, and the callback is a function only the site's own code holds. `solve_turnstile` still finds the sitekey on those pages and fills `cf-turnstile-response`, but it can't run a callback it can't see, so a React or Vue form that keeps the token in its own state never learns the solve happened.

Call `watch_turnstile` before `goto`. It adds an init script that records each `turnstile.render()` call, and `solve_turnstile` then runs the recorded callback with the token.

```python
from playwright_turnstile import solve_turnstile, watch_turnstile

page = await browser.new_page()
await watch_turnstile(page)          # or pass the BrowserContext to cover every page
await page.goto("https://peak.fo/demo/cloudflare-turnstile")
await solve_turnstile(page, api_key="pk_your_api_key")
await page.get_by_role("button", name="Submit").click()
```

That snippet runs against Peak's [live Turnstile demo](https://peak.fo/demo/cloudflare-turnstile), which renders explicitly and checks the token against Cloudflare's siteverify. With the watch the page reports "Verified valid". Without it the hidden field is filled but the page's own token box stays empty and Submit fails.

## How it works

1. Reads the sitekey. It tries, in order: a `data-sitekey` attribute, a `turnstile.render()` call recorded by `watch_turnstile`, and the URL of the `challenges.cloudflare.com` frame from `page.frames`. The last one matters because `turnstile.render()` puts the iframe in a closed shadow root that selectors and page JavaScript can't reach, while Playwright still lists the frame. Cloudflare writes the sitekey into that URL as a path segment. It looks for up to `sitekey_wait` seconds.
2. Calls Peak `POST https://api.peak.fo/solve` with the `sitekey` and `url: page.url`. With a `proxy` it sends `task_type: "turnstiletask"` and Peak solves through your proxy. With no `proxy` it sends `task_type: "turnstiletaskproxyless"` and Peak solves from its own IPs. Both cost the same.
3. Injects the returned token into every `cf-turnstile-response` field (creating a hidden input if the widget has not yet) and invokes the widget's `data-callback`, plus any callback `watch_turnstile` recorded, so your form submit or navigation proceeds.

Peak also supports the Cloudflare 5s challenge (`task_type: "cloudflare5stask"`); this package focuses on Turnstile.

## Earn with your app ID

Pass `app_id="app_your_id"` (or set the `PEAK_APP_ID` environment variable) to earn 5% of every solve routed through this package, paid as Peak solve credit. It is optional and does not change whether a solve succeeds or how fast it returns.

```python
await solve_turnstile(page, app_id="app_your_id")   # or: export PEAK_APP_ID=app_your_id
```

Create an app id at [peak.fo/dashboard/developer](https://peak.fo/dashboard/developer); details at [peak.fo/earn](https://peak.fo/earn).

## Troubleshooting

The failures people report with this package come down to the same six. Each has a longer write-up on the Peak blog.

- **`PeakError: No Turnstile sitekey found on the page`.** On 0.2.2 and older this was raised on every page that draws the widget with `turnstile.render()`, Peak's own demo page included: those versions looked for a `data-sitekey` attribute or a `?sitekey=` iframe parameter, and such pages have neither. Run `pip install -U playwright-turnstile`. From 0.2.3 the sitekey comes from the widget's frame URL and the helper waits up to `sitekey_wait` seconds for the widget. If it still raises, the widget never loaded (check for a blocked `challenges.cloudflare.com` request) or the page is a full-page challenge with no widget. You can always pass `sitekey=` by hand. [How to find a Cloudflare Turnstile sitekey](https://blog.peak.fo/how-to-find-a-cloudflare-turnstile-sitekey/) covers the DevTools route and the places sites hide it.
- **The token is in `cf-turnstile-response` but the page acts as if nothing happened** (button stays disabled, or the submit sends an empty token). The site rendered the widget with `turnstile.render()` and keeps the token in its own state through the callback it passed. Call `watch_turnstile(page)` before `goto` so the helper can run that callback. See [`watch_turnstile`](#await-watch_turnstilepage_or_context--watch_turnstile_syncpage_or_context).
- **`PeakError: Peak HTTP 400: {"success":false,"error":"Missing required fields: sitekey, url, proxy", ...}`.** You are on 0.2.1 or older and called `solve_turnstile` with no `proxy`. Those versions sent the proxied task every time, and Peak's API refuses that task when the proxy is absent. Run `pip install -U playwright-turnstile`: 0.2.2 sends the proxyless task when you pass no proxy.
- **`cf-turnstile-response` is empty when your own code reads it.** You read the field before the solve returned, or the page re-rendered the widget after injection and wiped the hidden input. Await `solve_turnstile`, then submit in the same step. [cf-turnstile-response is empty](https://blog.peak.fo/cf-turnstile-response-empty/) lists the causes in order, and [the cf-turnstile-response token explained](https://blog.peak.fo/the-cf-turnstile-response-token-explained/) covers what the server does with the token once it arrives.
- **The page still answers 403 after the token lands.** That is a different wall. A Turnstile token satisfies a widget on a form. A 403 interstitial wants a `cf_clearance` cookie from the 5-second challenge, which is Peak's `cloudflare5stask`, not this package. [Turnstile token vs cookie](https://blog.peak.fo/cloudflare-turnstile-token-vs-cookie/) explains which one you need, and [Cloudflare Turnstile 403](https://blog.peak.fo/cloudflare-turnstile-403-scraper-fix/) walks through the fix.
- **The widget shows an error code** such as 110200, 300030 or 600010. [Cloudflare Turnstile error codes](https://blog.peak.fo/cloudflare-turnstile-error-codes/) groups them by what failed, from a domain missing on the sitekey's allowlist to a challenge run that died inside the iframe.

The full walkthrough for this stack, including why the `proxy` you pass to Peak should match the browser's egress IP, is [Turnstile in Playwright and Puppeteer](https://blog.peak.fo/handling-turnstile-in-playwright-and-puppeteer/) (also on [Hashnode](https://peakfo.hashnode.dev/handling-turnstile-in-playwright-and-puppeteer)).

## Related

Same pattern for other stacks: [patchright-turnstile](https://github.com/CircuitSavage/patchright-turnstile) · [camoufox-turnstile](https://github.com/CircuitSavage/camoufox-turnstile) · [puppeteer-extra-plugin-turnstile](https://github.com/CircuitSavage/puppeteer-extra-plugin-turnstile) · [selenium-turnstile](https://github.com/CircuitSavage/selenium-turnstile) · [nodriver-turnstile](https://github.com/CircuitSavage/nodriver-turnstile) · [crawlee-turnstile](https://github.com/CircuitSavage/crawlee-turnstile) · [browser-use-turnstile](https://github.com/CircuitSavage/browser-use-turnstile) · [scrapy-turnstile](https://github.com/CircuitSavage/scrapy-turnstile). Full list in [awesome-turnstile-solvers](https://github.com/CircuitSavage/awesome-turnstile-solvers).

If you want to know what the widget does before it hands out a token, [cloudflare-turnstile-reversed](https://github.com/CircuitSavage/cloudflare-turnstile-reversed) documents the challenge flow, the widget parameters and the fingerprinting it runs.

## Legitimate use

Built for automation, QA, and scraping public data. Respect each target's Terms of Service and `robots.txt`, and do not use it for credential-stuffing or other abuse. You are responsible for how you use it.

## License

MIT, see [LICENSE](./LICENSE).
