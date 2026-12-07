"""
NBA 专属飞书自定义机器人推送模块（同群推送，橙金/火红篮球卡片与足球蓝紫卡一眼区分！）
支持：
1. 每日早盘 / 晚盘 NBA 焦点简报卡片（按把握度降序，明牌胜负/让分/大小分/胜分差）
2. 赛前临场伤病锁单终审卡片
3. 下午 NBA 赛后四维明牌复盘卡片（独赢/让分/大小分/胜分差 + 锁死配串）
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from typing import Any, Dict, List, Optional

import httpx

from config import NBA_SITE_URL, load_settings


def _gen_sign(secret: str, timestamp: str) -> str:
    s = f"{timestamp}\n{secret}"
    h = hmac.new(s.encode("utf-8"), digestmod=hashlib.sha256).digest()
    return base64.b64encode(h).decode("utf-8")


def send_feishu_card(
    card: Dict[str, Any],
    webhook_url: Optional[str] = None,
    secret: Optional[str] = None,
) -> Dict[str, Any]:
    settings = load_settings()
    url = (webhook_url or os.environ.get("FEISHU_WEBHOOK") or settings.get("feishu_webhook") or "").strip()
    sec = (secret if secret is not None else (os.environ.get("FEISHU_SECRET") or settings.get("feishu_secret") or "")).strip()
    if not url:
        return {"ok": False, "error": "未配置飞书 Webhook"}
    payload: Dict[str, Any] = {"msg_type": "interactive", "card": card}
    if sec:
        ts = str(int(time.time()))
        payload["timestamp"] = ts
        payload["sign"] = _gen_sign(sec, ts)
    try:
        with httpx.Client(timeout=10.0) as cli:
            r = cli.post(url, json=payload)
            d = r.json()
            if r.status_code == 200 and isinstance(d, dict) and d.get("code") == 0:
                return {"ok": True, "response": d}
            return {"ok": False, "error": f"飞书返回异常(HTTP {r.status_code})：{d}"}
    except Exception as e:
        return {"ok": False, "error": f"飞书推送异常：{e}"}


def build_nba_daily_card(bundle: List[Dict[str, Any]], title_suffix: str = "每日焦点初判简报") -> Dict[str, Any]:
    from engine.nba_predictor import compute_nba_confidence

    enriched = []
    for item in bundle:
        conf = compute_nba_confidence(item["prediction"])
        enriched.append({**item, "conf": conf})
    enriched.sort(key=lambda x: x["conf"].get("rank_score", x["conf"]["score"]), reverse=True)

    light_ic = {"GREEN": "🟢", "YELLOW": "🟡", "RED": "🔴"}
    top_bits = [
        f"No.{i+1} {e['game']['away_team_cn']}@{e['game']['home_team_cn']}({e['conf']['score']:.0f}分)"
        for i, e in enumerate(enriched[:3])
    ]
    elements: List[Dict[str, Any]] = [
        {
            "tag": "div",
            "text": {
                "tag": "lark_md",
                "content": (
                    "🏆 **🏀 NBA 盘口精选优先（让分/大小分主推 · 剔除<1.35蚊子肉独赢 · 红灯压底）**\n"
                    + " · ".join(top_bits)
                ),
            },
        },
        {"tag": "hr"},
    ]

    for idx, e in enumerate(enriched[:10], 1):
        g = e["game"]
        p = e["prediction"]
        c = e["conf"]
        ic = light_ic.get(p.get("traffic_light", "GREEN"), "🟢")
        lock_tag = "🔒已锁盘" if p.get("is_locked") else "初判"
        ml_zh = f"{g['home_team_cn']}胜" if p["recommended_ml"] == "H" else f"{g['away_team_cn']}胜"
        ml_prob = p["prob_home"] if p["recommended_ml"] == "H" else p["prob_away"]

        sp_txt = ""
        if p.get("spread_line") is not None and p.get("spread_pick"):
            sp_side = f"{g['home_team_cn']}{p['spread_line']:+.1f}" if p["spread_pick"] == "HOME_COVER" else f"{g['away_team_cn']}{-p['spread_line']:+.1f}"
            sp_badge = "💎精选" if c["is_spread_play"] else ""
            sp_txt = f"让分：**{sp_side}**({p['spread_prob']*100:.0f}%{sp_badge})"

        ou_txt = ""
        if p.get("total_line") is not None and p.get("total_pick"):
            ou_side = f"大分(>{p['total_line']:.1f})" if p["total_pick"] == "OVER" else f"小分(<{p['total_line']:.1f})"
            ou_badge = "🔥精选" if c["is_total_play"] else ""
            ou_txt = f"大小：**{ou_side}**({p['total_prob']*100:.0f}%{ou_badge})"

        ml_warn = "⚠️低赔勿单买" if c.get("is_ml_low_odds") else f"{ml_prob*100:.1f}%"
        ml_txt = f"独赢：**{ml_zh}**({ml_warn})"
        pick_line = " ｜ ".join([x for x in (sp_txt, ou_txt, ml_txt) if x])

        bands = json.loads(p.get("margin_bands_json") or "[]")
        band_str = " / ".join(f"{b['label']}({b['prob']*100:.0f}%)" for b in bands[:2])

        fat = json.loads(p.get("fatigue_json") or "{}")
        inj = json.loads(p.get("injuries_json") or "{}")
        extra = []
        if fat.get("home_b2b") or fat.get("away_b2b"):
            extra.append(f"🔋 体能：{fat.get('summary','')}")
        if inj.get("summary") and "暂无当家核心" not in inj.get("summary", ""):
            extra.append(f"🏥 伤病：{inj.get('summary')}")
        extra_md = ("\n• " + "\n• ".join(extra)) if extra else ""

        fh_raw = float(p["final_home_pts"])
        fa_raw = float(p["final_away_pts"])
        fh_i = int(round(fh_raw))
        fa_i = int(round(fa_raw))
        if fh_i == fa_i:
            raw_sum = fh_raw + fa_raw
            if p["recommended_ml"] == "H":
                if abs((fh_i + fa_i - 1) - raw_sum) <= abs((fh_i + fa_i + 1) - raw_sum):
                    fa_i -= 1
                else:
                    fh_i += 1
            else:
                if abs((fh_i + fa_i - 1) - raw_sum) <= abs((fh_i + fa_i + 1) - raw_sum):
                    fh_i -= 1
                else:
                    fa_i += 1
        md = (
            f"**No.{idx} {ic} [{g.get('stage_tag','常规赛')}] {g['away_team_cn']}(客) @ {g['home_team_cn']}(主)**"
            f" · {g['kickoff_bjt'][5:]} · `{c['score']:.0f}分 {lock_tag}`\n"
            f"• 预计比分：**{g['away_team_cn']}(客) {fa_i} : {fh_i} {g['home_team_cn']}(主)**（主净胜 {p['final_margin']:+.1f} / 总分 {p['final_total']:.1f}）\n"
            f"• 盘口主推：{pick_line}\n"
            f"• 胜分差前2：{band_str}{extra_md}\n"
            f"• 体检：{p.get('traffic_note','')}"
        )
        elements.append({"tag": "div", "text": {"tag": "lark_md", "content": md}})
        if idx < min(len(enriched), 10):
            elements.append({"tag": "hr"})

    elements.append(
        {
            "tag": "note",
            "elements": [{"tag": "plain_text", "content": f"📱 手机直看 NBA 完整盘口与复盘：{NBA_SITE_URL}"}],
        }
    )
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {"tag": "plain_text", "content": f"🏀 NBA 量化 · {title_suffix}"},
            "template": "orange",
        },
        "elements": elements,
    }


def build_nba_review_card(summary: Dict[str, Any], newly: List[Dict[str, Any]]) -> Dict[str, Any]:
    sp_line = (
        f" ｜ 让分(ATS)：**{summary['spread_hits']}/{summary['spread_total']}（{summary['spread_acc']*100:.1f}%）**"
        if summary.get("spread_acc") is not None
        else ""
    )
    ou_line = (
        f" ｜ 大小分：**{summary['total_ou_hits']}/{summary['total_ou_count']}（{summary['total_ou_acc']*100:.1f}%）**"
        if summary.get("total_ou_acc") is not None
        else ""
    )
    sp_p_txt = (
        f"让分 **{summary['spread_profit']:+.1f}元(ROI {summary['spread_roi']:+.1f}%)**"
        if summary.get("spread_profit") is not None
        else ""
    )
    ou_p_txt = (
        f"大小 **{summary['total_ou_profit']:+.1f}元(ROI {summary['total_ou_roi']:+.1f}%)**"
        if summary.get("total_ou_profit") is not None
        else ""
    )
    ml_p_part = (
        f"独赢 **{summary['ml_profit']:+.1f}元(ROI {summary['ml_roi']:+.1f}%)**"
        if summary.get("ml_profit") is not None
        else ""
    )
    pnl_parts = [x for x in (sp_p_txt, ou_p_txt, ml_p_part) if x]
    ml_p_txt = f"\n**💰 均注100元**：{' ｜ '.join(pnl_parts)}" if pnl_parts else ""
    gr_txt = (
        f" ｜ 🟢绿灯命中：**{summary['green_hits']}/{summary['green_total']}（{summary['green_acc']*100:.1f}%）**"
        if summary.get("green_acc") is not None
        else ""
    )

    head_md = (
        f"**累计复盘**：**{summary['total']}** 场{gr_txt}\n"
        f"**独赢胜负(2选1)**：**{summary['ml_hits']}/{summary['total']}（{summary['ml_acc']*100:.1f}%）**{sp_line}{ou_line}\n"
        f"**胜分差前2猜中**：**{summary['band_top2_hits']}/{summary['total']}（{summary['band_top2_acc']*100:.1f}%）**"
        f" ｜ 分差均误 {summary.get('avg_margin_err','-')} 分 · 总分均误 {summary.get('avg_total_err','-')} 分"
        f"{ml_p_txt}"
    )

    elements: List[Dict[str, Any]] = [{"tag": "div", "text": {"tag": "lark_md", "content": head_md}}]

    pr_days = ((summary.get("parlay_review") or {}).get("by_day") or {})
    if pr_days:
        latest_d = sorted(pr_days.keys(), reverse=True)[0]
        plines = [f"**🧩 {latest_d} 锁单配串核对（全中才算红，错1场亏100）**"]
        for p in pr_days[latest_d]:
            st = "✅全中红单" if p["hit"] else f"❌错{p['miss_legs']}场·返0元"
            pft = f" · {p['profit']:+.1f}元" if p.get("profit") is not None else ""
            lgs = " + ".join(f"{'✅' if l['hit'] else '❌'}{l['match']}({l['pick']}|{l['score']})" for l in p["legs"])
            plines.append(f"• {p['icon']} **{p['name']}** {st}{pft}\n  {lgs}")
        elements.append({"tag": "hr"})
        elements.append({"tag": "div", "text": {"tag": "lark_md", "content": "\n".join(plines)}})

    elements.append({"tag": "hr"})
    for idx, r in enumerate(newly[:9], 1):
        ml_tag = "独赢✅" if r["ml_hit"] else "独赢❌"
        sp_tag = "让分✅" if r.get("spread_hit") == 1 else ("让分❌" if r.get("spread_hit") == 0 else "让分➖")
        ou_tag = "大小✅" if r.get("total_hit") == 1 else ("大小❌" if r.get("total_hit") == 0 else "大小➖")
        bd_tag = "🎯胜分差中" if r.get("band_top2_hit") else "胜分差偏"
        pft = f" | {r['ml_profit']:+.1f}元" if r.get("ml_profit") is not None else ""
        md = (
            f"**No.{idx}（{r.get('confidence_score',0):.0f}分）{r['away_team_cn']} {r['actual_away_score']}-{r['actual_home_score']} {r['home_team_cn']}(主)**\n"
            f"• 明牌：**{ml_tag}** ｜ **{sp_tag}** ｜ **{ou_tag}** ｜ {bd_tag}{pft}\n"
            f"• {r['root_cause_analysis']}"
        )
        elements.append({"tag": "div", "text": {"tag": "lark_md", "content": md}})

    elements.append(
        {"tag": "note", "elements": [{"tag": "plain_text", "content": f"📱 完整战绩与历史回测：{NBA_SITE_URL}"}]}
    )
    return {
        "config": {"wide_screen_mode": True},
        "header": {"title": {"tag": "plain_text", "content": "🏀 NBA 每日赛后四维复盘报告"}, "template": "red"},
        "elements": elements,
    }
