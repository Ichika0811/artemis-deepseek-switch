# artemis-switch：ARTEMIS 的 DeepSeek 适配开关

把一个全新的上游 [ARTEMIS](https://github.com/google/artemis.git) clone 变成 DeepSeek 适配版，并提供开关在 DeepSeek 与原生 Gemini 之间切换。还没有 clone 的话，工具可以自动从 GitHub 克隆最新版并装好依赖。

![界面截图](docs/screenshot.png)

## 功能

- 部署（`deploy`）：从 GitHub 克隆最新上游，并用 `uv sync` 装依赖
- 适配（`apply`）：一次性打代码补丁
- 切换后端（`mode`）：在 DeepSeek 和原生 Gemini 之间切换
- 校验（`verify`）：检查安装和配置是否可用
- 还原（`revert`）：恢复源码补丁（`.artemis-switch/backup/`）与配置模板（`.artemis-switch/config-backup/`），并删除 `mode.txt` / `deepseek-model.txt` 状态文件；不清除 `.env` 中已写入的密钥/DeepSeek 配置，`mode deepseek` 追加到 `.env.example` 的 DeepSeek 块也不会还原，备份目录仍保留
- 密钥写入 `.env`：GUI ②「保存」或 CLI `set-key`，只写本机，值经 stdin 传递
- 选择 API 协议（DSH 风格 `api` 选项）：GUI ② 的 DEEPSEEK_API_PROTOCOL 下拉或 CLI `set-protocol`，支持 `openai-completions`（默认）、`anthropic-messages`（Claude API）、`openai-responses`；不同协议按各自 SDK 约定处理 base URL、请求头与模型发现
- 自定义 DeepSeek 接口地址：GUI ② 或 CLI `set-base-url`，适配各类中转站和自建网关；只做机械的输入清理（去首尾空白/引号、补协议头、去端点后缀；Anthropic 协议再去结尾 `/v1`），不猜路径；`fetch-models` 与 `verify` 按配置地址请求，失败时提示核对，不会改写地址
- 自动获取模型名：GUI ②「获取模型」或 CLI `fetch-models`，按协议请求模型列表（OpenAI 协议 `<地址>/models`，Anthropic 协议 `<root>/v1/models`），按 New API `supported_endpoint_types` 主类型（列表第一项）过滤图片、视频、向量等非对话模型后自动推荐（OpenAI 推 DeepSeek，Anthropic 推 Claude Sonnet）；选择写入 `.artemis-switch/deepseek-model.txt`，`mode deepseek` 时更新两份配置并保持
- 导入 New API 连接 JSON：在 GUI 密钥框粘贴 `newapi_channel_conn`，或 CLI `import-connection`，自动拆出地址和密钥（OpenAI 协议下非官方默认的裸域名补 `/v1`；Anthropic 协议保持 API 根）

几点约定：

- 密钥不会打印、不进日志（有两重过滤）、不进命令行参数；DeepSeek 密钥只会在访问已配置接口时发往 `DEEPSEEK_BASE_URL`（OpenAI 协议用 `Authorization: Bearer`，Anthropic 协议用 `x-api-key`；获取模型、真实校验或 ARTEMIS 运行时），本工具不向其他地方发送。
- 交互输入不回显；保存后清空输入框，并清理剪贴板。
- 部署只接受空目录或新路径，不会覆盖已有的 ARTEMIS clone 或无关文件。
- 部署和适配是两个独立动作，部署完成后不会自动打补丁或切到 DeepSeek。
- 本工具不替代 ARTEMIS，只负责它的部署、适配和开关。

## 首次运行：需要哪些基础环境

先看你要用哪种方式运行（Windows 10/11 64 位）：

| 使用方式 | 必须自己安装 | 不需要安装 |
|---|---|---|
| 双击 `Artemis-Switch.exe`（推荐普通用户） | **Git**（「部署 ARTEMIS…」「一键适配 / apply」「还原 / revert」都需要）；**uv**（仅「部署 ARTEMIS…」需要，部署时用 `uv sync` 安装 ARTEMIS 依赖） | **Python、PySide6、PyInstaller**（exe 自带运行时和界面库；`verify` 使用目标目录已有的 `.venv`） |
| 命令行：`python switch.py ...` | **Python 3.10+**；**Git**（`deploy`/`apply`/`revert` 需要）；**uv**（仅 `deploy` 时需要） | PySide6、PyInstaller（`switch.py` 只用标准库） |
| 源码运行图形界面：`python switch_gui.py` | **Python 3.10+**；**PySide6**（`pip install -r requirements.txt`）；**Git**（部署/适配/还原需要）；**uv**（仅 `deploy` 时需要） | PyInstaller（除非自行打包 exe） |
| 自行打包 exe：`python build_exe.py` | Python 3.10+；`PySide6` + `PyInstaller`（都在 `requirements.txt` 里）；使用部署时需要 Git + uv，使用适配/还原时需要 Git | - |

### 使用「部署 ARTEMIS」功能前必须装好 Git 和 uv（exe 用户同样如此）

「部署 ARTEMIS…」是 exe 里的基础功能之一，但它不是纯 exe 内部完成的：后台会调用本机的 `git` 克隆上游仓库，再调用 `uv` 执行 `uv sync` 安装 ARTEMIS 的 Python 依赖。因此**无论用 exe 还是源码，第一次使用部署功能前都要自己装好 Git 和 uv，并确保它们在 PATH 中**：

- **Git**：`deploy` 用 `git clone` 拉取 ARTEMIS；`apply`（一键适配）用 `git apply` 打补丁；`revert`（还原）恢复备份，当前实现也要求 PATH 里有 Git。部署出来的目录本身就是一个 git 仓库。
- **uv**：只有 `deploy` 需要；它把 **ARTEMIS 的依赖**装进 `<ARTEMIS 目录>\.venv`，不需要你手动 `pip install` ARTEMIS 那一堆包。
- 安装完成后要**重新打开终端**（以及**重启 `Artemis-Switch.exe`**），让新的 PATH 生效；验证方法：在终端执行 `git --version`、`uv --version` 都能输出版本号。
- 部署还需要网络能访问 GitHub（公司/受限网络按需开 VPN 或配代理）。
- 如果已有 ARTEMIS 目录、**且它的 `.venv` 依赖已装好**、不点「部署 ARTEMIS…」，则不需要 `uv`；否则先在该目录执行 `uv sync`（需要 uv 或自行准备可用的 Python 环境）。`git` 只在「一键适配 / 还原」时需要，只切换模式、填 key、获取模型、校验不需要。

快速对照：只用 exe + 已有 ARTEMIS（`.venv` 已就绪）→ 什么都不用装；用 exe 部署 → 装 Git + uv 后重启 exe；用 exe 一键适配/还原 → 装 Git；源码跑 GUI → 装 Python + PySide6 + Git（部署再加 uv）；自行打包 exe → Python + PySide6 + PyInstaller（部署/适配再加 Git/uv）。

要点说明：

- **Python 要自己装吗？** 从源码运行、跑测试或自行打包时需要，装 **Python 3.10 及以上**（推荐 3.12/3.13）。直接用 Release 里打包好的 `Artemis-Switch.exe` 时**不需要**系统 Python 来运行工具本身；但目标 ARTEMIS 目录的 `.venv` 仍需已由 `uv sync` 装好（exe 不自带 ARTEMIS 的依赖）：`verify` 会优先用 `<目标目录>\.venv` 的 Python，找不到时才回退到 PATH 里的 `python`。`switch.py` 命令行工具只用标准库，不需要 `pip install` 任何包。
- **uv 要自己装吗？** 只有点「部署 ARTEMIS…」（CLI `deploy`）时需要，**exe 用户也一样**。它负责在克隆上游 ARTEMIS 后执行 `uv sync`；已有 ARTEMIS 目录且 `.venv` 依赖已装好时，适配、切换、校验都不需要 `uv`；若 `.venv` 还没装好，需先 `uv sync`（因此仍需要 uv 或自行准备 Python 环境）。
- **PySide6 要自己装吗？** 从源码运行 GUI（`python switch_gui.py`）、GUI/截图测试与开发脚本、以及**自行打包 exe** 时需要，已写在 `requirements.txt`；用现成 exe 不需要。`PyQt5` 也可替代源码运行 GUI（代码会自动探测）；`PyQt6` 未完整适配（界面使用的枚举写法不兼容），测试和打包固定使用 `PySide6`。
- **Git 要自己装吗？** 需要，**exe 用户使用部署/适配/还原功能时也一样**：`deploy` 用 `git clone`；`apply` 用 `git apply` 打补丁；`revert` 恢复备份（当前实现也要求 PATH 里有 Git）。目标 ARTEMIS 目录本身不要求是 git 仓库（`deploy` 克隆出来的会是一个 git 仓库）；只有维护者命令 `gen-patches` 要求目标是 git 仓库。只切模式（`mode`）、填 key、获取模型、校验不需要 `git`。
- **目标 ARTEMIS 的 Python 环境**：由上游的 `pyproject.toml` + `uv sync` 管理，装在该目录的 `.venv` 里；`switch.py verify` 会自动找 `<目标目录>\.venv` 的 Python 执行校验（找不到时回退 PATH 的 `python`）。
- **网络**：`deploy` 需要能访问 GitHub（公司/受限网络需开 VPN 或配好代理）；随后的 `uv sync` 需要访问 PyPI（或你配置的镜像/代理），没有系统 Python 时 uv 还可能下载托管 Python，同样需要网络。`fetch-models`（GUI「获取模型」）和 `verify` 需要能访问你填写的 API 地址（DeepSeek 官方 `https://api.deepseek.com`，或公司内网网关）。
- **目标侧前提**：一份上游 [ARTEMIS](https://github.com/google/artemis.git) 的源码目录（可以用 `deploy` 新建，也可以用已有 clone/解压的源码树），依赖已通过 `uv sync` 装好。目标不需要是 git 仓库；`apply`/`revert` 靠 `.artemis-switch/backup/` 的文件备份恢复。

### 安装步骤（Windows，按需执行）

1. **安装 Python 3.10+**（源码运行 CLI/GUI 或自行打包时需要；只用 exe 可跳过）
   - 官网下载 <https://www.python.org/downloads/windows/>，安装时勾选 **Add python.exe to PATH**；或使用 winget：
     ```powershell
     winget install -e --id Python.Python.3.12
     ```
   - 重新打开终端验证：`python --version`（若系统没有 `python` 命令，可试 `py -3 --version`）。
2. **安装本工具的 Python 包**（只有源码运行 GUI / 跑测试 / 打包 exe 时需要；只用 exe 或 CLI 可跳过；先按下一节「获取与启动」克隆/取得仓库并进入仓库目录再执行）
   ```powershell
   python -m pip install -U pip
   python -m pip install -r requirements.txt
   ```
   只安装 `PySide6`（GUI）与 `PyInstaller`（打包 exe）；`switch.py` 命令行不依赖它们。
3. **安装 Git**（部署、适配、还原时需要；exe 用户使用这些功能也需要）
   - 二选一安装：
     - winget（Windows 10/11 通常自带；推荐）：
       ```powershell
       winget install -e --id Git.Git
       ```
     - 官网安装包：到 <https://git-scm.com/download/win> 下载 64 位安装程序运行，一路按默认选项安装；在「Adjusting your PATH environment」页确认选中把 Git 加入 PATH 的选项（默认的「Git from the command line and also from 3rd-party software」即可）。
   - 安装完成后**重新打开一个终端**（PowerShell 或命令提示符；已经开着的终端不会自动读到新的 PATH），执行：
     ```powershell
     git --version
     ```
     能输出版本号（如 `git version 2.x.x.windows.1`）即安装成功。
   - 如果提示「`git` 不是内部或外部命令」：先关闭并重新打开终端再试；仍然不行就重新运行安装程序，确认 PATH 选项已勾选；或查看 Git 的安装位置（系统级安装默认在 `C:\Program Files\Git\cmd\git.exe`，用户级安装可能在 `%LOCALAPPDATA%\Programs\Git\cmd\git.exe`），把对应的 `cmd` 目录加入环境变量 `Path` 后重开终端。
   - Git 只在「部署 ARTEMIS…」（`deploy`）、「一键适配」（`apply`）和「还原」（`revert`）时需要；只切模式、填 key、获取模型、校验不需要。
4. **安装 uv**（只有「部署 ARTEMIS…」/ `deploy` 需要；exe 用户部署新 ARTEMIS 时同样依赖它）
   - 二选一安装（uv 是独立的单文件二进制，**不需要先装 Python**）：
     - 官方 PowerShell 脚本：
       ```powershell
       powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
       ```
     - winget：
       ```powershell
       winget install -e --id astral-sh.uv
       ```
     - 其他方式与说明见 <https://docs.astral.sh/uv/getting-started/installation/>。
   - 安装完成后**重新打开终端**，执行：
     ```powershell
     uv --version
     ```
     能输出版本号（如 `uv 0.x.x`）即安装成功。用官方脚本安装时 uv 默认装到 `%USERPROFILE%\.local\bin`，脚本会自动把它加入 PATH；若仍提示找不到 `uv`，检查该目录是否在 PATH 中。
   - 部署时 uv 会在克隆出来的 ARTEMIS 目录里执行 `uv sync`：自动创建该目录的 `.venv` 并安装 ARTEMIS 的全部依赖；本机没有合适的 Python 时，uv 会**自动下载自己托管的 Python**（同样需要网络）。因此不需要另外为 ARTEMIS 准备 Python，也不用手动 `pip install`。
   - 不点「部署 ARTEMIS…」时（已有 ARTEMIS 且 `.venv` 依赖已装好）不需要 uv；只切模式、填 key、获取模型、校验都不需要。
5. **装完后的共同注意**
   - 安装 Git / uv 后要**重启 `Artemis-Switch.exe`**（并重新打开终端），新的 PATH 才会生效；否则「部署 ARTEMIS…」可能仍报找不到 `git` 或 `uv`。
   - 「部署 ARTEMIS…」（`deploy`）默认从 <https://github.com/google/artemis.git> 克隆 `main` 分支（先用 `git ls-remote` 探测连通性，再 `git clone --depth 1 --branch main`），随后在目标目录执行 `uv sync`。整个过程需要能访问 **GitHub** 和 **PyPI**（以及 uv 下载托管 Python 的地址）；公司或受限网络请按需开 VPN 或配置代理。
   - 无法直连时，可按 git / uv 官方文档配置代理或镜像，例如设置环境变量 `HTTPS_PROXY` 走代理，或按 uv 文档用 `UV_DEFAULT_INDEX` 等变量指向 PyPI 镜像；git 也可用 `git config --global http.proxy ...` 配置代理。具体写法以 git、uv 文档和公司网络要求为准。

**最短部署流程（新 Windows 10/11 电脑）**

```text
安装 Git 和 uv → 重开终端，git --version 与 uv --version 都通过 → 启动 Artemis-Switch.exe
→ 选一个空目录，点「部署 ARTEMIS…」→ 等待 git clone 与 uv sync 完成 → 点「一键适配」
```

- 如果 `Artemis-Switch.exe` 之前已经打开，先关闭再启动，让它读到新装的 Git / uv。
- 部署阶段会克隆上游并执行 `uv sync`，首次需要联网下载依赖（以及 uv 托管的 Python），可能要几分钟；完成后按「方式 A」填好 DeepSeek key 并「校验配置」即可。

## 获取与启动

**方式一：用打包好的 exe（不需要 Python）**

从 GitHub Releases 下载 `Artemis-Switch.exe`，双击运行即可（本地打包则运行 `python build_exe.py` 生成的 `dist\Artemis-Switch.exe`）。exe 已包含 Python 运行时与 PySide6，不需要安装本文上面的第 1、2 步；使用「部署 ARTEMIS…」时仍需按上一节装好 **Git 和 uv**，使用「一键适配 / 还原」时仍需 Git。

**方式二：从源码运行**

```powershell
git clone https://github.com/Ichika0811/artemis-deepseek-switch.git
cd artemis-deepseek-switch
python -m pip install -r requirements.txt   # 仅源码运行 GUI / 测试 / 打包需要；CLI 可跳过
python switch_gui.py                        # 图形界面
python switch.py --help                     # 命令行（只用标准库）
python build_exe.py                         # 可选：自行打包 dist\Artemis-Switch.exe
```

---

## 怎么用

### 方式 A：图形界面



1. 双击 `dist\Artemis-Switch.exe`（或运行 `python switch_gui.py`）。
2. 还没有 ARTEMIS 的话，点「部署 ARTEMIS…」，选一个空文件夹（可以在选择窗口里新建）。工具会从 GitHub 克隆最新版并用 `uv sync` 装依赖，需要本机已安装 Git 和 uv（见「首次运行：需要哪些基础环境」），并且能访问 GitHub（VPN 或网络），可能要几分钟；部署完成后目录会自动填入。已有 clone 则点「浏览…」选到它的根目录，路径会被记住，下次自动带出。
3. 点「一键适配（补丁 + 切 DeepSeek）」，等效于 CLI 的 `apply` 加 `mode deepseek`。
4. 在 ② 密钥与接口地址 卡片粘贴 DeepSeek key（输入框全程掩码，可以勾「显示」核对），点「保存」。密钥只写入本机 `<目标目录>\.env`，保存后输入框立即清空，剪贴板里的密钥副本也会自动清除。
   - 用的是 New API 中转站的话，可以把连接 JSON（`{"_type":"newapi_channel_conn","key":"sk-…","url":"https://…"}`）直接粘贴到密钥框保存，工具会自动拆出地址和密钥；`url` 按 `.env` 中当前保存的协议清理（OpenAI 协议下非官方默认的裸域名补 `/v1`，已有路径不补；Anthropic 协议下保持 API 根、`/v1` 会被去掉），所以改过协议下拉后要先点协议行的「保存」再粘贴导入；详细规则见下文 `import-connection`。
   - DEEPSEEK_API_PROTOCOL 下拉选择协议（`OpenAI Chat Completions` / `Anthropic Messages (Claude API)` / `OpenAI Responses`），点本行「保存」调用 `set-protocol`：会按新协议规范化现有 base URL（当 base 还是默认地址 `https://api.deepseek.com` 时自动切换为 `https://api.deepseek.com/anthropic`，反之亦然；自定义 `/v1` 地址切到 Anthropic 协议时会去掉结尾 `/v1`）。协议决定 base URL 约定与请求策略：
     - OpenAI Chat Completions：base 含版本前缀（常见 `/v1`），SDK 拼 `/chat/completions`
     - Anthropic Messages：base 是 API 根、**不带 `/v1`**，SDK 拼 `/v1/messages`（DSH / Claude Code 的写法）；模型列表请求 `<root>/v1/models` 并带 `x-api-key` / `anthropic-version`
     - OpenAI Responses：base 含 `/v1`，SDK 拼 `/responses`
   - DEEPSEEK_BASE_URL 按所选协议和服务商文档填写后保存。工具不猜路径，只做输入清理：去首尾空白和引号，缺协议头时自动补（本机地址补 `http://`，其余 `https://`），去结尾 `/` 和误粘贴的端点后缀（`/chat/completions`、`/responses`、`/messages`、`/models`）；`anthropic-messages` 协议还会去掉结尾 `/v1`；OpenAI 协议下 Anthropic Messages 根地址（`…/anthropic` 或 `api.anthropic.com`）会被拒绝并提示，`anthropic-messages` 协议下则允许。中间含空白的地址报错；OpenAI 协议下的非官方裸域名照填保存并打印 NOTE。地址填错时「获取模型」或「校验配置」会报错提示。留空保存恢复所选协议的默认地址，同时清除自定义模型名。
   - DEEPSEEK_MODEL 行显示当前模型名，可以手动填好点「保存」，也可以点「获取模型」：工具用表单里当前的协议、接口地址（按协议清理规则处理）和密钥（未保存的草稿也可用，地址留空时用已保存地址）获取模型列表，弹出可搜索的模型选择器并默认选中推荐项（OpenAI 协议优先 `deepseek-flash` 等 DeepSeek 模型；Anthropic 协议优先 Claude Sonnet），确认后调用 `set-model` 保存（deepseek 模式下同时写入两份配置）。探测本身不会把协议、地址或密钥写回 `.env`，要另点对应行的「保存」。失败不影响手动填写模型名；请求需要本机能访问该接口地址，超时 15 秒。
5. 点「校验配置」（「含真实调用」默认已勾选，会做约 12 秒的联网校验；不勾则跳过第 5 项），全部 PASS 就可以开始用 ARTEMIS 了。「获取模型」直接使用表单里当前的协议、地址和密钥草稿（无需先保存），但探测结果不会写回 `.env`；点「校验配置」前需要先把协议、地址、密钥分别点对应行的「保存」写入 `.env`（校验读的是已保存配置）。

界面顶部有模式徽章（DeepSeek / 原生 Gemini / 未适配，自动检测），目录卡片会实时显示两个 key 是否已填。按钮操作都在进程内调用 `switch.py` 的逻辑并实时滚动输出（「获取模型」在后台线程直接调用同一套请求与解析函数），所以 GUI 和 CLI 规则一致；密钥值不会显示，日志里只记录长度。

| 按钮/操作 | 等价命令 | 何时用 |
|---|---|---|
| 部署 ARTEMIS…（① 卡片） | `deploy --target <空目录>` | 还没有 ARTEMIS 时（克隆最新版 + 装依赖；不自动适配） |
| 一键适配（补丁 + 切 DeepSeek） | `apply` + `mode deepseek` | 第一次接入 |
| 切换 DeepSeek / 切换原生 Gemini | `mode deepseek` / `mode native` | 日常换后端 |
| ② 密钥卡片「保存」 | `set-key deepseek\|google`（值走 stdin；粘贴 New API JSON 时走 `import-connection`） | 填/换 key |
| ② DEEPSEEK_API_PROTOCOL「保存」 | `set-protocol deepseek <protocol>` | 切换请求协议（OpenAI Chat Completions / Anthropic Messages / OpenAI Responses） |
| ② DEEPSEEK_BASE_URL「保存」 | `set-base-url deepseek --protocol <protocol> --url <url>`（与当前下拉的协议一起保存；空或默认值时不传 `--url`） | 中转站/自建网关时；留空恢复默认并清除自定义模型名 |
| ② DEEPSEEK_MODEL「保存」 | `set-model deepseek --model <id>`（空或默认值时不传 `--model`，恢复默认） | 手动填写模型名/恢复默认 `deepseek-flash` |
| ②「获取模型」 | 探测同 `fetch-models deepseek`（可用表单草稿），确认后调用 `set-model deepseek --model <id>` | 中转站的模型名与模板不同时（用当前表单地址/密钥探测，可搜索选择；探测不改 `.env` 地址，需另点「保存」；探测失败可手填） |
| 校验配置 | `verify`（勾选即含真实调用） | 装完/换 key 后 |
| 查看状态 | `status` | 确认当前模式 |
| 还原（撤销全部改动） | `revert`（有确认弹窗；实际只还原源码补丁与配置，不清 `.env`，`.env.example` 不还原） | 想回到补丁前 |

### 方式 B：命令行



```powershell
# 1. 获取代码(二选一):
#    a) 让工具部署最新版到空目录(自动 uv sync;需 Git + uv + VPN/网络):
python ..\artemis-deepseek-switch\switch.py deploy --target D:\artemis
cd D:\artemis
#    b) 自己 clone(或使用已有 clone),并装好依赖:
# git clone https://github.com/google/artemis.git
# cd artemis
# uv sync

# 2. 一次性打补丁(14 个文件,每个改动前自动备份到 .artemis-switch/backup/)
python ..\artemis-deepseek-switch\switch.py apply --target .

# 3. 切到 DeepSeek(写入配置模板,并在 .env 里补 DEEPSEEK 三行占位: API_KEY / BASE_URL / API_PROTOCOL)
python ..\artemis-deepseek-switch\switch.py mode --target . deepseek

# 4. 配置 key / 接口地址 / 模型名(按需选择;key 必填):
#    a) 手工编辑 .env:DEEPSEEK_API_KEY=<你的 DeepSeek key 或网关 key>
#    b) 用工具写入(值走 stdin:粘贴后回车,不回显、不进命令行历史):
#       python ..\artemis-deepseek-switch\switch.py set-key deepseek --target .
#    c) 中转站/自建网关?按服务商文档设置接口地址(OpenAI 兼容根地址,常见为 https://域名/v1;
#       先选协议(默认 openai-completions;可选 anthropic-messages / openai-responses):
#       python ..\artemis-deepseek-switch\switch.py set-protocol deepseek anthropic-messages --target .
#       或 set-base-url 同时带 --protocol(按该协议清理地址:Anthropic 协议 base 是 API 根、不带 /v1):
#       python ..\artemis-deepseek-switch\switch.py set-base-url deepseek --protocol anthropic-messages --url https://api.deepseek.com/anthropic --target .
#       或直接粘贴 New API 连接 JSON(值走 stdin,不回显;自动写地址+密钥;
#       url 按 .env 当前已保存的协议清理——OpenAI 协议下非官方默认裸域名补 /v1,已有路径不补;Anthropic 协议保持 API 根):
#       python ..\artemis-deepseek-switch\switch.py import-connection --target .
#    d) 自动获取网关模型名(按当前协议请求模型列表: OpenAI 协议 <base>/models, Anthropic 协议 <root>/v1/models?limit=1000; 需要能访问该地址;
#       省略 --model 自动推荐,也可 --model <id> 指定;名字会记住,mode 切回 deepseek 时套用):
#       python ..\artemis-deepseek-switch\switch.py fetch-models deepseek --target .

# 5. 验证(配置解析 → 密钥解析 → 客户端构造 → 真实调用)
python ..\artemis-deepseek-switch\switch.py verify --target .
```



```powershell
python ..\artemis-deepseek-switch\switch.py mode --target . native    # 切回原生 Gemini(需 GOOGLE_API_KEY)
python ..\artemis-deepseek-switch\switch.py mode --target . deepseek  # 切回 DeepSeek
python ..\artemis-deepseek-switch\switch.py status --target .         # 查看当前状态
```

### 命令速查

| 命令 | 作用 | 何时用 | 备注 |
|---|---|---|---|
| `deploy --target <空目录>` | 克隆最新上游 + `uv sync` 装依赖 | 第一次部署 | 默认 `--repo https://github.com/google/artemis.git`、`--ref main`（浅克隆 `--depth 1`）；只接受空目录/新路径；`--repo` 换上游、`--ref` 选分支/标签名（不接受 commit hash）、`--no-sync` 只克隆；超时：探测 30s / 克隆 600s / `uv sync` 900s；不自动适配 |
| `apply --target <dir>` | 打 14 个代码补丁（可重复运行；补丁更新时自动刷新已打补丁的文件，旧文件保留在 `.artemis-switch/refresh-backup/`） | 每个 clone 首次适配；升级工具后重跑 | 全部是 provider 无关增强，原生模式同样安全 |
| `mode --target <dir> deepseek\|native` | 重写两份 `artemis.jsonc`；deepseek 模式下补 `.env` 占位（及存在的 `.env.example`），并套用已保存的模型名 | 日常开关 | 瞬时、可逆、不碰源码；native 模式不动 `.env` |
| `set-key --target <dir> deepseek\|google` | 把 key 写入 `<dir>/.env`（替换或追加对应行） | 不想手编 .env 时 | 值从 stdin 读；控制台交互输入无回显，不进日志、不进命令行参数 |
| `set-protocol deepseek <protocol> --target <dir>` | 选择 API 协议（写入 `.env` 的 `DEEPSEEK_API_PROTOCOL`：`openai-completions` / `anthropic-messages` / `openai-responses`） | 切换请求协议时 | 同时按新协议规范化 `DEEPSEEK_BASE_URL`：官方默认地址自动切换（`https://api.deepseek.com` ↔ `https://api.deepseek.com/anthropic`）；自定义 `/v1` 地址切到 Anthropic 协议会去掉 `/v1`；不兼容的地址会报错并提示用 `set-base-url --protocol ... --url ...`。模型名保持不变，日志提示重新获取/设置模型 |
| `set-base-url deepseek --url <url> [--protocol <protocol>] --target <dir>` | 自定义 DeepSeek 接口地址（写入 `<dir>/.env` 的 `DEEPSEEK_BASE_URL`；带 `--protocol` 时同时保存协议；原地替换或追加，其余行不动；不联网） | 中转站/自建网关 | 地址约定随协议：OpenAI 协议（completions / responses）base 含版本前缀（常见 `/v1`），Anthropic Messages base 为 API 根、不带 `/v1`。只做机械清理：去首尾空白/引号、补协议头、去结尾 `/` 和 `/chat/completions`、`/responses`、`/messages`、`/models` 后缀；Anthropic 协议再去结尾 `/v1`；OpenAI 协议拒绝 Anthropic 根地址，Anthropic 协议允许。不猜路径；省略或留空 `--url` 恢复所选协议的默认地址，同时清除自定义模型名（deepseek 模式下恢复 `deepseek-flash`） |
| `import-connection --target <dir>` | 从 stdin 粘贴 New API `newapi_channel_conn` JSON，解析 `key`+`url` 写入 `.env` | New API 中转站的「复制连接信息」 | `url` 按当前保存的协议清理；OpenAI 协议下非官方默认裸域名补 `/v1`（New API 约定，唯一自动补 `/v1` 的入口）；Anthropic 协议下保持 API 根（`/v1` 会被去掉）。密钥不回显、不打印 |
| `fetch-models deepseek --target <dir>` | 按当前协议获取模型列表：OpenAI 协议请求 `<base>/models`（Bearer）；`anthropic-messages` 请求 `<root>/v1/models?limit=1000`（`x-api-key` + `anthropic-version`）。15 秒超时，不换路径、不改写地址；过滤模型后自动推荐或按 `--model` 选中，写入 `.artemis-switch/deepseek-model.txt` | 中转站/自建网关 | 省略 `--model` 时：OpenAI 协议按 DeepSeek 规则推荐 `deepseek-flash` 等；Anthropic 协议推荐 Claude（优先 Sonnet，其次 Opus / Haiku）；`--model <id>` 不区分大小写，未知 ID 报错；deepseek 模式更新两份配置；错误提示核对地址/协议/key |
| `set-model deepseek --model <id> --target <dir>` | 离线设置模型名（写入 `.artemis-switch/deepseek-model.txt`；deepseek 模式下同时更新两份配置） | 已知模型名/不用联网时 | 省略或空 `--model` 恢复模板默认 `deepseek-flash` 并清掉已保存模型；native 模式下只记录，切回 deepseek 时套用 |
| `status --target <dir>` | 显示当前模式、补丁状态、key 是否已填 | 随时 | 显示 EMPTY 说明 key 未填 |
| `verify --target <dir>` | 跑 5 项真实校验（见下；`--no-live` 跳过第 5 项） | 装完/换 key 后 | 默认优先 `<dir>/.venv` 的 python |
| `revert --target <dir>` | 还原源码补丁与配置模板到打补丁前 | 放弃适配时 | 源码从 `.artemis-switch/backup/` 恢复，配置从 `.artemis-switch/config-backup/` 恢复；不会清除 `.env` 里已写入的密钥/DeepSeek 配置，也不会还原 `.env.example` 追加的 DeepSeek 块，备份目录仍保留 |
| `gen-patches --repo <dir>` | 从已适配仓库重新生成 patches/ 与 templates/ | 维护者 | 见下文「维护」 |
| `version` | 显示工具版本号（如 `artemis-switch 1.1.3`） | 报障/确认版本时 | 与 exe 属性里的文件版本一致（同一来源） |

`verify` 在 deepseek 模式下检查 5 项（`--no-live` 跳过第 5 项），原生模式下只检查配置和 GOOGLE 凭据：

1. 一等 `deepseek` provider 枚举能解析；
2. 当前配置用的是 deepseek；
3. `DEEPSEEK_API_KEY` 能从 `.env` 解析到（只显示长度，不打印值）；
4. 按 `DEEPSEEK_API_PROTOCOL` 通过一等分支构造客户端：OpenAI 协议为 `ChatOpenAI`（completions 或 responses），`anthropic-messages` 为 `ChatAnthropic`（传 `base_url`）；核对客户端 base_url 与 `DEEPSEEK_BASE_URL` 一致（比较时忽略结尾 `/`）；
5. 对当前 base_url 发一次真实补全（OpenAI 协议由 SDK 拼 `/chat/completions` 或 `/responses`，Anthropic 协议拼 `/v1/messages`）并核对回复以 `ARTEMIS-DEEPSEEK-OK` 开头；单次调用最长 90 秒（兼容 Python 3.10 的 `asyncio.TimeoutError`）。

原生模式检查配置里的 provider 为 google，并显示 `GOOGLE_API_KEY` 是否已填（为空只警告，不判失败）。

常用附加参数：`verify --python <路径>` 指定目标解释器（默认优先 `<target>/.venv`）；`verify --no-live` 跳过真实调用（离线环境）。

`verify` 不探测 `/models`，也不自动校准或改写 `.env`；自定义地址在第 5 项失败时按协议给出提示（超时提示检查网络，官方默认地址失败不追加额外提示）：`anthropic-messages` 说明 base URL 是 API 根、不带 `/v1`（SDK 自己拼 `/v1/messages`，DeepSeek 官方为 `https://api.deepseek.com/anthropic`）；OpenAI 协议下，以 `/v1` 结尾的地址会提示核对 API key/模型并确认地址是否应为其他前缀，不以 `/v1` 结尾的地址会提醒 base 要含服务商文档里的 API 根路径（常见 `/v1`）、不能照搬 Claude Code / DSH `anthropic-messages` 的不带 `/v1` 地址，以及部分中转站对错误路径会返回 HTTP 200 + HTML。`switch.py verify` 整体最长等待 180 秒，超时会终止并提示重试或改用 `--no-live`；未设置 mode（未执行 apply/mode）时以退出码 2 结束。

---

## 工作原理：三层设计

`deploy` 是可选的前置步骤，负责拉取上游代码和装依赖；之后的适配分三层，部署不会自动打补丁或切换后端。

| 层 | 操作 | 时机 |
|---|---|---|
| 代码补丁（14 个文件） | `apply` | 一次性。全部是 provider 无关的增强：一等 `deepseek` provider、辅助节点的 universal LLM 工厂、DeepSeek 消息消毒器（修复 400）、跟随配置的 judge、traces/steps 查询索引（修复长会话 summary 超时）。原生模式下同样安全 |
| 配置开关（2 个 jsonc） | `mode deepseek\|native` | 日常开关。重写 `config/artemis.jsonc` 和 `artemis/resources/config/artemis.jsonc`（deepseek 时补 `.env` 占位、更新 `.env.example` 并套用已保存的模型名），瞬时完成、可逆、不碰源码 |
| 密钥 | GUI ② 保存 / CLI `set-key` / `import-connection` / 手工编辑 `.env` | 只写入本机 `<target>/.env`，不打印、不进日志、不进命令行参数（值经 stdin 传递）；DeepSeek 密钥只在访问已配置接口时发往 `DEEPSEEK_BASE_URL`（OpenAI 协议用 `Authorization: Bearer`，Anthropic 协议用 `x-api-key`），不向其他地方发送 |

开关是配置级的：切回 native 后，已经打过的补丁继续留在源码里，配上 `GOOGLE_API_KEY` 就能跑原生 Gemini。

## 目录结构

```
artemis-deepseek-switch/
├── switch.py          # 主 CLI(纯标准库,无第三方依赖)
├── switch_gui.py      # 桌面 UI(Qt:PySide6 → PyQt5 自动选)
├── verify.py          # 真实端到端校验(在目标环境内运行)
├── requirements.txt   # 源码运行 GUI / 测试 / 打包 exe 所需的 Python 包(PySide6、PyInstaller)
├── build_exe.py       # PyInstaller 打包脚本(动态生成 exe 版本资源)
├── app.ico            # 应用图标
├── patches/           # 对上游基线的 14 个 unified diff(git apply 格式)
├── templates/         # native/deepseek 两套配置模板 + env 示例
├── tests/             # 回归测试(部署 / 补丁刷新 / 地址与模型 / 界面与 GUI / 截图校验)
├── dev/               # 开发辅助(图标生成、离屏截图)
├── docs/              # 文档图片
├── LICENSE            # Apache-2.0
└── README.md
```

## 常见问题

- **部署时报「无法连接 GitHub」**：工具会先探测上游连通性再克隆。报这个错说明 VPN 或网络不通，或者代理没生效；git 会自动使用系统/git 的代理配置，开好 VPN 后重试即可。也可以用 `--repo <其他 git 地址>` 指向镜像或内网仓库。

- **用 DeepSeek 官方 API 点「获取模型」失败**：
  - 先确认 **DEEPSEEK_BASE_URL 填的是 API 地址** `https://api.deepseek.com`（或 `https://api.deepseek.com/v1`），不是官网首页 `https://www.deepseek.com` 或控制台 `https://platform.deepseek.com`——后两者返回的是网页 HTML（`platform.deepseek.com` 通常报「返回的不是 JSON / HTML 页面」，`www.deepseek.com` 可能返回 `HTTP 404` + HTML）。
  - 确认 **DEEPSEEK_API_PROTOCOL 选的是 `OpenAI Chat Completions`（默认）**。如果选成了 `Anthropic Messages`（且 base 仍是默认的 `https://api.deepseek.com` 时会自动变为 `https://api.deepseek.com/anthropic`），DeepSeek 官方 Anthropic 接口不提供 `/v1/models` 模型列表（实测返回 404），这种协议下无法自动获取模型，不是配置错误；请切回 `OpenAI Chat Completions` 并点协议行「保存」后重试，或直接手动填写模型名 `deepseek-flash`。若返回的是 `401/403`，则仍先检查 API key，而不是协议限制。
  - 官方 OpenAI 协议下的模型列表返回 `deepseek-flash` 与 `deepseek-v4-pro`，推荐项为 `deepseek-flash`。若仍失败，根据提示核对：`HTTP 401/403` 检查 API key 是否复制完整或已失效；超时 / 无法连接检查本机能否访问 `api.deepseek.com`（VPN、代理、DNS）。CLI 对应操作（`--target` 必填，按实际目录填写）：`python switch.py set-protocol deepseek openai-completions --target <dir>` → `python switch.py fetch-models deepseek --target <dir>`；如果之前把 base 改成了非官方地址，再运行 `python switch.py set-base-url deepseek --url https://api.deepseek.com --target <dir>`（官方默认地址在 `set-protocol` 时会自动切回）。GUI 里「获取模型」可以直接用表单当前值探测；完整生效（校验/ARTEMIS 运行）前要把协议、地址、密钥点对应行「保存」写入 `.env`。

- **部署时报「目录非空」或「已经是一份 ARTEMIS 部署」**：部署只接受空目录或新路径，这样不会覆盖已有代码。已有 ARTEMIS 的话直接点「一键适配」；想重新部署就换一个空文件夹。

- **使用第三方中转站或自建网关**：
  - 先选协议再填地址（DSH 风格）：GUI ② 的 DEEPSEEK_API_PROTOCOL 下拉（点本行「保存」）或 CLI `set-protocol deepseek <protocol>`，可选 `openai-completions`（默认）、`anthropic-messages`（Claude API）、`openai-responses`。switch 协议时会按新协议规范化现有 `DEEPSEEK_BASE_URL`（官方默认地址 `https://api.deepseek.com` ↔ `https://api.deepseek.com/anthropic` 自动切换；官方 `https://api.deepseek.com/v1` 切到 `anthropic-messages` 时变为 `/anthropic`，切到其他 OpenAI 协议保持 `/v1`；其他自定义 `/v1` 地址切到 Anthropic 协议会去掉 `/v1`）。
  - 接口地址以所选协议的服务商文档为准，工具不会替你猜路径：`set-base-url` 只做机械清理（去首尾空白和引号，缺协议头自动补，去结尾 `/` 和误粘贴的 `/chat/completions`、`/responses`、`/messages`、`/models` 后缀；`anthropic-messages` 再去结尾 `/v1`），其余路径原样保存；`fetch-models`（GUI 的「获取模型」用当前表单里的协议/地址/密钥草稿）按协议请求模型列表，`verify` 只按 `.env` 配置做真实调用，都不会尝试其他前缀或改写 `DEEPSEEK_BASE_URL`（GUI 的「获取模型」也只探测，不改 `.env`）。地址不对时会报错并提示核对。OpenAI 协议下裸域名（官方默认除外）照原样保存并打印 NOTE；OpenAI 协议下 Anthropic Messages 根地址会被拒绝，`anthropic-messages` 协议下则允许。
  - 可以把 New API 的「复制连接信息」JSON 直接粘贴到 GUI ② 的密钥框保存，或者在命令行运行 `python switch.py import-connection --target <dir>`，再粘贴 JSON 回车（`url` 按当前协议清理；OpenAI 协议下非官方裸域名补 `/v1`，Anthropic 协议下保持 API 根）。
  - 也可以手工在 GUI ② 的 DEEPSEEK_BASE_URL 填地址并保存，或者运行 `python switch.py set-base-url deepseek --protocol anthropic-messages --url https://api.deepseek.com/anthropic --target <dir>`（不联网）。
  - 为什么 `/v1` 有时要有时不要：`base_url` 只是 API 根地址，后面拼什么路径由协议适配器 / SDK 决定。DeepSeek Harness 里 `anthropic-messages` 和 `openai-completions` 两种写法的约定正好相反（Claude Code 同属前者）：

    | 协议 | base URL | SDK 实际请求 |
    |---|---|---|
    | Anthropic Messages（Claude Code、DSH `anthropic-messages`、ARTEMIS 选 `anthropic-messages`） | `https://域名` 或 `…/anthropic`（不带 `/v1`） | `/v1/messages` |
    | OpenAI Chat Completions（ARTEMIS 默认、DSH `openai-completions`） | `https://域名/v1`（含 `/v1` 等前缀） | `/chat/completions` |
    | OpenAI Responses（DSH `openai-responses`、ARTEMIS 选 `openai-responses`） | `https://域名/v1`（含 `/v1`） | `/responses` |

    现在 ARTEMIS 也按 `DEEPSEEK_API_PROTOCOL` 选择适配器：OpenAI 协议用 LangChain `ChatOpenAI`（completions 或 `use_responses_api=True`），`anthropic-messages` 用 `ChatAnthropic`（base URL 为 API 根、不带 `/v1`，SDK 拼 `/v1/messages`）。同一个中转站：DSH 的 Anthropic 协议配置填裸域名，切到 ARTEMIS 的 `anthropic-messages` 协议也填裸域名；若用默认 OpenAI 协议则要带 `/v1`。这里的 `v1` 是 URL 路径版本，与模型版本（如 `deepseek-v4-pro`、`claude-sonnet-4-5`）无关。
  - 漏掉 `/v1` 的表现（OpenAI 协议下）：New API 这类站点会对 `/chat/completions` 静默返回 `HTTP 200 + 网站首页 HTML`，客户端解析失败后报 `'str' object has no attribute 'model_dump'` 或 `No generation chunks were returned` 这类错误。照抄服务商文档里对应协议的 base URL 即可。
  - 模型名通常和官方模板里的 `deepseek-flash` 不同。点 GUI ② 的「获取模型」，或运行 `fetch-models deepseek --target <dir>`（带 `--model <id>` 可手动指定）。OpenAI 协议请求 `<base>/models`（Bearer key）；`anthropic-messages` 请求 `<root>/v1/models?limit=1000`（`x-api-key` + `anthropic-version`，超时 15 秒）。解析 `data[]`、`models[]`、`models` 映射（键作模型 ID）、`result[]` 和纯数组，按 New API `supported_endpoint_types` 的主类型（列表第一项）过滤标为图片、视频、向量、重排的模型。省略 `--model` 时 OpenAI 协议按 DeepSeek 规则推荐（优先 `deepseek-flash`），Anthropic 协议推荐 Claude（优先 Sonnet，其次 Opus / Haiku）。选中结果写入 `.artemis-switch/deepseek-model.txt`，deepseek 模式下更新两份 `artemis.jsonc`，之后每次 `mode deepseek` 自动套用。
  - 模型列表只返回模型 ID，不说明是否支持图片。ARTEMIS 任务会发送截图，请选支持视觉的模型（如 `DeepSeek-V4.1-Flash` 或对应 Claude 模型）。`verify` 会按当前协议和地址做真实调用。在 **DEEPSEEK_BASE_URL 行**留空保存（或保存为该协议的默认地址）会恢复所选协议的默认地址（OpenAI 协议 `https://api.deepseek.com`，Anthropic 协议 `https://api.deepseek.com/anthropic`），同时清除自定义模型名；仅切换协议（`set-protocol`）不会清除已保存的模型名。

- **ARTEMIS 支持哪些 base URL**：现在按 `DEEPSEEK_API_PROTOCOL` 分三种协议：
  - `openai-completions`（默认）：任何 OpenAI Chat Completions 兼容根地址（DeepSeek 官方 `https://api.deepseek.com` 或 `…/v1`、New API 类 `https://域名/v1`、OpenRouter `/api/v1`、SiliconFlow `/v1`、DashScope `/compatible-mode/v1`、火山方舟 `/api/v3`、自建 vLLM / LiteLLM `http://localhost:8000/v1` 等），base 要含版本/自定义前缀。
  - `openai-responses`：同上 OpenAI 兼容根地址（含 `/v1`），客户端走 Responses API（`<base>/responses`）。
  - `anthropic-messages`：Anthropic Messages（Claude API）兼容根地址，base **不带 `/v1`**（如 `https://api.deepseek.com/anthropic`、中转站裸域名、`https://api.anthropic.com`）；`…/v1` 结尾会被规范化去掉。
  - 输入清理规则（`set-base-url` 与 GUI 共用）：去首尾空白和引号（中间含空白报错）；缺协议头自动补（`localhost`、`127.*`、`[::1]`、`0.0.0.0` 补 `http://`，其余 `https://`）；非 http(s)、非法端口、凭据或 query/fragment、不像域名的输入拒绝；去结尾 `/` 和 `/chat/completions`、`/responses`、`/messages`、`/models` 端点后缀；`anthropic-messages` 再去结尾 `/v1`。OpenAI 协议下 Anthropic 根地址（路径以 `/anthropic` 或 `/anthropic/vN` 结尾，或 host 为 `api.anthropic.com`）会被拒绝并提示切换协议；`anthropic-messages` 协议下允许。`set-base-url` 不联网，也不探测或改写其他路径。

- **注意区分**：本工具管理的是 ARTEMIS 的 `DEEPSEEK_BASE_URL` 和 `DEEPSEEK_API_PROTOCOL`，不管理 Claude Code 的 `ANTHROPIC_BASE_URL`。协议选 `anthropic-messages` 时地址写法和 Claude Code / DSH 一样（不带 `/v1`）；默认的 OpenAI 协议仍要带 `/v1`，不能直接照搬。

- **部署成功，但「一键适配」报补丁打不上，或 apply 报 "target file missing" / "patches did not apply"**：14 个补丁是基于上游 `351ca84` 生成的，而 `deploy` 默认拉 `main` 浅克隆；上游如果有新提交，补丁可能就不兼容了。这时可以手动完整克隆上游后切到该版本并装依赖（PowerShell 中逐行执行）：

  ```powershell
  git clone https://github.com/google/artemis.git
  cd artemis
  git checkout 351ca84
  uv sync
  ```

  或者在工具目录里运行 `switch.py gen-patches --repo <适配仓库>` 重新生成补丁（输出写到本工具的 `patches/` 与 `templates/`，不会写入 `--repo` 指向的目录；只按 `GEN_FILES` 白名单生成，不清理旧的多余 `.patch` 文件）。注意 `deploy --ref` 只接受分支/标签名，不能直接传 commit hash（`351ca84` 这类）；GUI 的部署按钮也没有 `--repo` / `--ref` / `--no-sync` 选项，换源或指定分支需用 CLI。

- **apply 报与 git 相关的错误**：`apply` 和 `revert` 要求 PATH 里有 `git`（目标 ARTEMIS 目录本身不要求是 git 仓库）；只有维护者命令 `gen-patches` 要求目标是 git 仓库。

- **verify 第 3 项失败，或 status 显示 EMPTY**：`.env` 里的 `DEEPSEEK_API_KEY` 为空。在 GUI ② 里填，或者运行 `set-key deepseek --target .`。

- **密钥保存后去了哪里**：只写进 `<目录>\.env` 里对应的 `DEEPSEEK_API_KEY=` / `GOOGLE_API_KEY=` 行。已有行会原地替换，没有就追加，其他行不动（对 `deepseek` 执行 `set-key` 时若 `.env` 缺少 DeepSeek 块，会先补齐 `DEEPSEEK_API_KEY` / `DEEPSEEK_BASE_URL` / `DEEPSEEK_API_PROTOCOL` 三行占位）。日志只显示 `len=N`，不显示值；`set-key` 粘贴时带的引号会自动去掉。DeepSeek 密钥只会在访问已配置接口时发往 `DEEPSEEK_BASE_URL`（OpenAI 协议用 `Authorization: Bearer`，Anthropic 协议用 `x-api-key`；`fetch-models`、`verify` 的真实调用以及 ARTEMIS 运行时）；`GOOGLE_API_KEY` 仅供 ARTEMIS 原生 Gemini 使用。本工具不向其他地方发送。

- **密钥会不会泄露**：界面上掩码显示；保存后输入框立即清空，剪贴板里的密钥副本也会清除；CLI 交互输入用 getpass，无回显；值走 stdin，不进命令行参数，进程列表里查不到；日志有两重过滤：GUI 会把输出中的输入密钥替换成 `***`，网关错误和响应片段也会用 `***` 替换服务端回显的 key；异常信息不携带密钥值；写入前会校验必须是可打印 ASCII，并拒绝粘贴整行 `NAME=value` 环境变量。密钥持久化在 `<目标目录>\.env`（ARTEMIS 读它），探测/校验期间只存在于进程内存和发往已配置接口的请求头里。注意 `.env` 是明文，不要提交进 git（上游 `.gitignore` 默认已忽略，不要移除）。

- **点「校验配置」没反应或一直显示忙碌**：旧版真实调用没有超时，网络挂起时界面会卡在忙碌状态（按钮全灰，再点也没用）。新版加了 90 秒真实调用超时和 180 秒整体上限，超时会明确报错并恢复按钮；日志面板会实时滚动显示 OK 1→5。如果第 5 项超时，先检查到配置接口地址的网络（或 VPN），或者不勾「含真实调用」先跑前 4 项本地检查。

- **切到 native 后跑不动**：需要 `GOOGLE_API_KEY`，本工具不会替你准备任何 key。

- **切换后跑上游单元测试有少量失败**：上游测试里少数断言硬编码了 google/openai provider（比如 `planner.provider in ("google", "openai", ...)`），对任何非原生后端都会失败；另有一些测试要求已填 key。切换后的环境用 `switch.py verify` 校验即可，不必跑上游全套测试。

- **exe 被 SmartScreen 拦截**：PyInstaller 单文件打包的常见误报，点「仍要运行」即可。不放心的话可以用 `python switch_gui.py` 直接跑脚本。

- 建议在目标仓库的 `.gitignore` 里加一行 `.artemis-switch/`，避免把备份目录提交进版本库。

## 开发与测试

测试都在离屏或命令行环境运行，不需要真实设备；GUI 测试需要 PySide6（先执行 `python -m pip install -r requirements.txt`）：

```powershell
python tests/test_deploy.py        # 部署命令(本地 git fixture;已装 uv 时含一次真实 uv sync)
python tests/test_base_url.py      # 自定义 base URL 的清理/写入/校验/复位
python tests/test_models.py        # 模型获取/推荐/过滤/写配置与 New API 导入(本地 mock 网关)
python tests/test_apply_refresh.py # 补丁更新后 apply 安全刷新已适配文件
python tests/test_patches.py      # GEN_FILES/补丁计数/DB 索引补丁/README 一致性
python tests/test_verify_invoke.py # verify 子进程以 -P 启动，避免 _MEI 扩展模块污染目标 venv
python tests/test_layout.py        # 布局 / 深色主题像素 / 模型获取与连接 JSON 接线
python tests/test_gui.py           # 单实例 / 僵尸检测 / 强制结束 / 几何记忆 / 双进程互斥
python tests/verify_shot.py <png>  # 校验冻结包截图里的主题颜色
python dev/snap_ui.py out.png      # 离屏渲染一张界面截图
python dev/make_icon.py            # 重新生成 app.ico（需要额外安装 Pillow：pip install Pillow）
```

## 维护

补丁与模板源自一个已适配的 ARTEMIS 仓库相对上游 HEAD 的 diff：

```powershell
python switch.py gen-patches --repo <已适配仓库路径>
```

会重新生成 `patches/`（14 个文件）与 `templates/`（native 取 `git show HEAD`，deepseek 取工作区配置并把 `"provider": "openai"` 升级为一等 `"deepseek"`，同时复制 `env.example.deepseek` 到 `templates/`）。输出写入工具目录下的 `patches/` 与 `templates/`（不是 `--repo` 目录）；只处理 `GEN_FILES` 白名单中的文件，不会删除已有的多余 `.patch` 文件。

## 补丁覆盖清单

`constants.py`（ENV_DEEPSEEK_*、LLMProvider Literal）、`settings.py`（DEEPSEEK_API_KEY/BASE_URL、get/set_api_key）、`llm/router.py`（DEEPSEEK 枚举、from_string、create_model 分支）、`config/llm.py`（judge 跟随配置默认后端）、`services/llm.py`（get_universal_llm、DeepSeek 消毒器、provider 优先的 DeepSeek 检测（自定义网关域名不含 `deepseek` 时也能正确启用结构化输出兼容））、`agents/flash/summarizer.py` 与 `memory/chunking.py`（写死 Google 工厂 → universal）、`utils/credentials_validator.py`（deepseek /models 探测）、`core/diagnostics/probes/credentials_probe.py`（一等展示块）、`apps/admin_console/routers/system.py`、`interfaces/cli/commands/init.py`（向导加 DeepSeek）、`third_party/mobile_use/config/llm.py`（validate_provider deepseek 分支）、`clients/accessibility_client.py`（FLAG_SECURE 显示下 helper 黑帧检测 + adb screencap 回退）、`data_engine/storage.py`（在 `_init_db` 建 3 个幂等索引：`idx_traces_step_id ON traces(step_id)`、`idx_traces_session_id ON traces(session_id)`、`idx_steps_session_id ON steps(session_id)`；修复长会话加载时按 step/session 查询全表扫描导致 summary 超时）。

## 许可证

[Apache-2.0](LICENSE)。补丁基于同样采用 Apache-2.0 的上游 ARTEMIS。
