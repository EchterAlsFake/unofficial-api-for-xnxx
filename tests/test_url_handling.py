"""URL identity, pagination and listing contracts."""

import json
import unittest

from xnxx_api import api


class UrlHandlingTests(unittest.IsolatedAsyncioTestCase):
    async def test_filtered_profile_fetches_two_distinct_pages(self):
        base = "https://www.xnxx.com/pornstar/cory-chase"
        async with api.Client() as client:
            user = await client.get_user(base + "/videos/best/7?quality=hd&page=9#videos", load_html=False)
            expected = []
            for index in (0, 1):
                url = f"{base}/videos/best/{index}?quality=hd"
                data = json.loads(await client.core.fetch_text(url))
                self.assertEqual(int(data["current_page"]), index)
                expected.append([str(row["id"]) for row in data["videos"]])
            self.assertTrue(all(expected))
            self.assertNotEqual(expected[0], expected[1])
            pages = [[], []]
            async with user.videos(pages=2, iterator_config=api.make_iterator_config(load_specific_sources=())) as stream:
                async for result in stream:
                    pages[result.page_index].append(result.unwrap().video_id)
            self.assertEqual(pages, expected)

    def test_json_profile_entries_become_canonical_video_urls(self):
        body = json.dumps(
            {
                "videos": [
                    {
                        "id": 123,
                        "eid": "different",
                        "u": "/prof-video-click/upload/name/AbC123/title",
                        "tf": "Example",
                        "d": "10 min",
                        "n": "1.2M",
                    }
                ]
            }
        )
        rows = api.extractor_profile_json(body, base_url="https://de.xnxx.com")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["url"], "https://de.xnxx.com/video-different/title")
        self.assertEqual(rows[0]["title"], "Example")


if __name__ == "__main__":
    unittest.main()
