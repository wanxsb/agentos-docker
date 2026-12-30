"""一次性补历史会话标题：读取每个会话的 runs，用模型生成简短中文标题，写回 session_data.session_name。

用法：
    set -a; source .env; set +a
    .venv/bin/python scripts/backfill_session_titles.py [--limit N] [--dry-run]

只处理“没有名称”或“名称是首条输入原文/模板 prompt/空名”的会话；人工改过的名字不动。
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.session_title import clean_generated_title, extract_title_material, generate_session_title
from app.settings import default_model

BASE = "http://127.0.0.1:8000"


def fetch_json(path: str):
    with urllib.request.urlopen(f"{BASE}{path}", timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def post_json(path: str, body: dict, method: str = "POST"):
    req = urllib.request.Request(
        f"{BASE}{path}",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method=method,
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def should_rename(name: str | None, material: str, raw_input: str | None = None) -> bool:
    """名称是否可被自动标题替换：空名，或仍等于首条输入原文（含被截断的情况）。"""
    n = (name or "").strip()
    if not n:
        return True
    ns = " ".join(n.split())
    if not ns:
        return True
    candidates = []
    if raw_input:
        candidates.append(" ".join(str(raw_input).split()))
    first_input = material.replace("用户输入：", "", 1).split("\n助手回复：", 1)[0]
    candidates.append(" ".join(first_input.split()))
    for c in candidates:
        if not c:
            continue
        # 名称与输入任一方是另一方的前缀（截断）都算自动名
        if ns == c or (len(ns) >= 8 and c.startswith(ns)) or (len(c) >= 8 and ns.startswith(c)):
            return True
    return False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--all", action="store_true", help="扫描全部会话")
    parser.add_argument("--overwrite", action="store_true", help="覆盖已有标题（重新生成）")
    args = parser.parse_args()

    model = default_model()
    changed = 0
    scanned = 0
    page = 1
    limit = 100
    while True:
        data = fetch_json(f"/sessions?limit={limit}&page={page}&sort_by=updated_at&sort_order=desc")
        rows = data.get("data", [])
        if not rows:
            break
        for row in rows:
            if scanned >= args.limit:
                break
            sid = row.get("session_id")
            stype = row.get("session_type") or ("team" if row.get("team_id") else "workflow" if row.get("workflow_id") else "agent")
            detail = fetch_json(f"/sessions/{sid}?type={stype}")
            name = detail.get("session_name") or ""
            runs = fetch_json(f"/sessions/{sid}/runs?type={stype}")
            if not isinstance(runs, list) or not runs:
                continue
            first = runs[0]
            material = extract_title_material(first.get("run_input"), first.get("content"))
            if not material:
                continue
            if not args.overwrite and not should_rename(name, material, first.get("run_input")):
                continue
            scanned += 1
            title = generate_session_title(model, material)
            if not title:
                continue
            if args.dry_run:
                print(f"[dry] {sid[:12]} {name[:30]!r} -> {title!r}")
            else:
                post_json(f"/sessions/{sid}/rename?type={stype}", {"session_name": title})
                print(f"{sid[:12]} {name[:30]!r} -> {title!r}")
            changed += 1
        if len(rows) < limit:
            break
        page += 1

    print(f"done: scanned={scanned} changed={changed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
