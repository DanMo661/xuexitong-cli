# xuexitong-cli 项目规范

## 定位

学习通（超星）命令行 CLI（`xxt`）+ MCP Server（Agent 数据接口），纯 Python 轻量跨平台。
（历史 Windows 桌面助手快照归档于 Git Tag `v2.0-with-assistant`。）

## 分层架构

```
xuexitong_mcp/
  client.py        # 协议层（成熟，勿大改）：登录/课表/作业/资料/通知/进度 + 原子写盘/数据目录解析
  schedule.py      # 课表缓存与日程计算公共层，CLI 与 MCP 平级复用
  overview.py      # 跨课程查询、范围筛选、状态快照与简报聚合公共层，CLI 与 MCP 共用
  safety.py        # 输出文本净化、敏感参数脱敏、写入目录边界校验与原子文本落盘
  render.py        # CLI 终端样式、东亚字符宽度对齐、JSON 序列化与纯函数渲染层
  questions.py     # 作业题目预览、HTML 清洗与题图校验读取
  attachments.py   # 教师作业附件识别与安全下载
  grades.py        # 单课已批阅作业成绩与得分率分页统计
  homework_scan.py # 作业截止看板增量缓存、验证暂停与断点续查
  cli.py           # 命令行 xxt（查询 + 资料下载 + 管道自动 JSON）
  weekgrid.py      # 终端课表网格纯函数（自适应终端宽度 + CJK/ANSI 对齐）
  term.py          # 本地手选名单，按账号隔离并按课程和班级编号筛选
  server.py        # MCP 服务器与工具注册
tests/
  run_tests.py          # 协议层 + 下载 + 安全 + MCP 核心单测入口（自动串跑全部子测试）
  test_cli.py           # CLI 解析与架构约束单测
  test_overview.py      # 跨课程查询、范围筛选、进度去重与简报聚合单测
  test_render.py        # 终端样式原语与纯函数渲染单测
  test_safety.py        # 输出净化、参数脱敏与写入目录安全单测
  test_weekgrid.py      # 终端课表网格单测
  test_questions.py     # 作业题目预览与题图安全单测
  test_attachments.py   # 教师作业附件识别与安全下载单测
  test_grades.py        # 单课作业成绩与得分率单测
  test_term.py          # 名单管理与查询范围测试
  test_homework_scan.py # 作业增量缓存与暂停续查测试
```

## 硬约束

- **凭据**：`config.json` / `session_cookies.json` / `store.json` 不进 git；代码不硬编码任何凭据或绝对个人路径。
- **跨平台轻量**：核心依赖保持精简（`requests` / `beautifulsoup4` / `pycryptodome` / `mcp`），不引入重型 GUI 或平台绑定依赖。
- **课表缓存**：CLI 全学期课表缓存落在 `store.json`（优先 `XXT_HOME` 目录，绝不写 `site-packages`），命中缓存时 `today`/`next`/`week`/`ics` 零网络。

## 代码约定

- 中文注释；函数 docstring 一句话说明干什么。
- CLI 管道/重定向自动切 JSON，退出码语义化（0 成功 / 1 一般错 / 2 未登录或参数错 / 3 9010 反爬 / 130 Ctrl+C）。

## 验证

- `python tests/run_tests.py`：全量离线单测，覆盖协议、CLI、课表网格、题目附件、成绩统计、手选名单与增量缓存，保持全绿。
