#!/usr/bin/env python3
"""AtCoder (ABC/ARC/AGC) CLI & problem-sync toolkit for X230 / HK."""

from __future__ import annotations

import argparse
import datetime
import html as html_lib
import json
import os
import pathlib
import re
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

DEFAULT_SECRET_PATH = pathlib.Path.home() / ".config" / "secrets" / "atcoder.json"
DEFAULT_SHITI_DIR = pathlib.Path(__file__).resolve().parent.parent
KENKOOOO_API = "https://kenkoooo.com/atcoder/atcoder-api/v3"
KENKOOOO_RES = "https://kenkoooo.com/atcoder/resources"
ATCODER_BASE = "https://atcoder.jp"
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
TZ_CST = datetime.timezone(datetime.timedelta(hours=8))


def load_credentials(secret_path: pathlib.Path | None = None) -> dict[str, str]:
    env_handle = os.environ.get("ATCODER_HANDLE", "").strip()
    data: dict[str, Any] = {}
    path = secret_path or pathlib.Path(os.environ.get("ATCODER_SECRET_FILE", str(DEFAULT_SECRET_PATH)))
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except Exception:
            data = {}
    return {
        "handle": env_handle or str(data.get("handle", "")).strip(),
    }


def fmt_ts(epoch_sec: int | float | None) -> str:
    if not epoch_sec or int(epoch_sec) <= 0:
        return ""
    return datetime.datetime.fromtimestamp(int(epoch_sec), tz=TZ_CST).strftime("%Y-%m-%d %H:%M")


def _local_proxy_url() -> str:
    proxy = (
        os.environ.get("HTTPS_PROXY")
        or os.environ.get("https_proxy")
        or os.environ.get("HTTP_PROXY")
        or os.environ.get("http_proxy")
        or ""
    ).strip()
    if proxy:
        return proxy
    try:
        with socket.create_connection(("127.0.0.1", 7897), timeout=0.25):
            return "http://127.0.0.1:7897"
    except OSError:
        return ""


def _build_opener() -> urllib.request.OpenerDirector:
    proxy = _local_proxy_url()
    if proxy:
        return urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    return urllib.request.build_opener()


def _http_get_text(url: str, timeout: float = 14.0, accept: str = "application/json,text/html,*/*") -> str:
    last_err: Exception | None = None
    opener = _build_opener()
    for attempt in range(3):
        try:
            req = urllib.request.Request(
                url,
                headers={"User-Agent": USER_AGENT, "Accept": accept, "Accept-Encoding": "identity"},
            )
            with opener.open(req, timeout=timeout) as resp:
                return resp.read(20_000_000).decode("utf-8", errors="replace")
        except Exception as exc:
            last_err = exc
            if attempt < 2:
                time.sleep(0.4 * (attempt + 1))
    raise RuntimeError(f"请求失败 ({url}): {last_err}")


def _http_get_json(url: str, timeout: float = 14.0) -> Any:
    raw = _http_get_text(url, timeout=timeout, accept="application/json")
    return json.loads(raw)


def _cached_resource(name: str, url: str, ttl: float = 1800.0) -> Any:
    cache_path = pathlib.Path(f"/tmp/ac-res-{name}.json")
    if cache_path.is_file():
        try:
            if time.time() - cache_path.stat().st_mtime < ttl:
                return json.loads(cache_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    data = _http_get_json(url, timeout=18.0)
    try:
        cache_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass
    return data


def _problem_maps() -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    probs = _cached_resource("problems", f"{KENKOOOO_RES}/problems.json", ttl=1800.0)
    models = _cached_resource("models", f"{KENKOOOO_RES}/problem-models.json", ttl=1800.0)
    pmap = {str(p.get("id", "")): p for p in probs if isinstance(p, dict)} if isinstance(probs, list) else {}
    mmap = models if isinstance(models, dict) else {}
    return pmap, mmap


def _contest_problems_map() -> dict[str, list[dict[str, Any]]]:
    pairs = _cached_resource("contest-problem", f"{KENKOOOO_RES}/contest-problem.json", ttl=1800.0)
    cmap: dict[str, list[dict[str, Any]]] = {}
    if isinstance(pairs, list):
        for row in pairs:
            if not isinstance(row, dict):
                continue
            cid = str(row.get("contest_id", "")).lower()
            cmap.setdefault(cid, []).append(row)
    return cmap


def _infer_index(contest_id: str, problem_id: str, pmap: dict[str, dict[str, Any]]) -> str:
    prefix = contest_id.lower() + "_"
    if problem_id.lower().startswith(prefix):
        return problem_id[len(prefix):].upper()
    pinfo = pmap.get(problem_id, {})
    return str(pinfo.get("problem_index") or problem_id.split("_")[-1].upper())


def parse_problem_ref(target: str) -> tuple[str, str]:
    """Parse 'abc350_c', 'abc350c', 'ABC 350 C', or URL into (contest_id, problem_id)."""
    s = target.strip()
    m = re.search(r"atcoder\.jp/contests/([a-z0-9_-]+)/tasks/([a-z0-9_-]+)", s, re.I)
    if m:
        return m.group(1).lower(), m.group(2).lower()
    m = re.fullmatch(r"([a-z]+\d+)\s*[_\-/\s]?\s*([a-z][0-9a-z]*)", s, re.I)
    if m:
        cid = m.group(1).lower()
        idx = m.group(2).lower()
        return cid, f"{cid}_{idx}"
    raise ValueError(f"无法识别的 AtCoder 题号或链接: {target}")


def resolve_contest_id(query: str) -> str:
    q = query.strip()
    m = re.search(r"atcoder\.jp/contests/([a-z0-9_-]+)", q, re.I)
    if m:
        return m.group(1).lower()
    m = re.fullmatch(r"((?:abc|arc|agc|ahc)\s*\d{3,4})", q, re.I)
    if m:
        return re.sub(r"\s+", "", m.group(1)).lower()
    contests = _cached_resource("contests", f"{KENKOOOO_RES}/contests.json", ttl=1800.0)
    tokens = [t.lower() for t in re.split(r"[\s\-_/(),]+", q) if t and t.lower() not in {"ac", "atcoder"}]
    best_id = ""
    best_score = 0
    if isinstance(contests, list):
        for c in contests:
            if not isinstance(c, dict):
                continue
            cid = str(c.get("id", "")).lower()
            hay = f"{cid} {c.get('title', '')}".lower()
            score = 0
            for tok in tokens:
                if tok == cid:
                    score += 10
                elif tok in hay:
                    score += 2
            if score > best_score:
                best_score = score
                best_id = cid
    if not best_id:
        raise RuntimeError(f"未找到匹配的 AtCoder 比赛: {query}")
    return best_id


def _clean_html(frag: str) -> str:
    txt = re.sub(r"<br\s*/?>", "\n", frag, flags=re.I)
    txt = re.sub(r"</(?:p|div|li|h[1-6]|pre)>", "\n", txt, flags=re.I)
    txt = re.sub(r"<li>", "- ", txt, flags=re.I)
    txt = re.sub(r"<[^>]+>", "", txt)
    txt = html_lib.unescape(txt).replace("\xa0", " ").replace("\r\n", "\n")
    lines = [ln.rstrip() for ln in txt.splitlines()]
    return "\n".join(lines).strip()


def scrape_problem_page(contest_id: str, problem_id: str) -> dict[str, Any]:
    url = f"{ATCODER_BASE}/contests/{contest_id}/tasks/{problem_id}"
    try:
        html = _http_get_text(url, timeout=12.0, accept="text/html")
    except Exception as exc:
        return {"scraped": False, "url": url, "error": str(exc), "samples": []}

    m_title = re.search(r'<span class="h2">(.*?)</span>', html, re.S)
    raw_title = re.sub(r"<a\b.*?</a>", "", m_title.group(1), flags=re.S) if m_title else ""
    page_title = _clean_html(raw_title)

    m_lim = re.search(r"<p>\s*Time Limit:.*?</p>", html, re.S)
    limits = _clean_html(m_lim.group(0)) if m_lim else ""

    # Prefer English section if present; fallback to full HTML
    lang_en = re.search(r'<span class="lang-en">(.*?)</span>\s*</div>\s*</div>', html, re.S)
    scope = lang_en.group(1) if lang_en else html

    in_matches = dict(re.findall(r"<h3>\s*Sample Input (\d+)\s*</h3>\s*<pre[^>]*>(.*?)</pre>", scope, re.I | re.S))
    out_matches = dict(re.findall(r"<h3>\s*Sample Output (\d+)\s*</h3>\s*<pre[^>]*>(.*?)</pre>", scope, re.I | re.S))
    if not in_matches:
        in_matches = dict(re.findall(r"<h3>\s*(?:Sample Input|入力例)\s*(\d+)\s*</h3>\s*<pre[^>]*>(.*?)</pre>", html, re.I | re.S))
        out_matches = dict(re.findall(r"<h3>\s*(?:Sample Output|出力例)\s*(\d+)\s*</h3>\s*<pre[^>]*>(.*?)</pre>", html, re.I | re.S))

    samples = []
    for k in sorted(in_matches.keys(), key=lambda x: int(x)):
        inp = html_lib.unescape(re.sub(r"<[^>]+>", "", in_matches[k])).replace("\r\n", "\n").strip() + "\n"
        outp = html_lib.unescape(re.sub(r"<[^>]+>", "", out_matches.get(k, ""))).replace("\r\n", "\n").strip() + "\n"
        samples.append({"case": int(k), "input": inp, "output": outp})

    stmt = _clean_html(scope)[:6000]
    return {
        "scraped": True,
        "url": url,
        "page_title": page_title,
        "limits": limits,
        "samples": samples,
        "statement": stmt,
    }


def _fetch_all_submissions(handle: str) -> list[dict[str, Any]]:
    all_subs: list[dict[str, Any]] = []
    from_sec = 0
    for _ in range(5):
        batch = _http_get_json(f"{KENKOOOO_API}/user/submissions?user={urllib.parse.quote(handle)}&from_second={from_sec}")
        if not isinstance(batch, list) or not batch:
            break
        all_subs.extend(batch)
        if len(batch) < 500:
            break
        from_sec = max(int(s.get("epoch_second", 0)) for s in batch) + 1
    seen: set[int] = set()
    uniq: list[dict[str, Any]] = []
    for s in sorted(all_subs, key=lambda x: -int(x.get("epoch_second", 0))):
        sid = int(s.get("id", 0))
        if sid not in seen:
            seen.add(sid)
            uniq.append(s)
    return uniq


def _color_rank(rating: int | None) -> str:
    if rating is None:
        return "unrated"
    for lim, name in (
        (400, "Gray"),
        (800, "Brown"),
        (1200, "Green"),
        (1600, "Cyan"),
        (2000, "Blue"),
        (2400, "Yellow"),
        (2800, "Orange"),
    ):
        if rating < lim:
            return name
    return "Red"


def get_user_rating(handle: str, limit: int = 15) -> list[dict[str, Any]]:
    rows = _http_get_json(f"{ATCODER_BASE}/users/{urllib.parse.quote(handle)}/history/json")
    if not isinstance(rows, list):
        return []
    out = []
    for r in reversed(rows[-limit:]):
        old_r = int(r.get("OldRating", 0))
        new_r = int(r.get("NewRating", 0))
        cname = str(r.get("ContestScreenName", "")).split(".")[0]
        out.append({
            "contestId": cname,
            "contestName": r.get("ContestName", cname),
            "isRated": bool(r.get("IsRated", False)),
            "place": r.get("Place"),
            "performance": r.get("Performance"),
            "oldRating": old_r,
            "newRating": new_r,
            "delta": new_r - old_r,
            "time": str(r.get("EndTime", ""))[:16].replace("T", " "),
            "url": f"{ATCODER_BASE}/contests/{cname}" if cname else "",
        })
    return out


def get_user_info(handle: str) -> dict[str, Any]:
    hist = get_user_rating(handle, limit=100)
    rated_rows = [h for h in hist if h.get("isRated")]
    cur_rating = rated_rows[0]["newRating"] if rated_rows else None
    max_rating = max((h["newRating"] for h in rated_rows), default=None)
    ac_rank: dict[str, Any] = {}
    try:
        ac_rank = _http_get_json(f"{KENKOOOO_API}/user/ac_rank?user={urllib.parse.quote(handle)}") or {}
    except Exception:
        ac_rank = {}
    return {
        "handle": handle,
        "rating": cur_rating,
        "maxRating": max_rating,
        "rank": _color_rank(cur_rating),
        "ratedContests": len(rated_rows),
        "acCount": ac_rank.get("count", 0),
        "acRank": ac_rank.get("rank"),
        "profileUrl": f"{ATCODER_BASE}/users/{handle}",
    }


def get_user_submissions(handle: str, count: int = 20, verdict: str = "ALL") -> list[dict[str, Any]]:
    subs = _fetch_all_submissions(handle)
    pmap, mmap = _problem_maps()
    target_v = verdict.upper()
    out = []
    for s in subs:
        res = str(s.get("result") or "")
        if target_v != "ALL":
            if target_v == "NON_AC" and res == "AC":
                continue
            elif target_v != "NON_AC" and res != target_v:
                continue
        pid = str(s.get("problem_id", ""))
        cid = str(s.get("contest_id", ""))
        pinfo = pmap.get(pid, {})
        minfo = mmap.get(pid, {})
        diff = minfo.get("difficulty") if isinstance(minfo, dict) else None
        out.append({
            "id": s.get("id"),
            "contestId": cid,
            "problemId": pid,
            "index": _infer_index(cid, pid, pmap),
            "name": str(pinfo.get("name") or pinfo.get("title") or pid),
            "difficulty": diff,
            "result": res,
            "point": s.get("point"),
            "language": s.get("language", ""),
            "executionTimeMs": s.get("execution_time"),
            "time": fmt_ts(s.get("epoch_second")),
            "problemUrl": f"{ATCODER_BASE}/contests/{cid}/tasks/{pid}",
            "submissionUrl": f"{ATCODER_BASE}/contests/{cid}/submissions/{s.get('id')}",
        })
        if len(out) >= count:
            break
    return out


def get_wrong_problems(handle: str, limit: int = 20, include_solved: bool = False) -> list[dict[str, Any]]:
    subs = _fetch_all_submissions(handle)
    pmap, mmap = _problem_maps()
    ac_ids: set[str] = set()
    grouped: dict[str, dict[str, Any]] = {}
    for s in subs:
        pid = str(s.get("problem_id", ""))
        cid = str(s.get("contest_id", ""))
        res = str(s.get("result") or "")
        if res == "AC":
            ac_ids.add(pid)
            continue
        if pid not in grouped:
            pinfo = pmap.get(pid, {})
            minfo = mmap.get(pid, {})
            grouped[pid] = {
                "contestId": cid,
                "problemId": pid,
                "index": _infer_index(cid, pid, pmap),
                "name": str(pinfo.get("name") or pinfo.get("title") or pid),
                "difficulty": minfo.get("difficulty") if isinstance(minfo, dict) else None,
                "lastResult": res,
                "lastTime": fmt_ts(s.get("epoch_second")),
                "attempts": 1,
                "problemUrl": f"{ATCODER_BASE}/contests/{cid}/tasks/{pid}",
            }
        else:
            grouped[pid]["attempts"] += 1

    out = []
    for pid, item in grouped.items():
        is_solved = pid in ac_ids
        if not include_solved and is_solved:
            continue
        item["eventuallySolved"] = is_solved
        out.append(item)
        if len(out) >= limit:
            break
    return out


def get_contest_detail(contest_id: str, handle: str = "") -> dict[str, Any]:
    contests = _cached_resource("contests", f"{KENKOOOO_RES}/contests.json", ttl=1800.0)
    cinfo = next((c for c in contests if isinstance(c, dict) and str(c.get("id", "")).lower() == contest_id.lower()), {}) if isinstance(contests, list) else {}
    pmap, mmap = _problem_maps()
    cmap = _contest_problems_map()
    entries = cmap.get(contest_id.lower(), [])
    probs = []
    if entries:
        for e in entries:
            pid = str(e.get("problem_id", ""))
            p = pmap.get(pid, {})
            minfo = mmap.get(pid, {})
            probs.append({
                "index": str(e.get("problem_index") or _infer_index(contest_id, pid, pmap)),
                "problemId": pid,
                "name": str(p.get("name") or p.get("title") or pid),
                "difficulty": minfo.get("difficulty") if isinstance(minfo, dict) else None,
                "url": f"{ATCODER_BASE}/contests/{contest_id}/tasks/{pid}",
            })
    else:
        for pid, p in pmap.items():
            if str(p.get("contest_id", "")).lower() == contest_id.lower():
                minfo = mmap.get(pid, {})
                probs.append({
                    "index": str(p.get("problem_index", "")),
                    "problemId": pid,
                    "name": str(p.get("name") or p.get("title") or pid),
                    "difficulty": minfo.get("difficulty") if isinstance(minfo, dict) else None,
                    "url": f"{ATCODER_BASE}/contests/{contest_id}/tasks/{pid}",
                })
    probs.sort(key=lambda x: x["index"])

    my_perf: dict[str, Any] | None = None
    if handle:
        subs = [s for s in _fetch_all_submissions(handle) if str(s.get("contest_id", "")).lower() == contest_id.lower()]
        if subs:
            idx_map = {p["problemId"]: p["index"] for p in probs}
            by_pid: dict[str, dict[str, Any]] = {}
            for s in subs:
                pid = str(s.get("problem_id", ""))
                res = str(s.get("result") or "")
                cur = by_pid.setdefault(pid, {
                    "problemId": pid,
                    "index": idx_map.get(pid) or _infer_index(contest_id, pid, pmap),
                    "solved": False,
                    "attempts": 0,
                    "lastResult": res,
                    "lastLanguage": s.get("language", ""),
                    "lastTime": fmt_ts(s.get("epoch_second")),
                })
                cur["attempts"] += 1
                if res == "AC":
                    cur["solved"] = True
            my_perf = {
                "handle": handle,
                "submissionCount": len(subs),
                "solvedIndexes": sorted(v["index"] for v in by_pid.values() if v["solved"]),
                "problemSummary": sorted(by_pid.values(), key=lambda x: x["index"]),
            }

    return {
        "id": contest_id,
        "name": str(cinfo.get("title") or contest_id.upper()),
        "startTime": fmt_ts(cinfo.get("start_epoch_second")),
        "durationMin": int(cinfo.get("duration_second", 0)) // 60 if cinfo.get("duration_second") else None,
        "url": f"{ATCODER_BASE}/contests/{contest_id}",
        "editorialUrl": f"{ATCODER_BASE}/contests/{contest_id}/editorial",
        "problems": probs,
        "myPerformance": my_perf,
    }


def get_problem_detail(contest_id: str, problem_id: str) -> dict[str, Any]:
    pmap, mmap = _problem_maps()
    pinfo = pmap.get(problem_id, {})
    minfo = mmap.get(problem_id, {})
    scraped = scrape_problem_page(contest_id, problem_id)
    return {
        "contestId": contest_id,
        "problemId": problem_id,
        "index": str(pinfo.get("problem_index") or problem_id.split("_")[-1].upper()),
        "name": str(pinfo.get("name") or pinfo.get("title") or scraped.get("page_title") or problem_id),
        "difficulty": minfo.get("difficulty") if isinstance(minfo, dict) else None,
        "url": f"{ATCODER_BASE}/contests/{contest_id}/tasks/{problem_id}",
        "limits": scraped.get("limits", ""),
        "samples": scraped.get("samples", []),
        "statement": scraped.get("statement", ""),
        "scraped": scraped.get("scraped", False),
        "scrapeError": scraped.get("error", ""),
    }


def sync_problem_to_shiti(
    target: str,
    shiti_dir: pathlib.Path | None = None,
    overwrite_sol: bool = False,
) -> dict[str, Any]:
    cid, pid = parse_problem_ref(target)
    prob = get_problem_detail(cid, pid)
    base = shiti_dir or DEFAULT_SHITI_DIR
    prob_dir = base / "problems" / f"ac-{pid}"
    prob_dir.mkdir(parents=True, exist_ok=True)

    sol_path = prob_dir / "sol.cpp"
    tpl_path = base / "template.cpp"
    if overwrite_sol or not sol_path.exists():
        diff_str = str(prob["difficulty"]) if prob["difficulty"] is not None else "Unknown"
        header = (
            f"// AtCoder {cid.upper()} {prob['index']}: {prob['name']}\n"
            f"// URL: {prob['url']}\n"
            f"// Difficulty: {diff_str}\n\n"
        )
        body = tpl_path.read_text(encoding="utf-8") if tpl_path.is_file() else "#include <bits/stdc++.h>\nusing namespace std;\nint main(){return 0;}\n"
        sol_path.write_text(header + body, encoding="utf-8")

    samples = prob.get("samples") or []
    in_path = prob_dir / "in.txt"
    exp_path = prob_dir / "expected.txt"
    if samples:
        in_path.write_text(samples[0]["input"], encoding="utf-8")
        exp_path.write_text(samples[0]["output"], encoding="utf-8")
        (prob_dir / "samples.json").write_text(json.dumps(samples, ensure_ascii=False, indent=2), encoding="utf-8")
    elif not in_path.exists():
        in_path.write_text("", encoding="utf-8")

    md_lines = [
        f"# {cid.upper()} {prob['index']}. {prob['name']}",
        "",
        f"- 题目 ID：`{pid}`",
        f"- 链接：{prob['url']}",
        f"- 难度分：{prob['difficulty'] if prob['difficulty'] is not None else '未知'}",
    ]
    if prob.get("limits"):
        md_lines.append(f"- 限制：{prob['limits']}")
    if samples:
        md_lines.append("")
        for s in samples:
            md_lines.extend([
                f"## 样例 {s['case']}",
                "```text",
                s["input"].rstrip("\n"),
                "```",
                "输出：",
                "```text",
                s["output"].rstrip("\n"),
                "```",
            ])
    if prob.get("statement"):
        md_lines.extend(["", "## 题面摘录", "", prob["statement"]])
    (prob_dir / "problem.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    return {
        "dir": str(prob_dir),
        "sol": str(sol_path),
        "in": str(in_path),
        "samplesCount": len(samples),
        "problem": prob,
    }


def _print_json(obj: Any) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ac", description="AtCoder (ABC/ARC/AGC) API CLI")
    parser.add_argument("--json", action="store_true", help="以 JSON 格式输出")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_me = sub.add_parser("me", aliases=["info"], help="查看账号 Rating 与 AC 统计")
    p_me.add_argument("handle", nargs="?", default="")

    p_rat = sub.add_parser("rating", help="查看 Rating 变化记录")
    p_rat.add_argument("handle", nargs="?", default="")
    p_rat.add_argument("-n", "--limit", type=int, default=15)

    p_subs = sub.add_parser("subs", help="查看近期提交记录")
    p_subs.add_argument("handle", nargs="?", default="")
    p_subs.add_argument("-n", "--count", type=int, default=20)
    p_subs.add_argument("--verdict", default="ALL", help="ALL / AC / NON_AC / WA / RE / TLE")

    p_wr = sub.add_parser("wrongs", help="查看未过错题")
    p_wr.add_argument("handle", nargs="?", default="")
    p_wr.add_argument("-n", "--limit", type=int, default=20)
    p_wr.add_argument("--all", action="store_true", help="包含后来已 AC 的错题")

    p_con = sub.add_parser("contest", help="查看比赛题单与个人表现")
    p_con.add_argument("query", help="如 abc350 / https://atcoder.jp/contests/abc350")
    p_con.add_argument("--handle", default="")

    p_prob = sub.add_parser("problem", help="查看单题详情与样例")
    p_prob.add_argument("target", nargs="+", help="如 abc350_c / abc350c / 链接")

    p_sync = sub.add_parser("sync", help="同步题目到刷题工作区 problems/ac-<题号>/")
    p_sync.add_argument("target", nargs="+")
    p_sync.add_argument("--dir", default="")
    p_sync.add_argument("--force", action="store_true")

    args = parser.parse_args(argv)
    creds = load_credentials()
    default_handle = creds.get("handle", "")

    if args.cmd in ("me", "info"):
        h = args.handle or default_handle
        if not h:
            raise SystemExit("缺少 AtCoder handle")
        info = get_user_info(h)
        if args.json:
            _print_json(info)
        else:
            print(f"{info['handle']}  |  Rating: {info['rating'] or 'Unrated'} ({info['rank']})  |  AC: {info['acCount']} (Rank #{info['acRank'] or '-'})")
            print(f"Rated 场次: {info['ratedContests']}  |  主页: {info['profileUrl']}")
        return 0

    if args.cmd == "rating":
        h = args.handle or default_handle
        rows = get_user_rating(h, limit=args.limit)
        if args.json:
            _print_json(rows)
        elif not rows:
            print(f"{h} 暂无 AtCoder Rating 比赛记录。")
        else:
            for r in rows:
                sign = "+" if r["delta"] >= 0 else ""
                print(f"[{r['contestId']}] {r['contestName']} | #{r['place']} | Perf {r['performance']} | {r['oldRating']} -> {r['newRating']} ({sign}{r['delta']}) | {r['time']}")
        return 0

    if args.cmd == "subs":
        h = args.handle or default_handle
        rows = get_user_submissions(h, count=args.count, verdict=args.verdict)
        if args.json:
            _print_json(rows)
        elif not rows:
            print(f"{h} 暂无符合条件的提交记录。")
        else:
            for s in rows:
                diff = s["difficulty"] if s["difficulty"] is not None else "?"
                print(f"{s['time']} | {s['problemId']:<10} {s['name'][:26]:<26} (diff:{diff}) | {s['result']:<4} | {s['executionTimeMs']}ms | {s['language']}")
        return 0

    if args.cmd == "wrongs":
        h = args.handle or default_handle
        rows = get_wrong_problems(h, limit=args.limit, include_solved=args.all)
        if args.json:
            _print_json(rows)
        elif not rows:
            print(f"{h} 暂无未解决的错题记录。")
        else:
            for w in rows:
                solved_tag = " [已补过]" if w["eventuallySolved"] else ""
                diff = w["difficulty"] if w["difficulty"] is not None else "?"
                print(f"{w['problemId']:<10} {w['name']} (diff:{diff}) | 尝试 {w['attempts']} 次 · 最后 {w['lastResult']}{solved_tag} | {w['problemUrl']}")
        return 0

    if args.cmd == "contest":
        cid = resolve_contest_id(args.query)
        detail = get_contest_detail(cid, handle=args.handle or default_handle)
        if args.json:
            _print_json(detail)
        else:
            print(f"[{detail['id']}] {detail['name']}")
            print(f"时间: {detail['startTime']} · {detail['durationMin'] or '?'} 分钟 | {detail['url']}")
            if detail["myPerformance"]:
                mp = detail["myPerformance"]
                print(f"我的提交: {mp['submissionCount']} 次 | AC 题号: {', '.join(mp['solvedIndexes']) or '无'}")
            for p in detail["problems"]:
                diff = p["difficulty"] if p["difficulty"] is not None else "?"
                print(f"  {p['index']:<3} {p['name']} ({p['problemId']}, diff:{diff})")
        return 0

    if args.cmd == "problem":
        cid, pid = parse_problem_ref(" ".join(args.target))
        prob = get_problem_detail(cid, pid)
        if args.json:
            _print_json(prob)
        else:
            print(f"{prob['problemId']} - {prob['name']} (diff: {prob['difficulty'] if prob['difficulty'] is not None else '?'})")
            print(f"链接: {prob['url']} | {prob['limits']}")
            for s in prob["samples"]:
                print(f"--- 样例 {s['case']} 输入 ---\n{s['input'].rstrip()}\n--- 输出 ---\n{s['output'].rstrip()}")
        return 0

    if args.cmd == "sync":
        shiti = pathlib.Path(args.dir) if args.dir else None
        res = sync_problem_to_shiti(" ".join(args.target), shiti_dir=shiti, overwrite_sol=args.force)
        if args.json:
            _print_json(res)
        else:
            print(f"已同步 {res['problem']['problemId']} ({res['problem']['name']}) -> {res['dir']}")
            print(f"样例数: {res['samplesCount']} | 源文件: {res['sol']}")
        return 0

    return 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"错误: {exc}", file=sys.stderr)
        raise SystemExit(1)
