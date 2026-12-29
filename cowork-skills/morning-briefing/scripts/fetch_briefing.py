#!/usr/bin/env python3
"""Morning Briefing source manager & multi-source fetcher (pure Python 3 stdlib).

Supports:
  - init: create workspace sources.json from references/sources-catalog.json
  - list-sources: inspect enabled/disabled presets, custom sources, and keywords
  - toggle: enable/disable sources by ID
  - add-source: add/update a custom rss, github_repo, webpage, or hn_algolia source
  - remove-source: remove a custom source (or disable a preset)
  - set-keywords: configure TrendRadar-style include/boost/exclude keywords & goal
  - fetch: concurrently fetch all enabled sources into normalized raw_feed.json
"""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import email.utils
import hashlib
import html
import json
import math
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPT_DIR.parent
DEFAULT_CATALOG_PATH = SKILL_DIR / "references" / "sources-catalog.json"

MAX_RESPONSE_BYTES = 5 * 1024 * 1024  # 5 MB per source safety cap
DEFAULT_TIMEOUT = 12
USER_AGENT = "UmekoMorningBriefing/1.0 (+https://github.com/umeiko/umeko-desktop)"

ALLOWED_CUSTOM_KINDS = {"prompt", "rss", "github_repo", "webpage", "web_extract", "hn_algolia"}
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
SOURCE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,62}$")
TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")
PUNCT_RE = re.compile(r"[^\w\u4e00-\u9fff]+", re.UNICODE)
CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
SCRIPT_STYLE_RE = re.compile(r"<(script|style|noscript|svg|template)\b[^>]*>.*?</\1>", re.I | re.S)
TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "utm_id",
    "ref",
    "ref_src",
    "spm",
    "from",
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
}


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def iso_utc(value: dt.datetime | None = None) -> str:
    target = value or utc_now()
    if target.tzinfo is None:
        target = target.replace(tzinfo=dt.timezone.utc)
    return target.astimezone(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def clean_text(raw: Any, max_len: int = 320) -> str:
    if raw is None:
        return ""
    text = str(raw)
    text = SCRIPT_STYLE_RE.sub(" ", text)
    text = TAG_RE.sub(" ", text)
    text = html.unescape(text)
    text = CONTROL_RE.sub(" ", text)
    text = WS_RE.sub(" ", text).strip()
    if max_len > 0 and len(text) > max_len:
        return text[: max_len - 1].rstrip() + "…"
    return text


def validate_http_url(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        raise ValueError("URL cannot be empty")
    parsed = urllib.parse.urlsplit(raw)
    if parsed.scheme.lower() not in {"http", "https"}:
        raise ValueError(f"Unsupported URL scheme '{parsed.scheme}'; only http:// and https:// are allowed")
    if not parsed.netloc or any(ch.isspace() for ch in raw):
        raise ValueError(f"Invalid URL: {raw}")
    if parsed.username or parsed.password:
        raise ValueError("URLs containing embedded credentials are not allowed")
    return raw


def safe_url_or_empty(url: Any) -> str:
    if not isinstance(url, str):
        return ""
    try:
        return validate_http_url(url)
    except ValueError:
        return ""


def validate_repo(repo: str) -> str:
    cleaned = (repo or "").strip().strip("/")
    if cleaned.lower().startswith("https://github.com/") or cleaned.lower().startswith("http://github.com/"):
        parts = urllib.parse.urlsplit(cleaned).path.strip("/").split("/")
        if len(parts) >= 2:
            cleaned = f"{parts[0]}/{parts[1]}"
    if cleaned.endswith(".git"):
        cleaned = cleaned[:-4]
    if not REPO_RE.match(cleaned) or ".." in cleaned:
        raise ValueError(f"Invalid GitHub repository '{repo}'; expected owner/repo")
    return cleaned


def normalize_url_key(url: str) -> str:
    safe = safe_url_or_empty(url)
    if not safe:
        return ""
    parsed = urllib.parse.urlsplit(safe)
    host = parsed.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    path = parsed.path.rstrip("/") or "/"
    query_pairs = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in TRACKING_PARAMS
    ]
    query_pairs.sort()
    query = urllib.parse.urlencode(query_pairs)
    return urllib.parse.urlunsplit(("", host, path, query, ""))


def normalize_title_key(title: str) -> str:
    lowered = clean_text(title, max_len=240).lower()
    return PUNCT_RE.sub("", lowered)


def parse_timestamp(raw: Any) -> dt.datetime | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, (int, float)):
        try:
            # Handle millisecond epochs gracefully
            ts = float(raw)
            if ts > 1e12:
                ts /= 1000.0
            if ts <= 0:
                return None
            return dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc)
        except (ValueError, OSError, OverflowError):
            return None
    text = str(raw).strip()
    if not text:
        return None
    if text.isdigit():
        return parse_timestamp(int(text))
    # ISO 8601
    try:
        iso = text.replace("Z", "+00:00").replace("z", "+00:00")
        parsed = dt.datetime.fromisoformat(iso)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.astimezone(dt.timezone.utc)
    except ValueError:
        pass
    # RFC 2822 (RSS pubDate)
    try:
        parsed = email.utils.parsedate_to_datetime(text)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.astimezone(dt.timezone.utc)
    except (TypeError, ValueError, IndexError):
        pass
    # Common date-only formats
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y/%m/%d"):
        try:
            return dt.datetime.strptime(text, fmt).replace(tzinfo=dt.timezone.utc)
        except ValueError:
            continue
    return None


def local_name(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[-1].lower()
    if ":" in tag:
        return tag.rsplit(":", 1)[-1].lower()
    return tag.lower()


def load_catalog(catalog_path: Path = DEFAULT_CATALOG_PATH) -> dict[str, Any]:
    with catalog_path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    return data


def build_default_config(catalog_path: Path = DEFAULT_CATALOG_PATH) -> dict[str, Any]:
    catalog = load_catalog(catalog_path)
    sources = []
    for entry in catalog.get("sources", []):
        src = dict(entry)
        src["enabled"] = bool(src.get("defaultEnabled", False))
        src["custom"] = False
        sources.append(src)
    return {
        "version": catalog.get("version", 1),
        "title": catalog.get("title", "Umeko DAILY"),
        "goal": catalog.get("goal", ""),
        "updated_at": iso_utc(),
        "keywords": {
            "include": list(catalog.get("keywords", {}).get("include", [])),
            "boost": list(catalog.get("keywords", {}).get("boost", [])),
            "exclude": list(catalog.get("keywords", {}).get("exclude", [])),
        },
        "categories": dict(catalog.get("categories", {})),
        "sources": sources,
    }


def ensure_config(config_path: Path, auto_init: bool = True) -> dict[str, Any]:
    if not config_path.exists():
        if not auto_init:
            raise FileNotFoundError(f"Config not found: {config_path}. Run 'init --config {config_path}' first.")
        cfg = build_default_config()
        save_config(config_path, cfg)
        return cfg
    with config_path.open("r", encoding="utf-8") as fh:
        cfg = json.load(fh)
    cfg.setdefault("keywords", {})
    cfg["keywords"].setdefault("include", [])
    cfg["keywords"].setdefault("boost", [])
    cfg["keywords"].setdefault("exclude", [])
    cfg.setdefault("sources", [])
    cfg.setdefault("categories", load_catalog().get("categories", {}))
    return cfg


def save_config(config_path: Path, cfg: dict[str, Any]) -> None:
    cfg["updated_at"] = iso_utc()
    config_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = config_path.with_suffix(config_path.suffix + ".tmp")
    with tmp_path.open("w", encoding="utf-8") as fh:
        json.dump(cfg, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp_path, config_path)


class BriefingRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urlsplit(validate_http_url(newurl))
        if target.path.lower().startswith("/proxycontrolwarn/"):
            raise ValueError("Gateway access notice. Check the source with web_tools_config.")
        if req.type == "https" and target.scheme != "https":
            raise ValueError("Refusing an insecure redirect from HTTPS")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def briefing_opener():
    version = os.environ.get("UMEKO_BRIEFING_TLS_VERSION", "auto")
    if version not in ("auto", "1.2"):
        raise ValueError("Briefing TLS settings unavailable. Check web_tools_config.")
    handlers = [BriefingRedirect()]
    if version == "1.2":
        context = ssl.create_default_context()
        context.minimum_version = context.maximum_version = ssl.TLSVersion.TLSv1_2
        context.set_alpn_protocols(["http/1.1"])
        handlers.append(urllib.request.HTTPSHandler(context=context))
    return urllib.request.build_opener(*handlers)


def http_get(
    url: str,
    timeout: int = DEFAULT_TIMEOUT,
    accept: str = "application/atom+xml, application/rss+xml, application/xml, application/json, text/html;q=0.9, */*;q=0.8",
    extra_headers: dict[str, str] | None = None,
) -> tuple[bytes, str, int]:
    validated = validate_http_url(url)
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": accept,
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    if extra_headers:
        headers.update(extra_headers)
    req = urllib.request.Request(validated, headers=headers, method="GET")
    # Keep urllib's default system/environment proxy handling.
    with briefing_opener().open(req, timeout=timeout) as resp:
        final_url = resp.geturl()
        status = getattr(resp, "status", 200)
        data = resp.read(MAX_RESPONSE_BYTES + 1)
        if len(data) > MAX_RESPONSE_BYTES:
            data = data[:MAX_RESPONSE_BYTES]
        return data, final_url, status


def decode_bytes(raw: bytes) -> str:
    for enc in ("utf-8", "utf-8-sig", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def parse_xml_root(raw: bytes) -> ET.Element:
    text = decode_bytes(raw)
    text = CONTROL_RE.sub("", text).lstrip("\ufeff \t\r\n")
    try:
        return ET.fromstring(text)
    except ET.ParseError as exc:
        # Try escaping bare ampersands common in some feeds
        repaired = re.sub(r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9A-Fa-f]+);)", "&amp;", text)
        try:
            return ET.fromstring(repaired)
        except ET.ParseError:
            raise exc


def extract_atom_link(entry: ET.Element, base_url: str = "") -> str:
    fallback = ""
    for child in entry:
        if local_name(child.tag) == "link":
            href = (child.attrib.get("href") or "").strip()
            rel = (child.attrib.get("rel") or "alternate").lower()
            if not href and child.text:
                href = child.text.strip()
            if href and base_url:
                href = urllib.parse.urljoin(base_url, href)
            safe = safe_url_or_empty(href)
            if not safe:
                continue
            if rel == "alternate":
                return safe
            if not fallback:
                fallback = safe
    return fallback


def parse_feed_items(raw: bytes, source: dict[str, Any], subtype: str | None = None) -> list[dict[str, Any]]:
    root = parse_xml_root(raw)
    tag = local_name(root.tag)
    base_url = safe_url_or_empty(source.get("url", ""))
    items: list[dict[str, Any]] = []

    if tag == "feed":
        # Atom 1.0
        for entry in root:
            if local_name(entry.tag) != "entry":
                continue
            title = ""
            summary = ""
            pub_raw = ""
            author = ""
            for child in entry:
                cn = local_name(child.tag)
                if cn == "title" and not title:
                    title = clean_text("".join(child.itertext()), max_len=240)
                elif cn in {"summary", "content"} and (not summary or cn == "summary"):
                    summary = clean_text("".join(child.itertext()), max_len=360)
                elif cn in {"published", "updated"} and (not pub_raw or cn == "published"):
                    pub_raw = (child.text or "").strip()
                elif cn == "author":
                    for ac in child:
                        if local_name(ac.tag) == "name" and ac.text:
                            author = clean_text(ac.text, max_len=80)
                            break
            link = extract_atom_link(entry, base_url=base_url)
            if not title:
                continue
            ts = parse_timestamp(pub_raw)
            item: dict[str, Any] = {
                "title": title,
                "url": link,
                "summary": summary,
                "published_at": iso_utc(ts) if ts else "",
                "source_id": source["id"],
                "source_name": source.get("name", source["id"]),
                "category": source.get("category", "custom"),
                "weight": int(source.get("weight", 70)),
            }
            if author:
                item["author"] = author
            if subtype:
                item["update_type"] = subtype
            items.append(item)
        return items

    # RSS 2.0 / RDF 1.0
    candidates = []
    for elem in root.iter():
        if local_name(elem.tag) == "item":
            candidates.append(elem)

    for node in candidates:
        title = ""
        link = ""
        summary = ""
        pub_raw = ""
        author = ""
        for child in node:
            cn = local_name(child.tag)
            if cn == "title" and not title:
                title = clean_text("".join(child.itertext()), max_len=240)
            elif cn == "link" and not link:
                href = (child.attrib.get("href") or child.text or "").strip()
                if href and base_url:
                    href = urllib.parse.urljoin(base_url, href)
                link = safe_url_or_empty(href)
            elif cn in {"description", "encoded", "summary", "content"} and (not summary or cn == "description"):
                summary = clean_text("".join(child.itertext()), max_len=360)
            elif cn in {"pubdate", "date", "published", "updated"} and not pub_raw:
                pub_raw = (child.text or "").strip()
            elif cn in {"author", "creator"} and not author:
                author = clean_text(child.text or "", max_len=80)
        if not title:
            continue
        ts = parse_timestamp(pub_raw)
        item = {
            "title": title,
            "url": link,
            "summary": summary,
            "published_at": iso_utc(ts) if ts else "",
            "source_id": source["id"],
            "source_name": source.get("name", source["id"]),
            "category": source.get("category", "custom"),
            "weight": int(source.get("weight", 70)),
        }
        if author:
            item["author"] = author
        if subtype:
            item["update_type"] = subtype
        items.append(item)
    return items


def github_headers() -> dict[str, str]:
    headers = {"Accept": "application/vnd.github+json"}
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token.strip()}"
    return headers


def fetch_github_repo(source: dict[str, Any], timeout: int) -> tuple[list[dict[str, Any]], bool, str]:
    repo = validate_repo(source.get("repo") or source.get("url", ""))
    items: list[dict[str, Any]] = []
    degraded = False
    notes: list[str] = []
    gh_hdrs = github_headers()
    api_errors: list[str] = []

    # 1. Releases via GitHub REST API (keep ONLY the latest 1-2 stable semver releases, skip prereleases/asset tags)
    try:
        raw, _, _ = http_get(
            f"https://api.github.com/repos/{repo}/releases?per_page=8",
            timeout=timeout,
            extra_headers=gh_hdrs,
        )
        releases = json.loads(decode_bytes(raw))
        if isinstance(releases, list):
            kept_releases = 0
            for rel in releases:
                if rel.get("draft") or rel.get("prerelease"):
                    continue
                tag_name = clean_text(rel.get("tag_name") or "", max_len=60)
                if not re.match(r"^v?\d+\.\d+", tag_name):
                    continue
                name = clean_text(rel.get("name") or tag_name or "Release", max_len=180)
                title = f"{tag_name} · {name}" if tag_name and tag_name not in name else name
                body = clean_text(rel.get("body") or "", max_len=900)
                ts = parse_timestamp(rel.get("published_at") or rel.get("created_at"))
                items.append(
                    {
                        "title": title,
                        "url": safe_url_or_empty(rel.get("html_url") or f"https://github.com/{repo}/releases"),
                        "summary": body or f"GitHub Release {tag_name}",
                        "published_at": iso_utc(ts) if ts else "",
                        "source_id": source["id"],
                        "source_name": source.get("name", repo),
                        "category": source.get("category", "umeko"),
                        "weight": int(source.get("weight", 100)) + 10,
                        "update_type": "release",
                        "version": tag_name,
                        "prerelease": False,
                        "repo": repo,
                    }
                )
                kept_releases += 1
                if kept_releases >= 2:
                    break
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError) as exc:
        api_errors.append(f"releases API: {exc}")

    # 2. Recent merged PRs via GitHub REST API
    try:
        raw, _, _ = http_get(
            f"https://api.github.com/repos/{repo}/pulls?state=closed&sort=updated&direction=desc&per_page=12",
            timeout=timeout,
            extra_headers=gh_hdrs,
        )
        pulls = json.loads(decode_bytes(raw))
        if isinstance(pulls, list):
            for pr in pulls:
                merged_at = pr.get("merged_at")
                if not merged_at:
                    continue
                number = pr.get("number")
                pr_title = clean_text(pr.get("title") or f"PR #{number}", max_len=200)
                body = clean_text(pr.get("body") or "", max_len=360)
                ts = parse_timestamp(merged_at)
                author = ""
                if isinstance(pr.get("user"), dict):
                    author = clean_text(pr["user"].get("login") or "", max_len=60)
                items.append(
                    {
                        "title": f"PR #{number}: {pr_title}" if number else pr_title,
                        "url": safe_url_or_empty(pr.get("html_url") or ""),
                        "summary": body or f"Merged pull request in {repo}",
                        "published_at": iso_utc(ts) if ts else "",
                        "source_id": source["id"],
                        "source_name": source.get("name", repo),
                        "category": source.get("category", "umeko"),
                        "weight": int(source.get("weight", 100)) + 4,
                        "update_type": "pr",
                        "author": author,
                        "repo": repo,
                    }
                )
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError) as exc:
        api_errors.append(f"pulls API: {exc}")

    # 3. Recent commits via GitHub REST API
    try:
        raw, _, _ = http_get(
            f"https://api.github.com/repos/{repo}/commits?per_page=12",
            timeout=timeout,
            extra_headers=gh_hdrs,
        )
        commits = json.loads(decode_bytes(raw))
        if isinstance(commits, list):
            for c in commits:
                commit_obj = c.get("commit") or {}
                message = (commit_obj.get("message") or "").strip()
                first_line = clean_text(message.splitlines()[0] if message else "Commit", max_len=200)
                rest = clean_text(" ".join(message.splitlines()[1:]), max_len=300)
                sha = (c.get("sha") or "")[:7]
                author_info = commit_obj.get("author") or {}
                ts = parse_timestamp(author_info.get("date"))
                author = clean_text(author_info.get("name") or "", max_len=60)
                items.append(
                    {
                        "title": first_line,
                        "url": safe_url_or_empty(c.get("html_url") or ""),
                        "summary": rest or f"Commit {sha} on {repo}",
                        "published_at": iso_utc(ts) if ts else "",
                        "source_id": source["id"],
                        "source_name": source.get("name", repo),
                        "category": source.get("category", "umeko"),
                        "weight": int(source.get("weight", 100)),
                        "update_type": "commit",
                        "sha": sha,
                        "author": author,
                        "repo": repo,
                    }
                )
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError) as exc:
        api_errors.append(f"commits API: {exc}")

    # Atom fallback when REST API failed (e.g. 403/429 rate limit)
    if api_errors and not items:
        degraded = True
        notes.append("GitHub REST API 受限，已回退到 Atom feed")
        fallback_items: list[dict[str, Any]] = []
        try:
            rel_raw, _, _ = http_get(f"https://github.com/{repo}/releases.atom", timeout=timeout)
            rel_items = parse_feed_items(rel_raw, source, subtype="release")
            for it in rel_items[:8]:
                it["repo"] = repo
                it["weight"] = int(source.get("weight", 100)) + 8
                fallback_items.append(it)
        except Exception as exc:
            notes.append(f"releases.atom 失败: {exc}")

        commit_loaded = False
        for branch in ("main", "master"):
            try:
                com_raw, _, _ = http_get(f"https://github.com/{repo}/commits/{branch}.atom", timeout=timeout)
                com_items = parse_feed_items(com_raw, source, subtype="commit")
                for it in com_items[:12]:
                    it["repo"] = repo
                    fallback_items.append(it)
                commit_loaded = True
                break
            except Exception:
                continue
        if not commit_loaded:
            notes.append("commits Atom feed 获取失败")

        items = fallback_items
        if not items:
            raise RuntimeError("; ".join(api_errors + notes))
    elif api_errors:
        degraded = True
        notes.append("部分 GitHub 接口受限: " + "; ".join(api_errors))

    return items, degraded, " | ".join(notes)


def fetch_hn_algolia(source: dict[str, Any], timeout: int, hours: int) -> tuple[list[dict[str, Any]], bool, str]:
    base_url = validate_http_url(
        source.get("url") or "https://hn.algolia.com/api/v1/search_by_date?tags=story&hitsPerPage=20&query=AI"
    )
    query = source.get("query")
    parsed = urllib.parse.urlsplit(base_url)
    params = dict(urllib.parse.parse_qsl(parsed.query, keep_blank_values=True))
    if query and "query" not in params:
        params["query"] = query
    params.setdefault("tags", "story")
    params.setdefault("hitsPerPage", "25")
    url = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urllib.parse.urlencode(params), ""))

    raw, _, _ = http_get(url, timeout=timeout, accept="application/json")
    payload = json.loads(decode_bytes(raw))
    hits = payload.get("hits") or []
    items: list[dict[str, Any]] = []
    for hit in hits:
        title = clean_text(hit.get("title") or hit.get("story_title") or "", max_len=240)
        if not title:
            continue
        object_id = str(hit.get("objectID") or "").strip()
        hn_url = f"https://news.ycombinator.com/item?id={object_id}" if object_id else ""
        story_url = safe_url_or_empty(hit.get("url") or "") or hn_url
        points = int(hit.get("points") or 0)
        comments = int(hit.get("num_comments") or 0)
        ts = parse_timestamp(hit.get("created_at") or hit.get("created_at_i"))
        summary_parts = []
        if points:
            summary_parts.append(f"{points} points")
        if comments:
            summary_parts.append(f"{comments} comments")
        author = clean_text(hit.get("author") or "", max_len=60)
        if author:
            summary_parts.append(f"by {author}")
        story_text = clean_text(hit.get("story_text") or "", max_len=240)
        summary = " · ".join(summary_parts)
        if story_text:
            summary = f"{summary} — {story_text}" if summary else story_text
        item: dict[str, Any] = {
            "title": title,
            "url": story_url,
            "discussion_url": hn_url,
            "summary": summary or "Hacker News AI story",
            "published_at": iso_utc(ts) if ts else "",
            "source_id": source["id"],
            "source_name": source.get("name", "Hacker News"),
            "category": source.get("category", "ai"),
            "weight": int(source.get("weight", 84)),
            "metrics": {"points": points, "comments": comments},
        }
        if author:
            item["author"] = author
        items.append(item)
    return items, False, ""


def fetch_github_trending_ai(source: dict[str, Any], timeout: int) -> tuple[list[dict[str, Any]], bool, str]:
    since_created = (utc_now() - dt.timedelta(days=30)).strftime("%Y-%m-%d")
    query = source.get("query") or f"created:>{since_created} (ai OR llm OR agent OR mcp) stars:>20"
    params = urllib.parse.urlencode({"q": query, "sort": "stars", "order": "desc", "per_page": "15"})
    url = f"https://api.github.com/search/repositories?{params}"

    raw, _, _ = http_get(url, timeout=timeout, extra_headers=github_headers())
    payload = json.loads(decode_bytes(raw))
    repos = payload.get("items") or []
    note = ""
    degraded = False

    if not repos:
        # Broader fallback query
        since_pushed = (utc_now() - dt.timedelta(days=7)).strftime("%Y-%m-%d")
        fb_params = urllib.parse.urlencode(
            {"q": f"pushed:>{since_pushed} topic:llm stars:>200", "sort": "stars", "order": "desc", "per_page": "12"}
        )
        raw, _, _ = http_get(
            f"https://api.github.com/search/repositories?{fb_params}",
            timeout=timeout,
            extra_headers=github_headers(),
        )
        payload = json.loads(decode_bytes(raw))
        repos = payload.get("items") or []
        degraded = True
        note = "近期新建仓库结果较少，已扩展至近期活跃高星 LLM 项目"

    items: list[dict[str, Any]] = []
    for repo in repos:
        full_name = clean_text(repo.get("full_name") or "", max_len=140)
        if not full_name:
            continue
        desc = clean_text(repo.get("description") or "", max_len=280)
        stars = int(repo.get("stargazers_count") or 0)
        forks = int(repo.get("forks_count") or 0)
        lang = clean_text(repo.get("language") or "", max_len=40)
        meta_bits = [f"★ {stars:,}"]
        if lang:
            meta_bits.append(lang)
        if forks:
            meta_bits.append(f"forks {forks:,}")
        summary = f"{desc}（{' · '.join(meta_bits)}）" if desc else " · ".join(meta_bits)
        ts = parse_timestamp(repo.get("pushed_at") or repo.get("created_at"))
        items.append(
            {
                "title": full_name,
                "url": safe_url_or_empty(repo.get("html_url") or ""),
                "summary": summary,
                "published_at": iso_utc(ts) if ts else "",
                "source_id": source["id"],
                "source_name": source.get("name", "GitHub · AI 热门项目"),
                "category": source.get("category", "opensource"),
                "weight": int(source.get("weight", 80)),
                "metrics": {"stars": stars, "forks": forks},
                "language": lang,
            }
        )
    return items, degraded, note


def fetch_v2ex_hot(source: dict[str, Any], timeout: int) -> tuple[list[dict[str, Any]], bool, str]:
    url = validate_http_url(source.get("url") or "https://www.v2ex.com/api/topics/hot.json")
    raw, _, _ = http_get(url, timeout=timeout, accept="application/json")
    topics = json.loads(decode_bytes(raw))
    if not isinstance(topics, list):
        raise ValueError("Unexpected V2EX response format")
    items: list[dict[str, Any]] = []
    for t in topics[:20]:
        title = clean_text(t.get("title") or "", max_len=240)
        if not title:
            continue
        node = t.get("node") if isinstance(t.get("node"), dict) else {}
        node_title = clean_text(node.get("title") or "", max_len=40)
        replies = int(t.get("replies") or 0)
        content = clean_text(t.get("content") or "", max_len=220)
        meta = []
        if node_title:
            meta.append(node_title)
        if replies:
            meta.append(f"{replies} 回复")
        summary = " · ".join(meta)
        if content:
            summary = f"{summary} — {content}" if summary else content
        ts = parse_timestamp(t.get("created") or t.get("last_modified"))
        items.append(
            {
                "title": title,
                "url": safe_url_or_empty(t.get("url") or ""),
                "summary": summary or "V2EX 热门话题",
                "published_at": iso_utc(ts) if ts else "",
                "source_id": source["id"],
                "source_name": source.get("name", "V2EX 热门"),
                "category": source.get("category", "community"),
                "weight": int(source.get("weight", 70)),
                "metrics": {"replies": replies},
            }
        )
    return items, False, ""


def fetch_sixty_sec(source: dict[str, Any], timeout: int) -> tuple[list[dict[str, Any]], bool, str]:
    url = validate_http_url(source.get("url") or "https://60s.viki.moe/v2/60s")
    raw, _, _ = http_get(url, timeout=timeout, accept="application/json")
    payload = json.loads(decode_bytes(raw))
    data = payload.get("data")
    news_list: list[str] = []
    date_str = ""
    page_link = safe_url_or_empty(source.get("url") or "")
    tip = ""

    if isinstance(data, dict):
        raw_news = data.get("news") or []
        if isinstance(raw_news, list):
            news_list = [clean_text(x, max_len=240) for x in raw_news if clean_text(x, max_len=240)]
        date_str = clean_text(data.get("date") or "", max_len=40)
        tip = clean_text(data.get("tip") or "", max_len=160)
        page_link = safe_url_or_empty(data.get("link") or "") or page_link
    elif isinstance(data, list):
        news_list = [clean_text(x, max_len=240) for x in data if clean_text(x, max_len=240)]

    if not news_list:
        raise ValueError("Empty 60s news list")

    ts = parse_timestamp(date_str) or utc_now()
    items: list[dict[str, Any]] = []
    for idx, line in enumerate(news_list[:15], start=1):
        items.append(
            {
                "title": line,
                "url": page_link,
                "summary": tip if idx == 1 and tip else f"60秒看世界 · {date_str or '今日'} 第 {idx} 条",
                "published_at": iso_utc(ts),
                "source_id": source["id"],
                "source_name": source.get("name", "60秒看世界"),
                "category": source.get("category", "general"),
                "weight": int(source.get("weight", 68)),
            }
        )
    return items, False, ""


def extract_meta_content(page_html: str, *names: str) -> str:
    lowered_names = {n.lower() for n in names}
    for match in re.finditer(r"<meta\b([^>]*)>", page_html, re.I | re.S):
        attrs_raw = match.group(1)
        attrs: dict[str, str] = {}
        for am in re.finditer(r'([a-zA-Z_:.-]+)\s*=\s*("([^"]*)"|\'([^\']*)\'|([^\s"\'=<>`]+))', attrs_raw):
            key = am.group(1).lower()
            val = am.group(3) if am.group(3) is not None else (am.group(4) if am.group(4) is not None else am.group(5))
            attrs[key] = html.unescape(val or "")
        name_val = (attrs.get("property") or attrs.get("name") or "").lower()
        if name_val in lowered_names and attrs.get("content"):
            return clean_text(attrs["content"], max_len=320)
    return ""


def fetch_webpage(source: dict[str, Any], timeout: int) -> tuple[list[dict[str, Any]], bool, str]:
    url = validate_http_url(source.get("url") or "")
    raw, final_url, _ = http_get(url, timeout=timeout, accept="text/html,application/xhtml+xml,*/*;q=0.8")
    page_html = decode_bytes(raw)
    title_match = re.search(r"<title\b[^>]*>(.*?)</title>", page_html, re.I | re.S)
    title = extract_meta_content(page_html, "og:title", "twitter:title")
    if not title and title_match:
        title = clean_text(title_match.group(1), max_len=200)
    if not title:
        title = source.get("name") or urllib.parse.urlsplit(url).netloc

    desc = extract_meta_content(page_html, "og:description", "description", "twitter:description")
    if not desc:
        body_match = re.search(r"<main\b[^>]*>(.*?)</main>", page_html, re.I | re.S) or re.search(
            r"<article\b[^>]*>(.*?)</article>", page_html, re.I | re.S
        ) or re.search(r"<body\b[^>]*>(.*?)</body>", page_html, re.I | re.S)
        body_text = clean_text(body_match.group(1) if body_match else page_html, max_len=360)
        desc = body_text

    item = {
        "title": title,
        "url": safe_url_or_empty(final_url) or url,
        "summary": desc or f"Snapshot from {urllib.parse.urlsplit(url).netloc}",
        "published_at": iso_utc(),
        "source_id": source["id"],
        "source_name": source.get("name", source["id"]),
        "category": source.get("category", "custom"),
        "weight": int(source.get("weight", 72)),
    }
    return [item], False, ""


def fetch_one_source(source: dict[str, Any], timeout: int, hours: int) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    started = time.monotonic()
    src_id = source.get("id", "unknown")
    src_name = source.get("name", src_id)
    kind = source.get("kind", "rss")
    fetched_at = iso_utc()

    try:
        if kind == "github_repo":
            items, degraded, note = fetch_github_repo(source, timeout)
        elif kind == "hn_algolia":
            items, degraded, note = fetch_hn_algolia(source, timeout, hours)
        elif kind == "github_trending_ai":
            items, degraded, note = fetch_github_trending_ai(source, timeout)
        elif kind == "v2ex_hot":
            items, degraded, note = fetch_v2ex_hot(source, timeout)
        elif kind == "sixty_sec":
            items, degraded, note = fetch_sixty_sec(source, timeout)
        elif kind == "webpage":
            items, degraded, note = fetch_webpage(source, timeout)
        elif kind == "rss":
            raw, _, _ = http_get(source.get("url", ""), timeout=timeout)
            items = parse_feed_items(raw, source)
            degraded, note = False, ""
        else:
            raise ValueError(f"Unsupported source kind: {kind}")

        duration_ms = int((time.monotonic() - started) * 1000)
        status = {
            "id": src_id,
            "name": src_name,
            "kind": kind,
            "category": source.get("category", "custom"),
            "url": safe_url_or_empty(source.get("url", "")),
            "status": "ok",
            "degraded": degraded,
            "note": note,
            "error": "",
            "count": len(items),
            "fetched_at": fetched_at,
            "duration_ms": duration_ms,
        }
        return status, items
    except Exception as exc:
        duration_ms = int((time.monotonic() - started) * 1000)
        status = {
            "id": src_id,
            "name": src_name,
            "kind": kind,
            "category": source.get("category", "custom"),
            "url": safe_url_or_empty(source.get("url", "")),
            "status": "error",
            "degraded": True,
            "note": "",
            "error": clean_text(str(exc), max_len=240),
            "count": 0,
            "fetched_at": fetched_at,
            "duration_ms": duration_ms,
        }
        return status, []


def match_keywords(text: str, keywords: list[str]) -> list[str]:
    if not keywords:
        return []
    haystack = text.lower()
    matched: list[str] = []
    for kw in keywords:
        needle = kw.strip().lower()
        if not needle:
            continue
        if len(needle) <= 3 and needle.isascii() and needle.isalpha():
            if re.search(rf"\b{re.escape(needle)}\b", haystack):
                matched.append(kw)
        elif needle in haystack:
            matched.append(kw)
    return matched


def score_item(item: dict[str, Any], hours: int, boost_kws: list[str], now: dt.datetime) -> tuple[int, list[str]]:
    base = float(item.get("weight", 70))
    ts = parse_timestamp(item.get("published_at"))
    recency = 0.0
    if ts is not None:
        age_hours = max(0.0, (now - ts).total_seconds() / 3600.0)
        if age_hours <= hours:
            recency = 32.0 * (1.0 - (age_hours / max(hours, 1)) * 0.65)
        else:
            # Gentle tail so recent-but-slightly-older releases remain ranked coherently
            recency = max(0.0, 10.0 - (age_hours - hours) / 24.0)

    metrics = item.get("metrics") if isinstance(item.get("metrics"), dict) else {}
    engagement = 0.0
    if metrics.get("points"):
        engagement += min(18.0, math.log1p(max(0, int(metrics["points"]))) * 3.0)
    if metrics.get("comments"):
        engagement += min(10.0, math.log1p(max(0, int(metrics["comments"]))) * 2.0)
    if metrics.get("stars"):
        engagement += min(18.0, math.log1p(max(0, int(metrics["stars"]))) * 2.0)
    if metrics.get("replies"):
        engagement += min(10.0, math.log1p(max(0, int(metrics["replies"]))) * 2.2)

    haystack = f"{item.get('title', '')} {item.get('summary', '')}"
    matched_boost = match_keywords(haystack, boost_kws)
    boost_bonus = min(36.0, len(matched_boost) * 12.0)

    total = int(round(min(150.0, base + recency + engagement + boost_bonus)))
    return total, matched_boost


def deduplicate_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen_urls: set[str] = set()
    seen_titles: set[str] = set()
    result: list[dict[str, Any]] = []

    for item in items:
        uk = normalize_url_key(item.get("url", ""))
        tk = normalize_title_key(item.get("title", ""))
        if uk and uk in seen_urls and item.get("source_id") != "zh-60s":
            continue
        if tk and len(tk) >= 8 and tk in seen_titles:
            continue
        if uk and item.get("source_id") != "zh-60s":
            seen_urls.add(uk)
        if tk and len(tk) >= 8:
            seen_titles.add(tk)
        result.append(item)
    return result


def parse_keyword_arg(values: list[str] | None) -> list[str]:
    if not values:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for raw in values:
        for part in re.split(r"[,，\n;；]+", raw):
            kw = part.strip()
            if kw and kw.lower() not in seen:
                seen.add(kw.lower())
                out.append(kw)
    return out


# ---------------------------------------------------------------------------
# Subcommand handlers
# ---------------------------------------------------------------------------


def cmd_init(args: argparse.Namespace) -> int:
    config_path = Path(args.config).expanduser()
    if config_path.exists() and not args.reset:
        cfg = ensure_config(config_path)
        enabled_count = sum(1 for s in cfg["sources"] if s.get("enabled"))
        print(
            json.dumps(
                {
                    "status": "exists",
                    "config": str(config_path),
                    "total_sources": len(cfg["sources"]),
                    "enabled_sources": enabled_count,
                    "message": "Existing sources.json preserved (pass --reset to overwrite).",
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    cfg = build_default_config()
    save_config(config_path, cfg)
    enabled_count = sum(1 for s in cfg["sources"] if s.get("enabled"))
    print(
        json.dumps(
            {
                "status": "initialized" if not args.reset else "reset",
                "config": str(config_path),
                "total_sources": len(cfg["sources"]),
                "enabled_sources": enabled_count,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_list_sources(args: argparse.Namespace) -> int:
    config_path = Path(args.config).expanduser()
    cfg = ensure_config(config_path)
    if args.format == "table":
        print(f"Config: {config_path}")
        if cfg.get("goal"):
            print(f"Goal: {cfg['goal']}")
        kw = cfg.get("keywords", {})
        print(
            f"Keywords: include={kw.get('include', [])} | boost={kw.get('boost', [])} | exclude={kw.get('exclude', [])}"
        )
        print("-" * 88)
        print(f"{'ON':<4} {'TYPE':<8} {'ID':<18} {'KIND':<19} {'CAT':<12} NAME")
        print("-" * 88)
        for s in cfg["sources"]:
            on = "[x]" if s.get("enabled") else "[ ]"
            origin = "custom" if s.get("custom") else "preset"
            print(
                f"{on:<4} {origin:<8} {s.get('id',''):<18} {s.get('kind',''):<19} {s.get('category',''):<12} {s.get('name','')}"
            )
        return 0

    print(
        json.dumps(
            {
                "config": str(config_path),
                "goal": cfg.get("goal", ""),
                "keywords": cfg.get("keywords", {}),
                "sources": cfg["sources"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_toggle(args: argparse.Namespace) -> int:
    config_path = Path(args.config).expanduser()
    cfg = ensure_config(config_path)
    enable_ids = set(parse_keyword_arg(args.enable))
    disable_ids = set(parse_keyword_arg(args.disable))
    if not enable_ids and not disable_ids:
        print("Error: specify --enable and/or --disable with source IDs.", file=sys.stderr)
        return 2

    by_id = {s["id"]: s for s in cfg["sources"]}
    changed: list[str] = []
    unknown: list[str] = []

    for sid in sorted(enable_ids):
        if sid in by_id:
            by_id[sid]["enabled"] = True
            changed.append(f"+{sid}")
        else:
            unknown.append(sid)
    for sid in sorted(disable_ids):
        if sid in by_id:
            by_id[sid]["enabled"] = False
            changed.append(f"-{sid}")
        else:
            unknown.append(sid)

    save_config(config_path, cfg)
    print(
        json.dumps(
            {
                "config": str(config_path),
                "changed": changed,
                "unknown": unknown,
                "enabled_ids": [s["id"] for s in cfg["sources"] if s.get("enabled")],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 1 if unknown else 0


def cmd_add_source(args: argparse.Namespace) -> int:
    config_path = Path(args.config).expanduser()
    cfg = ensure_config(config_path)

    src_id = args.id.strip().lower()
    if not SOURCE_ID_RE.match(src_id):
        print(
            f"Error: invalid source id '{args.id}'. Use 2-63 lowercase letters, digits, hyphens, or underscores.",
            file=sys.stderr,
        )
        return 2

    kind = args.kind.strip().lower()
    if kind not in ALLOWED_CUSTOM_KINDS:
        print(f"Error: unsupported kind '{kind}'. Choose one of {sorted(ALLOWED_CUSTOM_KINDS)}.", file=sys.stderr)
        return 2

    prompt_text = ""
    try:
        if kind == "prompt":
            prompt_text = clean_text(getattr(args, "prompt", "") or args.query or args.url or "", max_len=1000)
            if len(prompt_text) < 4:
                raise ValueError("Prompt source requires --prompt with at least 4 characters")
            url = ""
            repo = ""
        elif kind == "github_repo":
            raw_repo = args.repo or args.url or ""
            repo = validate_repo(raw_repo)
            url = f"https://github.com/{repo}"
        else:
            url = validate_http_url(args.url or "")
            repo = ""
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    entry: dict[str, Any] = {
        "id": src_id,
        "name": clean_text(args.name, max_len=100) or src_id,
        "kind": kind,
        "url": url,
        "category": clean_text(args.category or "custom", max_len=40) or "custom",
        "weight": max(10, min(120, int(args.weight))),
        "defaultEnabled": False,
        "enabled": True,
        "custom": True,
    }
    if repo:
        entry["repo"] = repo
    if prompt_text:
        entry["prompt"] = prompt_text
        entry["description"] = prompt_text
    if args.query:
        entry["query"] = clean_text(args.query, max_len=160)

    replaced = False
    for idx, existing in enumerate(cfg["sources"]):
        if existing.get("id") == src_id:
            if not existing.get("custom"):
                print(
                    f"Error: '{src_id}' is a built-in preset source. Use 'toggle' or choose a different --id.",
                    file=sys.stderr,
                )
                return 2
            cfg["sources"][idx] = entry
            replaced = True
            break
    if not replaced:
        cfg["sources"].append(entry)

    save_config(config_path, cfg)
    print(
        json.dumps(
            {"status": "updated" if replaced else "added", "config": str(config_path), "source": entry},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_remove_source(args: argparse.Namespace) -> int:
    config_path = Path(args.config).expanduser()
    cfg = ensure_config(config_path)
    target = args.id.strip()

    for idx, existing in enumerate(cfg["sources"]):
        if existing.get("id") == target:
            if existing.get("custom"):
                removed = cfg["sources"].pop(idx)
                save_config(config_path, cfg)
                print(
                    json.dumps(
                        {"status": "removed", "config": str(config_path), "id": removed["id"]},
                        ensure_ascii=False,
                        indent=2,
                    )
                )
                return 0
            existing["enabled"] = False
            save_config(config_path, cfg)
            print(
                json.dumps(
                    {
                        "status": "disabled_preset",
                        "config": str(config_path),
                        "id": target,
                        "message": "Built-in preset cannot be deleted; it has been disabled.",
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0

    print(f"Error: source '{target}' not found.", file=sys.stderr)
    return 1


def cmd_set_keywords(args: argparse.Namespace) -> int:
    config_path = Path(args.config).expanduser()
    cfg = ensure_config(config_path)
    kw = cfg.setdefault("keywords", {"include": [], "boost": [], "exclude": []})

    if args.clear:
        kw["include"] = []
        kw["boost"] = []
        kw["exclude"] = []
    if args.include is not None:
        kw["include"] = parse_keyword_arg(args.include)
    if args.boost is not None:
        kw["boost"] = parse_keyword_arg(args.boost)
    if args.exclude is not None:
        kw["exclude"] = parse_keyword_arg(args.exclude)
    if args.goal is not None:
        cfg["goal"] = clean_text(args.goal, max_len=400)

    save_config(config_path, cfg)
    print(
        json.dumps(
            {"config": str(config_path), "goal": cfg.get("goal", ""), "keywords": kw},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_fetch(args: argparse.Namespace) -> int:
    config_path = Path(args.config).expanduser()
    cfg = ensure_config(config_path, auto_init=True)
    hours = max(1, int(args.hours))
    limit = max(1, int(args.limit))
    timeout = max(3, int(args.timeout))

    enabled_sources = [s for s in cfg.get("sources", []) if s.get("enabled")]
    prompt_sources = [s for s in enabled_sources if str(s.get("kind") or "").lower() == "prompt"]
    fetch_sources = [s for s in enabled_sources if str(s.get("kind") or "").lower() != "prompt"]
    kw_cfg = cfg.get("keywords", {})
    include_kws = list(kw_cfg.get("include") or [])
    boost_kws = list(kw_cfg.get("boost") or [])
    exclude_kws = list(kw_cfg.get("exclude") or [])

    source_status: list[dict[str, Any]] = []
    all_raw_items: list[dict[str, Any]] = []

    for ps in prompt_sources:
        source_status.append({
            "id": ps.get("id", ""),
            "name": ps.get("name", ""),
            "kind": "prompt",
            "status": "ok",
            "count": 0,
            "note": "Researchers can use available web tools, official feeds or curl to verify original sources.",
        })

    if fetch_sources:
        max_workers = min(8, len(fetch_sources))
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
            future_map = {pool.submit(fetch_one_source, src, timeout, hours): src for src in fetch_sources}
            for fut in concurrent.futures.as_completed(future_map):
                st, items = fut.result()
                source_status.append(st)
                all_raw_items.extend(items)

    # Keep source_status deterministic in config order
    order = {s["id"]: i for i, s in enumerate(enabled_sources)}
    source_status.sort(key=lambda s: order.get(s["id"], 999))

    now = utc_now()
    cutoff = now - dt.timedelta(hours=hours)

    # Score, filter, and separate umeko updates from general items
    scored_umeko: list[dict[str, Any]] = []
    scored_items: list[dict[str, Any]] = []

    for item in deduplicate_items(all_raw_items):
        is_umeko = item.get("category") == "umeko" or item.get("source_id") == "umeko-updates"
        haystack = f"{item.get('title', '')} {item.get('summary', '')}"

        # Exclude filter
        if exclude_kws and match_keywords(haystack, exclude_kws):
            continue
        # Include filter (always exempt Umeko updates so they stay visible by default)
        if include_kws and not is_umeko and not match_keywords(haystack, include_kws):
            continue

        # Window filter: keep undated items, and keep Umeko updates even if slightly older
        ts = parse_timestamp(item.get("published_at"))
        if ts is not None and not is_umeko and ts < cutoff:
            # Allow slightly older high-signal items from github_trending_ai / blogs only if source has no newer items later
            if item.get("source_id") != "ai-github":
                continue

        sc, matched_boost = score_item(item, hours=hours, boost_kws=boost_kws, now=now)
        enriched = dict(item)
        enriched["score"] = sc
        if matched_boost:
            enriched["matched_keywords"] = matched_boost
        if is_umeko:
            scored_umeko.append(enriched)
        else:
            scored_items.append(enriched)

    def sort_key(it: dict[str, Any]) -> tuple[int, float]:
        ts = parse_timestamp(it.get("published_at"))
        return (int(it.get("score", 0)), ts.timestamp() if ts else 0.0)

    scored_umeko.sort(key=lambda it: (1 if it.get("update_type") == "release" else 0, sort_key(it)[1]), reverse=True)
    scored_items.sort(key=sort_key, reverse=True)

    # Cap per non-umeko source so a single noisy feed never crowds out the digest
    per_source_counts: dict[str, int] = {}
    balanced_items: list[dict[str, Any]] = []
    for it in scored_items:
        sid = it.get("source_id", "unknown")
        if per_source_counts.get(sid, 0) >= limit:
            continue
        per_source_counts[sid] = per_source_counts.get(sid, 0) + 1
        balanced_items.append(it)

    umeko_updates = scored_umeko[: max(limit, 12)]

    ok_count = sum(1 for s in source_status if s["status"] == "ok" and not s.get("degraded"))
    degraded_count = sum(1 for s in source_status if s.get("degraded"))
    error_count = sum(1 for s in source_status if s["status"] == "error")

    output = {
        "generated_at": iso_utc(now),
        "date": now.astimezone().strftime("%Y-%m-%d"),
        "window_hours": hours,
        "goal": cfg.get("goal", ""),
        "keywords": kw_cfg,
        "categories": cfg.get("categories", {}),
        "source_status": source_status,
        "prompt_sources": [
            {
                "id": ps.get("id", ""),
                "name": ps.get("name", ""),
                "category": ps.get("category", "custom"),
                "prompt": ps.get("prompt") or ps.get("description") or "",
            }
            for ps in prompt_sources
        ],
        "umeko_updates": umeko_updates,
        "items": balanced_items,
        "stats": {
            "total_sources": len(source_status),
            "ok_sources": ok_count,
            "degraded_sources": degraded_count,
            "error_sources": error_count,
            "umeko_count": len(umeko_updates),
            "item_count": len(balanced_items),
            "total_count": len(umeko_updates) + len(balanced_items),
        },
    }

    out_path = Path(args.out).expanduser()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_suffix(out_path.suffix + ".tmp")
    with tmp_path.open("w", encoding="utf-8") as fh:
        json.dump(output, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp_path, out_path)

    print(
        json.dumps(
            {
                "status": "ok",
                "output": str(out_path),
                "stats": output["stats"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def _extract_og_image(article_url: str, timeout: int = 8) -> str:
    m = re.match(r"^https?://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)", article_url)
    if m:
        owner, repo = m.group(1), m.group(2).removesuffix(".git")
        if owner.lower() not in ("topics", "trending", "search", "explore", "settings"):
            return f"https://opengraph.githubassets.com/1/{owner}/{repo}"
    raw, final_url, _ = http_get(
        article_url,
        timeout=timeout,
        accept="text/html,application/xhtml+xml;q=0.9,*/*;q=0.5",
    )
    head = decode_bytes(raw[:131072])
    patterns = (
        r'<meta[^>]+(?:property|name)=["\'](?:og:image|twitter:image)["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\'](?:og:image|twitter:image)["\']',
    )
    for pat in patterns:
        match = re.search(pat, head, re.I)
        if match:
            candidate = html.unescape(match.group(1)).strip()
            if candidate:
                return urllib.parse.urljoin(final_url, candidate)
    return ""


def _video_images(data, script, assets, timeout, force):
    """Resolve selected story images in the Skill, never in the desktop renderer."""
    rows = data["segments"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= 20 or not all(isinstance(row, dict) for row in rows):
        raise ValueError("Expected 1–20 video segments")
    if assets.name != "briefing_media" or assets.is_symlink() or assets.resolve() != assets:
        raise ValueError("Use the workspace briefing_media directory for video images")
    assets.mkdir(exist_ok=True, parents=True)

    def local(value):
        if not isinstance(value, str) or not value or len(value) >= 512 or Path(value).is_absolute():
            return ""
        try:
            path = (assets.parent / value).resolve()
            if path.is_relative_to(assets) and path.is_file() and path.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
                return path.relative_to(assets.parent).as_posix()
        except (OSError, ValueError, RuntimeError):
            pass
        return ""

    def download(url):
        raw, _, _ = http_get(url, timeout=timeout, accept="image/jpeg,image/png,image/webp")
        if len(raw) < 128 or len(raw) >= MAX_RESPONSE_BYTES:
            return ""
        if raw.startswith(b"\x89PNG\r\n\x1a\n"):
            ext = ".png"
        elif raw.startswith(b"\xff\xd8\xff"):
            ext = ".jpg"
        elif raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
            ext = ".webp"
        else:
            return ""  # Never save a login HTML page as a JPEG.
        path = assets / ("video-" + hashlib.sha256(raw).hexdigest()[:24] + ext)
        try:
            with path.open("xb") as file:
                file.write(raw)
        except FileExistsError:
            if path.is_symlink() or not path.is_file():
                return ""
        return path.relative_to(assets.parent).as_posix()

    def resolve(segment):
        extra = segment.get("images")
        values = [segment.get("image"), *(extra[:3] if isinstance(extra, list) else [])]
        pictures = list(dict.fromkeys(p for p in map(local, values) if p))
        if pictures and not force:
            return pictures[:3]
        direct = [segment.get("imageUrl"), *values]
        found = []
        for url in dict.fromkeys(filter(None, map(safe_url_or_empty, direct))):
            try:
                if (image := download(url)) and image not in found:
                    found.append(image)
            except (OSError, ValueError):
                pass
            if len(found) == 3:
                break
        if not found and (article := safe_url_or_empty(segment.get("url"))):
            try:
                url = _extract_og_image(article, timeout=timeout)
                if url and (image := download(url)):
                    found.append(image)
            except (OSError, ValueError):
                pass
        return found or pictures[:3]

    missing, repeated, seen = [], [], set()
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        for index, (row, pictures) in enumerate(zip(rows, pool.map(resolve, rows)), 1):
            if not pictures:
                missing.append(index)
                continue
            if all(p in seen for p in pictures):
                repeated.append(index)
            seen.update(pictures)
            row["image"] = pictures[0]
            row["images"] = pictures
    script.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": "ok", "total": len(rows), "illustrated": len(rows) - len(missing),
                      "uniqueImages": len(seen), "missingSegments": missing, "repeatedSegments": repeated}))
    return 0


def _download_thumbnail(img_url: str, dst_stem: Path, timeout: int = 10) -> str:
    raw, _, _ = http_get(img_url, timeout=timeout, accept="image/webp,image/png,image/jpeg,image/*;q=0.8")
    if not raw or len(raw) < 128:
        return ""
    try:
        from PIL import Image  # optional fast compression
        import io
        im = Image.open(io.BytesIO(raw)).convert("RGB")
        im.thumbnail((720, 420), Image.Resampling.LANCZOS)
        dst = dst_stem.with_suffix(".webp")
        im.save(dst, "WEBP", quality=80, method=6)
        return str(dst)
    except Exception:
        # Pure stdlib fallback: save small PNG/JPEG/WebP directly
        if len(raw) > 350_000:
            return ""
        ext = ".png" if raw[:8].startswith(b"\x89PNG") else (".webp" if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP" else ".jpg")
        dst = dst_stem.with_suffix(ext)
        dst.write_bytes(raw)
        return str(dst)


def cmd_enrich_images(args: argparse.Namespace) -> int:
    in_path = Path(args.input).expanduser().resolve()
    out_path = Path(args.output or args.input).expanduser().resolve()
    data = json.loads(in_path.read_text(encoding="utf-8-sig"))
    if "segments" in data:
        root = in_path.parent
        if root.parent.name == ".requests":
            root = root.parent.parent
        assets = Path(args.assets_dir).expanduser().absolute() if args.assets_dir else root / "briefing_media"
        return _video_images(data, out_path, assets, args.timeout, args.force)
    assets_dir = Path(args.assets_dir).expanduser().resolve() if args.assets_dir else (out_path.parent / "briefing_media")
    assets_dir.mkdir(parents=True, exist_ok=True)
    stories: list[dict[str, Any]] = []
    if isinstance(data.get("lead_story"), dict):
        stories.append(data["lead_story"])
    for sec in data.get("sections") or []:
        if isinstance(sec, dict):
            for it in sec.get("items") or []:
                if isinstance(it, dict):
                    stories.append(it)
    sp = data.get("umeko_spotlight")
    if isinstance(sp, dict):
        for it in sp.get("items") or []:
            if isinstance(it, dict):
                stories.append(it)

    def worker(idx: int, st: dict[str, Any]) -> tuple[int, str, str]:
        if st.get("image") and not args.force:
            return idx, str(st["image"]), "skipped"
        url = str(st.get("url") or "").strip()
        if not url:
            return idx, "", "no_url"
        try:
            img_url = _extract_og_image(url, timeout=args.timeout)
            if not img_url:
                return idx, "", "no_og"
            safe_id = re.sub(r"[^a-zA-Z0-9_-]+", "-", str(st.get("id") or f"story-{idx}")).strip("-") or f"story-{idx}"
            saved = _download_thumbnail(img_url, assets_dir / safe_id, timeout=args.timeout)
            if saved:
                return idx, saved, "ok"
            return idx, img_url, "url_only"
        except Exception as exc:
            return idx, "", f"err:{exc}"

    ok = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        futs = [pool.submit(worker, i, s) for i, s in enumerate(stories)]
        for fut in concurrent.futures.as_completed(futs):
            idx, path_or_url, status = fut.result()
            if path_or_url and status in ("ok", "url_only"):
                stories[idx]["image"] = path_or_url
                ok += 1

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": "ok", "enriched": ok, "total": len(stories), "output": str(out_path)}, ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fetch_briefing.py",
        description="Manage morning-briefing sources and fetch multi-source news into raw_feed.json.",
    )
    parser.add_argument(
        "--config",
        default="sources.json",
        help="Path to workspace sources.json (default: ./sources.json)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def add_config_opt(p: argparse.ArgumentParser) -> None:
        p.add_argument("--config", default=argparse.SUPPRESS, help="Path to workspace sources.json")

    p_init = sub.add_parser("init", help="Initialize sources.json from default catalog")
    add_config_opt(p_init)
    p_init.add_argument("--reset", action="store_true", help="Overwrite existing sources.json with defaults")
    p_init.set_defaults(func=cmd_init)

    p_list = sub.add_parser("list-sources", help="List configured preset and custom sources")
    add_config_opt(p_list)
    p_list.add_argument("--format", choices=("json", "table"), default="table")
    p_list.set_defaults(func=cmd_list_sources)

    p_toggle = sub.add_parser("toggle", help="Enable or disable sources by ID")
    add_config_opt(p_toggle)
    p_toggle.add_argument("--enable", action="append", help="Comma-separated source IDs to enable")
    p_toggle.add_argument("--disable", action="append", help="Comma-separated source IDs to disable")
    p_toggle.set_defaults(func=cmd_toggle)

    p_add = sub.add_parser("add-source", help="Add or update a custom source")
    add_config_opt(p_add)
    p_add.add_argument("--id", required=True, help="Unique source id (lowercase, digits, -, _)")
    p_add.add_argument("--name", required=True, help="Display name")
    p_add.add_argument("--kind", required=True, choices=sorted(ALLOWED_CUSTOM_KINDS))
    p_add.add_argument("--url", default="", help="Source URL (http/https only)")
    p_add.add_argument("--repo", default="", help="GitHub owner/repo (for kind=github_repo)")
    p_add.add_argument("--prompt", default="", help="One-sentence AI guidance (for kind=prompt)")
    p_add.add_argument("--query", default="", help="Search query (for kind=hn_algolia)")
    p_add.add_argument("--category", default="custom", help="Category slug (default: custom)")
    p_add.add_argument("--weight", type=int, default=75, help="Base source weight 10-120 (default: 75)")
    p_add.set_defaults(func=cmd_add_source)

    p_rm = sub.add_parser("remove-source", help="Remove a custom source (or disable a preset)")
    add_config_opt(p_rm)
    p_rm.add_argument("--id", required=True, help="Source ID")
    p_rm.set_defaults(func=cmd_remove_source)

    p_kw = sub.add_parser("set-keywords", help="Configure include/boost/exclude keywords and research goal")
    add_config_opt(p_kw)
    p_kw.add_argument("--include", action="append", help="Comma-separated required keywords (empty string clears)")
    p_kw.add_argument("--boost", action="append", help="Comma-separated priority/boost keywords")
    p_kw.add_argument("--exclude", action="append", help="Comma-separated excluded keywords")
    p_kw.add_argument("--goal", default=None, help="Persistent briefing goal / research angle")
    p_kw.add_argument("--clear", action="store_true", help="Clear existing keyword lists before applying flags")
    p_kw.set_defaults(func=cmd_set_keywords)

    p_fetch = sub.add_parser("fetch", help="Fetch all enabled sources concurrently into raw_feed.json")
    add_config_opt(p_fetch)
    p_fetch.add_argument("--hours", type=int, default=48, help="Freshness window in hours (default: 48)")
    p_fetch.add_argument("--limit", type=int, default=10, help="Max items per source (default: 10)")
    p_fetch.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="Per-source timeout seconds (default: 12)")
    p_fetch.add_argument("--out", default="raw_feed.json", help="Output JSON path (default: raw_feed.json)")
    p_fetch.set_defaults(func=cmd_fetch)

    p_img = sub.add_parser("enrich-images", help="Find source images for an edition or a video script")
    p_img.add_argument("--input", required=True, help="Input edition.json or video-script.json path")
    p_img.add_argument("--output", default="", help="Output edition.json path (defaults to in-place)")
    p_img.add_argument("--assets-dir", default="", help="Directory to store downloaded thumbnails")
    p_img.add_argument("--timeout", type=int, default=10, help="Per-image timeout seconds")
    p_img.add_argument("--force", action="store_true", help="Re-fetch even if story already has image")
    p_img.set_defaults(func=cmd_enrich_images)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
