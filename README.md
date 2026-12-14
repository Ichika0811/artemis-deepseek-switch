# artemis-switch — ARTEMIS 的 DeepSeek 适配开关(ccswitch 风格)

**一句话**:把一个全新的上游 [ARTEMIS](https://github.com/google/artemis.git) clone
变成 DeepSeek 适配版,并提供开关在 **DeepSeek** 与 **原生 Gemini** 之间自由切换。
没有 clone?工具可以自动从 GitHub 克隆最新版并装好依赖(`deploy`)。

![界面截图](docs/screenshot.png)

---

## 它能做什么 / 不做什么

| | 内容 |
|---|---|
| ✅ 做 | **部署**(`deploy`:克隆最新上游 + `uv sync` 装依赖)、一次性打代码补丁(`apply`)、日常切后端(`mode`)、校验安装(`verify`)、完全还原(`revert`)、**密钥写入 `.env`**(GUI ②填写保存 / CLI `set-key`,只写本机,值经 stdin 传递)、**自定义 DeepSeek 接口地址**(GUI ② / CLI `set-base-url`,支持公司 OpenAI 兼容网关) |
| ❌ 不做 | 密钥**永不打印、不进日志(双重过滤)、不进命令行参数、不发往任何服务**;交互输入不回显、保存后清空输入框并清理剪贴板;部署只接受**空目录/新路径**,绝不覆盖已有 ARTEMIS clone 或无关文件;**部署与适配是两个独立动作**(部署不会自动打补丁/切 DeepSeek);不替代 ARTEMIS(只是它的部署/适配/开关层) |

## 前置条件

- **工具侧**:Windows(或任何有 Python 的环境);命令行方式需 Python 3.10+(`switch.py` 纯标准库、无第三方依赖),`git` 在 PATH 里。
- **部署功能**:需要 `uv` 在 PATH 里(<https://docs.astral.sh/uv/>),以及能访问 GitHub(本机需开 VPN;git 会自动使用系统/git 代理配置,连不上会明确报「无法连接」)。不用部署、只适配已有 clone 时不需要 `uv`。
- **目标侧**:一份**上游 ARTEMIS 的 git clone**(可用 `deploy` 新建,也可用已有 clone),依赖已装(`uv sync`)。目标必须是 git 仓库(`apply`/`revert` 依赖它做备份与还原)。
- **GUI 侧**:运行 `python switch_gui.py` 需任一 Qt 绑定(`pip install PySide6`);也可用 `python build_exe.py` 自行打包 `dist\Artemis-Switch.exe`(需 PyInstaller + PySide6,仓库不附带二进制)。

## 获取

```powershell
git clone https://github.com/Ichika0811/artemis-deepseek-switch.git
cd artemis-deepseek-switch
python switch_gui.py        # 或 python build_exe.py 生成 exe
```

---

## 怎么用

### 方式 A:图形界面(推荐不熟命令行的同事)

**成品应用**:运行 `python build_exe.py` 生成 `dist\Artemis-Switch.exe`(约 47MB 单文件,双击即用,无需装 Python)。

1. 双击 `dist\Artemis-Switch.exe`(或 `python switch_gui.py`);
2. **还没有 ARTEMIS?** 点 **「部署 ARTEMIS…」**,选一个**空文件夹**(可在选择窗口里新建)——自动从 GitHub 克隆最新版并 `uv sync` 装依赖(需 VPN/网络,可能几分钟);部署完成后目录会自动填入。已有 clone 则点「浏览…」选到它的根目录(路径会被记住,下次自动带出);
3. 点 **「一键适配(补丁 + 切 DeepSeek)」**——等效于 CLI 的 `apply` + `mode deepseek`;
4. 在 **② 密钥与接口地址** 卡片粘贴你的 DeepSeek key(输入框全程掩码,可勾「显示」核对),点「保存」——只写入本机 `<目标目录>\.env`,保存后输入框立即清空、剪贴板中的密钥副本自动清除;如果公司使用自建/代理的 DeepSeek 网关,在同一卡片的 **DEEPSEEK_BASE_URL** 填 OpenAI 兼容根地址并保存(留空保存=恢复默认);
5. 点 **「校验配置」**(勾选「含真实调用」≈ 12 秒联网校验),看到全部 PASS 即可开始用 ARTEMIS。

界面顶部有模式徽章(**DeepSeek / 原生 Gemini / 未适配**,自动检测);目录卡片会实时显示
两个 key 的填写状态(✅/⚠)。每个按钮都在进程内执行 `switch.py` 并实时滚动输出——
**GUI 与 CLI 行为永远一致**;密钥值永不显示、不进入日志(日志只显示长度)。

其他贴心行为:同一用户**只允许开一个界面**(重复双击 exe 只会唤起已开的窗口,不会双开);
窗口大小/位置(含最大化)会被记住,下次启动原样恢复。设置存在
`%APPDATA%\artemis-switch\gui.ini`(旧版注册表里的设置会自动迁移,迁移只做一次)。
如果检测到已有实例**无响应**(如残留进程),会弹窗提供「结束该进程并重新启动」的选项。 

| 按钮/操作 | 等价命令 | 何时用 |
|---|---|---|
| 部署 ARTEMIS…(①卡片) | `deploy --target <空目录>` | 还没有 ARTEMIS 时(克隆最新版 + 装依赖;不自动适配) |
| 一键适配(补丁 + 切 DeepSeek) | `apply` + `mode deepseek` | 第一次接入 |
| 切换 DeepSeek / 切换原生 Gemini | `mode deepseek` / `mode native` | 日常换后端 |
| ② 密钥卡片「保存」 | `set-key deepseek\|google`(值走 stdin) | 填/换 key |
| ② DEEPSEEK_BASE_URL「保存」 | `set-base-url deepseek --url <url>` | 公司/自建网关时 |
| 校验配置 | `verify`(勾选即含真实调用) | 装完/换 key 后 |
| 查看状态 | `status` | 确认当前模式 |
| 还原(撤销全部改动) | `revert`(有确认弹窗) | 想回到补丁前 |

### 方式 B:命令行

**第一次用(完整流程,5 步):**

```powershell
# 1. 获取代码(二选一):
#    a) 让工具部署最新版到空目录(自动 uv sync;需 uv + VPN/网络):
python ..\artemis-deepseek-switch\switch.py deploy --target D:\artemis
cd D:\artemis
#    b) 自己 clone(或使用已有 clone),并装好依赖:
# git clone https://github.com/google/artemis.git
# cd artemis
# uv sync

# 2. 一次性打补丁(13 个文件,每个改动前自动备份到 .artemis-switch/backup/)
python ..\artemis-deepseek-switch\switch.py apply --target .

# 3. 切到 DeepSeek(写入配置模板,并在 .env 里补 DEEPSEEK 两行占位)
python ..\artemis-deepseek-switch\switch.py mode --target . deepseek

# 4. 填 key(二选一):
#    a) 手工编辑 .env:DEEPSEEK_API_KEY=<你的 DeepSeek 官方 key>
#    b) 用工具写入(值走 stdin:粘贴后回车,不回显、不进命令行历史):
#       python ..\artemis-deepseek-switch\switch.py set-key deepseek --target .
#    c) 公司/自建网关?先设置接口地址(OpenAI 兼容根地址,可含 /v1):
#       python ..\artemis-deepseek-switch\switch.py set-base-url deepseek --url https://gateway.example.com/v1 --target .

# 5. 验证(配置解析 → 密钥解析 → 客户端构造 → 真实调用)
python ..\artemis-deepseek-switch\switch.py verify --target .
```

**之后日常只需两条:**

```powershell
python ..\artemis-deepseek-switch\switch.py mode --target . native    # 切回原生 Gemini(需 GOOGLE_API_KEY)
python ..\artemis-deepseek-switch\switch.py mode --target . deepseek  # 切回 DeepSeek
python ..\artemis-deepseek-switch\switch.py status --target .         # 查看当前状态
```

### 命令速查

| 命令 | 作用 | 何时用 | 备注 |
|---|---|---|---|
| `deploy --target <空目录>` | 克隆最新上游 + `uv sync` 装依赖 | 第一次部署 | 只接受空目录/新路径;`--repo` 换上游、`--ref` 选分支/标签、`--no-sync` 只克隆;不自动适配 |
| `apply --target <dir>` | 打 13 个代码补丁 | 每个 clone 仅一次 | 全部是 provider 无关增强,原生模式同样安全 |
| `mode --target <dir> deepseek\|native` | 只重写两份 `artemis.jsonc` | 日常开关 | 瞬时、可逆、不碰源码 |
| `set-key --target <dir> deepseek\|google` | 把 key 写入 `<dir>/.env`(替换或追加对应行) | 不想手编 .env 时 | 值从 stdin 读;控制台交互输入**无回显**,不进日志、不进命令行参数 |
| `set-base-url deepseek --url <url> --target <dir>` | 自定义 DeepSeek 接口地址(写入 `DEEPSEEK_BASE_URL`) | 公司网关/代理 | 网关须 OpenAI 兼容(调用 `<base>/chat/completions`);省略 `--url` 恢复默认 |
| `status --target <dir>` | 显示当前模式、补丁状态、key 是否已填 | 随时 | 显示 EMPTY 说明 key 未填 |
| `verify --target <dir>` | 跑 5 项真实校验(见下) | 装完/换 key 后 | 默认用 `<dir>/.venv` 的 python |
| `revert --target <dir>` | 还原源码 + 配置到打补丁前 | 放弃适配时 | 依赖 apply 时的备份 |
| `gen-patches --repo <dir>` | 从已适配仓库重新生成 patches/ 与 templates/ | 维护者 | 见下文「维护」 |
| `version` | 显示工具版本号(如 `artemis-switch 1.1.0`) | 报障/确认版本时 | 与 exe 属性里的文件版本一致(同一来源) |

**`verify` 具体检查什么**(deepseek 模式下 5 项,原生模式只查配置与 GOOGLE 凭据):
① 一等 `deepseek` provider 枚举解析 → ② 当前配置用的是 deepseek → ③ `DEEPSEEK_API_KEY`
已从 `.env` 解析到(只显示长度,不打印值)→ ④ 客户端经一等分支构造成功,且 base_url
与 `DEEPSEEK_BASE_URL` 一致 → ⑤ 对当前 base_url 发一次真实补全并核对回复。

常用附加参数:`verify --python <路径>` 指定目标解释器(默认 `<target>/.venv`);
`verify --no-live` 跳过真实调用(离线环境)。

---

## 工作原理:三层设计

`deploy` 是可选的前置步骤(拉取上游代码 + 装依赖);之后的适配仍严格分为下面三层,
部署不会自动打补丁或切换后端。

| 层 | 操作 | 时机 |
|---|---|---|
| **代码补丁(13 个文件)** | `apply` | 一次性。全部是 provider 无关的增强:一等 `deepseek` provider、辅助节点的 universal LLM 工厂、DeepSeek 消息消毒器(400 修复)、跟随配置的 judge——在原生模式下同样安全 |
| **配置开关(2 个 jsonc)** | `mode deepseek\|native` | 日常开关。只重写 `config/artemis.jsonc` 与 `artemis/resources/config/artemis.jsonc`,瞬时完成、可逆、不碰源码 |
| **密钥** | GUI ②填写保存 / CLI `set-key` / 手工编辑 `.env` | 只写入本机 `<target>/.env`;**永不打印、不进日志、不进命令行参数**(值经 stdin 传递)、不发往任何服务。key 是 DeepSeek 官方 key |

因此开关是**配置级**的:切回 native 后,已打的补丁继续无害地待着,配上
`GOOGLE_API_KEY` 即可跑原生 Gemini。

## 目录结构

```
artemis-deepseek-switch/
├── switch.py          # 主 CLI(纯标准库,无第三方依赖)
├── switch_gui.py      # 桌面 UI(Qt:PySide6 → PyQt6 → PyQt5 自动选)
├── verify.py          # 真实端到端校验(在目标环境内运行)
├── build_exe.py       # PyInstaller 打包脚本(动态生成 exe 版本资源)
├── app.ico            # 应用图标
├── patches/           # 对上游基线的 13 个 unified diff(git apply 格式)
├── templates/         # native/deepseek 两套配置模板 + env 示例
├── tests/             # 回归测试(部署 / 单实例 / 布局像素 / 截图校验)
├── dev/               # 开发辅助(图标生成、离屏截图)
├── docs/              # 文档图片
├── LICENSE            # Apache-2.0
└── README.md
```

## 常见问题

- **部署报「无法连接 GitHub」**:工具会先探测上游连通性再克隆;报错说明 VPN/网络不通
  或代理未生效。git 会自动使用系统/git 的代理配置,开好 VPN 后重试即可。也可用
  `--repo <其他 git 地址>` 指向镜像/内网仓库。
- **部署报「目录非空」/「已经是一份 ARTEMIS 部署」**:部署只接受空目录或新路径,这是
  为了避免覆盖已有代码。已有 ARTEMIS 请直接点「一键适配」;想重新部署就换一个空文件夹。
- **公司/自建 DeepSeek 网关**:在 GUI ② 的 **DEEPSEEK_BASE_URL** 填网关根地址并保存,或
  `python switch.py set-base-url deepseek --url https://gateway.example.com/v1 --target <dir>`。
  网关必须是 **OpenAI 兼容**接口(ARTEMIS 调用 `<base>/chat/completions`),模型名仍用配置里的
  `deepseek-flash` 等;`verify` 会按该地址做真实调用。留空保存恢复 `https://api.deepseek.com`。
- **注意区分**:本工具管理 ARTEMIS 的 `DEEPSEEK_BASE_URL`;Claude Code 的
  `ANTHROPIC_BASE_URL` 不归本工具管理。
- **部署成功,但「一键适配」报补丁打不上**:13 个补丁是针对上游 `351ca84` 生成的。
  `deploy` 默认拉最新版,若上游已经有新提交,补丁可能不兼容——此时可改用与补丁同版本的
  上游代码(checkout `351ca84`),或在适配仓库里跑
  `switch.py gen-patches --repo <适配仓库>` 重新生成补丁。
- **apply 报 "target file missing / patches did not apply"**:目标版本与补丁生成的
  基线不一致。用与补丁同版本的上游代码,或在适配仓库里跑
  `switch.py gen-patches --repo <适配仓库>` 重新生成补丁。
- **apply 报与 git 相关的错误**:`apply`/`revert` 需要目标是 git 仓库且 `git` 在 PATH。
- **verify 第 3 项失败 / status 显示 EMPTY**:`.env` 里 `DEEPSEEK_API_KEY` 为空——在 GUI ②里填,或 `set-key deepseek --target .`。
- **密钥保存后去哪里了**:只写进 `<目录>\.env` 里对应的 `DEEPSEEK_API_KEY=` / `GOOGLE_API_KEY=` 行(已有行原地替换,没有则追加,其余行不动)。日志只显示 `len=N`,值不显示;带引号粘贴会自动去掉引号。密钥只用 ARTEMIS 自己调用 DeepSeek 时发往 DeepSeek,本工具不发往任何地方。
- **密钥会不会泄露**:设计上有多道防线——界面掩码显示;保存后输入框立即清空、剪贴板中的密钥副本自动清除;CLI 交互输入无回显(getpass);值走 stdin 不进命令行参数(进程列表查不到);日志双重过滤,任何代码路径意外打印都会被替换成 `***`;异常信息不携带密钥值。密钥只存在于 `<目标目录>\.env`(ARTEMIS 读取它)和保存瞬间的内存。注意:`.env` 是明文,不要提交进 git(上游 .gitignore 默认已忽略,请勿移除)。
- **点「校验配置」没反应/一直忙碌**:旧版真实调用没有超时,网络挂起会把界面卡死在忙碌态(按钮全灰、再点无效)。新版已加 90 秒真实调用超时 + 180 秒整体上限,超时会明确报错并自动恢复按钮;日志面板实时滚动显示 OK 1→5。若第 5 项超时:先处理 DeepSeek 网络,或不勾「含真实调用」先跑前 4 项本地检查。
- **切 native 后跑不动**:需要 `GOOGLE_API_KEY`(本工具不会替你准备任何 key)。
- **切换后跑上游单元测试有少量失败**:上游测试里少数断言硬编码了
  google/openai provider(如 `planner.provider in ("google", "openai", ...)`),
  对任何非原生后端都会失败;另有部分测试要求已填 key。切换后的环境请用
  `switch.py verify` 做校验,而不是直接跑上游全套测试。
- **exe 被 SmartScreen 拦截**:PyInstaller 单文件打包的常见误报,点「仍要运行」即可;
  不放心的可以用 `python switch_gui.py` 跑脚本。
- **建议**:在目标仓库 `.gitignore` 里加一行 `.artemis-switch/`,避免把备份目录提交进版本库。

## 开发与测试

测试全部在离屏环境运行,不需要真实设备;GUI 测试需要 PySide6:

```powershell
python tests/test_deploy.py        # 部署命令(本地 git fixture;含一次真实 uv sync)
python tests/test_layout.py        # 布局 + 深色主题像素断言
python tests/test_gui.py           # 单实例 / 僵尸检测 / 几何记忆 / 双进程互斥
python tests/verify_shot.py <png>  # 校验冻结包截图里的主题颜色
python dev/snap_ui.py out.png      # 离屏渲染一张界面截图
python dev/make_icon.py            # 重新生成 app.ico
```

## 维护

补丁与模板源自一个已适配的 ARTEMIS 仓库相对上游 HEAD 的 diff:

```powershell
python switch.py gen-patches --repo <已适配仓库路径>
```

会重新生成 `patches/`(13 个文件)与 `templates/`(native 取 `git show HEAD`,
deepseek 取工作区配置并把 `"provider": "openai"` 升级为一等 `"deepseek"`)。

## 补丁覆盖清单

`constants.py`(ENV_DEEPSEEK_*、LLMProvider Literal)、`settings.py`
(DEEPSEEK_API_KEY/BASE_URL、get/set_api_key)、`llm/router.py`(DEEPSEEK 枚举、
from_string、create_model 分支)、`config/llm.py`(judge 跟随配置默认后端)、
`services/llm.py`(get_universal_llm、DeepSeek 消毒器、provider 检测)、
`agents/flash/summarizer.py` 与 `memory/chunking.py`(写死 Google 工厂 → universal)、
`utils/credentials_validator.py`(deepseek /models 探测)、
`core/diagnostics/probes/credentials_probe.py`(一等展示块)、
`apps/admin_console/routers/system.py`、`interfaces/cli/commands/init.py`(向导加 DeepSeek)、
`third_party/mobile_use/config/llm.py`(validate_provider deepseek 分支)、
`clients/accessibility_client.py`(FLAG_SECURE 显示下 helper 黑帧检测 + adb screencap 回退)。

## 许可证

[Apache-2.0](LICENSE)。补丁基于同样采用 Apache-2.0 的上游 ARTEMIS。
