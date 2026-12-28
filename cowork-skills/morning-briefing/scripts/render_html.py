#!/usr/bin/env python3
"""Render a curated edition.json (or raw_feed.json fallback) into Umeko DAILY:
an authentic, 100% self-contained single-file broadsheet newspaper HTML aligned
with Umeko Desktop's native visual system (Yanami / Paper / Dark themes),
Yanami Anna editorial companion elements, full in-page reading, and bilingual
(zh / en) UI support. Pure Python 3 standard library only.
"""
from __future__ import annotations

import argparse
import base64
from datetime import datetime, timezone
import html
import json
from pathlib import Path
import re
import sys
from typing import Any
from urllib.parse import urlsplit

ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"

# ---------------------------------------------------------------------------
# Bilingual UI chrome strings (zero hardcoded single-language assumptions)
# Brand name is always "Umeko DAILY" across all languages.
# ---------------------------------------------------------------------------
UI: dict[str, dict[str, str]] = {
    "zh": {
        "html_lang": "zh-CN",
        "masthead": "Umeko DAILY",
        "masthead_sub": "UMEKO DESKTOP · 八奈见杏菜晨间播报",
        "default_subtitle": "AI 前沿 · 开源工程 · 每日精选简报",
        "yanami_badge": "八奈见杏菜 · 值班编辑",
        "yanami_greeting": "早安！今天的 AI 头条和 Umeko 新动向我都帮你筛好啦，配着早饭慢慢看吧～",
        "issue_prefix": "第",
        "issue_suffix": "期",
        "front_tab": "头版",
        "front_page": "头版头条",
        "nav_umeko": "Umeko 动态",
        "nav_research": "深度专刊",
        "inside_editions": "各版导览 · 点击进入专版",
        "open_section": "进入本版 →",
        "back_front": "← 返回头版",
        "editors_picks": "八奈见精选 · 跨版速递",
        "sec_lead_badge": "本版头条",
        "search_results_hdr": "全报检索结果",
        "search_count": "匹配 {n} 篇报道",
        "clear_search": "清除检索",
        "unit_items": "{n} 篇",
        "search_placeholder": "检索全报报道…",
        "copy_md": "复制 Markdown",
        "copied_md": "已复制整期 Markdown 摘要",
        "copy_fail": "复制失败，请手动选中复制",
        "theme_yanami": "八奈见",
        "theme_light": "素纸",
        "theme_dark": "暗夜",
        "tldr_heading": "今日速览 · 导读",
        "tldr_hint": "点击任意一条直达全文",
        "umeko_heading": "Umeko 新功能简讯",
        "umeko_empty": "本周暂无新的核心功能更新。",
        "read_more": "阅读全文 →",
        "read_full": "展开完整报道 →",
        "read_next": "点击阅读",
        "original_source": "查看原始出处 ↗",
        "key_points": "核心要点",
        "why_matters": "八奈见点评 · 为什么值得关注",
        "prev_story": "← 上一篇",
        "next_story": "下一篇 →",
        "close_reader": "关闭",
        "story_counter": "第 {i} / {n} 篇",
        "reading_time": "约 {m} 分钟阅读",
        "stories_count": "{n} 篇精编报道",
        "sources_ok": "{ok}/{total} 源正常",
        "sources_degraded": "{err} 个源暂不可用",
        "dr_kicker": "特刊 · 深度专题研究",
        "dr_default_title": "深度专题研究",
        "dr_default_sub": "结合研究目标与多源证据的专题深挖",
        "dr_findings": "核心发现",
        "dr_table_aspect": "维度",
        "dr_table_detail": "核心观察与差异",
        "dr_table_trend": "趋势判断",
        "dr_questions": "开放问题与待验证方向",
        "dr_citations": "原始文献与参考出处",
        "colophon_sources": "本期数据源状态与溯源",
        "colophon_note": "Umeko DAILY 由 Umeko Desktop 本地生成，单文件离线可读；正文由八奈见与研究智能体综合原始信源编撰，点击文末链接可核验原文。",
        "empty_search": "当前筛选或检索条件下暂无匹配报道。",
        "kbd_hint": "← / → 翻篇 · Esc 返回版面",
        "weekdays": "星期一,星期二,星期三,星期四,星期五,星期六,星期日",
        "cat_umeko": "Umeko 简讯",
        "cat_ai": "AI 前沿",
        "cat_opensource": "开源精选",
        "cat_tech_zh": "中文科技",
        "cat_community": "社区热议",
        "cat_deep_research": "深度专刊",
        "cat_general": "综合速览",
        "cat_custom": "自定义订阅",
        "sec_prefix": "第 {n} 版",
    },
    "en": {
        "html_lang": "en",
        "masthead": "Umeko DAILY",
        "masthead_sub": "UMEKO DESKTOP · ANNA YANAMI MORNING DISPATCH",
        "default_subtitle": "AI Frontiers · Open Source · Curated Dispatch",
        "yanami_badge": "Anna Yanami · Morning Desk",
        "yanami_greeting": "Good morning! I curated today's top AI dispatches and fresh Umeko highlights for you—grab breakfast and enjoy!",
        "issue_prefix": "No. ",
        "issue_suffix": "",
        "front_tab": "Front Page",
        "front_page": "Front Page",
        "nav_umeko": "Umeko Updates",
        "nav_research": "Deep Dive",
        "inside_editions": "Inside Today's Editions",
        "open_section": "Open section →",
        "back_front": "← Front Page",
        "editors_picks": "Anna's Picks · Across Editions",
        "sec_lead_badge": "Section Lead",
        "search_results_hdr": "Search Across All Editions",
        "search_count": "{n} matching stories",
        "clear_search": "Clear",
        "unit_items": "{n} stories",
        "search_placeholder": "Search all editions…",
        "copy_md": "Copy Markdown",
        "copied_md": "Copied Markdown digest to clipboard",
        "copy_fail": "Copy failed; please select manually",
        "theme_yanami": "Yanami",
        "theme_light": "Paper",
        "theme_dark": "Dark",
        "tldr_heading": "In This Edition",
        "tldr_hint": "Click any item to read in full",
        "umeko_heading": "New in Umeko",
        "umeko_empty": "No major user-facing updates this week.",
        "read_more": "Read story →",
        "read_full": "Read full dispatch →",
        "read_next": "Read story",
        "original_source": "Original source ↗",
        "key_points": "Key Takeaways",
        "why_matters": "Anna's Note · Why It Matters",
        "prev_story": "← Previous",
        "next_story": "Next →",
        "close_reader": "Close",
        "story_counter": "Story {i} of {n}",
        "reading_time": "{m} min read",
        "stories_count": "{n} curated stories",
        "sources_ok": "{ok}/{total} sources live",
        "sources_degraded": "{err} degraded",
        "dr_kicker": "SPECIAL REPORT · DEEP RESEARCH",
        "dr_default_title": "Deep Research Special",
        "dr_default_sub": "Multi-source synthesis aligned to your goal",
        "dr_findings": "Key Findings",
        "dr_table_aspect": "Dimension",
        "dr_table_detail": "Observations & Trade-offs",
        "dr_table_trend": "Outlook",
        "dr_questions": "Open Questions",
        "dr_citations": "References & Primary Sources",
        "colophon_sources": "Source Status & Provenance",
        "colophon_note": "Umeko DAILY is generated locally by Umeko Desktop as a self-contained offline edition. Read every story in-page and verify primary sources via footnotes.",
        "empty_search": "No stories match your current section or search filter.",
        "kbd_hint": "← / → Flip stories · Esc Close reader",
        "weekdays": "Monday,Tuesday,Wednesday,Thursday,Friday,Saturday,Sunday",
        "cat_umeko": "Umeko Brief",
        "cat_ai": "AI Frontiers",
        "cat_opensource": "Open Source",
        "cat_tech_zh": "Tech Digest",
        "cat_community": "Community",
        "cat_deep_research": "Deep Dive",
        "cat_general": "Briefs",
        "cat_custom": "Custom Feeds",
        "sec_prefix": "SECTION {n}",
    },
}

CATEGORY_ORDER = ["ai", "opensource", "tech_zh", "community", "general", "custom"]

# Crisp inline SVG ribbon bow motif (Yanami's iconic blue-and-yellow double bow)
RIBBON_SVG = (
    '<svg class="ribbon-icon" viewBox="0 0 28 20" width="22" height="16" aria-hidden="true">'
    '<path d="M14 9.5 L4 4.5 C2.8 4 2 5 2.4 6.2 L4.5 11.2 C4.9 12.2 6 12.5 7 12 L14 9.5 Z" fill="#4f95ff" stroke="#283957" stroke-width="1.2" stroke-linejoin="round"/>'
    '<path d="M14 9.5 L24 4.5 C25.2 4 26 5 25.6 6.2 L23.5 11.2 C23.1 12.2 22 12.5 21 12 L14 9.5 Z" fill="#4f95ff" stroke="#283957" stroke-width="1.2" stroke-linejoin="round"/>'
    '<path d="M14 11.5 L6.5 16.5 L9.8 18 L14 13.6 L18.2 18 L21.5 16.5 Z" fill="#f5cd47" stroke="#283957" stroke-width="1.15" stroke-linejoin="round"/>'
    '<circle cx="14" cy="9.8" r="2.6" fill="#456fbe" stroke="#283957" stroke-width="1.2"/>'
    "</svg>"
)


def load_asset_data_uri(filename: str) -> str:
    path = ASSETS_DIR / filename
    if not path.is_file():
        return ""
    mime = "image/webp" if path.suffix.lower() == ".webp" else "image/png"
    b64 = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def esc(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def safe_url(raw: Any) -> str:
    if not isinstance(raw, str):
        return ""
    text = raw.strip()
    if not text or len(text) > 2048 or any(ord(c) < 32 for c in text):
        return ""
    try:
        parsed = urlsplit(text)
    except ValueError:
        return ""
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return ""
    return text


def js_safe_json(obj: Any) -> str:
    return (
        json.dumps(obj, ensure_ascii=False)
        .replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def detect_lang(data: dict[str, Any], override: str = "auto") -> str:
    if override in ("zh", "en"):
        return override
    explicit = str(data.get("lang") or data.get("language") or "").strip().lower()
    if explicit.startswith("en"):
        return "en"
    if explicit.startswith("zh"):
        return "zh"
    probe_parts = [str(data.get("title") or ""), str(data.get("subtitle") or "")]
    if isinstance(data.get("lead_story"), dict):
        probe_parts.append(str(data["lead_story"].get("title") or ""))
    for sec in (data.get("sections") or [])[:2]:
        if isinstance(sec, dict):
            probe_parts.append(str(sec.get("name") or ""))
            for it in (sec.get("items") or [])[:2]:
                if isinstance(it, dict):
                    probe_parts.append(str(it.get("title") or ""))
    blob = " ".join(probe_parts)
    cjk = sum(1 for ch in blob if "\u4e00" <= ch <= "\u9fff")
    latin = sum(1 for ch in blob if ("a" <= ch <= "z") or ("A" <= ch <= "Z"))
    if latin > 20 and cjk < 4:
        return "en"
    return "zh"


def format_date_display(date_str: str, lang: str) -> tuple[str, str]:
    try:
        dt = datetime.strptime(date_str[:10], "%Y-%m-%d")
    except ValueError:
        dt = datetime.now(timezone.utc)
    day_of_year = dt.timetuple().tm_yday
    weekdays = UI[lang]["weekdays"].split(",")
    wd = weekdays[dt.weekday()]
    if lang == "en":
        pretty = dt.strftime("%A, %B %d, %Y")
    else:
        pretty = f"{dt.year}年{dt.month}月{dt.day}日 · {wd}"
    issue_no = f"{UI[lang]['issue_prefix']}{day_of_year}{UI[lang]['issue_suffix']}"
    return pretty, issue_no


def format_time_short(iso_str: str) -> str:
    if not iso_str:
        return ""
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2}))?", str(iso_str).strip())
    if not m:
        return str(iso_str)[:16]
    _, mo, da, hh, mm = m.groups()
    return f"{mo}-{da} {hh}:{mm}" if hh and mm else f"{mo}-{da}"


def normalize_paragraphs(raw_body: Any, fallback_summary: str) -> list[str]:
    paras: list[str] = []
    if isinstance(raw_body, list):
        for p in raw_body:
            s = str(p or "").strip()
            if s:
                paras.append(s)
    elif isinstance(raw_body, str) and raw_body.strip():
        for chunk in re.split(r"\n\s*\n", raw_body.strip()):
            s = chunk.strip()
            if s:
                paras.append(s)
    if not paras and fallback_summary.strip():
        paras.append(fallback_summary.strip())
    return paras


def estimate_read_mins(paragraphs: list[str], lang: str) -> int:
    text = " ".join(paragraphs)
    if lang == "en":
        words = max(1, len(text.split()))
        return max(1, round(words / 220))
    chars = max(1, len(text))
    return max(1, round(chars / 380))


def cat_label(slug: str, lang: str, custom_map: dict[str, str]) -> str:
    if slug in custom_map and custom_map[slug]:
        return custom_map[slug]
    return UI[lang].get(f"cat_{slug}", slug.upper())


def resolve_image_src(raw: Any, base_dir: Path | None = None) -> str:
    if not isinstance(raw, str):
        return ""
    val = raw.strip()
    if not val:
        return ""
    if val.startswith("data:image/") and ";base64," in val[:48]:
        return val
    # Try local file path and inline as base64 data URI for 100% offline portability
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", val):
        p = Path(val).expanduser()
        if not p.is_absolute() and base_dir is not None:
            p = base_dir / p
        if p.is_file() and p.stat().st_size <= 1_500_000:
            ext = p.suffix.lower()
            mime_map = {
                ".webp": "image/webp",
                ".png": "image/png",
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
                ".gif": "image/gif",
                ".svg": "image/svg+xml",
            }
            mime = mime_map.get(ext)
            if mime:
                b64 = base64.b64encode(p.read_bytes()).decode("ascii")
                return f"data:{mime};base64,{b64}"
        return ""
    return safe_url(val)


def normalize_metrics(raw: Any) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    if not isinstance(raw, list):
        return out
    for m in raw[:4]:
        if isinstance(m, dict):
            val = str(m.get("value") or "").strip()
            lbl = str(m.get("label") or "").strip()
            sub = str(m.get("sub") or m.get("note") or "").strip()
            if val and lbl:
                out.append({"value": val, "label": lbl, "sub": sub})
    return out


def normalize_chart(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    title = str(raw.get("title") or "").strip()
    bars_in = raw.get("bars") if isinstance(raw.get("bars"), list) else []
    bars: list[dict[str, Any]] = []
    for b in bars_in[:6]:
        if not isinstance(b, dict):
            continue
        lbl = str(b.get("label") or "").strip()
        try:
            num = float(b.get("value") or 0)
        except (TypeError, ValueError):
            num = 0.0
        disp = str(b.get("display") or (f"{num:g}" if num else "")).strip()
        if lbl and num > 0:
            bars.append({
                "label": lbl,
                "value": num,
                "display": disp,
                "highlight": bool(b.get("highlight")),
            })
    if not bars:
        return None
    return {"title": title, "unit": str(raw.get("unit") or "").strip(), "bars": bars}


def render_metrics_html(metrics: list[dict[str, str]], compact: bool = False) -> str:
    if not metrics:
        return ""
    cls = "metrics-strip compact" if compact else "metrics-strip"
    cells = []
    for m in metrics[: (2 if compact else 4)]:
        sub = f'<span class="m-sub">{esc(m["sub"])}</span>' if m["sub"] else ""
        cells.append(
            f'<div class="m-cell"><span class="m-val">{esc(m["value"])}</span>'
            f'<span class="m-lbl">{esc(m["label"])}</span>{sub}</div>'
        )
    return f'<div class="{cls}">{"".join(cells)}</div>'


def render_chart_html(chart: dict[str, Any] | None, compact: bool = False) -> str:
    if not chart or not chart.get("bars"):
        return ""
    bars = chart["bars"][: (3 if compact else 6)]
    max_v = max(b["value"] for b in bars) or 1.0
    rows = []
    for b in bars:
        pct = max(6.0, min(100.0, (b["value"] / max_v) * 100.0))
        fill_cls = "chart-bar-fill hi" if b.get("highlight") else "chart-bar-fill"
        rows.append(
            f'<div class="chart-row">'
            f'<div class="chart-row-head"><span class="chart-lbl">{esc(b["label"])}</span>'
            f'<span class="chart-val">{esc(b["display"])}</span></div>'
            f'<div class="chart-track"><div class="{fill_cls}" style="width:{pct:.1f}%"></div></div>'
            f"</div>"
        )
    head = ""
    if chart.get("title"):
        unit = f' <span class="chart-unit">{esc(chart["unit"])}</span>' if chart.get("unit") else ""
        head = f'<div class="chart-title">{esc(chart["title"])}{unit}</div>'
    cls = "editorial-chart compact" if compact else "editorial-chart"
    return f'<div class="{cls}">{head}<div class="chart-rows">{"".join(rows)}</div></div>'


def normalize_story(
    raw: dict[str, Any],
    default_id: str,
    default_cat: str,
    lang: str,
    base_dir: Path | None = None,
) -> dict[str, Any]:
    sid = str(raw.get("id") or "").strip() or default_id
    title = str(raw.get("title") or "").strip()
    summary = str(raw.get("deck") or raw.get("summary") or raw.get("detail") or raw.get("user_impact") or "").strip()
    body = normalize_paragraphs(raw.get("body") or raw.get("content") or raw.get("paragraphs"), summary)
    if not summary and body:
        summary = body[0]
    key_points = [str(k).strip() for k in (raw.get("key_points") or []) if str(k).strip()]
    why = str(raw.get("why_it_matters") or raw.get("takeaway") or raw.get("editor_note") or "").strip()
    source_name = str(raw.get("source_name") or raw.get("source") or raw.get("source_id") or "").strip()
    published_at = format_time_short(str(raw.get("published_at") or raw.get("date") or ""))
    url = safe_url(raw.get("url") or "")
    disc_url = safe_url(raw.get("discussion_url") or "")
    category = str(raw.get("category") or default_cat).strip() or default_cat
    image = resolve_image_src(raw.get("image") or raw.get("cover_image") or raw.get("thumbnail") or "", base_dir)
    image_caption = str(raw.get("image_caption") or raw.get("caption") or "").strip()
    metrics = normalize_metrics(raw.get("metrics"))
    chart = normalize_chart(raw.get("chart"))
    return {
        "id": sid,
        "category": category,
        "title": title,
        "summary": summary,
        "body": body,
        "key_points": key_points,
        "why_it_matters": why,
        "source_name": source_name,
        "published_at": published_at,
        "url": url,
        "discussion_url": disc_url,
        "image": image,
        "image_caption": image_caption,
        "metrics": metrics,
        "chart": chart,
        "read_mins": estimate_read_mins(body, lang),
    }


def normalize_edition(
    data: dict[str, Any],
    lang_override: str = "auto",
    base_dir: Path | None = None,
) -> dict[str, Any]:
    lang = detect_lang(data, lang_override)
    t = UI[lang]
    date_str = str(data.get("date") or "")[:10]
    if not date_str:
        gen = str(data.get("generated_at") or "")
        date_str = gen[:10] if len(gen) >= 10 else datetime.now(timezone.utc).strftime("%Y-%m-%d")
    pretty_date, auto_issue = format_date_display(date_str, lang)

    raw_title = str(data.get("title") or "").strip()
    # Replace legacy placeholder mastheads with official Umeko DAILY brand
    if not raw_title or raw_title in ("梅子晨报", "The Umeko Morning"):
        title = t["masthead"]
    else:
        title = raw_title
    subtitle = str(data.get("subtitle") or t["default_subtitle"]).strip()
    english_title = str(data.get("english_title") or t["masthead_sub"]).strip()
    yanami_note = str(data.get("yanami_note") or t["yanami_greeting"]).strip()
    issue_no = str(data.get("issue_no") or auto_issue).strip()
    goal = str(data.get("goal") or "").strip()
    generated_at = format_time_short(str(data.get("generated_at") or ""))

    custom_cats = data.get("categories") if isinstance(data.get("categories"), dict) else {}

    # 1. Build sections & stories
    raw_sections = data.get("sections") if isinstance(data.get("sections"), list) else []
    sections: list[dict[str, Any]] = []
    if raw_sections:
        for s_idx, sec in enumerate(raw_sections, 1):
            if not isinstance(sec, dict):
                continue
            sid = str(sec.get("id") or sec.get("category") or f"sec-{s_idx}").strip()
            sname = str(sec.get("name") or cat_label(sid, lang, custom_cats)).strip()
            items = [
                normalize_story(it, f"{sid}-{i}", sid, lang, base_dir)
                for i, it in enumerate(sec.get("items") or [], 1)
                if isinstance(it, dict) and str(it.get("title") or "").strip()
            ]
            if items:
                sections.append({"id": sid, "name": sname, "items": items})
    else:
        grouped: dict[str, list[dict[str, Any]]] = {}
        for i, it in enumerate(data.get("items") or [], 1):
            if not isinstance(it, dict) or not str(it.get("title") or "").strip():
                continue
            cat = str(it.get("category") or "ai").strip()
            if cat == "umeko":
                continue
            grouped.setdefault(cat, []).append(normalize_story(it, f"{cat}-{i}", cat, lang, base_dir))
        ordered_cats = [c for c in CATEGORY_ORDER if c in grouped] + [c for c in grouped if c not in CATEGORY_ORDER]
        for cat in ordered_cats:
            sections.append({"id": cat, "name": cat_label(cat, lang, custom_cats), "items": grouped[cat][:9]})

    # 2. Lead story
    lead_story: dict[str, Any] | None = None
    if isinstance(data.get("lead_story"), dict) and str(data["lead_story"].get("title") or "").strip():
        lead_story = normalize_story(data["lead_story"], "lead-1", str(data["lead_story"].get("category") or "ai"), lang, base_dir)
    elif sections and sections[0]["items"]:
        lead_story = sections[0]["items"].pop(0)
        if not sections[0]["items"]:
            sections.pop(0)

    # 3. Umeko Spotlight (strictly concise: latest stable version + max 3 highlights)
    umeko_sp = data.get("umeko_spotlight") if isinstance(data.get("umeko_spotlight"), dict) else {}
    umeko_version = str(umeko_sp.get("version") or "").strip()
    umeko_summary = str(umeko_sp.get("summary") or "").strip()
    raw_u_items = umeko_sp.get("items") or umeko_sp.get("highlights") or []
    umeko_items: list[dict[str, Any]] = []
    if isinstance(raw_u_items, list) and raw_u_items:
        for i, u in enumerate(raw_u_items[:4], 1):
            if isinstance(u, dict) and str(u.get("title") or "").strip():
                umeko_items.append(normalize_story(u, f"umeko-{i}", "umeko", lang, base_dir))
            elif isinstance(u, str) and u.strip():
                umeko_items.append(normalize_story({"title": u.strip(), "summary": u.strip()}, f"umeko-{i}", "umeko", lang, base_dir))
    elif isinstance(data.get("umeko_updates"), list):
        raw_updates = [u for u in data["umeko_updates"] if isinstance(u, dict)]
        stable_rels = [
            u for u in raw_updates
            if u.get("update_type") == "release" and not u.get("prerelease") and re.match(r"^v?\d+\.\d+", str(u.get("version") or ""))
        ]
        recent_prs = [u for u in raw_updates if u.get("update_type") in ("pr", "commit")][:2]
        if stable_rels and not umeko_version:
            umeko_version = str(stable_rels[0].get("version") or "")
        picked = (stable_rels[:1] + recent_prs)[:3]
        for i, u in enumerate(picked, 1):
            umeko_items.append(normalize_story(u, f"umeko-{i}", "umeko", lang, base_dir))

    # Flat ordered story registry for in-page reader & clickable TL;DR
    all_stories: list[dict[str, Any]] = []
    story_by_id: dict[str, dict[str, Any]] = {}

    def register(st: dict[str, Any]) -> None:
        while st["id"] in story_by_id:
            st["id"] = f"{st['id']}-{len(all_stories) + 1}"
        story_by_id[st["id"]] = st
        all_stories.append(st)

    if lead_story:
        register(lead_story)
    for sec in sections:
        for st in sec["items"]:
            register(st)
    for u in umeko_items:
        register(u)

    # 4. Clickable TL;DR (every item binds to a real story_id)
    raw_tldr = data.get("tldr") if isinstance(data.get("tldr"), list) else []
    tldr: list[dict[str, str]] = []
    for idx, entry in enumerate(raw_tldr[:5]):
        if isinstance(entry, dict):
            txt = str(entry.get("text") or "").strip()
            sid = str(entry.get("story_id") or "").strip()
            if sid not in story_by_id and idx < len(all_stories):
                sid = all_stories[idx]["id"]
            if txt and sid in story_by_id:
                tldr.append({"text": txt, "story_id": sid})
        elif isinstance(entry, str) and entry.strip() and idx < len(all_stories):
            sid = all_stories[idx]["id"]
            tldr.append({"text": entry.strip(), "story_id": sid})
    if not tldr:
        for st in all_stories[:5]:
            tldr.append({"text": st["title"], "story_id": st["id"]})

    dr = data.get("deep_research") if isinstance(data.get("deep_research"), dict) else None
    source_status = [s for s in (data.get("source_status") or []) if isinstance(s, dict)]

    return {
        "lang": lang,
        "title": title,
        "english_title": english_title,
        "subtitle": subtitle,
        "yanami_note": yanami_note,
        "date": date_str,
        "pretty_date": pretty_date,
        "issue_no": issue_no,
        "generated_at": generated_at,
        "goal": goal,
        "lead_story": lead_story,
        "tldr": tldr,
        "umeko": {"version": umeko_version, "summary": umeko_summary, "items": umeko_items},
        "sections": sections,
        "deep_research": dr,
        "source_status": source_status,
        "all_stories": all_stories,
        "custom_cats": custom_cats,
    }


def build_markdown_digest(ed: dict[str, Any]) -> str:
    lines = [f"# {ed['title']} ({ed['date']})", f"> {ed['subtitle']}", ""]
    if ed["tldr"]:
        lines.append(f"## {UI[ed['lang']]['tldr_heading']}")
        for idx, item in enumerate(ed["tldr"], 1):
            lines.append(f"{idx}. {item['text']}")
        lines.append("")
    if ed["lead_story"]:
        st = ed["lead_story"]
        lines.append(f"## {st['title']}")
        lines.extend(st["body"][:2])
        if st["url"]:
            lines.append(f"- {st['url']}")
        lines.append("")
    sep = "：" if ed["lang"] == "zh" else ": "
    if ed["umeko"]["items"]:
        lines.append(f"## {UI[ed['lang']]['umeko_heading']} {ed['umeko']['version']}".strip())
        for u in ed["umeko"]["items"]:
            link = f" ({u['url']})" if u["url"] else ""
            lines.append(f"- **{u['title']}**{sep}{u['summary']}{link}")
        lines.append("")
    for sec in ed["sections"]:
        lines.append(f"## {sec['name']}")
        for st in sec["items"]:
            link = f" ({st['url']})" if st["url"] else ""
            lines.append(f"- **{st['title']}**{sep}{st['summary']}{link}")
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def render_masthead_brand(title: str) -> str:
    if title.strip().lower() == "umeko daily":
        return '<span class="brand-umeko">Umeko</span> <span class="brand-daily">DAILY</span>'
    return esc(title)


def render_deep_research_html(dr: dict[str, Any] | None, lang: str) -> str:
    if not dr:
        return ""
    t = UI[lang]
    title = str(dr.get("title") or dr.get("topic") or t["dr_default_title"]).strip()
    subtitle = str(dr.get("subtitle") or t["dr_default_sub"]).strip()
    thesis = str(dr.get("thesis") or "").strip()
    findings = dr.get("findings") if isinstance(dr.get("findings"), list) else []
    comparisons = dr.get("comparisons") if isinstance(dr.get("comparisons"), list) else []
    open_questions = dr.get("open_questions") if isinstance(dr.get("open_questions"), list) else []
    citations = dr.get("citations") if isinstance(dr.get("citations"), list) else []
    if not any([thesis, findings, comparisons, open_questions, citations]):
        return ""

    max_cite = len(citations)
    f_html = ""
    if findings:
        parts = []
        for idx, f in enumerate(findings, 1):
            if not isinstance(f, dict):
                continue
            ft = str(f.get("title") or f"{idx}").strip()
            fs = str(f.get("summary") or f.get("detail") or "").strip()
            c_refs = f.get("citations") if isinstance(f.get("citations"), list) else (
                [f["citation"]] if f.get("citation") is not None else []
            )
            refs = []
            for r in c_refs:
                try:
                    rn = int(r)
                    if 1 <= rn <= max_cite:
                        refs.append(f'<a class="cite-ref" href="#dr-cite-{rn}">[{rn}]</a>')
                except (TypeError, ValueError):
                    pass
            ref_s = f' <span class="cite-group">{"".join(refs)}</span>' if refs else ""
            parts.append(
                f'<div class="dr-finding"><span class="dr-num">{idx:02d}</span>'
                f'<div><h4>{esc(ft)}</h4><p>{esc(fs)}{ref_s}</p></div></div>'
            )
        f_html = f'<div class="dr-grid">{"".join(parts)}</div>'

    comp_html = ""
    if comparisons:
        rows = []
        for row in comparisons:
            if not isinstance(row, dict):
                continue
            a = str(row.get("aspect") or row.get("name") or "").strip()
            d = str(row.get("summary") or row.get("detail") or "").strip()
            s = str(row.get("status") or row.get("signal") or "").strip()
            if a or d:
                rows.append(f"<tr><td><strong>{esc(a)}</strong></td><td>{esc(d)}</td><td>{esc(s)}</td></tr>")
        if rows:
            comp_html = (
                f'<table class="dr-table"><thead><tr><th>{esc(t["dr_table_aspect"])}</th>'
                f'<th>{esc(t["dr_table_detail"])}</th><th>{esc(t["dr_table_trend"])}</th></tr></thead>'
                f'<tbody>{"".join(rows)}</tbody></table>'
            )

    oq_html = ""
    if open_questions:
        lis = "".join(f"<li>{esc(q)}</li>" for q in open_questions if str(q).strip())
        if lis:
            oq_html = f'<div class="dr-box"><h4>{esc(t["dr_questions"])}</h4><ul>{lis}</ul></div>'

    c_html = ""
    if citations:
        lis = []
        for idx, c in enumerate(citations, 1):
            if isinstance(c, dict):
                ct = str(c.get("title") or c.get("url") or f"[{idx}]").strip()
                cu = safe_url(c.get("url") or "")
                meta = " · ".join(x for x in [str(c.get("source") or "").strip(), str(c.get("date") or "").strip()] if x)
                link = f'<a href="{esc(cu)}" target="_blank" rel="noopener noreferrer">{esc(ct)}</a>' if cu else esc(ct)
                m_s = f' <span class="muted">({esc(meta)})</span>' if meta else ""
                lis.append(f'<li id="dr-cite-{idx}">{link}{m_s}</li>')
            else:
                lis.append(f'<li id="dr-cite-{idx}">{esc(c)}</li>')
        c_html = f'<div class="dr-cites"><h4>{esc(t["dr_citations"])}</h4><ol>{"".join(lis)}</ol></div>'

    thesis_html = f'<blockquote class="dr-thesis">{esc(thesis)}</blockquote>' if thesis else ""
    blob = f"{title} {subtitle} {thesis}".lower()
    return f"""
    <section class="edition-section dr-spread" id="sec-deep-research" data-section="deep_research" data-search="{esc(blob)}">
      <div class="sec-head">
        <span class="sec-kicker accent-kicker">{esc(t["dr_kicker"])}</span>
        <h2>{esc(title)}</h2>
        <p class="sec-sub">{esc(subtitle)}</p>
      </div>
      {thesis_html}
      {f_html}
      {comp_html}
      {oq_html}
      {c_html}
    </section>
    """


def render_html(data: dict[str, Any], lang_override: str = "auto", base_dir: Path | None = None) -> str:
    ed = normalize_edition(data, lang_override, base_dir=base_dir)
    lang = ed["lang"]
    t = UI[lang]

    # Load crisp Yanami official assets as inline data URIs (100% offline)
    mascot_uri = load_asset_data_uri("yanami-mascot.webp")
    watermark_uri = load_asset_data_uri("yanami-watermark.webp")
    think_uri = load_asset_data_uri("yanami-think.webp")
    catch_uri = load_asset_data_uri("yanami-catch.webp")

    mascot_img = (
        f'<div class="mascot-badge"><img src="{mascot_uri}" alt="Yanami Anna" width="66" height="66"></div>'
        if mascot_uri else ""
    )
    watermark_bg = f'<img class="sheet-watermark" src="{watermark_uri}" alt="" aria-hidden="true">' if watermark_uri else ""
    reader_wm = f'<img class="reader-watermark" src="{watermark_uri}" alt="" aria-hidden="true">' if watermark_uri else ""
    think_img = f'<img class="yanami-pixel" src="{think_uri}" alt="" width="44" height="44" aria-hidden="true">' if think_uri else ""
    catch_img = f'<img class="yanami-pixel-sm" src="{catch_uri}" alt="" width="34" height="34" aria-hidden="true">' if catch_uri else ""

    # Let the complete lead flow across the page before laying out shorter features.
    lead_html = ""
    lead_chart_for_rail = ""
    if ed["lead_story"]:
        st = ed["lead_story"]
        lead_cat = cat_label(st["category"], lang, ed["custom_cats"])
        deck = ""
        if st["summary"] and (not st["body"] or st["summary"] != st["body"][0]):
            deck = f'<p class="lead-deck">{esc(st["summary"])}</p>'
        paragraphs = "".join(f"<p>{esc(p)}</p>" for p in st["body"])
        byline = " · ".join(x for x in [st["source_name"], st["published_at"], t["reading_time"].format(m=st["read_mins"])] if x)
        why_note = ""
        if st["why_it_matters"]:
            why_note = (
                f'<div class="yanami-note-card">{think_img}'
                f'<div class="yanami-note-copy"><strong>{esc(t["why_matters"])}</strong>'
                f'<p>{esc(st["why_it_matters"])}</p></div></div>'
            )
        ext_link = (
            f'<a class="quiet-ext" href="{esc(st["url"])}" target="_blank" rel="noopener noreferrer" onclick="event.stopPropagation()">{esc(t["original_source"])}</a>'
            if st["url"] else ""
        )
        lead_media = ""
        if st["image"]:
            cap = f'<figcaption>{esc(st["image_caption"])}</figcaption>' if st["image_caption"] else ""
            lead_media = (
                f'<figure class="lead-figure story-media">'
                f'<img src="{esc(st["image"])}" alt="{esc(st["title"])}" loading="eager" '
                f'onerror="this.closest(\'.story-media\').classList.add(\'hidden\')">'
                f'{cap}</figure>'
            )
        lead_metrics = render_metrics_html(st["metrics"])
        lead_chart_for_rail = render_chart_html(st["chart"])
        lead_blob = f"{st['title']} {st['summary']} {st['source_name']} {' '.join(st['body'])}".lower()
        lead_html = f"""
        <article class="lead-column story-clickable" data-story-id="{esc(st['id'])}" data-cat="{esc(st['category'])}" data-search="{esc(lead_blob)}" tabindex="0" role="button">
          <div class="kicker-line">
            <span class="kicker-pill">{esc(t["front_page"])}</span>
            <span class="kicker">{esc(lead_cat)}</span>
          </div>
          <h1 class="lead-headline">{esc(st["title"])}</h1>
          {deck}
          {lead_media}
          {lead_metrics}
          <div class="lead-prose">{paragraphs}</div>
          {why_note}
          <div class="story-meta-row">
            <span class="byline">{esc(byline)}</span>
            <div class="story-actions">
              <span class="read-cue">{esc(t["read_full"])}</span>
              {ext_link}
            </div>
          </div>
        </article>
        """

    # Clickable numbered TL;DR
    tldr_rows = []
    for idx, item in enumerate(ed["tldr"], 1):
        sid = item["story_id"]
        tldr_rows.append(
            f'<li><button type="button" class="index-btn" data-open-story="{esc(sid)}">'
            f'<span class="idx-num">{idx:02d}</span>'
            f'<span class="idx-text">{esc(item["text"])}</span>'
            f'<span class="idx-arrow" aria-hidden="true">→</span>'
            f"</button></li>"
        )

    index_html = ""
    if tldr_rows:
        index_html = f"""
        <aside class="front-index">
          <div class="rail-head">
            <h3>{esc(t['tldr_heading'])}</h3>
            <span class="rail-hint">{esc(t['tldr_hint'])}</span>
          </div>
          <ol class="index-list">{"".join(tldr_rows)}</ol>
        </aside>
        """

    # Umeko New Features corner
    umeko_html = ""
    u_ver = f'<span class="ver-stamp">{esc(ed["umeko"]["version"])}</span>' if ed["umeko"]["version"] else ""
    u_sum = f'<p class="umeko-lead">{esc(ed["umeko"]["summary"])}</p>' if ed["umeko"]["summary"] else ""
    if ed["umeko"]["items"]:
        u_rows = []
        for u in ed["umeko"]["items"]:
            u_rows.append(
                f'<li><button type="button" class="umeko-btn" data-open-story="{esc(u["id"])}">'
                f'<strong>{esc(u["title"])}</strong>'
                f'<span>{esc(u["summary"][:88] + ("…" if len(u["summary"]) > 88 else ""))}</span>'
                f"</button></li>"
            )
        umeko_html = f"""
        <aside class="umeko-corner" id="sec-umeko">
          <div class="umeko-corner-head">
            <div class="umeko-corner-title">{catch_img}<h3>{esc(t["umeko_heading"])}</h3></div>
            {u_ver}
          </div>
          {u_sum}
          <ul class="umeko-brief-list">{"".join(u_rows)}</ul>
          <button type="button" class="corner-more-btn" data-jump-tab="umeko">{esc(t["open_section"])}</button>
        </aside>
        """

    def pick_image(st: dict[str, Any]) -> str:
        if not st["image"]:
            return ""
        return (
            f'<div class="col-thumb story-media"><img src="{esc(st["image"])}" alt="{esc(st["title"])}" '
            f'onerror="this.closest(\'.story-media\').classList.add(\'hidden\')"></div>'
        )

    # The first inside story gets one adaptive slot, never a duplicate pick.
    next_html = ""
    if ed["sections"]:
        sec = ed["sections"][0]
        st = sec["items"][0]
        body = "".join(f"<p>{esc(p)}</p>" for p in st["body"])
        next_html = f"""
        <article class="next-story">
          <div class="pick-meta">{esc(sec["name"])}</div>
          <h2 class="pick-title">{esc(st["title"])}</h2>
          <div class="next-body">{pick_image(st)}{body}</div>
          <button type="button" class="next-read" data-open-story="{esc(st["id"])}">{esc(t["read_next"])}</button>
        </article>
        """

    pick_html = ""
    if len(ed["sections"]) > 1:
        sec = ed["sections"][1]
        st = sec["items"][0]
        pick_html = f"""
        <article class="pick-card story-clickable" data-story-id="{esc(st['id'])}" tabindex="0" role="button">
          {pick_image(st)}
          <div class="pick-meta">{esc(t['editors_picks'])} · {esc(sec['name'])}</div>
          <h3 class="pick-title">{esc(st['title'])}</h3>
        </article>
        """

    # Helper to render a single standard illustrated card
    def render_story_card(st: dict[str, Any], sec_id: str, sec_name: str) -> str:
        meta = " · ".join(x for x in [st["source_name"], st["published_at"]] if x)
        card_visual = ""
        if st["image"]:
            card_visual = (
                f'<div class="col-thumb story-media">'
                f'<img src="{esc(st["image"])}" alt="{esc(st["title"])}" loading="lazy" '
                f'onerror="this.closest(\'.story-media\').classList.add(\'hidden\')"></div>'
            )
        elif st["chart"]:
            card_visual = f'<div class="col-visual">{render_chart_html(st["chart"], compact=True)}</div>'
        elif st["metrics"]:
            card_visual = f'<div class="col-visual">{render_metrics_html(st["metrics"], compact=True)}</div>'
        blob = f"{st['title']} {st['summary']} {st['source_name']} {' '.join(st['body'])}".lower()
        return f"""
        <article class="news-col story-clickable" data-story-id="{esc(st['id'])}" data-cat="{esc(sec_id)}" data-sec-name="{esc(sec_name)}" data-search="{esc(blob)}" tabindex="0" role="button">
          {card_visual}
          <div class="col-kicker">{esc(meta)}</div>
          <h3 class="col-headline">{esc(st["title"])}</h3>
          <p class="col-excerpt">{esc(st["summary"])}</p>
          <div class="col-foot">
            <span class="read-cue">{esc(t["read_more"])}</span>
            <span class="read-min">{esc(t["reading_time"].format(m=st["read_mins"]))}</span>
          </div>
        </article>
        """

    # Real Multi-Edition Navigation Tabs (NO redundant "All Sections"!) + Dedicated Section Panes
    sections_html = []
    dir_cards = []
    nav_buttons = [
        f'<button type="button" class="nav-link active" data-tab="front">{esc(t["front_tab"])}</button>'
    ]
    for s_idx, sec in enumerate(ed["sections"], 2):
        cnt = len(sec["items"])
        sec_no = t["sec_prefix"].format(n=s_idx)
        nav_buttons.append(
            f'<button type="button" class="nav-link" data-tab="{esc(sec["id"])}">'
            f'{esc(sec["name"])}<span class="nav-cnt">{cnt}</span></button>'
        )

        # Build Section Feature Hero (1st story) + Illustrated Grid (remaining stories)
        feat_html = ""
        rest_items = sec["items"]
        if len(sec["items"]) >= 2:
            fst = sec["items"][0]
            rest_items = sec["items"][1:]
            f_vis = ""
            if fst["image"]:
                f_cap = f'<figcaption>{esc(fst["image_caption"])}</figcaption>' if fst["image_caption"] else ""
                f_vis = (
                    f'<figure class="sec-feat-figure story-media">'
                    f'<img src="{esc(fst["image"])}" alt="{esc(fst["title"])}" loading="lazy" '
                    f'onerror="this.closest(\'.story-media\').classList.add(\'hidden\')">{f_cap}</figure>'
                )
            elif fst["chart"]:
                f_vis = f'<div class="sec-feat-visual">{render_chart_html(fst["chart"])}</div>'
            elif fst["metrics"]:
                f_vis = f'<div class="sec-feat-visual">{render_metrics_html(fst["metrics"])}</div>'
            if fst["image"] and fst["metrics"]:
                f_vis += render_metrics_html(fst["metrics"], compact=True)
            media = f'<div class="sec-feat-media">{f_vis}</div>' if f_vis else ""
            f_meta = " · ".join(x for x in [fst["source_name"], fst["published_at"], t["reading_time"].format(m=fst["read_mins"])] if x)
            f_pts = ""
            if fst["key_points"]:
                pts = "".join(f"<li>{esc(p)}</li>" for p in fst["key_points"][:3])
                f_pts = f'<ul class="sec-feat-pts">{pts}</ul>'
            f_why = f'<div class="sec-feat-why">{think_img}<div><strong>{esc(t["why_matters"])}</strong><p>{esc(fst["why_it_matters"])}</p></div></div>' if fst["why_it_matters"] else ""
            f_blob = f"{fst['title']} {fst['summary']} {fst['source_name']} {' '.join(fst['body'])}".lower()
            feat_html = f"""
            <article class="sec-feature story-clickable" data-story-id="{esc(fst['id'])}" data-cat="{esc(sec['id'])}" data-sec-name="{esc(sec['name'])}" data-search="{esc(f_blob)}" tabindex="0" role="button">
              {media}
              <div class="sec-feat-copy">
                <div class="kicker-line">
                  <span class="kicker-pill">{esc(t["sec_lead_badge"])}</span>
                  <span class="kicker">{esc(f_meta)}</span>
                </div>
                <h3 class="sec-feat-title">{esc(fst["title"])}</h3>
                <p class="sec-feat-summary">{esc(fst["summary"])}</p>
                {f_pts}
                {f_why}
                <div class="sec-feat-foot"><span class="read-cue">{esc(t["read_full"])}</span></div>
              </div>
            </article>
            """

        cards = [render_story_card(st, sec["id"], sec["name"]) for st in rest_items]
        sections_html.append(f"""
        <section class="edition-section edition-pane hidden" data-section="{esc(sec['id'])}" data-edition-pane="{esc(sec['id'])}">
          <div class="sec-head-bar">
            <div class="sec-head-left">
              <span class="sec-num">{esc(sec_no)}</span>
              <h2>{esc(sec["name"])}</h2>
              <span class="sec-count">{esc(t["unit_items"].format(n=cnt))}</span>
            </div>
            <button type="button" class="back-front-btn" data-jump-tab="front">{esc(t["back_front"])}</button>
          </div>
          {feat_html}
          <div class="broadsheet-grid">
            {"".join(cards)}
          </div>
        </section>
        """)

        # Directory card for Front Page bottom strip
        top_title = sec["items"][0]["title"] if sec["items"] else ""
        dir_cards.append(f"""
        <button type="button" class="dir-card" data-jump-tab="{esc(sec['id'])}">
          <div class="dir-card-top">
            <span class="sec-num">{esc(sec_no)}</span>
            <span class="dir-cnt">{esc(t["unit_items"].format(n=cnt))}</span>
          </div>
          <div class="dir-name">{esc(sec["name"])}</div>
          <div class="dir-lead">{esc(top_title)}</div>
          <span class="dir-cta">{esc(t["open_section"])}</span>
        </button>
        """)

    # Dedicated Umeko Updates Edition Tab & Pane
    umeko_pane_html = ""
    if ed["umeko"]["items"]:
        u_cnt = len(ed["umeko"]["items"])
        u_sec_no = t["sec_prefix"].format(n=len(ed["sections"]) + 2)
        nav_buttons.append(
            f'<button type="button" class="nav-link" data-tab="umeko">'
            f'{esc(t["nav_umeko"])}<span class="nav-cnt">{u_cnt}</span></button>'
        )
        u_cards = [render_story_card(u, "umeko", t["nav_umeko"]) for u in ed["umeko"]["items"]]
        u_intro = f'<p class="umeko-pane-intro">{esc(ed["umeko"]["summary"])}</p>' if ed["umeko"]["summary"] else ""
        umeko_pane_html = f"""
        <section class="edition-section edition-pane hidden" data-section="umeko" data-edition-pane="umeko">
          <div class="sec-head-bar">
            <div class="sec-head-left">
              {catch_img}
              <span class="sec-num">{esc(u_sec_no)}</span>
              <h2>{esc(t["umeko_heading"])}</h2>
              {u_ver}
            </div>
            <button type="button" class="back-front-btn" data-jump-tab="front">{esc(t["back_front"])}</button>
          </div>
          {u_intro}
          <div class="broadsheet-grid two-up">
            {"".join(u_cards)}
          </div>
        </section>
        """
        dir_cards.append(f"""
        <button type="button" class="dir-card" data-jump-tab="umeko">
          <div class="dir-card-top">
            <span class="sec-num">{esc(u_sec_no)}</span>
            {u_ver or f'<span class="dir-cnt">{esc(t["unit_items"].format(n=u_cnt))}</span>'}
          </div>
          <div class="dir-name">{esc(t["nav_umeko"])}</div>
          <div class="dir-lead">{esc(ed["umeko"]["items"][0]["title"])}</div>
          <span class="dir-cta">{esc(t["open_section"])}</span>
        </button>
        """)

    dr_html = render_deep_research_html(ed["deep_research"], lang)
    if dr_html:
        dr_html = dr_html.replace('class="edition-section dr-spread"', 'class="edition-section edition-pane dr-spread hidden" data-edition-pane="deep_research"', 1)
        nav_buttons.append(f'<button type="button" class="nav-link" data-tab="deep_research">{esc(t["nav_research"])}</button>')

    directory_html = ""
    if dir_cards:
        directory_html = f"""
        <section class="edition-directory" id="editionDirectory">
          <div class="dir-head">
            <h3>{esc(t["inside_editions"])}</h3>
          </div>
          <div class="dir-grid">{"".join(dir_cards)}</div>
        </section>
        """

    # Source status colophon
    ok_cnt = sum(1 for s in ed["source_status"] if s.get("status") == "ok")
    err_cnt = sum(1 for s in ed["source_status"] if s.get("status") not in ("ok", None, ""))
    tot_cnt = len(ed["source_status"])
    status_summary = t["sources_ok"].format(ok=ok_cnt, total=tot_cnt) if tot_cnt else ""
    if err_cnt:
        status_summary += f" · {t['sources_degraded'].format(err=err_cnt)}"

    src_rows = []
    for s in ed["source_status"]:
        st_v = str(s.get("status") or "ok")
        badge = "OK" if st_v == "ok" else st_v.upper()
        err_note = f" — {s.get('error')}" if s.get("error") else ""
        src_rows.append(
            f'<li><span class="src-dot src-{esc(st_v)}"></span>'
            f'<strong>{esc(s.get("name") or s.get("id"))}</strong> '
            f'<span class="muted">({esc(badge)} · {int(s.get("count") or 0)}{esc(err_note)})</span></li>'
        )
    colophon_details = (
        f'<details class="colophon-details"{" open" if err_cnt else ""}>'
        f'<summary>{esc(t["colophon_sources"])} · {esc(status_summary)}</summary>'
        f'<ul class="src-list">{"".join(src_rows)}</ul></details>'
        if src_rows else ""
    )

    stories_payload = js_safe_json(ed["all_stories"])
    md_payload = js_safe_json(build_markdown_digest(ed))
    ui_payload = js_safe_json({
        "story_counter": t["story_counter"],
        "reading_time": t["reading_time"],
        "key_points": t["key_points"],
        "why_matters": t["why_matters"],
        "original_source": t["original_source"],
        "copied_md": t["copied_md"],
        "copy_fail": t["copy_fail"],
        "search_count": t["search_count"],
        "read_more": t["read_more"],
    })

    goal_line = f' · {esc(ed["goal"])}' if ed["goal"] else ""

    return f"""<!DOCTYPE html>
<html lang="{esc(t['html_lang'])}" data-theme="yanami">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(ed['title'])} — {esc(ed['date'])}</title>
<style>
  /* Exact Umeko Desktop palette tokens aligned with app/qml/theme.js */
  :root, html[data-theme="yanami"] {{
    --bg: #f4f7ff;
    --sidebar: #e9effd;
    --surface: #ffffff;
    --bubble: #e5ecfc;
    --hover: #dce6fc;
    --line: #d6e1f7;
    --rule-strong: #2f5597;
    --ink: #283957;
    --ink-soft: #3a4d6d;
    --muted: #697d9f;
    --accent: #456fbe;
    --accent-deep: #2f5597;
    --accent-bg: #e6edff;
    --gold: #eab938;
    --gold-soft: #fff8de;
    --gold-ink: #8a6410;
    --danger: #a25a44;
    --sheet-shadow: 0 4px 28px rgba(40, 57, 87, 0.06);
    --modal-shadow: 0 24px 68px rgba(24, 34, 56, 0.22);
    --wm-opacity: 0.09;
    --serif: "Songti SC", "STSong", "Noto Serif CJK SC", "Source Han Serif SC", Georgia, "Times New Roman", serif;
    --sans: "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    --mono: ui-monospace, "SF Mono", Menlo, Consolas, monospace;
  }}
  html[data-theme="light"] {{
    --bg: #f2f3ef;
    --sidebar: #f2f3ef;
    --surface: #fcfcfa;
    --bubble: #f0f1ee;
    --hover: #e9ede7;
    --line: #e2e6dd;
    --rule-strong: #252d28;
    --ink: #252d28;
    --ink-soft: #3b4640;
    --muted: #6f7971;
    --accent: #365e47;
    --accent-deep: #274734;
    --accent-bg: #eaf0e8;
    --gold: #d4a63a;
    --gold-soft: #f7f2df;
    --gold-ink: #7d5b12;
    --danger: #a25a44;
    --sheet-shadow: 0 4px 24px rgba(37, 45, 40, 0.06);
    --modal-shadow: 0 24px 64px rgba(20, 26, 22, 0.2);
    --wm-opacity: 0.055;
  }}
  html[data-theme="dark"] {{
    --bg: #12161f;
    --sidebar: #171d29;
    --surface: #1b2231;
    --bubble: #222c40;
    --hover: #26324a;
    --line: #2a364d;
    --rule-strong: #7ca6f5;
    --ink: #eaf0fa;
    --ink-soft: #c5d1e5;
    --muted: #8495b3;
    --accent: #7ca6f5;
    --accent-deep: #98bafc;
    --accent-bg: #1e2d48;
    --gold: #f0c95c;
    --gold-soft: #2e2918;
    --gold-ink: #f5d67b;
    --danger: #e7a791;
    --sheet-shadow: 0 8px 36px rgba(0, 0, 0, 0.35);
    --modal-shadow: 0 24px 72px rgba(0, 0, 0, 0.6);
    --wm-opacity: 0.06;
  }}

  *, *::before, *::after {{ box-sizing: border-box; }}
  html.theme-switching *, html.theme-switching *::before, html.theme-switching *::after {{ transition: none !important; }}
  html, body {{
    margin: 0; padding: 0;
    background: var(--bg); color: var(--ink);
    font-family: var(--sans); font-size: 15.5px; line-height: 1.78;
    -webkit-font-smoothing: antialiased;
  }}
  a {{ color: var(--accent); text-decoration: none; }}
  a:hover {{ text-decoration: underline; }}

  .page-frame {{
    max-width: 1680px; width: 100%; margin: 0 auto;
    padding: 14px 20px 44px;
  }}

  /* Umeko Desktop unified card container hosting the wide broadsheet */
  .sheet {{
    position: relative; overflow: hidden;
    background: var(--surface);
    border: 1px solid var(--line);
    border-radius: 16px;
    box-shadow: var(--sheet-shadow);
    padding: 16px 32px 48px;
  }}
  .sheet-watermark {{
    position: absolute; top: 8px; right: 12px;
    width: 215px; height: auto;
    opacity: var(--wm-opacity);
    pointer-events: none; user-select: none;
    z-index: 0;
  }}
  .sheet > :not(.sheet-watermark) {{ position: relative; z-index: 1; }}

  /* Top Umeko Desktop utility bar */
  .top-bar {{
    display: flex; align-items: center; justify-content: space-between;
    gap: 12px; flex-wrap: wrap;
    padding-bottom: 12px;
    border-bottom: 1px solid var(--line);
    font-size: 12.5px; color: var(--muted);
  }}
  .top-meta {{
    display: flex; align-items: center; gap: 9px; flex-wrap: wrap;
    font-family: var(--mono);
  }}
  .ribbon-icon {{ vertical-align: -3px; flex-shrink: 0; }}
  .top-tools {{ display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }}
  .theme-seg {{
    display: inline-flex; align-items: center; gap: 2px;
    background: var(--sidebar); border: 1px solid var(--line);
    border-radius: 8px; padding: 2px;
  }}
  .theme-pill {{
    appearance: none; background: transparent; border: none;
    border-radius: 6px; padding: 3px 9px;
    font-size: 12px; font-family: var(--sans); font-weight: 500;
    color: var(--muted); cursor: pointer;
  }}
  .theme-pill:hover {{ color: var(--ink); }}
  .theme-pill.active {{
    background: var(--surface); color: var(--accent-deep); font-weight: 600;
    box-shadow: 0 1px 2px rgba(40, 57, 87, 0.08);
  }}
  .tool-btn {{
    appearance: none; background: var(--sidebar); color: var(--ink-soft);
    border: 1px solid var(--line); border-radius: 8px;
    padding: 4px 11px; font-size: 12px; font-family: var(--sans); font-weight: 500;
    cursor: pointer; transition: color .15s, border-color .15s, background .15s;
  }}
  .tool-btn:hover {{ color: var(--accent-deep); border-color: var(--accent); background: var(--accent-bg); }}

  /* Umeko DAILY Broadsheet Masthead with Yanami Ribbon Rule */
  .masthead {{
    display: grid;
    grid-template-columns: auto minmax(0, 1fr) minmax(240px, 310px);
    align-items: center;
    gap: 20px;
    padding: 22px 0 20px;
    border-bottom: 3px solid var(--rule-strong);
    position: relative;
  }}
  .masthead::after {{
    content: ""; display: block; position: absolute; left: 0; right: 0; bottom: -7px;
    border-bottom: 2px solid var(--gold);
  }}
  .mascot-badge {{
    width: 76px; height: 76px; border-radius: 50%;
    background: var(--accent-bg);
    border: 2px solid var(--accent);
    box-shadow: 0 0 0 3px var(--gold-soft), 0 4px 12px rgba(47, 85, 151, 0.12);
    overflow: hidden; display: flex; align-items: center; justify-content: center;
    flex-shrink: 0;
  }}
  .mascot-badge img {{ width: 72px; height: 72px; object-fit: contain; display: block; }}

  .masthead-center {{ min-width: 0; }}
  .masthead-en {{
    font-family: var(--mono); font-size: 11px; letter-spacing: 0.22em;
    color: var(--accent); text-transform: uppercase; font-weight: 600;
    margin-bottom: 4px;
  }}
  .masthead-title {{
    margin: 0; font-family: var(--serif);
    font-size: clamp(34px, 4.4vw, 48px); font-weight: 700;
    letter-spacing: 0.02em; line-height: 1.08; color: var(--ink);
  }}
  .brand-umeko {{ color: var(--ink); }}
  .brand-daily {{
    color: var(--accent);
    letter-spacing: 0.08em;
    font-weight: 700;
    padding-bottom: 2px;
    border-bottom: 3px solid var(--gold);
  }}
  .masthead-sub {{
    margin: 8px 0 0; font-size: 13.2px; color: var(--muted);
    letter-spacing: 0.02em;
  }}

  /* Yanami Morning Dispatch Bubble (Umeko Desktop chat bubble style) */
  .yanami-speech {{
    background: var(--bubble);
    border: 1px solid var(--line);
    border-radius: 12px 12px 12px 4px;
    padding: 11px 14px;
    font-size: 12.8px; line-height: 1.58; color: var(--ink-soft);
  }}
  .yanami-speech-tag {{
    display: inline-flex; align-items: center; gap: 6px;
    font-size: 11px; font-weight: 700; color: var(--accent-deep);
    letter-spacing: 0.04em; margin-bottom: 4px;
  }}
  .yanami-speech-dot {{
    width: 7px; height: 7px; border-radius: 50%;
    background: var(--gold); border: 1.5px solid var(--accent-deep);
    display: inline-block;
  }}
  .yanami-speech p {{ margin: 0; }}

  /* Edition Navigation Bar */
  .edition-nav {{
    display: flex; align-items: center; justify-content: space-between;
    gap: 16px; flex-wrap: wrap;
    padding: 14px 0 12px; margin-top: 8px;
    border-bottom: 1px solid var(--line);
  }}
  .nav-links {{ display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }}
  .nav-link {{
    appearance: none; background: transparent; border: 1px solid transparent;
    border-radius: 8px; padding: 6px 13px; font-size: 13.5px; font-weight: 500;
    color: var(--muted); cursor: pointer; font-family: var(--sans);
    display: inline-flex; align-items: center; gap: 6px;
  }}
  .nav-link:hover {{ color: var(--ink); background: var(--sidebar); }}
  .nav-link.active {{
    color: var(--accent-deep); font-weight: 700;
    background: var(--accent-bg); border-color: var(--line);
  }}
  .nav-cnt {{
    font-family: var(--mono); font-size: 11px; font-weight: 700;
    background: var(--sidebar); color: var(--muted);
    padding: 0 6px; border-radius: 999px; line-height: 1.5;
  }}
  .nav-link.active .nav-cnt {{ background: var(--surface); color: var(--accent-deep); }}
  .search-input {{
    appearance: none; background: var(--sidebar); color: var(--ink);
    border: 1px solid var(--line); border-radius: 8px;
    padding: 6px 12px; width: 240px; font-size: 13px; font-family: var(--sans);
    outline: none; transition: border-color .15s, width .2s, background .15s;
  }}
  .search-input:focus {{ border-color: var(--accent); background: var(--surface); width: 280px; }}
  .search-input::placeholder {{ color: var(--muted); }}

  /* A full-width lead followed by only the features present in this edition. */
  .front-page {{
    margin-top: 22px; padding-bottom: 22px; border-bottom: 1px solid var(--line);
  }}
  .front-page:not(:has(article, aside)), .front-features:not(:has(> *)) {{ display: none; }}
  .lead-column {{ cursor: pointer; }}
  .lead-column + .front-features {{ margin-top: 18px; }}
  .front-features > * {{ break-inside: avoid; margin: 0 0 18px; }}
  .sheet, .reader-scroll {{ overflow-wrap: anywhere; }}
  .lead-prose:empty, .col-excerpt:empty, .col-kicker:empty {{ display: none; }}
  .lead-column:hover .lead-headline {{ color: var(--accent); }}
  .kicker-line {{
    display: flex; align-items: center; gap: 8px;
    font-size: 12px; font-weight: 700; letter-spacing: 0.06em;
    text-transform: uppercase; margin-bottom: 11px; color: var(--muted);
  }}
  .kicker-pill {{
    background: var(--accent); color: #ffffff;
    padding: 2px 9px; border-radius: 999px;
    font-size: 11px; font-weight: 700; letter-spacing: 0.05em;
  }}
  html[data-theme="dark"] .kicker-pill {{ color: #12161f; }}
  .lead-headline {{
    margin: 0 0 12px; font-family: var(--serif);
    font-size: clamp(26px, 3vw, 35px); font-weight: 700;
    line-height: 1.28; color: var(--ink);
  }}
  .lead-deck {{
    margin: 0 0 16px; font-size: 16.2px; line-height: 1.65;
    color: var(--ink-soft); font-weight: 500;
  }}

  /* Illustrated Editorial Figures, Metrics Strip & SVG-style Bar Charts */
  .lead-figure {{
    margin: 0 0 16px; padding: 0;
    border: 1px solid var(--line); border-radius: 12px;
    overflow: hidden; background: var(--sidebar);
  }}
  .lead-figure img {{
    display: block; width: 100%; aspect-ratio: 2 / 1; max-height: 265px;
    object-fit: cover; transition: transform .35s ease;
  }}
  .lead-column:hover .lead-figure img {{ transform: scale(1.015); }}
  .lead-figure figcaption, .reader-figure figcaption {{
    padding: 7px 13px; font-size: 12px; color: var(--muted);
    background: var(--sidebar); border-top: 1px solid var(--line);
    line-height: 1.45;
  }}

  .col-thumb {{
    margin: 0 0 12px; border-radius: 9px; overflow: hidden;
    border: 1px solid var(--line); background: var(--sidebar);
    aspect-ratio: 16 / 9;
  }}
  .col-thumb img {{
    display: block; width: 100%; height: 100%;
    object-fit: cover; transition: transform .3s ease;
  }}
  .news-col:hover .col-thumb img {{ transform: scale(1.03); }}
  .col-visual {{ margin: 0 0 12px; }}

  .metrics-strip {{
    display: grid; grid-template-columns: repeat(auto-fit, minmax(120px, 1fr));
    gap: 10px; margin: 0 0 16px;
  }}
  .metrics-strip.compact {{ gap: 8px; margin: 0; }}
  .m-cell {{
    background: var(--sidebar); border: 1px solid var(--line);
    border-top: 2.5px solid var(--accent); border-radius: 9px;
    padding: 9px 11px; display: flex; flex-direction: column; gap: 2px;
  }}
  .metrics-strip.compact .m-cell {{ padding: 8px 10px; }}
  .m-val {{
    font-family: var(--mono); font-size: 19px; font-weight: 700;
    color: var(--accent-deep); line-height: 1.2;
  }}
  .metrics-strip.compact .m-val {{ font-size: 16px; }}
  .m-lbl {{ font-size: 11.8px; font-weight: 600; color: var(--ink); line-height: 1.35; }}
  .m-sub {{ font-size: 11px; color: var(--muted); line-height: 1.3; }}

  .editorial-chart {{
    background: var(--sidebar); border: 1px solid var(--line);
    border-radius: 10px; padding: 12px 14px; margin: 0 0 16px;
  }}
  .editorial-chart.compact {{ padding: 10px 12px; margin: 0; }}
  .chart-title {{
    font-size: 12.2px; font-weight: 700; color: var(--ink);
    margin-bottom: 9px; display: flex; align-items: baseline; justify-content: space-between; gap: 8px;
  }}
  .chart-unit {{ font-family: var(--mono); font-size: 11px; font-weight: 500; color: var(--muted); }}
  .chart-rows {{ display: flex; flex-direction: column; gap: 7px; }}
  .chart-row-head {{
    display: flex; align-items: baseline; justify-content: space-between;
    gap: 8px; font-size: 12px; margin-bottom: 3px;
  }}
  .chart-lbl {{ color: var(--ink-soft); font-weight: 500; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
  .chart-val {{ font-family: var(--mono); font-size: 11.8px; font-weight: 700; color: var(--accent-deep); flex-shrink: 0; }}
  .chart-track {{
    height: 7px; background: var(--surface); border: 1px solid var(--line);
    border-radius: 999px; overflow: hidden;
  }}
  .chart-bar-fill {{
    height: 100%; background: var(--accent); border-radius: 999px;
    opacity: 0.78;
  }}
  .chart-bar-fill.hi {{
    background: linear-gradient(90deg, var(--accent) 0%, var(--gold) 100%);
    opacity: 1;
  }}

  .reader-figure {{
    margin: 0 0 18px; padding: 0;
    border: 1px solid var(--line); border-radius: 10px;
    overflow: hidden; background: var(--sidebar);
  }}
  .reader-figure img {{
    display: block; width: 100%; max-height: 360px; object-fit: cover;
  }}
  .lead-prose {{
    columns: 320px 3; column-gap: 28px; column-rule: 1px solid var(--line);
    font-size: 14.8px; line-height: 1.84; color: var(--ink-soft);
    margin-bottom: 16px;
  }}
  .lead-prose p {{ margin: 0 0 12px; text-align: justify; }}
  html[lang="en"] .lead-prose p,
  html[lang="en"] .col-excerpt,
  html[lang="en"] .reader-body p {{ text-align: left; }}

  /* Yanami Editorial Note Card */
  .yanami-note-card {{
    display: flex; align-items: flex-start; gap: 12px;
    background: var(--bubble);
    border: 1px solid var(--line);
    border-left: 3.5px solid var(--accent);
    border-radius: 10px;
    padding: 12px 15px;
    margin: 14px 0 16px;
  }}
  .yanami-pixel {{
    width: 44px; height: 44px; flex-shrink: 0;
    image-rendering: pixelated; object-fit: contain;
    background: var(--surface); border-radius: 10px;
    border: 1px solid var(--line); padding: 2px;
  }}
  .yanami-note-copy {{ min-width: 0; }}
  .yanami-note-copy strong {{
    display: block; font-size: 12.2px; color: var(--accent-deep);
    letter-spacing: 0.03em; margin-bottom: 3px;
  }}
  .yanami-note-copy p {{
    margin: 0; font-size: 13.8px; line-height: 1.65; color: var(--ink-soft);
  }}

  .story-meta-row {{
    display: flex; align-items: center; justify-content: space-between;
    gap: 12px; flex-wrap: wrap; padding-top: 10px;
    border-top: 1px dashed var(--line); font-size: 12.5px; color: var(--muted);
  }}
  .story-actions {{ display: flex; align-items: center; gap: 14px; }}
  .read-cue {{ color: var(--accent); font-weight: 600; font-size: 13px; }}
  .quiet-ext {{ color: var(--muted); font-size: 12px; }}

  /* Clickable index */
  .rail-head {{
    display: flex; align-items: baseline; justify-content: space-between;
    gap: 8px; margin-bottom: 8px;
  }}
  .rail-head h3 {{
    margin: 0; font-family: var(--serif); font-size: 17px; font-weight: 700;
    letter-spacing: 0.03em; color: var(--ink);
  }}
  .rail-hint {{ font-size: 11.5px; color: var(--muted); }}
  .index-list {{ list-style: none; margin: 0; padding: 0; }}
  .index-list li {{ border-top: 1px solid var(--line); }}
  .index-list li:last-child {{ border-bottom: 1px solid var(--line); }}
  .index-btn {{
    width: 100%; appearance: none; background: transparent; border: none;
    border-radius: 6px;
    display: grid; grid-template-columns: 28px 1fr 16px; gap: 10px; align-items: start;
    padding: 10px 6px; text-align: left; cursor: pointer; color: var(--ink);
    font-family: var(--sans); font-size: 13.8px; line-height: 1.5;
  }}
  .index-btn:hover {{ background: var(--hover); color: var(--accent-deep); }}
  .idx-num {{
    font-family: var(--mono); font-size: 13.5px; font-weight: 700;
    color: var(--accent); line-height: 1.5;
  }}
  .idx-arrow {{ color: var(--muted); font-size: 13px; opacity: 0.55; transition: transform .15s, opacity .15s; }}
  .index-btn:hover .idx-arrow {{ transform: translateX(3px); opacity: 1; color: var(--accent); }}

  /* Umeko New Features Sidebar Card */
  .umeko-corner {{
    background: var(--sidebar);
    border: 1px solid var(--line);
    border-top: 3px solid var(--accent);
    border-radius: 12px;
    padding: 14px 16px;
  }}
  .umeko-corner-head {{
    display: flex; align-items: center; justify-content: space-between;
    gap: 8px; margin-bottom: 6px;
  }}
  .umeko-corner-title {{
    display: flex; align-items: center; gap: 8px;
  }}
  .umeko-corner-title h3 {{
    margin: 0; font-family: var(--serif); font-size: 16px; font-weight: 700; color: var(--ink);
  }}
  .yanami-pixel-sm {{
    width: 34px; height: 34px; flex-shrink: 0;
    image-rendering: pixelated; object-fit: contain;
    background: var(--surface); border-radius: 8px;
    border: 1px solid var(--line); padding: 2px;
  }}
  .ver-stamp {{
    font-family: var(--mono); font-size: 11px; font-weight: 700;
    color: var(--gold-ink); background: var(--gold-soft);
    border: 1px solid var(--gold);
    padding: 2px 7px; border-radius: 999px;
  }}
  .umeko-lead {{ margin: 4px 0 10px; font-size: 12.8px; color: var(--muted); line-height: 1.55; }}
  .umeko-brief-list {{ list-style: none; margin: 0; padding: 0; }}
  .umeko-brief-list li {{ border-top: 1px solid var(--line); }}
  .umeko-btn {{
    width: 100%; appearance: none; background: transparent; border: none;
    border-radius: 6px;
    display: flex; flex-direction: column; gap: 3px; text-align: left;
    padding: 9px 4px; cursor: pointer; font-family: var(--sans);
  }}
  .umeko-btn strong {{ font-size: 13.6px; color: var(--ink); font-weight: 600; line-height: 1.4; }}
  .umeko-btn strong::after {{ content: " →"; color: var(--accent); opacity: 0.65; font-weight: 400; }}
  .umeko-btn span {{ font-size: 12.5px; color: var(--muted); line-height: 1.5; }}
  .umeko-btn:hover {{ background: var(--hover); }}
  .umeko-btn:hover strong {{ color: var(--accent-deep); }}
  .umeko-btn:hover strong::after {{ opacity: 1; }}
  .corner-more-btn {{
    margin-top: 8px; width: 100%; appearance: none;
    background: var(--surface); color: var(--accent-deep);
    border: 1px solid var(--line); border-radius: 8px;
    padding: 6px 10px; font-size: 12.2px; font-weight: 600;
    cursor: pointer; font-family: var(--sans);
  }}
  .corner-more-btn:hover {{ background: var(--accent-bg); border-color: var(--accent); }}

  /* The next headline and its action always stay together. */
  .next-story, .pick-card {{
    background: var(--bg); border: 1px solid var(--line); border-radius: 10px;
    padding: 14px 16px;
  }}
  .next-story {{ border-top: 3px solid var(--accent); }}
  .next-read {{
    appearance: none; border: none; border-radius: 8px; margin-top: 12px;
    background: var(--accent-deep); color: var(--surface); padding: 7px 16px;
    font: 600 14px var(--sans); cursor: pointer;
  }}
  .next-read:hover {{ background: var(--accent); }}
  .next-body .col-thumb, .pick-card .col-thumb {{ width: 100%; max-height: 265px; margin-top: 10px; }}
  .next-body p {{ margin: 10px 0 0; font-size: 14.8px; color: var(--ink-soft); }}
  .next-story.teaser .next-body {{ display: none; }}
  .pick-card {{ cursor: pointer; }}
  .pick-card:hover {{ background: var(--hover); }}
  .pick-card:hover .pick-title {{ color: var(--accent-deep); }}
  .pick-meta {{ font-family: var(--mono); font-size: 12px; color: var(--accent); margin-bottom: 5px; }}
  .pick-title {{ margin: 0; font: 700 19px/1.4 var(--serif); color: var(--ink); }}
  .next-story .pick-title {{ font-size: 22px; }}

  /* Front-Page Bottom Edition Directory */
  .edition-directory {{ margin-top: 26px; }}
  .dir-head {{ margin-bottom: 12px; }}
  .dir-head h3 {{
    margin: 0; font-family: var(--serif); font-size: 17px; font-weight: 700;
    color: var(--ink); letter-spacing: 0.03em;
  }}
  .dir-grid {{
    display: grid; grid-template-columns: repeat(auto-fit, minmax(230px, 1fr));
    align-items: start; gap: 12px;
  }}
  .dir-card {{
    appearance: none; text-align: left; font-family: var(--sans);
    background: var(--bg); border: 1px solid var(--line); border-radius: 11px;
    padding: 13px 15px; cursor: pointer;
    display: flex; flex-direction: column; gap: 6px;
  }}
  .dir-card:hover {{ background: var(--hover); border-color: var(--accent); }}
  .dir-card-top {{ display: flex; align-items: center; justify-content: space-between; gap: 8px; }}
  .dir-cnt {{ font-family: var(--mono); font-size: 11px; color: var(--muted); }}
  .dir-name {{ font-family: var(--serif); font-size: 16.5px; font-weight: 700; color: var(--ink); }}
  .dir-lead {{
    font-size: 12.8px; line-height: 1.5; color: var(--ink-soft);
  }}
  .dir-cta {{ font-size: 12px; font-weight: 600; color: var(--accent); margin-top: 2px; }}

  /* Dedicated Section Edition Panes */
  .edition-section {{ margin-top: 20px; }}
  .sec-head-bar {{
    display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap;
    padding: 10px 0 10px; margin-bottom: 20px;
    border-top: 2px solid var(--rule-strong);
    border-bottom: 1px solid var(--line);
  }}
  .sec-head-left {{ display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }}
  .sec-count {{ font-family: var(--mono); font-size: 12px; color: var(--muted); }}
  .back-front-btn {{
    appearance: none; background: var(--sidebar); color: var(--accent-deep);
    border: 1px solid var(--line); border-radius: 8px;
    padding: 4px 11px; font-size: 12.2px; font-weight: 600;
    cursor: pointer; font-family: var(--sans);
  }}
  .back-front-btn:hover {{ background: var(--accent-bg); border-color: var(--accent); }}
  .sec-num {{
    font-family: var(--mono); font-size: 11.5px; font-weight: 700;
    letter-spacing: 0.08em; color: var(--accent);
    background: var(--accent-bg); padding: 2px 8px; border-radius: 999px;
    text-transform: uppercase;
  }}
  .sec-head-bar h2 {{
    margin: 0; font-family: var(--serif); font-size: 22px; font-weight: 700;
    letter-spacing: 0.03em; color: var(--ink);
  }}
  .umeko-pane-intro {{ margin: -6px 0 18px; font-size: 14.5px; color: var(--ink-soft); }}

  /* 2-Column Section Feature Hero */
  .sec-feature {{
    display: flex; flex-wrap: wrap;
    gap: 26px; align-items: start;
    padding: 18px 20px; margin-bottom: 24px;
    background: var(--bg); border: 1px solid var(--line); border-radius: 12px;
    cursor: pointer;
  }}
  .sec-feature:hover {{ border-color: var(--accent); }}
  .sec-feature:hover .sec-feat-title {{ color: var(--accent); }}
  .sec-feature > * {{ flex: 1 1 320px; min-width: 0; }}
  .sec-feat-media:not(:has(> :not(.hidden))) {{ display: none; }}
  .sec-feat-media {{ display: flex; flex-direction: column; gap: 10px; }}
  .sec-feat-figure {{
    margin: 0; border-radius: 10px; overflow: hidden;
    border: 1px solid var(--line); background: var(--surface);
  }}
  .sec-feat-figure img {{ width: 100%; aspect-ratio: 16 / 9; object-fit: cover; display: block; }}
  .sec-feat-figure figcaption {{
    padding: 6px 11px; font-size: 11.8px; color: var(--muted);
    background: var(--sidebar); border-top: 1px solid var(--line);
  }}
  .sec-feat-title {{
    margin: 0 0 10px; font-family: var(--serif); font-size: clamp(21px, 2.2vw, 27px);
    font-weight: 700; line-height: 1.32; color: var(--ink);
  }}
  .sec-feat-summary {{ margin: 0 0 12px; font-size: 14.8px; line-height: 1.72; color: var(--ink-soft); }}
  .sec-feat-pts {{ margin: 0 0 12px; padding-left: 18px; font-size: 13.5px; color: var(--ink-soft); }}
  .sec-feat-pts li {{ margin-bottom: 4px; }}
  .sec-feat-why {{
    display: flex; align-items: flex-start; gap: 10px;
    background: var(--bubble); border: 1px solid var(--line); border-left: 3px solid var(--accent);
    border-radius: 9px; padding: 10px 12px; margin-bottom: 12px;
  }}
  .sec-feat-why strong {{ display: block; font-size: 11.8px; color: var(--accent-deep); margin-bottom: 2px; }}
  .sec-feat-why p {{ margin: 0; font-size: 13.2px; color: var(--ink-soft); line-height: 1.55; }}
  .sec-feat-foot {{ padding-top: 8px; border-top: 1px dashed var(--line); }}

  /* Balance intact cards down the columns without equal-height grid rows. */
  .broadsheet-grid, .front-features {{ columns: 310px 3; column-gap: 18px; }}
  .broadsheet-grid.two-up,
  :is(.broadsheet-grid, .front-features):not(:has(> :nth-child(3))) {{ column-count: 2; }}
  :is(.broadsheet-grid, .front-features):not(:has(> :nth-child(2))) {{ column-count: 1; }}
  .news-col {{
    break-inside: avoid; margin-bottom: 18px;
    padding: 14px 16px 16px;
    background: var(--surface);
    border: 1px solid var(--line);
    border-radius: 11px;
    display: flex; flex-direction: column;
    cursor: pointer;
  }}
  .news-col:hover {{ background: var(--bg); border-color: var(--accent); }}
  .news-col:hover .col-headline {{ color: var(--accent); }}
  .col-kicker {{
    font-size: 11.5px; color: var(--muted); font-family: var(--mono);
    margin-bottom: 7px; letter-spacing: 0.02em;
  }}
  .col-headline {{
    margin: 0 0 10px; font-family: var(--serif);
    font-size: 18.5px; font-weight: 700; line-height: 1.38;
    color: var(--ink);
  }}
  .col-excerpt {{
    margin: 0 0 14px; font-size: 14px; line-height: 1.72;
    color: var(--ink-soft); text-align: justify;
  }}
  .col-foot {{
    display: flex; align-items: center; justify-content: space-between;
    font-size: 12px; color: var(--muted); padding-top: 8px;
    border-top: 1px dashed var(--line);
  }}

  /* Deep Research Broadsheet Spread */
  .dr-spread {{
    border-top: 3px double var(--rule-strong);
    padding-top: 20px;
  }}
  .accent-kicker {{
    font-size: 11.5px; font-weight: 700; letter-spacing: 0.08em;
    color: var(--accent); text-transform: uppercase;
  }}
  .sec-head h2 {{ margin: 6px 0 4px; font-family: var(--serif); font-size: 27px; color: var(--ink); }}
  .sec-sub {{ margin: 0 0 16px; color: var(--muted); font-size: 14.5px; }}
  .dr-thesis {{
    margin: 0 0 22px; padding: 14px 20px;
    background: var(--bubble); border-left: 4px solid var(--accent);
    border-radius: 0 10px 10px 0;
    font-family: var(--serif); font-size: 17px; line-height: 1.7; color: var(--ink);
  }}
  .dr-grid {{
    display: grid; grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 18px 28px; margin-bottom: 22px;
  }}
  .dr-finding {{
    display: grid; grid-template-columns: 32px 1fr; gap: 12px;
    padding-top: 12px; border-top: 1px solid var(--line);
  }}
  .dr-num {{ font-family: var(--mono); font-size: 18px; font-weight: 700; color: var(--accent); }}
  .dr-finding h4 {{ margin: 0 0 6px; font-family: var(--serif); font-size: 16.5px; color: var(--ink); }}
  .dr-finding p {{ margin: 0; font-size: 14.2px; color: var(--ink-soft); }}
  .cite-ref {{ font-family: var(--mono); font-size: 12px; color: var(--accent); }}
  .dr-table {{ width: 100%; border-collapse: collapse; margin: 16px 0 22px; font-size: 14px; }}
  .dr-table th, .dr-table td {{
    padding: 10px 12px; text-align: left; border-bottom: 1px solid var(--line); vertical-align: top;
  }}
  .dr-table th {{ border-top: 2px solid var(--rule-strong); font-family: var(--serif); font-size: 14.5px; color: var(--ink); }}
  .dr-box, .dr-cites {{ margin-top: 16px; padding-top: 12px; border-top: 1px solid var(--line); }}
  .dr-box h4, .dr-cites h4 {{ margin: 0 0 8px; font-family: var(--serif); font-size: 15.5px; color: var(--ink); }}
  .dr-box ul, .dr-cites ol {{ margin: 0; padding-left: 20px; font-size: 13.8px; color: var(--ink-soft); }}
  .dr-cites li {{ margin-bottom: 4px; }}

  /* In-Page Distraction-Free Reader Modal (Umeko Desktop native dialog geometry) */
  .reader-backdrop {{
    position: fixed; inset: 0; z-index: 900;
    background: rgba(18, 25, 40, 0.52);
    display: none; align-items: center; justify-content: center;
    padding: 24px 16px;
    backdrop-filter: blur(5px);
  }}
  .reader-backdrop.open {{ display: flex; }}
  .reader-sheet {{
    position: relative;
    width: min(780px, 100%); max-height: 90vh;
    background: var(--surface); color: var(--ink);
    border: 1px solid var(--line); border-radius: 14px;
    box-shadow: var(--modal-shadow);
    display: flex; flex-direction: column; overflow: hidden;
  }}
  .reader-top {{
    display: flex; align-items: center; justify-content: space-between;
    gap: 12px; padding: 11px 22px;
    background: var(--sidebar); border-bottom: 1px solid var(--line);
    font-size: 12.5px; color: var(--muted);
  }}
  .reader-nav {{ display: flex; align-items: center; gap: 7px; }}
  .reader-scroll {{
    position: relative; overflow-y: auto; padding: 32px 42px 36px; flex: 1;
  }}
  .reader-watermark {{
    position: absolute; top: 8px; right: 6px; width: 165px; height: auto;
    opacity: 0.055; pointer-events: none; user-select: none;
  }}
  .reader-kicker {{
    font-size: 11.5px; font-weight: 700; letter-spacing: 0.08em;
    color: var(--accent); text-transform: uppercase; margin-bottom: 8px;
  }}
  .reader-title {{
    margin: 0 0 12px; font-family: var(--serif);
    font-size: clamp(24px, 3vw, 30px); font-weight: 700; line-height: 1.32;
    color: var(--ink);
  }}
  .reader-byline {{
    font-size: 12.8px; color: var(--muted); font-family: var(--mono);
    padding-bottom: 15px; margin-bottom: 22px;
    border-bottom: 1px solid var(--line);
  }}
  .reader-body p {{
    margin: 0 0 16px; font-size: 15.8px; line-height: 1.9;
    color: var(--ink-soft); text-align: justify;
  }}
  .reader-body p:first-child {{ font-size: 16.6px; color: var(--ink); }}
  .reader-points {{
    margin: 22px 0; padding: 15px 18px;
    background: var(--sidebar); border: 1px solid var(--line); border-radius: 10px;
  }}
  .reader-points h4 {{ margin: 0 0 8px; font-family: var(--serif); font-size: 15.5px; color: var(--ink); }}
  .reader-points ul {{ margin: 0; padding-left: 20px; font-size: 14.4px; color: var(--ink-soft); }}
  .reader-points li {{ margin-bottom: 6px; }}
  .reader-why {{
    display: flex; align-items: flex-start; gap: 12px;
    margin: 20px 0; padding: 14px 16px;
    border: 1px solid var(--line); border-left: 3.5px solid var(--accent);
    border-radius: 10px; background: var(--bubble);
    font-size: 14.5px; line-height: 1.75; color: var(--ink);
  }}
  .reader-why strong {{ display: block; margin-bottom: 4px; color: var(--accent-deep); font-size: 12.5px; letter-spacing: 0.03em; }}
  .reader-source-foot {{
    margin-top: 22px; padding-top: 14px; border-top: 1px dashed var(--line);
    display: flex; align-items: center; justify-content: space-between;
    flex-wrap: wrap; gap: 10px; font-size: 13px; color: var(--muted);
  }}
  .reader-bottom {{
    display: flex; align-items: center; justify-content: space-between;
    padding: 10px 22px; background: var(--sidebar);
    border-top: 1px solid var(--line); font-size: 12px; color: var(--muted);
  }}

  /* Colophon Footer */
  .colophon {{
    margin-top: 42px; padding-top: 16px;
    border-top: 2px solid var(--rule-strong);
    font-size: 12.5px; color: var(--muted);
  }}
  .colophon-details summary {{ cursor: pointer; font-weight: 600; color: var(--ink-soft); margin-bottom: 8px; }}
  .src-list {{
    list-style: none; padding: 0; margin: 8px 0 12px;
    display: flex; flex-wrap: wrap; gap: 8px 18px; font-size: 12px;
  }}
  .src-dot {{
    display: inline-block; width: 7px; height: 7px; border-radius: 50%;
    margin-right: 6px; vertical-align: middle; background: var(--accent);
  }}
  .src-error {{ background: var(--danger); }}
  .src-degraded {{ background: var(--gold); }}
  .colophon-sign {{
    display: flex; align-items: center; gap: 8px; margin-top: 8px;
  }}
  .empty-state {{
    display: none; text-align: center; padding: 48px 16px;
    color: var(--muted); font-family: var(--serif); font-size: 17px;
  }}
  .toast {{
    position: fixed; bottom: 22px; left: 50%; transform: translateX(-50%) translateY(16px);
    background: var(--ink); color: var(--surface);
    padding: 8px 18px; font-size: 13px; border-radius: 8px;
    opacity: 0; pointer-events: none; transition: opacity .2s, transform .2s; z-index: 999;
  }}
  .toast.show {{ opacity: 1; transform: translateX(-50%) translateY(0); }}
  .hidden {{ display: none !important; }}
  .muted {{ color: var(--muted); }}

  @media (max-width: 980px) {{
    .page-frame {{ padding: 10px 10px 36px; }}
    .sheet {{ padding: 16px 18px 40px; border-radius: 12px; }}
    .masthead {{ grid-template-columns: auto 1fr; }}
    .yanami-speech {{ grid-column: 1 / -1; }}
  }}
  @media (max-width: 640px) {{
    .dr-grid {{ grid-template-columns: 1fr; }}
    .reader-scroll {{ padding: 24px 20px; }}
    .sheet-watermark {{ display: none; }}
  }}
  @media print {{
    /* Paginate the active edition or the open article, including off-screen text. */
    .sheet {{ overflow: visible; }}
    .lead-prose, .front-features, .broadsheet-grid {{ column-count: 1 !important; }}
    .dir-grid, .dir-card, .news-col {{ display: block; }}
    .dir-card {{ width: 100%; margin-bottom: 12px; }}
    .top-tools, .edition-nav, .back-front-btn, .next-read, .reader-top, .reader-bottom,
    body:has(.reader-backdrop.open) .page-frame {{ display: none; }}
    body:has(.reader-backdrop.open) {{ overflow: visible !important; }}
    .reader-backdrop.open, .reader-sheet, .reader-scroll {{
      display: block; position: static; overflow: visible; max-height: none;
      padding: 0; border: 0; box-shadow: none; background: none; backdrop-filter: none;
    }}
  }}
</style>
</head>
<body>
  <div class="page-frame">
    <div class="sheet">
      {watermark_bg}
      <div class="top-bar">
        <div class="top-meta">
          {RIBBON_SVG}
          <span>{esc(ed['issue_no'])}</span>
          <span>·</span>
          <span>{esc(ed['pretty_date'])}</span>
          <span>·</span>
          <span>{esc(t['stories_count'].format(n=len(ed['all_stories'])))}</span>
        </div>
        <div class="top-tools">
          <div class="theme-seg" role="group" aria-label="Theme">
            <button type="button" class="theme-pill active" data-set-theme="yanami">{esc(t['theme_yanami'])}</button>
            <button type="button" class="theme-pill" data-set-theme="light">{esc(t['theme_light'])}</button>
            <button type="button" class="theme-pill" data-set-theme="dark">{esc(t['theme_dark'])}</button>
          </div>
          <button type="button" class="tool-btn" id="copyMdBtn">{esc(t['copy_md'])}</button>
        </div>
      </div>

      <header class="masthead">
        {mascot_img}
        <div class="masthead-center">
          <div class="masthead-en">{esc(ed['english_title'])}</div>
          <h1 class="masthead-title">{render_masthead_brand(ed['title'])}</h1>
          <p class="masthead-sub">{esc(ed['subtitle'])}{goal_line}</p>
        </div>
        <div class="yanami-speech">
          <div class="yanami-speech-tag"><span class="yanami-speech-dot"></span>{esc(t['yanami_badge'])}</div>
          <p>{esc(ed['yanami_note'])}</p>
        </div>
      </header>

      <nav class="edition-nav" aria-label="Sections">
        <div class="nav-links">{"".join(nav_buttons)}</div>
        <input type="search" id="searchInput" class="search-input" placeholder="{esc(t['search_placeholder'])}" aria-label="{esc(t['search_placeholder'])}">
      </nav>

      <main>
        <div id="frontEditionPane" data-edition-pane="front">
          <section class="front-page" id="frontPage">
            {lead_html}
            <div class="front-features">
              {next_html}
              {index_html}
              {lead_chart_for_rail}
              {umeko_html}
              {pick_html}
            </div>
          </section>
          {directory_html}
        </div>

        {"".join(sections_html)}
        {umeko_pane_html}
        {dr_html}

        <section class="edition-section hidden" id="searchResultsPane">
          <div class="sec-head-bar">
            <div class="sec-head-left">
              <h2>{esc(t['search_results_hdr'])}</h2>
              <span class="sec-count" id="searchCountLabel"></span>
            </div>
            <button type="button" class="back-front-btn" id="clearSearchBtn">{esc(t['clear_search'])}</button>
          </div>
          <div class="broadsheet-grid" id="searchResultsGrid"></div>
        </section>

        <div class="empty-state" id="emptyState">{esc(t['empty_search'])}</div>
      </main>

      <footer class="colophon">
        {colophon_details}
        <div class="colophon-sign">
          {RIBBON_SVG}
          <span>{esc(t['colophon_note'])}</span>
        </div>
      </footer>
    </div>
  </div>

  <!-- In-page Distraction-Free Newspaper Article Reader -->
  <div class="reader-backdrop" id="readerBackdrop" role="dialog" aria-modal="true" aria-labelledby="readerTitle">
    <div class="reader-sheet">
      <div class="reader-top">
        <span id="readerCounter"></span>
        <div class="reader-nav">
          <button type="button" class="tool-btn" id="prevStoryBtn">{esc(t['prev_story'])}</button>
          <button type="button" class="tool-btn" id="nextStoryBtn">{esc(t['next_story'])}</button>
          <button type="button" class="tool-btn" id="closeReaderBtn">{esc(t['close_reader'])} ✕</button>
        </div>
      </div>
      <div class="reader-scroll" id="readerScroll">
        {reader_wm}
        <div class="reader-kicker" id="readerKicker"></div>
        <h2 class="reader-title" id="readerTitle"></h2>
        <div class="reader-byline" id="readerByline"></div>
        <figure class="reader-figure hidden" id="readerMediaBox">
          <img id="readerImg" alt="">
          <figcaption id="readerCaption" class="hidden"></figcaption>
        </figure>
        <div id="readerMetricsBox" class="hidden"></div>
        <div id="readerChartBox" class="hidden"></div>
        <div class="reader-body" id="readerBody"></div>
        <div class="reader-points hidden" id="readerPointsBox">
          <h4>{esc(t['key_points'])}</h4>
          <ul id="readerPointsList"></ul>
        </div>
        <div class="reader-why hidden" id="readerWhyBox">
          {think_img}
          <div>
            <strong>{esc(t['why_matters'])}</strong>
            <div id="readerWhyText"></div>
          </div>
        </div>
        <div class="reader-source-foot" id="readerSourceFoot"></div>
      </div>
      <div class="reader-bottom">
        <span>{esc(t['kbd_hint'])}</span>
        <span id="readerReadTime"></span>
      </div>
    </div>
  </div>

  <div class="toast" id="toast"></div>

  <script>
    (function () {{
      var STORIES = {stories_payload};
      var MARKDOWN_DIGEST = {md_payload};
      var STR = {ui_payload};
      var storyIndexById = Object.create(null);
      STORIES.forEach(function (s, idx) {{ storyIndexById[s.id] = idx; }});
      // The desktop reader requests text only after an explicit play action.
      window.umekoDailySummary = function () {{
        return STORIES.flatMap(function (story) {{ return [story.title, story.summary]; }});
      }};

      var root = document.documentElement;
      var themeBtns = Array.prototype.slice.call(document.querySelectorAll("[data-set-theme]"));
      var copyBtn = document.getElementById("copyMdBtn");
      var searchInput = document.getElementById("searchInput");
      var navBtns = Array.prototype.slice.call(document.querySelectorAll(".nav-link"));
      var emptyState = document.getElementById("emptyState");
      var toastEl = document.getElementById("toast");

      var backdrop = document.getElementById("readerBackdrop");
      var readerScroll = document.getElementById("readerScroll");
      var readerCounter = document.getElementById("readerCounter");
      var readerKicker = document.getElementById("readerKicker");
      var readerTitle = document.getElementById("readerTitle");
      var readerByline = document.getElementById("readerByline");
      var readerMediaBox = document.getElementById("readerMediaBox");
      var readerImg = document.getElementById("readerImg");
      var readerCaption = document.getElementById("readerCaption");
      var readerMetricsBox = document.getElementById("readerMetricsBox");
      var readerChartBox = document.getElementById("readerChartBox");
      var readerBody = document.getElementById("readerBody");
      var readerPointsBox = document.getElementById("readerPointsBox");
      var readerPointsList = document.getElementById("readerPointsList");
      var readerWhyBox = document.getElementById("readerWhyBox");
      var readerWhyText = document.getElementById("readerWhyText");
      var readerSourceFoot = document.getElementById("readerSourceFoot");
      var readerReadTime = document.getElementById("readerReadTime");
      var prevBtn = document.getElementById("prevStoryBtn");
      var nextBtn = document.getElementById("nextStoryBtn");
      var closeBtn = document.getElementById("closeReaderBtn");

      var activeTab = "front";
      var editionPanes = Array.prototype.slice.call(document.querySelectorAll("[data-edition-pane]"));
      var searchPane = document.getElementById("searchResultsPane");
      var searchGrid = document.getElementById("searchResultsGrid");
      var searchCountLabel = document.getElementById("searchCountLabel");
      var clearSearchBtn = document.getElementById("clearSearchBtn");
      var currentIdx = -1;
      var toastTimer = null;

      // A tall, indivisible card can leave a whole CSS column unused.
      // Allow up to one third of a spread for uneven column endings.
      function balanceCards(grid) {{
        grid.style.columnCount = "";
        var cards = Array.from(grid.children).filter(function (card) {{ return card.offsetWidth; }});
        if (!cards.length) return;
        var gap = parseFloat(getComputedStyle(grid).columnGap);
        var columns = Math.round((grid.clientWidth + gap) / (cards[0].offsetWidth + gap));
        while (columns > 1) {{
          var used = cards.reduce(function (sum, card) {{ return sum + card.offsetHeight; }}, 0);
          used += (cards.length - columns) * gap;
          var last = cards[cards.length - 1].getBoundingClientRect();
          if (last.right >= grid.getBoundingClientRect().right - 1 &&
              used >= grid.offsetHeight * columns * 2 / 3) break;
          grid.style.columnCount = String(--columns);
        }}
      }}

      var features = document.querySelector(".front-features");
      var follow = features.querySelector(".next-story");
      var lead = document.querySelector(".lead-column");
      function fitFront() {{
        if (!features.offsetWidth) return;
        if (lead) {{
          // Short prose may not produce enough lines for a balanced spread.
          var prose = lead.querySelector(".lead-prose");
          prose.style.columnCount = "";
          if (prose.lastElementChild &&
              prose.lastElementChild.getBoundingClientRect().right < prose.getBoundingClientRect().right - 1) {{
            prose.style.columnCount = "1";
          }}
        }}
        if (follow) follow.classList.remove("hidden", "teaser");
        balanceCards(features);
        if (!follow || !lead) return;
        // Fit short articles in full. Long headlines may wrap beyond one screen.
        var top = features.getBoundingClientRect().top;
        if (window.scrollY + top + follow.offsetHeight <= window.innerHeight) return;
        follow.classList.add("teaser");
        balanceCards(features);
        var footer = lead.querySelector(".story-meta-row");
        var title = follow.querySelector(".pick-title");
        var line = parseFloat(getComputedStyle(title).lineHeight);
        var minimum = follow.offsetHeight - title.offsetHeight + line;
        if (top - footer.getBoundingClientRect().top + minimum > window.innerHeight) {{
          follow.classList.add("hidden");
          balanceCards(features);
        }}
      }}

      var cardObserver = new ResizeObserver(function (entries) {{
        entries.forEach(function (entry) {{
          if (entry.target === lead) fitFront();
          else if (entry.target.offsetWidth) balanceCards(entry.target);
        }});
      }});
      if (lead) cardObserver.observe(lead);
      document.querySelectorAll(".broadsheet-grid").forEach(function (grid) {{
        cardObserver.observe(grid);
      }});
      window.addEventListener("resize", fitFront);
      features.addEventListener("error", function () {{ requestAnimationFrame(fitFront); }}, true);
      fitFront();

      function showToast(msg) {{
        toastEl.textContent = msg;
        toastEl.classList.add("show");
        clearTimeout(toastTimer);
        toastTimer = setTimeout(function () {{ toastEl.classList.remove("show"); }}, 2200);
      }}

      function applyTheme(next) {{
        if (next !== "yanami" && next !== "light" && next !== "dark") next = "yanami";
        root.classList.add("theme-switching");
        root.setAttribute("data-theme", next);
        themeBtns.forEach(function (b) {{
          b.classList.toggle("active", b.getAttribute("data-set-theme") === next);
        }});
        try {{ localStorage.setItem("umeko_daily_theme", next); }} catch (e) {{}}
        void root.offsetWidth;
        requestAnimationFrame(function () {{ root.classList.remove("theme-switching"); }});
      }}
      try {{
        var saved = localStorage.getItem("umeko_daily_theme");
        if (saved === "yanami" || saved === "light" || saved === "dark") applyTheme(saved);
      }} catch (e) {{}}
      themeBtns.forEach(function (btn) {{
        btn.addEventListener("click", function () {{
          applyTheme(btn.getAttribute("data-set-theme"));
        }});
      }});
      window.__setTheme = applyTheme;

      function openStoryByIndex(idx) {{
        if (idx < 0 || idx >= STORIES.length) return;
        currentIdx = idx;
        var s = STORIES[idx];
        readerCounter.textContent = STR.story_counter.replace("{{i}}", idx + 1).replace("{{n}}", STORIES.length);
        readerKicker.textContent = (s.source_name || s.category || "").toUpperCase();
        readerTitle.textContent = s.title || "";
        var meta = [];
        if (s.source_name) meta.push(s.source_name);
        if (s.published_at) meta.push(s.published_at);
        readerByline.textContent = meta.join(" · ");
        readerReadTime.textContent = STR.reading_time.replace("{{m}}", s.read_mins || 1);

        if (s.image) {{
          readerImg.onerror = function () {{ readerMediaBox.classList.add("hidden"); }};
          readerImg.src = s.image;
          readerImg.alt = s.title || "";
          if (s.image_caption) {{
            readerCaption.textContent = s.image_caption;
            readerCaption.classList.remove("hidden");
          }} else {{
            readerCaption.classList.add("hidden");
          }}
          readerMediaBox.classList.remove("hidden");
        }} else {{
          readerImg.removeAttribute("src");
          readerMediaBox.classList.add("hidden");
        }}

        readerMetricsBox.innerHTML = "";
        if (s.metrics && s.metrics.length) {{
          var strip = document.createElement("div");
          strip.className = "metrics-strip";
          s.metrics.forEach(function (m) {{
            var cell = document.createElement("div");
            cell.className = "m-cell";
            var v = document.createElement("span"); v.className = "m-val"; v.textContent = m.value || "";
            var l = document.createElement("span"); l.className = "m-lbl"; l.textContent = m.label || "";
            cell.appendChild(v); cell.appendChild(l);
            if (m.sub) {{
              var sub = document.createElement("span"); sub.className = "m-sub"; sub.textContent = m.sub;
              cell.appendChild(sub);
            }}
            strip.appendChild(cell);
          }});
          readerMetricsBox.appendChild(strip);
          readerMetricsBox.classList.remove("hidden");
        }} else {{
          readerMetricsBox.classList.add("hidden");
        }}

        readerChartBox.innerHTML = "";
        if (s.chart && s.chart.bars && s.chart.bars.length) {{
          var wrap = document.createElement("div");
          wrap.className = "editorial-chart";
          if (s.chart.title) {{
            var ct = document.createElement("div");
            ct.className = "chart-title";
            ct.textContent = s.chart.title;
            if (s.chart.unit) {{
              var u = document.createElement("span"); u.className = "chart-unit"; u.textContent = s.chart.unit;
              ct.appendChild(u);
            }}
            wrap.appendChild(ct);
          }}
          var rowsWrap = document.createElement("div");
          rowsWrap.className = "chart-rows";
          var maxV = 1;
          s.chart.bars.forEach(function (b) {{ if (b.value > maxV) maxV = b.value; }});
          s.chart.bars.forEach(function (b) {{
            var row = document.createElement("div"); row.className = "chart-row";
            var hd = document.createElement("div"); hd.className = "chart-row-head";
            var lb = document.createElement("span"); lb.className = "chart-lbl"; lb.textContent = b.label || "";
            var vl = document.createElement("span"); vl.className = "chart-val"; vl.textContent = b.display || String(b.value || "");
            hd.appendChild(lb); hd.appendChild(vl);
            var tr = document.createElement("div"); tr.className = "chart-track";
            var fl = document.createElement("div"); fl.className = b.highlight ? "chart-bar-fill hi" : "chart-bar-fill";
            fl.style.width = Math.max(6, Math.min(100, (b.value / maxV) * 100)).toFixed(1) + "%";
            tr.appendChild(fl);
            row.appendChild(hd); row.appendChild(tr);
            rowsWrap.appendChild(row);
          }});
          wrap.appendChild(rowsWrap);
          readerChartBox.appendChild(wrap);
          readerChartBox.classList.remove("hidden");
        }} else {{
          readerChartBox.classList.add("hidden");
        }}

        readerBody.innerHTML = "";
        (s.body && s.body.length ? s.body : [s.summary || ""]).forEach(function (p) {{
          if (!p) return;
          var el = document.createElement("p");
          el.textContent = p;
          readerBody.appendChild(el);
        }});

        if (s.key_points && s.key_points.length) {{
          readerPointsList.innerHTML = "";
          s.key_points.forEach(function (pt) {{
            var li = document.createElement("li");
            li.textContent = pt;
            readerPointsList.appendChild(li);
          }});
          readerPointsBox.classList.remove("hidden");
        }} else {{
          readerPointsBox.classList.add("hidden");
        }}

        if (s.why_it_matters) {{
          readerWhyText.textContent = s.why_it_matters;
          readerWhyBox.classList.remove("hidden");
        }} else {{
          readerWhyBox.classList.add("hidden");
        }}

        readerSourceFoot.innerHTML = "";
        if (s.url) {{
          var span = document.createElement("span");
          span.textContent = s.source_name || s.url;
          var a = document.createElement("a");
          a.href = s.url; a.target = "_blank"; a.rel = "noopener noreferrer";
          a.textContent = STR.original_source;
          readerSourceFoot.appendChild(span);
          readerSourceFoot.appendChild(a);
        }}

        prevBtn.disabled = idx <= 0;
        nextBtn.disabled = idx >= STORIES.length - 1;
        backdrop.classList.add("open");
        document.body.style.overflow = "hidden";
        readerScroll.scrollTop = 0;
      }}

      function closeReader() {{
        backdrop.classList.remove("open");
        document.body.style.overflow = "";
        currentIdx = -1;
      }}

      document.addEventListener("click", function (ev) {{
        var trigger = ev.target.closest("[data-open-story], [data-story-id]");
        if (!trigger) return;
        if (ev.target.closest("a")) return;
        var sid = trigger.getAttribute("data-open-story") || trigger.getAttribute("data-story-id");
        if (sid && Object.prototype.hasOwnProperty.call(storyIndexById, sid)) {{
          openStoryByIndex(storyIndexById[sid]);
        }}
      }});
      document.addEventListener("keydown", function (ev) {{
        if (backdrop.classList.contains("open")) {{
          if (ev.key === "Escape") {{ closeReader(); }}
          else if (ev.key === "ArrowLeft" && currentIdx > 0) {{ openStoryByIndex(currentIdx - 1); }}
          else if (ev.key === "ArrowRight" && currentIdx < STORIES.length - 1) {{ openStoryByIndex(currentIdx + 1); }}
        }} else if (ev.key === "Enter") {{
          var focused = document.activeElement;
          if (focused && focused.hasAttribute("data-story-id")) {{
            var sid = focused.getAttribute("data-story-id");
            if (Object.prototype.hasOwnProperty.call(storyIndexById, sid)) openStoryByIndex(storyIndexById[sid]);
          }}
        }}
      }});

      prevBtn.addEventListener("click", function () {{ if (currentIdx > 0) openStoryByIndex(currentIdx - 1); }});
      nextBtn.addEventListener("click", function () {{ if (currentIdx < STORIES.length - 1) openStoryByIndex(currentIdx + 1); }});
      closeBtn.addEventListener("click", closeReader);
      backdrop.addEventListener("click", function (ev) {{ if (ev.target === backdrop) closeReader(); }});
      window.__openStory = openStoryByIndex;

      function selectTab(tabId, scrollToNav) {{
        var exists = editionPanes.some(function (p) {{ return p.getAttribute("data-edition-pane") === tabId; }});
        if (!exists) tabId = "front";
        activeTab = tabId;
        if (searchInput.value) searchInput.value = "";
        searchPane.classList.add("hidden");
        emptyState.style.display = "none";
        navBtns.forEach(function (b) {{
          b.classList.toggle("active", b.getAttribute("data-tab") === tabId);
        }});
        editionPanes.forEach(function (pane) {{
          pane.classList.toggle("hidden", pane.getAttribute("data-edition-pane") !== tabId);
        }});
        if (scrollToNav) {{
          var navEl = document.querySelector(".edition-nav");
          if (navEl && navEl.scrollIntoView) navEl.scrollIntoView({{ behavior: "smooth", block: "nearest" }});
        }}
      }}

      function applySearch() {{
        var q = (searchInput.value || "").trim().toLowerCase();
        if (!q) {{
          selectTab(activeTab, false);
          return;
        }}
        editionPanes.forEach(function (p) {{ p.classList.add("hidden"); }});
        searchGrid.innerHTML = "";
        searchGrid.style.columnCount = "";
        var matches = STORIES.filter(function (s) {{
          var blob = [s.title, s.summary, s.source_name, s.why_it_matters, (s.body || []).join(" ")].join(" ").toLowerCase();
          return blob.indexOf(q) !== -1;
        }});
        if (!matches.length) {{
          searchPane.classList.add("hidden");
          emptyState.style.display = "block";
          return;
        }}
        emptyState.style.display = "none";
        searchCountLabel.textContent = STR.search_count.replace("{{n}}", matches.length);
        matches.forEach(function (s) {{
          var card = document.createElement("article");
          card.className = "news-col story-clickable";
          card.setAttribute("data-story-id", s.id);
          card.setAttribute("tabindex", "0");
          card.setAttribute("role", "button");
          if (s.image) {{
            var th = document.createElement("div"); th.className = "col-thumb story-media";
            var im = document.createElement("img"); im.src = s.image; im.alt = s.title || "";
            im.onerror = function () {{ th.classList.add("hidden"); }};
            th.appendChild(im); card.appendChild(th);
          }}
          var k = document.createElement("div"); k.className = "col-kicker";
          k.textContent = [s.source_name, s.published_at].filter(Boolean).join(" · ");
          var h = document.createElement("h3"); h.className = "col-headline"; h.textContent = s.title || "";
          var p = document.createElement("p"); p.className = "col-excerpt";
          p.textContent = s.summary || "";
          var ft = document.createElement("div"); ft.className = "col-foot";
          var rc = document.createElement("span"); rc.className = "read-cue"; rc.textContent = STR.read_more;
          var rm = document.createElement("span"); rm.className = "read-min";
          rm.textContent = STR.reading_time.replace("{{m}}", s.read_mins || 1);
          ft.appendChild(rc); ft.appendChild(rm);
          card.appendChild(k); card.appendChild(h); card.appendChild(p); card.appendChild(ft);
          searchGrid.appendChild(card);
        }});
        searchPane.classList.remove("hidden");
      }}

      navBtns.forEach(function (btn) {{
        btn.addEventListener("click", function () {{
          selectTab(btn.getAttribute("data-tab") || "front", false);
        }});
      }});
      document.addEventListener("click", function (ev) {{
        var jump = ev.target.closest("[data-jump-tab]");
        if (!jump) return;
        selectTab(jump.getAttribute("data-jump-tab") || "front", true);
      }});
      searchInput.addEventListener("input", applySearch);
      if (clearSearchBtn) {{
        clearSearchBtn.addEventListener("click", function () {{
          searchInput.value = "";
          selectTab(activeTab, false);
        }});
      }}
      window.__selectTab = function (id) {{ selectTab(id, false); }};

      copyBtn.addEventListener("click", function () {{
        if (navigator.clipboard && navigator.clipboard.writeText) {{
          navigator.clipboard.writeText(MARKDOWN_DIGEST).then(
            function () {{ showToast(STR.copied_md); }},
            function () {{ showToast(STR.copy_fail); }}
          );
        }} else {{
          var ta = document.createElement("textarea");
          ta.value = MARKDOWN_DIGEST; ta.style.position = "fixed"; ta.style.opacity = "0";
          document.body.appendChild(ta); ta.select();
          var ok = false; try {{ ok = document.execCommand("copy"); }} catch (e) {{}}
          document.body.removeChild(ta);
          showToast(ok ? STR.copied_md : STR.copy_fail);
        }}
      }});
    }})();
  </script>
</body>
</html>
"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Render single-file Umeko DAILY newspaper HTML.")
    parser.add_argument("--input", required=True, help="Path to edition.json or raw_feed.json")
    parser.add_argument("--output", required=True, help="Output HTML file path")
    parser.add_argument("--lang", choices=("auto", "zh", "en"), default="auto", help="Override UI language")
    args = parser.parse_args(argv)

    in_path = Path(args.input).expanduser().resolve()
    out_path = Path(args.output).expanduser().resolve()
    data = json.loads(in_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Input JSON must be an object")

    html_doc = render_html(data, lang_override=args.lang, base_dir=in_path.parent)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html_doc, encoding="utf-8")
    print(json.dumps({"status": "ok", "input": str(in_path), "output": str(out_path), "bytes": len(html_doc.encode("utf-8"))}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
