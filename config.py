"""
NBA 篮球量化预测与赛后复盘系统 — 全局配置与持久化设置（v1.0 · 0 成本开源架构）
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
CACHE_DIR = DATA_DIR / "cache"
DOCS_DIR = BASE_DIR / "docs"
DB_PATH = DATA_DIR / "nba_predictor.db"
SETTINGS_PATH = DATA_DIR / "settings.json"
MANUAL_INTEL_PATH = DATA_DIR / "manual_intel.json"

# 兄弟站互联地址（顶部一键切换 ⚽ 足球 ⇄ 🏀 NBA）
CBA_SITE_URL = "https://felix82430.github.io/cba-predictor/"
FOOTBALL_SITE_URL = "https://felix82430.github.io/football-predictor/"
NBA_SITE_URL = "https://felix82430.github.io/nba-predictor/"

# 公开实盘公证期（v1.5 盘口锚定 + 让分/大小分主推定型，2026-12-08 ~ 2026-12-21 参数封冻 14 天；12-04~12-07 归档为内测调优期明牌保留）
AUDIT_START_DATE = "2026-12-08"
AUDIT_END_DATE = "2026-12-21"

# 模型版本号
MODEL_VERSION = "nba-v1.5"

# 默认系统设置（敏感密钥仅存本地 data/settings.json 或云端 Secrets，严禁提交到公开仓库）
DEFAULT_SETTINGS: Dict[str, Any] = {
    "feishu_webhook": "",
    "feishu_secret": "",
    # 模型核心参数（已由本赛季 246 场无作弊历史滚动回测校准封板）
    "ridge_xi": 0.010,          # 指数时间衰减率（反映近期状态与轮换变化）
    "ridge_alpha": 4.5,         # 岭回归正则系数
    "elo_blend_weight": 0.38,   # 岭回归攻防模型与 NBA ELO 融合权重（0.62 岭回归 + 0.38 ELO）
    "margin_std": 13.5,         # NBA 单场净胜分标准差（经 246 场残差实测校准）
    "total_std": 18.0,          # NBA 单场总分标准差（经 246 场残差实测校准）
    "home_court_pts": 2.4,      # NBA 主场优势基准分差（近年 NBA 主场红利约 2.2~2.6 分）
    "b2b_away_penalty": 2.3,    # 客场背靠背体能扣分
    "b2b_home_penalty": 1.3,    # 主场背靠背体能扣分
    "altitude_penalty": 1.1,    # 客队做客丹佛/盐湖城高原（尤其背靠背）额外扣分
    # v1.5 市场盘口贝叶斯锚定与蚊子肉风控参数
    "market_anchor_margin_weight": 0.55,  # 纯基本面净胜分向市场让分盘收缩权重（防逆盘硬顶7~8分）
    "market_anchor_total_weight": 0.55,   # 纯基本面总分向市场大小分收缩权重
    "market_anchor_delta_scale": 0.65,    # 有盘口时体能/伤病增量折算系数（防与市场已消化信息双倍叠加）
    "ml_min_value_odds": 1.35,            # 独赢低于此赔率视为蚊子肉，禁止进单选稳胆与配串
    # 自动推送与守护开关
    "auto_push_enabled": True,
    "daily_push_times": ["07:30", "19:30"],
    "review_push_time": "14:30",
    "prematch_1h_enabled": True,
}

# 动态情报修正封顶规则（单位：净胜分影响值，单队总计绝不超过 ±8.0 分）
INTEL_LIMITS: Dict[str, Dict[str, Any]] = {
    "injuries_lineup": {"label": "核心伤停 / 临场轮休", "max_pts": 6.5},
    "fixture_fatigue": {"label": "背靠背 / 魔鬼客场体能", "max_pts": 4.0},
    "motivation_context": {"label": "季后赛卡位 / 摆烂战意", "max_pts": 3.5},
    "coach_morale": {"label": "换帅 / 交易磨合 / 化学反应", "max_pts": 2.5},
}


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    DOCS_DIR.mkdir(parents=True, exist_ok=True)


def load_settings() -> Dict[str, Any]:
    ensure_dirs()
    merged = dict(DEFAULT_SETTINGS)
    if SETTINGS_PATH.exists():
        try:
            saved = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                merged.update(saved)
        except Exception:
            pass
    # 若本地尚未单独配置飞书，自动友好回退读取兄弟足球项目的飞书配置（同群推送 0 重复配置！）
    if not merged.get("feishu_webhook") and not os.environ.get("FEISHU_WEBHOOK"):
        sibling = BASE_DIR.parent / "football-predictor" / "data" / "settings.json"
        if sibling.exists():
            try:
                sib = json.loads(sibling.read_text(encoding="utf-8"))
                if sib.get("feishu_webhook"):
                    merged["feishu_webhook"] = sib["feishu_webhook"]
                if sib.get("feishu_secret") and not merged.get("feishu_secret"):
                    merged["feishu_secret"] = sib["feishu_secret"]
            except Exception:
                pass
    return merged


def save_settings(updates: Dict[str, Any]) -> Dict[str, Any]:
    ensure_dirs()
    current = load_settings()
    current.update({k: v for k, v in updates.items() if v is not None})
    SETTINGS_PATH.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
    return current


def load_manual_intel(game_id: str) -> list[Dict[str, Any]]:
    ensure_dirs()
    if not MANUAL_INTEL_PATH.exists():
        return []
    try:
        all_data = json.loads(MANUAL_INTEL_PATH.read_text(encoding="utf-8"))
        items = all_data.get(game_id) or []
        return items if isinstance(items, list) else []
    except Exception:
        return []


def save_manual_intel(game_id: str, items: list[Dict[str, Any]]) -> None:
    ensure_dirs()
    all_data: Dict[str, Any] = {}
    if MANUAL_INTEL_PATH.exists():
        try:
            all_data = json.loads(MANUAL_INTEL_PATH.read_text(encoding="utf-8"))
        except Exception:
            all_data = {}
    all_data[game_id] = items
    MANUAL_INTEL_PATH.write_text(json.dumps(all_data, ensure_ascii=False, indent=2), encoding="utf-8")
