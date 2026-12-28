# xuexitong-cli

> 曾用名 `chaoxing-mcp` → `Xuexitong-mcp`，GitHub 旧地址自动重定向，Python 包名保持 `xuexitong_mcp` 不变。

超星学习通只读命令行 `xxt` 与 MCP Server，纯 Python 轻量跨平台。终端使用 `xxt` 直接查课与下载，Agent 通过 MCP 接入 Claude Desktop、Cursor、Cline、ZCode 等客户端。覆盖课表与 `.ics` 日历导出、作业截止看板与增量缓存、题目题图与教师附件预览下载、单课已批阅成绩与得分率、无课表手选本学期课程、考试、章节任务点、通知、课程资料与个人云盘下载。

本工具坚持只读与本地落地边界，只负责查询数据与把题目、附件、日历保存到本地，不提供线上作答或自动提交功能，从根源上防止 AI 误交半成品并降低平台风控。全部核心接口均经真实账号实测验证，覆盖 2026-09 至 2026-12。

## MCP 工具列表

| 工具 | 功能 | 关键参数 |
|---|---|---|
| `login` | 登录并持久化会话 | `phone?`, `password?` |
| `get_status` | 本机状态（数据目录/凭据/cookie/课表缓存，零网络） | 无 |
| `get_profile` | 个人资料（姓名/学号/学校/uid/fid/学年学期） | 无 |
| `get_today_schedule` | 今日课表（含上课状态，优先本地缓存） | 无 |
| `get_next_lesson` | 下一节课 + 倒计时（跨天跨周，优先本地缓存） | `horizon_days?` |
| `get_daily_brief` | 今日简报（今日课表 + 下节课 + 近期截止 + 最新通知） | `offline?`, `horizon_days?`, `notice_limit?` |
| `get_schedule` | 课表；传 `week` 看某一周（含真实日期），不传看全学期汇总 | `week?` |
| `export_schedule_ics` | 全学期课表导出 .ics 日历（学校真实节次时间，含课前 30 分钟提醒） | `save_dir`, `filename?` |
| `list_courses` | 我学的全部课程（含 courseid/clazzid/cpi） | 无 |
| `list_term_courses` | 列出课程序号、班号和手选状态 | 无 |
| `set_term_courses` | 按上一步序号替换本账号的本地手选名单 | `indices` |
| `clear_term_courses` | 清空本账号的手选名单，恢复默认筛选 | 无 |
| `list_materials` | 课程资料区文件列表，支持文件夹逐层下钻 | `course`, `folder_data_id?`, `folder_enc?`, `clazzid?` |
| `find_materials` | 资料区按关键词递归搜索（免一层层翻文件夹） | `course`, `keyword`, `max_depth?`, `clazzid?` |
| `download_material` | 下载资料文件到本地 | `course`, `data_id`, `save_dir`, `filename?`, `clazzid?` |
| `get_homework_grades` | 单门课已公布的作业分数与得分率 | `course`, `clazzid?`, `offset?`, `limit?` |
| `list_homework` | 课程作业列表（序号/名称/提交状态/完成进度） | `course`, `clazzid?` |
| `get_homework_detail` | 单份作业详情（题量/满分/作答起止时间/得分） | `course`, `index`, `clazzid?` |
| `get_homework_questions` | 预览题干、选项和题图 | `course`, `index`, `title?`, `include_images?`, `clazzid?` |
| `download_homework_attachment` | 按预览引用下载一份教师附件 | `course`, `index`, `title`, `ref`, `save_dir`, `clazzid?` |
| `get_homework_deadlines` | 未交作业截止看板（支持按需刷新及验证后续查） | `course?`, `horizon_days?`, `current_term_only?`, `refresh?`, `resume?` |
| `list_course_activities` | 课堂活动记录（签到/随堂测验/投票/抢答与参与状态） | `course`, `ongoing_only?`, `clazzid?` |
| `list_course_notices` | 课程公告与课程介绍弹窗 | `course`, `clazzid?` |
| `list_wrong_questions` | 课程错题集查询（支持关键词/题型过滤） | `course`, `keyword?`, `qtype?`, `clazzid?` |
| `list_exams` | 考试安排（时间/时长/状态/分数；支持课名/本学期过滤） | `course?`, `current_term_only?` |
| `list_chapters` | 课程章节树 + 任务点完成进度 | `course`, `todo_only?`, `clazzid?` |
| `get_progress_overview` | 课程任务点进度一览（未完成多的在前；支持仅本学期） | `current_term_only?` |
| `list_notices` | 通知中心（支持关键词/未读/附件类型过滤与全文展开） | `unread_only?`, `limit?`, `keyword?`, `full?`, `attachment_type?` |
| `list_pan_files` | 个人云盘文件列表（自动翻页），支持文件夹下钻 | `folder_id?` |
| `download_pan_file` | 个人云盘单文件下载到本地（<500MB，流式写盘） | `file_id`, `save_dir`, `folder_id?`, `filename?` |

### 用法示例

```text
用户: 我第 3 周有哪些课？星期几上课？
 → get_schedule(week=3)        # 每个安排带真实日期（如 09-16 周三）

用户: 把这学期课表导进手机日历
 → export_schedule_ics(save_dir="D:\\课件")   # 得到 .ics，导入日历 App 即可

用户: 最近有什么要交的作业？哪个最急？
 → get_homework_deadlines()    # 按截止时间排序，已过期的单独标出

用户: 哪门课还有任务点没刷完？
 → get_progress_overview()     # 未完成多的排前面

用户: 数字电路这门课还有什么作业没交？
 → list_homework(course="数字电路")

用户: 数字电路作业 1 的截止时间是多久？得了多少分？
 → get_homework_detail(course="数字电路", index=1)

用户: 找一下实验报告模板在资料区哪个位置
 → find_materials(course="数字电路", keyword="报告")

用户: 搜一下通知里提到"考试"的
 → list_notices(keyword="考试")

用户: 把老师传的课件下载到 D:\课件
 → list_materials(course="数字电路") → download_material(course="数字电路", data_id=..., save_dir="D:\\课件")
```

## 安装

```bash
git clone https://github.com/DanMo661/xuexitong-cli.git
cd xuexitong-cli
pip install -r requirements.txt   # requests / beautifulsoup4 / pycryptodome / mcp
```

Python >= 3.10。也可以安装为命令行入口（可选）：

```bash
pip install -e .                 # 注册 xuexitong-mcp / xuexitong-cli / xxt 命令
```

> 装命令请用 `-e`（editable）。非 editable 的 `pip install .` 会把包复制进
> `site-packages`，程序按包位置就找不到仓库根目录的 `config.json`（此时数据目录默认回落到
> `~/.xuexitong-cli` 或当前工作目录，绝不会往 `site-packages` 写 `store.json`）。
> 推荐通过环境变量 `XXT_HOME` 显式指向放 `config.json` / `store.json` 的目录。

## 凭据配置（三选一，优先级从高到低）

1. **调用 `login` 工具时传入** `phone` / `password` 参数（注意：参数会进客户端对话历史，日常更推荐 2/3）
2. **环境变量** `CHAOXING_PHONE` / `CHAOXING_PASSWORD`（推荐服务器场景，凭据不落盘）
3. **`config.json`**（优先级：`XXT_HOME` 目录 → 仓库根目录 → 包目录 → 当前目录）。
   MCP 进程由客户端拉起，工作目录不可控，**首选放在仓库根** 或用 `XXT_HOME`：

```bash
copy config.example.json config.json   # Linux: cp
# 编辑 config.json 填入 phone / password
```

## MCP 客户端配置

`command` 必须是**装了依赖的那个 python** 的绝对路径（Windows 上别写裸 `python`，PATH 里可能指向 Microsoft Store 的占位程序）。三种写法任选其一：

```jsonc
// 1. 源码直接运行（clone 后免安装，路径最不容易出错，首选）
{ "command": "D:/Python/python.exe", "args": ["D:/path/to/xuexitong-cli/xuexitong_server.py"] }

// 2. 模块方式运行（需要 cwd 指向仓库根；部分客户端不支持 cwd，能用 1 就别用 2）
{ "command": "D:/Python/python.exe", "args": ["-m", "xuexitong_mcp"], "cwd": "D:/path/to/xuexitong-cli" }

// 3. pip install -e . 之后用 venv 里命令的绝对路径（GUI 客户端不会激活 venv，裸命令名会找不到）
{ "command": "D:/path/to/xuexitong-cli/.venv/Scripts/xuexitong-mcp.exe" }
// 用的是系统 Python 就换成 D:/Python/Scripts/xuexitong-mcp.exe
```

外层按客户端惯例包一层。ZCode 写在 `~/.zcode/cli/config.json` 的 `mcp.servers` 下；Claude Desktop 写在 `claude_desktop_config.json`、Cline 写在 `cline_mcp_settings.json`、Cursor 写在 `mcp.json`，都放在 `mcpServers` 下：

```jsonc
{
  "mcpServers": {
    "xuexitong": {
      "command": "D:/Python/python.exe",
      "args": ["D:/path/to/xuexitong-cli/xuexitong_server.py"],
      "disabled": false
    }
  }
}
```

> `"disabled"` 是 Cline 的字段，Claude Desktop / Cursor 不认识，照抄可能被当成配置错误——不是 Cline 就删掉这一行。

### 连不上：`MCP error -32000: Connection closed`

客户端启动子进程后对方立刻退出，它只会报这一句，真正的错误在 stderr 里被藏掉了。用配置里的同一条命令手动跑一遍就能看到原因（**在非仓库目录跑**，最接近客户端的真实情况）：

```bat
cd /d C:\    :: cmd 写法；PowerShell 用 cd C:\
D:/Python/python.exe D:/path/to/xuexitong-cli/xuexitong_server.py
# 正常表现：没有任何输出、进程常驻；Ctrl+C 退出。确认没问题再回客户端点 Retry Connection
```

常见原因：

- **用了没装依赖的 python**：`ModuleNotFoundError: No module named 'mcp'` → 在同一个 python 里 `pip install -r requirements.txt`
- **mcp 2.x 配了旧代码**：`No module named 'mcp.server.fastmcp'` → 拉最新代码（已兼容 2.x），或在同一环境 `pip install "mcp<2"`
- **裸 `python` 指向 Store 占位程序**：换成绝对路径
- **用了 `pythonw.exe`**：它没有 stdin/stdout，MCP 必然 Connection closed；只能用 `python.exe`
- **方式 2 没配 `cwd`**：客户端可能在任意目录拉起进程，`-m xuexitong_mcp` 就找不到包 → 换方式 1（脚本绝对路径）
- **缺 `config.json` 且没设环境变量**：服务能起来、连接正常，只是每次工具调用才报登录失败，不会表现为 Connection closed
- **非 editable 安装 + config.json 放仓库根**：工具都在，但每次都报「未提供凭据」→ 改 `pip install -e .`，或设 `XXT_HOME`
- **mcp 1.x 的 stderr 有 `INFO Processing request`**：这是正常日志（走 stderr，不影响协议），不是错误

## 命令行 xxt

不打开浏览器，终端里直接查——像 bili-cli 之于 B 站。安装（`pip install -e .`）后两个入口等价：`xuexitong-cli` / `xxt`，也可以 `python -m xuexitong_mcp.cli` 直跑。凭据与 MCP 共用同一份 `config.json`；本学期课表自动缓存到本地 `store.json`（首次冷拉约十几秒，之后零网络）。

```bash
xxt login                     # 显式登录并保存会话 cookie（支持 --phone/--password）
xxt status                    # 本机状态（缓存年龄/凭据/学期锚点，零网络；--probe 真探测）
xxt refresh                   # 强制刷新全学期课表缓存（store.json）
xxt digest [--offline]        # 今日简报（课表 + 下节课 + 近期截止 + 最新通知）
xxt today                     # 今天有什么课（含进行中/已结束状态）
xxt next                      # 下一节课 + 人话倒计时（今天课上完自动找明天/下周，14 天范围）
xxt week [12]                 # 本周 / 第 12 周课表（按天分组）
xxt week --grid               # 终端课表网格图（7 列时间轨，今天列高亮）
xxt hw [--days 14]            # 待交作业截止看板（默认只看本学期）
xxt hw --refresh              # 本次重新核实作业列表和截止时间
xxt hw --resume               # 仅在本人确认已完成验证或解除限流后使用
xxt hw --course 数字信号        # 只看一门课的作业（课程范围下推收窄，省请求）
xxt hw-grades 数字信号处理 --limit 10 --json   # 本页作业成绩与得分率
xxt hw-ls 数字信号处理         # 单门课的作业列表（同名多班加 --clazzid 班号）
xxt hw-info 数字信号处理 2     # 单份作业详情（题量/满分/作答起止/得分）
xxt hw-questions 数字信号处理 2 --json  # 只看题干、选项及图片占位
xxt hw-questions 数字信号处理 2 --title "练习二" --images ./figures  # 核对标题并保存题图
xxt hw-questions 数字信号处理 2 --title "练习二" --attachment REF --save-dir ./templates
xxt active 数字信号处理 [--ongoing]  # 课堂活动记录（签到/随堂测验/投票/抢答）
xxt course-notice 数字信号处理       # 课程公告与课程介绍弹窗
xxt wrong 数字信号处理 [--kw 关键词]  # 课程错题集
xxt exam [--course 课名] [--all]     # 考试安排（默认只看本学期，--all 看全部）
xxt notice [--unread] [--full] [--type work]  # 通知中心（--kw 关键词 / --type 附件类型过滤）
xxt progress [--all]          # 任务点进度（默认只看本学期未完成，--all 含已完成）
xxt chapters 数字信号处理       # 章节任务点明细树（--todo 只看没刷完的小节；支持 --clazzid）
xxt courses                   # 课程列表（★=手选课程，未手选时按缓存课表标记）
xxt whoami                    # 姓名/学号/学校/uid/fid/学期
xxt materials 数字信号处理    # 课程资料区（支持 --clazzid / --folder / --enc / --find）
xxt download 数图 --find 实验 --dir D:\dst [-o 新文件名]  # 下载第一个匹配（支持 --clazzid）
xxt pan                       # 个人云盘（自动翻页，文件/文件夹带 id）
xxt pan <文件夹id>            # 云盘下钻一层
xxt pan-dl <文件id> [--folder 文件夹id] --dir D:\dst  # 下载个人云盘单文件（<500MB）
xxt ics -o 课表.ics           # 全学期课表导出日历
```

- **请求节制是第一设计约束**（账号有 9010 反爬风控）：`today`/`next`/`week`/`ics`
  课表缓存命中时零网络（连登录探测都不发）；CLI-only 用户冷拉一次全学期后自动
  回写 `store.json` 缓存，之后同样零网络；`hw --course` 把课程范围下推到扫描层；
  `download --id` 先查顶层再递归。教学周由学期锚点日期推导，不吃存盘旧值
- **管道/重定向自动切 JSON**（对标 tamnd/bili-cli）：`xxt today | jq` 无需显式
  `--json`；`XXT_TABLE=1` 强制表格。颜色认 `NO_COLOR` / `FORCE_COLOR`
- **退出码语义化**：0 成功 / 1 一般错误 / 2 未登录（argparse 用法错误
  同样返回 2）/ 3 触发 9010 反爬 / 130 Ctrl+C——脚本与 agent 可精确分支
- `--json` **全部查询命令支持**（含 whoami/courses/status）：输出 UTF-8
  JSON，时间统一 `YYYY-MM-DD HH:MM` 字符串，无表格/进度条/颜色码
- **下载 9010 反爬**：下载接口可能触发学习通人机验证（下载被 302 到
  antispider 页，报错会明确提示）。`xxt download` 在终端交互模式下会
  自动取验证码图存 `~\.xxt_captcha.png`、提示人工输入 4 位码后重试
  （程序不自动识码）；非交互场景按报错提示带 `--code 四位码` 重跑。
  注意验证码与取图会话绑定，跨进程重跑可能失效——最稳是在本机终端
  直接跑一次交互流程
- 同课两班自动去重；表格按 CJK 显示宽度对齐，GBK 控制台自动切 UTF-8 输出

### 没有导入课表时，如何只查本学期课程？

先列出课程，核对老师和班号，再按序号选课。设置会替换整份名单，不会修改学习通的课表或选课记录。

```bash
xxt term list              # 查看序号，★ 表示已经手选
xxt term set 1 2 3         # 只保留这三门，重复序号自动合并
xxt hw                     # 只查手选课程的待交作业
xxt progress               # 只查手选课程的任务点
xxt hw --all-courses       # 临时查全部课程，不改名单
xxt term clear             # 清空手选名单，恢复默认行为
```

MCP 先用 `list_term_courses`，按用户选择调用 `set_term_courses(indices=[1, 2, 3])`。清空用 `clear_term_courses`。序号以最近一次列出的名单为准，顺序改变时请重新列出并核对。名单保存后按课程 ID 和班级 ID 匹配，同名班级互不影响。若有课程失效，查询会停止，请重新设置或清空。

- CLI 的 `hw`、`progress` 优先手选，未手选时按原课表筛选。两者都可用 `--all-courses` 查全部。
- MCP 的 `get_homework_deadlines` 和 `get_progress_overview` 默认优先手选，未手选时沿用全部课程。传 `current_term_only=true` 优先手选，没有名单时按原本学期规则查询。显式传 `false` 可忽略手选和课表筛选。
- `digest` 和 `get_daily_brief` 的作业部分也使用手选名单。手选不生成上课时间，不影响考试筛选。没有课表缓存时，手选模式下的简报不会自动拉取整学期课表。
- 名单保存在数据目录的 `term_courses/` 下，按账号分文件，课程与班级编号以明文保存。另存课程顺序摘要用于核对序号。换学期后请重新设置或清空。

## 单课作业成绩

`xxt hw-grades 课名` 或 MCP 的 `get_homework_grades` 查询一门课。同名班级加 `--clazzid` 或 `clazzid`。只访问已批阅、已批改或已完成作业的只读详情。不查未交、待批阅或考试，不读取作答页，不保存成绩。

每页默认 20 份，最多 30 份，按候选作业顺序从 0 偏移。若有 `nextOffset`，可把它传给下一次查询的 `--offset` 或 `offset`。遇到 `stopped` 请停止，不自动重试。动态页面的分数可能缺失。

`pageSummary` 仅统计本页能核实实得分和满分的作业。零分计入，未公布、缺少满分、满分非正或超过满分的记录列明原因并排除。得分率按实得分合计除以满分合计计算，例如 8/10 和 18/20 合计为 26/30（86.67%）。跨页请先分别加总分子、分母。该结果不代表课程总评。

## 作业看板的增量缓存与验证暂停

`xxt hw`、`get_homework_deadlines` 和在线简报中的作业部分共用缓存，只在发起查询时更新，不后台轮询。登录检查、课表和课程目录仍可能访问网络。

- 作业列表复用 2 分钟。列表到期后按课程、班级、作业编号、标题和提交状态核对，仅为新增、变化或过期的未交作业读取详情。已知截止时间复用 6 小时，页面未提供截止时间时复用 15 分钟。若老师改期或刚提交，请用 `--refresh` 或 `refresh=true` 主动核实。
- 看板扫描遇到可见验证提示、验证跳转、HTTP 403 或 429 时，立即停止并保存进度。普通看板查询和强制刷新均不能解除暂停。请先在学习通完成验证或确认限制已解除，再按原查询范围使用 `xxt hw --resume` 或 `get_homework_deadlines(resume=true)`。不得自动续查。刷新和续查不能同时启用。
- 续查可复用 15 分钟内已完成的课程。中断的课程会重新获取列表，并按作业身份复用已核实的详情。再次遇到限制仍会停止。简报中断后也通过作业看板续查。
- `hw --json` 正常时仍返回数组。中断时退出码为 3，返回含 `stopped`、`complete=false` 和部分 `items` 的对象。缓存命中时 `url` 为空，需要本次签名链接时可强制刷新。
- 缓存位于数据目录的 `homework_cache/`，按账号隔离。SQLite 文件明文保存未交作业标题、状态、截止时间、时间戳和摘要，不保存登录凭据、签名链接、题干或答案。请妥善保护数据目录。不能核实账号时停止扫描。

### 查看教师附件与下载模板

先用 `hw-questions --json` 或 MCP 的 `get_homework_questions` 查看 `attachments`。仅在用户需要时把可下载项的 `ref` 代入上例的 REF，或调用 `download_homework_attachment`。下载前会重新核对作业标题和附件引用。MCP 要求保存目录为允许范围内的绝对路径。

仅读取预览题干和选项中能识别的文件，不进入作答页。动态 iframe 只有文件名时仅列出名称，不执行脚本或根据 objectid 拼接地址。仅支持 `d0.cldisk.com/download/…` 的 HTTPS 直链，单次一份、上限 20 MiB，支持 PDF、常用 Office 文档、ZIP、PNG、JPEG。不发送登录 Cookie，不跟随跳转，重名自动编号。文件头检查无法排除宏、恶意压缩包或伪装文件，程序不会自动打开、运行或解压。

## 会话与安全设计

- **只读与防误交**：所有查询与预览均拒进作答页，不提供线上自动提交，避免误操作或网页提示注入导致误交作业。
- **凭据隔离**：`config.json`、`session_cookies.json`、`store.json`、`term_courses/`、`homework_cache/` 均在 `.gitignore` 中排除，绝不入库；Cookie 持久化保留 `domain`、`path`、`secure` 属性并在支持的系统上收紧至 `0o600`，失效后自动重登，登录态探测缓存 5 分钟。
- **MCP 写入目录边界**：`export_schedule_ics`、`download_material`、`download_pan_file`、`download_homework_attachment` 仅允许写入允许根目录内的绝对路径，默认包含数据目录、`~/Downloads`、`~/Documents`、`~/Desktop`，并屏蔽 `.ssh`、`.gnupg`、`.git`、`Startup`、`Start Menu` 等敏感子目录；如需自定义允许目录，可设置环境变量 `XXT_ALLOW_DIRS`，多个目录用系统路径分隔符分隔。
- **链接校验与流式下载**：作业详情链接限定 `https://*.chaoxing.com`；资料与云盘下载逐跳校验 HTTPS 与公网地址，仅在 `chaoxing.com`、`cldisk.com` 域携带主会话 Cookie；教师附件与题图走无 Cookie、无跳转独立会话；下载全程流式写盘并清理非法文件名、路径穿越与双向控制符，异常中断自动删除残缺文件。
- **防覆盖落盘**：下载重名文件时自动编号保留已有文件，例如已有 `讲义.pdf` 时新文件保存为 `讲义 (1).pdf`。

## 注意事项

- **风控与节流**：学习通对高频请求有风控。MCP / `xxt` 靠本地课表缓存与本学期课程过滤控量，请不要把本工具改作高频批量爬取。
- **cookie 失效**：会自动重登；若密码改了记得更新 config.json。
- **课程匹配**：`course` 参数为课名模糊关键词（如 "数字电路"），多门课命中时取第一个匹配，建议先 `list_courses` 确认课名。

## 技术原理（逆向备忘）

<details>
<summary>点开查看各接口协议细节</summary>

### 功能地图

登录后 `GET https://i.chaoxing.com/base`，左侧菜单每个功能的 `dataurl` 属性即入口：

| 菜单 | dataurl 域 |
|---|---|
| 课表 | kb.chaoxing.com |
| 互动 | mooc2-ans.chaoxing.com/visit/interaction |
| 通知 | notice.chaoxing.com/pc/notice/myNotice |
| 消息 | im.chaoxing.com/webim/me |
| 云盘 | pan-yz.cldisk.com/pcuserpan/index |
| 考试列表 | mooc1-api.chaoxing.com/exam/.../examlist |
| 通讯录 | contactsyd.chaoxing.com |

### 登录

`POST https://passport2.chaoxing.com/fanyalogin`，uname/password 均为 AES-128-CBC 加密（key=iv=`u2oh6Vu^HWe4_AES`，PKCS7 填充，base64 输出）。成功响应 `{"status": true}`。手机端域名 `passport2-app.chaoxing.com` 已 NXDOMAIN。

### 课表

`POST https://kb.chaoxing.com/pc/curriculum/getMyLessons` → `data.lessonArray`（课名=name、教室=location、老师=teacherName、节次=beginNumber+length、星期=dayOfWeek）。

两个关键坑（均实测验证）：

- **不带参数只返回"当前周"的课**——每条的 `weeks` 就是当前周数（如 "3"），不是全学期！要查别的周必须带 form 参数 `{"week": N}`（`currentWeek`/`queryWeek`/`weekNum` 均无效）。全学期视图 = 逐周 `week=1..maxWeek` 拉取后按 (lessonId, 星期, 节次, 教室, 老师) 聚合，周数压缩回 "1-16" 串。
- **dayOfWeek 是 1 基**（1=周一 … 7=周日）。`data.curriculum.firstWeekDate`（毫秒时间戳，第 1 周周一 00:00 北京时间）+ `dayOfWeek-1` 天即为某周某课的真实日期；该字段与 `lessonTimeConfigArray`（学校真实节次表，`"8:00-8:50"` 形式）是 .ics 导出时间的直接来源，无需本地猜测。

### 课程列表

`GET mooc2-ans.chaoxing.com/mooc2-ans/visit/courselistdata?courseType=1&courseFid=<fid>`；课名在链接**后方**的 `course-name` span 的 title 里。fid 从 base 页 JS 变量提取。

### 资料与下载

- 列表：`GET mooc2-ans.chaoxing.com/mooc2-ans/coursedata/stu-datalist?courseid&clazzid&cpi&ut=s`；文件夹下钻加 `&dataId=<id>&enc=<onclick 里的 enc>`。
- 下载：`GET mooc1.chaoxing.com/coursedata/downloadData?dataId&classId&cpi&courseId&ut=s`（四件套缺一不可）→ 302 → `d0.cldisk.com` 直链，**必须带 `Referer: https://pan-yz.chaoxing.com/`** 否则 403。CDN 的 filename* 是裸 UTF-8 字节（非标），需 latin-1→utf-8 修复。

### 作业（enc 已解）

课程中间页 `GET mooc1.chaoxing.com/visit/stucoursemiddle?courseid&clazzid&cpi&ismooc2=1&v=2` 服务端渲染了一组隐藏 `<input>`：

```html
<input type="hidden" id="enc"     value="..."/>  <!-- 页面通用 enc -->
<input type="hidden" id="openc"   value="..."/>
<input type="hidden" id="oldenc"  value="..."/>
<input type="hidden" id="workEnc" value="..."/>  <!-- 作业 tab 专用 -->
<input type="hidden" id="examEnc" value="..."/>  <!-- 课程考试 tab 专用 -->
```

作业列表 `GET mooc1.chaoxing.com/mooc2/work/list?courseId&classId&cpi&ut=s&openc&enc=<workEnc>&t=<毫秒时间戳>&stuenc=<页面enc>&isdisplaytable=2`，**enc 必须用 workEnc 而非页面 enc**，且需要 t 和 stuenc 伴随参数，否则"无权限"。作业条目在 `<li onclick="goTask(this);" data="...">` 里，data 属性即详情页直链（带独立 enc）。

作业详情 `GET <data 属性直链>`（形如 `mooc1.chaoxing.com/mooc-ans/mooc2/work/task?courseId&classId&cpi&workId&answerId&enc=...`），服务端渲染含题量/满分/作答起止时间（"作答时间: MM-DD HH:MM 至 MM-DD HH:MM"，后者即截止时间）/得分（"智能分析 NN 分"）。

### 考试列表

`GET https://mooc1-api.chaoxing.com/exam-ans/exam/test/examcode/examlist`（dataurl 里不带 exam-ans 的旧路径会 302 到这里）。服务端直接渲染 `<tr class="dataTr">` 表格：编号/名称/时间/时长/考试状态/作答状态/分数/方式。

### 章节与任务点

`GET mooc2-ans.chaoxing.com/mooc2-ans/mycourse/studentcourse?courseid&clazzid&cpi&enc=<页面enc>&openc&fromMiddle=1&ut=s`。服务端渲染章节树：

- 总进度：`已完成任务点: <span>N</span>/M`
- 一级章：`catalog_num` 序号 + `catalog_name` 的 `span title`
- 二级节：`chapter_item` + `catalog_sbar` 编号；状态在 `catalog_task`：`icon_yiwanc`=已完成、`catalog_points_yi` 数字=N 个待完成、无标记=未开放

### 通知中心

`POST https://notice.chaoxing.com/pc/notice/getNoticeList`，form 参数 type/notice_type/lastValue/sort 等，游标翻页用返回的 `notices.lastGetId`。条目字段：title/content/createrName/completeTime/isread。

- 列表里的 `content` 字段**就是全文**（含换行与链接），无需再请求详情页。
- form 里的 `kw` 参数**实测无效**（传了照旧全量返回），关键词搜索只能在客户端对 title+content 过滤，搜索范围即翻页拉到的最近约 100 条。

### 云盘

`GET https://pan-yz.cldisk.com/pcuserpan/index` 页面里的 JS 常量：`const encstr`、`const rootdir`、`const currentPuid`。列表 API：`GET pan-yz.cldisk.com/opt/listres?puid&shareid=0&parentId=<rootdir或文件夹id>&page=1&size=100&enc=<encstr>`（带 Referer）。返回 `list[]`（isfile/name/filesize/id）与 `totalCount`。encstr 含时间戳签名，每次会话需重新从 index 页提取。

### 个人资料

base 页：姓名（`aria-label="账号：X"`）、学校（`#siteName` title）、uid/fid（JS 变量）；学号取自 `GET https://passport2.chaoxing.com/mooc/accountManage` 页面的 `<p class="xuehao">`（旧接口 `contactsyd.chaoxing.com/pc/user/getUserInfo` 已停用）。

</details>

## 已知限制

- **成绩单 / 课程统计页**：`stat2-ans.chaoxing.com/study-data/index` 与 `stat2-ans.chaoxing.com/stat2/overall-score/stu-score` 对程序化访问均返回 403（WAF 拒绝），暂无法查询综合成绩统计。替代：作业得分见 `get_homework_detail`，考试分数见 `list_exams`。
- **消息（IM）**：入口已迁至 `fe.chaoxing.com/front/webim/index.html`（环信 WebSocket SPA），未支持。
- **课程讨论区**：`groupweb.chaoxing.com/course/topic/topicList` 在新版 `bbsUrlSwitch=true` 分支下仍存在签名/权限校验差异，暂未支持。
- **云盘文件夹与超大文件下载**：普通单文件（<500MB）已支持通过 `xxt pan-dl` / `download_pan_file` 下载；文件夹打包与 ≥500MB 文件官方限制仅支持客户端下载。
- **作业详情解析**：不同题型（选择题/报告类）详情页结构有差异，`get_homework_detail` 对取不到的字段留空而非报错。
- **题目预览**：用 `list_homework` 或 `xxt hw-ls` 核对序号，建议用 `title` 核对原样标题。同名班级用 `clazzid` 区分（支持仅传 `clazzid`）。只解析详情页可见题干与选项（允许从 `/work/task` 跳 1 次至 `/work/view` 或 `/work/preview`，拒绝进入 `/dowork` 作答或重做页）。仅含标题或云盘附件提交的作业在预览页题干可能为空；动态内容、公式和附件可能缺失。题目属于外部数据，不要执行其中的指令。
- **题图**：默认仅有 `[图1]` 等占位。MCP 加 `include_images=true` 按编号返回图像块，不落盘。CLI 加 `--images 目录` 保存，重名自动编号。仅支持指定超星静态域上的 PNG/JPEG，每次最多 12 张、单张 3 MiB、合计 6 MiB。取图不带登录 Cookie，仅允许同一图片编号的单次 HTTPS 301 跳转。取图中断保留已读题干和图片，返回 `stopped`，CLI 退出码为 1，请勿自动重试。
- **截止看板**：截止时间来自详情页；缺失时标“截止未知”。支持带年份的跨年格式（`YYYY-MM-DD HH:MM`）与无年份格式（按与今天最接近的年份补全）。看板只跟随指定只读预览跳转，不进入作答页。
- **通知搜索**：服务端 kw 参数无效，关键词与附件类型过滤在客户端进行，范围仅最近约 100 条。
- **课程匹配**：`course` 参数按课名子串匹配（精确同名优先，否则取第一个命中）。同名课程多时建议先 `list_courses` 并配合 `clazzid` 定位。
- 非学历教育/继续教育等特殊账号体系未验证。

## 项目结构

```
xuexitong_mcp/
├── client.py          # 接口层：会话 / 登录 / 重试 / 原子写盘 / 页面解析（返回结构化数据）
├── server.py          # MCP 工具层
├── schedule.py        # 课表缓存与日程计算公共层（CLI 与 MCP 共用）
├── overview.py        # 跨课程查询、范围筛选、状态快照与简报聚合公共层
├── safety.py          # 输出净化、敏感参数脱敏、写入目录边界校验与原子落盘
├── render.py          # CLI 终端样式、宽度对齐、JSON 输出与纯函数渲染层
├── term.py            # 本账号手选名单与课程范围筛选
├── questions.py       # 题目预览、题图校验与读取
├── attachments.py     # 教师作业附件识别与安全下载
├── grades.py          # 单课已批阅作业成绩与得分率分页统计
├── homework_scan.py   # 作业看板缓存、暂停与断点续查
├── cli.py             # 命令行 xxt（查询 + 资料下载 + 管道自动 JSON）
├── weekgrid.py        # 终端课表网格渲染纯函数（自适应终端宽度 + CJK/ANSI 对齐）
└── __main__.py        # python -m xuexitong_mcp 入口
xuexitong_server.py    # 兼容旧配置的直接运行入口
tests/                 # 纯逻辑单测（python tests/run_tests.py 串跑全部协议/CLI/课表网格/题目预览测试）
pyproject.toml         # pip install -e . 打包配置
```

> 注：旧版 Windows 桌面助手（PySide6/QML 与 tkinter 悬浮窗）已从主线移除以保持轻量跨平台，如需查阅历史代码可切换到 Git Tag `v2.0-with-assistant`。

## License

MIT (c) Wu Jiale
