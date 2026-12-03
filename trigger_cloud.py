"""
NBA 云端 GitHub Actions 0成本精准唤醒脚本（供 Windows 计划任务 S3 睡眠唤醒调用）
内置：
1. 原子文件锁 data/trigger_cloud.lock（彻底杜绝并发撞车）
2. 睡眠唤醒后网卡重连 5 次阶梯退避等待（4 / 8 / 12 / 15s）
3. 自动从 Windows Git 凭据管理器读取本机已登录的 GitHub Token（本地零明文硬编码）
"""
from __future__ import annotations

import argparse
import os
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
LOCK_FILE = DATA_DIR / "trigger_cloud.lock"
LOG_FILE = DATA_DIR / "cloud_trigger.log"
BJT = timezone(timedelta(hours=8))

REPO = "Felix82430/nba-predictor"
WORKFLOW_FILE = "nba_auto_push.yml"


def _log(msg: str) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(BJT).strftime("%Y-%m-%d %H:%M:%S")
    with LOG_FILE.open("a", encoding="utf-8") as f:
        f.write(f"[{ts}] {msg}\n")


def _get_github_token() -> str:
    env_tok = os.environ.get("GITHUB_TOKEN", "").strip()
    if env_tok:
        return env_tok
    try:
        p = subprocess.run(
            ["git", "credential", "fill"],
            input="protocol=https\nhost=github.com\n\n",
            text=True,
            capture_output=True,
            timeout=10,
        )
        for ln in p.stdout.splitlines():
            if ln.startswith("password="):
                return ln.split("=", 1)[1].strip()
    except Exception:
        pass
    return ""


def _acquire_lock() -> bool:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if LOCK_FILE.exists():
        age = time.time() - LOCK_FILE.stat().st_mtime
        if age < 120:
            return False
        try:
            LOCK_FILE.unlink()
        except Exception:
            pass
    try:
        fd = os.open(str(LOCK_FILE), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        return True
    except FileExistsError:
        return False


def _release_lock() -> None:
    try:
        if LOCK_FILE.exists():
            LOCK_FILE.unlink()
    except Exception:
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description="唤醒 GitHub Actions 执行 NBA 云端任务")
    parser.add_argument("--task", default="auto", choices=["auto", "daily_morning", "daily_evening", "prematch_1h", "daily_review"])
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    if not _acquire_lock():
        _log(f"SKIP(lock): 已有唤醒进程在运行 task={args.task}")
        return

    try:
        tok = _get_github_token()
        if not tok:
            _log("ERR: 未获取到本机 GitHub Token，请确认已完成 git 登录")
            return

        url = f"https://api.github.com/repos/{REPO}/actions/workflows/{WORKFLOW_FILE}/dispatches"
        headers = {
            "Authorization": f"Bearer {tok}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "nba-predictor-trigger",
        }
        payload = {"ref": "main", "inputs": {"task": args.task, "force": "true" if args.force else "false"}}

        waits = [0, 4, 8, 12, 15]
        for attempt, w in enumerate(waits, 1):
            if w > 0:
                time.sleep(w)
            try:
                with httpx.Client(timeout=15.0) as cli:
                    r = cli.post(url, headers=headers, json=payload)
                if r.status_code in (200, 201, 204):
                    _log(f"OK(cloud): 第{attempt}次成功唤醒 NBA 云端 task={args.task} force={args.force}")
                    return
                _log(f"WARN(http {r.status_code}): 第{attempt}次返回 {r.text[:120]}")
            except Exception as e:
                _log(f"RETRY({attempt}/5): 网络未就绪({type(e).__name__})，等待重试")
        _log(f"FAIL: 连续 5 次唤醒失败 task={args.task}")
    finally:
        _release_lock()


if __name__ == "__main__":
    main()
