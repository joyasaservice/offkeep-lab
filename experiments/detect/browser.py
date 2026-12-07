"""The walk and the click test: Chromium opens the pages of one archive from kiwix-serve."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

from playwright.async_api import Browser, BrowserContext, Request, Response
from playwright.async_api import Error as BrowserError

from offkeep_lab.detect import Finding, browser_key, is_external, klass_of

LOAD_TIMEOUT_MS = 15_000
CLICK_WAIT_SECONDS = 5.0
PROBE_TIMEOUT_MS = 8_000
WALK_PAGES_AT_ONCE = 8
CLICKS_AT_ONCE = 16
CLICKS_PER_CONTEXT = 64
SECOND_PASS_AT_ONCE = 4
LINKS = "a[href], area[href]"
# kiwix-serve sends a content security policy. The browser refuses some external files with no
# request, so the walk also records each refusal.
RECORD_REFUSALS = """
window.__refused = [];
document.addEventListener('securitypolicyviolation', event =>
  window.__refused.push([event.blockedURI, event.effectiveDirective]));
"""
# For a frame, the browser reports only the origin. Take the address from the frame element.
READ_REFUSALS = """() => {
  const frames = [...document.querySelectorAll('iframe[src], frame[src], embed[src]')]
    .map(element => element.src);
  return window.__refused.flatMap(([address, directive]) =>
    directive === 'frame-src'
      ? frames.filter(frame => frame.startsWith(address)).map(frame => [frame, directive])
      : [[address, directive]]);
}"""
CLICK_SCRIPT = """href => {
  const link = [...document.querySelectorAll('a[href], area[href]')].find(e => e.href === href);
  if (!link) return false;
  link.removeAttribute('target');
  link.click();
  return true;
}"""


@dataclass
class Walk:
    findings: set[Finding] = field(default_factory=set[Finding])
    # Each failed load and each external link, with the reason.
    evidence: list[dict[str, str]] = field(default_factory=list[dict[str, str]])
    # Target -> (page, absolute address) of the first link to that target.
    links: dict[str, tuple[str, str]] = field(default_factory=dict[str, tuple[str, str]])
    # Target -> each page that has a link to it.
    link_pages: dict[str, set[str]] = field(default_factory=dict[str, set[str]])
    page_errors: list[dict[str, str]] = field(default_factory=list[dict[str, str]])


def page_url(book_url: str, path: str) -> str:
    return book_url + quote(path)


async def _together[T](
    items: Iterable[T], limit: int, work: Callable[[T], Awaitable[None]]
) -> None:
    gate = asyncio.Semaphore(limit)

    async def one(item: T) -> None:
        async with gate:
            await work(item)

    await asyncio.gather(*(one(item) for item in items))


async def walk(context: BrowserContext, book_url: str, paths: list[str]) -> Walk:
    """Open each page. Record each file that does not load, and each link on the page."""
    result = Walk()
    await context.add_init_script(RECORD_REFUSALS)

    async def one(path: str) -> None:
        page = await context.new_page()
        loads: list[tuple[str, str, str]] = []
        pending: set[Request] = set()

        def is_page(request: Request) -> bool:
            return request.is_navigation_request() and request.frame == page.main_frame

        def on_failed(request: Request) -> None:
            pending.discard(request)
            if not is_page(request):
                loads.append((request.url, request.resource_type, request.failure or "failed"))

        def on_response(response: Response) -> None:
            if response.status >= 400 and not is_page(response.request):
                reason = f"http {response.status}"
                loads.append((response.url, response.request.resource_type, reason))

        # Playwright cannot take a method of a built-in set as a handler.
        page.on("request", lambda request: pending.add(request))
        page.on("requestfinished", lambda request: pending.discard(request))
        page.on("requestfailed", on_failed)
        page.on("response", on_response)
        try:
            response = await page.goto(
                page_url(book_url, path), wait_until="load", timeout=LOAD_TIMEOUT_MS
            )
            if response is None or response.status >= 400:
                status = "no response" if response is None else f"http {response.status}"
                result.page_errors.append({"page": path, "reason": status})
        except BrowserError as error:
            still_open = [request for request in pending if not is_page(request)]
            if not still_open:
                result.page_errors.append({"page": path, "reason": str(error).splitlines()[0]})
            loads += [(request.url, request.resource_type, "no response") for request in still_open]
        try:
            addresses: list[str] = await page.eval_on_selector_all(
                LINKS, "elements => elements.map(element => element.href)"
            )
            refused: list[list[str]] = await page.evaluate(READ_REFUSALS)
        except BrowserError:
            addresses, refused = [], []
        await page.close()
        loads += [(address, directive, "refused by the policy") for address, directive in refused]

        for url, kind, reason in loads:
            target = browser_key(url, book_url)
            if target is not None:
                result.findings.add(Finding(path, target, klass_of(target)))
                result.evidence.append(
                    {"page": path, "target": target, "kind": kind, "reason": reason}
                )
        for address in addresses:
            target = browser_key(address, book_url)
            if target is None or target == path:
                continue
            result.links.setdefault(target, (path, address))
            result.link_pages.setdefault(target, set()).add(path)
            if is_external(target):
                result.findings.add(Finding(path, target, "needs-internet"))
                result.evidence.append(
                    {"page": path, "target": target, "kind": "link", "reason": "external address"}
                )

    await _together(paths, WALK_PAGES_AT_ONCE, one)
    return result


async def _click_pass(
    context: BrowserContext, book_url: str, links: dict[str, tuple[str, str]], at_once: int
) -> list[dict[str, Any]]:
    """Click each link of `links` one time in this context."""
    rows: list[dict[str, Any]] = []

    async def one(item: tuple[str, tuple[str, str]]) -> None:
        target, (path, address) = item
        page = await context.new_page()
        outcome: asyncio.Future[tuple[bool, str]] = asyncio.get_running_loop().create_future()

        def settle(request: Request, opens: bool, reason: str) -> None:
            is_page = request.is_navigation_request() and request.frame == page.main_frame
            if is_page and not outcome.done():
                outcome.set_result((opens, reason))

        try:
            await page.goto(page_url(book_url, path), wait_until="load", timeout=LOAD_TIMEOUT_MS)
            page.on(
                "response",
                lambda response: settle(
                    response.request, response.status < 400, f"http {response.status}"
                ),
            )
            page.on(
                "requestfailed",
                lambda request: settle(request, False, request.failure or "failed"),
            )
            try:
                clicked: bool = await page.evaluate(CLICK_SCRIPT, address)
            except BrowserError:
                # The click replaced the page before the script returned.
                clicked = True
            if not clicked:
                opens, reason = None, "link not found on the page"
            else:
                try:
                    opens, reason = await asyncio.wait_for(outcome, CLICK_WAIT_SECONDS)
                except TimeoutError:
                    opens, reason = False, f"no response in {CLICK_WAIT_SECONDS:g} s"
        except BrowserError as error:
            opens, reason = None, str(error).splitlines()[0]
        finally:
            await page.close()
        rows.append({"page": path, "target": target, "opens": opens, "reason": reason})

    await _together(links.items(), at_once, one)
    return rows


async def click_test(
    browser: Browser, book_url: str, links: dict[str, tuple[str, str]]
) -> list[dict[str, Any]]:
    """Click each distinct link target one time. Record if the browser gets a document.

    A click on a blocked external address leaves a connection that waits. Each browser context
    has its own connections, so each batch of clicks gets a new context. Then each click with no
    result gets a second pass, with fewer clicks at one time. `passes` is 1 or 2.
    """
    items = list(links.items())
    done: dict[str, dict[str, Any]] = {}
    for attempt, at_once in ((1, CLICKS_AT_ONCE), (2, SECOND_PASS_AT_ONCE)):
        todo = [(target, link) for target, link in items if target not in done]
        for start in range(0, len(todo), CLICKS_PER_CONTEXT):
            context = await browser.new_context()
            batch = dict(todo[start : start + CLICKS_PER_CONTEXT])
            for row in await _click_pass(context, book_url, batch, at_once):
                if row["opens"] is not None or attempt == 2:
                    done[row["target"]] = row | {"passes": attempt}
            await context.close()
    return sorted(done.values(), key=lambda row: (row["page"], row["target"]))


async def probe(browser: Browser, local_url: str, external_url: str) -> list[dict[str, Any]]:
    """The browser boundary of the isolation check, with a new profile."""
    context = await browser.new_context()
    probes: list[dict[str, Any]] = []
    for kind, url in (("browser-local", local_url), ("browser-external", external_url)):
        page = await context.new_page()
        try:
            response = await page.goto(url, timeout=PROBE_TIMEOUT_MS)
            reachable, detail = response is not None and response.status < 400, ""
        except BrowserError as error:
            reachable, detail = False, str(error).splitlines()[0]
        await page.close()
        probes.append(
            {
                "boundary": "browser",
                "kind": kind,
                "target": url,
                "reachable": reachable,
                "detail": detail,
            }
        )
    await context.close()
    return probes
