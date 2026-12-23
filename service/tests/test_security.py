"""What a stranger can ask of the service. No database needed."""
import json
import os
import re
import unittest
from unittest.mock import patch

os.environ.setdefault("AED_NOTIFY_SCHEMA", "aed_test")
os.environ.setdefault("AED_NOTIFY_KEY", "bXl0ZXN0a2V5MTIzNDU2Nzg5MDEyMzQ1Njc4OTAxMjM=")

import httpx
from fastapi.testclient import TestClient

from service import allowed, checker, crypto
from service.api import app

SHOW = "https://witanime.site/anime/x/"


class Addresses(unittest.TestCase):

    def test_only_the_supported_sites(self):
        for url in (SHOW, "https://www.witanime.life/a", "http://eta.animerco.org/animes/x/"):
            self.assertTrue(allowed.allowed(url), url)
        for url in ("", "x", "file:///etc/passwd", "http://127.0.0.1/", "http://169.254.169.254/latest/",
                    "https://witanime.site.evil.com/", "https://evilwitanime.site/", "https://witanime.site@evil.com/",
                    "https://evil.com/?witanime.site", "https://witanime.site:5432/", "https://witanime.site:x/",
                    "ftp://witanime.site/", "http://[::1]/", "https://evil.com#.witanime.site"):
            self.assertFalse(allowed.allowed(url), url)

    def test_the_host_can_add_a_site_that_moved(self):
        with patch.dict(os.environ, {"AED_ALLOWED_SITES": " witanime.example, ,"}):
            self.assertTrue(allowed.allowed("https://www.witanime.example/anime/x/"))
            self.assertFalse(allowed.allowed("https://evil.com/"))

    def test_a_private_address_is_never_opened(self):
        allowed.public_host.cache_clear()
        self.addCleanup(allowed.public_host.cache_clear)
        for ip, ok in (("10.0.0.5", False), ("127.0.0.1", False), ("169.254.1.1", False), ("::1", False),
                       ("104.21.1.1", True)):
            allowed.public_host.cache_clear()
            with patch("service.allowed.socket.getaddrinfo", return_value=[(0, 0, 0, "", (ip, 0))]):
                self.assertEqual(ok, allowed.public_host("witanime.site"), ip)

    def test_a_followed_address_elsewhere_is_not_fetched(self):
        with patch("service.checker._fetch_curl_cffi") as a, patch("service.checker._fetch_httpx") as b, \
                patch("service.checker.fetch_with_proxy_rotation") as c, \
                patch("service.checker.fetch_with_playwright") as d, \
                patch("service.checker.fetch_with_scraperapi") as e:
            trace = []
            self.assertEqual(0, checker.fetch_latest_episode("http://169.254.169.254/", trace=trace))
        for fetcher in (a, b, c, d, e):
            fetcher.assert_not_called()
        self.assertIn("supported site", trace[0]["error"])

    def test_a_redirect_elsewhere_is_not_followed(self):
        asked = []

        def answer(request):
            asked.append(str(request.url))
            return httpx.Response(302, headers={"location": "http://169.254.169.254/latest/"})
        with patch("service.allowed.public_host", return_value=True), \
                httpx.Client(transport=httpx.MockTransport(answer), follow_redirects=True,
                             event_hooks={"request": [checker._stay_on_site]}) as client:
            with self.assertRaises(allowed.Blocked):
                client.get(SHOW)
        self.assertEqual([SHOW], asked)

        class Reply:
            status_code, text, headers = 302, "", {"location": "http://10.0.0.1/"}
        with patch("service.allowed.public_host", return_value=True), \
                patch("curl_cffi.requests.Session") as session:
            get = session.return_value.__enter__.return_value.get
            get.return_value = Reply
            with self.assertRaises(allowed.Blocked):
                checker._fetch_curl_cffi(SHOW, {}, {})
        self.assertEqual(1, get.call_count)


class ServiceToken(unittest.TestCase):
    ADDRESSES = (("POST", "/v1/check"), ("GET", "/v1/test_scrape?url=" + SHOW))

    def ask(self, method, path, token=None):
        return TestClient(app).request(method, path, headers={"Authorization": f"Bearer {token}"} if token else {})

    def test_closed_without_the_token(self):
        with patch("service.checker.run_checker_cycle") as run, patch("service.checker.fetch_latest_episode") as fetch:
            for method, path in self.ADDRESSES:
                with patch.dict(os.environ, {"AED_CHECK_TOKEN": ""}):
                    self.assertEqual(503, self.ask(method, path, "x").status_code)
                with patch.dict(os.environ, {"AED_CHECK_TOKEN": "right"}):
                    self.assertEqual(401, self.ask(method, path).status_code)
                    self.assertEqual(401, self.ask(method, path, "wrong").status_code)
            run.assert_not_called()
            fetch.assert_not_called()

    def test_open_with_it(self):
        with patch.dict(os.environ, {"AED_CHECK_TOKEN": "right"}), \
                patch("service.checker.run_checker_cycle", return_value={"checked": 0}), \
                patch("service.checker.fetch_latest_episode", return_value=3):
            for method, path in self.ADDRESSES:
                self.assertEqual(200, self.ask(method, path, "right").status_code)
            self.assertEqual(400, self.ask("GET", "/v1/test_scrape?url=http://10.0.0.1/", "right").status_code)


class QueuePage(unittest.TestCase):

    def page(self, title, ep="1"):
        sig = crypto.sign_action("sid", f"{SHOW}:{ep}")
        with patch("service.api.store.is_subscriber_online", return_value=True):
            r = TestClient(app).get("/v1/queue", params={"sid": "sid", "url": SHOW, "title": title, "ep": ep, "sig": sig})
        self.assertEqual(200, r.status_code)
        return r.text

    def sent(self, page):
        """The values the button sends, as the browser reads them."""
        return {k: json.loads(v) for k, v in re.findall(r'^\s+(sid|url|title|ep|sig): (".*?")(?:,)?$', page, re.M)}

    def test_the_title_is_text(self):
        for title in ("Hell's Paradise", 'A "B" \\ C', "</script><script>alert(1)</script>",
                      "<img src=x onerror=alert(1)>", "الحلقة & Co", "a\nb"):
            page = self.page(title)
            self.assertEqual(title, self.sent(page)["title"])
            self.assertEqual(SHOW, self.sent(page)["url"])
            self.assertNotIn("<img", page)
            self.assertEqual(1, page.count("<script>"))
            self.assertEqual(1, page.count("</script>"))


if __name__ == "__main__":
    unittest.main()
