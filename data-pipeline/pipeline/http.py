"""Polite, disk-cached HTTP client for the Wikimedia APIs.

Every response is cached under data-pipeline/.cache so re-running the pipeline
costs zero network requests. Wikimedia rate-limits aggressively (HTTP 429), so
requests are serialized, spaced out, and retried after the server's Retry-After.
Wikimedia asks automated clients to identify themselves: set GOLFGRID_USER_AGENT
to something like "GolfGrid/0.1 (https://yoursite.example; you@example.com)".
"""
import hashlib
import json
import os
import sys
import time
from pathlib import Path

import requests

CACHE_DIR = Path(__file__).resolve().parent.parent / ".cache"
USER_AGENT = os.environ.get(
    "GOLFGRID_USER_AGENT", "GolfGridDataPipeline/0.1 (hobby project; data pipeline)"
)


class CachedClient:
    def __init__(self, min_interval=1.0, refresh=False):
        self.session = requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT
        self.min_interval = min_interval
        self.refresh = refresh
        self._last = 0.0
        self._fetched_this_run = set()
        self.network_calls = 0
        CACHE_DIR.mkdir(exist_ok=True)

    def get_json(self, url, params):
        params = dict(params, format="json", formatversion=2)
        key = hashlib.sha1((url + json.dumps(params, sort_keys=True)).encode()).hexdigest()
        path = CACHE_DIR / f"{key}.json"
        if path.exists() and (not self.refresh or key in self._fetched_this_run):
            return json.loads(path.read_text())

        for attempt in range(8):
            wait = self.min_interval - (time.time() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.time()
            self.network_calls += 1
            resp = self.session.get(url, params=params, timeout=60)
            if resp.status_code in (429, 503):
                retry_after = resp.headers.get("retry-after", "")
                delay = int(retry_after) + 1 if retry_after.isdigit() else 5 * 2 ** attempt
                print(f"  rate limited ({resp.status_code}); sleeping {delay}s", file=sys.stderr)
                time.sleep(delay)
                continue
            resp.raise_for_status()
            data = resp.json()
            err = data.get("error")
            if err:
                if err.get("code") == "maxlag":
                    time.sleep(5 * (attempt + 1))
                    continue
                raise RuntimeError(f"API error for {params}: {err}")
            path.write_text(json.dumps(data))
            self._fetched_this_run.add(key)
            return data
        raise RuntimeError(f"Gave up after retries: {url} {params}")
