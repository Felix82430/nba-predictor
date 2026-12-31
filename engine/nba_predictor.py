"""
NBA 三层量化预测整合引擎
第 1 层：时间衰减岭回归攻防模型 + NBA 动态 ELO 双底座（客观数理底盘）
第 2 层：背靠背/魔鬼赛程/高原旅途体能 + ESPN 官方实时伤病核心评级 + 可选人工 AI 情报
第 3 层：全球三盘赔率（独赢/让分/大小分）走势异动监控 + 三色红绿灯体检 + 挤干水分把握度评分
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

import pandas as pd

from config import MODEL_VERSION, load_manual_intel, load_settings
from data_sources.espn_nba import (
    fetch_nba_game_summary,
    fetch_nba_league_injuries,
    fetch_nba_season_history,
    fetch_nba_standings,
)
from data_sources.nba_teams import to_cn_team
from database import get_conn, get_odds_history, now_iso, save_prediction
from engine.nba_model import (
    NBARidgeModel,
    compute_nba_elo,
    compute_nba_fatigue,
    elo_to_margin,
    evaluate_nba_injuries,
    project_nba_markets,
)


class NBAEngineCache:
    def __init__(self) -> None:
        self.history_df: Optional[pd.DataFrame] = None
        self.ridge: Optional[NBARidgeModel] = None
        self.elo_map: Dict[str, float] = {}
        self.standings: Dict[str, Dict[str, Any]] = {}

    def ensure_loaded(self, force_refresh: bool = False) -> None:
        if self.history_df is not None and not force_refresh:
            return
        settings = load_settings()
        self.history_df = fetch_nba_season_history(days_back=60, force_refresh=force_refresh)
        self.ridge = NBARidgeModel(
            xi=float(settings.get("ridge_xi", 0.012)),
            alpha=float(settings.get("ridge_alpha", 4.5)),
        ).fit(self.history_df)
        self.elo_map = compute_nba_elo(self.history_df)
        self.standings = fetch_nba_standings()


NBA_CACHE = NBAEngineCache()


def analyze_nba_odds_trend(odds_history: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not odds_history:
        return {
            "has_odds": False,
            "market_prob_home": None,
            "market_prob_away": None,
            "spread_home": None,
            "spread_shift": 0.0,
            "total_line": None,
            "total_shift": 0.0,
            "abnormal_move": False,
            "note": "暂无公开赔率快照，仅按实力与伤停体能评估。",
        }
    first, last = odds_history[0], odds_history[-1]
    sp_shift = 0.0
    if first.get("spread_home") is not None and last.get("spread_home") is not None:
        sp_shift = round(float(last["spread_home"]) - float(first["spread_home"]), 1)
    tot_shift = 0.0
    if first.get("over_under_line") is not None and last.get("over_under_line") is not None:
        tot_shift = round(float(last["over_under_line"]) - float(first["over_under_line"]), 1)

    prob_shift = 0.0
    if first.get("home_implied") is not None and last.get("home_implied") is not None:
        prob_shift = round((float(last["home_implied"]) - float(first["home_implied"])) * 100.0, 1)

    abnormal = abs(sp_shift) >= 2.5 or abs(tot_shift) >= 4.0 or abs(prob_shift) >= 7.5
    parts = []
    if last.get("spread_home") is not None:
        sp_val = float(last["spread_home"])
        sp_txt = f"主让{abs(sp_val):.1f}分({sp_val:+.1f})" if sp_val < 0 else (f"主受让{sp_val:.1f}分({sp_val:+.1f})" if sp_val > 0 else "平手盘(0.0)")
        if abs(sp_shift) >= 0.5:
            sp_txt += f"（较初盘变{sp_shift:+.1f}分）"
        parts.append(sp_txt)
    if last.get("over_under_line") is not None:
        ou_txt = f"大小分{last['over_under_line']:.1f}"
        if abs(tot_shift) >= 1.0:
            ou_txt += f"（变{tot_shift:+.1f}）"
        parts.append(ou_txt)
    if abnormal:
        note = "⚠️ 盘口出现明显异动（可能有临场球星轮休或重金介入）：" + " · ".join(parts)
    else:
        note = "盘口走势平稳：" + " · ".join(parts) + f"（共 {len(odds_history)} 次快照）"

    return {
        "has_odds": True,
        "latest_captured_at": last.get("captured_at"),
        "home_ml": last.get("home_ml"),
        "away_ml": last.get("away_ml"),
        "market_prob_home": last.get("home_implied"),
        "market_prob_away": last.get("away_implied"),
        "spread_home": last.get("spread_home"),
        "spread_home_odds": last.get("spread_home_odds"),
        "spread_away_odds": last.get("spread_away_odds"),
        "spread_shift": sp_shift,
        "total_line": last.get("over_under_line"),
        "over_odds": last.get("over_odds"),
        "under_odds": last.get("under_odds"),
        "total_shift": tot_shift,
        "abnormal_move": abnormal,
        "note": note,
    }


def apply_market_anchor(
    base_margin: float,
    base_total: float,
    total_delta: float,
    total_pace_adj: float,
    odds_info: Dict[str, Any],
    settings: Dict[str, Any],
    manual_delta: float = 0.0,
) -> tuple[float, float, Dict[str, Any]]:
    """
    v1.8 市场盘口分级贝叶斯锚定（彻底修复“已定价公开伤病/背靠背重复叠加”头号漏洞）：
    - 让分盘：盘口已实时消化 ESPN 公开伤病与背靠背，默认 delta_scale=0.0 不再重复叠加造假 Edge！
      仅人工未定价突发情报按 manual_delta_anchor_scale(0.50) 计入
    - 总分盘：市场锚定升至 0.85，关闭重复负下拉
    """
    raw_margin = round(base_margin + total_delta, 2)
    raw_total = round(max(192.0, min(262.0, base_total + total_pace_adj)), 2)

    base_wm = float(settings.get("market_anchor_margin_weight", 0.60))
    deep_wm = float(settings.get("deep_spread_anchor_weight", 0.72))
    ultra_wm = float(settings.get("ultra_deep_spread_anchor_weight", 0.82))
    w_t = float(settings.get("market_anchor_total_weight", 0.85))
    d_scale = float(settings.get("market_anchor_delta_scale", 0.0))
    m_scale = float(settings.get("manual_delta_anchor_scale", 0.50))
    use_blowout = bool(settings.get("blowout_total_adj_enabled", False))

    def _soft_cap(dev: float, threshold: float, tail_slope: float = 0.35) -> float:
        if abs(dev) <= threshold:
            return dev
        sign = 1.0 if dev >= 0 else -1.0
        return sign * (threshold + (abs(dev) - threshold) * tail_slope)

    mkt_margin = None
    applied_margin = False
    used_wm = base_wm
    final_margin = raw_margin
    if odds_info.get("spread_home") is not None:
        mkt_margin = round(-float(odds_info["spread_home"]), 2)
        abs_mkt = abs(mkt_margin)
        used_wm = ultra_wm if abs_mkt >= 15.0 else (deep_wm if abs_mkt >= 10.0 else base_wm)
        pre_margin = (1.0 - used_wm) * base_margin + used_wm * mkt_margin + d_scale * (total_delta - manual_delta) + m_scale * manual_delta
        dev_m = _soft_cap(pre_margin - mkt_margin, threshold=5.5, tail_slope=0.35)
        final_margin = round(mkt_margin + dev_m, 2)
        applied_margin = True
    if abs(final_margin) < 0.05:
        final_margin = 0.0

    # v1.7 默认关闭垃圾时间额外负下拉（避免叠出偏小病灶）
    blowout_total_adj = (
        round(-min(1.8, max(0.0, (abs(final_margin) - 14.0) * 0.25)), 2)
        if use_blowout
        else 0.0
    )

    mkt_total = None
    applied_total = False
    final_total = round(max(192.0, min(262.0, raw_total + blowout_total_adj)), 2)
    if odds_info.get("total_line") is not None:
        mkt_total = round(float(odds_info["total_line"]), 2)
        pre_total = (1.0 - w_t) * base_total + w_t * mkt_total + d_scale * total_pace_adj + blowout_total_adj
        dev_t = _soft_cap(pre_total - mkt_total, threshold=7.5, tail_slope=0.35)
        final_total = round(max(192.0, min(262.0, mkt_total + dev_t)), 2)
        applied_total = True

    anchor_info = {
        "applied_margin": applied_margin,
        "applied_total": applied_total,
        "used_margin_weight": used_wm if applied_margin else 0.0,
        "blowout_total_adj": blowout_total_adj,
        "raw_margin": raw_margin,
        "raw_total": raw_total,
        "mkt_margin": mkt_margin,
        "mkt_total": mkt_total,
        "final_margin": final_margin,
        "final_total": final_total,
        "margin_shift": round(final_margin - raw_margin, 2),
        "total_shift": round(final_total - raw_total, 2),
    }
    return final_margin, final_total, anchor_info


def compute_nba_traffic_light(
    prob_home: float,
    final_margin: float,
    odds_info: Dict[str, Any],
    inj_info: Dict[str, Any],
    raw_margin: Optional[float] = None,
) -> tuple[str, str]:
    """NBA 三色红绿灯体检：拦截「伤病未知」「同向大分歧」「缺让分」「核心成疑」「盘口突跳」「方向打架」「低赔蚊子肉提醒」"""
    has_star_q = bool(inj_info.get("has_star_questionable"))
    inj_status = str(inj_info.get("fetch_status") or "OK_CLEAN")
    inj_missing = inj_status in ("NOT_FETCHED", "FAILED")

    if not odds_info.get("has_odds") or odds_info.get("market_prob_home") is None:
        if has_star_q:
            return "YELLOW", "⚠️ 暂无完整盘口且有当家核心出战成疑，务必等赛前官宣首发。"
        if inj_missing:
            return "YELLOW", "⚠️ 暂无完整公开赔率且伤病报告未核实，仅供初判参考。"
        return "YELLOW", "暂无完整公开赔率对照，仅依据实力与体能模型推演。"

    mh = float(odds_info["market_prob_home"])
    diff_pct = abs(prob_home - mh) * 100.0
    model_fav = "H" if prob_home >= 0.5 else "A"
    mkt_fav = "H" if mh >= 0.5 else "A"
    opposite = (model_fav != mkt_fav) and (abs(prob_home - 0.5) >= 0.05) and (abs(mh - 0.5) >= 0.05)

    has_spread = odds_info.get("spread_home") is not None
    mkt_margin = -float(odds_info["spread_home"]) if has_spread else None
    margin_gap = abs(final_margin - mkt_margin) if mkt_margin is not None else None
    raw_gap = abs(raw_margin - mkt_margin) if (raw_margin is not None and mkt_margin is not None) else None
    raw_opposite_deep = bool(
        raw_margin is not None
        and mkt_margin is not None
        and abs(mkt_margin) >= 3.5
        and (raw_margin * mkt_margin < 0)
        and raw_gap is not None
        and raw_gap >= 7.5
    )

    rec_ml = "H" if prob_home >= 0.5 else "A"
    rec_ml_odds = odds_info.get("home_ml") if rec_ml == "H" else odds_info.get("away_ml")
    low_odds_warn = (
        f"（⚠️独赢仅 @{float(rec_ml_odds):.2f} 属蚊子肉，严禁单买独赢，请专注让分/大小分）"
        if (rec_ml_odds is not None and float(rec_ml_odds) < 1.35)
        else ""
    )

    if opposite and diff_pct >= 12.0:
        return "RED", f"⚠️ 看法严重打架！模型与机构主推胜负正好相反（概率差 {diff_pct:.1f}%），严防隐性伤停或放水，建议跳过。"
    if raw_opposite_deep and raw_gap is not None and raw_gap >= 9.5:
        return "RED", f"⚠️ 原始基本面与机构深盘严重对立（锚定前差 {raw_gap:.1f} 分），严防临场轮休或战意暗雷，建议跳过。"
    if odds_info.get("abnormal_move") and (diff_pct >= 8.0 or has_star_q):
        return "RED", f"⚠️ 临场盘口剧烈异动（让分变 {odds_info['spread_shift']:+.1f} 分）且存在不确定伤停，风险极高，建议观望。"
    if inj_missing:
        return "YELLOW", "🟡 官方伤病报告尚未核实（未采集或接口波动），暂停给绿灯稳胆，等待下次同步刷新。"
    if has_star_q and abs(final_margin) <= 6.5:
        return "YELLOW", "🟡 核心球星临场出战成疑（Questionable），胜负易被一人改变，建议等赛前 30 分钟最终名单！"
    raw_opposite_mid = bool(
        raw_margin is not None
        and mkt_margin is not None
        and (raw_margin * mkt_margin < 0)
        and raw_gap is not None
        and raw_gap >= 5.0
    )
    if raw_opposite_deep and raw_gap is not None:
        return "YELLOW", f"🟡 原始基本面与机构让分分歧较大（锚定前差 {raw_gap:.1f} 分），已按盘口锚定校准，优先看受让/大小分，谨慎单买独赢。{low_odds_warn}"
    if raw_opposite_mid and raw_gap is not None:
        return "YELLOW", f"🟡 原始基本面与机构看好方向相反（锚定前差 {raw_gap:.1f} 分），已按盘口居中校准，降档黄灯防盲目跟单。{low_odds_warn}"
    if opposite:
        return "YELLOW", f"🟡 模型与机构在焦灼局存在轻度分歧（概率差 {diff_pct:.1f}%），属五五开硬仗，轻仓或看让分/大小分。"
    if diff_pct >= 15.0:
        return "YELLOW", f"🟡 方向一致但模型与机构胜率相差过大（差 {diff_pct:.1f}%），可能存在未消化轮休或盘口陷阱，降档黄灯防误当稳胆。"
    if not has_spread:
        return "YELLOW", f"🟡 已有独赢赔率但尚未开出完整让分盘（胜率差 {diff_pct:.1f}%），待盘口齐备后再确认稳胆。"
    if margin_gap is not None and margin_gap >= 5.5:
        return "YELLOW", f"🟡 胜负方向一致，但模型分差与机构让分盘相差 {margin_gap:.1f} 分，警惕盘口诱导或大热倒灶。{low_odds_warn}"
    has_fresh_star = bool((inj_info.get("home") or {}).get("star_fresh_out") or (inj_info.get("away") or {}).get("star_fresh_out"))
    inj_tail = "核心突发伤停已计入模型扣分" if has_fresh_star else "已核实无核心突发伤病暗雷"
    return "GREEN", f"🟢 模型与全球机构共识（胜率差 {diff_pct:.1f}%，让分盘差 {margin_gap:.1f} 分），{inj_tail}。{low_odds_warn}"


def compute_nba_confidence(pred: Dict[str, Any], rec_ml_odds: Optional[float] = None) -> Dict[str, Any]:
    """
    NBA 挤干水分把握度评分（v1.5：盘口精选优先 + 严控 <1.35 蚊子肉独赢）：
    - 严禁把 <1.35 蚊子肉独赢包装成“真稳胆独赢”诱导单买
    - 突出让分精选 (Edge>=2.8) 与大小分精选 (Edge>=4.0) 的核心主推地位
    - 伤病未采集/拉取失败：封顶 68 分，严禁进 75+ 真稳胆池
    """
    ph = float(pred["prob_home"])
    pa = float(pred["prob_away"])
    rec = pred["recommended_ml"]
    rec_p = ph if rec == "H" else pa
    mh = pred.get("market_prob_home")
    ma = pred.get("market_prob_away")
    mkt_p = (float(mh) if rec == "H" else float(ma)) if (mh is not None and ma is not None) else None

    if rec_ml_odds is None:
        raw_od = pred.get("rec_ml_odds")
        if raw_od is not None:
            try:
                rec_ml_odds = float(raw_od)
            except Exception:
                rec_ml_odds = None

    eff_p = min(rec_p, 0.5 * rec_p + 0.5 * mkt_p) if mkt_p is not None else rec_p
    # 1. 共识胜率基础分（0~52分）
    s_prob = min(52.0, max(0.0, (eff_p - 0.50) / 0.36 * 52.0))
    # 2. 净胜分差优势分（0~18分）
    s_margin = min(18.0, abs(float(pred.get("final_margin") or 0.0)) / 12.0 * 18.0)
    # 3. 红绿灯分（-18 ~ +22分）
    light = pred.get("traffic_light") or "YELLOW"
    s_light = 22.0 if light == "GREEN" else (8.0 if light == "YELLOW" else -18.0)
    # 4. 四维数据完整度（独赢 3 分 + 让分 2 分 + 大小分 1 分 + 伤病已核实 2 分 = 0~8 分）
    inj_obj = pred.get("injuries")
    if isinstance(inj_obj, str):
        try:
            inj_obj = json.loads(inj_obj)
        except Exception:
            inj_obj = {}
    elif not isinstance(inj_obj, dict):
        raw_ij = pred.get("injuries_json")
        if raw_ij:
            try:
                inj_obj = json.loads(raw_ij) if isinstance(raw_ij, str) else raw_ij
            except Exception:
                inj_obj = {}
        else:
            inj_obj = {}
    inj_status = str((inj_obj or {}).get("fetch_status") or "")
    inj_missing = inj_status in ("NOT_FETCHED", "FAILED")

    s_data = 0.0
    if mkt_p is not None:
        s_data += 3.0
    if pred.get("spread_line") is not None:
        s_data += 2.0
    if pred.get("total_line") is not None:
        s_data += 1.0
    if not inj_missing:
        s_data += 2.0

    raw = s_prob + s_margin + s_light + s_data

    # 市场赔率天花板硬闸门（防止五五开强行混进 75+ 稳胆池）
    if mkt_p is not None:
        if mkt_p < 0.60:
            raw = min(raw, 65.0)
        elif mkt_p < 0.70:
            raw = min(raw, 74.0)
    if inj_missing:
        raw = min(raw, 68.0)
    if light == "RED":
        raw = min(raw, 35.0)

    # 识别低赔蚊子肉独赢（赔率 < 1.35，或无实赔时市场隐含胜率 >= 74%）
    is_ml_low_odds = bool(
        (rec_ml_odds is not None and float(rec_ml_odds) < 1.35)
        or (rec_ml_odds is None and mkt_p is not None and mkt_p >= 0.74)
    )

    # 判断是否命中「💎 让分精选」或「🔥 大小分精选」（v1.6 强化精选风控：超大深盘>=15禁弱队受让、反向受让门槛抬至2.6）
    sp_edge = float(pred.get("spread_edge") or 0.0)
    ou_edge = float(pred.get("total_edge") or 0.0)
    sp_line_val = float(pred["spread_line"]) if pred.get("spread_line") is not None else None
    sp_pick_val = pred.get("spread_pick")
    is_spread_dog = False
    is_ultra_deep_dog = False
    spread_min_edge = 2.0
    if sp_line_val is not None and sp_pick_val:
        mkt_m_val = -sp_line_val
        is_fav_pick = (mkt_m_val > 0 and sp_pick_val == "HOME_COVER") or (mkt_m_val < 0 and sp_pick_val == "AWAY_COVER")
        is_spread_dog = (abs(mkt_m_val) > 1e-6) and (not is_fav_pick)
        if abs(mkt_m_val) >= 15.0 and is_spread_dog:
            is_ultra_deep_dog = True
        anch_meta = (inj_obj or {}).get("market_anchor") or {}
        raw_m_val = anch_meta.get("raw_margin")
        if raw_m_val is not None and (float(raw_m_val) * mkt_m_val < 0) and abs(float(raw_m_val) - mkt_m_val) >= 4.0 and is_spread_dog:
            spread_min_edge = 2.6

    total_min_edge = float(load_settings().get("total_min_edge", 4.0))
    is_spread_play = bool(light != "RED" and sp_pick_val and (not is_ultra_deep_dog) and sp_edge >= spread_min_edge)
    is_total_play = bool(light != "RED" and pred.get("total_pick") and ou_edge >= total_min_edge)

    # 若是蚊子肉低赔独赢且无盘口精选，压低综合把握分防止霸占首页前排误导单买
    if is_ml_low_odds and not (is_spread_play or is_total_play):
        raw = min(raw, 62.0)

    score = round(max(5.0, min(98.0, raw)), 1)
    is_ml_banker = bool(
        light == "GREEN"
        and not is_ml_low_odds
        and score >= 68.0
        and abs(float(pred.get("final_margin") or 0.0)) >= 4.5
        and (rec_ml_odds is None or 1.35 <= float(rec_ml_odds) <= 1.85)
    )

    # 决定该场第一主推玩法（盘口精选 > 合格价值独赢 > 常规让分/大小分参考）
    if light == "RED":
        primary_market = "SKIP"
    elif is_spread_play and is_total_play:
        primary_market = "SPREAD" if (sp_edge / 2.0) >= (ou_edge / 2.5) else "TOTAL"
    elif is_spread_play:
        primary_market = "SPREAD"
    elif is_total_play:
        primary_market = "TOTAL"
    elif is_ml_banker or (not is_ml_low_odds and score >= 63.0):
        primary_market = "ML"
    elif pred.get("spread_pick"):
        primary_market = "SPREAD"
    elif pred.get("total_pick"):
        primary_market = "TOTAL"
    else:
        primary_market = "ML"

    if light == "RED":
        stars, tier = "⭐", "🔴 高危分歧/变盘（建议跳过）"
        advice = "⚠️ 盘口异动或看法严重打架，严禁做稳胆或塞进串子。"
    elif is_spread_play or is_total_play:
        stars = "⭐⭐⭐⭐⭐" if light == "GREEN" else "⭐⭐⭐⭐"
        pick_nm = "让分精选" if primary_market == "SPREAD" else "大小分精选"
        tier = f"💎 {pick_nm}主推"
        if is_ml_low_odds:
            advice = f"💎 重点主攻【{pick_nm}】！独赢赔率过低（<1.35蚊子肉）严禁单买独赢。"
        elif is_ml_banker:
            advice = f"💎 盘口【{pick_nm}】与价值独赢双达标，优先看让分/大小分主推。"
        else:
            advice = f"💎 模型相对盘口存在明显分差优势，优先主攻【{pick_nm}】，不强搏独赢。"
    elif is_ml_low_odds:
        stars, tier = "⭐⭐", "⚠️ 低赔蚊子肉（勿单买独赢）"
        advice = "⚠️ 独赢赔率低于 1.35，爆冷一次需连中 5 场回本；严禁单买独赢，仅参考让分/大小分。"
    elif is_ml_banker and score >= 75:
        stars, tier = "⭐⭐⭐⭐⭐", "🛡️ 价值稳胆独赢(≥1.35)"
        advice = "✅ 赔率合理（≥1.35）且实力/盘口共识，可单场主攻或做 2 串 1 稳胆打底。"
    elif score >= 63:
        stars, tier = "⭐⭐⭐⭐", "🔥 强势主攻档"
        advice = "👍 方向清晰、赔率具备博弈性价比，可结合让分盘重点参考。"
    else:
        stars, tier = "⭐⭐", "⚖️ 焦灼博弈局（轻仓/观望）"
        advice = "⚖️ 双方实力接近且暂无突出盘口优势，不建议硬凑串子。"

    # 首页与飞书排序权重：盘口精选与绿灯价值稳胆置顶，红灯压底
    rank_score = score
    if light == "RED":
        rank_score = min(rank_score, 25.0)
    else:
        if is_spread_play:
            rank_score += 24.0 + min(12.0, sp_edge * 2.0)
        if is_total_play:
            rank_score += 18.0 + min(10.0, ou_edge * 1.2)
        if is_ml_banker:
            rank_score += 15.0
        if light == "GREEN":
            rank_score += 6.0
        if is_ml_low_odds and not (is_spread_play or is_total_play):
            rank_score -= 10.0

    return {
        "score": score,
        "rank_score": round(rank_score, 1),
        "stars": stars,
        "tier": tier,
        "play_advice": advice,
        "primary_market": primary_market,
        "is_spread_play": is_spread_play,
        "is_total_play": is_total_play,
        "is_spread_dog": is_spread_dog,
        "is_ultra_deep_dog": is_ultra_deep_dog,
        "spread_min_edge": spread_min_edge,
        "is_ml_banker": is_ml_banker,
        "is_ml_low_odds": is_ml_low_odds,
        "rec_ml_odds": round(float(rec_ml_odds), 2) if rec_ml_odds is not None else None,
    }


def _merge_recent_db_finished(base_df: Optional[pd.DataFrame]) -> pd.DataFrame:
    """将数据库 games 表近期已完场赛果合并进历史表，防止缓存滞后导致背靠背漏判"""
    rows_out: Dict[str, Dict[str, Any]] = {}
    if base_df is not None and not base_df.empty:
        for _, r in base_df.iterrows():
            gid = str(r.get("GameId") or f"{r.get('Date')}_{r.get('HomeAbbr')}_{r.get('AwayAbbr')}")
            rows_out[gid] = {
                "GameId": gid,
                "Date": str(r.get("Date"))[:10],
                "KickoffUTC": str(r.get("KickoffUTC") or f"{str(r.get('Date'))[:10]}T01:00:00Z"),
                "HomeAbbr": str(r.get("HomeAbbr")),
                "AwayAbbr": str(r.get("AwayAbbr")),
                "HomeScore": int(r.get("HomeScore", 0)),
                "AwayScore": int(r.get("AwayScore", 0)),
            }
    try:
        with get_conn() as conn:
            db_rows = conn.execute(
                """
                SELECT game_id, kickoff_utc, home_abbr, away_abbr, home_score, away_score
                FROM games
                WHERE status = 'FINISHED' AND home_score IS NOT NULL AND away_score IS NOT NULL
                  AND home_abbr NOT IN ('TBD', 'UNK') AND away_abbr NOT IN ('TBD', 'UNK')
                ORDER BY kickoff_utc DESC LIMIT 120
                """
            ).fetchall()
        for r in db_rows:
            rows_out[r["game_id"]] = {
                "GameId": r["game_id"],
                "Date": str(r["kickoff_utc"])[:10],
                "KickoffUTC": str(r["kickoff_utc"]),
                "HomeAbbr": str(r["home_abbr"]),
                "AwayAbbr": str(r["away_abbr"]),
                "HomeScore": int(r["home_score"]),
                "AwayScore": int(r["away_score"]),
            }
    except Exception:
        pass
    if not rows_out:
        return pd.DataFrame(columns=["GameId", "Date", "KickoffUTC", "HomeAbbr", "AwayAbbr", "HomeScore", "AwayScore"])
    df = pd.DataFrame(list(rows_out.values()))
    df["Date"] = pd.to_datetime(df["Date"])
    return df.sort_values("KickoffUTC").reset_index(drop=True)


def predict_nba_game(
    game: Dict[str, Any],
    ai_intel_items: Optional[List[Dict[str, Any]]] = None,
    stage: str = "PREMATCH",
    lock: bool = False,
    fetch_live_summary: bool = True,
) -> Dict[str, Any]:
    NBA_CACHE.ensure_loaded()
    settings = load_settings()

    gid = game["game_id"]
    h_ab = game["home_abbr"]
    a_ab = game["away_abbr"]

    # 1. 第 1 层：岭回归攻防模型 + NBA 动态 ELO 双底座
    r_h_pts, r_a_pts = (114.5, 112.1)
    if NBA_CACHE.ridge and NBA_CACHE.ridge.is_fitted:
        r_h_pts, r_a_pts = NBA_CACHE.ridge.predict_scores(h_ab, a_ab)
    r_margin = r_h_pts - r_a_pts
    r_total = r_h_pts + r_a_pts

    h_elo = NBA_CACHE.elo_map.get(h_ab, 1500.0)
    a_elo = NBA_CACHE.elo_map.get(a_ab, 1500.0)
    elo_m = elo_to_margin(h_elo, a_elo)

    elo_w = float(settings.get("elo_blend_weight", 0.30))
    debias_m = float(settings.get("margin_debias_scale", 1.15))
    drift_w = float(settings.get("recent_total_drift_weight", 0.60))
    rec_drift = float(getattr(NBA_CACHE.ridge, "recent_total_drift", 0.0)) if NBA_CACHE.ridge else 0.0

    raw_base_margin = (1.0 - elo_w) * r_margin + elo_w * elo_m
    base_margin = round(raw_base_margin * debias_m, 2)
    base_total = round(r_total + drift_w * rec_drift, 2)
    base_h_pts = round(0.5 * (base_total + base_margin), 2)
    base_a_pts = round(0.5 * (base_total - base_margin), 2)

    # 2. 第 2 层：背靠背/魔鬼赛程体能（拼入数据库最新完场） + 双源官方实时伤病 + 人工 AI 情报
    fatigue_df = _merge_recent_db_finished(NBA_CACHE.history_df)
    fatigue = compute_nba_fatigue(
        h_ab, a_ab, game["kickoff_utc"], fatigue_df,
        b2b_away_pen=float(settings.get("b2b_away_penalty", 2.3)),
        b2b_home_pen=float(settings.get("b2b_home_penalty", 1.3)),
        altitude_pen=float(settings.get("altitude_penalty", 1.1)),
    )
    if fetch_live_summary:
        summary_data = fetch_nba_game_summary(
            game.get("espn_event_id") or "",
            home_abbr=h_ab,
            away_abbr=a_ab,
            include_league_fallback=True,
        )
    else:
        # 即使远期场次跳过单场 summary，也复用 1 次请求的全联盟 /injuries 缓存拿到真实伤病，绝不写死 0 人！
        lg_inj = fetch_nba_league_injuries()
        summary_data = {
            "injuries": {
                h_ab: list((lg_inj.get("by_team") or {}).get(h_ab) or []),
                a_ab: list((lg_inj.get("by_team") or {}).get(a_ab) or []),
            },
            "injury_fetch_ok": bool(lg_inj.get("ok")),
            "injury_source": "ESPN全联盟伤病库" if lg_inj.get("ok") else "拉取失败",
            "injury_fetched_at": lg_inj.get("fetched_at"),
            "leaders": {},
            "last5": {},
            "box_stats": {},
            "espn_bpi": {},
        }
    injuries = evaluate_nba_injuries(h_ab, a_ab, summary_data, fetched=True)

    manual_items = ai_intel_items if ai_intel_items is not None else load_manual_intel(gid)
    manual_delta = round(max(-6.0, min(6.0, sum(float(x.get("margin_delta") or 0.0) for x in manual_items))), 2)

    # 总净胜分修正严格封顶 ±8.0 分
    total_delta = round(max(-8.0, min(8.0, fatigue["fatigue_delta"] + injuries["injury_delta"] + manual_delta)), 2)

    # v1.7 消除疲劳/伤病对总分的重复下拉（默认 pace_scale=0.0，解决 111 场公证期 71% 押小偏置）
    pace_scale = float(settings.get("total_pace_adj_scale", 0.0))
    total_pace_adj = round(
        pace_scale
        * (
            -0.45 * (fatigue.get("home_penalty", 0.0) + fatigue.get("away_penalty", 0.0))
            - 0.40 * (injuries["home"]["penalty"] + injuries["away"]["penalty"])
        ),
        2,
    )

    # 3. 第 3 层：仅读取赛前赔率快照（杜绝开球后滚球污染） + v1.5 市场盘口贝叶斯锚定 + 市场正态映射
    odds_hist = get_odds_history(gid, before_utc=game.get("kickoff_utc"))
    odds_info = analyze_nba_odds_trend(odds_hist)

    final_margin, final_total, anchor_info = apply_market_anchor(
        base_margin, base_total, total_delta, total_pace_adj, odds_info, settings, manual_delta=manual_delta
    )
    final_h_pts = round(0.5 * (final_total + final_margin), 1)
    final_a_pts = round(0.5 * (final_total - final_margin), 1)

    proj = project_nba_markets(
        final_h_pts,
        final_a_pts,
        margin_std=float(settings.get("margin_std", 12.2)),
        total_std=float(settings.get("total_std", 16.5)),
        spread_home=odds_info.get("spread_home"),
        total_line=odds_info.get("total_line"),
    )

    light, light_note = compute_nba_traffic_light(
        proj["prob_home"], final_margin, odds_info, injuries, raw_margin=anchor_info["raw_margin"]
    )

    # 吸取教训：仅保留【合理赔率独赢(>=1.35)】或【让分/大小分真实边际 Edge】的正 EV，屏蔽低赔蚊子肉与反向假 EV！
    ev_items = []
    rec_ml = proj["recommended_ml"]
    rec_ml_prob = proj["prob_home"] if rec_ml == "H" else proj["prob_away"]
    rec_ml_odds = odds_info.get("home_ml") if rec_ml == "H" else odds_info.get("away_ml")
    min_ml_od = float(settings.get("ml_min_value_odds", 1.35))
    if rec_ml_odds and float(rec_ml_odds) >= min_ml_od:
        ev_ml = round((rec_ml_prob * float(rec_ml_odds) - 1.0) * 100.0, 1)
        if ev_ml >= 3.0 and rec_ml_prob >= 0.45:
            ev_items.append({"market": "独赢", "label": f"{'主胜' if rec_ml=='H' else '客胜'} @{rec_ml_odds:.2f}", "ev_pct": ev_ml})
    if proj["spread_pick"] and proj["spread_prob"]:
        sp_odds = odds_info.get("spread_home_odds") if proj["spread_pick"] == "HOME_COVER" else odds_info.get("spread_away_odds")
        if sp_odds and float(sp_odds) > 1.05:
            ev_sp = round((proj["spread_prob"] * float(sp_odds) - 1.0) * 100.0, 1)
            if ev_sp >= 3.0 and (proj["spread_edge"] or 0.0) >= 2.0:
                sp_zh = f"{to_cn_team(h_ab)}{proj['spread_line']:+.1f}" if proj["spread_pick"] == "HOME_COVER" else f"{to_cn_team(a_ab)}{-proj['spread_line']:+.1f}"
                ev_items.append({"market": "让分", "label": f"{sp_zh} @{float(sp_odds):.2f}", "ev_pct": ev_sp})
    if proj["total_pick"] and proj["total_prob"]:
        ou_odds = odds_info.get("over_odds") if proj["total_pick"] == "OVER" else odds_info.get("under_odds")
        if ou_odds and float(ou_odds) > 1.05:
            ev_ou = round((proj["total_prob"] * float(ou_odds) - 1.0) * 100.0, 1)
            if ev_ou >= 3.0 and (proj["total_edge"] or 0.0) >= float(settings.get("total_min_edge", 4.0)):
                ou_zh = f"大分(>{proj['total_line']})" if proj["total_pick"] == "OVER" else f"小分(<{proj['total_line']})"
                ev_items.append({"market": "大小分", "label": f"{ou_zh} @{float(ou_odds):.2f}", "ev_pct": ev_ou})
    ev_items.sort(key=lambda x: x["ev_pct"], reverse=True)
    value_ev = {"items": ev_items, "best_value": ev_items[0] if ev_items else None}

    temp_pred = {
        "prob_home": proj["prob_home"],
        "prob_away": proj["prob_away"],
        "recommended_ml": rec_ml,
        "final_margin": final_margin,
        "market_prob_home": odds_info.get("market_prob_home"),
        "market_prob_away": odds_info.get("market_prob_away"),
        "traffic_light": light,
        "spread_line": proj["spread_line"],
        "spread_pick": proj["spread_pick"],
        "spread_edge": proj["spread_edge"],
        "total_line": proj["total_line"],
        "total_pick": proj["total_pick"],
        "total_edge": proj["total_edge"],
        "injuries": {**injuries, "market_anchor": anchor_info},
        "rec_ml_odds": rec_ml_odds,
    }
    conf = compute_nba_confidence(temp_pred, rec_ml_odds=rec_ml_odds)

    all_intel = list(manual_items)
    if abs(fatigue["fatigue_delta"]) >= 0.5:
        all_intel.append({"category": "fixture_fatigue", "margin_delta": fatigue["fatigue_delta"], "reason": fatigue["summary"], "source_name": "NBA自动体能旅途引擎"})
    if abs(injuries["injury_delta"]) >= 0.5 or injuries["has_star_questionable"]:
        all_intel.append({"category": "injuries_lineup", "margin_delta": injuries["injury_delta"], "reason": injuries["summary"], "source_name": "ESPN官方伤病报告"})

    h_cn, a_cn = game["home_team_cn"], game["away_team_cn"]
    ml_zh = f"{h_cn}胜" if rec_ml == "H" else f"{a_cn}胜"
    disp_h = int(round(final_h_pts))
    disp_a = int(round(final_a_pts))
    if disp_h == disp_a:
        raw_sum = final_h_pts + final_a_pts
        # 优先贴近真实总分：比较胜方+1 与 负方-1 哪个更接近 raw_sum
        if rec_ml == "H":
            if abs((disp_h + disp_a - 1) - raw_sum) <= abs((disp_h + disp_a + 1) - raw_sum):
                disp_a -= 1
            else:
                disp_h += 1
        else:
            if abs((disp_h + disp_a - 1) - raw_sum) <= abs((disp_h + disp_a + 1) - raw_sum):
                disp_h -= 1
            else:
                disp_a += 1
    summary_text = (
        f"预计比分 {a_cn}(客) {disp_a}:{disp_h} {h_cn}(主)（净胜{final_margin:+.1f} / 总分{final_total:.1f}）| "
        f"独赢主推 {ml_zh}（{rec_ml_prob*100:.1f}%）| 把握 {conf['score']:.0f}分 {conf['tier']}"
    )

    rec_payload = {
        "game_id": gid,
        "stage": stage,
        "is_locked": 1 if lock else 0,
        "model_version": MODEL_VERSION,
        "created_at": now_iso(),
        "base_home_pts": base_h_pts,
        "base_away_pts": base_a_pts,
        "base_margin": base_margin,
        "base_total": base_total,
        "fatigue_delta": fatigue["fatigue_delta"],
        "injury_delta": injuries["injury_delta"],
        "manual_delta": manual_delta,
        "final_home_pts": final_h_pts,
        "final_away_pts": final_a_pts,
        "final_margin": final_margin,
        "final_total": final_total,
        "prob_home": proj["prob_home"],
        "prob_away": proj["prob_away"],
        "recommended_ml": rec_ml,
        "spread_line": proj["spread_line"],
        "spread_pick": proj["spread_pick"],
        "spread_prob": proj["spread_prob"],
        "spread_edge": proj["spread_edge"],
        "total_line": proj["total_line"],
        "total_pick": proj["total_pick"],
        "total_prob": proj["total_prob"],
        "total_edge": proj["total_edge"],
        "margin_bands_json": json.dumps(proj["top_margin_bands"], ensure_ascii=False),
        "market_prob_home": odds_info.get("market_prob_home"),
        "market_prob_away": odds_info.get("market_prob_away"),
        "traffic_light": light,
        "traffic_note": light_note,
        "odds_trend_note": odds_info["note"],
        "confidence_score": conf["score"],
        "confidence_tier": conf["tier"],
        "intel_items_json": json.dumps(all_intel, ensure_ascii=False),
        "fatigue_json": json.dumps(fatigue, ensure_ascii=False),
        "injuries_json": json.dumps(
            {
                "home": injuries["home"],
                "away": injuries["away"],
                "summary": injuries["summary"],
                "fetch_status": injuries.get("fetch_status"),
                "fetched_at": injuries.get("fetched_at"),
                "source": injuries.get("source"),
                "odds_captured_at": odds_info.get("latest_captured_at"),
                "market_anchor": anchor_info,
                "last5": summary_data.get("last5") or {},
                "espn_bpi": summary_data.get("espn_bpi") or {},
                "standings_home": NBA_CACHE.standings.get(h_ab) or {},
                "standings_away": NBA_CACHE.standings.get(a_ab) or {},
            },
            ensure_ascii=False,
        ),
        "value_ev_json": json.dumps(value_ev, ensure_ascii=False),
        "summary_text": summary_text,
        "pushed_feishu": 0,
    }
    pid = save_prediction(rec_payload)
    return {**rec_payload, "id": pid, "confidence": conf, "top_margin_bands": proj["top_margin_bands"]}
