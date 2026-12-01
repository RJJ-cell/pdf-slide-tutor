# 逐页 · PDF 课件精读与 AI 讲解

一个轻量级本地运行的 PDF 课件阅读、原位双语对照翻译与 AI 逐页讲解工具。所有 PDF 解析、页面渲染与笔记记录均在本机完成，点击讲解或翻译时仅将当前页所需图文发送至你配置的兼容 OpenAI 接口。

---

## 核心特性

- **原位双语对照翻译**：保留图表与页面版式，支持 8 种语言翻译、文字半透明底衬开关以及悬停透视原文；**支持无 API 免费翻译**（可在页面工具栏选择「自动翻译」「AI 翻译」「谷歌翻译」「微软翻译」，未配置 API Key 时自动使用免费的微软/谷歌翻译）。
- **AI 流式讲解与公式排版**：结合页面图像与文字层，按「本页主旨 / 逐点讲解 / 如何理解 / 本页总结 / 自测题（参考答案默认折叠）」结构流式输出；内置本地 KaTeX 渲染行内 `$...$` 与块级 `$$...$$` 公式。
- **局部框选与多轮追问**：可在原文页面拖动框选公式或图表局部区域，附带截图发起追问，支持随时停止生成并保留已生成内容。
- **独立 API 配置弹窗**：点击右上角「API 配置」即可设置 `Base URL` 与 `API Key`（支持**保存在本地，下次直接连接**或**每次需要输入，仅本次运行有效**），点击「连接并读取模型」自动拉取可用模型列表并选择。
- **学习管理与讲义导出**：内置暖纸 / 亮白 / 深色三种主题，支持三栏 / 双栏 / 全屏画布切换、拖拽调宽、PDF 目录书签与缩略图导航、全文搜索、重点星标与随堂笔记；学习记录按 PDF SHA-256 指纹同时保存在本地浏览器 IndexedDB 与 `%LOCALAPPDATA%\PDFSlideTutor\progress\`（服务默认固定本地端口 `28642`），关闭启动窗口后重新打开同一 PDF 即可自动恢复页码、译文、讲解与笔记，并可一键导出 Markdown 复习讲义。

---

## 下载与获取

仓库地址：<https://github.com/RJJ-cell/pdf-slide-tutor>

### 方式一：一键直链下载 ZIP（最简单，无需安装 Git）

- 点击官方直链直接下载最新源码压缩包：[下载 main 分支 ZIP](https://github.com/RJJ-cell/pdf-slide-tutor/archive/refs/heads/main.zip)
- 或在 GitHub 仓库主页点击右上角绿色 **`<> Code`** → **`Download ZIP`**。
- 下载后右键解压到任意文件夹即可。

### 方式二：Windows PowerShell 一行命令下载并解压

不想安装 Git 或打开网页时，可直接在目标文件夹打开 PowerShell 粘贴执行：

```powershell
Invoke-WebRequest https://github.com/RJJ-cell/pdf-slide-tutor/archive/refs/heads/main.zip -OutFile pdf-slide-tutor.zip; Expand-Archive pdf-slide-tutor.zip -DestinationPath . -Force; Remove-Item pdf-slide-tutor.zip
```

解压后进入 `pdf-slide-tutor-main` 目录，双击 `start.bat` 即可启动。

### 方式三：使用 Git 克隆（推荐，方便后续一键更新）

```bash
git clone https://github.com/RJJ-cell/pdf-slide-tutor.git
cd pdf-slide-tutor
```

后续想要拉取最新版本，在项目目录运行 `git pull` 即可；若已安装 GitHub CLI，也可用 `gh repo clone RJJ-cell/pdf-slide-tutor`。

---

## 快速开始

### 方式一：Windows 一键启动（推荐）

1. 确保已安装 **Python 3**。
2. 双击根目录下的 `start.bat`（首次运行会自动创建 `.venv` 并安装 `requirements.txt` 中的依赖）。
3. 浏览器会自动打开；若未自动打开，请复制启动窗口中显示的 `http://127.0.0.1:.../` 地址访问。

> 阅读期间请保留黑色启动窗口，不要直接双击 `index.html`。

### 方式二：命令行启动

```bash
pip install -r requirements.txt
python server.py
```

可选参数：`--port <端口号>` 指定监听端口，`--no-browser` 启动后不自动打开浏览器。

---

## API 配置说明

1. 点击页面右上角的 **「API 配置」** 按钮打开配置弹窗。
2. 填入兼容 OpenAI 接口的 **Base URL**（通常需包含版本路径，例如 `https://api.openai.com/v1`；除 `127.0.0.1` / `localhost` 外要求使用 HTTPS）和 **API Key**。
3. 选择密钥保存方式：
   - **保存在本地（下次启动直接连接）**：配置将保存在 `%LOCALAPPDATA%\PDFSlideTutor\ai.json`，下次启动可直接连接或切换模型，无需重复输入密钥。
   - **每次需要输入（仅本次运行有效，不保存至本地）**：`API Key` 仅保存在当前服务端运行内存中，不会写入磁盘，关闭程序后失效。
4. 点击 **「连接并读取模型」**，读取 `/models` 返回的可用模型列表后，从下拉菜单中选择模型并点击 **「保存配置」**。

> 后端接口不会将明文 `API Key` 返回给前端，配置界面仅展示脱敏提示；可随时点击弹窗左下角「清除已保存密钥」清理密钥。

---

## 快捷键一览

| 快捷键 | 功能 |
| --- | --- |
| `←` / `→` | 上一页 / 下一页 |
| `+` / `-` / `0` | 放大 / 缩小 / 恢复适合宽度 |
| `E` | 讲解本页 |
| `T` | 翻译本页 |
| `C` | 展开或收起译文栏 |
| `S` | 切换本页重点星标 |
| `[` | 打开或收起左侧导航抽屉 |
| `/` | 打开全文检索 |
| `Enter` / `Shift+Enter` | 追问框发送 / 换行 |
| `Esc` | 关闭弹窗或退出框选模式 |
| `?` | 打开快捷键说明 |

---

## 使用边界与说明

- **关于 PDF 与 PPT**：支持最大 60 MB 的 PDF 文件；PPT 请先另存为 PDF 后导入。
- **关于原位译文**：译文是在浏览器侧渲染的并排对照视图，不会改写原 PDF。支持翻译 PDF 文字层，并可对嵌入插图及纯扫描/图像页进行高精度 AI 识图（或 Windows 本地 OCR）原位替换翻译；若需深入理解图表也可使用右侧 AI 读图讲解。
- **关于接口兼容**：优先请求 `/chat/completions`，若服务端返回 404/405/501 会自动回退到 `/responses` 接口；若当前模型不支持图像输入（HTTP 400），在存在文字层时会自动降级为仅文字层讲解。
- **关于数据隐私**：导入、翻页、缓存与笔记均在本机完成；仅在点击「讲解」「追问」或「翻译」时，将当前页所需文字或图像发送至你配置的 AI 接口，请勿上传不宜外传的涉密课件。

---

## 运行测试

运行全部单元测试与 HTTP 接口测试：

```bash
python -m unittest discover -s tests -v
```

> 设置环境变量 `LIVE_AI=1` 会额外运行连接真实 AI 接口的集成测试（可能产生接口计费）。

如已安装 Playwright 与 Edge，还可运行浏览器端回归测试：

```bash
python tests/browser_ai_config.py
python tests/browser_fixes.py
python tests/browser_lecture.py
python tests/browser_reader.py
```
