"""Tests for the keyless Reddit archive client (Arctic Shift).

No network: `_http_get` is monkeypatched. Covers normalisation, id parsing,
rate-limit and timeout handling, the local keyword fallback, tree flattening,
the fetcher's automatic Reddit rung and the bridge subcommand.

Run from plugins/web-tools/ddg/::

    python -m pytest test_reddit_archive.py -q
"""

import json
import shutil
import sys
import types
import uuid
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
REPO_ROOT = HERE.parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
STANDALONE_DIR = REPO_ROOT / "standalone"
if str(STANDALONE_DIR) not in sys.path:
    sys.path.insert(0, str(STANDALONE_DIR))

import reddit_archive as ra  # noqa: E402


@pytest.fixture()
def no_sleep(monkeypatch):
    calls = []
    monkeypatch.setattr(ra.time, "sleep", lambda s: calls.append(s))
    return calls


@pytest.fixture()
def state_dir():
    d = HERE / ".wall_test_state" / uuid.uuid4().hex
    d.mkdir(parents=True, exist_ok=True)
    yield d
    shutil.rmtree(d, ignore_errors=True)


def _post(i="abc123", **over):
    row = {"id": i, "title": "Async in Rust", "subreddit": "rust", "author": "u1",
           "score": 42, "num_comments": 7, "created_utc": 1767225600,
           "url": "https://example.com/x", "selftext": "body text"}
    row.update(over)
    return row


def _tree():
    return {"data": [
        {"kind": "t1", "data": {"id": "c1", "author": "a", "score": 3,
                                "body": "root", "replies": {"data": {"children": [
                                    {"kind": "t1", "data": {"id": "c2", "author": "b",
                                                            "score": 1, "body": "child"}}]}}}},
        {"kind": "t1", "data": {"id": "c3", "author": "c", "score": 0, "body": "second"}},
        {"kind": "more", "data": {"count": 5}},
    ]}


# ── ids / urls ──────────────────────────────────────────────────────────────

def test_parse_post_id_forms():
    assert ra.parse_post_id("https://www.reddit.com/r/rust/comments/1ybdymz/t/") == "1ybdymz"
    assert ra.parse_post_id("t3_1ybdymz") == "1ybdymz"
    assert ra.parse_post_id("1ybdymz") == "1ybdymz"
    assert ra.parse_post_id("") is None
    assert ra.parse_post_id("https://example.com/nothing") is None


def test_is_reddit_url():
    assert ra.is_reddit_url("https://www.reddit.com/r/rust/")
    assert ra.is_reddit_url("https://redd.it/abc")
    assert not ra.is_reddit_url("https://notreddit.com/r/rust")
    assert not ra.is_reddit_url("https://example.com")


# ── normalisation ───────────────────────────────────────────────────────────

def test_norm_post_builds_permalink_and_date():
    p = ra._norm_post(_post())
    assert p["id"] == "abc123"
    assert p["permalink"] == "https://www.reddit.com/r/rust/comments/abc123/"
    assert p["date"].startswith("2026-01-01") or p["date"].startswith("2025-12-31")
    assert p["removed"] is False


def test_norm_post_flags_removed():
    assert ra._norm_post(_post(selftext="[removed]"))["removed"] is True
    assert ra._norm_post(_post(selftext="[deleted]"))["removed"] is True
    assert ra._norm_post(_post(removed_by_category="deleted"))["removed"] is True


# ── search ──────────────────────────────────────────────────────────────────

def test_search_normalises_and_scopes_subreddit(monkeypatch):
    seen = {}

    def fake_get(path, params, timeout=None):
        seen.update(params)
        return 200, json.dumps({"data": [_post(), _post("def456")]}), None

    monkeypatch.setattr(ra, "_http_get", fake_get)
    out = ra.search(subreddit="r/rust", limit=5)
    assert out["count"] == 2 and out["source"] == "arctic-shift"
    assert seen["subreddit"] == "rust"      # "r/" prefix stripped, not "ust"
    assert "permalink" not in seen.get("fields", "")


def test_search_keyword_needs_scope(monkeypatch):
    monkeypatch.setattr(ra, "_http_get", lambda *a, **k: (200, "{}", None))
    out = ra.search("async")
    assert out["error"] == "need_scope"


def test_search_rate_limit_waits_and_retries(monkeypatch, no_sleep):
    calls = []

    def fake_get(path, params, timeout=None):
        calls.append(1)
        if len(calls) == 1:
            return 429, "", 4.0
        return 200, json.dumps({"data": [_post()]}), None

    monkeypatch.setattr(ra, "_http_get", fake_get)
    out = ra.search(subreddit="rust")
    assert out["count"] == 1
    assert no_sleep == [4.0]                # honoured X-RateLimit-Reset


def test_search_rate_limit_twice_is_honest(monkeypatch, no_sleep):
    monkeypatch.setattr(ra, "_http_get", lambda *a, **k: (429, "", 2))
    out = ra.search(subreddit="rust")
    assert out["error"] == "rate_limited"
    assert len(no_sleep) == 1


def test_search_timeout_then_local_fallback(monkeypatch, no_sleep):
    calls = []

    def fake_get(path, params, timeout=None):
        calls.append(dict(params))
        if len(calls) <= 2:
            # _request retries a timeout once with a smaller limit, so the
            # fallback only starts after BOTH attempts time out.
            return 422, '{"error":"Timeout. Maybe slow down a bit"}', None
        return 200, json.dumps({"data": [
            _post("a1", title="Async runtimes compared"),
            _post("a2", title="Unrelated post")]}), None

    monkeypatch.setattr(ra, "_http_get", fake_get)
    out = ra.search(subreddit="programming", query="async", limit=5)
    assert out["count"] == 1                 # only the matching title
    assert out["posts"][0]["id"] == "a1"
    assert "keyword index timed out" in out["note"]
    assert len(calls) == 3                   # 2 timed-out attempts + fallback


def test_search_timeout_without_query_returns_error(monkeypatch, no_sleep):
    monkeypatch.setattr(ra, "_http_get",
                        lambda *a, **k: (422, '{"error":"Timeout"}', None))
    assert ra.search(subreddit="rust")["error"] == "timeout"


# ── thread ──────────────────────────────────────────────────────────────────

def test_thread_flattens_tree_with_depth_and_more(monkeypatch):
    def fake_get(path, params, timeout=None):
        if path == "/posts/ids":
            return 200, json.dumps({"data": [_post()]}), None
        if path == "/comments/tree":
            return 200, json.dumps(_tree()), None
        return 404, "{}", None

    monkeypatch.setattr(ra, "_http_get", fake_get)
    out = ra.thread("https://www.reddit.com/r/rust/comments/abc123/x/", max_comments=50)
    bodies = [(c["body"], c["depth"]) for c in out["comments"]]
    assert ("root", 0) in bodies
    assert ("child", 1) in bodies
    assert any(c["collapsed"] for c in out["comments"])
    assert out["count"] == 4 and out["truncated"] is False
    assert out["post"]["id"] == "abc123"


def test_thread_truncation_flag(monkeypatch):
    def fake_get(path, params, timeout=None):
        if path == "/posts/ids":
            return 200, json.dumps({"data": [_post()]}), None
        return 200, json.dumps(_tree()), None

    monkeypatch.setattr(ra, "_http_get", fake_get)
    out = ra.thread("abc123", max_comments=2)
    assert out["truncated"] is True and out["count"] == 2


def test_thread_without_id(monkeypatch):
    monkeypatch.setattr(ra, "_http_get", lambda *a, **k: (200, "{}", None))
    assert ra.thread("https://example.com/x")["error"] == "no_id"


# ── fetcher integration: automatic Reddit rung ─────────────────────────────

CHALLENGE = '<html><body><div id="challenge-platform">Just a moment...</div></body></html>'


def test_visit_website_uses_archive_for_walled_reddit(monkeypatch):
    import visit_website_enhanced as vwe
    monkeypatch.setattr(vwe, "_fetch", lambda url, referrer=None, cookies=None: CHALLENGE)
    monkeypatch.setattr(vwe, "_fetch_jina", lambda url: None)
    monkeypatch.setattr(vwe, "_fetch_wayback", lambda url: None)
    monkeypatch.setattr(ra, "thread", lambda url, max_comments=60: {
        "post": {"title": "Rust async thread", "subreddit": "rust", "author": "u",
                 "date": "2026-01-10", "selftext": "self text " * 40},
        "comments": [{"author": "a", "score": 2, "depth": 0, "body": "first comment " * 5}],
        "count": 1})
    page = vwe.visit_website("https://www.reddit.com/r/rust/comments/abc123/x/")
    assert page["source"] == "reddit-archive"
    assert "Rust async thread" in page["content"]
    assert "first comment" in page["content"]


def test_visit_website_uses_archive_when_text_is_thin(monkeypatch):
    """A JS shell has long HTML but ~no text (measured: 20 chars on a real
    thread). The HTML-length test upstream does not catch it; the thin-text
    test does."""
    import visit_website_enhanced as vwe
    shell = ("<html><body><div id='root'></div>"
             "<script src='app.js'></script>Skip to main content</body></html>")
    monkeypatch.setattr(vwe, "_fetch", lambda url, referrer=None, cookies=None: shell)
    monkeypatch.setattr(ra, "thread", lambda url, max_comments=60: {
        "post": {"title": "Thread title", "subreddit": "rust", "author": "u",
                 "date": "2026-01-10", "selftext": "self text " * 40},
        "comments": [{"author": "a", "score": 2, "depth": 0, "body": "comment " * 20}],
        "count": 1})
    page = vwe.visit_website("https://www.reddit.com/r/rust/comments/abc123/x/")
    assert page["source"] == "reddit-archive"
    assert "Thread title" in page["content"]


def test_visit_website_does_not_use_archive_for_other_hosts(monkeypatch):
    import visit_website_enhanced as vwe
    monkeypatch.setattr(vwe, "_fetch", lambda url, referrer=None, cookies=None: CHALLENGE)
    monkeypatch.setattr(vwe, "_fetch_jina", lambda url: None)
    monkeypatch.setattr(vwe, "_fetch_wayback", lambda url: None)
    called = []
    monkeypatch.setattr(ra, "thread", lambda *a, **k: called.append(1) or {"error": "x"})
    out = vwe.visit_website("https://example.com/challenge")
    assert called == []
    assert out.get("source") == "failed"


# ── bridge subcommand ──────────────────────────────────────────────────────

def test_standalone_deep_read_uses_archive(monkeypatch):
    """The standalone deep-read works on raw HTML and bypasses visit_website,
    so it needs its own rung — otherwise a Reddit thread is a 20-char shell."""
    import orchestrator as orch
    shell = ("<html><body><div id='root'></div>"
             "<script src='app.js'></script>Skip to main content</body></html>")
    monkeypatch.setattr(orch.vwe, "_fetch",
                        lambda url, referrer=None, cookies=None: shell)
    monkeypatch.setattr(orch.vwe, "_fetch_reddit_archive",
                        lambda url, max_chars=24000: {
                            "title": "Archived thread",
                            "content": "# Archived thread\n" + "useful comment " * 40})
    deep, _imgs = orch._deep_read_and_extract(
        [{"url": "https://www.reddit.com/r/rust/comments/abc123/x/", "title": "t"}],
        top_n=3, query="useful comment", verbose=False, query_type="general")
    assert deep, "page should survive the relevance filter"
    assert "useful comment" in (deep[0].get("deep_text") or "")


def test_bridge_reddit_search(monkeypatch):
    import webtools_bridge as bridge
    seen = {}
    monkeypatch.setattr(ra, "search",
                        lambda q=None, subreddit=None, limit=25, after=None:
                        seen.update({"q": q, "sub": subreddit, "limit": limit,
                                     "after": after}) or {"count": 0, "posts": []})
    args = types.SimpleNamespace(mode="search", query="async", subreddit="rust",
                                 limit=5, after="2026-01-01", url="")
    out = bridge.cmd_reddit(None, args)
    assert out["count"] == 0
    assert seen == {"q": "async", "sub": "rust", "limit": 5, "after": "2026-01-01"}


def test_bridge_reddit_thread_requires_url(monkeypatch):
    import webtools_bridge as bridge
    args = types.SimpleNamespace(mode="thread", query="", subreddit="",
                                 limit=25, after="", url="")
    assert bridge.cmd_reddit(None, args)["error"] == "no_id"


def test_bridge_reddit_thread_reads(monkeypatch):
    import webtools_bridge as bridge
    monkeypatch.setattr(ra, "thread",
                        lambda url, max_comments=25: {"post": {"id": "abc"}, "count": 3})
    args = types.SimpleNamespace(mode="thread", query="", subreddit="",
                                 limit=25, after="", url="https://www.reddit.com/r/x/comments/abc/y/")
    out = bridge.cmd_reddit(None, args)
    assert out["count"] == 3


def test_bridge_read_does_not_clear_wall_on_archive(monkeypatch, state_dir):
    """Archive content proves the archive works, not that reddit.com is up."""
    import wall_memory as wm
    import webtools_bridge as bridge
    wm._reset_for_tests(str(state_dir / "walls.json"))
    wm.note_wall("www.reddit.com", "cloudflare")

    class _Mod:
        def visit_website_enhanced(self, url, max_chars=8000, cookies=None):
            return {"url": url, "title": "t", "source": "reddit-archive",
                    "text": "archived " * 200}

    args = types.SimpleNamespace(url="https://www.reddit.com/r/x/comments/abc/y/",
                                 max_chars=8000, no_cache=True, no_wayback=True,
                                 cookies="")
    bridge.cmd_read(_Mod(), args)
    entry = wm._load().get("reddit.com") or {}
    assert entry.get("wall_streak") == 1        # still boxed
    assert wm.gate("www.reddit.com")[0] is False
    wm._reset_for_tests()
