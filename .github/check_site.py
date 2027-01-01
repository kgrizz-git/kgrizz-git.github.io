"""Check index.html for broken links, missing files and renamed GitHub repos.

GitHub redirects a renamed repo's old address, so an ordinary link check still
passes. This asks the API for each repo's current name and compares it.
"""

import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
SITE = "https://kgrizz-git.github.io/"
REPO = re.compile(r"https://github\.com/(?!sponsors/)([^/#?]+/[^/#?]+)/?")


def is_paypal(url):
    host = urlparse(url).hostname
    return host in ("paypal.com", "www.paypal.com")


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links, self.ids = set(), set()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.ids.add(attrs.get("id"))
        self.links.update(attrs[k] for k in ("href", "src") if attrs.get(k))
        if attrs.get("property") == "og:image":
            self.links.add(attrs["content"])


def fetch(url, headers=None, method="GET"):
    """Return (status, body), retrying problems that are likely temporary."""
    request = urllib.request.Request(
        url, method=method, headers={"User-Agent": "site-link-check", **(headers or {})}
    )
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                body = b"" if method == "HEAD" else response.read()
                return response.status, body
        except urllib.error.HTTPError as error:
            result = error.code, b""
            retryable = {429}
            if is_paypal(url):
                retryable.add(403)
            if error.code not in retryable and error.code < 500:
                break
        except OSError as error:
            result = str(error), b""
        time.sleep(3 * (attempt + 1))
    return result


def check(link, ids):
    """Return a problem description, or None if the link is fine."""
    if link.startswith("#"):
        return None if link[1:] in ids else f"{link}: nothing on the page has this id"
    if link.startswith(SITE):
        link = link[len(SITE) - 1 :]
    if not link.startswith("http"):
        path = link.lstrip("/") or "index.html"
        return None if (ROOT / path).is_file() else f"{link}: file is missing"
    if repo := REPO.fullmatch(link):
        token = os.environ.get("GITHUB_TOKEN")
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        status, body = fetch(f"https://api.github.com/repos/{repo[1]}", headers)
        if status != 200:
            return f"{link}: GitHub API returned {status}"
        name = json.loads(body)["full_name"]
        return None if name == repo[1] else f"{link}: repo is now called {name}"
    status, _ = fetch(link)
    if status == 200:
        return None
    if status == 403 and is_paypal(link):
        head_status, _ = fetch(link, method="HEAD")
        if head_status == 200:
            return None
    return f"{link}: returned {status}"


page = Page()
page.feed((ROOT / "index.html").read_text(encoding="utf-8"))
css = (ROOT / "style.css").read_text(encoding="utf-8")
page.links.update(re.findall(r"url\([\"']?([^\"')]+)", css))

with ThreadPoolExecutor(8) as pool:
    problems = [p for p in pool.map(lambda link: check(link, page.ids), sorted(page.links)) if p]

for problem in problems:
    print(f"::error::{problem}")
print(f"Checked {len(page.links)} links, found {len(problems)} problem(s).")
sys.exit(bool(problems))
