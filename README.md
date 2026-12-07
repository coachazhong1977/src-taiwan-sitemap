# 運動工場官網 sitemap 自動產生器

官網（src-taiwan.com.tw）的 sitemap.xml 是伺服器上的靜態檔，不會自動更新。
這個倉庫每週一、週四（台北時間 10:00）自動讀取官網公開頁面，重新產生完整的 sitemap，發佈到 GitHub Pages。

- 腳本：`generate_sitemap.py`（只用 Python 標準庫）
- 排程：`.github/workflows/sitemap.yml`，也可在 Actions 頁面手動執行
- 狀態：`state.json` 記錄各頁面的內容簽章與 lastmod
- 安全機制：官網讀不到、或頁面數量比上次少兩成以上，就中止，不覆蓋舊檔

不含任何密碼或後台資料。
