"""
NBA 专属核心数学模型引擎（绝不套用足球泊松模型！）
1. 时间衰减加权岭回归攻防模型（NBARidgeModel）：
   同时拟合 30 支球队进攻力/防守力 + 联盟基准得分截距 + 真实主场红利，毫秒级闭式解
2. FiveThirtyEight 风格 NBA 实时 ELO（带净胜分乘数 MOV Multiplier）
3. NBA 专属背靠背(B2B) / 4天3战 / 高原主场(丹佛/盐湖城) / 跨洲飞行体能引擎
4. ESPN 官方实时伤病报告 + 球队核心领袖交叉评级引擎
5. 正态分布解析推算：胜负独赢、让分盘(ATS)、大小分(O/U) 与 体彩 12 档胜分差区间
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
from scipy.stats import norm

from data_sources.nba_players_cn import is_known_star, normalize_player_name, player_to_cn, status_to_cn
from data_sources.nba_teams import flight_distance_km, is_high_altitude_home, to_cn_team


class NBARidgeModel:
    """时间衰减加权岭回归 NBA 攻防得分预测模型"""

    def __init__(self, xi: float = 0.012, alpha: float = 4.5) -> None:
        self.xi = xi
        self.alpha = alpha
        self.is_fitted = False
        self.base_pts: float = 113.5
        self.home_adv: float = 2.4
        self.recent_total_drift: float = 0.0
        self.off_rating: Dict[str, float] = {}
        self.def_rating: Dict[str, float] = {}
        self.teams: List[str] = []

    def fit(self, df: pd.DataFrame, ref_date: Optional[pd.Timestamp] = None) -> "NBARidgeModel":
        if df.empty or len(df) < 30:
            return self
        data = df.dropna(subset=["HomeAbbr", "AwayAbbr", "HomeScore", "AwayScore", "Date"]).copy()
        if len(data) < 30:
            return self

        teams = sorted(set(data["HomeAbbr"]).union(set(data["AwayAbbr"])))
        t2i = {t: i for i, t in enumerate(teams)}
        n_t = len(teams)
        n_g = len(data)

        ref = ref_date if ref_date is not None else data["Date"].max()
        days_ago = np.clip((ref - data["Date"]).dt.days.to_numpy(dtype=float), 0.0, 365.0)
        weights = np.exp(-self.xi * days_ago)

        # 参数向量 theta: [base_pts, half_home_adv, off_0..off_{n-1}, def_0..def_{n-1}]
        # 每场比赛构造 2 行：
        #   Row 1 (主队得分): base_pts + half_home_adv + off[H] + def[A] = HomeScore
        #   Row 2 (客队得分): base_pts - half_home_adv + off[A] + def[H] = AwayScore
        n_cols = 2 + 2 * n_t
        X = np.zeros((2 * n_g, n_cols), dtype=float)
        y = np.zeros(2 * n_g, dtype=float)
        w = np.zeros(2 * n_g, dtype=float)

        h_idx = data["HomeAbbr"].map(t2i).to_numpy(dtype=int)
        a_idx = data["AwayAbbr"].map(t2i).to_numpy(dtype=int)
        hs = data["HomeScore"].to_numpy(dtype=float)
        as_ = data["AwayScore"].to_numpy(dtype=float)

        rows_h = np.arange(0, 2 * n_g, 2)
        rows_a = np.arange(1, 2 * n_g, 2)

        X[rows_h, 0] = 1.0
        X[rows_h, 1] = 1.0
        X[rows_h, 2 + h_idx] = 1.0
        X[rows_h, 2 + n_t + a_idx] = 1.0
        y[rows_h] = hs
        w[rows_h] = weights

        X[rows_a, 0] = 1.0
        X[rows_a, 1] = -1.0
        X[rows_a, 2 + a_idx] = 1.0
        X[rows_a, 2 + n_t + h_idx] = 1.0
        y[rows_a] = as_
        w[rows_a] = weights

        # 正则矩阵：仅惩罚球队 off/def 参数，不惩罚截距 base_pts 与主场优势 half_home_adv！
        reg = np.zeros((n_cols, n_cols), dtype=float)
        for j in range(2, n_cols):
            reg[j, j] = self.alpha

        Xw = X * w[:, None]
        A = Xw.T @ X + reg
        b = Xw.T @ y

        try:
            theta = np.linalg.solve(A, b)
        except np.linalg.LinAlgError:
            theta = np.linalg.lstsq(A, b, rcond=None)[0]

        off_raw = theta[2 : 2 + n_t]
        def_raw = theta[2 + n_t : 2 + 2 * n_t]
        # 零均值化并把均值吸收回 base_pts，保持物理解释绝对清晰
        off_mean = float(off_raw.mean())
        def_mean = float(def_raw.mean())
        self.base_pts = float(theta[0] + off_mean + def_mean)
        self.home_adv = float(np.clip(2.0 * theta[1], 0.5, 5.5))
        self.teams = teams
        self.off_rating = {t: round(float(off_raw[i] - off_mean), 3) for i, t in enumerate(teams)}
        self.def_rating = {t: round(float(def_raw[i] - def_mean), 3) for i, t in enumerate(teams)}
        # 计算训练集近 14 天联盟环境总分相对岭回归截距的真实漂移（严格无未来函数，封顶 ±4.0 分）
        rec14 = data[data["Date"] >= (ref - pd.Timedelta(days=14))]
        if len(rec14) >= 15:
            rec14_tot = float((rec14["HomeScore"] + rec14["AwayScore"]).mean())
            self.recent_total_drift = round(float(np.clip(rec14_tot - 2.0 * self.base_pts, -4.0, 4.0)), 2)
        else:
            self.recent_total_drift = 0.0
        self.is_fitted = True
        return self

    def predict_scores(self, home_abbr: str, away_abbr: str) -> Tuple[float, float]:
        h_off = self.off_rating.get(home_abbr, 0.0)
        h_def = self.def_rating.get(home_abbr, 0.0)
        a_off = self.off_rating.get(away_abbr, 0.0)
        a_def = self.def_rating.get(away_abbr, 0.0)

        h_pts = self.base_pts + 0.5 * self.home_adv + h_off + a_def
        a_pts = self.base_pts - 0.5 * self.home_adv + a_off + h_def
        h_pts = float(np.clip(h_pts, 90.0, 142.0))
        a_pts = float(np.clip(a_pts, 90.0, 142.0))
        return round(h_pts, 2), round(a_pts, 2)


def compute_nba_elo(
    df: pd.DataFrame,
    k_factor: float = 20.0,
    home_adv_elo: float = 68.0,
) -> Dict[str, float]:
    """FiveThirtyEight 风格 NBA 动态 ELO（带净胜分 MOV 乘数，防虐菜虚高）"""
    if df.empty:
        return {}
    ratings: Dict[str, float] = {}
    ordered = df.sort_values("KickoffUTC" if "KickoffUTC" in df.columns else "Date")
    for _, row in ordered.iterrows():
        h = str(row["HomeAbbr"])
        a = str(row["AwayAbbr"])
        rh = ratings.get(h, 1500.0)
        ra = ratings.get(a, 1500.0)
        hs = int(row["HomeScore"])
        as_ = int(row["AwayScore"])
        if hs == as_:
            continue

        elo_diff_h = (rh + home_adv_elo) - ra
        exp_h = 1.0 / (1.0 + 10.0 ** (-elo_diff_h / 400.0))
        actual_h = 1.0 if hs > as_ else 0.0

        mov = abs(hs - as_)
        winner_diff = elo_diff_h if hs > as_ else -elo_diff_h
        mov_mult = ((mov + 3.0) ** 0.8) / (7.5 + 0.006 * max(-200.0, winner_diff))
        delta = k_factor * mov_mult * (actual_h - exp_h)

        ratings[h] = rh + delta
        ratings[a] = ra - delta

    return {k: round(v, 1) for k, v in ratings.items()}


def elo_to_margin(home_elo: float, away_elo: float, home_adv_elo: float = 68.0) -> float:
    """NBA 经验映射：约 28 ELO 分对应 1 分预期净胜分"""
    return round(((home_elo + home_adv_elo) - away_elo) / 28.0, 2)


def compute_nba_fatigue(
    home_abbr: str,
    away_abbr: str,
    kickoff_utc: str,
    history_df: pd.DataFrame,
    b2b_away_pen: float = 2.3,
    b2b_home_pen: float = 1.3,
    altitude_pen: float = 1.1,
) -> Dict[str, Any]:
    """
    计算 NBA 专属体能与旅途疲劳差（返回净胜分修正 fatigue_delta，正值利好主队、负值利好客队）
    精准识别：背靠背(B2B)、4天3战、6天4战、跨洲长途飞行、丹佛/盐湖城高原主场加成。
    """
    try:
        kdt = datetime.fromisoformat(kickoff_utc.replace("Z", "+00:00")).astimezone(timezone.utc)
    except Exception:
        return {"fatigue_delta": 0.0, "home_b2b": False, "away_b2b": False, "summary": "开球时间异常，体能修正为0"}

    def _team_load(abbr: str) -> Dict[str, Any]:
        if history_df.empty:
            return {"rest_days": None, "g4d": 0, "g6d": 0, "b2b": False, "last_venue_abbr": None, "road_streak": 0}
        sub = history_df[(history_df["HomeAbbr"] == abbr) | (history_df["AwayAbbr"] == abbr)].copy()
        past = []
        for _, r in sub.iterrows():
            try:
                raw_ts = str(r.get("KickoffUTC") or r.get("Date"))
                if len(raw_ts) == 10:
                    raw_ts += "T01:00:00Z"
                mdt = datetime.fromisoformat(raw_ts.replace("Z", "+00:00")).astimezone(timezone.utc)
                diff_h = (kdt - mdt).total_seconds() / 3600.0
                if 6.0 < diff_h <= 240.0:
                    past.append((mdt, diff_h / 24.0, str(r["HomeAbbr"]), str(r["AwayAbbr"]) == abbr))
            except Exception:
                continue
        if not past:
            return {"rest_days": None, "g4d": 0, "g6d": 0, "b2b": False, "last_venue_abbr": None, "road_streak": 0}
        past.sort(key=lambda x: x[0])
        last_dt, rest_d, last_venue, _ = past[-1]
        g4d = sum(1 for x in past if x[1] <= 3.6)  # 算上今天即 4 天内第 (g4d+1) 战
        g6d = sum(1 for x in past if x[1] <= 5.6)  # 算上今天即 6 天内第 (g6d+1) 战
        road_streak = 0
        for x in reversed(past):
            if x[3]:
                road_streak += 1
            else:
                break
        return {
            "rest_days": round(rest_d, 1),
            "g4d": g4d,
            "g6d": g6d,
            "b2b": rest_d <= 1.35,
            "last_venue_abbr": last_venue,
            "road_streak": road_streak,
        }

    hl = _team_load(home_abbr)
    al = _team_load(away_abbr)

    h_pen = 0.0
    a_pen = 0.0
    notes: List[str] = []

    if hl["b2b"]:
        h_pen += b2b_home_pen
        notes.append(f"主队{to_cn_team(home_abbr)}背靠背作战(-{b2b_home_pen:.1f}分)")
    elif hl["g4d"] >= 2:
        h_pen += 0.9
        notes.append(f"主队4天3战密集赛程(-0.9分)")
    if hl["g6d"] >= 3:
        h_pen += 0.7
        notes.append(f"主队6天4战体能承压(-0.7分)")

    if al["b2b"]:
        a_pen += b2b_away_pen
        notes.append(f"客队{to_cn_team(away_abbr)}客场背靠背(-{b2b_away_pen:.1f}分)")
    elif al["g4d"] >= 2:
        a_pen += 1.0
        notes.append(f"客队4天3战密集客旅(-1.0分)")
    if al["g6d"] >= 3:
        a_pen += 0.8
        notes.append(f"客队6天4战体能透支(-0.8分)")
    if al["road_streak"] >= 3:
        a_pen += 0.6
        notes.append(f"客队已连续{al['road_streak']}场客场征战(-0.6分)")

    # 飞行旅途 + 高原魔鬼主场识别
    if al["b2b"] and al["last_venue_abbr"]:
        dist = flight_distance_km(al["last_venue_abbr"], home_abbr)
        if dist >= 1800.0:
            a_pen += 0.6
            notes.append(f"客队背靠背长途飞{int(dist)}公里(-0.6分)")

    alt_label = is_high_altitude_home(home_abbr)
    if alt_label and (al["b2b"] or al["road_streak"] >= 2):
        a_pen += altitude_pen
        notes.append(f"客队疲劳做客{alt_label}(-{altitude_pen:.1f}分)")

    # 封顶 ±4.0 分（严格遵守动态情报红线）
    delta = round(max(-4.0, min(4.0, a_pen - h_pen)), 2)
    h_txt = f"休{hl['rest_days']}天" if hl["rest_days"] is not None else "休整充足"
    a_txt = f"休{al['rest_days']}天" if al["rest_days"] is not None else "休整充足"
    summary = f"主队{h_txt}{'·背靠背' if hl['b2b'] else ''} vs 客队{a_txt}{'·背靠背' if al['b2b'] else ''}"
    if notes:
        summary += " | " + "；".join(notes)

    return {
        "fatigue_delta": delta,
        "home_b2b": hl["b2b"],
        "away_b2b": al["b2b"],
        "home_rest_days": hl["rest_days"],
        "away_rest_days": al["rest_days"],
        "home_penalty": round(h_pen, 2),
        "away_penalty": round(a_pen, 2),
        "notes": notes,
        "summary": summary,
    }


def evaluate_nba_injuries(
    home_abbr: str,
    away_abbr: str,
    summary_data: Dict[str, Any],
    fetched: bool = True,
) -> Dict[str, Any]:
    """
    结合 ESPN 官方伤病名单（单场 summary + 全联盟 /injuries 合并）与球队领袖(leaders)自动计算伤停扣分。
    显式维护 fetch_status: NOT_FETCHED / FAILED / OK_CLEAN / OK_HAS_INJURIES，绝不把抓取失败当成全员健康。
    返回 injury_delta（正值利好主队、负值利好客队），单队严格封顶 6.5 分。
    """
    if not fetched:
        empty_side = {
            "penalty": 0.0, "out_count": 0, "q_count": 0,
            "star_out": [], "star_fresh_out": [], "star_long_out": [],
            "star_questionable": [], "players": [],
        }
        return {
            "injury_delta": 0.0,
            "home": dict(empty_side),
            "away": dict(empty_side),
            "has_star_questionable": False,
            "fetch_status": "NOT_FETCHED",
            "fetched_at": None,
            "source": "未采集",
            "summary": "⚠️ 官方伤病报告暂未采集（非全员健康，请临场刷新）",
        }

    fetch_ok = bool(summary_data.get("injury_fetch_ok"))
    fetched_at = summary_data.get("injury_fetched_at")
    source = summary_data.get("injury_source") or ("ESPN官方伤病" if fetch_ok else "拉取失败")
    if not fetch_ok:
        empty_side = {
            "penalty": 0.0, "out_count": 0, "q_count": 0,
            "star_out": [], "star_fresh_out": [], "star_long_out": [],
            "star_questionable": [], "players": [],
        }
        return {
            "injury_delta": 0.0,
            "home": dict(empty_side),
            "away": dict(empty_side),
            "has_star_questionable": False,
            "fetch_status": "FAILED",
            "fetched_at": fetched_at,
            "source": source,
            "summary": "⚠️ 官方伤病接口拉取失败（非全员健康，请勿轻信无伤）",
        }

    inj_map = summary_data.get("injuries") or {}
    ldr_map = summary_data.get("leaders") or {}

    def _score_team(abbr: str) -> Dict[str, Any]:
        plist = inj_map.get(abbr) or []
        ldr = ldr_map.get(abbr) or {}
        stars_norm = {normalize_player_name(x) for x in (ldr.get("stars") or []) if x}
        top_scorer_norm = normalize_player_name(ldr.get("top_scorer") or "")
        top_ppg = float(ldr.get("top_ppg") or 0.0)

        pen = 0.0
        role_pen = 0.0
        star_fresh_out: List[str] = []
        star_long_out: List[str] = []
        star_q: List[str] = []
        out_cnt = 0
        q_cnt = 0

        for p in plist:
            name = (p.get("name") or "").strip()
            name_norm = normalize_player_name(name)
            cn_name = (p.get("name_cn") or player_to_cn(name)).strip()
            jersey = str(p.get("jersey") or "").strip()
            tag = f"#{jersey}{cn_name}" if jersey else cn_name
            st = (p.get("status") or "").lower()
            st_zh = p.get("status_cn") or status_to_cn(st)
            fresh = str(p.get("freshness") or "FRESH")
            days_inj = int(p.get("days_injured") or 0)
            det_cn = str(p.get("detail_cn") or "")
            det_suffix = f"·{det_cn}" if det_cn else ""
            # 突发新伤(<=4天)按 100% 扣分；近期缺阵(5~10天)扣 45%；长期伤号(>=11天已融入第1层战绩)衰减至 10%
            f_mult = 1.0 if fresh == "FRESH" else (0.45 if fresh == "RECENT" else 0.10)

            is_top = bool(top_scorer_norm and name_norm == top_scorer_norm)
            is_star = (name_norm in stars_norm) or bool(p.get("is_star")) or is_known_star(name)
            p["name_cn"] = cn_name
            p["status_cn"] = st_zh
            p["is_star"] = is_star

            if any(k in st for k in ("out", "inactive", "suspension", "suspended")):
                out_cnt += 1
                if is_top:
                    base_val = 4.0 if top_ppg >= 24.0 else 3.2
                    pen += base_val * f_mult
                    if fresh == "LONG_TERM":
                        star_long_out.append(f"{tag}(长伤已缺{days_inj}天{det_suffix})")
                    else:
                        star_fresh_out.append(f"{tag}(🆕突发{st_zh}{det_suffix})")
                elif is_star:
                    pen += 2.2 * f_mult
                    if fresh == "LONG_TERM":
                        star_long_out.append(f"{tag}(长伤已缺{days_inj}天{det_suffix})")
                    else:
                        star_fresh_out.append(f"{tag}(🆕核心{st_zh}{det_suffix})")
                else:
                    role_pen = min(2.0, role_pen + 0.55 * f_mult)
            elif "doubtful" in st:
                out_cnt += 1
                if is_top:
                    pen += 2.8 * f_mult
                    star_fresh_out.append(f"{tag}(大概率缺阵{det_suffix})")
                elif is_star:
                    pen += 1.6 * f_mult
                    star_fresh_out.append(f"{tag}(大概率缺阵{det_suffix})")
                else:
                    role_pen = min(2.0, role_pen + 0.35 * f_mult)
            elif any(k in st for k in ("questionable", "day-to-day")):
                q_cnt += 1
                if is_top or is_star:
                    pen += 0.8
                    star_q.append(f"{tag}(核心·{st_zh}{det_suffix})")

        total_pen = round(min(6.5, pen + role_pen), 2)
        return {
            "penalty": total_pen,
            "out_count": out_cnt,
            "q_count": q_cnt,
            "star_out": star_fresh_out + star_long_out,
            "star_fresh_out": star_fresh_out,
            "star_long_out": star_long_out,
            "star_questionable": star_q,
            "players": plist[:12],
        }

    h_inj = _score_team(home_abbr)
    a_inj = _score_team(away_abbr)
    delta = round(max(-6.5, min(6.5, a_inj["penalty"] - h_inj["penalty"])), 2)
    has_star_q = bool(h_inj["star_questionable"] or a_inj["star_questionable"])
    has_any_player = bool(h_inj["players"] or a_inj["players"])
    fetch_status = "OK_HAS_INJURIES" if has_any_player else "OK_CLEAN"

    notes = []
    if h_inj["star_fresh_out"]:
        notes.append(f"主队新伤：{'、'.join(h_inj['star_fresh_out'])}")
    if a_inj["star_fresh_out"]:
        notes.append(f"客队新伤：{'、'.join(a_inj['star_fresh_out'])}")
    if h_inj["star_questionable"]:
        notes.append(f"⚠️主队临场成疑：{'、'.join(h_inj['star_questionable'])}")
    if a_inj["star_questionable"]:
        notes.append(f"⚠️客队临场成疑：{'、'.join(a_inj['star_questionable'])}")
    if h_inj["star_long_out"]:
        notes.append(f"主队长期伤号(已融入战绩)：{'、'.join(h_inj['star_long_out'])}")
    if a_inj["star_long_out"]:
        notes.append(f"客队长期伤号(已融入战绩)：{'、'.join(a_inj['star_long_out'])}")

    if notes:
        summary_txt = " | ".join(notes)
    elif has_any_player:
        summary_txt = f"主队伤停{h_inj['out_count']}人(观察{h_inj['q_count']}人) / 客队伤停{a_inj['out_count']}人(观察{a_inj['q_count']}人)（暂无当家核心突发缺阵）"
    else:
        summary_txt = "已核实官方报告：主队伤停0人 / 客队伤停0人（全员健康）"

    return {
        "injury_delta": delta,
        "home": h_inj,
        "away": a_inj,
        "has_star_questionable": has_star_q,
        "fetch_status": fetch_status,
        "fetched_at": fetched_at,
        "source": source,
        "summary": summary_txt,
    }


def project_nba_markets(
    final_home_pts: float,
    final_away_pts: float,
    margin_std: float = 12.2,
    total_std: float = 16.5,
    spread_home: Optional[float] = None,
    total_line: Optional[float] = None,
) -> Dict[str, Any]:
    """
    由主客队最终预期得分解析推算全部体彩竞彩篮球核心玩法：
    1. 胜负独赢（无平局，严格 2 选 1）
    2. 让分胜负（主让/客受让，严格 2 选 1）
    3. 大小分（大分/小分，严格 2 选 1）
    4. 体彩 12 档胜分差区间概率分布（替代足球 Top3 比分）
    """
    mu_m = final_home_pts - final_away_pts
    mu_t = final_home_pts + final_away_pts

    # 1. 独赢胜负（连续正态，NBA 无平局，0.5 为离散半整数边界）
    prob_home = float(norm.cdf(mu_m / margin_std))
    prob_home = round(max(0.02, min(0.98, prob_home)), 4)
    prob_away = round(1.0 - prob_home, 4)
    rec_ml = "H" if prob_home >= prob_away else "A"

    # 2. 让分盘（spread_home 为主队让分，如 -10.5 表示主队必须赢 >=11 分；+3.5 表示主队赢或输 <=3 分）
    spread_pick = spread_prob = spread_edge = None
    if spread_home is not None:
        # 主队打穿让分条件：actual_margin + spread_home > 0
        edge_h = round(mu_m + float(spread_home), 2)
        p_h_cover = float(norm.cdf(edge_h / margin_std))
        if p_h_cover >= 0.5:
            spread_pick = "HOME_COVER"
            spread_prob = round(p_h_cover, 4)
            spread_edge = round(edge_h, 2)
        else:
            spread_pick = "AWAY_COVER"
            spread_prob = round(1.0 - p_h_cover, 4)
            spread_edge = round(-edge_h, 2)

    # 3. 大小分盘
    total_pick = total_prob = total_edge = None
    if total_line is not None:
        edge_over = round(mu_t - float(total_line), 2)
        p_over = float(norm.cdf(edge_over / total_std))
        if p_over >= 0.5:
            total_pick = "OVER"
            total_prob = round(p_over, 4)
            total_edge = round(edge_over, 2)
        else:
            total_pick = "UNDER"
            total_prob = round(1.0 - p_over, 4)
            total_edge = round(-edge_over, 2)

    # 4. 体彩竞彩篮球 12 档胜分差区间（连续正态区间积分，零平局切分在 0 点）
    bands_def = [
        ("H_1_5", "主胜 1-5分", 0.0, 5.5),
        ("H_6_10", "主胜 6-10分", 5.5, 10.5),
        ("H_11_15", "主胜 11-15分", 10.5, 15.5),
        ("H_16_20", "主胜 16-20分", 15.5, 20.5),
        ("H_21_25", "主胜 21-25分", 20.5, 25.5),
        ("H_26P", "主胜 26+分", 25.5, 99.0),
        ("A_1_5", "客胜 1-5分", -5.5, 0.0),
        ("A_6_10", "客胜 6-10分", -10.5, -5.5),
        ("A_11_15", "客胜 11-15分", -15.5, -10.5),
        ("A_16_20", "客胜 16-20分", -20.5, -15.5),
        ("A_21_25", "客胜 21-25分", -25.5, -20.5),
        ("A_26P", "客胜 26+分", -99.0, -25.5),
    ]
    bands = []
    for code, label, lo, hi in bands_def:
        pr = float(norm.cdf((hi - mu_m) / margin_std) - norm.cdf((lo - mu_m) / margin_std))
        bands.append({"code": code, "label": label, "prob": round(max(0.001, pr), 4)})
    bands.sort(key=lambda x: x["prob"], reverse=True)

    return {
        "final_margin": round(mu_m, 2),
        "final_total": round(mu_t, 2),
        "prob_home": prob_home,
        "prob_away": prob_away,
        "recommended_ml": rec_ml,
        "spread_line": spread_home,
        "spread_pick": spread_pick,
        "spread_prob": spread_prob,
        "spread_edge": spread_edge,
        "total_line": total_line,
        "total_pick": total_pick,
        "total_prob": total_prob,
        "total_edge": total_edge,
        "top_margin_bands": bands[:4],
    }


def margin_to_band_code(actual_margin: int) -> str:
    """将真实主队净胜分转为体彩胜分差代码（如 H_6_10 / A_1_5）"""
    if actual_margin > 0:
        d = actual_margin
        p = "H"
    else:
        d = abs(actual_margin)
        p = "A"
    if d <= 5:
        return f"{p}_1_5"
    if d <= 10:
        return f"{p}_6_10"
    if d <= 15:
        return f"{p}_11_15"
    if d <= 20:
        return f"{p}_16_20"
    if d <= 25:
        return f"{p}_21_25"
    return f"{p}_26P"
