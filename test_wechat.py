import csv
import tempfile
import unittest
from pathlib import Path
from wechat_rules import Rules, article_key, match_article, save_results
from wechat_collector import attach_metrics


class WeChatTests(unittest.TestCase):
    def setUp(self):
        self.row = {'url': 'https://mp.weixin.qq.com/s/test_fixture_article', 'title': 'MBA招生',
                    'account': '测试公众号', 'author': '测试作者', 'published_at': '2026-12-16',
                    'content': '这是测试数据，非真实采集。\n第二段正文 #MBA', 'keywords': ['MBA'],
                    'reads': None, 'likes': None, 'wow': None}

    def test_unknown_metrics_are_optional_but_never_pass_thresholds(self):
        self.assertTrue(match_article(self.row, Rules())[0])
        self.assertFalse(match_article(self.row, Rules(min_reads=0))[0])
        self.assertTrue(match_article(dict(self.row, reads='10万+'), Rules(min_reads=100000))[0])
        self.assertFalse(match_article(dict(self.row, reads='10万+'), Rules(min_reads=100001))[0])

    def test_dates_accounts_and_content(self):
        self.assertTrue(match_article(self.row, Rules(start='2026-12-16', end='2026-12-16', accounts=['测试公众号']))[0])
        self.assertFalse(match_article(self.row, Rules(accounts=['其他公众号']))[0])
        self.assertFalse(match_article(dict(self.row, published_at='12-16'), Rules(start='2026-01-01'))[0])
        self.assertFalse(match_article(self.row, Rules(include=['招生'], only_body=True))[0])
        self.assertFalse(match_article(self.row, Rules(exclude=['第二段']))[0])
        self.assertTrue(match_article(self.row, Rules(tags=['mba']))[0])

    def test_recommendations_are_separate_from_wow(self):
        self.assertFalse(match_article(dict(self.row, wow=100), Rules(min_recommends=1))[0])
        self.assertTrue(match_article(dict(self.row, recommends=10), Rules(min_recommends=10))[0])

    def test_identity_and_restricted_domains(self):
        first = 'https://mp.weixin.qq.com/s?__biz=abc&mid=123&idx=1&sn=abc&scene=1'
        second = 'https://mp.weixin.qq.com/s?idx=1&mid=123&__biz=abc&scene=99'
        self.assertEqual(article_key(first), article_key(second))
        self.assertNotEqual(article_key(first), article_key(first.replace('idx=1', 'idx=2')))
        for url in ['https://mp.weixin.qq.com.evil.test/s/abc', 'file:///s/abc', 'https://example.com/s/abc']:
            with self.assertRaises(ValueError):
                article_key(url)

    def test_multiline_export_preserves_text_and_unknown(self):
        with tempfile.TemporaryDirectory() as folder:
            report = save_results([self.row, dict(self.row, keywords=['EMBA'])], Rules(), folder)
            self.assertEqual(report['matched'], 1)
            with (Path(folder) / '符合条件的文章.csv').open(encoding='utf-8-sig', newline='') as f:
                row = list(csv.DictReader(f))[0]
            self.assertEqual(row['正文原文'], self.row['content'])
            self.assertEqual(row['阅读量_页面显示'], '')
            self.assertIn('EMBA', row['检索关键词'])
            html_files = list((Path(folder) / '文章归档').glob('*.html'))
            self.assertEqual(len(html_files), 1)
            self.assertIn('第二段正文', html_files[0].read_text(encoding='utf-8'))

    def test_metrics_failure_preserves_body_and_exports_fallback(self):
        class FailedPage:
            def evaluate(self, _):
                raise RuntimeError('测试：互动栏不可读取')
        row = attach_metrics(FailedPage(), dict(self.row))
        self.assertEqual(row['content'], self.row['content'])
        self.assertIsNone(row['reads'])
        with tempfile.TemporaryDirectory() as folder:
            report = save_results([row], Rules(min_reads=100), folder)
            self.assertEqual(report['matched'], 0)
            self.assertEqual(report['body_saved'], 1)
            self.assertEqual(report['body_only_fallback'], 1)
            self.assertIn(self.row['content'], (Path(folder) / '全部已读取正文.txt').read_text(encoding='utf-8-sig'))

    def test_body_only_never_queries_metrics(self):
        class NoAccessPage:
            def evaluate(self, _):
                raise AssertionError('仅正文模式不应读取互动栏')
        row = attach_metrics(NoAccessPage(), dict(self.row), enabled=False)
        self.assertEqual(row['metrics_status'], '仅采集正文（未请求互动数）')
        self.assertNotIn('metrics_error', row)


if __name__ == '__main__':
    unittest.main()
