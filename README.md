# 微信公众号文章采集助手

基于 Python + Tkinter + Playwright 的微信公众号公开文章桌面采集与本地筛选工具。支持通过搜狗微信公开搜索、指定文章链接采集以及本地 JSON/JSONL 数据重新筛选，自动保留文章正文并导出多种离线归档格式。

## 核心功能

- **三种使用模式**：
  - **关键词搜索采集**：通过搜狗微信公开搜索查找文章链接（支持勾选「仅导出搜索链接」，实现链接发现与正文采集分离）。
  - **指定文章链接采集**：直接填入 `https://mp.weixin.qq.com/s/...` 或 `/s?...` 链接批量读取正文与筛选。
  - **本地数据重新筛选**：离线导入本工具导出的 `原始文章.json` 或 JSONL 文件，按新条件重新筛选与导出，无需浏览器或联网。
- **灵活的多维筛选**：
  - 支持发布日期范围（`YYYY-MM-DD`，含边界当天；未知或缺少年份日期不猜测）。
  - 支持公众号名称精确匹配、正文 `#标签` 匹配（全部/任一）、内容包含词（全部/任一，可选仅正文或标题+正文）与内容排除词。
  - 支持可选公开互动数下限（阅读量、点赞量、推荐量，留空表示不限；严格区分 `recommends` 推荐量与旧版 `wow` 在看量，未知数值保持为空，不虚构填 0）。
- **正文优先与防丢失设计**：
  - 链接发现立即落盘保存；正文读取后先持久化，再尝试获取可选互动指标，即使互动数缺失也不会丢失已读正文。
  - 支持单篇离线文字归档（`.txt` 与带 CSP 安全策略的离线 `.html`），以及 Excel 可直接打开的 UTF-8 BOM CSV（自带公式注入防护）。
- **隐私与安全**：
  - 每次在线采集使用独立临时浏览器会话（复用本机 Edge 或 Chrome），**不读取、不保存任何账号密码或 Cookie**。
  - 遇到验证码、空白页或访问受限时自动暂停，由用户手动处理后点击继续，不提供自动绕过验证码功能。

## 项目结构

```text
wx公众号/
├── wechat_desktop.py          # 桌面 GUI 与 CLI 入口
├── wechat_collector.py        # Playwright 浏览器采集与页面解析引擎
├── wechat_rules.py            # 筛选规则、链接归一化与多格式导出模块
├── test_wechat.py             # 离线规则与导出单元测试
├── test_wechat_browser.py     # 离线浏览器集成测试（不访问真实线上页面）
├── verify_wechat_search.py    # 搜狗微信公开搜索连通性检查脚本
├── build_exe.ps1              # Windows 单文件 EXE 打包脚本
├── requirements.txt           # Python 依赖
├── .gitignore
└── README.md
```

## 环境要求与安装

- **操作系统**：Windows 10/11 64 位（依赖本机已安装的 Microsoft Edge 或 Google Chrome）
- **Python 版本**：推荐 Python 3.12

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

> 本程序直接调用系统已安装的 Edge/Chrome（`channel="msedge"` / `channel="chrome"`），通常无需额外下载 Playwright Chromium 浏览器内核。

## 使用方法

### 1. 启动桌面界面（GUI）

```powershell
.\.venv\Scripts\python.exe wechat_desktop.py
```

在界面中可配置：
- **搜索与筛选**：搜索关键词（逗号/分号分隔）、可选互动下限（留空不限）、发布日期范围、正文 `#标签`、内容包含/排除词、是否尝试读取互动数。
- **输入输出与采集设置**：在线模式 / 本地导入模式、保存目录、每关键词达标目标、最大检查数、最大搜索页、访问间隔、公众号精确名称、指定文章链接以及「仅导出搜索链接」选项。

### 2. 命令行模式（CLI）

对已有 JSON/JSONL 文件进行离线筛选：

```powershell
.\.venv\Scripts\python.exe wechat_desktop.py --filter-file "./原始文章.json" --output "./筛选输出"
```

如需自定义规则，可通过 `--rules rules.json` 传入与 `Rules` 数据类对应的 JSON 配置。

运行环境自检（验证 GUI、Playwright 驱动与本机 Edge）：

```powershell
.\.venv\Scripts\python.exe wechat_desktop.py --self-test "./runtime_check.json"
```

## 输出文件说明

每次运行会在保存目录下自动创建以时间戳命名的独立文件夹，包含：

- `符合条件的文章.csv` / `符合条件的文章.json` / `文章正文汇总.txt`：满足全部筛选条件的文章。
- `全部已读取正文.csv` / `全部已读取正文.txt`：所有成功读取正文的文章（不因互动门槛缺失而丢失）。
- `正文已读取_互动数不全.csv`：已读取正文但公开互动数缺失的降级保存清单。
- `文章归档/<文章ID>.txt` 与 `<文章ID>.html`：单篇离线纯文字阅读归档。
- `文章链接清单.csv` / `文章链接清单.json`：搜索发现或指定的文章链接清单。
- `原始文章.json` / `未达标文章.json` / `筛选条件.json` / `运行统计.json` / `采集错误.json`：完整审计记录与运行统计，其中 `原始文章.json` 可随时重新导入筛选。

## 运行测试

运行离线单元测试与浏览器集成测试：

```powershell
.\.venv\Scripts\python.exe -m unittest test_wechat test_wechat_browser -v
```

## 打包 Windows 单文件 EXE

```powershell
.\build_exe.ps1
```

构建产物位于 `dist/WeChatArticleCollector.exe`。

## 已知限制与合规说明

- 本工具仅面向公开可访问的网页正文，不承诺公众号历史文章全量采集，不调用公众号后台或非公开私有接口。
- 网页端公开阅读量、点赞量与推荐量受微信环境及页面策略影响，可能无法在普通桌面浏览器中获取；未显示数值均保留为空，不保证三项互动数在所有环境下均可读取。
- 正文仅提取页面文字内容，不包含图片 OCR、视频转写及文章评论。
- 请遵守目标平台的服务条款及相关法律法规，合理设置访问间隔，仅用于合法的学习与研究用途。

## 参考致谢

本项目的链接发现、正文解析、互动数解耦与离线归档职责划分参考了开源项目 [wnma3mz/wechat_articles_spider](https://github.com/wnma3mz/wechat_articles_spider)（Apache-2.0 协议），核心代码为独立实现。
