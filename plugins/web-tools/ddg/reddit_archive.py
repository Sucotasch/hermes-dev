"""reddit_archive.py — keyless Reddit access through the Arctic Shift archive.

Why this exists
---------------
reddit.com answers plain HTTP clients with Cloudflare/JS walls (one of our
documented limitations). Arctic Shift (github.com/ArthurHeitmann/arctic_shift)
publishes a free, key-less API over Reddit dumps from 2005 onward: post and
comment search, comment trees, subreddit rules/wikis, users.

Licensing: the Arctic Shift repository has **no license**, so no code is taken
from it — this is an independent client that uses the public service. The
research-sources project (MIT) was consulted for its hard-won quirks list
(removal placeholders, wrong-post detection, malformed trees, 429 handling);
no code was copied either, and THIRD_PARTY_NOTICES records both.

Access notes (measured 2026-12 on this machine)
-----------------------------------------------
* plain urllib gets Cloudflare 403 (`error code: 1010`); curl_cffi with a
  current Chrome fingerprint gets 200 — hence the impersonation below;
* rate limits are dynamic; 429 carries `X-RateLimit-Reset` (seconds) — we wait
  at most RATE_WAIT_CAP once, then fail honestly;
* heavy full-text combinations can answer "Query timed out"; one retry with a
  smaller limit is attempted.

Data is a **historical snapshot** (dumps lag the live site) — callers must
label it as such. Fail-open: no import-time network, no exception escapes,
errors come back as ``{"error": "<code>", ...}``.
"""

import json
import re
import time

API = "https://arctic-shift.photon-reddit.com/api"
TIMEOUT = 20.0
TREE_LIMIT = 200
RATE_WAIT_CAP = 10.0
MAX_SELF_LEN = 4000
MAX_BODY_LEN = 1200

_REDDIT_HOST_RE = re.compile(
    r"(?:^|\.)(?:reddit\.com|redd\.it|redditmedia\.com)$", re.I)
_POST_ID_RE = re.compile(r"(?:^t3_|/comments/|^)([a-z0-9]{5,8})(?:[/?#]|$)", re.I)


# ── URL helpers ─────────────────────────────────────────────────────────────

def is_reddit_url(url):
    """True for reddit.com / redd.it hostnames (fail-open: False on error)."""
    try:
        from urllib.parse import urlparse
        host = (urlparse(str(url)).hostname or "").lower()
        return bool(host) and bool(_REDDIT_HOST_RE.search(host))
    except Exception:
        return False


def parse_post_id(url_or_id):
    """Extract a base-36 post id from an id, `t3_<id>` or a /comments/ URL."""
    try:
        value = str(url_or_id or "").strip()
        if not value:
            return None
        if value.lower().startswith("t3_"):
            value = value[3:]
        elif "/comments/" in value:
            value = value.split("/comments/", 1)[1]
        match = _POST_ID_RE.search(value)
        return match.group(1).lower() if match else None
    except Exception:
        return None


# ── transport ───────────────────────────────────────────────────────────────

def _http_get(path, params, timeout=TIMEOUT):
    """(status, payload_or_text, reset_seconds). Never raises."""
    query = "&".join(f"{k}={v}" for k, v in (params or {}).items() if v not in (None, ""))
    url = f"{API}{path}" + (f"?{query}" if query else "")
    try:
        from curl_cffi import requests as curl_requests
    except Exception:
        return 0, "curl_cffi unavailable", None
    try:
        resp = curl_requests.get(url, impersonate="chrome", timeout=timeout)
        reset = resp.headers.get("X-RateLimit-Reset") or resp.headers.get("Retry-After")
        try:
            reset = float(reset)
        except (TypeError, ValueError):
            reset = None
        return resp.status_code, resp.text, reset
    except Exception as exc:                              # noqa: BLE001
        return 0, str(exc)[:200], None


def _request(path, params, timeout=TIMEOUT, retry_timeout=True):
    """GET a JSON endpoint with one 429 wait and one timeout retry.

    Returns ``(payload_dict, None)`` or ``(None, error_dict)``.
    """
    status, body, reset = _http_get(path, params, timeout)
    if status == 429:
        wait = min(reset if reset is not None else RATE_WAIT_CAP, RATE_WAIT_CAP)
        try:
            time.sleep(max(0.0, wait))
        except Exception:
            pass
        status, body, reset = _http_get(path, params, timeout)
        if status == 429:
            return None, {"error": "rate_limited",
                          "detail": f"Arctic Shift rate limit; retry after {reset}s" if reset
                          else "Arctic Shift rate limit"}
    if status == 404:
        return None, {"error": "not_found", "detail": "Arctic Shift has no such object"}
    if status == 0:
        return None, {"error": "unavailable", "detail": str(body)[:200]}
    if status == 403:
        return None, {"error": "blocked", "detail": "Cloudflare refused the archive request"}
    text = body or ""
    # The API answers heavy full-text queries with 422 "Timeout. Maybe slow down
    # a bit" (older docs say "Query timed out"). One slower, smaller retry.
    timed_out = status == 422 or "Query timed out" in text or "Timeout" in text
    if timed_out and retry_timeout:
        smaller = dict(params)
        if "limit" in smaller:
            try:
                smaller["limit"] = max(1, min(int(smaller["limit"]), 10))
            except (TypeError, ValueError):
                smaller["limit"] = 10
        try:
            time.sleep(1.0)                     # "maybe slow down a bit"
        except Exception:
            pass
        return _request(path, smaller, timeout, retry_timeout=False)
    if timed_out:
        return None, {"error": "timeout",
                      "detail": "Arctic Shift timed out; narrow the query "
                                "(subreddit, after/before) or retry later"}
    if status != 200:
        return None, {"error": "http_error", "detail": f"HTTP {status}"}
    try:
        return json.loads(text), None
    except Exception:
        return None, {"error": "bad_response", "detail": text[:120]}


def _iso(created_utc):
    try:
        return time.strftime("%Y-%m-%d", time.gmtime(float(created_utc)))
    except Exception:
        return ""


def _norm_post(row):
    """Normalise one Arctic Shift post row (fail-open per field)."""
    try:
        post_id = row.get("id") or ""
        permalink = row.get("permalink") or (f"/r/{row.get('subreddit')}/comments/{post_id}/"
                                             if row.get("subreddit") and post_id else "")
        selftext = (row.get("selftext") or "")[:MAX_SELF_LEN]
        return {
            "id": post_id,
            "title": (row.get("title") or "").strip(),
            "subreddit": row.get("subreddit") or "",
            "author": row.get("author") or "",
            "score": row.get("score"),
            "num_comments": row.get("num_comments"),
            "date": _iso(row.get("created_utc")),
            "url": row.get("url") or "",
            "permalink": ("https://www.reddit.com" + permalink) if permalink.startswith("/") else permalink,
            "selftext": selftext,
            "removed": (selftext.strip() in ("[removed]", "[deleted]")
                        or bool(row.get("removed_by_category"))),
        }
    except Exception:
        return {"id": "", "title": "", "subreddit": "", "author": "",
                "score": None, "num_comments": None, "date": "", "url": "",
                "permalink": "", "selftext": "", "removed": True}


# ── public API ──────────────────────────────────────────────────────────────

def search(query=None, subreddit=None, sort="desc", limit=25, timeout=TIMEOUT,
           after=None, before=None):
    """Search archived posts. ``query`` becomes the ``title`` keyword filter.

    ``after``/``before`` are ``YYYY-MM-DD`` bounds: the API times out on wide
    full-text queries (422 "Timeout"), and a date window is the reliable fix.
    Returns ``{source, count, posts[], note?}`` or ``{error, detail}``.
    """
    try:
        limit = max(1, min(int(limit or 25), 100))
    except (TypeError, ValueError):
        limit = 25
    params = {"sort": sort, "limit": limit,
              # `permalink` is rejected by the API (verified 2026-12); the
              # canonical URL is rebuilt from subreddit + id in _norm_post.
              "fields": "id,title,subreddit,author,score,num_comments,"
                        "created_utc,url,selftext"}
    if after:
        params["after"] = str(after)
    if before:
        params["before"] = str(before)
    if subreddit:
        # NOT str.lstrip("r/"): that is a character set and turns "rust" into
        # "ust" (a real bug caught by comparing returned subreddits).
        name = str(subreddit).strip()
        if name.lower().startswith("r/"):
            name = name[2:]
        params["subreddit"] = name
    if query:
        params["title"] = str(query).strip()
        if not subreddit:
            # The API rejects a bare keyword: "title requires one of: author,
            # subreddit" (verified 2026-12). Say so instead of guessing a scope.
            return {"source": "arctic-shift", "error": "need_scope",
                    "detail": "keyword search needs a subreddit on this API"}
    payload, error = _request("/posts/search", params, timeout)
    if error and error.get("error") == "timeout" and query and subreddit:
        # The keyword index times out on wide queries (measured: 8-13 s, 422).
        # Fall back to the recent posts of that subreddit and filter locally —
        # slower than an index, but reliable and honest about what happened.
        fb = {k: v for k, v in params.items() if k != "title"}
        fb["limit"] = 100
        payload, fb_error = _request("/posts/search", fb, timeout)
        if fb_error:
            return {"source": "arctic-shift", **fb_error}
        tokens = [t for t in str(query).lower().split() if len(t) > 1]
        rows = [row for row in (payload.get("data") or [])
                if isinstance(row, dict)
                and all(t in (row.get("title") or "").lower() for t in tokens)]
        posts = [_norm_post(row) for row in rows][:limit]
        return {"source": "arctic-shift", "count": len(posts), "posts": posts,
                "note": "keyword index timed out; matched the subreddit's recent "
                        "posts locally instead (archived data)"}
    if error:
        return {"source": "arctic-shift", **error}
    rows = payload.get("data") or []
    posts = [_norm_post(row) for row in rows if isinstance(row, dict)]
    return {"source": "arctic-shift", "count": len(posts), "posts": posts,
            "note": "archived data: dumps lag the live site"}


def _flatten(nodes, depth=0, out=None, limit=None):
    """Depth-first flatten of a comment tree, collapsing `more` nodes."""
    out = [] if out is None else out
    if limit is not None and len(out) >= limit:
        return out
    for node in nodes or []:
        if limit is not None and len(out) >= limit:
            break
        if not isinstance(node, dict):
            continue
        if node.get("kind") == "more":
            count = (node.get("data") or {}).get("count")
            if count:
                out.append({"id": "", "author": "", "score": None, "depth": depth,
                            "body": f"({count} more replies not expanded)",
                            "collapsed": True})
            continue
        data = node.get("data") or {}
        body = (data.get("body") or "").strip()
        if body:
            out.append({
                "id": data.get("id") or "",
                "author": data.get("author") or "",
                "score": data.get("score"),
                "depth": depth,
                "body": body[:MAX_BODY_LEN],
                "collapsed": False,
            })
        replies = ((data.get("replies") or {}).get("data") or {}).get("children") or []
        _flatten(replies, depth + 1, out, limit)
    return out


def thread(url_or_id, max_comments=TREE_LIMIT, timeout=TIMEOUT):
    """Read one archived thread with its comment tree.

    Returns ``{source, post, comments[], count, truncated}`` or
    ``{error, detail}``. ``max_comments`` is capped at TREE_LIMIT.
    """
    post_id = parse_post_id(url_or_id)
    if not post_id:
        return {"error": "no_id",
                "detail": "expected a /comments/<id> URL, t3_<id> or a bare id"}
    try:
        cap = max(1, min(int(max_comments or TREE_LIMIT), TREE_LIMIT))
    except (TypeError, ValueError):
        cap = TREE_LIMIT

    payload, error = _request("/posts/ids", {"ids": post_id}, timeout)
    post = None
    if not error:
        rows = payload.get("data") or []
        if rows and isinstance(rows[0], dict):
            post = _norm_post(rows[0])
    if post is None:
        # Some ids resolve only through the comment index.
        payload, error = _request(
            "/comments/search", {"link_id": f"t3_{post_id}", "limit": 1}, timeout)
        if error and error.get("error") not in ("not_found",):
            return {"source": "arctic-shift", **error}
        post = {"id": post_id, "title": "", "subreddit": "", "author": "",
                "score": None, "num_comments": None, "date": "", "url": "",
                "permalink": f"https://www.reddit.com/comments/{post_id}",
                "selftext": "", "removed": False}

    tree, tree_error = _request(
        "/comments/tree", {"link_id": f"t3_{post_id}", "limit": cap}, timeout)
    if tree_error and tree_error.get("error") not in ("not_found",):
        return {"source": "arctic-shift", **tree_error}
    nodes = (tree or {}).get("data") or []
    comments = _flatten(nodes, limit=cap)
    return {
        "source": "arctic-shift",
        "post": post,
        "comments": comments,
        "count": len(comments),
        "truncated": len(comments) >= cap,
        "note": "archived data: dumps lag the live site",
    }


def _main():
    import sys
    mode = sys.argv[1] if len(sys.argv) > 1 else "search"
    arg = sys.argv[2] if len(sys.argv) > 2 else ""
    if mode == "thread":
        out = thread(arg)
    else:
        out = search(arg or "test", limit=5)
    print(json.dumps(out, ensure_ascii=True)[:2000])
    return 0 if not out.get("error") else 1


if __name__ == "__main__":
    raise SystemExit(_main())
