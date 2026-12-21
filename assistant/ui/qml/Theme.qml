pragma Singleton
import QtQuick

// FLstyle 工具类 token（支持浅色 / 深色 / 跟随系统）
//
// 设计宪法：结构靠灰阶表面分层，颜色只给状态（选中/成功/警告/错误/一屏唯一主动作）。
//  - 卡片 = 比背景亮一档的填充（浅色白卡浮灰页，深色深灰卡浮暗底），不画实线边框
//  - 分隔线/描边 = 前景色低透明，永不实色
//  - 彩色永不爬上背景；状态色只上文字/小图标/小 chip，不满染整卡
//  - 动效只在"值"（颜色/透明度）上渐变，从不在"位置"上做动画
//
// 兼容层：旧 token 名（cardAlt/secondary/border/muted/faint/primary* 等）全部保留。
QtObject {
    // ================= 主题状态（auto / light / dark）=================
    property string mode: "auto"
    property bool systemDark: false
    readonly property bool isDark: mode === "dark" || (mode === "auto" && systemDark)

    function setTheme(nextMode, sysDark) {
        if (sysDark !== undefined)
            systemDark = !!sysDark
        if (nextMode === "dark" || nextMode === "light" || nextMode === "auto")
            mode = nextMode
    }

    // ================= 表面五级（浅色 L95→白；深色 #16→#21→#2B→#33→#38）=================
    readonly property color page: isDark ? "#16171B" : "#F1F1F2"      // 窗口/页面底
    readonly property color card: isDark ? "#212329" : "#FFFFFF"      // 卡片：比背景亮一档
    readonly property color track: isDark ? "#2B2E36" : "#E8E8E9"     // 轨/凸块
    readonly property color well: isDark ? "#333741" : "#E1E1E2"      // 井/凹槽
    readonly property color badge: isDark ? "#383C47" : "#DEDEDF"     // 徽章/药丸底
    readonly property color primaryFg: "#FFFFFF"                      // 实心主色/危险色上的前景（QML 保留 onXxx 信号语法，故不用 onPrimary）

    // 旧名兼容映射（勿在新代码使用）
    readonly property color cardAlt: track
    readonly property color secondary: track

    // ================= 文字三级（全部稳过 WCAG AA 4.5:1）=================
    readonly property color fg: isDark ? "#F3F4F6" : "#1A1C1E"        // 标题/强调
    readonly property color fg2: isDark ? "#B4B8C2" : "#5A5A60"       // 次要（浅底 6.8:1 / 深底 7.9:1）
    readonly property color fg3: isDark ? "#8B909C" : "#68686E"       // 弱化（浅底 4.9:1 / 深底 5.6:1）
    readonly property color muted: fg2
    readonly property color faint: fg3

    // ================= 线（前景低透明，永不实色）=================
    readonly property color line: isDark
        ? Qt.rgba(1.0, 1.0, 1.0, 0.12)
        : Qt.rgba(0.102, 0.110, 0.118, 0.14)
    // line 预混到页底上的实色：专供 Rectangle.border（防高 DPI 透明描边发黑）
    readonly property color lineSolid: isDark ? "#32353E" : "#D3D4D6"
    readonly property color border: line
    readonly property color borderSoft: isDark
        ? Qt.rgba(1.0, 1.0, 1.0, 0.07)
        : Qt.rgba(0.102, 0.110, 0.118, 0.08)

    // 悬停底色（独立覆盖层，只做透明度渐变）
    readonly property color hoverOverlay: isDark
        ? Qt.rgba(1.0, 1.0, 1.0, 0.06)
        : Qt.rgba(0.910, 0.910, 0.918, 0.55)
    readonly property real shadowOpacity: isDark ? 0.34 : 0.07

    // ================= 主色 =================
    readonly property color primary: isDark ? "#3B8AF0" : "#1B6FD8"
    readonly property color primaryDeep: isDark ? "#2573D8" : "#1660B8"
    readonly property color primarySoft: isDark
        ? Qt.rgba(0.231, 0.541, 0.941, 0.18)
        : Qt.rgba(0.106, 0.435, 0.847, 0.10)
    readonly property color primaryBorder: isDark
        ? Qt.rgba(0.231, 0.541, 0.941, 0.48)
        : Qt.rgba(0.106, 0.435, 0.847, 0.40)
    readonly property color accentBright: isDark ? "#60B0FF" : "#2196F3"

    // ================= 语义色 =================
    readonly property color ok: isDark ? "#4ADE80" : "#247A29"
    readonly property color okSoft: isDark
        ? Qt.rgba(0.290, 0.871, 0.502, 0.16)
        : Qt.rgba(0.141, 0.478, 0.161, 0.10)
    readonly property color danger: isDark ? "#F05252" : "#D92014"
    readonly property color dangerSoft: isDark
        ? Qt.rgba(0.941, 0.322, 0.322, 0.18)
        : Qt.rgba(0.851, 0.125, 0.078, 0.10)
    readonly property color warn: isDark ? "#F5A623" : "#A66006"
    readonly property color warnSoft: isDark
        ? Qt.rgba(0.961, 0.651, 0.137, 0.18)
        : Qt.rgba(0.651, 0.376, 0.024, 0.10)

    // ================= 字号阶（widget 密度：9/10/11/12/13/14/16）=================
    readonly property int fsMicro: 9    // 周次轨时刻、极小注
    readonly property int fsCap: 10     // 说明/时间戳/chip
    readonly property int fsSub: 11     // 次要正文
    readonly property int fsBody: 12    // 正文/分段器
    readonly property int fsTitle: 13   // 分组标题/卡片主文
    readonly property int fsHead: 14    // 迷你条标题
    readonly property int fsPage: 16    // 详情窗页标题

    // ================= 间距阶（4 的倍数，主节奏 8/12/16）=================
    readonly property int sp1: 4
    readonly property int sp2: 8
    readonly property int sp3: 12
    readonly property int sp4: 16
    readonly property int sp5: 20
    readonly property int sp6: 24

    // ================= 圆角阶（chip·输入 8 / 菜单·浮层 12 / 卡片 16；胶囊 = 高的一半）=================
    readonly property int radiusSm: 8
    readonly property int radiusMd: 12
    readonly property int radiusLg: 16

    // ================= 动效（值渐变体系：颜色/透明度，零位移）=================
    // 缓动（cc-switch 系弹簧回弹对，用于窗口/高度等入场预算）
    readonly property var liquidBack: [0.175, 0.885, 0.32, 1.2, 1, 1]
    readonly property var popBack: [0.15, 0.85, 0.35, 1.2, 1, 1]
    readonly property var ccEnter: [0.16, 1, 0.3, 1, 1, 1]
    readonly property var ccExit: [0.4, 0, 1, 1, 1, 1]
    // 时长：hover 即现即灭 / 内容淡入 / 分段器原位迁移
    readonly property int durFast: 120
    readonly property int durFade: 160
    readonly property int durSeg: 200

    readonly property string fontFamily: "Microsoft YaHei UI"
}
