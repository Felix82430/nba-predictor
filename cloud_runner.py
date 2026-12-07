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
    get_odds_history,
    has_auto_pushed,
    init_db,
    insert_odds_snapshot,
    list_games_with_predictions,
    list_reviews,
    mark_auto_pushed,
    mark_feishu_pushed,
    prune_redundant_predictions,
    purge_invalid_games,
    upsert_game,
)
from engine.nba_predictor import NBA_CACHE, predict_nba_game
from engine.nba_review import review_finished_nba_games, summarize_nba_reviews
from notify.feishu_bot import build_nba_daily_card, build_nba_review_card, send_feishu_card

BJT = timezone(timedelta(hours=8))


def sync_nba(days_back: int = 2, days_ahead: int = 4) -> Dict[str, int]:
    purged = purge_invalid_games()
    games = fetch_nba_scoreboard(days_back=days_back, days_ahead=days_ahead)
    snaps = 0
    for g in games:
        odds = g.pop("odds", {}) or {}
        upsert_game(g)
        gid = g["game_id"]
        # 首次记录时若含初盘 open，落真实初盘线与初盘水位（绝不拿即时水位假冒初盘水位）
        if odds.get("open_home_ml") or odds.get("open_spread_home") is not None or odds.get("open_over_under_line") is not None:
            with get_conn() as conn:
                cnt = conn.execute("SELECT COUNT(*) FROM odds_snapshots WHERE game_id=?", (gid,)).fetchone()[0]
            if cnt == 0:
                if insert_odds_snapshot(
                    gid, f"{odds.get('source','ESPN')}(初盘)",
                    odds.get("open_home_ml"),
                    odds.get("open_away_ml"),
                    odds.get("open_spread_home"),
                    odds.get("open_spread_home_odds"), odds.get("open_spread_away_odds"),
                    odds.get("open_over_under_line"),
                    odds.get("open_over_odds"), odds.get("open_under_odds"),
                ):
                    snaps += 1
        if insert_odds_snapshot(
            gid, odds.get("source", "ESPN"),
            odds.get("home_ml"), odds.get("away_ml"),
            odds.get("spread_home"), odds.get("spread_home_odds"), odds.get("spread_away_odds"),
            odds.get("over_under_line"), odds.get("over_odds"), odds.get("under_odds"),
        ):
            snaps += 1
    return {"synced_games": len(games), "new_odds_snapshots": snaps, "purged_invalid_games": purged}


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
        # 保护公证红线：已锁盘(is_locked=1)的比赛直接沿用原锁单，严禁早晚报再次插入覆盖锁单！
        if ex and ex.get("is_locked"):
            pred = ex
        else:
            pred = predict_nba_game(
                r,
                stage="PREMATCH",
                lock=False,
                fetch_live_summary=True,
            )
        bundle.append({"game": r, "prediction": pred})

    card = build_nba_daily_card(bundle, title_suffix=f"{now_bjt.strftime('%m月%d日')} {label}（共{len(bundle)}场）")
    res = send_feishu_card(card)
    if res.get("ok"):
        # 仅对实际渲染进卡片的前 10 场标记 pushed_feishu
        for it in bundle[:10]:
            mark_feishu_pushed(it["prediction"]["id"])
        if not force:
            mark_auto_pushed(push_key, "DAILY_BRIEF", f"{label} 推送 {len(bundle)} 场")
    return {"ok": res.get("ok"), "count": len(bundle), "feishu": res, "sync": sync_res}


def run_prematch_1h(force: bool = False) -> Dict[str, Any]:
    """
    v1.5 赛前终审锁单引擎（锁单窗口放宽至开球前 3.25 小时，力争锁单率 90%+）：
    - 距开球 75~195 分钟：只要盘口已开出（让分或独赢）且官方伤病已核实，即提前锁单
    - 距开球 2~75 分钟：临场兜底窗口，强制锁单，绝不留未锁盘比赛开打
    """
    sync_res = sync_nba(days_back=1, days_ahead=2)
    now_utc = datetime.now(timezone.utc)
    rows = list_games_with_predictions(status="SCHEDULED", limit=80)
    due = []
    for r in rows:
        pk = f"nba_pre1h_{r['game_id']}"
        ex = get_latest_prediction(r["game_id"])
        if not force and (has_auto_pushed(pk) or (ex and ex.get("is_locked"))):
            continue
        try:
            kdt = datetime.fromisoformat(r["kickoff_utc"].replace("Z", "+00:00"))
            mins = (kdt - now_utc).total_seconds() / 60.0
            if not (2.0 <= mins <= 195.0):
                continue
            # 开球前 75~195 分钟：要求已有赛前盘口再提前锁单，防止无盘口早锁；75 分钟内强制锁单兜底
            if mins > 75.0:
                oh = get_odds_history(r["game_id"], before_utc=r.get("kickoff_utc"))
                last_od = oh[-1] if oh else {}
                has_line = bool(
                    last_od.get("spread_home") is not None
                    or last_od.get("home_ml") is not None
                )
                if not has_line:
                    continue
            due.append((kdt, mins, r))
        except Exception:
            continue
    if not due:
        return {"ok": True, "count": 0, "sync": sync_res, "note": "当前无处于赛前3小时锁单窗口的 NBA 比赛"}

    NBA_CACHE.ensure_loaded()
    bundle = []
    skipped_started = 0
    skipped_unverified_inj = 0
    for kdt, mins, r in due:
        # 落库前二次核查开球截止时间，严防串行抓接口耗时越过开球线形成赛后伪锁单！
        if datetime.now(timezone.utc) >= kdt:
            skipped_started += 1
            continue
        # 若距开球 >75 分钟但伤病本次拉取失败，不提前锁死，等下一轮（<=75 分钟）临场再锁
        pred = predict_nba_game(r, stage="FINAL", lock=(mins <= 75.0), fetch_live_summary=True)
        if mins > 75.0:
            try:
                inj_st = str((json.loads(pred.get("injuries_json") or "{}")).get("fetch_status") or "")
            except Exception:
                inj_st = ""
            if inj_st in ("OK_CLEAN", "OK_HAS_INJURIES"):
                # 盘口 + 伤病双核实，立即升格为正式锁单
                with get_conn() as conn:
                    conn.execute("UPDATE predictions SET is_locked=1 WHERE id=?", (pred["id"],))
                pred["is_locked"] = 1
            else:
                skipped_unverified_inj += 1
                continue
        bundle.append({"game": r, "prediction": pred})

    if not bundle:
        return {
            "ok": True,
            "count": 0,
            "skipped_started": skipped_started,
            "skipped_unverified_inj": skipped_unverified_inj,
            "sync": sync_res,
        }

    card = build_nba_daily_card(bundle, title_suffix=f"⚡ 赛前终审锁单（已锁盘·{len(bundle)}场）")
    res = send_feishu_card(card)
    if res.get("ok"):
        for it in bundle[:10]:
            mark_feishu_pushed(it["prediction"]["id"])
            if not force:
                mark_auto_pushed(f"nba_pre1h_{it['game']['game_id']}", "PREMATCH_1H", it["game"]["home_team_cn"])
    return {
        "ok": res.get("ok"),
        "count": len(bundle),
        "skipped_started": skipped_started,
        "skipped_unverified_inj": skipped_unverified_inj,
        "feishu": res,
        "sync": sync_res,
    }


def run_daily_review(force: bool = False, push_feishu: bool = True) -> Dict[str, Any]:
    now_bjt = datetime.now(BJT)
    today_bjt = now_bjt.strftime("%Y-%m-%d")
    pk = f"nba_review_{today_bjt}"

    sync_res = sync_nba(days_back=4, days_ahead=4)
    newly = review_finished_nba_games()
    pruned = prune_redundant_predictions(keep_days=7)

    if not push_feishu or (not force and has_auto_pushed(pk)):
        return {
            "ok": True,
            "newly_reviewed": len(newly),
            "feishu_skipped": True,
            "pruned": pruned,
            "sync": sync_res,
        }

    # 修复“早上静默入库复盘后，下午 newly 为空导致当日飞书复盘卡永久漏发”Bug：
    # 只要今日尚未推送过飞书复盘，就把今日完场（或本次新入库）的全部复盘汇总发飞书！
    all_revs = list_reviews(limit=5000)
    today_revs = [
        r for r in all_revs
        if str(r.get("kickoff_bjt") or "")[:10] == today_bjt
    ]
    report_batch = newly if newly else today_revs
    if not report_batch:
        return {"ok": True, "newly_reviewed": 0, "pruned": pruned, "sync": sync_res, "note": "今日暂无可推送复盘场次"}

    summary = summarize_nba_reviews(all_revs)
    res = send_feishu_card(build_nba_review_card(summary, report_batch))
    if res.get("ok") and not force and now_bjt.hour >= 14:
        mark_auto_pushed(pk, "DAILY_REVIEW", f"复盘推送 {len(report_batch)} 场")
    return {"ok": res.get("ok"), "newly_reviewed": len(newly), "reported_count": len(report_batch), "pruned": pruned, "feishu": res, "sync": sync_res}


def _needs_prediction_refresh(
    game: Dict[str, Any],
    pred: Optional[Dict[str, Any]],
    hrs_to_kickoff: float,
    force_refresh_stale: bool = False,
) -> tuple[bool, str]:
    """判断未开赛且未锁盘的 NBA 比赛是否需要重算预测（彻底消灭 48h 零伤病/旧盘口僵尸占位）"""
    if pred is None:
        return True, "首次生成预测"
    if pred.get("is_locked"):
        return False, "已锁盘保护"

    # 1. 检查伤病是否从未采集、拉取失败、或属于旧版空伤病占位
    try:
        inj = json.loads(pred.get("injuries_json") or "{}")
    except Exception:
        inj = {}
    f_status = str(inj.get("fetch_status") or "")
    has_any_player = bool(((inj.get("home") or {}).get("players") or []) or ((inj.get("away") or {}).get("players") or []))
    if f_status in ("NOT_FETCHED", "FAILED"):
        return True, f"伤病状态异常({f_status})"
    if not f_status and not has_any_player:
        return True, "旧版空伤病占位需补采"

    # 2. 检查赛前盘口是否首次开出或出现实质变盘（让分 >=1.0 分或大小分 >=1.5 分）
    odds_hist = get_odds_history(game["game_id"], before_utc=game.get("kickoff_utc"))
    if odds_hist:
        last_od = odds_hist[-1]
        if pred.get("spread_line") is None and last_od.get("spread_home") is not None:
            return True, "让分盘首次开出"
        if pred.get("total_line") is None and last_od.get("over_under_line") is not None:
            return True, "大小分盘首次开出"
        if pred.get("market_prob_home") is None and last_od.get("home_implied") is not None:
            return True, "独赢赔率首次开出"
        if pred.get("spread_line") is not None and last_od.get("spread_home") is not None:
            if abs(float(last_od["spread_home"]) - float(pred["spread_line"])) >= 1.0:
                return True, f"让分盘实质变动({pred['spread_line']}→{last_od['spread_home']})"
        if pred.get("total_line") is not None and last_od.get("over_under_line") is not None:
            if abs(float(last_od["over_under_line"]) - float(pred["total_line"])) >= 1.5:
                return True, f"大小分盘实质变动({pred['total_line']}→{last_od['over_under_line']})"

    # 3. 检查时效性：赛前 24 小时内距上次预测超过 4 小时（或强制刷新）自动重刷最新伤病与盘口
    if force_refresh_stale:
        return True, "手动强制刷新"
    try:
        pdt = datetime.fromisoformat(str(pred["created_at"]).replace("Z", "+00:00"))
        age_hrs = (datetime.now(timezone.utc) - pdt).total_seconds() / 3600.0
        if hrs_to_kickoff <= 24.0 and age_hrs >= 4.0:
            return True, f"临近赛程超{age_hrs:.1f}h自动刷新伤病盘口"
        if hrs_to_kickoff <= 48.0 and age_hrs >= 10.0:
            return True, f"预测已过{age_hrs:.1f}h例行刷新"
    except Exception:
        pass
    return False, "最新有效"


def ensure_upcoming_predicted_for_web(max_per_run: int = 24, force_refresh_stale: bool = False) -> int:
    """
    智能维护未来 48 小时内所有未开赛 NBA 预测：
    - 首次生成 + 伤病缺失重采 + 盘口初开/变盘重算 + 临近定时刷新（严守已锁盘绝不覆盖）
    - 24h 内拉取单场 summary + 全联盟 /injuries 双源；24~48h 复用全联盟 /injuries 缓存，永不写死 0 伤病！
    """
    now_utc = datetime.now(timezone.utc)
    rows = list_games_with_predictions(status="SCHEDULED", limit=80)
    todo = []
    for r in rows:
        try:
            kdt = datetime.fromisoformat(r["kickoff_utc"].replace("Z", "+00:00"))
            hrs = (kdt - now_utc).total_seconds() / 3600.0
            if not (0.05 <= hrs <= 56.0):
                continue
        except Exception:
            continue
        ex = get_latest_prediction(r["game_id"])
        need, reason = _needs_prediction_refresh(r, ex, hrs, force_refresh_stale=force_refresh_stale)
        if need:
            todo.append((hrs, r, reason))
    if not todo:
        return 0
    todo.sort(key=lambda x: x[0])
    batch = todo[:max_per_run]
    NBA_CACHE.ensure_loaded()
    done = 0
    for hrs, r, _reason in batch:
        try:
            kdt = datetime.fromisoformat(r["kickoff_utc"].replace("Z", "+00:00"))
            if datetime.now(timezone.utc) >= kdt:
                continue
        except Exception:
            pass
        # 56小时内统一拉取单场 summary + 全联盟 /injuries 双源，确保球衣号与核心领袖 100% 齐全
        predict_nba_game(r, stage="PREMATCH", lock=False, fetch_live_summary=True)
        done += 1
    return done


def run_auto() -> Dict[str, Any]:
    now_bjt = datetime.now(BJT)
    h = now_bjt.hour
    out: Dict[str, Any] = {"bjt_time": now_bjt.strftime("%Y-%m-%d %H:%M")}
    # 1. 每次云端唤醒都自动核对近 4 天完场赛果入库；13~23 点顺手推送当日飞书复盘卡（自动去重且不再因早上入库而漏发）
    out["daily_review"] = run_daily_review(push_feishu=(13 <= h <= 23))
    # 2. 放宽早晚报迟到补跑窗口（容忍 GitHub Actions 延迟 3~4 小时）
    if 5 <= h <= 13:
        out["daily_morning"] = run_daily_brief("0730", "早间临场简报")
    if 17 <= h <= 23:
        out["daily_evening"] = run_daily_brief("1930", "次日早盘预告")
    # 3. 赛前约 1 小时临场终审与锁盘（含开球前二次截止检查）
    out["prematch_1h"] = run_prematch_1h()
    # 4. 智能刷新未来 48h 所有未锁盘预测（补伤病/补初盘/跟变盘）
    out["web_refreshed"] = ensure_upcoming_predicted_for_web()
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
