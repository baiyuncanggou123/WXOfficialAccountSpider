"""Windows desktop entry point; supports live collection and local filtering."""
import argparse
import json
import os
import queue
import sys
import threading
import tkinter as tk
import traceback
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk

from wechat_rules import Rules, load_records, save_results, terms

BASE = Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else Path(__file__).resolve().parent


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title('微信公众号文章采集助手')
        self.geometry('1000x880')
        self.minsize(900, 800)
        self.events = queue.Queue()
        self.stop = threading.Event()
        self.resume = threading.Event()
        self.running = False
        self.close_when_done = False
        self.latest_folder = None
        self.v = {}
        style = ttk.Style(self)
        style.theme_use('clam')
        style.configure('.', font=('Microsoft YaHei UI', 10))
        style.configure('Title.TLabel', font=('Microsoft YaHei UI', 19, 'bold'))
        root = ttk.Frame(self, padding=18)
        root.pack(fill='both', expand=True)
        ttk.Label(root, text='微信公众号文章采集助手', style='Title.TLabel').pack(anchor='w')
        ttk.Label(root, text='自定义搜索与筛选 · 保留文章正文 · 导出 CSV / TXT / JSON').pack(anchor='w', pady=(3, 12))
        notebook = ttk.Notebook(root)
        notebook.pack(fill='x')
        form = ttk.Frame(notebook, padding=12)
        advanced = ttk.Frame(notebook, padding=12)
        notebook.add(form, text='搜索与筛选')
        notebook.add(advanced, text='输入输出与采集设置')
        for f in (form, advanced):
            f.columnconfigure(1, weight=1)
        def entry(parent, row, label, key, default='', width=72):
            ttk.Label(parent, text=label).grid(row=row, column=0, sticky='w', padx=(0, 14), pady=5)
            self.v[key] = tk.StringVar(value=default)
            widget = ttk.Entry(parent, textvariable=self.v[key], width=width)
            widget.grid(row=row, column=1, sticky='ew', pady=5)
            return widget
        entry(form, 0, '搜索关键词', 'keywords', 'MBA, EMBA, MPA, MEM, MPACC')
        ttk.Label(form, text='多个关键词、标签、内容词以逗号或分号分隔。').grid(row=1, column=1, sticky='w')
        stats = ttk.Frame(form)
        stats.grid(row=2, column=1, sticky='w', pady=6)
        ttk.Label(form, text='互动下限（空＝不限）').grid(row=2, column=0, sticky='w')
        self.v['min_wow'] = tk.StringVar(value='')
        for key, label, value in [('min_reads', '阅读', ''), ('min_likes', '点赞', ''), ('min_recommends', '推荐', '')]:
            ttk.Label(stats, text=label).pack(side='left', padx=(0, 5))
            self.v[key] = tk.StringVar(value=value)
            ttk.Spinbox(stats, from_=0, to=100000000, textvariable=self.v[key], width=8).pack(side='left', padx=(0, 18))
        dates = ttk.Frame(form)
        dates.grid(row=3, column=1, sticky='w', pady=5)
        ttk.Label(form, text='发布时间').grid(row=3, column=0, sticky='w')
        for key, label in [('start', '从'), ('end', '至')]:
            ttk.Label(dates, text=label).pack(side='left', padx=(0, 5))
            self.v[key] = tk.StringVar()
            ttk.Entry(dates, textvariable=self.v[key], width=15).pack(side='left', padx=(0, 10))
        ttk.Label(dates, text='YYYY-MM-DD，留空不限').pack(side='left')
        entry(form, 4, '正文#标签（可选）', 'tags')
        modes = ttk.Frame(form)
        modes.grid(row=5, column=1, sticky='w')
        self.v['tag_all'] = tk.BooleanVar()
        ttk.Checkbutton(modes, text='必须包含全部标签（不勾选＝任一标签）', variable=self.v['tag_all']).pack(side='left')
        entry(form, 6, '内容包含词', 'include')
        content_modes = ttk.Frame(form)
        content_modes.grid(row=7, column=1, sticky='w')
        self.v['include_all'] = tk.BooleanVar()
        self.v['only_body'] = tk.BooleanVar()
        ttk.Checkbutton(content_modes, text='必须包含全部词', variable=self.v['include_all']).pack(side='left', padx=(0, 20))
        ttk.Checkbutton(content_modes, text='仅匹配正文（默认标题＋正文）', variable=self.v['only_body']).pack(side='left')
        entry(form, 8, '内容排除词', 'exclude')
        ttk.Label(form, text='互动数不公开时记为未知；填写门槛会排除未知值。公众号文章通常无话题标签，建议优先使用内容词。',
                  foreground='#555555', wraplength=780).grid(row=9, column=0, columnspan=2, sticky='w', pady=8)
        self.v['try_metrics'] = tk.BooleanVar(value=True)
        ttk.Checkbutton(form, text='尝试读取阅读、点赞、推荐；失败仍保存正文（取消＝仅正文）',
                        variable=self.v['try_metrics']).grid(row=10, column=0, columnspan=2, sticky='w')
        self.v['mode'] = tk.StringVar(value='live')
        modes2 = ttk.Frame(advanced)
        modes2.grid(row=0, column=0, columnspan=2, sticky='w', pady=7)
        ttk.Radiobutton(modes2, text='在线搜索 / 指定链接（Edge / Chrome）', value='live', variable=self.v['mode']).pack(side='left', padx=(0, 25))
        ttk.Radiobutton(modes2, text='导入已有 JSON / JSONL 重新筛选', value='local', variable=self.v['mode']).pack(side='left')
        entry(advanced, 1, '导入数据文件', 'input')
        ttk.Button(advanced, text='选择', command=self.choose_input).grid(row=1, column=2, padx=6)
        entry(advanced, 2, '结果保存目录', 'output', str(BASE / '公众号采集结果'))
        ttk.Button(advanced, text='选择', command=self.choose_output).grid(row=2, column=2, padx=6)
        entry(advanced, 3, '每关键词达标目标', 'target', '20')
        entry(advanced, 4, '每关键词最多检查', 'max_scan', '100')
        entry(advanced, 5, '每关键词最多搜索页', 'max_scrolls', '5')
        entry(advanced, 6, '访问间隔（秒）', 'delay', '3.0')
        ttk.Label(advanced, text='关键词通过搜狗微信公开搜索；填写指定文章链接时改为链接采集。验证或空白页会暂停。\n每次任务新建会话，关闭任务后清除会话；正文不含图片 OCR、视频转写或评论正文。',
                  wraplength=810).grid(row=7, column=0, columnspan=3, sticky='w', pady=8)
        entry(advanced, 8, '公众号名称（精确匹配）', 'accounts')
        entry(advanced, 9, '指定文章链接（逗号分隔）', 'urls')
        ttk.Label(advanced, text='仅接受 https://mp.weixin.qq.com/s/... 或 /s?...；填写链接后不再执行关键词搜索。', wraplength=820).grid(row=10, column=0, columnspan=3, sticky='w', pady=5)
        self.v['search_only'] = tk.BooleanVar(value=False)
        ttk.Checkbutton(advanced, text='仅导出搜索链接（不打开微信文章页）', variable=self.v['search_only']).grid(row=11, column=0, columnspan=3, sticky='w')
        buttons = ttk.Frame(root)
        buttons.pack(fill='x', pady=12)
        self.start_button = ttk.Button(buttons, text='开始采集 / 筛选', command=self.start)
        self.start_button.pack(side='left', padx=(0, 8))
        self.resume_button = ttk.Button(buttons, text='已登录 / 验证完成，继续', command=self.resume.set, state='disabled')
        self.resume_button.pack(side='left', padx=8)
        self.stop_button = ttk.Button(buttons, text='停止并保存', command=self.cancel, state='disabled')
        self.stop_button.pack(side='left', padx=8)
        ttk.Button(buttons, text='打开结果目录', command=self.open_output).pack(side='right')
        self.status = tk.StringVar(value='就绪。阅读、点赞、推荐门槛留空不限；未知不填0。搜狗搜索无需预先登录。')
        ttk.Label(root, textvariable=self.status).pack(anchor='w', pady=(0, 5))
        self.log_box = scrolledtext.ScrolledText(root, height=9, wrap='word', font=('Microsoft YaHei UI', 9), state='disabled')
        self.log_box.pack(fill='both', expand=True)
        self.protocol('WM_DELETE_WINDOW', self.on_close)
        self.after(120, self.poll)

    def choose_input(self):
        path = filedialog.askopenfilename(filetypes=[('文章数据', '*.json *.jsonl'), ('所有文件', '*.*')])
        if path:
            self.v['input'].set(path)
            self.v['mode'].set('local')

    def choose_output(self):
        path = filedialog.askdirectory()
        if path:
            self.v['output'].set(path)

    def open_output(self):
        path = self.latest_folder or Path(self.v['output'].get()).expanduser()
        path.mkdir(parents=True, exist_ok=True)
        os.startfile(path)

    def settings(self):
        kwargs = {}
        for key in Rules.__dataclass_fields__:
            value = self.v[key].get()
            if key in ('keywords', 'tags', 'include', 'exclude', 'accounts', 'urls'):
                value = terms(value)
            elif key in ('min_reads', 'min_likes', 'min_recommends', 'min_wow'):
                value = int(value) if value.strip() else None
            elif key in ('target', 'max_scan', 'max_scrolls'):
                value = int(value)
            elif key == 'delay':
                value = float(value)
            kwargs[key] = value
        rules = Rules(**kwargs)
        rules.validate()
        return rules

    def start(self):
        if self.running:
            return
        try:
            rules = self.settings()
            mode = self.v['mode'].get()
            input_path = self.v['input'].get().strip()
            if mode == 'local' and not Path(input_path).is_file():
                raise ValueError('请先选择已有的JSON或JSONL数据文件。')
            if not self.v['output'].get().strip():
                raise ValueError('请选择结果保存目录。')
            self.latest_folder = Path(self.v['output'].get()).expanduser() / datetime.now().strftime('%Y%m%d_%H%M%S_%f')
            self.latest_folder.mkdir(parents=True)
        except Exception as exc:
            messagebox.showerror('条件需要调整', str(exc))
            return
        self.running = True
        self.stop.clear()
        self.resume.clear()
        self.start_button.configure(state='disabled')
        self.stop_button.configure(state='normal')
        self.status.set('运行中…')
        self.events.put(('log', '输出目录：' + str(self.latest_folder)))
        def worker():
            try:
                if mode == 'local':
                    report = save_results(load_records(input_path), rules, self.latest_folder)
                else:
                    from wechat_collector import collect
                    report = collect(rules, self.latest_folder, self.stop, self.resume,
                                     lambda text: self.events.put(('log', text)),
                                     lambda s: self.events.put(('state', s)))
                self.events.put(('done', report))
            except Exception as exc:
                (self.latest_folder / '错误详情.txt').write_text(traceback.format_exc(), encoding='utf-8')
                self.events.put(('error', str(exc)))
        threading.Thread(target=worker, daemon=True).start()

    def cancel(self):
        self.stop.set()
        self.resume.set()
        self.status.set('正在停止并保存…当前页面加载结束后退出。')
        self.resume_button.configure(state='disabled')

    def poll(self):
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == 'log':
                    self.log_box.configure(state='normal')
                    self.log_box.insert('end', datetime.now().strftime('%H:%M:%S ') + value + '\n')
                    self.log_box.see('end')
                    self.log_box.configure(state='disabled')
                elif kind == 'state':
                    self.resume_button.configure(state='normal' if value == 'waiting' else 'disabled')
                    self.status.set('等待手动登录或验证，完成后点击继续。' if value == 'waiting' else '正在采集…')
                else:
                    self.running = False
                    self.start_button.configure(state='normal')
                    self.stop_button.configure(state='disabled')
                    self.resume_button.configure(state='disabled')
                    if kind == 'done':
                        self.status.set(f"任务结束：链接{value.get('search_links',0)}条，正文{value.get('body_saved',0)}篇，三项互动数齐全{value.get('all_three_metrics_available',0)}篇，符合筛选{value['matched']}篇。")
                    else:
                        self.status.set('任务未完成，错误详情已保存。')
                        if not self.close_when_done:
                            messagebox.showerror('任务未完成', value)
                    if self.close_when_done:
                        self.destroy()
                        return
        except queue.Empty:
            pass
        self.after(120, self.poll)

    def on_close(self):
        if self.running:
            self.close_when_done = True
            self.cancel()
        else:
            self.destroy()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--self-test', metavar='REPORT_PATH')
    parser.add_argument('--filter-file')
    parser.add_argument('--rules')
    parser.add_argument('--output')
    args = parser.parse_args()
    if args.self_test:
        # Exercise packaged Tk + Node driver + Edge without network or login.
        root = App()
        root.update()
        assert root.settings().min_reads is None
        root.destroy()
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch(channel='msedge', headless=True)
            page = browser.new_page()
            from wechat_collector import EXTRACT_SCRIPT
            page.set_content('<h1 id=activity-name>测试文章</h1><span id=js_name>测试公众号</span><span id=publish_time>2026-12-16</span><div id=js_content>第一段正文<br>第二段 #MBA</div><div class=rich_media_tool>阅读 1234</div><div class=rich_media_tool>赞 56</div><div class=rich_media_tool>推荐 78</div>')
            record = page.evaluate(EXTRACT_SCRIPT)
            assert record['title'] == '测试文章' and record['reads'] == '1234' and '第二段' in record['content']
            assert record['likes'] == '56' and record['recommends'] == '78' and record['wow'] is None
            browser.close()
        Path(args.self_test).write_text(json.dumps({'gui': 'ok', 'playwright_driver': 'ok', 'edge': 'ok', 'fixture_extraction': 'ok'}), encoding='utf-8')
    elif args.filter_file:
        rules = Rules(**json.loads(Path(args.rules).read_text(encoding='utf-8-sig'))) if args.rules else Rules()
        rules.validate()
        if not args.output:
            parser.error('--filter-file requires --output')
        save_results(load_records(args.filter_file), rules, args.output)
    else:
        App().mainloop()


if __name__ == '__main__':
    main()
