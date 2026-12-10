"""
NBA 无未来函数历史滚动回测引擎（0 成本实盘验准）
严格按比赛日滚动：预测某天比赛时，模型【只允许看到开球前一天为止的本赛季真实赛果】，
结合真实背靠背/客场旅途体能自动演算，检验胜负命中率、Brier 概率校准度、
净胜分误差(MAE)、总分误差(MAE)以及按模型分差分层的稳胆胜率。
"""
from __future__ import annotations

import json
from datetime import timedelta
from typing import Any, Dict, List

import numpy as np

from config import load_settings
from data_sources.espn_nba import fetch_nba_season_history
from data_sources.nba_teams import to_cn_team
from database import now_iso, save_backtest_run
from engine.nba_model import (
    NBARidgeModel,
    compute_nba_elo,
    compute_nba_fatigue,
    elo_to_margin,
    margin_to_band_code,
    project_nba_markets,
)


def run_nba_rolling_backtest(
    lookback_days: int = 30,
    save_to_db: bool = True,
    override_params: Dict[str, float] | None = None,
) -> Dict[str, Any]:
    settings = load_settings()
    if override_params:
        settings.update(override_params)

    xi = float(settings.get("ridge_xi", 0.012))
    alpha = float(settings.get("ridge_alpha", 4.5))
    elo_w = float(settings.get("elo_blend_weight", 0.30))
    margin_std = float(settings.get("margin_std", 12.2))
    total_std = float(settings.get("total_std", 16.5))
    b2b_away = float(settings.get("b2b_away_penalty", 2.3))
    b2b_home = float(settings.get("b2b_home_penalty", 1.3))
    alt_pen = float(settings.get("altitude_penalty", 1.1))

    df = fetch_nba_season_history(days_back=max(lookback_days + 25, 60))
    if df.empty or len(df) < 120:
        return {"error": f"本赛季 NBA 历史样本不足（仅 {len(df)} 场），暂无法回测"}

    max_date = df["Date"].max()
    start_test_date = max_date - timedelta(days=lookback_days)
    # 保证训练集至少有 80 场常规赛后再开始测
    min_train_date = df.iloc[min(80, len(df) - 1)]["Date"]
    effective_start = max(start_test_date, min_train_date)
    test_df = df[df["Date"] >= effective_start].copy()
    if test_df.empty:
        return {"error": "回测窗口内暂无完场比赛"}

    records: List[Dict[str, Any]] = []
    # 按自然日严格滚动重训（杜绝任何未来函数偷看！）
    for day_val, day_grp in test_df.groupby("Date"):
        train_df = df[df["Date"] < day_val]
        if len(train_df) < 60:
            continue
        ridge = NBARidgeModel(xi=xi, alpha=alpha).fit(train_df, ref_date=day_val)
        elo_map = compute_nba_elo(train_df)

        debias_m = float(settings.get("margin_debias_scale", 1.15))
        drift_w = float(settings.get("recent_total_drift_weight", 0.60))
        rec_drift = float(getattr(ridge, "recent_total_drift", 0.0))
        for _, row in day_grp.iterrows():
            h, a = str(row["HomeAbbr"]), str(row["AwayAbbr"])
            r_h, r_a = ridge.predict_scores(h, a)
            elo_m = elo_to_margin(elo_map.get(h, 1500.0), elo_map.get(a, 1500.0))
            base_m = ((1.0 - elo_w) * (r_h - r_a) + elo_w * elo_m) * debias_m
            base_t = (r_h + r_a) + drift_w * rec_drift

            fat = compute_nba_fatigue(
                h, a, str(row["KickoffUTC"]), train_df,
                b2b_away_pen=b2b_away, b2b_home_pen=b2b_home, altitude_pen=alt_pen,
            )
            final_m = base_m + fat["fatigue_delta"]
            final_t = base_t - 0.45 * (fat.get("home_penalty", 0.0) + fat.get("away_penalty", 0.0))
            fh = 0.5 * (final_t + final_m)
            fa = 0.5 * (final_t - final_m)

            proj = project_nba_markets(fh, fa, margin_std=margin_std, total_std=total_std)
            hs, as_ = int(row["HomeScore"]), int(row["AwayScore"])
            actual_m = hs - as_
            actual_t = hs + as_
            actual_out = "H" if hs > as_ else "A"
            hit = 1 if proj["recommended_ml"] == actual_out else 0
            y_h = 1.0 if actual_out == "H" else 0.0
            brier = (proj["prob_home"] - y_h) ** 2

            actual_band = margin_to_band_code(actual_m)
            top2_bands = [x["code"] for x in proj["top_margin_bands"][:2]]
            band_hit = 1 if actual_band in top2_bands else 0

            records.append(
                {
                    "date": day_val.strftime("%Y-%m-%d"),
                    "home_abbr": h,
                    "away_abbr": a,
                    "home_cn": to_cn_team(h),
                    "away_cn": to_cn_team(a),
                    "pred_home_pts": round(fh, 1),
                    "pred_away_pts": round(fa, 1),
                    "pred_margin": round(final_m, 1),
                    "pred_total": round(final_t, 1),
                    "prob_home": proj["prob_home"],
                    "pred_ml": proj["recommended_ml"],
                    "actual_score": f"{hs}-{as_}",
                    "actual_margin": actual_m,
                    "actual_total": actual_t,
                    "hit": hit,
                    "band_top2_hit": band_hit,
                    "brier": round(brier, 4),
                    "margin_err": round(abs(final_m - actual_m), 2),
                    "total_err": round(abs(final_t - actual_t), 2),
                    "home_b2b": fat["home_b2b"],
                    "away_b2b": fat["away_b2b"],
                }
            )

    total = len(records)
    if total == 0:
        return {"error": "回测记录为空"}

    ml_acc = round(sum(r["hit"] for r in records) / total, 4)
    band_acc = round(sum(r["band_top2_hit"] for r in records) / total, 4)
    avg_brier = round(sum(r["brier"] for r in records) / total, 4)
    margin_mae = round(float(np.mean([r["margin_err"] for r in records])), 2)
    total_mae = round(float(np.mean([r["total_err"] for r in records])), 2)

    # 按模型预期净胜分强度分层检验（验证咱们的稳胆筛选到底准不准！）
    tier_bins = [
        ("🛡️ 深盘强稳胆 (预计分差 ≥ 7分)", lambda r: abs(r["pred_margin"]) >= 7.0),
        ("🔥 中强主攻档 (预计分差 4~7分)", lambda r: 4.0 <= abs(r["pred_margin"]) < 7.0),
        ("⚖️ 焦灼五五开 (预计分差 < 4分)", lambda r: abs(r["pred_margin"]) < 4.0),
    ]
    tier_summaries = []
    for label, fn in tier_bins:
        sub = [r for r in records if fn(r)]
        if sub:
            hits = sum(r["hit"] for r in sub)
            tier_summaries.append(
                {
                    "tier": label,
                    "total": len(sub),
                    "hits": hits,
                    "acc": round(hits / len(sub), 4),
                    "margin_mae": round(float(np.mean([r["margin_err"] for r in sub])), 2),
                    "brier": round(float(np.mean([r["brier"] for r in sub])), 4),
                }
            )

    # 专门统计“对手背靠背”场次的真实胜率
    b2b_sub = [r for r in records if (r["home_b2b"] != r["away_b2b"])]
    b2b_summary = None
    if b2b_sub:
        b2b_hits = sum(r["hit"] for r in b2b_sub)
        b2b_summary = {"total": len(b2b_sub), "hits": b2b_hits, "acc": round(b2b_hits / len(b2b_sub), 4)}

    details = {
        "band_top2_accuracy": band_acc,
        "tier_summaries": tier_summaries,
        "b2b_summary": b2b_summary,
        "recent_games": sorted(records, key=lambda x: x["date"], reverse=True)[:40],
    }

    run_rec = {
        "created_at": now_iso(),
        "date_from": records[0]["date"],
        "date_to": records[-1]["date"],
        "total_games": total,
        "ml_accuracy": ml_acc,
        "brier_score": avg_brier,
        "margin_mae": margin_mae,
        "total_mae": total_mae,
        "details_json": json.dumps(details, ensure_ascii=False),
    }
    if save_to_db:
        save_backtest_run(run_rec)
    return {**run_rec, "details": details}
