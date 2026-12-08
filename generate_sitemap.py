#!/usr/bin/env python3
"""運動工場官網 sitemap 自動產生器。

做法：讀官網公開頁面，找出所有頁面網址，輸出完整 sitemap.xml。
只用 Python 標準庫，不需要安裝任何套件，也不需要官網任何權限。

安全機制：
- 官網讀不到、或找到的頁面數量比上次少太多，就中止，不覆蓋舊檔。
- 頁面回應非 200，或含 noindex，就不放進 sitemap。
"""
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from html import escape
from pathlib import Path

BASE = os.environ.get("SITE_BASE", "https://www.src-taiwan.com.tw").rstrip("/")
OUT_DIR = Path(os.environ.get("OUT_DIR", "site"))
STATE_FILE = Path(os.environ.get("STATE_FILE", "state.json"))
UA = "Mozilla/5.0 (compatible; SRC-Sitemap-Builder/1.0; +https://github.com/)"
MIN_KEEP_RATIO = 0.8  # 新結果至少要有上次的 80%，否則視為異常

# 入口頁：從這些頁面往下找連結
SEED_PATHS = ["/", "/news/", "/faq/", "/about/about-us/", "/service/Services/", "/contact/", "/privacy/"]
# 內部連結只收這些路徑開頭（官網的前台結構）
ALLOWED_PREFIXES = ("/about/", "/service/", "/news", "/faq", "/contact", "/privacy", "/news_detail/")
SKIP_PATTERNS = re.compile(r"(/wdm/|/upload/|/api/|\.(jpg|jpeg|png|gif|webp|svg|pdf|css|js|ico|zip)$)", re.I)


def fetch(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "zh-TW"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read().decode(r.headers.get_content_charset() or "utf-8", "replace")
            return r.status, body
    except urllib.error.HTTPError as e:
        return e.code, ""
    except Exception as e:  # 網路錯誤
        print(f"[warn] fetch failed {url}: {e}", file=sys.stderr)
        return 0, ""


def normalize(href, page_url):
    """把連結轉成站內路徑，不是站內連結就回傳 None。"""
    href = href.strip()
    if not href or href.startswith(("#", "mailto:", "tel:", "javascript:", "line:")):
        return None
    full = urllib.parse.urljoin(page_url, href)
    p = urllib.parse.urlparse(full)
    if p.netloc and p.netloc.replace("www.", "") != urllib.parse.urlparse(BASE).netloc.replace("www.", ""):
        return None
    path = p.path or "/"
    if SKIP_PATTERNS.search(path):
        return None
    if path != "/" and not path.startswith(ALLOWED_PREFIXES):
        return None
    if not path.endswith("/") and "." not in path.rsplit("/", 1)[-1]:
        path += "/"
    return path


def extract_links(html, page_url):
    out = set()
    for m in re.finditer(r'<a\b[^>]*?href=["\']([^"\']+)["\']', html, re.I):
        n = normalize(m.group(1), page_url)
        if n:
            out.add(n)
    return out


def page_signature(html):
    """用標題＋描述判斷頁面內容有沒有改過（不含瀏覽次數等會天天變的東西）。"""
    t = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
    d = re.search(r'<meta[^>]+name=["\']description["\'][^>]*content=["\']([^"\']*)', html, re.I)
    h1 = re.search(r"<h1[^>]*>(.*?)</h1>", html, re.I | re.S)
    raw = "|".join(x.group(1).strip() if x else "" for x in (t, d, h1))
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def is_noindex(html):
    for m in re.finditer(r"<meta[^>]+name=[\"'](?:robots|googlebot)[\"'][^>]*>", html, re.I):
        if "noindex" in m.group(0).lower():
            return True
    return False


def discover():
    """回傳 {path: html}，只含可收錄的頁面。"""
    seen, queue, pages, skipped = set(), list(SEED_PATHS), {}, {}
    # 既有 sitemap 也當作入口（固定頁面不會漏）
    status, old = fetch(BASE + "/sitemap.xml")
    if status == 200:
        for m in re.finditer(r"<loc>([^<]+)</loc>", old):
            n = normalize(m.group(1), BASE + "/")
            if n:
                queue.append(n)
    while queue:
        path = queue.pop(0)
        if path in seen:
            continue
        seen.add(path)
        status, html = fetch(BASE + path)
        if status != 200:
            print(f"[skip] {path} status={status}", file=sys.stderr)
            skipped[path] = f"status {status}"
            continue
        if is_noindex(html):
            print(f"[skip] {path} has noindex", file=sys.stderr)
            skipped[path] = "noindex"
            continue
        pages[path] = html
        for link in extract_links(html, BASE + path):
            if link not in seen:
                queue.append(link)
        if len(seen) > 1000:  # 保險：避免無窮迴圈
            print("[warn] over 1000 pages, stop crawling", file=sys.stderr)
            break
    return pages, skipped


def watch_site_sitemaps(state, today):
    """記錄官網自己的 sitemap 檔最後更新時間與網址數，用來判斷它多久更新一次。"""
    hist = state.setdefault("site_sitemaps", {})
    for name in ("/sitemap-fts.xml", "/sitemap.xml"):
        try:
            req = urllib.request.Request(BASE + name, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=30) as r:
                body = r.read().decode("utf-8", "replace")
                lm = r.headers.get("Last-Modified", "")
            n = len(re.findall(r"<loc>", body))
            rec = hist.setdefault(name, [])
            if not rec or rec[-1]["last_modified"] != lm or rec[-1]["urls"] != n:
                rec.append({"checked": today, "last_modified": lm, "urls": n})
                del rec[:-30]
        except Exception as e:
            print(f"[warn] watch {name}: {e}", file=sys.stderr)


def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text("utf-8"))
    return {"pages": {}}


def priority(path):
    if path == "/":
        return "1.0"
    if path.startswith("/news_detail/"):
        return "0.6"
    return "0.8"


def main():
    state = load_state()
    old_pages = state.get("pages", {})
    pages, skipped = discover()
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    if "/" not in pages or "/news/" not in pages:
        print("[abort] 首頁或最新消息頁讀取失敗，不更新", file=sys.stderr)
        return 1
    if old_pages and len(pages) < len(old_pages) * MIN_KEEP_RATIO:
        print(f"[abort] 頁面數 {len(pages)} 比上次 {len(old_pages)} 少太多，不更新", file=sys.stderr)
        return 1

    new_state, added, changed, removed = {}, [], [], []
    for path, html in sorted(pages.items()):
        sig = page_signature(html)
        prev = old_pages.get(path)
        if prev is None:
            lastmod = today
            added.append(path)
        elif prev["sig"] != sig:
            lastmod = today
            changed.append(path)
        else:
            lastmod = prev["lastmod"]
        new_state[path] = {"sig": sig, "lastmod": lastmod}
    removed = sorted(set(old_pages) - set(new_state))

    # 文章網址放後面、其他先放，並固定排序，讓輸出穩定
    order = sorted(new_state, key=lambda p: (p.startswith("/news_detail/"), p))
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for p in order:
        lines += ["  <url>",
                  f"    <loc>{escape(BASE + p)}</loc>",
                  f"    <lastmod>{new_state[p]['lastmod']}</lastmod>",
                  f"    <priority>{priority(p)}</priority>",
                  "  </url>"]
    lines.append("</urlset>")
    xml = "\n".join(lines) + "\n"

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "sitemap.xml").write_text(xml, "utf-8")
    (OUT_DIR / "index.html").write_text(
        "<!doctype html><meta charset=utf-8><title>sitemap</title>"
        "<p>運動工場官網 sitemap 自動產生處：<a href='sitemap.xml'>sitemap.xml</a></p>", "utf-8")
    state["pages"] = new_state
    watch_site_sitemaps(state, today)
    state["last_run"] = {"date": today, "total": len(new_state), "added": added,
                         "changed": changed, "removed": removed, "skipped": skipped}
    state["updated"] = today
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=1, sort_keys=True) + "\n", "utf-8")

    summary = [f"共 {len(new_state)} 個網址", f"新增 {len(added)}", f"內容變更 {len(changed)}", f"移除 {len(removed)}"]
    print("；".join(summary))
    for label, items in (("新增", added), ("變更", changed), ("移除", removed)):
        for p in items:
            print(f"  {label}: {BASE}{p}")
    summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_file:
        with open(summary_file, "a", encoding="utf-8") as f:
            f.write("### sitemap 更新結果\n" + "；".join(summary) + "\n\n")
            for label, items in (("新增", added), ("變更", changed), ("移除", removed)):
                for p in items:
                    f.write(f"- {label}：{BASE}{p}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
