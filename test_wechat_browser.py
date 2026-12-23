"""Offline browser integration tests; no real WeChat pages are accessed."""
import unittest
from playwright.sync_api import sync_playwright
from wechat_collector import start_search, SEARCH_SCRIPT, BODY_SCRIPT, attach_metrics


class BrowserFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.p = sync_playwright().start()
        cls.browser = cls.p.chromium.launch(channel='msedge', headless=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.p.stop()

    def test_same_tab_and_new_tab_search(self):
        for target in ('_self', '_blank'):
            with self.subTest(target=target):
                context = self.browser.new_context()
                context.route('https://weixin.sogou.com/', lambda route: route.fulfill(
                    content_type='text/html; charset=utf-8', body=f'<meta charset=utf-8><form action="https://www.sogou.com/iweixin" target="{target}"><input name=query><button>搜文章</button></form>'))
                context.route('https://www.sogou.com/iweixin*', lambda route: route.fulfill(
                    content_type='text/html; charset=utf-8', body='<meta charset=utf-8><a data-log=\'{"linkid":"title"}\' href="http://mp.weixin.qq.com/s/test_fixture">测试搜索结果</a>'))
                page = context.new_page()
                result = start_search(page, 'MBA')
                cards = result.evaluate(SEARCH_SCRIPT)
                self.assertEqual(cards[0]['title'], '测试搜索结果')
                self.assertEqual(cards[0]['url'], 'https://mp.weixin.qq.com/s/test_fixture')
                self.assertTrue(result is page if target == '_self' else result is not page)
                context.close()

    def test_body_is_independent_of_metrics(self):
        context = self.browser.new_context()
        page = context.new_page()
        page.set_content('<h1 id=activity-name>测试文章</h1><div id=js_content>首段<br>末段</div>')
        row = page.evaluate(BODY_SCRIPT)
        row = attach_metrics(page, row)
        self.assertEqual(row['content'], '首段\n末段')
        self.assertIsNone(row['reads'])
        self.assertEqual(row['metrics_status'], '正文已读取，互动数不完整')
        context.close()


if __name__ == '__main__':
    unittest.main()
