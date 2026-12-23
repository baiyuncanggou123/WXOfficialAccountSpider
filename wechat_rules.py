"""WeChat article filters, identity normalization and text-preserving exports."""
import csv
import hashlib
import html
import json
import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


def count(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    text = str(value).strip().lower().replace(',', '')
    match = re.fullmatch(r'(\d+(?:\.\d+)?)\s*([万亿wk]?)\+?', text)
    if not match:
        return None
    return int(float(match[1]) * {'': 1, '万': 10000, '亿': 100000000,
                                  'w': 10000, 'k': 1000}[match[2]])


def terms(value):
    return [v.strip().lstrip('#') for v in re.split(r'[,，;；\n]+', value) if v.strip().lstrip('#')]


def publication_date(value, collected_at=''):
    """Resolve explicit and relative dates; never guess the year of MM-DD."""
    text = str(value or '').strip().replace('编辑于', '').strip()
    match = re.search(r'(\d{4})[-年/](\d{1,2})[-月/](\d{1,2})', text)
    if match:
        try:
            return date(*map(int, match.groups()))
        except ValueError:
            return None
    try:
        # Relative page labels refer to the collector's local date (China).
        moment = datetime.fromisoformat(collected_at.replace('Z', '+00:00'))
        if moment.tzinfo:
            moment = moment.astimezone(timezone(timedelta(hours=8)))
        today = moment.date()
    except (ValueError, AttributeError):
        return None
    if text.startswith(('今天', '刚刚')) or re.match(r'\d+\s*(?:小时|分钟|秒)前', text):
        return today
    if text.startswith('昨天'):
        return today - timedelta(days=1)
    if text.startswith('前天'):
        return today - timedelta(days=2)
    match = re.match(r'(\d+)天前', text)
    return today - timedelta(days=int(match[1])) if match else None


def article_key(url):
    parts = urlsplit(url)
    if parts.scheme != 'https' or parts.hostname != 'mp.weixin.qq.com' or not (parts.path == '/s' or parts.path.startswith('/s/')):
        raise ValueError('文章链接需为 https://mp.weixin.qq.com/s/... 或 /s?...')
    query = dict(parse_qsl(parts.query))
    if query.get('__biz') and query.get('mid') and query.get('idx'):
        identity = '|'.join(query[k] for k in ('__biz', 'mid', 'idx'))
    elif parts.path.startswith('/s/') and parts.path[3:]:
        identity = parts.path
    elif query:
        identity = urlunsplit(('https', 'mp.weixin.qq.com', parts.path, urlencode(sorted(query.items())), ''))
    else:
        raise ValueError('文章链接缺少文章标识。')
    return hashlib.sha256(identity.encode()).hexdigest()[:24]


@dataclass
class Rules:
    keywords: list[str] = field(default_factory=lambda: ['MBA', 'EMBA', 'MPA', 'MEM', 'MPACC'])
    urls: list[str] = field(default_factory=list)
    accounts: list[str] = field(default_factory=list)
    min_reads: int | None = None
    min_likes: int | None = None
    min_recommends: int | None = None
    min_wow: int | None = None
    start: str = ''
    end: str = ''
    tags: list[str] = field(default_factory=list)
    tag_all: bool = False
    include: list[str] = field(default_factory=list)
    include_all: bool = False
    exclude: list[str] = field(default_factory=list)
    only_body: bool = False
    try_metrics: bool = True
    search_only: bool = False
    target: int = 20
    max_scan: int = 100
    max_scrolls: int = 5
    delay: float = 3.0

    def validate(self):
        if not self.keywords and not self.urls:
            raise ValueError('至少输入一个搜索关键词或指定文章链接。')
        for text in (self.start, self.end):
            if text:
                if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', text):
                    raise ValueError('日期请填写YYYY-MM-DD，例如2026-12-01。')
                date.fromisoformat(text)
        if self.start and self.end and self.start > self.end:
            raise ValueError('开始日期不能晚于结束日期。')
        if not 1 <= self.target <= self.max_scan <= 5000:
            raise ValueError('需要满足：1 ≤ 每关键词目标数 ≤ 最大检查数 ≤ 5000。')
        if not 1 <= self.max_scrolls <= 200 or not 1 <= self.delay <= 120:
            raise ValueError('搜索页数范围1～200；访问间隔范围1～120秒。')
        for key in ('min_reads', 'min_likes', 'min_recommends', 'min_wow'):
            value = getattr(self, key)
            if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 0):
                raise ValueError('互动数门槛留空不限，填写时必须为非负整数。')
        for url in self.urls:
            article_key(url)


def article_tags(row):
    if isinstance(row.get('tags'), list):
        return row['tags']
    return re.findall(r'#([^\s#]+)', row.get('content') or '')


def match_article(row, rules):
    if not (row.get('content') or '').strip():
        return False, '正文为空或未成功读取'
    for key, name in [('reads', '阅读量'), ('likes', '点赞量'), ('recommends', '推荐量'), ('wow', '在看量')]:
        threshold = getattr(rules, 'min_' + key)
        if threshold is not None:
            n = count(row.get(key))
            if n is None:
                return False, name + '未知（已启用门槛）'
            if n < threshold:
                return False, name + '不足'
    if rules.start or rules.end:
        published = publication_date(row.get('published_at'), row.get('collected_at', ''))
        if published is None:
            return False, '发布日期未知（已启用日期范围）'
        if rules.start and published.isoformat() < rules.start:
            return False, '早于开始日期'
        if rules.end and published.isoformat() > rules.end:
            return False, '晚于结束日期'
    if rules.accounts and (row.get('account') or '').casefold() not in {a.casefold() for a in rules.accounts}:
        return False, '公众号名称不匹配'
    if rules.tags:
        tags = {t.casefold() for t in article_tags(row)}
        hits = [t.casefold() in tags for t in rules.tags]
        if not (all(hits) if rules.tag_all else any(hits)):
            return False, '标签不匹配'
    text = (row.get('content') or '')
    if not rules.only_body:
        text = (row.get('title') or '') + '\n' + text
    text = text.casefold()
    if rules.include:
        hits = [t.casefold() in text for t in rules.include]
        if not (all(hits) if rules.include_all else any(hits)):
            return False, '内容关键词不匹配'
    if any(t.casefold() in text for t in rules.exclude):
        return False, '命中内容排除词'
    return True, '符合条件'


def load_records(path):
    path = Path(path)
    text = path.read_text(encoding='utf-8-sig')
    rows = json.loads(text) if path.suffix.lower() == '.json' else [json.loads(s) for s in text.splitlines() if s.strip()]
    if not isinstance(rows, list) or not all(isinstance(r, dict) and r.get('url') for r in rows):
        raise ValueError('导入数据须为包含url字段的公众号文章JSON数组或JSONL。')
    for r in rows:
        r['article_id'] = article_key(r['url'])
    return rows


def save_results(rows, rules, folder):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    unique = {}
    for row in rows:
        key = article_key(row['url'])
        old = unique.get(key, {})
        unique[key] = dict(row, article_id=key, keywords=sorted(set(old.get('keywords', [])) | set(row.get('keywords', []))))
    matched, rejected = [], []
    for row in unique.values():
        ok, reason = match_article(row, rules)
        if ok:
            matched.append(row)
        else:
            rejected.append(dict(row, rejection_reason=reason))
    for name, value in [('原始文章.json', list(unique.values())), ('符合条件的文章.json', matched),
                        ('未达标文章.json', rejected), ('筛选条件.json', asdict(rules))]:
        temp = folder / (name + '.tmp')
        temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
        temp.replace(folder / name)
    columns = [('检索关键词', 'keywords'), ('文章ID', 'article_id'), ('标题', 'title'), ('公众号', 'account'),
               ('作者', 'author'), ('发布时间', 'published_at'), ('正文原文', 'content'), ('标签', 'tags'),
               ('阅读量_页面显示', 'reads'), ('点赞量_页面显示', 'likes'), ('推荐量_页面显示', 'recommends'), ('在看量_页面显示', 'wow'),
               ('原文链接', 'url'), ('采集时间', 'collected_at'), ('互动读取状态', 'metrics_status')]
    def cell(value):
        if isinstance(value, list):
            value = ' / '.join(value)
        if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@')):
            return "'" + value
        return '' if value is None else value
    body_rows = [r for r in unique.values() if (r.get('content') or '').strip()]
    fallback = [r for r in body_rows if any(count(r.get(k)) is None for k in ('reads', 'likes', 'recommends'))]
    for filename, records in [('符合条件的文章.csv', matched), ('全部已读取正文.csv', body_rows),
                              ('正文已读取_互动数不全.csv', fallback)]:
        with (folder / filename).open('w', encoding='utf-8-sig', newline='') as f:
            writer = csv.writer(f)
            writer.writerow([a for a, _ in columns])
            writer.writerows([[cell(article_tags(r) if key == 'tags' else r.get(key)) for _, key in columns] for r in records])
    def as_text(records):
        return '\n\n'.join(f"{'='*60}\n{i}. {r.get('title') or '（无标题）'}\n公众号：{r.get('account') or ''}\n"
              f"作者：{r.get('author') or ''}\n时间：{r.get('published_at') or ''}\n原文：{r['url']}\n\n{r['content']}"
              for i, r in enumerate(records, 1))
    (folder / '文章正文汇总.txt').write_text(as_text(matched), encoding='utf-8-sig')
    (folder / '全部已读取正文.txt').write_text(as_text(body_rows), encoding='utf-8-sig')
    # Independent offline documents, similar to the reference project's archival workflow.
    archive = folder / '文章归档'
    if body_rows:
        archive.mkdir(exist_ok=True)
    for row in body_rows:
        stem = row['article_id']
        (archive / (stem + '.txt')).write_text(as_text([row]), encoding='utf-8-sig')
        title = html.escape(row.get('title') or '无标题')
        account = html.escape(row.get('account') or '')
        published = html.escape(row.get('published_at') or '')
        url = html.escape(row['url'], quote=True)
        content = html.escape(row['content'])
        document = ('<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
                    '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">'
                    f'<title>{title}</title><style>body{{max-width:850px;margin:40px auto;padding:20px;font:18px/1.8 sans-serif}}'
                    'pre{white-space:pre-wrap;overflow-wrap:anywhere;font:inherit}</style>'
                    f'<h1>{title}</h1><p>{account} · {published}</p><p><a href="{url}">原文链接</a></p>'
                    f'<pre>{content}</pre></html>')
        (archive / (stem + '.html')).write_text(document, encoding='utf-8')
    report = {'reviewed': len(unique), 'matched': len(matched), 'rejected': len(rejected),
              'body_saved': len(body_rows), 'body_only_fallback': len(fallback),
              'all_three_metrics_available': sum(all(count(r.get(k)) is not None for k in ('reads', 'likes', 'recommends')) for r in unique.values()),
              'reasons': dict(Counter(r['rejection_reason'] for r in rejected)),
              'metrics_policy': '仅保留页面显示值；未知数值不填0。启用指标门槛时排除未知值。',
              'scope': '公开可访问文章正文，不保证公众号历史文章全量；不含评论、图片OCR或视频转写。'}
    (folder / '运行统计.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    return report


def save_search_links(rows, folder):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    unique = {}
    for row in rows:
        old = unique.get(row['url'], {})
        unique[row['url']] = dict(row, keywords=sorted(set(old.get('keywords', [])) | set(row.get('keywords', []))))
    rows = list(unique.values())
    (folder / '文章链接清单.json').write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding='utf-8')
    with (folder / '文章链接清单.csv').open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['关键词', '标题', '文章链接', '搜索结果页', '发现时间'])
        for row in rows:
            title = row.get('title', '')
            if title.lstrip().startswith(('=', '+', '-', '@')):
                title = "'" + title
            writer.writerow([' / '.join(row.get('keywords', [])), title, row['url'], row.get('search_url', ''), row.get('discovered_at', '')])
    return len(rows)
