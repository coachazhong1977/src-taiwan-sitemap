#!/usr/bin/env python3
"""每週官網健檢報告：判斷「需不需要人為調控」。

讀 state.json（上一次產生 sitemap 的結果），再即時檢查：
- 官網自己的 sitemap-fts.xml 有沒有跟上（網址數、多久沒更新）
- 我們發佈的 sitemap 是否正常、Search Console 驗證檔是否還在
輸出 Markdown；在 GitHub Actions 內會建立成 Issue，GitHub 會寄信通知。
環境變數：SITE_BASE、PAGES_BASE、DRY_RUN（有值就只印出不建立 Issue）
"""
import json
import os
import re
import subprocess
import sys
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

BASE = os.environ.get("SITE_BASE", "https://www.src-taiwan.com.tw").rstrip("/")
PAGES = os.environ.get("PAGES_BASE", "https://coachazhong1977.github.io/src-taiwan-sitemap").rstrip("/")
UA = "Mozilla/5.0 (compatible; SRC-Weekly-Report/1.0)"
# 我們有、官網自己的 sitemap 沒有，但屬正常差異的頁面（已確認，不再提醒）
IGNORE_DIFF = {"/about/1/", "/news/6/"}
FTS_STALE_WARN_DAYS = 14
SC = "https://search.google.com/search-console"


def get(url):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read().decode("utf-8", "replace"), r.headers.get("Last-Modified", "")
    except urllib.error.HTTPError as e:
        return e.code, "", ""
    except Exception:
        return 0, "", ""


def locs(xml):
    return {re.sub(r"^https?://[^/]+", "", u) for u in re.findall(r"<loc>([^<]+)</loc>", xml)}


def main():
    state = json.loads(Path("state.json").read_text("utf-8"))
    last = state.get("last_run", {})
    now = datetime.now(timezone.utc)
    red, yellow, info = [], [], []

    # 1. 本次產生結果
    for p in last.get("removed", []):
        red.append(f"頁面消失：`{p}`（上次有、這次找不到，可能被刪或連結斷掉）")
    for p, why in last.get("skipped", {}).items():
        if why == "noindex":
            red.append(f"頁面被設成 noindex：`{p}`（Google 不會收錄）")
        else:
            yellow.append(f"頁面讀取異常：`{p}`（{why}），請確認是不是壞連結")
    if last.get("added"):
        yellow.append("有新增網址（見下方清單），建議到 Search Console 對這些網址按「要求建立索引」")
    if last.get("changed"):
        info.append(f"{len(last['changed'])} 個頁面的標題或描述有變動")

    # 2. 官網自己的 sitemap-fts.xml
    st, body, lm = get(BASE + "/sitemap-fts.xml")
    fts = locs(body) if st == 200 else set()
    ours = set(state.get("pages", {}))
    fts_age = None
    if st != 200:
        red.append(f"官網的 /sitemap-fts.xml 讀不到（狀態 {st}）")
    else:
        try:
            fts_age = (now - parsedate_to_datetime(lm)).days
        except Exception:
            pass
        missing = sorted(ours - fts - IGNORE_DIFF)
        if missing:
            yellow.append(f"官網自己的 sitemap 還沒收到 {len(missing)} 個網址：" + "、".join(f"`{m}`" for m in missing[:10]))
        if fts_age is not None and fts_age >= FTS_STALE_WARN_DAYS:
            yellow.append(f"官網自己的 sitemap 已 {fts_age} 天沒更新")
        info.append(f"官網 sitemap-fts.xml：{len(fts)} 個網址，最後更新 {lm or '未知'}")

    # 3. 我們發佈的 sitemap 與驗證檔
    st2, body2, _ = get(PAGES + "/sitemap.xml")
    if st2 != 200:
        red.append(f"我們發佈的 sitemap 讀不到（狀態 {st2}）")
    else:
        n = len(locs(body2))
        if n != last.get("total"):
            red.append(f"發佈的 sitemap 網址數（{n}）和本次產生的（{last.get('total')}）不一致")
        info.append(f"我們的 sitemap：{n} 個網址")
    for f in sorted(Path("static").glob("google*.html")):
        s3, b3, _ = get(f"{PAGES}/{f.name}")
        if s3 != 200 or f.name not in b3:
            red.append(f"Search Console 驗證檔失效：`{f.name}`（失效後 Google 會取消這個網站的驗證）")

    # 4. 官網 robots.txt
    s4, b4, _ = get(BASE + "/robots.txt")
    if s4 == 200 and re.search(r"(?im)^\s*disallow:\s*/\s*$", b4):
        red.append("官網 robots.txt 出現「Disallow: /」，整站會被擋掉")

    if red:
        verdict, title = "🔴 需要人為處理", "🔴 需處理"
    elif yellow:
        verdict, title = "🟡 建議人為確認", "🟡 建議確認"
    else:
        verdict, title = "🟢 不需處理", "🟢 無需處理"

    today = now.strftime("%Y-%m-%d")
    out = [f"## 結論：{verdict}", ""]
    if red:
        out += ["### 需要處理"] + [f"- [ ] {x}" for x in red] + [""]
    if yellow:
        out += ["### 建議確認"] + [f"- [ ] {x}" for x in yellow] + [""]
    if not red and not yellow:
        out += ["本週自動檢查全部正常，不需要人為調控。", ""]
    out += ["### 本週數據",
            f"- 產生的 sitemap：{last.get('total', '?')} 個網址（新增 {len(last.get('added', []))}、變動 {len(last.get('changed', []))}、消失 {len(last.get('removed', []))}）"]
    out += [f"- {x}" for x in info]
    if last.get("added"):
        out += ["", "### 新增網址"] + [f"- {BASE}{p}" for p in last["added"]]
    out += ["", "### Google 端的固定確認（程式讀不到，請每週花 2 分鐘看）",
            f"- [ ] [網站地圖狀態]({SC}/sitemaps)：官網的 sitemap-fts.xml 與 GitHub Pages 的 sitemap.xml 都應顯示「成功」",
            f"- [ ] [網頁索引]({SC}/index)：已編入索引的數量有沒有突然下降",
            "- [ ] 以 info@src-taiwan.com.tw（官網資源的擁有者）登入查看",
            "", "要我代查 Google 端，在 Claude 對話裡說「看這週的官網週報」即可。"]
    body_md = "\n".join(out) + "\n"
    issue_title = f"【官網週報 {today}】{title}"

    if os.environ.get("DRY_RUN"):
        print(issue_title + "\n\n" + body_md)
        return 0
    Path("report.md").write_text(body_md, "utf-8")
    r = subprocess.run(["gh", "issue", "create", "--title", issue_title, "--body-file", "report.md"])
    return r.returncode


if __name__ == "__main__":
    sys.exit(main())
