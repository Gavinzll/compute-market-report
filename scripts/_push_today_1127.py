#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CMIS Daily 2026-11-27 单 commit 推送：Git Data API (blobs→trees→commits→refs)。
对 22 个变更文件逐个 POST blob，基于远端 main HEAD 树构建新树，单 commit 推送。
与昨日 push_today.py 同法。token 从环境变量 GH_TOKEN 读取，README.md 显式跳过。"""
import base64
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = "Gavinzll/compute-market-report"
TOKEN = os.environ.get("GH_TOKEN", "")
BRANCH = "main"
ROOT = Path(__file__).resolve().parents[1]
BASE = "https://api.github.com"
SKIP = {"README.md", "scripts/_env_setup.sh", "scripts/_push_today_1127.py"}


def api(method, url, data=None, timeout=120):
    headers = {
        "Authorization": f"token {TOKEN}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "cmis-bot",
    }
    body = None
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")[:400]
    except Exception as e:
        return 0, str(e)[:400]


def api_retry(method, url, data=None, timeout=120, retries=2):
    for i in range(retries + 1):
        st, body = api(method, url, data, timeout)
        if st not in (0, 502, 503, 504):
            return st, body
        time.sleep(3 * (i + 1))
    return st, body


def get_remote_head():
    st, body = api_retry("GET", f"{BASE}/repos/{REPO}/git/refs/heads/{BRANCH}")
    if st != 200:
        print(f"[fatal] get ref -> {st} {body}", file=sys.stderr)
        sys.exit(1)
    return body["object"]["sha"]


def get_tree_paths(commit_sha):
    st, body = api_retry("GET", f"{BASE}/repos/{REPO}/git/commits/{commit_sha}")
    tree_sha = body["tree"]["sha"]
    st, body = api_retry("GET", f"{BASE}/repos/{REPO}/git/trees/{tree_sha}?recursive=1", timeout=180)
    if body.get("truncated"):
        print("[warn] remote tree truncated", file=sys.stderr)
    return {e["path"]: e["sha"] for e in body["tree"] if e["type"] == "blob"}, tree_sha


def local_blob_sha(path):
    return subprocess.check_output(
        ["git", "hash-object", str(path)], cwd=ROOT, text=True
    ).strip()


def main():
    if not TOKEN:
        print("GH_TOKEN not set", file=sys.stderr)
        sys.exit(2)
    head = get_remote_head()
    print(f"[push] remote HEAD = {head[:8]}")
    remote_paths, tree_sha = get_tree_paths(head)
    print(f"[push] remote tree {tree_sha[:8]} files={len(remote_paths)}")

    files = subprocess.check_output(
        ["git", "diff", "--name-only", "HEAD~1", "HEAD"], cwd=ROOT, text=True
    ).split()
    files = [f for f in files if f not in SKIP]
    print(f"[push] changed files: {len(files)}")

    new_entries = []
    skipped = 0
    for f in files:
        p = ROOT / f
        if not p.exists():
            continue
        lsha = local_blob_sha(f)
        if remote_paths.get(f) == lsha:
            skipped += 1
            continue
        content = base64.b64encode(p.read_bytes()).decode("ascii")
        st, body = api_retry(
            "POST", f"{BASE}/repos/{REPO}/git/blobs",
            {"content": content, "encoding": "base64"}, timeout=300,
        )
        if st != 201:
            print(f"[fail {st}] blob {f} -> {body}", file=sys.stderr)
            sys.exit(1)
        new_entries.append({
            "path": f, "mode": "100644", "type": "blob", "sha": body["sha"],
        })
        print(f"[blob ok] {f} ({p.stat().st_size//1024}KB)")

    print(f"[push] {len(new_entries)} new blobs, {skipped} unchanged (skipped)")
    if not new_entries:
        print("[push] nothing to push")
        return

    st, body = api_retry(
        "POST", f"{BASE}/repos/{REPO}/git/trees",
        {"base_tree": tree_sha, "tree": new_entries}, timeout=180,
    )
    if st != 201:
        print(f"[fail {st}] tree -> {body}", file=sys.stderr)
        sys.exit(1)
    new_tree = body["sha"]

    st, body = api_retry(
        "POST", f"{BASE}/repos/{REPO}/git/commits",
        {"message": "CMIS Daily 2026-11-27",
         "tree": new_tree, "parents": [head]}, timeout=120,
    )
    if st != 201:
        print(f"[fail {st}] commit -> {body}", file=sys.stderr)
        sys.exit(1)
    new_commit = body["sha"]
    print(f"[push] new commit {new_commit[:8]}")

    st, body = api_retry(
        "PATCH", f"{BASE}/repos/{REPO}/git/refs/heads/{BRANCH}",
        {"sha": new_commit}, timeout=120,
    )
    if st != 200:
        print(f"[fail {st}] ref update -> {body}", file=sys.stderr)
        sys.exit(1)
    print(f"[push] main -> {new_commit[:8]} DONE")


if __name__ == "__main__":
    main()
