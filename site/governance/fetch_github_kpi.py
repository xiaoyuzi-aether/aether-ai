# -*- coding: utf-8 -*-
import json, urllib.request, urllib.error, re, datetime

REPO = "xiaoyuzi-aether/aether-ai"
HEADERS = {"User-Agent": "aether-governance-console", "Accept": "application/vnd.github+json"}

def get(url):
    req = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            return r.status, r.read().decode("utf-8"), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", errors="replace"), dict(e.headers)

out = {}
# 1) 仓库元数据
st, body, hdrs = get("https://api.github.com/repos/" + REPO)
if st == 200:
    d = json.loads(body)
    out["repo"] = {
        "full_name": d.get("full_name"),
        "description": d.get("description"),
        "stars": d.get("stargazers_count"),
        "forks": d.get("forks_count"),
        "open_issues": d.get("open_issues_count"),
        "subscribers": d.get("subscribers_count"),
        "watchers": d.get("watchers_count"),
        "default_branch": d.get("default_branch"),
        "language": d.get("language"),
        "size_kb": d.get("size"),
        "created_at": d.get("created_at"),
        "pushed_at": d.get("pushed_at"),
        "license": (d.get("license") or {}).get("spdx_id"),
        "archived": d.get("archived"),
        "html_url": d.get("html_url"),
        "topics": d.get("topics"),
    }
else:
    out["repo"] = {"error": body[:200]}

# 2) commits 总数（per_page=1，找 rel="last" 页码）
st, body, hdrs = get("https://api.github.com/repos/" + REPO + "/commits?per_page=1")
if st == 200:
    link = hdrs.get("Link", "")
    m = re.search(r'[?&]page=(\d+)>; rel="last"', link)
    out["commits"] = int(m.group(1)) if m else 1
    out["latest_commit"] = {
        "sha": (json.loads(body)[0].get("sha") or "")[:7],
        "date": json.loads(body)[0]["commit"]["committer"]["date"],
        "message": json.loads(body)[0]["commit"]["message"].split("\n")[0],
    }
else:
    out["commits"] = None

# 3) 语言分布
st, body, hdrs = get("https://api.github.com/repos/" + REPO + "/languages")
if st == 200:
    out["languages"] = json.loads(body)
else:
    out["languages"] = {}

# 4) 最新 release
st, body, hdrs = get("https://api.github.com/repos/" + REPO + "/releases/latest")
if st == 200:
    d = json.loads(body)
    out["release"] = {"tag": d.get("tag_name"), "name": d.get("name"),
                      "published": d.get("published_at")}
else:
    out["release"] = None

# 5) 最近 workflow run 状态
st, body, hdrs = get("https://api.github.com/repos/" + REPO + "/actions/runs?per_page=8")
if st == 200:
    runs = json.loads(body).get("workflow_runs", [])
    out["workflow"] = [
        {"name": r.get("name"), "status": r.get("status"), "conclusion": r.get("conclusion"),
         "created": r.get("created_at")}
        for r in runs
    ]
else:
    out["workflow"] = None

out["fetched_at"] = datetime.datetime.now().astimezone().isoformat()
with open("github-kpi.json", "w", encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False, indent=2)
print(json.dumps(out, ensure_ascii=False, indent=2)[:3000])
