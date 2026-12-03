---
name: hermes-web-tools
description: >-
  Zero-API web search / page-read / image-search primitives for the DeepSeek
  Harness, bridged from the local Hermes deep-search pipeline. USE FOR: any task
  that needs live web information, source-grounded facts, fetching a specific
  page's text, or finding images — when the harness built-in `web_search` tool
  is unavailable (no DEEPSEEK_API_KEY in this environment). DO NOT USE for
  purely local/file tasks. TRIGGERS: "search the web", "find sources",
  "look up online", "read this page/URL", "fetch that article", "find images
  of", "is there anything online about". Invoke only through the bridge script
  `d:\Arx\Software Downloads\Hermes copy\hermes-dev\webtools_bridge.py`
  (Python 3.12 subprocess); never call the Hermes LLM path — the DeepSeek
  agent synthesizes.
---

# Hermes Web Tools (bridge skill)

## Why this exists
The DeepSeek Harness built-in `web_search` tool is **non-functional in this
environment**: it fails with `DeepSeek search has no API key for "DEEPSEEK_API_KEY"`.
This skill fills that gap with a **free, zero-API** pipeline (DuckDuckGo multi-engine
search + curl_cffi anti-bot fetch + Trafilatura extraction) living in the local
Hermes repo at `d:\Arx\Software Downloads\Hermes copy\hermes-dev\`.

It is a **tool bridge**, not an autonomous researcher. The harness agent decides
queries, reads the returned evidence, and synthesizes the answer. No external/auxiliary
LLM is ever called by the tools — synthesis is 100% agent-side (DeepSeek).

## Runtime
- **Bridge script:** `d:\Arx\Software Downloads\Hermes copy\hermes-dev\webtools_bridge.py`
  (kept inside the Hermes deep-search project directory; read/execute only — the script
  writes its JSON output to the system TEMP dir, the only outside-workspace location the
  harness can write to).
- **Backend:** `d:\Arx\Software Downloads\Hermes copy\hermes-dev\hermes-agent\tools\ddg_search_tool.py`
- **Python:** 3.12 (deps installed: `httpx`, `curl_cffi`, `ddgs`, `bs4`, `lxml`, `trafilatura`)
- The bridge installs a **no-op `tools.registry` stub** so the Hermes wrapper imports
  without the full Hermes framework, then exposes seven subcommands: `search`, `read`,
  `image`, `expand`, `render`, `probe`, `mfetch`.
- **v2 additions:** disk cache, Wayback Machine fallback, newest TLS-impersonation pool
  (chrome136/133a/131 + safari180/184/260), optional NecoBox proxy retry (`--proxy`),
  unique default `--out` per call.
- **v3 (Deno JS engine):** `render` subcommand executes a page's inline JavaScript via
  Deno 2.7.7 + happy-dom (no headless browser). The engine is **vendored in the repo**
  at `hermes-dev\deno\` (`deno.exe` + `deno_cache`, gitignored — see README for the
  one-time copy step); resolution order: `WEB_MEDIA_PARSER_DENO`/`DENO_BIN` env →
  vendored `deno\deno.exe` → web-media-parser bundled `deno.exe` → PATH → `deno`
  Python package. Sandboxed: worker runs with NO `--allow-net/read/write/env`.

### Critical Windows constraint
The Windows console is **cp1251**. Printing non-ASCII to stdout crashes Python
(`UnicodeEncodeError`). Therefore the bridge:
- writes **all real output to a UTF-8 JSON file** (default unique path in `%TEMP%`,
  override with `--out`),
- prints **only an ASCII status line** to stdout.

**Always read the JSON file with the `read` tool, never rely on stdout text.**

## Invocation
Run from a `pwsh` tool call. Use `$env:TEMP` for the output path (the harness can write
there). Since v2 the default `--out` is unique per call, but passing an explicit `--out`
is still recommended so you know where to read the result from.

```powershell
# SEARCH — multi-engine search, returns validated pages WITH extracted text
python "d:\Arx\Software Downloads\Hermes copy\hermes-dev\webtools_bridge.py" search --query "your query" --max-validate 8 --out "$env:TEMP\w_search.json"

# READ — structured content of one specific page (auto Wayback fallback on blocks)
python "d:\Arx\Software Downloads\Hermes copy\hermes-dev\webtools_bridge.py" read --url "https://example.com" --max-chars 8000 --out "$env:TEMP\w_read.json"

# IMAGE — image search (experimental; see Limitations)
python "d:\Arx\Software Downloads\Hermes copy\hermes-dev\webtools_bridge.py" image --query "your query" --out "$env:TEMP\w_image.json"

# EXPAND — Level-2: harvest + fetch new URLs linked from source pages
python "d:\Arx\Software Downloads\Hermes copy\hermes-dev\webtools_bridge.py" expand --query "your query" --urls "https://src1.example,https://src2.example" --max-new-links 10 --out "$env:TEMP\w_expand.json"

# RENDER — fetch a page and execute its INLINE JavaScript (Deno happy-dom),
# then return the post-render text. Use when a page's content is built by
# inline scripts; see Limitations (does NOT help network-bound SPAs).
python "d:\Arx\Software Downloads\Hermes copy\hermes-dev\webtools_bridge.py" render --url "https://example.com" --max-chars 8000 --out "$env:TEMP\w_render.json"

# PROBE — token-cheap claim verification: does the page actually say X?
# Returns MATCH/NO-MATCH + up to 3 short excerpts (~60 tokens) instead of
# a full page. Use to verify facts quickly or to spot-check many URLs.
python "d:\Arx\Software Downloads\Hermes copy\hermes-dev\webtools_bridge.py" probe --url "https://example.com" --claim "some factual claim" --out "$env:TEMP\w_probe.json"

# REDDIT — keyless Reddit search and threads via the Arctic Shift archive.
# Reddit serves Cloudflare/JS walls to plain HTTP; the archive has posts (from
# 2005) and comment trees. Data is a HISTORICAL SNAPSHOT — say so when citing.
# `read` also falls back to this archive automatically for reddit.com URLs.
# Keyword search is best-effort (the index times out on wide queries; the
# client then matches a subreddit's recent posts locally and says so in `note`).
python "d:\Arx\Software Downloads\Hermes copy\hermes-dev\webtools_bridge.py" reddit --mode search --subreddit rust --limit 10 --out "$env:TEMP\w_reddit.json"
python "d:\Arx\Software Downloads\Hermes copy\hermes-dev\webtools_bridge.py" reddit --mode thread --url "https://www.reddit.com/r/rust/comments/<id>/" --limit 100 --out "$env:TEMP\w_thread.json"

# MFETCH — full-browser render via Moli (vendored moli/moli.exe): REAL V8 +
# network, so it renders SPAs (React/Vue/Next.js CSR sites) that the Deno
# happy-dom worker (inline JS only, sandboxed no-net) cannot extract.
# ✅ Moli CAN clear Cloudflare's JS challenge, but only if you let the page
# settle: --moli-settle (default 5000 ms) is passed as moli --delay-ms.
# Measured threshold on Moli 1.1.2: 3000 ms = empty, 5000 ms = full article
# (151k chars, 2/2 runs, ~7 s). Clearing is opportunistic — rapid repeats get
# CF 429, then the call falls back to the read ladder. For hard/geo blocks
# retry with --proxy (mfetch passes it to Moli as --http-proxy).
# ⚠️ REQUIRES sandbox_permissions: danger-full-access on the pwsh call —
# the sandbox blocks Moli's TLS stack (like git's schannel issue); with the
# escalation Moli works for HTTPS. Without it, mfetch degrades to read.
python "d:\Arx\Software Downloads\Hermes copy\hermes-dev\webtools_bridge.py" mfetch --url "https://example.com" --out "$env:TEMP\w_mfetch.json"
```

Optional flags:
- `--proxy` — enable NecoBox proxy retry (`http://127.0.0.1:2080`, override with
  `--proxy-url`) for the whole call; helps on geo/rate-limit blocks.
- `--impersonate newest|legacy` — TLS fingerprint pool (default `newest`).
- `--no-cache` — bypass the disk cache for this call.
- `--no-wayback` — skip the Wayback fallback in `read`.
- `--render-timeout N` (render, default 8 s) — hard cap for the Deno worker.
- `--wait-ms N` (render, default 500) — grace period for page scripts.

## Output schema
**search** → `{ "count": int, "top": [ { handle, url, title, alive, relevance, source_query, text(≤1200) } ] }`
- `relevance` is backend 0–1 topical score. Prefer `alive:true` and higher relevance.
- `handle` (`S1`, `S2`, …) is a compact reference for this result — cite it as
  `S3` instead of pasting the full URL (cheap in agent turns).
- `text` is Trafilatura-extracted body (or snippet fallback). For deeper reading of a
  promising hit, call `read` on its `url`.

**read** → `{ url, title, source("direct"|"jina"|"wayback"|"failed"), chars, text, links[], images[], wayback_ts?, challenge?, blocked? }`
- `text` is the full extracted body (capped at `--max-chars`, default 8000).
- `source:"failed"` means every method (direct → Jina → Wayback) was blocked/empty —
  treat the page as unavailable; do not invent its content.
- `source:"wayback"` means the direct fetch was blocked and the text came from an
  archive.org snapshot (`wayback_ts` = snapshot timestamp). Treat it as historical
  content, not the live page.
- `challenge: true` means the direct fetch returned only an anti-bot interstitial
  (Cloudflare "Just a moment", AWS WAF, etc.) and Wayback had no snapshot either.
  **Do not cite or extract facts from it** — the text field contains the challenge
  HTML/CSS, not real content. Retry with `--proxy` or use a different approach.
- `blocked` is a **stable code** to branch on: `cloudflare | aws_waf | recaptcha |
  login | generic`. Agents can branch on the code instead of matching prose.
- `links`/`images` are extracted outbound URLs (handy for follow-up reading); each
  link carries a compact `handle` (`L1`, `L2`, …) for cheap citation.

**image** → `{ "count": int, "images": [ { url, title, page_url } ] }`
- `url` is a thumbnail or page URL. See Limitations — verify relevance before citing.

**expand** → `{ query, candidates_count, fetched_count, items: [ { url, title, anchor, text, chars, relevance, published } ] }`
- Fetches new URLs harvested from the source pages (saturation-guarded, relevance-scored).

**render** → `{ url, title, source("deno-render"|"moli"|"direct"|"jina"|"wayback"|"failed"), chars, text, links[], images[] }`
- Executes the page's inline JS in Deno happy-dom, then extracts post-render
  title/text/links/images. `source:"deno-render"` means JS execution succeeded.
- Fail-open: if Deno is unavailable or rendering yields nothing, escalates to
  Moli (full browser) when available, then falls back to the plain `read` path
  (`source:"direct"|"jina"|"wayback"|"failed"`).

**mfetch** → `{ url, title, source("moli"|"direct"|"jina"|"wayback"|"failed"), chars, text, challenge?, blocked? }`
- Full-browser render via Moli (`moli/moli.exe`; **not** vendored in git, must
  be placed manually — see README §4). Real V8 + network stack: it executes
  external scripts and renders client-side SPAs that the Deno happy-dom worker
  cannot. It **can** clear Cloudflare's JS challenge when given the settle
  delay (verified), but not reliably under repeated calls (CF 429) — see the
  ✅ note above.
- `--moli-settle N` (default 5000 ms): how long the page may settle before the
  dump — this is what makes challenge clearing work (3000 ms was not enough,
  5000 ms worked; `0` gives a fast, empty result on challenged pages).
  Cost: `mfetch` takes ~7 s. `render`'s escalation forces 0, so the delay
  never stacks on Deno's timeout — use `mfetch` when you need the wait.
- A render shorter than 300 chars is treated as a shell and falls through to
  the `read` ladder (measured: a CF 429 dumped to markdown is ~496 chars and
  carries none of our challenge markers). Add `--no-wayback` to bound that
  fallback (~5 s instead of up to ~60 s with archive.org).
- `source:"moli"` means Moli successfully rendered the page. `challenge` and
  `blocked` fields follow the same semantics as `read`.
- Fail-open: if Moli is unavailable, blocked by the sandbox (common in this
  environment), or returns a challenge shell, falls back to the plain `read`
  ladder. Use `mfetch` when `render` returns a weak/challenge result.

**reddit** → `{ source:"arctic-shift", count, posts[], note? }` (search) or
`{ source:"arctic-shift", post{...}, comments[], count, truncated, note? }` (thread)
- `posts[]`: `{ id, title, subreddit, author, score, num_comments, date, url, permalink, selftext, removed }`.
- `comments[]`: `{ id, author, score, depth, body, collapsed }` — `depth` 0 is top level, `collapsed: true` marks unexpanded `more` nodes.
- Errors are honest codes: `need_scope` (keyword search needs a subreddit), `rate_limited`, `timeout`, `not_found`, `no_id`, `blocked`, `unavailable`.
- `note` says the data is archived. `removed` marks `[removed]`/`[deleted]` posts — never present those as content.

**probe** → `{ url, match(bool), claim, source, chars, excerpts[], blocked?, wayback_ts? }`
- Token-cheap verification: `match:true` + up to 3 short excerpts proves the page
  contains the claim; `match:false` means the exact claim text was NOT found
  (page may still discuss the topic in other words — read it if it matters).
- `match:null` + `blocked` means the page is an anti-bot/login wall — could not
  verify. Retry with `--proxy`.
- Use `probe` instead of `read` when you only need to confirm a fact exists on a
  page (~60 tokens of evidence vs a full 8k-char fetch).

## Caching (v2)
- `search`: 1 h · `read` (strong content): 6 h · `read` (weak/failed): 5 min ·
  `image`: 30 min · `expand`: 1 h · `probe`: 5 min.
- Repeat calls with the same query/URL are **~0.5 s instead of 30–60 s**.
- Weak/failed reads re-expire quickly so a later call retries and can hit Wayback.

## Synthesis discipline (agent-side, mandatory)
1. **Route by intent (`query_type`):** `general | technical | news | historical | comparison | visual | video`.
   - `visual` → also run `image`; everything else → `search` (+ `read` on top hits).
   - `news`/`historical` → add a current-year term mentally for recency.
2. **Coverage gate:** do not answer from a single weak hit. Aim for ≥3 distinct,
   `alive` sources that actually cover the claim. If `search` returns mostly dead/blocked
   pages, broaden the query or add query variants before concluding "nothing online".
3. **Cite everything:** attribute each factual claim to its source URL/index in the same
   sentence. Name the source; avoid "studies show / experts say". Separate grounded facts
   from your own reasoning and label speculation as such. If no source covers a point,
   state that explicitly instead of inventing a reference.
4. **No tool-side LLM:** the tools return raw evidence JSON only. You (DeepSeek) synthesize.
5. **Speed vs depth:** a single `search` is ~30–60s (first time) and usually enough. The
   full `web_deep_research` composite (multi-query Level-1 + Level-2 expansion) takes
   **~3–5 minutes** — only invoke via Hermes directly when shallow search is insufficient.

## Reliability & limitations (honest)
- **`search` — strong and fast.** Multi-engine (DDG/Yahoo/Yandex/Mojeek via `ddgs`).
  Some engines time out (e.g. startpage) — fail-open, others still answer.
- **`read` — works, but ~40–46% of sites block the direct fetch** (Cloudflare/WAF,
  JS-only SPAs, geo/regional blocks). The v2 fallback ladder is:
  direct (newest TLS fingerprints) → Jina → **Wayback Machine**. IMDB-type pages
  that were previously unreadable now come back via `source:"wayback"`.
- **Wayback** only helps when a snapshot exists; exact URLs (e.g. Reddit comment
  threads) are often unarchived — then `source:"failed"` is honest.
- **Privacy (disclosure):** when the direct fetch is blocked or weak, the read
  ladder sends the target URL to `r.jina.ai` (a third-party reader proxy);
  those results are labeled `source:"jina"`. There is no per-call Jina
  off-switch today — if third-party URL disclosure is unacceptable for a task,
  use `search` snippets only.
- **`image` — experimental / noisy in this environment.** Results may include
  off-topic or Bing-redirect thumbnails. Manually verify each image is relevant to the
  query before presenting it; do not treat image hits as authoritative evidence.
- **`render` — honest limits.** happy-dom executes INLINE scripts only; it does NOT
  load external `<script src>` or perform network requests (sandboxed, no `--allow-net`).
  So it helps pages whose content is built by inline JS, but **not** network-bound SPAs
  (Wix/React/Next.js apps that fetch content over the network) — for those it falls back
  to `read`, which is usually equally weak. Verify `source:"deno-render"` before trusting
  the post-JS text.
- **Browser only on demand:** the plain read/render ladder has no browser;
  `mfetch` (vendored Moli) renders real SPAs and needs `danger-full-access`
  escalation in this sandbox. It clears some Cloudflare JS challenges given the
  settle delay (opportunistic — CF 429 under repeat calls); hard/geo blocks are
  retried with `--proxy`, and Wayback remains the fallback (see mfetch).
- **egress works** (confirmed HTTP 200 from duckduckgo), but some hosts rate-limit;
  repeat calls are cache-protected, `--proxy` adds a retry path via local NecoBox.
- **NecoBox proxy** (`127.0.0.1:2080`) is local and free: pass `--proxy` when a site
  rate-limits or geo-blocks the direct fetch.

## Fallback playbook
- Need a page's text but `read` returned `source:"failed"` → `search` the page topic;
  the validation step often already extracted that page's text into a `top` item.
- Page blocked but likely archived → the bridge already tried Wayback; if you know the
  page was different historically, add `--no-cache` to force a retry.
- Need more than 10 hits → raise `--max-validate` (e.g. 20–40); costs time.
- Need depth/sources across subtopics → run several targeted `search` calls in parallel
  (each with its own `--out`), then synthesize; `expand` finds follow-up links.
- Never present `chars:0` / `source:"failed"` content as fact.

## Doctor: self-check when the tools misbehave
When search returns nothing, reads fail repeatedly, or results look systematically
wrong, run this ladder top-down and report honestly which rung is broken. It uses
ONLY the existing subcommands — nothing new is installed.

### 0. Environment (no network, ~2 s)
- Deps present in the invoking Python (no output = OK):
  `python -c "import curl_cffi, ddgs, httpx, bs4"`.
- Cache dir writable: `%TEMP%\hermes_web_cache\` exists (create if missing).
- Wall state: read `%TEMP%\hermes_web_cache\walls.json` if present. An entry with
  `boxed_until` in the future explains a `read` returning `wall.cooldown` — that is
  the wall memory working as designed (honest fast-fail, Wayback still open, the box
  expires by itself). **Never hand-edit the file**; unbox a single host with:
  `python -c "import sys; sys.path.insert(0, r'd:\Arx\Software Downloads\Hermes copy\hermes-dev\plugins\web-tools\ddg'); import wall_memory as wm; wm.reset('<host>')"`

### 1. Primitive checks (live, ~15–60 s each)
```powershell
# search — the engine itself (expect STATUS=OK, count>0)
python "d:\Arx\Software Downloads\Hermes copy\hermes-dev\webtools_bridge.py" search --query "test" --max-validate 3 --out "$env:TEMP\d1.json"
# read — the fetch ladder (expect STATUS=OK, source=direct, chars>0)
python "d:\Arx\Software Downloads\Hermes copy\hermes-dev\webtools_bridge.py" read --url "https://example.com" --no-cache --out "$env:TEMP\d2.json"
# probe — claim verification (expect match=true for THIS exact claim: it matches
# body text, not page titles)
python "d:\Arx\Software Downloads\Hermes copy\hermes-dev\webtools_bridge.py" probe --url "https://example.com" --claim "documentation examples" --no-cache --out "$env:TEMP\d3.json"
```

### 2. Verdict table
| Symptom | Meaning | Action |
|---|---|---|
| all three ERR | network/proxy environment problem | check egress; retry with `--proxy` |
| search ERR, read OK | search-engine rate limit | wait, or retry with `--proxy` |
| read `wall.cooldown` | host boxed by wall memory (by design) | honor `retry_after`; for an A/B rerun the same pwsh call with `$env:HERMES_WALL_MEMORY="0"` before the command |
| read `challenge`/`blocked` | anti-bot wall | `--proxy` → `render` → `mfetch` |
| read `guard.ssrf` | private/internal target blocked by design (SSRF guard) | pass a public http(s) URL; for deliberate local testing set `$env:HERMES_SSRF_GUARD="0"` in the same pwsh call |
| probe `match:false` on real content | claim text genuinely absent from the body | `read` the page; probe is exact-substring on extracted text |
| ranking looks odd | authority/coverage placement factor | A/B: `$env:HERMES_AUTHORITY="0"` in the same pwsh call |
| one read took ~16 s | full ladder ran (direct → Jina → Wayback) | normal; repeats hit the disk cache in ~0.5 s |
| `mfetch` took ~7 s | settle delay (default 5 s) + browser start | normal; `--moli-settle 0` is faster but returns empty on challenged pages |
| images stay small / no full-size upgrade | Imagus sieve rules missing or stale (not vendored — upstream has no license) | auto-fetched on first use; refresh explicitly with `python plugins/web-tools/ddg/sieve_update.py` |
| reddit URL returns `reddit-archive` | direct fetch hit Reddit's wall; the archive answered (by design) | cite it as archived; comments come from the tree. `reddit --mode search` works too |
| reddit `need_scope` | the archive rejects keyword search without a subreddit | pass `--subreddit`, or search the web and `read` the thread URL |

Env kill-switches do not persist between pwsh calls — set and run in ONE invocation,
e.g. `$env:HERMES_WALL_MEMORY="0"; python "<bridge>" read --url ... --out ...`.