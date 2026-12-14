#!/usr/bin/env python3
"""每天記錄公開 repo 的下載數和流量，寫成 CSV。

GitHub 的 Release 下載數只有「累計」，流量（瀏覽、複製、來源網站）只保留 14 天，
所以要每天抄一次才看得到趨勢。

用法：
    python3 collect_stats.py <輸出資料夾>

環境變數：
    GITHUB_REPOSITORY  例如 ka75ura/set-helper-download（Actions 會自動給）
    GITHUB_TOKEN       讀 Release 下載數（Actions 內建的就可以）
    STATS_TOKEN        讀流量用；要有這個 repo 的 Administration: Read-only 權限。
                       沒設定就只記下載數。
    STATS_DATE         選填，指定記錄日期（YYYY-MM-DD），測試用
    GITHUB_API_URL     選填，預設 https://api.github.com
"""

import csv
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

TAIPEI = timezone(timedelta(hours=8))
API = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")


def get_json(path, token):
    url = path if path.startswith("http") else f"{API}{path}"
    req = urllib.request.Request(url)
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    req.add_header("User-Agent", "set-helper-stats")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)


def list_releases(repo, token):
    releases, page = [], 1
    while True:
        batch = get_json(f"/repos/{repo}/releases?per_page=100&page={page}", token)
        releases.extend(batch)
        if len(batch) < 100:
            return releases
        page += 1


def read_csv(path):
    if not os.path.exists(path):
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_csv(path, fields, rows):
    tmp = path + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    os.replace(tmp, path)


def upsert(path, fields, key_fields, new_rows):
    """新資料蓋掉同一個 key 的舊資料（同一天重跑不會重複），其他保留。"""
    def key(r):
        return tuple(str(r[k]) for k in key_fields)

    merged = {key(r): r for r in read_csv(path)}
    for r in new_rows:
        merged[key(r)] = {k: r[k] for k in fields}
    rows = sorted(merged.values(), key=key)
    write_csv(path, fields, rows)
    return len(new_rows)


def collect_downloads(repo, token, today, out):
    rows, totals = [], {"total": 0, "setup": 0, "portable": 0, "other": 0}
    for rel in list_releases(repo, token):
        if rel.get("draft"):
            continue
        for a in rel.get("assets", []):
            name, n = a["name"], int(a["download_count"])
            if name.endswith(".blockmap") or name.endswith(".yml"):
                continue  # 自動更新用的附檔，不是人下載的
            kind = "setup" if "setup" in name.lower() else "portable" if "portable" in name.lower() else "other"
            rows.append({
                "date": today, "tag": rel["tag_name"],
                "prerelease": "yes" if rel.get("prerelease") else "no",
                "asset": name, "kind": kind, "downloads": n,
            })
            totals["total"] += n
            totals[kind] += n

    upsert(os.path.join(out, "downloads.csv"),
           ["date", "tag", "prerelease", "asset", "kind", "downloads"],
           ["date", "tag", "asset"], rows)
    upsert(os.path.join(out, "downloads_total.csv"),
           ["date", "total", "setup", "portable", "other"],
           ["date"], [dict(date=today, **totals)])
    return totals


def collect_traffic(repo, token, today, out):
    for kind in ("views", "clones"):
        data = get_json(f"/repos/{repo}/traffic/{kind}?per=day", token)
        rows = [{"date": d["timestamp"][:10], "count": d["count"], "uniques": d["uniques"]}
                for d in data.get(kind, [])]
        upsert(os.path.join(out, f"traffic_{kind}.csv"),
               ["date", "count", "uniques"], ["date"], rows)

    # 來源網站、熱門頁面是「最近 14 天」的總數，每天留一份快照
    for kind, field in (("referrers", "referrer"), ("paths", "path")):
        data = get_json(f"/repos/{repo}/traffic/popular/{kind}", token)
        rows = [{"snapshot": today, field: d[field], "count": d["count"], "uniques": d["uniques"]}
                for d in data]
        upsert(os.path.join(out, f"traffic_{kind}_14d.csv"),
               ["snapshot", field, "count", "uniques"], ["snapshot", field], rows)


def main():
    if len(sys.argv) != 2:
        sys.exit("用法：collect_stats.py <輸出資料夾>")
    out = sys.argv[1]
    os.makedirs(out, exist_ok=True)

    repo = os.environ.get("GITHUB_REPOSITORY")
    if not repo:
        sys.exit("缺少 GITHUB_REPOSITORY")
    today = os.environ.get("STATS_DATE") or datetime.now(TAIPEI).strftime("%Y-%m-%d")

    totals = collect_downloads(repo, os.environ.get("GITHUB_TOKEN"), today, out)
    print(f"{today} 下載數：總共 {totals['total']}（安裝版 {totals['setup']}、免安裝版 {totals['portable']}）")

    traffic_token = os.environ.get("STATS_TOKEN")
    if not traffic_token:
        print("沒有 STATS_TOKEN，跳過流量統計")
        return
    try:
        collect_traffic(repo, traffic_token, today, out)
        print("流量統計已更新")
    except urllib.error.HTTPError as e:
        # 流量失敗不影響下載數；讓 Action 標成失敗，才會收到通知
        print(f"流量統計失敗（HTTP {e.code}）：STATS_TOKEN 可能過期或權限不足", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
