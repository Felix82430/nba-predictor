"""
ESPN NBA 0成本免费数据源客户端
- 实时赛程与完场比分（含四节比分、加时）
- 完整三盘赔率（初盘 + 即时盘）：独赢 Moneyline、让分 Spread、大小分 Total
- 单场深度摘要：官方伤病报告（Out/Doubtful/Questionable）、球队核心得分/助攻/篮板手、近 5 场战绩、完场四要素统计
- 赛季历史完场赛果抓取（带 24h 本地缓存，供无未来函数滚动回测与实时净效率模型训练）
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import httpx
import pandas as pd
from scipy.optimize import brentq

from config import CACHE_DIR, ensure_dirs
from data_sources.nba_players_cn import (
    is_known_star,
    normalize_player_name,
    player_to_cn,
    pos_to_cn,
    status_to_cn,
    translate_injury_detail,
)
from data_sources.nba_teams import NBA_TEAMS, get_team_info, is_valid_nba_abbr, normalize_abbr

ESPN_NBA_BASE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
ESPN_NBA_STANDINGS = "https://site.api.espn.com/apis/v2/sports/basketball/nba/standings"
BJT = timezone(timedelta(hours=8))
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}


def american_to_decimal(val: Any) -> Optional[float]:
    """美式赔率（如 -478 / +368 / EVEN）转欧洲小数赔率"""
    if val is None or val == "":
        return None
    s = str(val).strip().upper()
    if s in ("EVEN", "EV", "PK"):
        return 2.0
    try:
        num = float(s.replace("+", ""))
    except ValueError:
        return None
    if num == 0:
        return None
    if num > 0:
        dec = 1.0 + num / 100.0
    else:
        dec = 1.0 + 100.0 / abs(num)
    return round(dec, 3) if 1.01 <= dec <= 80.0 else None


def parse_line_float(val: Any) -> Optional[float]:
    """解析让分线或大小分线（如 '-10.5' / '+3.5' / 'o230.5' / 'u230.5' / 'PK'）"""
    if val is None or val == "":
        return None
    s = str(val).strip().upper()
    if s in ("PK", "EVEN", "EV"):
        return 0.0
    if s.startswith(("O", "U")):
        s = s[1:]
    try:
        return float(s)
    except ValueError:
        return None


def power_devig_2way(odds_a: float, odds_b: float) -> tuple[float, float]:
    """Power 法双项去水（NBA 无平局，精准还原冷门高赔方隐含概率）"""
    if min(odds_a, odds_b) <= 1.01:
        ia, ib = 1.0 / max(odds_a, 1.01), 1.0 / max(odds_b, 1.01)
        s = ia + ib
        return round(ia / s, 4), round(ib / s, 4)
    ra, rb = 1.0 / odds_a, 1.0 / odds_b
    ov = ra + rb
    if ov <= 1.0001:
        return round(ra / ov, 4), round(rb / ov, 4)
    try:
        k = brentq(lambda x: (ra ** x) + (rb ** x) - 1.0, 0.5, 5.0, xtol=1e-6)
        pa, pb = ra ** k, rb ** k
        s = pa + pb
        return round(pa / s, 4), round(pb / s, 4)
    except Exception:
        return round(ra / ov, 4), round(rb / ov, 4)


def _parse_nba_odds(comp: Dict[str, Any]) -> Dict[str, Any]:
    """从 ESPN NBA competition 对象提取独赢、让分、大小分的初盘与终盘"""
    odds_list = comp.get("odds") or []
    if not odds_list:
        return {}
    od = odds_list[0]
    provider = ((od.get("provider") or {}).get("name") or "ESPN").strip()

    ml = od.get("moneyline") or {}
    h_ml = american_to_decimal(((ml.get("home") or {}).get("close") or {}).get("odds"))
    a_ml = american_to_decimal(((ml.get("away") or {}).get("close") or {}).get("odds"))
    open_h_ml = american_to_decimal(((ml.get("home") or {}).get("open") or {}).get("odds"))
    open_a_ml = american_to_decimal(((ml.get("away") or {}).get("open") or {}).get("odds"))

    # 回退到 homeTeamOdds / awayTeamOdds
    if not h_ml:
        h_ml = american_to_decimal((od.get("homeTeamOdds") or {}).get("moneyLine"))
    if not a_ml:
        a_ml = american_to_decimal((od.get("awayTeamOdds") or {}).get("moneyLine"))

    # 让分盘（主队视角：负数表示主队让分，如 -10.5；正数表示主队受让，如 +3.5）
    # 严禁缺价时硬填假 1.909 伪造 EV 或复盘盈亏
    ps = od.get("pointSpread") or {}
    spread_home = parse_line_float(((ps.get("home") or {}).get("close") or {}).get("line"))
    if spread_home is None:
        spread_home = parse_line_float(od.get("spread"))
    open_spread_home = parse_line_float(((ps.get("home") or {}).get("open") or {}).get("line"))
    spread_home_odds = american_to_decimal(((ps.get("home") or {}).get("close") or {}).get("odds"))
    spread_away_odds = american_to_decimal(((ps.get("away") or {}).get("close") or {}).get("odds"))
    open_spread_home_odds = american_to_decimal(((ps.get("home") or {}).get("open") or {}).get("odds"))
    open_spread_away_odds = american_to_decimal(((ps.get("away") or {}).get("open") or {}).get("odds"))

    # 大小分盘
    tot = od.get("total") or {}
    ou_line = parse_line_float(((tot.get("over") or {}).get("close") or {}).get("line"))
    if ou_line is None:
        ou_line = parse_line_float(od.get("overUnder"))
    open_ou_line = parse_line_float(((tot.get("over") or {}).get("open") or {}).get("line"))
    over_odds = american_to_decimal(((tot.get("over") or {}).get("close") or {}).get("odds"))
    under_odds = american_to_decimal(((tot.get("under") or {}).get("close") or {}).get("odds"))
    open_over_odds = american_to_decimal(((tot.get("over") or {}).get("open") or {}).get("odds"))
    open_under_odds = american_to_decimal(((tot.get("under") or {}).get("open") or {}).get("odds"))

    return {
        "source": provider,
        "home_ml": h_ml,
        "away_ml": a_ml,
        "open_home_ml": open_h_ml,
        "open_away_ml": open_a_ml,
        "spread_home": spread_home,
        "open_spread_home": open_spread_home,
        "spread_home_odds": spread_home_odds,
        "spread_away_odds": spread_away_odds,
        "open_spread_home_odds": open_spread_home_odds,
        "open_spread_away_odds": open_spread_away_odds,
        "over_under_line": ou_line,
        "open_over_under_line": open_ou_line,
        "over_odds": over_odds,
        "under_odds": under_odds,
        "open_over_odds": open_over_odds,
        "open_under_odds": open_under_odds,
        "details": od.get("details") or "",
    }


def _parse_event_row(ev: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    eid = str(ev.get("id") or "")
    if not eid:
        return None
    comp = (ev.get("competitions") or [{}])[0]
    cs = comp.get("competitors") or []
    h = next((c for c in cs if c.get("homeAway") == "home"), None)
    a = next((c for c in cs if c.get("homeAway") == "away"), None)
    if not h or not a:
        return None

    h_raw = (h.get("team") or {}).get("abbreviation") or (h.get("team") or {}).get("displayName") or ""
    a_raw = (a.get("team") or {}).get("abbreviation") or (a.get("team") or {}).get("displayName") or ""
    h_info = get_team_info(h_raw)
    a_info = get_team_info(a_raw)
    # 严格拦截非 30 支正式 NBA 球队、TBD 待定对阵及同队占位
    if (
        not is_valid_nba_abbr(h_info["abbr"])
        or not is_valid_nba_abbr(a_info["abbr"])
        or h_info["abbr"] == a_info["abbr"]
    ):
        return None

    st_type = (comp.get("status") or {}).get("type") or {}
    st_name = str(st_type.get("name") or "")
    if st_type.get("completed") or st_name == "STATUS_FINAL":
        status = "FINISHED"
    elif st_type.get("state") == "in" or st_name in ("STATUS_IN_PROGRESS", "STATUS_HALFTIME", "STATUS_END_PERIOD"):
        status = "LIVE"
    elif st_name in ("STATUS_POSTPONED", "STATUS_CANCELED"):
        status = "POSTPONED"
    else:
        status = "SCHEDULED"

    h_score = a_score = None
    if status in ("FINISHED", "LIVE"):
        try:
            h_score = int(float(h.get("score")))
            a_score = int(float(a.get("score")))
        except (TypeError, ValueError):
            pass

    utc_raw = str(ev.get("date") or comp.get("date") or "")
    try:
        dt_utc = datetime.fromisoformat(utc_raw.replace("Z", "+00:00")).astimezone(timezone.utc)
    except Exception:
        return None
    dt_bjt = dt_utc.astimezone(BJT)

    # 区分常规赛 / NBA杯 / 季后赛标签
    notes = comp.get("notes") or []
    stage_note = str(notes[0].get("headline") or "") if notes else ""
    if "Cup" in stage_note or "Emirates" in stage_note:
        stage_tag = "NBA杯"
    elif "Playoff" in stage_note or "Finals" in stage_note:
        stage_tag = "季后赛"
    elif "Play-In" in stage_note:
        stage_tag = "附加赛"
    else:
        stage_tag = "常规赛"

    h_rec = ((h.get("records") or [{}])[0]).get("summary") or ""
    a_rec = ((a.get("records") or [{}])[0]).get("summary") or ""
    h_lines = [int(float(x.get("value", 0))) for x in (h.get("linescores") or []) if x.get("value") is not None]
    a_lines = [int(float(x.get("value", 0))) for x in (a.get("linescores") or []) if x.get("value") is not None]

    venue = ((comp.get("venue") or {}).get("fullName") or "").strip()
    odds = _parse_nba_odds(comp)

    return {
        "game_id": f"NBA_{eid}",
        "espn_event_id": eid,
        "stage_tag": stage_tag,
        "home_abbr": h_info["abbr"],
        "away_abbr": a_info["abbr"],
        "home_team_en": h_info["en"],
        "away_team_en": a_info["en"],
        "home_team_cn": h_info["cn"],
        "away_team_cn": a_info["cn"],
        "home_conf": h_info["conf"],
        "away_conf": a_info["conf"],
        "home_record": h_rec,
        "away_record": a_rec,
        "kickoff_utc": dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "kickoff_bjt": dt_bjt.strftime("%Y-%m-%d %H:%M"),
        "status": status,
        "home_score": h_score,
        "away_score": a_score,
        "linescores_json": json.dumps({"home": h_lines, "away": a_lines}, ensure_ascii=False),
        "venue": venue,
        "odds": odds,
    }


def fetch_nba_scoreboard(days_back: int = 2, days_ahead: int = 4) -> List[Dict[str, Any]]:
    """按日期拉取 NBA 近期完场与未来赛程（含初盘与即时三盘赔率）"""
    # 注意：ESPN 按美东日期划分比赛日，向前多扫 1 天防止北京时间上午跨日漏场
    today_utc = datetime.now(timezone.utc).date()
    start_d = today_utc - timedelta(days=days_back + 1)
    end_d = today_utc + timedelta(days=days_ahead)

    seen: set[str] = set()
    games: List[Dict[str, Any]] = []
    with httpx.Client(timeout=10.0, follow_redirects=True, headers=HEADERS) as cli:
        cur = start_d
        while cur <= end_d:
            ds = cur.strftime("%Y%m%d")
            try:
                r = cli.get(f"{ESPN_NBA_BASE}/scoreboard?dates={ds}")
                if r.status_code == 200:
                    for ev in r.json().get("events") or []:
                        try:
                            row = _parse_event_row(ev)
                        except Exception:
                            continue
                        if row and row["game_id"] not in seen:
                            seen.add(row["game_id"])
                            games.append(row)
            except Exception:
                pass
            cur += timedelta(days=1)

    games.sort(key=lambda x: x["kickoff_utc"])
    return games


_LEAGUE_INJURY_MEM_CACHE: Dict[str, Any] = {"fetched_at": None, "ts": 0.0, "ok": False, "by_team": {}}
_JERSEY_MEM_CACHE: Dict[str, Dict[str, str]] = {}


def _load_jersey_cache() -> Dict[str, Dict[str, str]]:
    global _JERSEY_MEM_CACHE
    if _JERSEY_MEM_CACHE:
        return _JERSEY_MEM_CACHE
    ensure_dirs()
    cp = CACHE_DIR / "nba_jerseys_cache.json"
    if cp.exists():
        try:
            age = (datetime.now(timezone.utc) - datetime.fromtimestamp(cp.stat().st_mtime, timezone.utc)).total_seconds()
            if age < 24 * 3600:
                raw = json.loads(cp.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    _JERSEY_MEM_CACHE = raw
                    return _JERSEY_MEM_CACHE
        except Exception:
            pass
    return _JERSEY_MEM_CACHE


def fetch_team_roster_jerseys(abbr: str) -> Dict[str, str]:
    """从 ESPN 球队 Roster 获取球员球衣号映射（带 24h 本地缓存），用于补全全联盟 /injuries 缺失的球衣号"""
    ab = normalize_abbr(abbr)
    if not is_valid_nba_abbr(ab):
        return {}
    cache = _load_jersey_cache()
    if ab in cache and isinstance(cache[ab], dict) and cache[ab]:
        return cache[ab]
    mapping: Dict[str, str] = {}
    try:
        with httpx.Client(timeout=10.0, follow_redirects=True, headers=HEADERS) as cli:
            r = cli.get(f"{ESPN_NBA_BASE}/teams/{ab.lower()}/roster")
            if r.status_code == 200:
                j = r.json()
                for ath in j.get("athletes") or []:
                    nm = normalize_player_name(ath.get("displayName") or ath.get("fullName") or "")
                    js = str(ath.get("jersey") or "").strip()
                    if nm and js:
                        mapping[nm] = js
    except Exception:
        pass
    if mapping:
        cache[ab] = mapping
        try:
            ensure_dirs()
            (CACHE_DIR / "nba_jerseys_cache.json").write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
    return mapping


def _parse_injury_entry(p: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    ath = p.get("athlete") or {}
    det = p.get("details") or {}
    en_name = (ath.get("displayName") or "").strip()
    if not en_name:
        return None
    jersey = str(ath.get("jersey") or "").strip()
    pos = str((ath.get("position") or {}).get("abbreviation") or "").strip()
    st_raw = str(p.get("status") or "").strip()
    inj_date_raw = str(p.get("date") or "").strip()
    days_injured = 0
    if inj_date_raw:
        try:
            idt = datetime.fromisoformat(inj_date_raw.replace("Z", "+00:00")).astimezone(timezone.utc)
            days_injured = max(0, int((datetime.now(timezone.utc) - idt).total_seconds() // 86400))
        except Exception:
            days_injured = 0
    if days_injured >= 11:
        freshness = "LONG_TERM"
    elif days_injured >= 5:
        freshness = "RECENT"
    else:
        freshness = "FRESH"
    detail_cn = translate_injury_detail(det, str(p.get("shortComment") or ""))
    return {
        "athlete_id": str(ath.get("id") or ""),
        "name": en_name,
        "name_cn": player_to_cn(en_name),
        "jersey": jersey,
        "position": pos,
        "position_cn": pos_to_cn(pos),
        "status": st_raw,
        "status_cn": status_to_cn(st_raw),
        "is_star": is_known_star(en_name),
        "injury_date": inj_date_raw[:10],
        "days_injured": days_injured,
        "freshness": freshness,
        "detail": str(det.get("detail") or p.get("shortComment") or ""),
        "detail_cn": detail_cn,
        "return_date": str(det.get("returnDate") or ""),
    }


def fetch_nba_league_injuries(max_age_sec: int = 900, force_refresh: bool = False) -> Dict[str, Any]:
    """
    一次性抓取 ESPN NBA 全联盟 30 队官方实时伤病总表（单次请求，带 15 分钟内存缓存）。
    作为单场 summary 接口的权威兜底/双源合并来源，彻底杜绝“远期场次 summary 空白导致全员健康假象”。
    """
    now_ts = datetime.now(timezone.utc).timestamp()
    if (
        not force_refresh
        and _LEAGUE_INJURY_MEM_CACHE["ok"]
        and (now_ts - float(_LEAGUE_INJURY_MEM_CACHE["ts"] or 0.0)) < max_age_sec
    ):
        return {
            "ok": True,
            "fetched_at": _LEAGUE_INJURY_MEM_CACHE["fetched_at"],
            "by_team": _LEAGUE_INJURY_MEM_CACHE["by_team"],
        }

    by_team: Dict[str, List[Dict[str, Any]]] = {}
    fetched_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        with httpx.Client(timeout=12.0, follow_redirects=True, headers=HEADERS) as cli:
            r = cli.get(f"{ESPN_NBA_BASE}/injuries")
            if r.status_code != 200:
                return {"ok": False, "fetched_at": fetched_iso, "by_team": {}, "error": f"HTTP {r.status_code}"}
            j = r.json()
        for grp in j.get("injuries") or []:
            ab = normalize_abbr(
                grp.get("abbreviation")
                or grp.get("displayName")
                or (grp.get("team") or {}).get("abbreviation")
                or (grp.get("team") or {}).get("displayName")
                or ""
            )
            if not is_valid_nba_abbr(ab):
                continue
            plist: List[Dict[str, Any]] = []
            for p in grp.get("injuries") or []:
                item = _parse_injury_entry(p)
                if item:
                    plist.append(item)
            by_team[ab] = plist
        _LEAGUE_INJURY_MEM_CACHE.update({"fetched_at": fetched_iso, "ts": now_ts, "ok": True, "by_team": by_team})
        return {"ok": True, "fetched_at": fetched_iso, "by_team": by_team}
    except Exception as e:
        return {"ok": False, "fetched_at": fetched_iso, "by_team": {}, "error": str(e)}


def fetch_nba_game_summary(
    event_id: str,
    home_abbr: str = "",
    away_abbr: str = "",
    include_league_fallback: bool = True,
) -> Dict[str, Any]:
    """
    拉取单场深度数据（双源伤病合并：单场 summary + 全联盟 /injuries 兜底）：
    - 显式返回 injury_fetch_ok / injury_source / injury_fetched_at，杜绝把抓取失败当全员健康
    - 两队赛季核心领袖（得分王 / 助攻王 / 篮板王）
    - 近 5 场战绩与完场四要素统计
    """
    fetched_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    j: Dict[str, Any] = {}
    summary_ok = False
    if event_id:
        try:
            with httpx.Client(timeout=12.0, follow_redirects=True, headers=HEADERS) as cli:
                r = cli.get(f"{ESPN_NBA_BASE}/summary?event={event_id}")
                if r.status_code == 200:
                    j = r.json()
                    summary_ok = True
        except Exception:
            summary_ok = False

    # 1. 单场官方伤病报告
    injuries_by_team: Dict[str, List[Dict[str, Any]]] = {}
    for grp in j.get("injuries") or []:
        ab = normalize_abbr((grp.get("team") or {}).get("abbreviation") or (grp.get("team") or {}).get("displayName") or "")
        if not is_valid_nba_abbr(ab):
            continue
        plist = []
        for p in grp.get("injuries") or []:
            item = _parse_injury_entry(p)
            if item:
                plist.append(item)
        injuries_by_team[ab] = plist

    # 1.5 全联盟 /injuries 双源合并兜底（优先保留单场 summary 更精细字段，再用全联盟表补全漏项）
    league_ok = False
    sources_used: List[str] = []
    if summary_ok:
        sources_used.append("ESPN单场官方报告")
    if include_league_fallback:
        lg_res = fetch_nba_league_injuries()
        league_ok = bool(lg_res.get("ok"))
        if league_ok:
            sources_used.append("ESPN全联盟伤病库")
            lg_map = lg_res.get("by_team") or {}
            target_abbrs = [ab for ab in (normalize_abbr(home_abbr), normalize_abbr(away_abbr)) if is_valid_nba_abbr(ab)]
            for ab in target_abbrs:
                cur_list = list(injuries_by_team.get(ab) or [])
                seen_keys: set[str] = set()
                for x in cur_list:
                    if x.get("athlete_id"):
                        seen_keys.add(f"id:{x['athlete_id']}")
                    nm = normalize_player_name(x.get("name") or "")
                    if nm:
                        seen_keys.add(f"nm:{nm}")
                for item in lg_map.get(ab) or []:
                    key_id = f"id:{item['athlete_id']}" if item.get("athlete_id") else ""
                    key_nm = f"nm:{normalize_player_name(item.get('name') or '')}" if item.get("name") else ""
                    if (key_id and key_id in seen_keys) or (key_nm and key_nm in seen_keys):
                        continue
                    cur_list.append(dict(item))
                    if key_id:
                        seen_keys.add(key_id)
                    if key_nm:
                        seen_keys.add(key_nm)
                # 对缺失球衣号的球员自动查球队 24h Roster 缓存补齐球衣号
                if any(not x.get("jersey") for x in cur_list):
                    jmap = fetch_team_roster_jerseys(ab)
                    if jmap:
                        for x in cur_list:
                            if not x.get("jersey"):
                                nm_k = normalize_player_name(x.get("name") or "")
                                if nm_k in jmap:
                                    x["jersey"] = jmap[nm_k]
                injuries_by_team[ab] = cur_list

    injury_fetch_ok = summary_ok or league_ok
    injury_source = " + ".join(sources_used) if sources_used else "拉取失败"

    # 2. 两队核心领袖（用于给伤停球员自动按“当家球星 vs 轮换角色”分权！）
    leaders_by_team: Dict[str, Dict[str, Any]] = {}
    for grp in j.get("leaders") or []:
        ab = normalize_abbr((grp.get("team") or {}).get("abbreviation") or (grp.get("team") or {}).get("displayName") or "")
        star_names: set[str] = set()
        top_scorer = ""
        top_ppg = 0.0
        for cat in grp.get("leaders") or []:
            cname = str(cat.get("name") or "").lower()
            for ld in (cat.get("leaders") or [])[:1]:
                aname = ((ld.get("athlete") or {}).get("displayName") or "").strip()
                if aname:
                    star_names.add(aname)
                if "point" in cname:
                    top_scorer = aname
                    try:
                        top_ppg = float(ld.get("value") or 0.0)
                    except (TypeError, ValueError):
                        pass
        if ab:
            leaders_by_team[ab] = {
                "stars": sorted(star_names),
                "top_scorer": top_scorer,
                "top_ppg": top_ppg,
            }

    # 3. 近期 5 场战绩速览
    last5_by_team: Dict[str, List[Dict[str, Any]]] = {}
    for grp in j.get("lastFiveGames") or []:
        ab = normalize_abbr((grp.get("team") or {}).get("abbreviation") or "")
        evs = []
        for e in (grp.get("events") or [])[:5]:
            evs.append(
                {
                    "result": e.get("gameResult") or "",
                    "score": e.get("score") or "",
                    "opp": ((e.get("opponent") or {}).get("abbreviation") or ""),
                    "home": e.get("atVs") == "vs",
                }
            )
        if ab:
            last5_by_team[ab] = evs

    # 4. 完场技术统计（四要素）
    box_stats: Dict[str, Dict[str, str]] = {}
    for bt in (j.get("boxscore") or {}).get("teams") or []:
        ab = normalize_abbr((bt.get("team") or {}).get("abbreviation") or "")
        if ab:
            box_stats[ab] = {s.get("name"): str(s.get("displayValue") or "") for s in (bt.get("statistics") or [])}

    # 5. ESPN BPI 胜率参考（仅展示对比，不混入咱的数理底座）
    bpi = {}
    pred_blk = j.get("predictor") or {}
    if pred_blk:
        try:
            hp = float((pred_blk.get("homeTeam") or {}).get("gameProjection") or 0)
            ap = float((pred_blk.get("awayTeam") or {}).get("gameProjection") or 0)
            if hp > 0 and ap > 0:
                bpi = {"home_pct": round(hp, 1), "away_pct": round(ap, 1)}
        except (TypeError, ValueError):
            pass

    return {
        "injuries": injuries_by_team,
        "injury_fetch_ok": injury_fetch_ok,
        "injury_source": injury_source,
        "injury_fetched_at": fetched_iso,
        "leaders": leaders_by_team,
        "last5": last5_by_team,
        "box_stats": box_stats,
        "espn_bpi": bpi,
    }


def fetch_nba_standings() -> Dict[str, Dict[str, Any]]:
    """拉取 30 支球队当前赛季官方战绩、场均得分、失分、净胜分、主客战绩、近10场、连胜连败"""
    ensure_dirs()
    cache_p = CACHE_DIR / "nba_standings_cache.json"
    if cache_p.exists():
        age = (datetime.now(timezone.utc) - datetime.fromtimestamp(cache_p.stat().st_mtime, timezone.utc)).total_seconds()
        if age < 3600:
            try:
                return json.loads(cache_p.read_text(encoding="utf-8"))
            except Exception:
                pass
    out: Dict[str, Dict[str, Any]] = {}
    try:
        with httpx.Client(timeout=10.0, follow_redirects=True, headers=HEADERS) as cli:
            r = cli.get(ESPN_NBA_STANDINGS)
            if r.status_code != 200:
                return out
            j = r.json()
        for child in j.get("children") or []:
            conf = "EAST" if "East" in str(child.get("name") or "") else "WEST"
            for ent in (child.get("standings") or {}).get("entries") or []:
                ab = normalize_abbr((ent.get("team") or {}).get("abbreviation") or (ent.get("team") or {}).get("displayName") or "")
                st = {s.get("name"): s.get("displayValue") for s in (ent.get("stats") or [])}
                def _f(k: str, d: float = 0.0) -> float:
                    try:
                        return float(st.get(k, d))
                    except (TypeError, ValueError):
                        return d
                out[ab] = {
                    "abbr": ab,
                    "conf": conf,
                    "seed": int(_f("playoffSeed", 15)),
                    "wins": int(_f("wins", 0)),
                    "losses": int(_f("losses", 0)),
                    "win_pct": round(_f("winPercent", 0.5), 3),
                    "ppg": round(_f("avgPointsFor", 113.0), 1),
                    "oppg": round(_f("avgPointsAgainst", 113.0), 1),
                    "diff": round(_f("differential", 0.0), 1),
                    "home_rec": st.get("Home") or "",
                    "road_rec": st.get("Road") or "",
                    "last10": st.get("Last Ten Games") or "",
                    "streak": st.get("streak") or "",
                }
        if out:
            cache_p.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass
    return out


def fetch_nba_season_history(days_back: int = 60, force_refresh: bool = False) -> pd.DataFrame:
    """
    0成本增量拉取本赛季近 days_back 天的全部 NBA 完场历史赛果（带本地缓存，每天仅补抓缺失的最近日期）。
    返回标准 DataFrame，列：Date, KickoffUTC, HomeAbbr, AwayAbbr, HomeScore, AwayScore, GameId
    """
    ensure_dirs()
    cache_p = CACHE_DIR / "nba_history_games.json"
    cached_by_id: Dict[str, Dict[str, Any]] = {}
    scanned_dates: set[str] = set()

    if cache_p.exists() and not force_refresh:
        try:
            raw = json.loads(cache_p.read_text(encoding="utf-8"))
            cached_by_id = raw.get("games") or {}
            scanned_dates = set(raw.get("scanned_dates") or [])
        except Exception:
            pass

    today_utc = datetime.now(timezone.utc).date()
    start_d = today_utc - timedelta(days=days_back)
    end_d = today_utc  # 包含今天刚完场的比赛

    # 始终重扫最近 3 天，早期日期如果已扫过则直接命中缓存，0 额外请求！
    dates_to_fetch: List[str] = []
    cur = start_d
    while cur <= end_d:
        ds = cur.strftime("%Y%m%d")
        if ds not in scanned_dates or (end_d - cur).days <= 2:
            dates_to_fetch.append(ds)
        cur += timedelta(days=1)

    if dates_to_fetch:
        with httpx.Client(timeout=10.0, follow_redirects=True, headers=HEADERS) as cli:
            for ds in dates_to_fetch:
                try:
                    r = cli.get(f"{ESPN_NBA_BASE}/scoreboard?dates={ds}")
                    if r.status_code != 200:
                        continue
                    j = r.json()
                    # 仅保留常规赛与 NBA 杯/季后赛（season.type >= 2，自动剔除季前赛 type=1！）
                    for ev in j.get("events") or []:
                        st_season = (ev.get("season") or {}).get("type", 2)
                        if st_season == 1:
                            continue
                        row = _parse_event_row(ev)
                        if row and row["status"] == "FINISHED" and row["home_score"] is not None and row["away_score"] is not None:
                            cached_by_id[row["game_id"]] = {
                                "GameId": row["game_id"],
                                "Date": row["kickoff_utc"][:10],
                                "KickoffUTC": row["kickoff_utc"],
                                "HomeAbbr": row["home_abbr"],
                                "AwayAbbr": row["away_abbr"],
                                "HomeScore": int(row["home_score"]),
                                "AwayScore": int(row["away_score"]),
                            }
                    if ds < (today_utc - timedelta(days=1)).strftime("%Y%m%d"):
                        scanned_dates.add(ds)
                except Exception:
                    pass
        try:
            cache_p.write_text(
                json.dumps({"scanned_dates": sorted(scanned_dates), "games": cached_by_id}, ensure_ascii=False),
                encoding="utf-8",
            )
        except Exception:
            pass

    if not cached_by_id:
        return pd.DataFrame(columns=["GameId", "Date", "KickoffUTC", "HomeAbbr", "AwayAbbr", "HomeScore", "AwayScore"])

    df = pd.DataFrame(list(cached_by_id.values()))
    df["Date"] = pd.to_datetime(df["Date"])
    # 严格按 days_back 裁剪窗口，防止长期运行的本地缓存持续混入窗口外过期赛季数据
    cutoff_dt = pd.Timestamp(today_utc - timedelta(days=days_back))
    df = df[df["Date"] >= cutoff_dt].copy()
    df = df.sort_values("KickoffUTC").reset_index(drop=True)
    return df
