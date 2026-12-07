"""
NBA 双线受控 GPT 只读情报风控官（v1.0）
核心红线：
1. 只读风控，绝不越权乱猜比分、绝不擅自覆盖数理底盘概率；
2. 双线自动切换：
   - ☁️ 云端线（GitHub Actions）：使用官方免费 GitHub Models (openai/gpt-4o-mini)，0成本不碰个人主号；
   - 💻 本机线（Windows 本地）：自动调用本机已登录 GPT 会员的官方 OpenAI `codex.cmd exec -s read-only`（或标准 OPENAI_API_KEY）；
3. 批量单次打包研判 + 6 小时持久化缓存（data/gpt_intel_cache.json）+ 异常静默降级，永不阻塞主流程。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

from config import CACHE_DIR, DATA_DIR, ensure_dirs

GPT_CACHE_PATH = DATA_DIR / "gpt_intel_cache.json"
CACHE_TTL_HOURS = 6.0


def load_gpt_intel_cache() -> Dict[str, Dict[str, Any]]:
    ensure_dirs()
    if not GPT_CACHE_PATH.exists():
        return {}
    try:
        d = json.loads(GPT_CACHE_PATH.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def save_gpt_intel_cache(cache: Dict[str, Dict[str, Any]]) -> None:
    ensure_dirs()
    # 仅保留最近 120 场缓存，防止文件无限变大
    items = sorted(cache.items(), key=lambda kv: str((kv[1] or {}).get("updated_at") or ""), reverse=True)[:120]
    GPT_CACHE_PATH.write_text(json.dumps(dict(items), ensure_ascii=False, indent=2), encoding="utf-8")


def _is_fresh(entry: Optional[Dict[str, Any]]) -> bool:
    if not entry or not entry.get("updated_at"):
        return False
    try:
        dt = datetime.fromisoformat(str(entry["updated_at"]).replace("Z", "+00:00"))
        return (datetime.now(timezone.utc) - dt).total_seconds() < CACHE_TTL_HOURS * 3600
    except Exception:
        return False


def _extract_json_obj(raw: str) -> Optional[Dict[str, Any]]:
    if not raw:
        return None
    s = raw.strip()
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", s)
    if m:
        s = m.group(1).strip()
    start = s.find("{")
    end = s.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        obj = json.loads(s[start : end + 1])
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _call_openai_compat(prompt: str, base_url: str, api_key: str, model: str) -> tuple[Optional[str], str]:
    try:
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
        if "models.github.ai" in base_url:
            headers["Accept"] = "application/vnd.github+json"
            headers["X-GitHub-Api-Version"] = "2022-11-28"
        with httpx.Client(timeout=45.0, follow_redirects=True) as cli:
            r = cli.post(
                base_url,
                headers=headers,
                json={
                    "model": model,
                    "messages": [
                        {"role": "system", "content": "你是冷静克制的 NBA 量化风控官，只输出严格合法 JSON，绝不输出任何多余解释文字。"},
                        {"role": "user", "content": prompt},
                    ],
                    "temperature": 0.2,
                    "max_tokens": 1600,
                },
            )
            if r.status_code != 200:
                return None, f"HTTP {r.status_code}: {r.text[:160]}"
            if "json" not in (r.headers.get("content-type") or "").lower():
                return None, f"非JSON响应: {r.headers.get('content-type')}"
            data = r.json()
            txt = (((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
            return (txt, "ok") if txt else (None, "空content响应")
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"


def _find_codex_bin() -> Optional[str]:
    for cand in ("codex.cmd", "codex.exe", "codex"):
        found = shutil.which(cand)
        if found and not found.lower().endswith(".ps1"):
            return found
    npm_cmd = Path(os.environ.get("APPDATA", "")) / "npm" / "codex.cmd"
    if npm_cmd.exists():
        return str(npm_cmd)
    # 兼容 Windows Microsoft Store 安装的官方 OpenAI Codex 桌面端内置二进制
    win_apps = Path(r"C:\Program Files\WindowsApps")
    if win_apps.exists():
        try:
            cands = sorted(win_apps.glob("OpenAI.Codex_*/app/resources/codex.exe"), reverse=True)
            if cands:
                return str(cands[0])
        except Exception:
            pass
    return None


def _call_local_codex(prompt: str) -> tuple[Optional[str], str]:
    codex_bin = _find_codex_bin()
    if not codex_bin:
        return None, "未找到本机Codex"
    ensure_dirs()
    fd, tmp_path = tempfile.mkstemp(prefix="codex_nba_", suffix=".txt", dir=str(CACHE_DIR))
    os.close(fd)
    try:
        full_prompt = (
            "不要调用任何工具、不要读取文件、不要执行命令。直接根据下面提供的赛事事实，"
            "仅输出一段合法 JSON 对象（不要 markdown 说明）：\n\n" + prompt
        )
        proc = subprocess.run(
            [codex_bin, "exec", "-s", "read-only", "--skip-git-repo-check", "-o", tmp_path, "-"],
            input=full_prompt,
            text=True,
            encoding="utf-8",
            capture_output=True,
            timeout=95,
        )
        if Path(tmp_path).exists():
            txt = Path(tmp_path).read_text(encoding="utf-8", errors="ignore").strip()
            if txt:
                return txt, "ok"
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip(), "ok"
        return None, f"codex退出码{proc.returncode}: {(proc.stderr or '')[:120]}"
    except Exception as e:
        return None, f"codex异常({type(e).__name__}): {e}"
    finally:
        try:
            Path(tmp_path).unlink(missing_ok=True)
        except Exception:
            pass


def _invoke_gpt(prompt: str) -> tuple[Optional[str], str, str]:
    """双线智能路由：标准 API → 云端 GitHub Models 免费 GPT → 本机官方 Codex (GPT 会员)"""
    errs: List[str] = []
    oa_key = (os.environ.get("OPENAI_API_KEY") or "").strip()
    if oa_key:
        base = (os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1/chat/completions").strip()
        model = (os.environ.get("OPENAI_MODEL") or "gpt-4o-mini").strip()
        res, err = _call_openai_compat(prompt, base, oa_key, model)
        if res:
            return res, f"OpenAI API ({model})", "ok"
        errs.append(f"OpenAI_API({err})")

    if os.environ.get("GITHUB_ACTIONS") == "true" and os.environ.get("GITHUB_TOKEN"):
        res, err = _call_openai_compat(
            prompt,
            "https://models.github.ai/inference/chat/completions",
            os.environ["GITHUB_TOKEN"].strip(),
            "openai/gpt-4o-mini",
        )
        if res:
            return res, "GitHub Models (GPT-4o-mini 免费云端)", "ok"
        errs.append(f"GitHubModels({err})")

    res, err = _call_local_codex(prompt)
    if res:
        return res, "OpenAI Codex (本机 GPT 会员)", "ok"
    errs.append(f"LocalCodex({err})")

    return None, "", " | ".join(errs)


def refresh_nba_gpt_intel(games_out: List[Dict[str, Any]], max_games: int = 8, force: bool = False) -> Dict[str, Any]:
    """
    分小批（每批最多 4 场防 max_tokens 截断）对未来 42 小时内有预测的 NBA 焦点赛程生成只读风控点评并缓存。
    打印明确诊断日志（绝不静默吞错），返回完整缓存字典 {game_id: intel_obj}。
    """
    cache = load_gpt_intel_cache()
    now_utc = datetime.now(timezone.utc)
    need: List[Dict[str, Any]] = []

    for g in games_out:
        if g.get("status") != "SCHEDULED" or not g.get("prediction"):
            continue
        try:
            kdt = datetime.fromisoformat(str(g["kickoff_utc"]).replace("Z", "+00:00"))
            hrs = (kdt - now_utc).total_seconds() / 3600.0
            if not (0.0 <= hrs <= 42.0):
                continue
        except Exception:
            continue
        gid = g["game_id"]
        if (not force) and _is_fresh(cache.get(gid)):
            continue
        need.append(g)

    if not need:
        return cache

    target_list = need[:max_games]
    chunk_size = 4
    total_saved = 0
    for start in range(0, len(target_list), chunk_size):
        batch = target_list[start : start + chunk_size]
        briefs = []
        for g in batch:
            p = g["prediction"]
            c = p.get("confidence") or {}
            inj = p.get("injuries") or {}
            fat = p.get("fatigue") or {}
            briefs.append(
                {
                    "game_id": g["game_id"],
                    "matchup": f"{g['away_team_cn']}(客 {g.get('away_record','')}) @ {g['home_team_cn']}(主 {g.get('home_record','')})",
                    "kickoff_bjt": g["kickoff_bjt"],
                    "model_proj": f"预计 {g['away_team_cn']} {p['final_away_pts']}:{p['final_home_pts']} {g['home_team_cn']}（主净胜{p['final_margin']:+.1f} / 总分{p['final_total']:.1f}）",
                    "ml_pick": f"{g['home_team_cn']}胜" if p["recommended_ml"] == "H" else f"{g['away_team_cn']}胜",
                    "confidence": f"{c.get('score',0)}分 {p.get('traffic_light')}",
                    "spread": (
                        f"{'主让'+str(abs(p['spread_line']))+'分' if p['spread_line']<0 else ('主受让'+str(p['spread_line'])+'分' if p['spread_line']>0 else '平手盘')}"
                        f"({p['spread_line']:+.1f}) / 推{'主队过盘' if p.get('spread_pick')=='HOME_COVER' else '客队过盘'} (优势{p.get('spread_edge')}分)"
                    ) if p.get("spread_line") is not None else "暂无让分盘",
                    "total": f"总分线{p.get('total_line')} / 推{p.get('total_pick')} (优势{p.get('total_edge')})",
                    "fatigue": fat.get("summary", ""),
                    "injuries": inj.get("summary", ""),
                    "odds_trend": p.get("odds_trend_note", ""),
                    "traffic_note": p.get("traffic_note", ""),
                }
            )

        prompt = (
            "请你以【冷静挑刺的 NBA 资深风控合伙人】身份，审阅以下即将开打的 NBA 量化预测摘要。"
            "你只做【只读风控与情报核查】，不要瞎改胜率或瞎猜精确比分。\n"
            "严格输出一个 JSON 对象，Key 必须是每场的 game_id，Value 格式固定为：\n"
            '{"headline":"不超过24字的一针见血风控定性","risk_level":"LOW或MEDIUM或HIGH",'
            '"watch_points":["看点1(结合伤病/背靠背/让分)","看点2"],"cold_water":"一句话泼冷水：指出最可能翻车的隐患"}\n\n'
            "待审场次：\n" + json.dumps(briefs, ensure_ascii=False)
        )

        raw, provider, diag = _invoke_gpt(prompt)
        parsed = _extract_json_obj(raw or "")
        if not parsed:
            print(f"[GPT风控诊断] 批次({len(batch)}场)未产出合法JSON | 原因={diag} | 原始前120字={(raw or '')[:120]}")
            continue
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        batch_saved = 0
        for g in batch:
            gid = g["game_id"]
            item = parsed.get(gid)
            if isinstance(item, dict) and item.get("headline"):
                rl = str(item.get("risk_level") or "MEDIUM").upper()
                if rl not in ("LOW", "MEDIUM", "HIGH"):
                    rl = "MEDIUM"
                cache[gid] = {
                    "headline": str(item.get("headline"))[:60],
                    "risk_level": rl,
                    "watch_points": [str(x)[:90] for x in (item.get("watch_points") or [])[:3]],
                    "cold_water": str(item.get("cold_water") or "")[:120],
                    "provider": provider,
                    "updated_at": ts,
                }
                batch_saved += 1
        total_saved += batch_saved
        print(f"[GPT风控诊断] 批次成功入库 {batch_saved}/{len(batch)} 场 | 通道={provider}")
    if total_saved > 0:
        save_gpt_intel_cache(cache)
    return cache
