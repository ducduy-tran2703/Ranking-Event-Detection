"""Đo trước khi cào bù: mỗi báo phải đọc sâu bao nhiêu trang chuyên mục / bao nhiêu URL sitemap để phủ từ mốc CUTOFF.

    uv run --env-file .env --group embed python -X utf8 Cluster/backfill_probe.py --since 2026-11-28

KHÔNG sửa mã cào: dùng đúng SourceClient (robots.txt, giãn cách 2 s/4 s mỗi báo, User-Agent trung thực, dừng khi bị chặn
hoặc bị chuyển hướng) và đúng các hàm dựng URL/trích link/trích bài của crawler/ và automation/.
- Báo đọc trang chuyên mục (vnexpress, vietnamnet, tuoitre, thanhnien, baochinhphu, nhandan): với mỗi chuyên mục, nhảy
  thẳng tới trang p (1, 2, 4, 8, … rồi chia đôi), tải MỘT bài ở cuối trang để lấy ngày đăng → trang sâu nhất còn bài
  mới hơn mốc. Ước lượng số bài = độ sâu × số link mỗi trang.
- Báo đọc sitemap (dantri, qdnd): đếm URL trong cửa sổ bằng chính hàm discover() của crawler.
Bài mẫu ghi vào data/backfill/probe_tmp/ (không đụng thư mục data/ của crawler chạy thật, không nạp DB).
Kết quả: data/backfill/probe_<ngày>.json + bảng in ra.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from automation.config import SOURCES, Settings
from automation.discovery import canonical_url, discover
from automation.http import SourceBlocked, SourceClient
from automation.pipeline import Pipeline
from crawler import harvester_baochinhphu as cp
from crawler import harvester_nhandan as nd
from crawler import harvester_thanhnien as tn
from crawler import harvester_tuoitre as tt
from crawler import harvester_vietnamnet as vn
from crawler import harvester_vnexpress as vne
from crawler.ingest_baochinhphu import CATEGORIES as CP_CATEGORIES
from crawler.ingest_nhandan import CATEGORIES as ND_CATEGORIES

VN = ZoneInfo("Asia/Ho_Chi_Minh")
OUT = ROOT / "data/backfill"
MAX_PAGE = 128


def categories(source: str) -> list[tuple[object, object, str]]:
    """(key, cfg, nhãn) theo đúng cấu trúc từng báo trong crawler/: vnexpress/vietnamnet {url: nhãn},
    tuoitre/thanhnien {nhãn: zone}, baochinhphu/nhandan [dict]."""
    if source in ("vnexpress", "vietnamnet"):
        return [(url, None, label) for url, label in (vn if source == "vietnamnet" else vne).TARGET_CATEGORIES.items()]
    if source in ("tuoitre", "thanhnien"):
        return [(None, zone, label) for label, zone in (tt if source == "tuoitre" else tn).TARGET_CATEGORIES.items()]
    return [(None, c, c["category_label"]) for c in (CP_CATEGORIES if source == "baochinhphu" else ND_CATEGORIES)]


def page_urls(source: str, client: SourceClient, key, cfg, page: int) -> list[str]:
    """Link bài ở trang `page` (đánh số từ 1) của một chuyên mục — cùng cách dựng URL VÀ cùng dạng URL như
    automation/discovery.py (article_id = sha256(url), nên lệch một ký tự là thành bài khác): 4 báo
    vnexpress/vietnamnet/tuoitre/thanhnien giữ nguyên link trích được; baochinhphu/nhandan qua canonical_url."""
    if source in ("vnexpress", "vietnamnet"):
        module = vn if source == "vietnamnet" else vne
        url = module.listing_url(key, page - 1)
        return module.extract_article_urls(BeautifulSoup(client.get(url).text, "html.parser"), url)
    if source in ("tuoitre", "thanhnien"):
        module = tt if source == "tuoitre" else tn
        html = client.get(module.TIMELINE_TEMPLATE.format(zone_id=cfg, page=page)).text
        return module.extract_article_urls(BeautifulSoup(html, "html.parser")) if html.strip() else []
    if page == 1:
        soup = BeautifulSoup(client.get(cfg["category_url"]).text, "html.parser")
        urls = (cp._extract_focus_urls(soup) + cp._extract_listing_urls(soup)
                if source == "baochinhphu" else nd._extract_ssr_urls(soup))
    elif source == "baochinhphu":
        r = client.get(f"{cp.BASE_URL}/timelinelist/{cfg['zone_id']}/{page}.htm")
        urls = cp._extract_stream_item_urls(BeautifulSoup(r.text, "html.parser"))
    else:
        zone = cfg["zone_id"]
        data = client.get(f"{nd.API_BASE_URL}/api/morenews-zone-{zone}-{page}.html"
                          f"?phrase=&page_size=30&sz={zone}&st=zone").json().get("data") or {}
        urls = [urljoin(nd.BASE_URL, i["url"]) for i in data.get("contents", []) if i.get("url")]
    return list(dict.fromkeys(canonical_url(u) for u in urls))


class Prober:
    def __init__(self, source: str, cutoff: datetime, stop: threading.Event):
        self.source, self.cutoff = source, cutoff
        settings = Settings(data_dir=OUT / "probe_tmp", max_article_age_days=0, db_sink=False)
        self.client = SourceClient(source, settings, stop)
        self.pipe = Pipeline(settings, stop)
        self.requests = 0

    def published(self, url: str, category: str) -> datetime | None:
        """Ngày đăng của một bài, qua đúng bước tải + trích Silver của pipeline (ghi vào probe_tmp)."""
        key = hashlib.sha256(url.encode()).hexdigest()
        self.pipe.process_article(self.source, key, {"url": url, "category": category}, self.client)
        self.requests += 1
        silver = self.pipe.article_path("silver", self.source, key)
        if not silver.exists():
            return None
        t = datetime.fromisoformat(json.loads(silver.read_text(encoding="utf-8"))["published_at"])
        return t if t.tzinfo else t.replace(tzinfo=VN)

    def page_date(self, key, cfg, label: str, page: int) -> tuple[int, datetime | None]:
        urls = page_urls(self.source, self.client, key, cfg, page)
        self.requests += 1
        for url in reversed(urls[-3:]):                      # bài cuối trang (không phải bài ghim đầu trang)
            try:
                t = self.published(url, label)
            except SourceBlocked:
                raise
            except Exception:  # noqa: BLE001 — bài lỗi thì thử bài khác trên trang
                t = None
            if t is not None:
                return len(urls), t
        return len(urls), None

    def category(self, key, cfg, label: str) -> dict:
        """Trang sâu nhất có bài cuối trang mới hơn mốc (tìm mũ 2 rồi chia đôi)."""
        sizes, good, bad, page = [], 0, None, 1
        while page <= MAX_PAGE:
            n, t = self.page_date(key, cfg, label, page)
            if n == 0:                                       # hết dòng thời gian
                bad = page
                break
            sizes.append(n)
            if t is not None and t >= self.cutoff:
                good, page = page, page * 2
            else:
                bad = page
                break
        if bad is None:
            return {"chuyen_muc": label, "do_sau": MAX_PAGE, "cham_tran": True, "link_moi_trang": max(sizes)}
        while bad - good > 1:
            mid = (good + bad) // 2
            n, t = self.page_date(key, cfg, label, mid)
            if n and t is not None and t >= self.cutoff:
                good = mid
                sizes.append(n)
            else:
                bad = mid
        depth = good + 1                                     # trang `bad` vẫn còn một phần bài mới hơn mốc
        per = max(sizes) if sizes else 0
        return {"chuyen_muc": label, "do_sau": depth, "cham_tran": False, "link_moi_trang": per, "uoc_luong_bai": depth * per}

    def run(self) -> dict:
        t0 = time.monotonic()
        try:
            if self.source in ("dantri", "qdnd"):
                settings = Settings(data_dir=OUT / "probe_tmp", max_article_age_days=0, db_sink=False)
                urls = [u for u, _ in discover(self.source, self.client, set(), self.cutoff, settings)]
                res = {"kieu": "sitemap", "uoc_luong_bai": len(set(urls)), "chuyen_muc": []}
            else:
                cats = [self.category(k, cfg, label) for k, cfg, label in categories(self.source)]
                res = {"kieu": "trang chuyen muc", "uoc_luong_bai": sum(c.get("uoc_luong_bai", 0) for c in cats), "chuyen_muc": cats}
            res["trang_thai"] = "ok"
        except SourceBlocked as e:
            res = {"trang_thai": f"BỊ CHẶN/CHUYỂN HƯỚNG — dừng: {e}"}
        except Exception as e:  # noqa: BLE001 — một báo lỗi không dừng các báo khác
            res = {"trang_thai": f"lỗi: {type(e).__name__}: {e}"[:300]}
        res |= {"bao": self.source, "so_request_do": self.requests, "giay_do": round(time.monotonic() - t0),
                "gian_cach_giay": self.client.delay}
        return res


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--since", required=True, help="mốc đầu cửa sổ, giờ Việt Nam, YYYY-MM-DD")
    ap.add_argument("--sources", nargs="*", default=list(SOURCES))
    a = ap.parse_args(argv)
    cutoff = datetime.fromisoformat(a.since).replace(tzinfo=VN)
    OUT.mkdir(parents=True, exist_ok=True)
    stop = threading.Event()
    with ThreadPoolExecutor(max_workers=len(a.sources)) as ex:
        results = list(ex.map(lambda s: Prober(s, cutoff, stop).run(), a.sources))
    path = OUT / f"probe_{datetime.now(VN):%Y-%m-%d_%H%M}.json"
    path.write_text(json.dumps({"since": a.since, "ket_qua": results}, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    total_req = 0
    print(f"Mốc: {a.since} (giờ VN). Kết quả: {path}")
    for r in results:
        est = r.get("uoc_luong_bai", 0)
        pages = sum(c.get("do_sau", 0) for c in r.get("chuyen_muc", []))
        req = est + pages + (12 if r.get("kieu") == "sitemap" else 0)
        total_req = max(total_req, req * r["gian_cach_giay"])
        tran = [c["chuyen_muc"] for c in r.get("chuyen_muc", []) if c.get("cham_tran")]
        print(f"{r['bao']:12s} {r['trang_thai'][:60]:60s} ~{est:6d} bài | {pages:4d} trang | cào bù ~{req * r['gian_cach_giay'] / 3600:.1f} giờ"
              f" | đo: {r['so_request_do']} req, {r['giay_do']} s" + (f" | CHẠM TRẦN {MAX_PAGE} trang: {tran}" if tran else ""))
    print(f"Chạy song song 8 báo → thời gian cào bù ≈ báo chậm nhất ≈ {total_req / 3600:.1f} giờ")


if __name__ == "__main__":
    main()
