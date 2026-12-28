# -*- coding: utf-8 -*-
r"""直接运行入口（兼容旧 MCP 配置写法）。

旧版 MCP 配置直接指向本文件；实际实现已重构为 xuexitong_mcp/ 包
（client.py 接口层 + server.py 工具层），行为与旧单文件版兼容。
新装推荐用 `pip install -e .` 后运行 `xuexitong-mcp` 或 `python -m xuexitong_mcp`。

工具总览：
    login                  登录并持久化会话
    get_status             本机状态（数据目录/凭据/缓存/教学周，零网络）
    get_profile            个人资料（姓名/学号/学校/uid/fid/学期）
    get_today_schedule     今日课表（优先本地缓存）
    get_next_lesson        下一节课与倒计时（跨天跨周）
    get_daily_brief        今日简报（课表 + 下节课 + 近期截止 + 最新通知）
    get_schedule           本学期课表（可选按周过滤；周过滤时显示真实日期）
    export_schedule_ics    课表导出 .ics 日历（学校真实节次时间，含课前提醒）
    list_courses           我学的课程列表
    list_term_courses      查看课程序号和本学期手选名单
    set_term_courses       按序号替换本地手选名单
    clear_term_courses     清空手选名单，恢复默认筛选
    list_materials         课程资料区（支持文件夹下钻）
    find_materials         资料区按关键词递归搜索
    download_material      下载资料文件（流式写盘）
    get_homework_grades    单门课已公布的作业成绩与得分率
    list_homework          课程作业列表（含提交状态与进度）
    get_homework_detail    单份作业详情（题量/满分/作答起止时间/得分）
    get_homework_questions 预览作业题干、选项和题图
    download_homework_attachment 下载预览中的教师附件
    get_homework_deadlines 未交作业截止看板（按紧急排序）
    list_course_activities 课堂活动记录（签到/随堂测验/投票/抢答）
    list_course_notices    课程公告与课程介绍弹窗
    list_wrong_questions   课程错题集查询
    list_exams             考试安排
    list_chapters          课程章节与任务点完成进度
    get_progress_overview  课程任务点进度总览（未完成多的在前）
    list_notices           通知中心（支持关键词/未读/附件类型过滤）
    list_pan_files         个人云盘文件列表（自动翻页）
    download_pan_file      个人云盘单文件下载（<500MB，流式写盘）

凭据三种来源（优先级从高到低）：
    1. login 工具参数
    2. 环境变量 CHAOXING_PHONE / CHAOXING_PASSWORD
    3. 同目录 config.json：{"phone": "...", "password": "..."}（不入 git）
"""

from xuexitong_mcp.server import main

if __name__ == "__main__":
    main()
