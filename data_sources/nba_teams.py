"""
NBA 30 支球队权威中英文对照、东西部归属、主场城市坐标与高原海拔表
"""
from __future__ import annotations

import math
from typing import Any, Dict, Optional

# Key 为 ESPN 官方标准缩写
NBA_TEAMS: Dict[str, Dict[str, Any]] = {
    # 东部联盟 (EAST)
    "ATL": {"en": "Atlanta Hawks", "cn": "老鹰", "conf": "EAST", "div": "东南", "lat": 33.757, "lon": -84.396, "alt_m": 320},
    "BOS": {"en": "Boston Celtics", "cn": "凯尔特人", "conf": "EAST", "div": "大西洋", "lat": 42.366, "lon": -71.062, "alt_m": 14},
    "BKN": {"en": "Brooklyn Nets", "cn": "篮网", "conf": "EAST", "div": "大西洋", "lat": 40.683, "lon": -73.975, "alt_m": 18},
    "CHA": {"en": "Charlotte Hornets", "cn": "黄蜂", "conf": "EAST", "div": "东南", "lat": 35.225, "lon": -80.839, "alt_m": 230},
    "CHI": {"en": "Chicago Bulls", "cn": "公牛", "conf": "EAST", "div": "中部", "lat": 41.881, "lon": -87.674, "alt_m": 181},
    "CLE": {"en": "Cleveland Cavaliers", "cn": "骑士", "conf": "EAST", "div": "中部", "lat": 41.497, "lon": -81.688, "alt_m": 199},
    "DET": {"en": "Detroit Pistons", "cn": "活塞", "conf": "EAST", "div": "中部", "lat": 42.341, "lon": -83.055, "alt_m": 183},
    "IND": {"en": "Indiana Pacers", "cn": "步行者", "conf": "EAST", "div": "中部", "lat": 39.764, "lon": -86.156, "alt_m": 218},
    "MIA": {"en": "Miami Heat", "cn": "热火", "conf": "EAST", "div": "东南", "lat": 25.781, "lon": -80.187, "alt_m": 2},
    "MIL": {"en": "Milwaukee Bucks", "cn": "雄鹿", "conf": "EAST", "div": "中部", "lat": 43.045, "lon": -87.917, "alt_m": 188},
    "NY":  {"en": "New York Knicks", "cn": "尼克斯", "conf": "EAST", "div": "大西洋", "lat": 40.751, "lon": -73.993, "alt_m": 10},
    "ORL": {"en": "Orlando Magic", "cn": "魔术", "conf": "EAST", "div": "东南", "lat": 28.539, "lon": -81.384, "alt_m": 25},
    "PHI": {"en": "Philadelphia 76ers", "cn": "76人", "conf": "EAST", "div": "大西洋", "lat": 39.901, "lon": -75.172, "alt_m": 12},
    "TOR": {"en": "Toronto Raptors", "cn": "猛龙", "conf": "EAST", "div": "大西洋", "lat": 43.643, "lon": -79.379, "alt_m": 76},
    "WSH": {"en": "Washington Wizards", "cn": "奇才", "conf": "EAST", "div": "东南", "lat": 38.898, "lon": -77.021, "alt_m": 12},
    # 西部联盟 (WEST)
    "DAL": {"en": "Dallas Mavericks", "cn": "独行侠", "conf": "WEST", "div": "西南", "lat": 32.790, "lon": -96.810, "alt_m": 131},
    "DEN": {"en": "Denver Nuggets", "cn": "掘金", "conf": "WEST", "div": "西北", "lat": 39.749, "lon": -105.008, "alt_m": 1609},
    "GS":  {"en": "Golden State Warriors", "cn": "勇士", "conf": "WEST", "div": "太平洋", "lat": 37.768, "lon": -122.388, "alt_m": 16},
    "HOU": {"en": "Houston Rockets", "cn": "火箭", "conf": "WEST", "div": "西南", "lat": 29.751, "lon": -95.362, "alt_m": 15},
    "LAC": {"en": "LA Clippers", "cn": "快船", "conf": "WEST", "div": "太平洋", "lat": 33.944, "lon": -118.342, "alt_m": 40},
    "LAL": {"en": "Los Angeles Lakers", "cn": "湖人", "conf": "WEST", "div": "太平洋", "lat": 34.043, "lon": -118.267, "alt_m": 89},
    "MEM": {"en": "Memphis Grizzlies", "cn": "灰熊", "conf": "WEST", "div": "西南", "lat": 35.138, "lon": -90.051, "alt_m": 103},
    "MIN": {"en": "Minnesota Timberwolves", "cn": "森林狼", "conf": "WEST", "div": "西北", "lat": 44.980, "lon": -93.276, "alt_m": 253},
    "NO":  {"en": "New Orleans Pelicans", "cn": "鹈鹕", "conf": "WEST", "div": "西南", "lat": 29.949, "lon": -90.082, "alt_m": 2},
    "OKC": {"en": "Oklahoma City Thunder", "cn": "雷霆", "conf": "WEST", "div": "西北", "lat": 35.463, "lon": -97.515, "alt_m": 366},
    "PHX": {"en": "Phoenix Suns", "cn": "太阳", "conf": "WEST", "div": "太平洋", "lat": 33.446, "lon": -112.071, "alt_m": 331},
    "POR": {"en": "Portland Trail Blazers", "cn": "开拓者", "conf": "WEST", "div": "西北", "lat": 45.532, "lon": -122.667, "alt_m": 15},
    "SA":  {"en": "San Antonio Spurs", "cn": "马刺", "conf": "WEST", "div": "西南", "lat": 29.427, "lon": -98.437, "alt_m": 198},
    "SAC": {"en": "Sacramento Kings", "cn": "国王", "conf": "WEST", "div": "太平洋", "lat": 38.580, "lon": -121.500, "alt_m": 9},
    "UTAH":{"en": "Utah Jazz", "cn": "爵士", "conf": "WEST", "div": "西北", "lat": 40.768, "lon": -111.901, "alt_m": 1288},
}

# 常见别名归一化映射到 ESPN 缩写
ABBR_ALIAS: Dict[str, str] = {
    "GSW": "GS", "NOP": "NO", "NYK": "NY", "SAS": "SA", "UTA": "UTAH", "WAS": "WSH",
    "PHO": "PHX", "BRK": "BKN", "CHO": "CHA",
}
NAME_TO_ABBR: Dict[str, str] = {}
for _abbr, _info in NBA_TEAMS.items():
    NAME_TO_ABBR[_abbr.lower()] = _abbr
    NAME_TO_ABBR[_info["en"].lower()] = _abbr
    NAME_TO_ABBR[_info["cn"]] = _abbr
    # 简短队名（如 Lakers / Heat / Trail Blazers）
    parts = _info["en"].split()
    if len(parts) >= 2:
        NAME_TO_ABBR[parts[-1].lower()] = _abbr
NAME_TO_ABBR["los angeles clippers"] = "LAC"
NAME_TO_ABBR["trail blazers"] = "POR"
NAME_TO_ABBR["76ers"] = "PHI"


def normalize_abbr(raw: str) -> str:
    if not raw:
        return ""
    s = str(raw).strip()
    if not s:
        return ""
    up = s.upper()
    if up in ("TBD", "UNK", "N/A", "NONE", "NULL"):
        return ""
    if up in NBA_TEAMS:
        return up
    if up in ABBR_ALIAS:
        return ABBR_ALIAS[up]
    low = s.lower()
    if low in NAME_TO_ABBR:
        return NAME_TO_ABBR[low]
    if len(low) >= 3:
        for k, v in NAME_TO_ABBR.items():
            if len(k) >= 3 and (k in low or low in k):
                return v
    return ""


def is_valid_nba_abbr(abbr: str) -> bool:
    return bool(abbr and abbr in NBA_TEAMS)


def get_team_info(raw: str) -> Dict[str, Any]:
    ab = normalize_abbr(raw)
    if ab in NBA_TEAMS:
        return {"abbr": ab, **NBA_TEAMS[ab]}
    return {"abbr": "UNK", "en": raw, "cn": raw, "conf": "WEST", "div": "", "lat": 39.0, "lon": -95.0, "alt_m": 100}


def to_cn_team(raw: str) -> str:
    return get_team_info(raw)["cn"]


def flight_distance_km(abbr_a: str, abbr_b: str) -> float:
    """估算两支球队主场球馆间的直线飞行距离（公里），用于识别跨洲魔鬼客场旅途疲劳"""
    ta = NBA_TEAMS.get(normalize_abbr(abbr_a))
    tb = NBA_TEAMS.get(normalize_abbr(abbr_b))
    if not ta or not tb or abbr_a == abbr_b:
        return 0.0
    lat1, lon1 = math.radians(ta["lat"]), math.radians(ta["lon"])
    lat2, lon2 = math.radians(tb["lat"]), math.radians(tb["lon"])
    dlat, dlon = lat2 - lat1, lon2 - lon1
    a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return round(6371.0 * 2.0 * math.asin(min(1.0, math.sqrt(a))), 1)


def is_high_altitude_home(home_abbr: str) -> Optional[str]:
    """判断是否为高原魔鬼主场（丹佛 1609m / 盐湖城 1288m）"""
    ab = normalize_abbr(home_abbr)
    if ab == "DEN":
        return "丹佛高原主场(海拔1609米)"
    if ab == "UTAH":
        return "盐湖城高原主场(海拔1288米)"
    return None
