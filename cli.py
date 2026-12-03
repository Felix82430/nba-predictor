"""
NBA 量化预测与复盘系统 — 命令行总控
"""
from __future__ import annotations

import argparse
import json

from cloud_runner import ensure_upcoming_predicted_for_web, run_daily_brief, run_daily_review, sync_nba
from database import init_db, list_games_with_predictions, list_reviews
from engine.nba_backtest import run_nba_rolling_backtest
from engine.nba_review import review_finished_nba_games, summarize_nba_reviews
from export_site import export_static_site


def main() -> None:
    parser = argparse.ArgumentParser(description="🏀 NBA 量化预测与复盘系统 CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("sync", help="同步 NBA 近期赛程、完场比分与三盘赔率")
    sub.add_parser("predict", help="为未来48小时未开赛 NBA 生成预测")
    sub.add_parser("review", help="增量核对新完场 NBA 比赛")
    p_bt = sub.add_parser("backtest", help="运行 NBA 无未来函数历史滚动回测")
    p_bt.add_argument("--days", type=int, default=35)
    sub.add_parser("export", help="导出静态云端网页 docs/index.html 与 docs/data.json")
    p_push = sub.add_parser("push-feishu", help="手动推送飞书 NBA 卡片")
    p_push.add_argument("--mode", choices=["morning", "evening", "review"], default="morning")
    p_srv = sub.add_parser("serve", help="启动本机 Web 控制台（默认 8766 端口）")
    p_srv.add_argument("--port", type=int, default=8766)

    args = parser.parse_args()
    init_db()
    if args.cmd == "sync":
        print(json.dumps(sync_nba(days_back=2, days_ahead=4), ensure_ascii=False, indent=2))
    elif args.cmd == "predict":
        n = ensure_upcoming_predicted_for_web(max_per_run=30)
        print(json.dumps({"ok": True, "predicted": n, "scheduled": len(list_games_with_predictions(status="SCHEDULED", limit=80))}, ensure_ascii=False, indent=2))
    elif args.cmd == "review":
        newly = review_finished_nba_games()
        s = summarize_nba_reviews(list_reviews(limit=5000))
        print(json.dumps({"ok": True, "newly_reviewed": len(newly), "summary": s}, ensure_ascii=False, indent=2))
    elif args.cmd == "backtest":
        r = run_nba_rolling_backtest(lookback_days=args.days, save_to_db=True)
        print(json.dumps({k: v for k, v in r.items() if k != "details_json"}, ensure_ascii=False, indent=2))
    elif args.cmd == "export":
        print(json.dumps(export_static_site(), ensure_ascii=False, indent=2))
    elif args.cmd == "push-feishu":
        if args.mode == "review":
            print(json.dumps(run_daily_review(force=True), ensure_ascii=False, indent=2))
        elif args.mode == "evening":
            print(json.dumps(run_daily_brief("1930", "次日早盘预告", force=True), ensure_ascii=False, indent=2))
        else:
            print(json.dumps(run_daily_brief("0730", "早间临场简报", force=True), ensure_ascii=False, indent=2))
    elif args.cmd == "serve":
        import uvicorn
        uvicorn.run("web.app:app", host="127.0.0.1", port=args.port, reload=False)


if __name__ == "__main__":
    main()
