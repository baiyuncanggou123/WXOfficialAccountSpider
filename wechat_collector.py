"""Collect public WeChat articles through normal browser pages."""
import json
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from wechat_rules import article_key, match_article, save_results, save_search_links

BODY_SCRIPT = r"""() => {
 const visible=e=>e && e.getClientRects().length>0 && getComputedStyle(e).visibility!=='hidden' && getComputedStyle(e).display!=='none';
 const txt=s=>{const e=document.querySelector(s);return visible(e)?e.innerText.trim():null;};
 const content=txt('#js_content');
 return {title:txt('#activity-name'),account:txt('#js_name'),
 author:document.querySelector('meta[name="author"]')?.getAttribute('content')||null,
 published_at:txt('#publish_time'),content,
 tags:content?(content.match(/#[^\s#]+/g)||[]).map(t=>t.slice(1)):[]};
}"""
METRICS_SCRIPT = r"""() => {
 const visible=e=>e && e.getClientRects().length>0 && getComputedStyle(e).visibility!=='hidden' && getComputedStyle(e).display!=='none';
 const txt=s=>{const e=document.querySelector(s);return visible(e)?e.innerText.trim():null;};
 const content=txt('#js_content');
 const metric=(labels)=>{
   const nodes=Array.from(document.querySelectorAll('[aria-label],.rich_media_tool,.tool_area,.js_read_area,.js_like_area,.js_wow_area'));
   for(const e of nodes){
     if(!visible(e)||e.closest('#js_content'))continue;
     const t=((e.getAttribute('aria-label')||'')+' '+e.innerText).trim();
     if(t.length>80)continue;
     for(const label of labels){
       const m=t.match(new RegExp('(?:^|\\s)'+label+'\\s*[:：]?\\s*([0-9][0-9,.万亿wWkK]*\\+?)(?:\\s|$)'));
       if(m)return m[1];
     }
   }
   return null;
 };
 return {reads:metric(['阅读量','阅读']),likes:metric(['点赞量','点赞','赞']),
 recommends:metric(['推荐量','推荐']),wow:metric(['在看量','在看'])};
}"""
EXTRACT_SCRIPT = '() => Object.assign((' + BODY_SCRIPT + ')(),(' + METRICS_SCRIPT + ')())'


def attach_metrics(page, row, enabled=True):
    """Optional enrichment: failures must never discard an already read body."""
    for key in ('reads', 'likes', 'recommends', 'wow'):
        row[key] = None
    if not enabled:
        row['metrics_status'] = '仅采集正文（未请求互动数）'
        return row
    try:
        metrics = page.evaluate(METRICS_SCRIPT)
        for key in ('reads', 'likes', 'recommends', 'wow'):
            row[key] = metrics.get(key)
        available = all(row[key] is not None for key in ('reads', 'likes', 'recommends'))
        row['metrics_status'] = '三项已读取' if available else '正文已读取，互动数不完整'
    except Exception as exc:
        row['metrics_status'] = '正文已读取，互动数读取失败'
        row['metrics_error'] = str(exc)[:1000]
    return row
SEARCH_SCRIPT = """() => {
 const titles=Array.from(document.querySelectorAll('a[data-log]')).filter(a=>{
   try{return JSON.parse(a.getAttribute('data-log')).linkid==='title'}catch{return false}
 });
 const anchors=titles.length?titles:Array.from(document.querySelectorAll('h3 a'));
 return anchors.map(a=>{const u=new URL(a.href,location.href);
   if(u.hostname==='mp.weixin.qq.com'&&u.protocol==='http:')u.protocol='https:';
   return {title:a.innerText.trim(),url:u.href};
 }).filter(x=>x.url);
}"""


def start_search(page, keyword, check_cancel=None):
    """Handle both same-tab navigation and the homepage's new-tab search."""
    page.goto('https://weixin.sogou.com/', wait_until='domcontentloaded', timeout=45000)
    box = page.get_by_role('textbox').first
    box.wait_for(state='visible', timeout=20000)
    box.fill(keyword)
    page.get_by_role('button', name='搜文章', exact=True).click()
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if check_cancel:
            check_cancel()
        for candidate in reversed(page.context.pages):
            parts = urlsplit(candidate.url)
            if parts.hostname in ('www.sogou.com', 'weixin.sogou.com') and parts.path in ('/iweixin', '/weixin'):
                candidate.wait_for_load_state('domcontentloaded', timeout=15000)
                candidate.wait_for_function("""() => document.querySelector('a[data-log],h3 a') ||
                    /没有找到|未找到相关|无相关结果|验证码|安全验证/.test(document.body.innerText)""", timeout=20000)
                return candidate
        pump = page if not page.is_closed() else page.context.pages[-1]
        pump.wait_for_timeout(150)
    raise RuntimeError('未找到搜狗搜索结果标签页；请检查浏览器实际显示的页面。')


class Cancelled(Exception):
    pass


class AccessBlocked(RuntimeError):
    pass


def collect(rules, folder, stop, resume, log, state):
    from playwright.sync_api import sync_playwright
    rows, errors, link_rows = [], [], []
    reviewed = {}
    folder = Path(folder)

    def check():
        if stop.is_set():
            raise Cancelled()

    def pause(message):
        resume.clear()
        state('waiting')
        log(message + ' 处理后点击“已登录 / 验证完成，继续”；也可停止保存。')
        while not resume.wait(.25):
            check()
        check()
        state('running')

    def gate(page):
        if page.locator('#js_content').count() and page.locator('#js_content').is_visible():
            if page.locator('#js_content').inner_text(timeout=5000).strip():
                return
        body = page.locator('body').inner_text(timeout=15000)
        markers = ('请输入验证码', '请完成验证', '环境异常', '访问过于频繁', '访问频繁', '安全验证',
                   '请用微信扫描二维码', '请在微信客户端打开链接', '当前环境异常')
        if not body.strip() or any(t in body for t in markers):
            page.bring_to_front()
            pause('网页空白、需要验证或需要微信环境，请在该浏览器手动处理。')
            body = page.locator('body').inner_text(timeout=15000)
            if not body.strip() or any(t in body for t in markers):
                raise AccessBlocked('网页仍不可访问。已停止本次采集，已有文章已保存。')
        if any(t in body for t in ('该内容已被发布者删除', '此内容因违规无法查看', '该内容已删除')):
            raise ValueError('文章已删除或不可查看')

    try:
        with sync_playwright() as p:
            try:
                browser = p.chromium.launch(channel='msedge', headless=False)
            except Exception:
                try:
                    browser = p.chromium.launch(channel='chrome', headless=False)
                except Exception as exc:
                    raise RuntimeError('未找到可启动的Edge或Chrome，请安装其中一个浏览器。') from exc
            context = browser.new_context(viewport={'width': 1280, 'height': 900}, locale='zh-CN')
            search, detail = context.new_page(), context.new_page()

            def read(url, keyword):
                check()
                detail.bring_to_front()
                detail.goto(url, wait_until='domcontentloaded', timeout=45000)
                # Sogou links may redirect normally via JavaScript; no signature extraction.
                if urlsplit(detail.url).hostname != 'mp.weixin.qq.com':
                    try:
                        detail.wait_for_url('https://mp.weixin.qq.com/**', timeout=10000)
                    except Exception:
                        gate(detail)
                detail.wait_for_url('https://mp.weixin.qq.com/**', timeout=20000)
                gate(detail)
                identity = article_key(detail.url)
                if identity in reviewed:
                    row = reviewed[identity]
                    if keyword not in row['keywords']:
                        row['keywords'].append(keyword)
                    return identity, match_article(row, rules)[0]
                detail.locator('#js_content').wait_for(state='visible', timeout=20000)
                detail.locator('#activity-name').wait_for(state='visible', timeout=15000)
                row = detail.evaluate(BODY_SCRIPT)
                if not row['title'] or not row['content']:
                    raise ValueError('未能读取文章标题或正文，可能需要微信环境或页面结构已变化。')
                row.update(article_id=identity, url=detail.url, keywords=[keyword],
                           collected_at=datetime.now().astimezone().isoformat(),
                           body_source='微信文章页#js_content', body_status='页面正文已读取')
                rows.append(row)
                reviewed[identity] = row
                # Persist body first, before attempting optional engagement data.
                save_results(rows, rules, folder)
                attach_metrics(detail, row, rules.try_metrics)
                ok, reason = match_article(row, rules)
                missing = [label for key, label in [('reads','阅读量'),('likes','点赞量'),('recommends','推荐量')]
                           if row.get(key) is None]
                if missing:
                    log('正文已保存；未知互动数：' + '、'.join(missing) + '。')
                log(f"{'✓' if ok else '－'} {row['title']} | {row.get('account') or '公众号未知'} | {reason} | 正文{len(row['content'])}字")
                save_results(rows, rules, folder)
                return identity, ok

            def safe_read(url, keyword):
                try:
                    return read(url, keyword)
                except (Cancelled, AccessBlocked):
                    raise
                except Exception as exc:
                    errors.append({'url': url, 'keyword': keyword, 'error': str(exc)[:1000]})
                    log('文章读取失败：' + str(exc)[:240])
                    return None, False
                finally:
                    if stop.wait(rules.delay):
                        check()

            if rules.urls:
                log('使用指定文章链接；填写链接时不再执行关键词搜索。')
                link_rows.extend({'url': url, 'keywords': ['指定链接'], 'title': '',
                                  'discovered_at': datetime.now().astimezone().isoformat()} for url in rules.urls)
                save_search_links(link_rows, folder)
                matched = set()
                for url in rules.urls[:rules.max_scan]:
                    if rules.search_only:
                        break
                    identity, ok = safe_read(url, '指定链接')
                    if ok:
                        matched.add(identity)
                    if len(matched) >= rules.target:
                        break
            else:
                for keyword in rules.keywords:
                    check()
                    log('搜索公众号文章：' + keyword)
                    search.bring_to_front()
                    try:
                        search = start_search(search, keyword, check)
                    except RuntimeError as search_error:
                        log(str(search_error))
                        search.bring_to_front()
                        pause(f'自动搜索未进入结果页。请在浏览器的搜狗微信首页手动搜索“{keyword}”。')
                        candidates = [p for p in context.pages if urlsplit(p.url).hostname in ('www.sogou.com', 'weixin.sogou.com')
                                      and urlsplit(p.url).path in ('/iweixin', '/weixin')]
                        if not candidates:
                            raise AccessBlocked('未找到手动搜索结果页，已保存当前进度。')
                        search = candidates[-1]
                    gate(search)
                    seen, matched = set(), set()
                    for page_number in range(rules.max_scrolls):
                        check()
                        try:
                            search.wait_for_function('(' + SEARCH_SCRIPT + ')().length > 0', timeout=15000)
                        except Exception:
                            gate(search)
                            log('未读取到文章搜索结果，可能无匹配或搜索页不可用。可改用指定文章链接。')
                            break
                        cards = search.evaluate(SEARCH_SCRIPT)
                        for card in cards:
                            check()
                            if len(seen) >= rules.max_scan or len(matched) >= rules.target:
                                break
                            url = card['url']
                            host = urlsplit(url).hostname or ''
                            if host not in ('mp.weixin.qq.com', 'weixin.sogou.com', 'www.sogou.com') or url in seen:
                                continue
                            seen.add(url)
                            link_rows.append(dict(card, keywords=[keyword], search_url=search.url,
                                                  discovered_at=datetime.now().astimezone().isoformat()))
                            save_search_links(link_rows, folder)
                            if rules.search_only:
                                continue
                            identity, ok = safe_read(url, keyword)
                            if ok:
                                matched.add(identity)
                        if len(seen) >= rules.max_scan or len(matched) >= rules.target:
                            break
                        next_link = search.get_by_text('下一页', exact=True)
                        previous = search.url
                        previous_cards = {c['url'] for c in cards}
                        # The new page uses lazy loading and may have no numbered pagination.
                        if not next_link.count() or not next_link.first.is_visible():
                            search.locator('body').press('Control+End')
                            try:
                                search.wait_for_function('known => (' + SEARCH_SCRIPT + ')().some(c=>!known.includes(c.url))',
                                                         arg=list(previous_cards), timeout=8000)
                                continue
                            except Exception:
                                break
                        next_link.first.click()
                        search.wait_for_url(lambda url: str(url) != previous, timeout=20000)
                        if stop.wait(rules.delay):
                            check()
                        gate(search)
                    log(f'{keyword}：检查{len(seen)}个候选，符合条件{len(matched)}篇。')
            browser.close()
    except Cancelled:
        log('已停止，保存已读取的文章。')
    finally:
        report = save_results(rows, rules, folder)
        report['search_links'] = save_search_links(link_rows, folder)
        (folder / '运行统计.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        (folder / '采集错误.json').write_text(json.dumps(errors, ensure_ascii=False, indent=2), encoding='utf-8')
        log(f"已保存：核验{report['reviewed']}篇，达标{report['matched']}篇；详情读取失败{len(errors)}次。")
    return report
