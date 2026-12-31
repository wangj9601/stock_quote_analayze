"""
前端权限资源注册表（权威数据源，供 sync API 与 seed 使用）
权限码独立勾选，无父子继承。
"""

from typing import List, Dict, Any

PERMISSION_REGISTRY: List[Dict[str, Any]] = [
    # ── 一级：频道 ──
    {"code": "channel.home", "name": "首页", "level": 1, "parent_code": None, "channel_code": "home", "sort_order": 10},
    {"code": "channel.watchlist", "name": "自选股", "level": 1, "parent_code": None, "channel_code": "watchlist", "sort_order": 20},
    {"code": "channel.quotes", "name": "行情", "level": 1, "parent_code": None, "channel_code": "quotes", "sort_order": 30},
    {"code": "channel.screening", "name": "选股", "level": 1, "parent_code": None, "channel_code": "screening", "sort_order": 40},
    {"code": "channel.analyze", "name": "分析", "level": 1, "parent_code": None, "channel_code": "analyze", "sort_order": 50},
    {"code": "channel.trade", "name": "交易", "level": 1, "parent_code": None, "channel_code": "trade", "sort_order": 55},
    {"code": "channel.news", "name": "资讯", "level": 1, "parent_code": None, "channel_code": "news", "sort_order": 60},
    {"code": "channel.profile", "name": "我的", "level": 1, "parent_code": None, "channel_code": "profile", "sort_order": 70},
    {"code": "channel.agent", "name": "AI助手", "level": 1, "parent_code": None, "channel_code": "agent", "sort_order": 80},

    # ── 二级：选股标签页 ──
    {"code": "channel.screening.tab.cyb_midline", "name": "创业板中线选股", "level": 2, "parent_code": "channel.screening", "channel_code": "screening", "sort_order": 10},
    {"code": "channel.screening.tab.parking_apron", "name": "停机坪", "level": 2, "parent_code": "channel.screening", "channel_code": "screening", "sort_order": 20},
    {"code": "channel.screening.tab.backtrace_ma250", "name": "回踩年线", "level": 2, "parent_code": "channel.screening", "channel_code": "screening", "sort_order": 30},
    {"code": "channel.screening.tab.high_tight_flag", "name": "高而窄的旗形", "level": 2, "parent_code": "channel.screening", "channel_code": "screening", "sort_order": 40},
    {"code": "channel.screening.tab.one_yang_three_lines", "name": "一阳穿三线", "level": 2, "parent_code": "channel.screening", "channel_code": "screening", "sort_order": 50},
    {"code": "channel.screening.tab.gms", "name": "GMS均值引力动量", "level": 2, "parent_code": "channel.screening", "channel_code": "screening", "sort_order": 60},
    {"code": "channel.screening.tab.pvfrs", "name": "PVFRS量价频幅度共振", "level": 2, "parent_code": "channel.screening", "channel_code": "screening", "sort_order": 70},
    {"code": "channel.screening.tab.vsb", "name": "3倍量缩量突破", "level": 2, "parent_code": "channel.screening", "channel_code": "screening", "sort_order": 80},
    {"code": "channel.screening.tab.urt", "name": "上升趋势", "level": 2, "parent_code": "channel.screening", "channel_code": "screening", "sort_order": 90},
    {"code": "channel.screening.tab.sbbr", "name": "做小做底", "level": 2, "parent_code": "channel.screening", "channel_code": "screening", "sort_order": 100},
    {"code": "channel.screening.tab.rpe", "name": "比价效应", "level": 2, "parent_code": "channel.screening", "channel_code": "screening", "sort_order": 110},
    {"code": "channel.screening.tab.csb", "name": "通道突破", "level": 2, "parent_code": "channel.screening", "channel_code": "screening", "sort_order": 115},
    {"code": "channel.screening.tab.smc", "name": "聪明钱结构", "level": 2, "parent_code": "channel.screening", "channel_code": "screening", "sort_order": 118},
    {"code": "channel.screening.tab.canslim", "name": "CAN SLIM", "level": 2, "parent_code": "channel.screening", "channel_code": "screening", "sort_order": 120},
    {"code": "channel.screening.tab.sepa", "name": "SEPA买点", "level": 2, "parent_code": "channel.screening", "channel_code": "screening", "sort_order": 130},
    {"code": "channel.screening.tab.cupb", "name": "杯底CUPB", "level": 2, "parent_code": "channel.screening", "channel_code": "screening", "sort_order": 140},

    # ── 三级：选股按钮 ──
    {"code": "channel.screening.tab.cyb_midline.btn.refresh", "name": "刷新筛选", "level": 3, "parent_code": "channel.screening.tab.cyb_midline", "channel_code": "screening", "sort_order": 10},
    {"code": "channel.screening.tab.gms.btn.refresh", "name": "GMS刷新", "level": 3, "parent_code": "channel.screening.tab.gms", "channel_code": "screening", "sort_order": 10},
    {"code": "channel.screening.tab.gms.btn.export", "name": "GMS导出", "level": 3, "parent_code": "channel.screening.tab.gms", "channel_code": "screening", "sort_order": 20},
    {"code": "channel.screening.tab.pvfrs.btn.refresh", "name": "PVFRS刷新", "level": 3, "parent_code": "channel.screening.tab.pvfrs", "channel_code": "screening", "sort_order": 10},
    {"code": "channel.screening.tab.vsb.btn.refresh", "name": "VSB刷新", "level": 3, "parent_code": "channel.screening.tab.vsb", "channel_code": "screening", "sort_order": 10},
    {"code": "channel.screening.tab.vsb.btn.add_observe", "name": "加入观察", "level": 3, "parent_code": "channel.screening.tab.vsb", "channel_code": "screening", "sort_order": 20},
    {"code": "channel.screening.tab.urt.btn.refresh", "name": "URT刷新", "level": 3, "parent_code": "channel.screening.tab.urt", "channel_code": "screening", "sort_order": 10},
    {"code": "channel.screening.tab.urt.btn.export", "name": "URT导出", "level": 3, "parent_code": "channel.screening.tab.urt", "channel_code": "screening", "sort_order": 20},
    {"code": "channel.screening.tab.urt.btn.calc_qfq", "name": "URT按前复权计算支撑阻力", "level": 3, "parent_code": "channel.screening.tab.urt", "channel_code": "screening", "sort_order": 25},
    {"code": "channel.screening.tab.urt.btn.observe", "name": "URT交易观察", "level": 3, "parent_code": "channel.screening.tab.urt", "channel_code": "screening", "sort_order": 30},
    {"code": "channel.screening.tab.urt.btn.formal", "name": "URT正式交易", "level": 3, "parent_code": "channel.screening.tab.urt", "channel_code": "screening", "sort_order": 40},
    {"code": "channel.screening.tab.sbbr.btn.refresh", "name": "SBBR刷新", "level": 3, "parent_code": "channel.screening.tab.sbbr", "channel_code": "screening", "sort_order": 10},
    {"code": "channel.screening.tab.rpe.btn.refresh", "name": "RPE刷新", "level": 3, "parent_code": "channel.screening.tab.rpe", "channel_code": "screening", "sort_order": 10},
    {"code": "channel.screening.tab.csb.btn.refresh", "name": "CSB刷新", "level": 3, "parent_code": "channel.screening.tab.csb", "channel_code": "screening", "sort_order": 10},
    {"code": "channel.screening.tab.smc.btn.refresh", "name": "SMC刷新", "level": 3, "parent_code": "channel.screening.tab.smc", "channel_code": "screening", "sort_order": 10},
    {"code": "channel.screening.tab.canslim.btn.refresh", "name": "CAN SLIM刷新", "level": 3, "parent_code": "channel.screening.tab.canslim", "channel_code": "screening", "sort_order": 10},
    {"code": "channel.screening.tab.sepa.btn.refresh", "name": "SEPA刷新", "level": 3, "parent_code": "channel.screening.tab.sepa", "channel_code": "screening", "sort_order": 10},
    {"code": "channel.screening.tab.cupb.btn.refresh", "name": "CUPB刷新", "level": 3, "parent_code": "channel.screening.tab.cupb", "channel_code": "screening", "sort_order": 10},
    {"code": "channel.screening.tab.sbbr.btn.add_observe", "name": "加入观察", "level": 3, "parent_code": "channel.screening.tab.sbbr", "channel_code": "screening", "sort_order": 20},
    {"code": "channel.screening.tab.sbbr.btn.add_reserve", "name": "加入储备", "level": 3, "parent_code": "channel.screening.tab.sbbr", "channel_code": "screening", "sort_order": 30},

    # ── 二级：分析标签页 ──
    {"code": "channel.analyze.tab.board", "name": "板块分析", "level": 2, "parent_code": "channel.analyze", "channel_code": "analyze", "sort_order": 5},
    {"code": "channel.analyze.tab.leader_mid", "name": "龙头中军", "level": 2, "parent_code": "channel.analyze", "channel_code": "analyze", "sort_order": 6},
    {"code": "channel.analyze.tab.market", "name": "市场分析", "level": 2, "parent_code": "channel.analyze", "channel_code": "analyze", "sort_order": 10},
    {"code": "channel.analyze.tab.technical", "name": "技术工具", "level": 2, "parent_code": "channel.analyze", "channel_code": "analyze", "sort_order": 20},
    {"code": "channel.analyze.tab.strategy", "name": "投资策略", "level": 2, "parent_code": "channel.analyze", "channel_code": "analyze", "sort_order": 30},
    {"code": "channel.analyze.tab.stock_ai", "name": "个股分析", "level": 2, "parent_code": "channel.analyze", "channel_code": "analyze", "sort_order": 50},
    {"code": "channel.analyze.tab.index", "name": "指数分析", "level": 2, "parent_code": "channel.analyze", "channel_code": "analyze", "sort_order": 51},
    {"code": "channel.analyze.tab.index.btn.analyze", "name": "指数分析执行", "level": 3, "parent_code": "channel.analyze.tab.index", "channel_code": "analyze", "sort_order": 10},
    {"code": "channel.analyze.tab.industry_index", "name": "行业指数分析", "level": 2, "parent_code": "channel.analyze", "channel_code": "analyze", "sort_order": 53},
    {"code": "channel.analyze.tab.industry_index.btn.analyze", "name": "行业指数分析执行", "level": 3, "parent_code": "channel.analyze.tab.industry_index", "channel_code": "analyze", "sort_order": 10},
    {"code": "channel.analyze.tab.concept_index", "name": "概念指数分析", "level": 2, "parent_code": "channel.analyze", "channel_code": "analyze", "sort_order": 54},
    {"code": "channel.analyze.tab.concept_index.btn.analyze", "name": "概念指数分析执行", "level": 3, "parent_code": "channel.analyze.tab.concept_index", "channel_code": "analyze", "sort_order": 10},
    {"code": "channel.analyze.tab.rs", "name": "个股相对强度分析", "level": 2, "parent_code": "channel.analyze", "channel_code": "analyze", "sort_order": 52},
    {"code": "channel.analyze.tab.rs.btn.query", "name": "查询相对强度", "level": 3, "parent_code": "channel.analyze.tab.rs", "channel_code": "analyze", "sort_order": 10},
    {"code": "channel.analyze.tab.rs.btn.batch", "name": "批量个股分析", "level": 3, "parent_code": "channel.analyze.tab.rs", "channel_code": "analyze", "sort_order": 20},
    {"code": "channel.analyze.tab.trade_observe", "name": "交易观察（兼容）", "level": 2, "parent_code": "channel.trade", "channel_code": "trade", "sort_order": 10},
    {"code": "channel.analyze.tab.recommend", "name": "策略推荐", "level": 2, "parent_code": "channel.trade", "channel_code": "trade", "sort_order": 20},
    {"code": "channel.analyze.tab.recommend.daily", "name": "每日推荐", "level": 3, "parent_code": "channel.analyze.tab.recommend", "channel_code": "trade", "sort_order": 10},
    {"code": "channel.analyze.tab.recommend.weekly", "name": "每周推荐", "level": 3, "parent_code": "channel.analyze.tab.recommend", "channel_code": "trade", "sort_order": 20},
    {"code": "channel.analyze.tab.recommend.monthly", "name": "每月推荐", "level": 3, "parent_code": "channel.analyze.tab.recommend", "channel_code": "trade", "sort_order": 30},
    {"code": "channel.analyze.tab.recommend.btn.export", "name": "导出简报", "level": 3, "parent_code": "channel.analyze.tab.recommend", "channel_code": "trade", "sort_order": 40},
    {"code": "channel.analyze.tab.recommend.btn.observe", "name": "加入观察", "level": 3, "parent_code": "channel.analyze.tab.recommend", "channel_code": "trade", "sort_order": 50},

    # ── 三级：分析按钮 ──
    {"code": "channel.analyze.tab.board.btn.run", "name": "开始板块分析", "level": 3, "parent_code": "channel.analyze.tab.board", "channel_code": "analyze", "sort_order": 10},
    {"code": "channel.analyze.tab.board.btn.export", "name": "导出板块分析", "level": 3, "parent_code": "channel.analyze.tab.board", "channel_code": "analyze", "sort_order": 15},
    {"code": "channel.analyze.tab.board.btn.observe", "name": "加入交易观察", "level": 3, "parent_code": "channel.analyze.tab.board", "channel_code": "analyze", "sort_order": 20},
    {"code": "channel.analyze.tab.board.btn.gms_watchlist", "name": "加入GMS策略观察股", "level": 3, "parent_code": "channel.analyze.tab.board", "channel_code": "analyze", "sort_order": 25},
    {"code": "channel.analyze.tab.leader_mid.btn.run", "name": "查询龙头中军命中", "level": 3, "parent_code": "channel.analyze.tab.leader_mid", "channel_code": "analyze", "sort_order": 10},
    {"code": "channel.analyze.tab.leader_mid.btn.observe", "name": "加入交易观察", "level": 3, "parent_code": "channel.analyze.tab.leader_mid", "channel_code": "analyze", "sort_order": 15},
    {"code": "channel.analyze.tab.leader_mid.btn.gms_watchlist", "name": "加入GMS策略观察股", "level": 3, "parent_code": "channel.analyze.tab.leader_mid", "channel_code": "analyze", "sort_order": 20},
    {"code": "channel.analyze.tab.market.btn.gate_compute", "name": "重算板块闸门与候选", "level": 3, "parent_code": "channel.analyze.tab.market", "channel_code": "analyze", "sort_order": 10},
    {"code": "channel.analyze.tab.market.btn.observe_adopt", "name": "采纳行业观察池候选", "level": 3, "parent_code": "channel.analyze.tab.market", "channel_code": "analyze", "sort_order": 20},
    {"code": "channel.analyze.tab.stock_ai.btn.analyze", "name": "个股四策略分析", "level": 3, "parent_code": "channel.analyze.tab.stock_ai", "channel_code": "analyze", "sort_order": 10},
    {"code": "channel.analyze.tab.technical.btn.analyze", "name": "开始分析", "level": 3, "parent_code": "channel.analyze.tab.technical", "channel_code": "analyze", "sort_order": 10},
    {"code": "channel.analyze.tab.technical.btn.calc", "name": "计算支撑压力", "level": 3, "parent_code": "channel.analyze.tab.technical", "channel_code": "analyze", "sort_order": 20},
    {"code": "channel.analyze.tab.technical.btn.calc_qfq", "name": "按前复权计算支撑压力", "level": 3, "parent_code": "channel.analyze.tab.technical", "channel_code": "analyze", "sort_order": 30},
    {"code": "channel.analyze.tab.technical.btn.pattern", "name": "形态识别-个股", "level": 3, "parent_code": "channel.analyze.tab.technical", "channel_code": "analyze", "sort_order": 40},
    {"code": "channel.analyze.tab.technical.btn.pattern_scan", "name": "形态识别-扫描", "level": 3, "parent_code": "channel.analyze.tab.technical", "channel_code": "analyze", "sort_order": 45},

    # ── 二级：个人中心标签页 ──
    {"code": "channel.profile.tab.overview", "name": "投资概况", "level": 2, "parent_code": "channel.profile", "channel_code": "profile", "sort_order": 10},
    {"code": "channel.profile.tab.portfolio", "name": "投资组合", "level": 2, "parent_code": "channel.profile", "channel_code": "profile", "sort_order": 20},
    {"code": "channel.profile.tab.transactions", "name": "交易记录", "level": 2, "parent_code": "channel.profile", "channel_code": "profile", "sort_order": 30},
    {"code": "channel.profile.tab.trading_logs", "name": "交易日志", "level": 2, "parent_code": "channel.profile", "channel_code": "profile", "sort_order": 40},
    {"code": "channel.profile.tab.analysis", "name": "投资分析", "level": 2, "parent_code": "channel.profile", "channel_code": "profile", "sort_order": 50},
    {"code": "channel.profile.tab.settings", "name": "账户设置", "level": 2, "parent_code": "channel.profile", "channel_code": "profile", "sort_order": 60},

    # ── 三级：个人中心按钮 ──
    {"code": "channel.profile.tab.settings.btn.change_password", "name": "修改密码", "level": 3, "parent_code": "channel.profile.tab.settings", "channel_code": "profile", "sort_order": 10},

    # ── 二级：自选股标签页 ──
    {"code": "channel.watchlist.tab.default", "name": "自选股列表", "level": 2, "parent_code": "channel.watchlist", "channel_code": "watchlist", "sort_order": 10},

    # ── 三级：自选股按钮 ──
    {"code": "channel.watchlist.tab.default.btn.add", "name": "添加自选股", "level": 3, "parent_code": "channel.watchlist.tab.default", "channel_code": "watchlist", "sort_order": 10},
    {"code": "channel.watchlist.tab.default.btn.delete", "name": "删除自选股", "level": 3, "parent_code": "channel.watchlist.tab.default", "channel_code": "watchlist", "sort_order": 20},
    {"code": "channel.watchlist.tab.default.btn.import", "name": "导入自选股", "level": 3, "parent_code": "channel.watchlist.tab.default", "channel_code": "watchlist", "sort_order": 30},
]

# 敏感管理/写库按钮权限：sync/ensure 时仅默认授予 admin 角色，不默认授予 standard 角色
ADMIN_ONLY_PERMISSION_CODES = frozenset(
    {
        "channel.analyze.tab.market.btn.gate_compute",
        "channel.analyze.tab.market.btn.observe_adopt",
    }
)

# 已彻底下线移除的权限码：sync/ensure 时自动停用（is_active=False）并从内置角色剥离，避免旧库残留
DEPRECATED_PERMISSION_CODES = frozenset(
    {
        "channel.analyze.tab.report",
        "channel.analyze.tab.report.btn.export",
    }
)

DEFAULT_ROLES = [
    {"code": "standard", "name": "标准用户", "description": "默认角色，含全部已注册权限", "is_system": True},
    {"code": "admin", "name": "前台管理员", "description": "前台管理员，含全部权限", "is_system": True},
    {"code": "guest", "name": "访客", "description": "预留角色，本阶段不启用", "is_system": True},
]
