"""Local daily editions. Feed requests never receive reminder or conversation data."""
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from hashlib import sha256
from http.client import HTTPException
from itertools import zip_longest
import json
from pathlib import Path
from queue import Empty, Queue
import re
from threading import BoundedSemaphore, Event, Thread
from time import monotonic
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from xml.etree import ElementTree as ET

DEFAULTS = dict(automatic=False, weekdays=False, time='09:00', notify=True,
                todos=True, subscriptions=[], ai=False, commentary=False, recap=False,
                focus='', tone='', sign='', defaultGuide=True)
PRESETS = {
    'Umeko': 'https://github.com/umeiko/umeko-desktop/releases.atom',
    'GitHub Blog': 'https://github.blog/feed/',
    'IT之家': 'https://www.ithome.com/rss/',
    'Hacker News': 'https://news.ycombinator.com/rss',
    'Google AI': 'https://blog.google/innovation-and-ai/technology/ai/rss/',
    'Hugging Face': 'https://huggingface.co/blog/feed.xml',
    'Huawei': 'https://www.huawei.com/cn/rss-feeds/huawei-updates/rss',
}
_HUAWEI_EN = 'https://www.huawei.com/en/rss-feeds/huawei-updates/rss'
# Restrict the starter guide to known original public publishers. Explicit
# subscriptions continue to use the user's chosen URLs and keyword queries.
DEFAULT_EDITORIAL = {
    'Umeko': (0, 'umeko'),
    'Google AI': (1, 'industry-ai'),
    'Hugging Face': (1, 'industry-ai'),
    'Huawei': (2, 'huawei'),
}
_EDITORIAL_HOSTS = {
    'Umeko': 'github.com', 'Google AI': 'blog.google',
    'Hugging Face': 'huggingface.co', 'Huawei': 'www.huawei.com',
}
CAP = 2 * 1024 * 1024
DAYS = 30


def web_url(url, *, feed=False):
    try:
        parts = urlsplit(url)
        return (0 < len(url) <= 2048 and not re.search(r'[\s\\\x00-\x1f]', url)
                and parts.scheme in (('https',) if feed else ('https', 'http'))
                and bool(parts.hostname) and parts.username is None and parts.port != 0)
    except ValueError:
        return False


def settings(data):
    if not isinstance(data, dict) or data.keys() - DEFAULTS.keys():
        raise ValueError('无效的早报设置 / Invalid preferences')
    cfg = {**DEFAULTS, **data}
    if 'defaultGuide' not in data:
        # Old saved settings always include subscriptions. An explicitly saved
        # empty list meant no news sources and must not silently start traffic.
        cfg['defaultGuide'] = 'subscriptions' not in data
    if any(type(cfg[key]) is not bool for key in ('automatic', 'weekdays', 'notify', 'todos', 'ai', 'commentary', 'recap', 'defaultGuide')):
        raise ValueError('无效的早报开关 / Invalid switch')
    if any(not isinstance(cfg[k], str) or len(cfg[k]) > 240 for k in ('focus', 'tone')):
        raise ValueError('偏好限 240 字 / Preferences must be 240 characters or less')
    if not isinstance(cfg['time'], str) or not re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]', cfg['time']):
        raise ValueError('请输入 24 小时制时间 HH:MM / Use HH:MM')
    from .morning_ritual import SIGNLIST
    if cfg['sign'] not in ['', *SIGNLIST]:
        raise ValueError('请选择列表中的星座 / Select a listed sign')
    lines = cfg['subscriptions']
    if not isinstance(lines, list) or not all(isinstance(line, str) for line in lines):
        raise ValueError('订阅格式错误 / Invalid subscriptions')
    lines = list(dict.fromkeys(line.strip() for line in lines if line.strip()))
    if len(lines) > 8:
        raise ValueError('最多添加 8 项订阅 / Up to 8 subscriptions')
    for line in lines:
        if '://' in line:
            if not web_url(line, feed=True) or not line.isascii():
                raise ValueError('请输入有效的 HTTPS 订阅地址 / Use a valid HTTPS feed URL')
        elif len(line) > 80 or '\n' in line:
            raise ValueError('关键词限 80 字 / Use up to 80 characters per topic')
    return {**cfg, 'subscriptions': lines, 'defaultGuide': cfg['defaultGuide'] and not lines}


def edition_sources(cfg):
    return list(DEFAULT_EDITORIAL) if cfg['defaultGuide'] else cfg['subscriptions']


def news_fingerprint(cfg, english):
    """Identify news inputs independently of scheduling and local agenda/recap."""
    sources = edition_sources(cfg)
    identity = dict(version=1, english=bool(english), guide=cfg['defaultGuide'],
                    sources=[(line, feed_url(line, english)) for line in sources], ai=cfg['ai'])
    if cfg['ai']:
        identity.update(focus=cfg['focus'], commentary=cfg['commentary'])
        if cfg['commentary']:
            identity['tone'] = cfg['tone']
    payload = json.dumps(identity, ensure_ascii=False, sort_keys=True).encode('utf-8')
    return sha256(payload).hexdigest()


def editorial_order(rows, limit=12, *, local=False):
    if not any(row.get('editorialPriority') in (0, 1, 2) for row in rows):
        return rows[:limit]
    ranked = sorted(rows, key=lambda item: item.get('editorialPriority', 3))
    if not local or len(ranked) <= limit:
        return ranked[:limit]
    quotas = {0: 2, 1: 7, 2: 3}
    selected, overflow = [], []
    for row in ranked:
        priority = row.get('editorialPriority', 3)
        if quotas.get(priority, 0):
            quotas[priority] -= 1
            selected.append(row)
        else:
            overflow.append(row)
    kept = selected[:limit] + overflow[:max(0, limit - len(selected))]
    return sorted(kept, key=lambda item: item.get('editorialPriority', 3))



def is_due(cfg, now, last_date):
    return (cfg['automatic'] and (not cfg['weekdays'] or now.weekday() < 5)
            and now.strftime('%H:%M') >= cfg['time'] and last_date != now.date().isoformat())


def feed_url(line, english):
    if line == 'Huawei' and english:
        return _HUAWEI_EN
    if line in PRESETS:
        return PRESETS[line]
    if web_url(line, feed=True):
        return line
    params = dict(q=line + ' when:1d', hl='en-US' if english else 'zh-CN',
                  gl='US' if english else 'CN', ceid='US:en' if english else 'CN:zh-Hans')
    return 'https://news.google.com/rss/search?' + urlencode(params)


class SecureRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not web_url(newurl, feed=True):
            raise ValueError('Invalid feed redirect')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url):
    request = Request(url, headers={'User-Agent': 'Umeko-Morning/1.0', 'Accept-Encoding': 'identity'})
    with build_opener(SecureRedirect).open(request, timeout=6) as response:
        return response.read(CAP + 1)


def plain(text, limit):
    value = ' '.join(unescape(re.sub(r'<[^>]{0,2048}>', ' ', text[:4096])).split())
    return value if len(value) <= limit else value[:limit - 1].rstrip() + '…'


def published(text, *, naive_zone=None):
    try:
        stamp = datetime.fromisoformat(text.replace('Z', '+00:00'))
    except ValueError:
        stamp = parsedate_to_datetime(text)
    if stamp.tzinfo is None:
        if naive_zone is None:
            raise ValueError('Missing time zone')
        stamp = stamp.replace(tzinfo=naive_zone)
    return stamp.astimezone(timezone.utc)


def parse_feed(data, url, now, hours=24):
    if len(data) > CAP or b'<!DOCTYPE' in data.upper() or b'\x00' in data:
        raise ValueError('Unsupported feed')
    root = ET.fromstring(data)
    for node in root.iter():
        node.tag = node.tag.rsplit('}', 1)[-1]
    if root.tag.lower() not in ('feed', 'rss', 'rdf'):
        raise ValueError('Expected RSS or Atom')
    items = []
    # The official Huawei press feeds publish ISO local timestamps without an
    # offset. Interpret those two endpoints in China Standard Time only.
    naive_zone = timezone(timedelta(hours=8)) if url in (PRESETS['Huawei'], _HUAWEI_EN) else None
    for node in root.iter('entry' if root.tag == 'feed' else 'item'):
        title = plain(node.findtext('title') or '', 160)
        href = next((link.get('href') or link.text for link in node.findall('link')
                     if link.get('rel', 'alternate') == 'alternate'), '')
        if not href and url == PRESETS['Hugging Face']:
            # The publisher uses a permalink GUID for entries without <link>.
            guid = node.find('guid')
            if guid is not None and guid.get('isPermaLink', 'true').lower() == 'true':
                href = guid.text
        try:
            link = urljoin(url, (href or '').strip()) if href else ''
            date = published(next((node.findtext(key) for key in ('published', 'pubDate', 'date', 'updated')
                                   if node.findtext(key)), '').strip(), naive_zone=naive_zone)
        except (ValueError, TypeError, OverflowError, IndexError):
            continue
        if not title or not web_url(link) or not now - timedelta(hours=hours) <= date <= now:
            continue
        summary = plain(node.findtext('summary') or node.findtext('description') or '', 160)
        if summary == title or summary == 'Comments':
            summary = ''
        elif summary.startswith(title):
            summary = summary[len(title):].strip()
        items.append(dict(title=title, summary=summary, url=link, published=date.isoformat(),
                          source=plain(node.findtext('source') or '', 60) or urlsplit(link).hostname))
    return sorted(items, key=lambda row: row['published'], reverse=True)[:24]


# A timed-out DNS or proxy operation can outlive the collection deadline.
# Reserve two full batches across manual generation and scheduled preparation.
_FEED_WORKERS = BoundedSemaphore(16)


def collect(lines, now, english, fetch=download, timeout=14):
    """Fan out up to eight explicitly selected feeds. Don't let one host stall an edition."""
    results = Queue()

    def read(line):
        rows = None
        try:
            url = feed_url(line, english)
            rows = parse_feed(fetch(url), url, now)
        except (OSError, HTTPException, ET.ParseError, ValueError, LookupError):
            pass
        finally:
            _FEED_WORKERS.release()
            results.put((line, rows))

    deadline = monotonic() + timeout
    for line in lines:
        if not _FEED_WORKERS.acquire(blocking=False):
            results.put((line, None))
            continue
        try:
            Thread(target=read, args=(line,), daemon=True, name='morning-feed').start()
        except RuntimeError:
            _FEED_WORKERS.release()
            results.put((line, None))
    groups = {}
    for _ in lines:
        try:
            line, rows = results.get(timeout=max(0, deadline - monotonic()))
        except Empty:
            break
        groups[line] = rows
    return groups


def select_news(lines, groups, previous, yesterday, limit=12):
    # Interleave sources. Keep a good same-day result if its source is temporarily down.
    failed = [line for line in lines if groups.get(line) is None]
    buckets = [groups[line] if line not in failed else
               [r for r in previous if r.get('subscription') == line] for line in lines]
    seen = set()
    news = []
    def fresh(row):
        keys = (row['url'].split('#')[0], row['title'].casefold())
        if seen.intersection(keys):
            return False
        seen.update(keys)
        return True
    for old in yesterday:
        fresh(old)
    for batch in zip_longest(*buckets):
        for line, row in zip(lines, batch):
            if row and fresh(row):
                clean = {k: v for k, v in row.items() if k not in ('reason', 'comment', 'byline')}
                news.append({**clean, 'subscription': line})
                if len(news) == limit:
                    return news, failed
    return news, failed


def agenda(items, now):
    rows = []
    for item in items:
        if item.get('completed'):
            continue
        due = published(item['dueAt']).astimezone() if item.get('dueAt') else None
        if due and due.date() > now.date():
            continue
        rows.append(dict(title=item['title'], due=due.strftime('%H:%M') if due else '',
                         overdue=bool(due and due < now), id=item['id']))
    return rows


def read_json(path, fallback):
    if not path.exists():
        return fallback
    return json.loads(path.read_text(encoding='utf-8'))


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
    temp.replace(path)


def editions(directory):
    return sorted((p.stem for p in directory.glob('????-??-??.json')
                   if re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', p.stem)), reverse=True)


def read_edition(directory, day):
    """Ignore unreadable/partial editions rather than counting a filename as published."""
    key = str(day)
    try:
        issue = read_json(directory / f'{key}.json', {})
    except (OSError, ValueError):
        return {}
    if (isinstance(issue, dict) and issue.get('date') == key
            and isinstance(issue.get('news'), list)
            and all(isinstance(row, dict) for row in issue['news'])):
        return issue
    return {}


def _build_news(directory: Path, cfg, now, day, english, fetch, *, reuse_same_day):
    # Only a manual generation can mix still-useful rows from a published issue.
    # Draft refreshes never mix timestamps: the scheduler can keep the old whole draft.
    previous = read_edition(directory, day) if reuse_same_day else {}
    yesterday = read_edition(directory, day - timedelta(days=1))
    lines = edition_sources(cfg)
    groups = collect(lines, now.astimezone(timezone.utc), english, fetch)
    guided = cfg['defaultGuide'] and not (cfg['ai'] and cfg['focus'].strip())
    if cfg['defaultGuide']:
        for line, rows in groups.items():
            if rows is not None:
                groups[line] = [dict(row, source=line) for row in rows
                                if urlsplit(row['url']).hostname == _EDITORIAL_HOSTS[line]
                                and (line != 'Umeko' or urlsplit(row['url']).path.startswith(
                                    '/umeiko/umeko-desktop/releases/'))]
    news, failed = select_news(lines, groups, previous.get('news', []), yesterday.get('news', []),
                               limit=24 * len(lines) if guided else 36 if cfg['ai'] else 12)
    for row in news:
        row.pop('editorialPriority', None)
        row.pop('editorialTopic', None)
        if guided:
            row['editorialPriority'], row['editorialTopic'] = DEFAULT_EDITORIAL[row['subscription']]
    if guided:
        if cfg['ai']:
            # Reserve candidates for every available editorial topic even if the
            # source with highest precedence publishes many items that day.
            caps = {0: 6, 1: 24, 2: 6}
            bounded = []
            for row in news:
                priority = row.get('editorialPriority', 3)
                if caps[priority]:
                    caps[priority] -= 1
                    bounded.append(row)
            news = editorial_order(bounded, 36)
        else:
            news = editorial_order(news, 12, local=True)
    edition = dict(date=day.isoformat(), time=now.strftime('%H:%M'),
                   news=news, failed=failed, sourceCount=len(lines))
    if not any(row['subscription'] in failed for row in news):
        edition['newsAsOf'] = now.isoformat(timespec='seconds')
    return edition


def _curate_news(edition, cfg, english, context):
    if edition['sourceCount'] and len(edition['failed']) == edition['sourceCount']:
        return  # The service retries without publishing or calling the model.
    if context and cfg['ai'] and not context['cancel'].is_set():
        from .morning_editor import curate
        curate(edition, cfg, english, context)


def prepare_news(directory: Path, cfg, now, issue_day, english, fetch=download, *, context=None):
    """Build an unpublished public-news snapshot, without touching private local data."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError('Morning preparation needs a local timezone')
    if issue_day not in (now.date(), now.date() + timedelta(days=1)):
        raise ValueError('Only today or tomorrow can be prepared')
    edition = _build_news(directory, cfg, now, issue_day, english, fetch, reuse_same_day=False)
    _curate_news(edition, cfg, english, context)
    return edition


def _with_local_sections(edition, cfg, now, items, sessions, cancel):
    result = dict(edition, todos=agenda(items, now) if cfg['todos'] else [], hasTodos=cfg['todos'])
    if cfg['recap'] and not cancel.is_set():
        from .morning_recap import review
        result['recapDate'] = (now.date() - timedelta(days=1)).isoformat()
        result['recap'] = review(sessions, now, cancel)
    return result


def publish_draft(draft, cfg, now, items, *, sessions=(), cancel=None, cached=False):
    """Promote same-date news with actual local work, without fetching or invoking AI."""
    if draft.get('date') != now.date().isoformat():
        raise ValueError('Morning draft date does not match today')
    count = draft['sourceCount']
    if count and len(draft['failed']) == count:
        raise ValueError('A failed draft cannot replace the last edition')
    cutoff = datetime.fromisoformat(draft['newsAsOf'])
    if cutoff.tzinfo is None or now.tzinfo is None or cutoff > now:
        raise ValueError('Invalid Morning draft cutoff')
    edition = dict(draft, time=now.strftime('%H:%M'), newsFromCache=bool(cached))
    return _with_local_sections(edition, cfg, now, items, sessions, cancel or Event())


def generate(directory: Path, cfg, now, items, english, fetch=download, *, context=None):
    """Compatibility path for user-initiated same-day generation."""
    edition = _build_news(directory, cfg, now, now.date(), english, fetch, reuse_same_day=True)
    # Foreground generation assembles local work before the optional model call.
    if context is None or (edition['sourceCount'] and len(edition['failed']) == edition['sourceCount']):
        return dict(edition, todos=agenda(items, now) if cfg['todos'] else [], hasTodos=cfg['todos'])
    edition = _with_local_sections(edition, cfg, now, items, context.get('sessions', ()),
                                   context['cancel'])
    _curate_news(edition, cfg, english, context)
    return edition
