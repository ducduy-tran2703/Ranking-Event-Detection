"""Thread-local sessions with a source-wide rate limiter and block detection."""
import os
import threading
import time
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import requests


class SourceBlocked(RuntimeError):
    """The site refused us. `retry=False`: waiting cannot help (robots.txt forbids the URL). `retry_after`: seconds the site
    asked for. `redirect_url`: the requested URL, when the refusal was a redirect (it may concern that page only)."""
    def __init__(self, message, *, retry=True, retry_after=None, redirect_url=None):
        super().__init__(message)
        self.retry, self.retry_after, self.redirect_url = retry, retry_after, redirect_url


class CrawlStopped(RuntimeError):
    pass


HOSTS = {
    "baochinhphu": {"baochinhphu.vn", "www.baochinhphu.vn"},
    "nhandan": {"nhandan.vn", "www.nhandan.vn", "api.nhandan.vn"},
    "dantri": {"dantri.com.vn", "www.dantri.com.vn"},
    "qdnd": {"qdnd.vn", "www.qdnd.vn"},
    "tuoitre": {"tuoitre.vn", "www.tuoitre.vn"},
    "thanhnien": {"thanhnien.vn", "www.thanhnien.vn"},
    "vietnamnet": {"vietnamnet.vn", "www.vietnamnet.vn"},
    "vnexpress": {"vnexpress.net", "www.vnexpress.net"},
}
# Redirect on these sources means "inspect first" (VnExpress answered sitemaps with 302).
STOP_ON_REDIRECT_SOURCES = ("tuoitre", "thanhnien", "vietnamnet", "vnexpress")


class SourceClient:
    def __init__(self, source, settings, stop):
        self.source = source
        self.settings = settings
        self.stop = stop
        self.blocked = threading.Event()
        self.cause = None
        self.lock = threading.Lock()
        self.local = threading.local()
        self.next_request = 0.0
        self.sessions = []
        self.robots_lock = threading.Lock()
        self.robots = {}
        self.delay = settings.delays[source]
        self.user_agent = os.environ.get("CRAWLER_USER_AGENT", "").strip()
        if not self.user_agent or self.user_agent.startswith("Mozilla/"):
            raise ValueError(f"{source} requires an honest CRAWLER_USER_AGENT")
        if source in STOP_ON_REDIRECT_SOURCES:
            self.delay = max(2.0, self.delay)

    def check(self):
        if self.stop.is_set():
            raise CrawlStopped("Application is shutting down")
        if self.blocked.is_set():
            raise SourceBlocked(f"{self.source}: source paused after HTTP block: {self.cause}",
                                retry=self.cause.retry, retry_after=self.cause.retry_after)

    def _block(self, message, **details):
        """Stop every worker of this source, keeping the first refusal as the reason."""
        exc = SourceBlocked(message, **details)
        with self.lock:
            self.cause = self.cause or exc
            self.blocked.set()
        return exc

    def _wait(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.check()
            self.stop.wait(min(0.2, max(0, end - time.monotonic())))
        self.check()

    def _session(self):
        if not hasattr(self.local, "session"):
            session = requests.Session()
            session.headers["User-Agent"] = self.user_agent
            self.local.session = session
            with self.lock:
                self.sessions.append(session)
        return self.local.session

    def get(self, url):
        self.check()
        self._check_robots(url)
        return self._get_raw(url)

    def _check_robots(self, url):
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.netloc not in HOSTS[self.source]:
            raise ValueError(f"Unexpected URL for {self.source}: {url}")
        origin = f"{parsed.scheme}://{parsed.netloc}"
        with self.robots_lock:
            parser = self.robots.get(origin)
            if parser is None:
                robots_url = origin + "/robots.txt"
                parser = RobotFileParser(robots_url)
                try:
                    response = self._get_raw(robots_url)
                except requests.HTTPError as exc:
                    if exc.response is not None and exc.response.status_code == 401:
                        raise self._block(f"{self.source} robots.txt requires authentication") from exc
                    if exc.response is None or exc.response.status_code not in (404, 410):
                        raise
                    parser.parse([])
                else:
                    if "<html" in response.text.lower():
                        raise self._block(f"{self.source} robots.txt returned HTML")
                    parser.parse(response.text.splitlines())
                    delay = parser.crawl_delay(self.user_agent)
                    if delay:
                        with self.lock:
                            self.delay = max(self.delay, float(delay))
                            self.next_request = max(self.next_request, time.monotonic() + self.delay)
                self.robots[origin] = parser
            if not parser.can_fetch(self.user_agent, url):
                raise self._block(f"robots.txt disallows {url}", retry=False)

    def _get_raw(self, url):
        for attempt in range(4):
            try:
                current = url
                for _ in range(6):
                    parsed = urlparse(current)
                    if parsed.scheme != "https" or parsed.hostname not in HOSTS[self.source]:
                        raise ValueError(f"Unexpected URL for {self.source}: {current}")
                    # Hold the lock while waiting: each actual start is spaced.
                    with self.lock:
                        self._wait(max(0, self.next_request - time.monotonic()))
                        self.next_request = time.monotonic() + self.delay
                    self.check()
                    response = self._session().get(
                        current, timeout=self.settings.timeout, allow_redirects=False)
                    if response.status_code in (403, 428, 429):
                        wait = str(response.headers.get("Retry-After") or "")
                        raise self._block(f"{self.source}: HTTP {response.status_code} at {current}",
                                          retry_after=int(wait) if wait.isdigit() else None)
                    if response.is_redirect:
                        if self.source in STOP_ON_REDIRECT_SOURCES:
                            raise self._block(f"{self.source} redirected at {current}; inspect before continuing",
                                              redirect_url=url)
                        from urllib.parse import urljoin
                        current = urljoin(current, response.headers["Location"])
                        response.close()
                        continue
                    response.raise_for_status()
                    return response
                raise ValueError("Too many redirects")
            except requests.RequestException as exc:
                code = exc.response.status_code if exc.response is not None else None
                if (code is not None and code < 500) or attempt == 3:
                    raise
                self._wait(2 ** (attempt + 1))

    def close(self):
        for session in self.sessions:
            session.close()
