import pytest
from unittest.mock import patch
from urllib.parse import urlsplit
from xnxx_api import api


@pytest.mark.asyncio
async def test_search_query_is_one_value():
    from base_api import BaseCore, make_iterator_config

    requested = []

    class SearchCore(BaseCore):
        async def fetch_text(self, url, **kwargs):
            requested.append(url)
            return await super().fetch_text(url, **kwargs)

    async with SearchCore() as core:
        client = api.Client(core)
        async with client.search_videos(
            "a&b/# 日本", pages=2, iterator_config=make_iterator_config(load_specific_sources=())
        ) as stream:
            videos = [r.unwrap() async for r in stream]
        assert videos
        assert requested[0].endswith("/search/a%26b%2F%23%20%E6%97%A5%E6%9C%AC")
        assert all(not urlsplit(url).fragment and not urlsplit(url).query for url in requested)
        assert len(set(requested)) == len(requested)


@pytest.mark.asyncio
async def test_cli_closes_session_and_reports_false_download(capsys, tmp_path):
    from unittest.mock import AsyncMock, MagicMock
    from base_api import BaseCore
    from base_api.modules.config import RuntimeConfig

    core = BaseCore(RuntimeConfig())
    video = MagicMock(title="Example", length="10", url="https://example.com/video")
    video.load_fields = AsyncMock()
    video.download = AsyncMock(return_value=False)
    client = MagicMock()
    client.get_video = AsyncMock(return_value=video)
    with (
        patch.object(api, "BaseCore", return_value=core),
        patch.object(api, "Client", return_value=client),
    ):
        await api.run_main(
            ["--download", "https://example.com/video", "--output", str(tmp_path)]
        )
    assert core.session is None
    output = capsys.readouterr().out
    assert "Download complete:" not in output
    assert "Done ->" not in output
    assert "Download did not complete" in output


@pytest.mark.parametrize(
    "data",
    [
        '[{"@type":"VideoObject","name":"Example"}]',
        '{"@graph":[{"@type":"VideoObject","name":"Example"}]}',
    ],
)
def test_structured_video_metadata(data):
    video = api.Video(url="https://www.xnxx.com/video-abc/example", core=object())
    assert (
        video._extract_html('<script type="application/ld+json">' + data + "</script>")[
            "title"
        ]
        == "Example"
    )


def test_zero_video_profile():
    data = api.User._extract_data("", '{"nb_videos":0,"nb_per_page":0}')
    assert data["total_videos_count"] == data["total_pages_count"] == 0


@pytest.mark.asyncio
async def test_profile_stream_closes_on_early_stop():
    async with api.Client() as client:
        user = await client.get_user("https://www.xnxx.com/pornstar/cory-chase", load_html=False)
        stream = user.videos(pages=1, iterator_config=api.make_iterator_config(load_specific_sources=()))
        async with stream:
            first = (await anext(stream)).unwrap()
            assert first.video_id and first.title
        with pytest.raises(StopAsyncIteration):
            await anext(stream)
