#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Google 搜索算法更新监控采集器

- 拉取 https://status.search.google.com/incidents.json
- 只保留 Ranking 产品（核心更新 / 垃圾内容更新 / Discover 更新等算法更新）
- 与上次快照 diff，识别：新事件 / 追加进展 / 滚动完成
- 归档到 history.jsonl（Google 官方只保留最近 10 条，越早跑归档越完整）
- 输出 data.json 供 dashboard.html 读取
- 有变化时推送飞书机器人

环境变量：
  LARK_WEBHOOK   飞书自定义机器人 webhook 地址（必填才会推送）
  LARK_SECRET    飞书机器人签名校验密钥（可选，机器人开了「签名校验」才需要）
  FORCE_NOTIFY   设为 1 时无论有无变化都推送一次（用于测试）
"""

import base64
import hashlib
import hmac
import json
import os
import sys
import time
import urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path

SRC = "https://status.search.google.com/incidents.json"
PRODUCT = "Ranking"          # 只监控算法更新；想全量监控改成 None
HERE = Path(__file__).parent
STATE = HERE / "state.json"
HISTORY = HERE / "history.jsonl"
OUT = HERE / "data.json"
CST = timezone(timedelta(hours=8))


# ---------------------------------------------------------------- 抓取

def fetch():
    req = urllib.request.Request(SRC, headers={"User-Agent": "gsc-monitor/1.0"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:
            if attempt == 2:
                raise
            print(f"[warn] 第 {attempt + 1} 次抓取失败：{e}，5s 后重试", file=sys.stderr)
            time.sleep(5)


def slim(x):
    """裁掉用不上的字段，保持 diff 稳定。"""
    return {
        "id": x["id"],
        "desc": x["external_desc"],
        "begin": x["begin"],
        "end": x.get("end"),
        "modified": x["modified"],
        "impact": x["status_impact"],
        "severity": x.get("severity"),
        "product": x.get("service_name"),
        "uri": "https://status.search.google.com/" + x["uri"],
        "updates": [
            {"when": u["when"], "text": u["text"], "status": u["status"]}
            for u in x.get("updates", [])
        ],
        "zh": zh_title(x["external_desc"]),
    }


def zh_title(desc):
    """标题中译。规则覆盖 Google 的固定句式，命中不了就回退原文。"""
    d = desc.lower()
    month = {
        "january": "1 月", "february": "2 月", "march": "3 月", "april": "4 月",
        "may": "5 月", "june": "6 月", "july": "7 月", "august": "8 月",
        "september": "9 月", "october": "10 月", "november": "11 月", "december": "12 月",
    }
    m = next((v for k, v in month.items() if k in d), None)
    year = next((w for w in desc.split() if w.isdigit() and len(w) == 4), None)
    if m and year:
        if "core" in d and "discover" in d:
            return f"{year} 年 {m} Discover 核心更新"
        if "core" in d:
            return f"{year} 年 {m}核心更新"
        if "spam" in d:
            return f"{year} 年 {m}垃圾内容更新"
        if "discover" in d:
            return f"{year} 年 {m} Discover 更新"
        if "review" in d:
            return f"{year} 年 {m}评论内容更新"
        return f"{year} 年 {m}更新"
    if "experiencing" in d or "issue" in d:
        svc = {"serving": "结果展示", "crawling": "抓取", "indexing": "索引", "ranking": "排名"}
        for k, v in svc.items():
            if k in d:
                return f"{v}（{k.title()}）出现故障"
        return "服务出现故障"
    return desc


def kind(x):
    d = x["desc"].lower()
    if x["impact"] == "SERVICE_DISRUPTION":
        return "服务故障"
    if "core" in d:
        return "核心更新"
    if "spam" in d:
        return "垃圾内容更新"
    if "discover" in d:
        return "Discover 更新"
    return "其他更新"


# ---------------------------------------------------------------- diff

def diff(old, new):
    """返回 [(类型, 事件, 附加信息)]，类型 ∈ new / progress / done。"""
    om = {x["id"]: x for x in old}
    events = []
    for x in new:
        prev = om.get(x["id"])
        if prev is None:
            events.append(("new", x, None))
            continue
        if prev.get("end") is None and x.get("end"):
            events.append(("done", x, None))
        n_old, n_new = len(prev.get("updates", [])), len(x.get("updates", []))
        if n_new > n_old:
            # updates 按时间倒序，最新的在前
            events.append(("progress", x, x["updates"][0]))
    return events


def archive(new):
    """按 id 追加归档；同 id 的 modified 变了也追加一条，保留完整演进轨迹。"""
    seen = set()
    if HISTORY.exists():
        with HISTORY.open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                    seen.add((r["id"], r["modified"]))
                except Exception:
                    continue
    added = 0
    with HISTORY.open("a", encoding="utf-8") as f:
        for x in new:
            key = (x["id"], x["modified"])
            if key not in seen:
                f.write(json.dumps(x, ensure_ascii=False) + "\n")
                added += 1
    return added


# ---------------------------------------------------------------- 飞书

def lark_sign(secret, ts):
    s = f"{ts}\n{secret}"
    h = hmac.new(s.encode("utf-8"), digestmod=hashlib.sha256).digest()
    return base64.b64encode(h).decode("utf-8")


def fmt_cst(iso):
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(CST).strftime("%Y-%m-%d %H:%M")


def build_card(events):
    color = "red" if any(t == "new" for t, _, _ in events) else "blue"
    label = {"new": "🚨 新算法更新发布", "progress": "📝 更新有新进展", "done": "✅ 滚动完成"}
    lines = []
    for typ, x, upd in events:
        lines.append(f"**{label[typ]}｜{x['zh']}**")
        lines.append(f"类型 `{kind(x)}`　开始 {fmt_cst(x['begin'])}"
                     + (f"　完成 {fmt_cst(x['end'])}" if x.get("end") else "　**仍在滚动中**"))
        text = (upd or x["updates"][0])["text"].replace("<", "").replace(">", "")
        lines.append(f"> {text}")
        lines.append(f"[查看官方页面]({x['uri']})")
        lines.append("---")
    lines.append(f"扫描时间 {datetime.now(CST).strftime('%Y-%m-%d %H:%M')}（北京时间）")
    return {
        "msg_type": "interactive",
        "card": {
            "config": {"wide_screen_mode": True},
            "header": {
                "title": {"tag": "plain_text", "content": "Google 搜索算法更新监控"},
                "template": color,
            },
            "elements": [{"tag": "div", "text": {"tag": "lark_md", "content": "\n".join(lines)}}],
        },
    }


def notify(events):
    hook = os.environ.get("LARK_WEBHOOK", "").strip()
    if not hook:
        print("[info] 未配置 LARK_WEBHOOK，跳过推送")
        return
    body = build_card(events)
    secret = os.environ.get("LARK_SECRET", "").strip()
    if secret:
        ts = str(int(time.time()))
        body["timestamp"] = ts
        body["sign"] = lark_sign(secret, ts)
    req = urllib.request.Request(
        hook,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        resp = json.loads(r.read().decode("utf-8"))
    if resp.get("code") not in (0, None) or resp.get("StatusCode") not in (0, None):
        print(f"[error] 飞书推送失败：{resp}", file=sys.stderr)
    else:
        print("[info] 飞书推送成功")


# ---------------------------------------------------------------- 主流程

def main():
    raw = fetch()
    new = [slim(x) for x in raw]
    if PRODUCT:
        new = [x for x in new if x["product"] == PRODUCT]
    new.sort(key=lambda x: x["begin"], reverse=True)

    old = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else []
    first_run = not STATE.exists()

    events = diff(old, new)
    added = archive(new)

    STATE.write_text(json.dumps(new, ensure_ascii=False, indent=1), encoding="utf-8")

    # 看板数据：以归档为准，比官方那 10 条更全
    merged = {}
    if HISTORY.exists():
        with HISTORY.open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    r = json.loads(line)
                    merged[r["id"]] = r        # 后写的覆盖先写的 = 最新版本
    for x in new:
        merged[x["id"]] = x
    incidents = sorted(merged.values(), key=lambda x: x["begin"], reverse=True)

    now = datetime.now(timezone.utc)
    payload = {
        "generated_at": now.isoformat(),
        "source": SRC,
        "product_filter": PRODUCT,
        "incidents": incidents,
    }
    blob = json.dumps(payload, ensure_ascii=False, indent=1)
    OUT.write_text(blob, encoding="utf-8")
    # 浏览器在 file:// 下不允许 fetch 同目录 json，所以再写一份 js 版，
    # 让 dashboard.html 双击打开也能读到真实数据。
    (HERE / "data.js").write_text(
        "window.__GSC_DATA = " + blob + ";" + chr(10), encoding="utf-8")

    print(f"[info] 抓取 {len(raw)} 条，过滤后 {len(new)} 条，归档新增 {added} 条，变化 {len(events)} 项")
    for t, x, _ in events:
        print(f"       {t}: {x['zh']}")

    if first_run:
        print("[info] 首次运行，只建立基线不推送")
    elif events:
        notify(events)
    elif os.environ.get("FORCE_NOTIFY") == "1":
        notify([("progress", incidents[0], incidents[0]["updates"][0])])
    else:
        print("[info] 无变化")

    # 供 GitHub Actions 判断是否需要 commit
    gh = os.environ.get("GITHUB_OUTPUT")
    if gh:
        with open(gh, "a", encoding="utf-8") as f:
            f.write(f"changed={'true' if (events or added) else 'false'}\n")


if __name__ == "__main__":
    main()
