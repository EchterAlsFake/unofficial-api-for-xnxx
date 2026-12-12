"""Signed-in live checks. Set XNXX_TEST_BRAVE=1 with populated XNXX lists in Brave."""

import os
from urllib.parse import urlencode

import pytest
from base_api import LoginFailed, make_iterator_config
from selectolax.lexbor import LexborHTMLParser

from xnxx_api import Account, BrowserListUnavailable, Client, Video
from xnxx_api.modules.consts import ROOT_URL

pytestmark = pytest.mark.asyncio


@pytest.fixture(scope="module")
def cookies():
    if os.getenv("XNXX_TEST_BRAVE") != "1":
        pytest.skip("Requires explicit consent to read a signed-in XNXX Brave profile.")
    import browser_cookie3

    return browser_cookie3.brave(domain_name="xnxx.com")


async def collect(stream):
    async with stream:
        return [result.unwrap() async for result in stream]


@pytest.mark.parametrize("name", ["get_liked_videos", "get_history"])
async def test_signed_in_list(cookies, name):
    async with Client() as client:
        account = client.get_account(cookies, browser="brave")
        assert isinstance(account, Account)
        await account.verify_session()
        videos = await collect(getattr(account, name)())
        assert videos, "Populate both lists in XNXX before running the signed-in checks."
        assert all(isinstance(v, Video) and v.core is client.core for v in videos)
        ids = [v.video_eid for v in videos]
        assert all(ids) and len(ids) == len(set(ids))
        response = await client.core.session.post(
            ROOT_URL + "videos-list",
            data=urlencode([("ids[]", key) for key in ids]),
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "X-Requested-With": "XMLHttpRequest",
            },
        )
        assert response.status_code == 200
        cards = LexborHTMLParser(response.json()["data"]["html"]).css(".thumb-block[data-eid]")
        assert [c.attributes["data-eid"] for c in cards] == ids
        assert [c.attributes["data-id"] for c in cards] == [v.video_id for v in videos]
        assert all(v.title and v.thumbnail for v in videos)
        await videos[0].load_sources("html")
        assert await client.core.list_available_qualities(videos[0].m3u8_base_url)
        secret = {c.value for c in account.copy_session_cookies()}
        assert not any(c.value in secret for c in client.core.session.cookies.jar)
        public = await client.core.session.get(ROOT_URL, allow_redirects=False)
        assert public.status_code == 200
        assert not LexborHTMLParser(public.text).css_first('a[href="/account/signout"]')
        await account.verify_session()


async def test_explicit_pages(cookies):
    async with Client() as client:
        public = await collect(
            client.search_videos(
                "short", pages=2, iterator_config=make_iterator_config(load_specific_sources=())
            )
        )
        keys = list(dict.fromkeys(v.video_eid for v in public if v.video_eid))[:38]
        assert len(keys) == 38
        account = client.get_account(cookies)
        for source in (account.get_liked_videos, account.get_watch_history):
            items = await collect(source(pages="all", video_ids=keys))
            assert [v.video_eid for v in items] == keys
            second = await collect(source(video_ids=keys, start_page=2))
            assert [v.video_eid for v in second] == keys[35:]
            assert not await collect(source(video_ids=keys, start_page=3))
            links = " ".join(v.url for v in second)
            assert [v.video_eid for v in await collect(source(video_ids=links))] == keys[35:]
            assert not await collect(source(video_ids=[]))


async def test_server_history(cookies):
    async with Client() as client:
        account = client.get_account(cookies)
        await account.verify_session()
        result = await client.core.session.post(
            ROOT_URL + "history/all-ids",
            cookies=account.copy_session_cookies(),
            headers={"X-Requested-With": "XMLHttpRequest"},
            discard_cookies=True,
            allow_redirects=False,
        )
        assert result.status_code == 200 and result.json()["result"] is True
        expected = list(map(str, result.json()["data"]["ids"]))
        videos = await collect(account.get_history(pages="all"))
        assert all(v.video_eid in expected or v.video_id in expected for v in videos)
        if not expected:
            assert not videos
        else:
            assert videos


async def test_restore_disconnect_and_missing_browser(cookies):
    async with Client() as client:
        account = client.get_account(cookies)
        await account.verify_session()
        jar = account.copy_session_cookies()
        assert {c.name for c in jar} == {"session_token", "session_token_auth"}
        assert all(c.secure for c in jar)
        with pytest.raises(BrowserListUnavailable):
            await collect(account.get_liked_videos())
        account.clear_session()
        with pytest.raises(LoginFailed):
            await account.verify_session()
        restored = client.get_account({c.name: c.value for c in jar})
        await restored.verify_session()
        assert await collect(restored.get_liked_videos(browser="brave"))


async def test_invalid_session():
    async with Client() as client:
        account = client.get_account({"session_token": "expired", "session_token_auth": "expired"})
        with pytest.raises(LoginFailed):
            await collect(account.get_history())
