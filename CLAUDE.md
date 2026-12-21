# xuexitong-cli 项目规范（v4.0 三件套产品化）

## 定位

学习通只读三件套：命令行 CLI（`xxt`）+ MCP 服务器（agent 侧数据接口）+ 常驻桌面小窗（用户侧产品）。
核心承诺：**用户不再打开学习通 App/网页**，消息、作业、资料更新自动送达。

## 分层架构

```
xuexitong_mcp/
  client.py      # 协议层（成熟，勿大改）：登录/课表/作业/资料/通知/进度 + 原子写盘/数据目录解析
  cli.py         # 命令行 xxt（只读查询 + 资料下载 + 管道自动 JSON）
  weekgrid.py    # 终端课表网格纯函数（自适应终端宽度 + CJK/ANSI 对齐）
  widget.py      # 课表纯函数 + 旧版 tkinter 悬浮窗兼容入口（不认 weeks 串，见 snapshot.week_lessons）
  server.py      # MCP 服务器（16 工具），只依赖 client
assistant/
  paths.py       # 用户数据目录定位（XXT_HOME > PyInstaller exe 目录 > 源码根）
  app.py         # 主程序：QML 小窗 + 详情窗 + 托盘 + 巡检 worker + 60s 心跳
  watcher.py     # 巡检引擎：定时全量扫描 → 增量对比 → 分级告警
  watch.py       # 无 GUI 巡检入口（headless）
  store.py       # 状态库：基线/时间线/课表缓存/DDL缓存/提醒状态/已读（全锁化 + 原子落盘）
  classify.py    # 新增内容判定：作业/DDL/通知/资料，关键词+文件内容
  reminders.py   # DDL 渐进提醒 + 预备铃（check_classup）
  notify.py      # 通知通道：Windows Toast + 可选邮件
  snapshot.py    # 快照组装：今日课（week_lessons 按周过滤！）/周网格/DDL 视图 + 深浅课程色板
  ui/
    bridge.py=小窗数据桥；detail_bridge.py=详情窗桥；
    detail.py=settings.json 读写与自启注册；theme.py=系统深浅色探测与色板
    qml/         # Main.qml(壳) + TodayPage/WeekPage/HwPage/EventsPage
                 # + DetailWindow.qml(动态/作业/考试/通知/设置)
                 # + ExamPage/NoticePage + Logo/Glyphs + Theme 单例（浅色/深色/跟随系统）
```

## 硬约束

- **只读**：对学习通只做查询，绝无签到/刷课/答题类写入
- **凭据**：config.json / session_cookies.json / settings.json / store.json /
  widget_geometry.json 不进 git；SMTP 授权码等敏感凭据存本机私有凭据文件
  （如 `~/.zcode/credentials.md`）或运行期 `settings.json`，代码只读配置不硬编码
- **巡检风控**："温和人类"水平（默认 30 分钟一轮，全量每天 ≤2 次）；
  一轮扫描只拉一次全学期课表（watcher 拉，快照层只读缓存）
- **UI 框架**：PySide6 + QML（小窗 `Main.qml` + 详情窗 `DetailWindow.qml`）；tkinter `widget.py` 仅兼容入口
- **打包**：PyInstaller onedir（`XuexitongAssistant.spec` 打包 `assistant/ui/qml` 资源），产物 dist/ 不进 git；自用走 venv + bat

## UI 规范（v4.0 FLstyle，支持浅色 / 深色 / 跟随系统）

- **色板 = FLstyle 分层 tokens（`Theme.qml` 单例）**：支持 `auto`（按 Windows 注册表 `AppsUseLightTheme` 解析）/ `light` / `dark` 三态；卡片靠灰阶填充与背景分层、无实线边框；主色只点缀当前项/交互态/唯一主动作；浅色与深色前景色及 12 组课程身份色均满足 WCAG AA 4.5:1；严禁在页面 QML 硬编码 `#FFFFFF`
- **小窗结构**：迷你条(360×64)点击展开(360×540)=顶栏+四标签页
  （今天/课表/作业/动态）+页脚；课程行手风琴展开；周网格今天列高亮；
  Today 页考试横幅（有待考才出现）
- **详情窗 = QML DetailWindow.qml 五标签页**（动态/作业/考试/通知/设置，
  assistant/ui/detail_bridge.py 桥接）；考试页下半区挂任务点完成度
- **动效**：进场弹 220-260ms（BezierCurve ccEnter/popBack）、退场快 150ms、
  spring 3.5/0.14；模型级数据不变不重发信号（防每分钟闪烁）
- **课表数据纪律**：全学期缓存按 `weeks` 周次串过滤后才喂 lesson_rows
  （`snapshot.week_lessons`），空周=真空（考试周不显示幽灵课）
- **QML 纪律（踩过的坑）**：定位器(Row/Column)子项禁用 anchors（整行文字
  会消失）；帧内控件 Menu/Popup 会幽灵半开（自绘菜单）；离屏 grabWindow
  拿空帧（截图必须屏幕合成+置顶）；Row 里的固定宽 spacer 会把右端按钮
  挤出窗口（锚右）
- **巡检增量源**（store 基线，全部首见不报）：作业标题 / 资料data_id /
  通知key / 考试key(name|时间) / 作业状态(diff_hw_status→出分/打回)；
  任务点总览每日一次（fetch_progress_overview 重，stop_check 可中断）

## 代码约定

- 中文注释；函数 docstring 一句话说明干什么
- 巡检/通知逻辑必须可在无 GUI 环境跑（headless 模式，便于测试）
- UI 文案与通知文案：学生口吻，不用"本机/经检验"式机器腔
- 网络只在 worker 线程（trigger Signal 触发，绝不直调 do_scan）；
  UI 线程只做纯缓存计算

## 验证

- `python tests/run_tests.py`：协议层单测（保持全绿）
- `python tests/test_assistant.py`：assistant 侧单测（考试/出分/任务点/基线）
- `python -m assistant.watch --once`：单轮巡检冒烟（脚本本身 headless）
- `python -m assistant.app --screenshot out.png`：迷你+四页截图（屏幕合成，
  产物 out_mini/t0..t3.png）
- UI 改动后截图过视觉复检；发布前跑 nitpick 新用户实测
