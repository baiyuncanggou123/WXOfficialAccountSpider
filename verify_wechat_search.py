"""Verify only the public Sogou WeChat search; never open WeChat article pages."""
import argparse
import json
from pathlib import Path
from playwright.sync_api import sync_playwright

from wechat_collector import SEARCH_SCRIPT, start_search


def main():
    parser = argparse.ArgumentParser(description='验证搜狗微信公开搜索入口')
    parser.add_argument('--keyword', default='MBA', help='搜索关键词（默认：MBA）')
    parser.add_argument('--output', type=Path, default=Path('search_verification.json'), help='验证结果输出路径')
    args = parser.parse_args()

    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel='msedge', headless=True)
        except Exception:
            browser = p.chromium.launch(channel='chrome', headless=True)
        page = browser.new_page()
        page = start_search(page, args.keyword)
        page.wait_for_function('(' + SEARCH_SCRIPT + ')().length > 0', timeout=20000)
        cards = page.evaluate(SEARCH_SCRIPT)
        report = {
            'keyword': args.keyword,
            'search_url': page.url,
            'search_result_count': len(cards),
            'titles': [c['title'] for c in cards[:3]],
            'article_pages_opened': 0,
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps(report, ensure_ascii=False, indent=2))
        browser.close()


if __name__ == '__main__':
    main()
