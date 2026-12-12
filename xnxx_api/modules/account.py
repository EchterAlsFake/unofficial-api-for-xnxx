"""Read-only XNXX session and video-list requests."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Mapping, Sequence
from copy import copy
from http.cookiejar import CookieJar
from urllib.parse import urlencode, urlsplit

from base_api import BaseCore, LoginFailed
from base_api.modules.errors import HTTPStatusError, RateLimitError
from base_api.modules.static_functions import parse_retry_after
from base_api.modules.urls import FetchedText
from curl_cffi.requests import Cookies
from selectolax.lexbor import LexborHTMLParser

from .browser import HOSTS, SESSION_NAMES, browser_ids
from .consts import ROOT_URL, extractor_html
from .errors import BrowserListUnavailable

SessionCookies = CookieJar | Mapping[str, str]
VideoIds = str | Sequence[str | int]
PAGE_SIZE = 35


def video_ids(values: VideoIds) -> list[str]:
    """Accept an ordered array of IDs or a pasted list of XNXX video links."""
    if isinstance(values, str):
        text = values.strip()
        if text.startswith("["):
            try:
                values = json.loads(text)
            except ValueError:
                raise BrowserListUnavailable("Invalid JSON video ID list.") from None
        else:
            values = re.split(r"[\s,]+", text)
    if not isinstance(values, (tuple, list)):
        raise BrowserListUnavailable("Expected an array of XNXX video IDs.")
    ids = {}
    for value in values:
        key = str(value).strip()
        if key.startswith("https://"):
            parsed = urlsplit(key)
            match = re.fullmatch(r"/video-?([a-zA-Z0-9]+)(?:/.*)?", parsed.path)
            if not match or parsed.netloc.lower() not in HOSTS:
                raise BrowserListUnavailable("Expected an XNXX video link.")
            key = match[1]
        if type(value) not in (str, int) or not re.fullmatch(r"[a-zA-Z0-9]{1,32}", key):
            raise BrowserListUnavailable("Expected XNXX video IDs or links.")
        ids[key] = None
    return list(ids)


class AccountReader:
    def __init__(self, core: BaseCore, cookies: SessionCookies):
        self.core = core
        self._cookies = Cookies()
        if isinstance(cookies, CookieJar):
            for cookie in cookies:
                if (
                    cookie.name in SESSION_NAMES
                    and cookie.value
                    and not cookie.is_expired()
                    and cookie.domain.lstrip(".").lower() in HOSTS
                ):
                    scoped = copy(cookie)
                    scoped.secure = True
                    self._cookies.jar.set_cookie(scoped)
        elif isinstance(cookies, Mapping):
            for name in SESSION_NAMES:
                if cookies.get(name):
                    self._cookies.set(name, cookies[name], domain="www.xnxx.com", secure=True)
        if set(self._cookies) != SESSION_NAMES:
            raise LoginFailed("Supply both XNXX session_token and session_token_auth cookies.")

    def copy_cookies(self) -> CookieJar:
        jar = CookieJar()
        for cookie in self._cookies.jar:
            jar.set_cookie(copy(cookie))
        return jar

    def clear(self) -> None:
        self._cookies.clear()

    async def request(self, endpoint: str, *, ids=None):
        if endpoint not in {"", "history/all-ids", "videos-list"}:
            raise ValueError("Unknown XNXX account endpoint.")
        if not self._cookies:
            raise LoginFailed("This XNXX session was cleared.")
        self.core.initialize_session()
        await self.core.enforce_delay()
        url = ROOT_URL + endpoint
        session = self.core.session
        assert session is not None
        # Keep both signed-in responses and local list IDs out of the shared cache.
        # The public card resolver and subsequent media requests need no login.
        response = await session.request(
            "POST" if endpoint else "GET",
            url,
            headers={
                "X-Requested-With": "XMLHttpRequest",
                "Content-Type": "application/x-www-form-urlencoded",
            }
            if endpoint
            else None,
            data=urlencode([("ids[]", key) for key in ids]) if ids else None,
            cookies=None if endpoint == "videos-list" else self._cookies,
            allow_redirects=False,
            discard_cookies=True,
        )
        if response.status_code == 429:
            raise RateLimitError(
                "XNXX temporarily limited requests.",
                url,
                retry_after=parse_retry_after(self.core.logger, response),
            )
        if response.status_code in (401, 403) or 300 <= response.status_code < 400:
            raise LoginFailed("XNXX rejected the session. Sign in again.")
        if response.status_code != 200:
            raise HTTPStatusError("XNXX list request failed.", response.status_code, url)
        return response

    async def verify(self) -> None:
        response = await self.request("")
        if not LexborHTMLParser(response.text).css_first('a[href="/account/signout"]'):
            raise LoginFailed("XNXX did not recognize the supplied session.")

    async def ids(self, kind, browser, explicit):
        await self.verify()
        if explicit is not None:
            return video_ids(explicit)
        local = []
        if browser:
            local = await asyncio.to_thread(browser_ids, browser, kind, dict(self._cookies))
        if kind == "liked":
            if not browser:
                raise BrowserListUnavailable("XNXX likes require a matching browser or video_ids.")
            return local
        # Empty request body reads server history without synchronizing or changing local history.
        payload = (await self.request("history/all-ids")).json()
        if not isinstance(payload, dict):
            raise ValueError("Invalid XNXX watch history response.")
        if payload.get("result") is False:
            raise LoginFailed("XNXX rejected the history request.")
        data = payload.get("data")
        if (
            payload.get("result") is not True
            or not isinstance(data, dict)
            or not isinstance(data.get("ids"), list)
        ):
            raise ValueError("Invalid XNXX watch history response.")
        return video_ids(local + data["ids"])


class VideoPages:
    """Adapt the site's batched POST format to the shared numbered paginator."""

    def __init__(self, reader: AccountReader, ids: list[str]):
        self.reader = reader
        self.configuration = reader.core.configuration
        self.ids = ids
        self.total = (len(ids) + PAGE_SIZE - 1) // PAGE_SIZE

    @staticmethod
    def url(page: int) -> str:
        return ROOT_URL + f"videos-list?page={page}"

    def batch(self, url):
        start = (int(url.rsplit("=", 1)[-1]) - 1) * PAGE_SIZE
        return self.ids[start : start + PAGE_SIZE]

    async def fetch_text(self, url: str, *, method: str) -> FetchedText:
        response = await self.reader.request("videos-list", ids=self.batch(url))
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError("Invalid XNXX video list response.")
        data = payload.get("data")
        if (
            payload.get("result") is not True
            or not isinstance(data, dict)
            or not isinstance(data.get("html"), str)
        ):
            raise ValueError("Invalid XNXX video list response.")
        return FetchedText(data["html"], url=url)

    def rows(self, content):
        expected = self.batch(content.url)
        rows = {}
        for row in extractor_html(content):
            key = row["video_eid"]
            if key not in expected and row["video_id"] not in expected:
                raise ValueError("XNXX returned an unexpected video.")
            if not key or not re.fullmatch(r"[a-zA-Z0-9]+", key):
                raise ValueError("Invalid XNXX video key.")
            row["url"] = ROOT_URL + "video-" + key + "/video"
            rows[key] = row
            if row["video_id"]:
                rows[row["video_id"]] = row
        if content.strip() and not rows:
            raise ValueError("Unrecognized XNXX video list.")
        for key in expected:
            if key in rows:
                yield rows[key]
