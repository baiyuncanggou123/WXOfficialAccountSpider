$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
& '.\.venv\Scripts\python.exe' -m PyInstaller --noconfirm --clean --onefile --windowed --name WeChatArticleCollector --collect-all playwright wechat_desktop.py
if ($LASTEXITCODE -ne 0) { throw 'WeChat EXE build failed' }
