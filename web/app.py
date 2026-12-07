"""
NBA 量化预测与复盘系统 — 本机 FastAPI 控制台（端口 8766，与足球 8765 独立不冲突）
"""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse

from config import DOCS_DIR
from cloud_runner import ensure_upcoming_predicted_for_web, sync_nba
from database import init_db
from engine.nba_backtest import run_nba_rolling_backtest
from engine.nba_review import review_finished_nba_games
from export_site import export_static_site

app = FastAPI(title="🏀 NBA 量化预测与复盘控制台", version="1.0")


@app.on_event("startup")
def _startup() -> None:
    init_db()
    if not (DOCS_DIR / "index.html").exists():
        export_static_site()


@app.get("/", response_class=HTMLResponse)
def index():
    return FileResponse(str(DOCS_DIR / "index.html"))


@app.get("/data.json")
def get_data_json():
    return FileResponse(str(DOCS_DIR / "data.json"))


@app.post("/api/refresh")
def api_refresh():
    s = sync_nba(days_back=2, days_ahead=4)
    n = ensure_upcoming_predicted_for_web(max_per_run=25, force_refresh_stale=True)
    rev = review_finished_nba_games()
    exp = export_static_site()
    return {"ok": True, "sync": s, "predicted": n, "reviewed": len(rev), "export": exp}


@app.post("/api/backtest")
def api_backtest(days: int = 35):
    r = run_nba_rolling_backtest(lookback_days=days, save_to_db=True)
    export_static_site()
    return {"ok": True, "total_games": r.get("total_games"), "ml_accuracy": r.get("ml_accuracy")}
