"""
NBA GitHub Actions 0成本云端定时任务入口（与足球完全错峰！）
北京时间作息：
- 07:30 (daily_morning) : 早间 NBA 开赛前终盘+官方伤病汇总简报
- 08:30 / 09:30 / 10:30 (prematch_1h) : 临场 1 小时伤病核查 + 锁单推送
- 14:30 (daily_review)  : 全部 NBA 比赛完场后，自动四维明牌复盘 + 清理 7 天旧草稿
- 19:30 (daily_evening) : 次日 NBA 赛程早盘初判预告
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

from data_sources.espn_nba import fetch_nba_scoreboard
from database import (
    get_conn,
    get_latest_prediction,
    has_auto_pushed,
    init_db,
    insert_odds_snapshot,
    list_games_with_predictions,
    list_reviews,
    mark_auto_pushed,
    mark_feishu_pushed,
    prune_redundant_predictions,
    upsert_game,
)
from engine.nba_predictor import NBA_CACHE, predict_nba_game
from engine.nba_review import review_finished_nba_games, summarize_nba_reviews
from notify.feishu_bot import build_nba_daily_card, build_nba_review_card, send_feishu_card

BJT = timezone(timedelta(hours=8))


def sync_nba(days_back: int = 2, days_ahead: int = 4) -> Dict[str, int]:
    games = fetch_nba_scoreboard(days_back=days_back, days_ahead=days_ahead)
    snaps = 0
    for g in games:
        odds = g.pop("odds", {}) or {}
        upsert_game(g)
        gid = g["game_id"]
        # 首次记录时若含初盘 open，先落初盘基准点
        if odds.get("open_home_ml") or odds.get("open_spread_home") is not None:
            with get_conn() as conn:
                cnt = conn.execute("SELECT COUNT(*) FROM odds_snapshots WHERE game_id=?", (gid,)).fetchone()[0]
            if cnt == 0:
                if insert_odds_snapshot(
                    gid, f"{odds.get('source','ESPN')}(初盘)",
                    odds.get("open_home_ml") or odds.get("home_ml"),
                    odds.get("open_away_ml") or odds.get("away_ml"),
                    odds.get("open_spread_home") if odds.get("open_spread_home") is not None else odds.get("spread_home"),
                    odds.get("spread_home_odds"), odds.get("spread_away_odds"),
                    odds.get("open_over_under_line") if odds.get("open_over_under_line") is not None else odds.get("over_under_line"),
                    odds.get("over_odds"), odds.get("under_odds"),
                ):
                    snaps += 1
        if insert_odds_snapshot(
            gid, odds.get("source", "ESPN"),
            odds.get("home_ml"), odds.get("away_ml"),
            odds.get("spread_home"), odds.get("spread_home_odds"), odds.get("spread_away_odds"),
            odds.get("over_under_line"), odds.get("over_odds"), odds.get("under_odds"),
        ):
            snaps += 1
    return {"synced_games": len(games), "new_odds_snapshots": snaps}


def run_daily_brief(slot_tag: str, label: str, force: bool = False) -> Dict[str, Any]:
    now_bjt = datetime.now(BJT)
    push_key = f"nba_brief_{now_bjt.strftime('%Y-%m-%d')}_{slot_tag}"
    if not force and has_auto_pushed(push_key):
        return {"ok": True, "skipped": True, "reason": f"今日 {label} 已推送"}

    sync_res = sync_nba(days_back=2, days_ahead=4)
    now_utc = datetime.now(timezone.utc)
    rows = list_games_with_predictions(status="SCHEDULED", limit=80)
    target = []
    for r in rows:
        try:
            kdt = datetime.fromisoformat(r["kickoff_utc"].replace("Z", "+00:00"))
            hrs = (kdt - now_utc).total_seconds() / 3600.0
            if 0.3 <= hrs <= 24.0:
                target.append(r)
        except Exception:
            continue
    if not target:
        return {"ok": True, "count": 0, "sync": sync_res, "note": "未来24小时无 NBA 比赛"}

    NBA_CACHE.ensure_loaded()
    bundle = []
    for r in target:
        ex = get_latest_prediction(r["game_id"])
        pred = predict_nba_game(
            r,
            stage=ex["stage"] if ex else "PREMATCH",
            lock=bool(ex["is_locked"]) if ex else False,
            fetch_live_summary=True,
        )
        bundle.append({"game": r, "prediction": pred})

    card = build_nba_daily_card(bundle, title_suffix=f"{now_bjt.strftime('%m月%d日')} {label}（共{len(bundle)}场）")
    res = send_feishu_card(card)
    if res.get("ok"):
        for it in bundle:
            mark_feishu_pushed(it["prediction"]["id"])
        if not force:
            mark_auto_pushed(push_key, "DAILY_BRIEF", f"{label} 推送 {len(bundle)} 场")
    return {"ok": res.get("ok"), "count": len(bundle), "feishu": res, "sync": sync_res}


def run_prematch_1h(force: bool = False) -> Dict[str, Any]:
    sync_res = sync_nba(days_back=1, days_ahead=2)
    now_utc = datetime.now(timezone.utc)
    rows = list_games_with_predictions(status="SCHEDULED", limit=80)
    due = []
    for r in rows:
        pk = f"nba_pre1h_{r['game_id']}"
        if not force and has_auto_pushed(pk):
            continue
        try:
            kdt = datetime.fromisoformat(r["kickoff_utc"].replace("Z", "+00:00"))
            mins = (kdt - now_utc).total_seconds() / 60.0
            if 1.0 <= mins <= 105.0:
                due.append(r)
        except Exception:
            continue
    if not due:
        return {"ok": True, "count": 0, "sync": sync_res, "note": "当前无处于赛前1小时窗口的 NBA 比赛"}

    NBA_CACHE.ensure_loaded()
    bundle = []
    for r in due:
        pred = predict_nba_game(r, stage="FINAL", lock=True, fetch_live_summary=True)
        bundle.append({"game": r, "prediction": pred})

    card = build_nba_daily_card(bundle, title_suffix=f"⚡ 赛前临场伤病终审（已锁盘·{len(bundle)}场）")
    res = send_feishu_card(card)
    if res.get("ok"):
        for it in bundle:
            mark_feishu_pushed(it["prediction"]["id"])
            if not force:
                mark_auto_pushed(f"nba_pre1h_{it['game']['game_id']}", "PREMATCH_1H", it["game"]["home_team_cn"])
    return {"ok": res.get("ok"), "count": len(bundle), "feishu": res, "sync": sync_res}


def run_daily_review(force: bool = False, push_feishu: bool = True) -> Dict[str, Any]:
    now_bjt = datetime.now(BJT)
    pk = f"nba_review_{now_bjt.strftime('%Y-%m-%d')}"

    sync_res = sync_nba(days_back=4, days_ahead=4)
    newly = review_finished_nba_games()
    pruned = prune_redundant_predictions(keep_days=7)

    if not newly:
        return {"ok": True, "newly_reviewed": 0, "pruned": pruned, "sync": sync_res}

    if not push_feishu or (not force and has_auto_pushed(pk)):
        return {
            "ok": True,
            "newly_reviewed": len(newly),
            "feishu_skipped": True,
            "pruned": pruned,
            "sync": sync_res,
        }

    all_revs = list_reviews(limit=5000)
    summary = summarize_nba_reviews(all_revs)
    res = send_feishu_card(build_nba_review_card(summary, newly))
    if res.get("ok") and not force and now_bjt.hour >= 14:
        mark_auto_pushed(pk, "DAILY_REVIEW", f"复盘 {len(newly)} 场")
    return {"ok": res.get("ok"), "newly_reviewed": len(newly), "pruned": pruned, "feishu": res, "sync": sync_res}


def ensure_upcoming_predicted_for_web(max_per_run: int = 18) -> int:
    """保证未来 48 小时内所有 NBA 比赛在手机网页上都已生成预测，单轮最多补 18 场防超时"""
    now_utc = datetime.now(timezone.utc)
    rows = list_games_with_predictions(status="SCHEDULED", limit=80)
    missing = []
    for r in rows:
        if r.get("prediction_id"):
            continue
        try:
            kdt = datetime.fromisoformat(r["kickoff_utc"].replace("Z", "+00:00"))
            hrs = (kdt - now_utc).total_seconds() / 3600.0
            if 0.0 <= hrs <= 48.0:
                missing.append((hrs, r))
        except Exception:
            continue
    if not missing:
        return 0
    missing.sort(key=lambda x: x[0])
    batch = missing[:max_per_run]
    NBA_CACHE.ensure_loaded()
    for hrs, r in batch:
        predict_nba_game(r, stage="PREMATCH", lock=False, fetch_live_summary=(hrs <= 20.0))
    return len(batch)


def run_auto() -> Dict[str, Any]:
    now_bjt = datetime.now(BJT)
    h = now_bjt.hour
    out: Dict[str, Any] = {"bjt_time": now_bjt.strftime("%Y-%m-%d %H:%M")}
    # 每次云端唤醒都自动核对近 4 天已完场赛果入库，彻底杜绝因队列延迟漏复盘；13~23 点顺手推送飞书复盘卡（自动去重）
    out["daily_review"] = run_daily_review(push_feishu=(13 <= h <= 23))
    if 6 <= h <= 12:
        out["daily_morning"] = run_daily_brief("0730", "早间临场简报")
    if 18 <= h <= 23:
        out["daily_evening"] = run_daily_brief("1930", "次日早盘预告")
    out["prematch_1h"] = run_prematch_1h()
    out["web_filled"] = ensure_upcoming_predicted_for_web()
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="NBA 云端定时任务")
    parser.add_argument("--task", default="auto", choices=["auto", "daily_morning", "daily_evening", "prematch_1h", "daily_review"])
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    init_db()
    if args.task == "daily_morning":
        res = run_daily_brief("0730", "早间临场简报", force=args.force)
    elif args.task == "daily_evening":
        res = run_daily_brief("1930", "次日早盘预告", force=args.force)
    elif args.task == "prematch_1h":
        res = run_prematch_1h(force=args.force)
    elif args.task == "daily_review":
        res = run_daily_review(force=args.force)
    else:
        res = run_auto()
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
