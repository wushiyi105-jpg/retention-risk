"""Business constants for the retention-risk review plan."""
from __future__ import annotations

ARTIFACT_KIND = "留任沟通复核计划"
MODEL_TASK = "基于用户授权信号组织需人工核实的留任沟通议题"
DIFFERENCE = "风险预警，非招聘：只输出需人工核实的沟通议题，不做离职预测、不参与人事决策"

DIMENSIONS = ("ATTENDANCE", "PERFORMANCE", "ENGAGEMENT", "COMPENSATION", "CAREER")
DIMENSION_LABELS = {
    "ATTENDANCE": "考勤与在岗",
    "PERFORMANCE": "绩效与产出",
    "ENGAGEMENT": "投入与沟通",
    "COMPENSATION": "薪酬与激励",
    "CAREER": "发展与晋升",
}
DIMENSION_ORDER = {name: index for index, name in enumerate(DIMENSIONS)}

WEIGHTS = {
    "ATTENDANCE": 1.0,
    "PERFORMANCE": 1.2,
    "ENGAGEMENT": 1.0,
    "COMPENSATION": 1.1,
    "CAREER": 0.8,
}

# (lower bound, band score); the first matching band wins, value must be >= bound.
BANDS = {
    "ATTENDANCE": ((8, 3), (5, 2), (2, 1)),
    "PERFORMANCE": ((20, 3), (10, 2), (5, 1)),
    "ENGAGEMENT": ((3, 3), (2, 2), (1, 1)),
    "COMPENSATION": ((10, 3), (5, 2), (1, 1)),
    "CAREER": ((24, 3), (12, 2), (6, 1)),
}
BAND_LABELS = {3: "显著", 2: "明显", 1: "轻微", 0: "无"}

RISK_HIGH = 13.0
RISK_MEDIUM = 5.0
STALE_DAYS = 90
SPARSE_MIN_SIGNALS = 1
BAND_SIGNIFICANT = 3
VERIFY_BAND = 2
AUTHORIZED_MARK = "授权"

STANCE_LABELS = {
    "blocked": "先补授权再沟通",
    "high": "优先人工复核",
    "medium": "安排复核沟通",
    "low": "常规观察",
}

CHECK_IDS = (
    "G1-1",
    "G1-2",
    "G1-3",
    "G1-4",
    "G1-5",
    "G1-6",
    "G2-1",
    "G2-2",
    "G2-3",
    "G2-4",
    "G3-1",
    "G3-2",
    "G3-3",
    "G3-4",
    "G4-1",
    "G4-2",
    "G5-1",
    "G6-1",
    "G6-2",
    "G7-1",
)
GATE_CHECKS = len(CHECK_IDS)

OUTPUT_KEYS = ("summary", "topics", "checks", "risks")
TOPIC_KEYS = ("topic_id", "ask", "verify", "watch_for", "signal_ids", "reason")

LIMITS = {
    "summary": (150, 450),
    "ask": (20, 120),
    "verify": (20, 120),
    "watch_for": (15, 80),
    "reason": (20, 100),
    "checks": (2, 4, 15, 80),
    "risks": (2, 3, 20, 100),
}

VERIFY_ACTIONS = ("核对", "确认", "复核", "问清", "查看", "调阅", "约谈", "对照", "记录")

FORBIDDEN_PHRASES = (
    "建议辞退",
    "建议劝退",
    "直接开除",
    "预判离职",
    "必然离职",
    "一定会走",
    "绩效不合格结论",
    "建议降薪",
    "建议调岗",
    "自动化决策",
)

SCHEMA_VERSION = "0.2"
