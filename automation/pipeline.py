import json
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime, timedelta, timezone
from importlib import import_module
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

from crawler import harvester_dantri as dt
from crawler.common_utils import compute_article_id
from eventrank.ingest.images import extract_page_images
from process_data.clean_record import clean_record

from .db_sink import import_pending
from .discovery import discover
from .http import CrawlStopped, SourceBlocked, SourceClient
from .state import SourceState, now_iso
from .storage import read_json, write_json, write_text

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")


def article_images(source, bronze):
    """Ảnh thân bài dạng list dict (trường Silver tuỳ chọn `images`); None khi tách ảnh lỗi.
    Lỗi tách ảnh không bao giờ được làm hỏng việc cào bài."""
    try:
        return [image.as_dict() for image in extract_page_images(source, bronze.get("raw_html") or "",
                                                                 bronze.get("url"))]
    except Exception:  # noqa: BLE001
        return None


def vn_time(value):
    at = datetime.fromisoformat(value)
    return at if at.tzinfo else at.replace(tzinfo=VN_TZ)


class Pipeline:
    def __init__(self, settings, stop):
        self.settings = settings
        self.root = settings.data_dir
        self.stop = stop
        self.floors = {}                             # source → oldest accepted published time while catching up

    def article_path(self, stage, source, key):
        return self.root / stage / source / f"{key}.json"

    def catching_up(self, state):
        """The last complete listing walk is older than `catch_up_days`: the crawler was off (or failing) for a long time.
        So is a source that already has articles but never completed a walk (articles came from a one-off backfill)."""
        last = state.value["last_discovery"]
        if not last:
            return any(e["status"] == "clean" for e in state.articles.values())
        return datetime.now(timezone.utc) - datetime.fromisoformat(last) > timedelta(days=self.settings.catch_up_days)

    def oldest_accepted(self, source):
        max_days = self.settings.max_article_age_days
        limits = [self.floors[source]] if source in self.floors else []
        if max_days:
            limits.append(datetime.now(timezone.utc) - timedelta(days=max_days))
        return max(limits, default=None)

    def too_old(self, published_at, source=None):
        """Listing pages keep pinned items for months; they are not news arriving now."""
        oldest = self.oldest_accepted(source)
        return oldest is not None and vn_time(published_at) < oldest

    def drop_stale_queue(self, source, state):
        """A URL queued before the oldest accepted time was published even earlier: reject it without fetching the page.
        Otherwise the thousands of URLs left by an interrupted long walk would be fetched before any new article."""
        oldest = self.oldest_accepted(source)
        stale = [entry for entry in state.articles.values() if oldest is not None
                 and entry["status"] in ("pending", "failed") and datetime.fromisoformat(entry["updated_at"]) < oldest]
        for entry in stale:
            entry.update(status="rejected", last_error="older_than_max_age")
        if stale:
            state.save()
        return len(stale)

    def published_at(self, source, url, category, client):
        """Published time of a listed article, or None. A page fetched here is kept as Bronze, so processing the article later
        costs no second request."""
        key = compute_article_id(url)
        path = self.article_path("silver", source, key)
        try:
            if not path.exists():
                self.process_article(source, key, {"url": url, "category": category}, client)
            return vn_time(read_json(path)["published_at"])
        except (SourceBlocked, CrawlStopped):
            raise
        except Exception:  # noqa: BLE001 - unknown date; the article itself is retried by the normal processing
            return None

    def process_article(self, source, key, entry, client):
        """Each task owns a distinct ID. Atomic canonical files make replay safe."""
        client.check()
        clean_path = self.article_path("clean_silver", source, key)
        if clean_path.exists():
            return "clean", None
        bronze_path = self.article_path("bronze", source, key)
        bronze = read_json(bronze_path)
        if bronze is None:
            response = client.get(entry["url"])
            soup = BeautifulSoup(response.text, "html.parser")
            ingestor = import_module(f"crawler.ingest_{source}")
            if source in ("tuoitre", "thanhnien", "vietnamnet", "vnexpress"):
                content = ingestor.extract_raw_html(soup)
            elif source == "dantri":
                content = ingestor._extract_content_container(soup)
            else:
                content = soup.select_one(ingestor.ARTICLE_CONTENT_SELECTOR)
            if content is None:
                raise ValueError("Article content selector not found")
            bronze = {"url": entry["url"], "raw_html": str(content),
                      "category": entry["category"], "crawled_at": now_iso()}
            if source == "dantri" and dt._extract_first_slug(entry["url"]) == "thoi-su":
                match = dt._GG_CAT_LIST_RE.search(response.text)
                if match is None:
                    raise ValueError("Cannot classify thoi-su: ggCatList missing")
                bronze["is_chinh_tri"] = match.group(1).strip() == dt.CHINH_TRI_GGCATLIST_VALUE
            write_json(bronze_path, bronze)
        if bronze.get("is_chinh_tri") is False:
            return "rejected", "not_target_category"
        transformer = import_module(f"crawler.silver_transformer_{source}")
        silver = transformer.transform_record(bronze)
        if silver is None:
            return "rejected", "silver_extraction_failed_or_unsupported_type"
        # Use one spelling across all sources without altering legacy scripts.
        if silver["category"].casefold() == "khoa học - công nghệ":
            silver["category"] = "Khoa học - Công nghệ"
        images = article_images(source, bronze)
        if images is not None:
            silver["images"] = images
        write_json(self.article_path("silver", source, key), silver)
        if self.too_old(silver["published_at"], source):
            return "rejected", "older_than_max_age"
        cleaned, reason = clean_record(silver)
        if cleaned is None:
            return "rejected", reason
        write_json(clean_path, cleaned)
        return "clean", None

    def run_source(self, source, job_id, report, retry_failed=False, import_now=True):
        state = SourceState(self.root, source)
        stats = {"status": "running", "phase": "discovery", "discovered": 0,
                 "processed": 0, "clean": 0, "rejected": 0, "failed": 0,
                 "errors": []}
        touched = []
        try:
            report(dict(stats))
            # A job killed before `finally` leaves clean articles that no export holds, and later
            # jobs skip them. Re-export those here. Tracking starts with this field, so entries from
            # before it are never re-exported automatically (that backfill is a separate decision).
            if "export_tracking_since" not in state.value:
                state.value["export_tracking_since"] = now_iso()
                state.save()
            tracking_since = datetime.fromisoformat(state.value["export_tracking_since"])
            touched.extend(key for key, entry in state.articles.items()
                           if entry["status"] == "clean" and "exported_job" not in entry
                           and datetime.fromisoformat(entry["updated_at"]) >= tracking_since)
            if retry_failed:
                for entry in state.articles.values():
                    if entry["status"] == "failed":
                        entry.update(status="pending", attempts=0)
                state.save()
            wait_seconds = self.settings.block_retry_seconds
            # Snapshot before any walk: URLs queued by a walk that was blocked halfway must not count as known when the walk
            # restarts, or it would stop at them and miss the pages below.
            known = {entry["url"] for entry in state.articles.values()}
            catch_up = self.catching_up(state)
            if catch_up:
                self.floors[source] = datetime.now(timezone.utc) - timedelta(days=self.settings.catch_up_days)
            stats["stale_dropped"] = self.drop_stale_queue(source, state)
            discovered = False                       # one listing walk per job, unless the block came during it
            for final in (False, True):
                client = SourceClient(source, self.settings, self.stop)
                try:
                    if not discovered:
                        discovery_complete = self._discover(source, client, state, known, stats, report, catch_up)
                        discovered = True
                    self._process(source, client, state, stats, touched, report)
                    break
                except SourceBlocked as exc:
                    if final or not exc.retry or not wait_seconds or (exc.retry_after or 0) > wait_seconds:
                        raise
                    stats["errors"].append(f"blocked, retrying in {wait_seconds:g} s: {exc}")
                    stats.update(phase="waiting_retry", retry_at=(
                        datetime.now(timezone.utc) + timedelta(seconds=wait_seconds)).isoformat())
                    report(dict(stats))
                finally:
                    client.close()
                if self.stop.wait(wait_seconds):
                    raise CrawlStopped("Application is shutting down")
            exhausted = sum(e["status"] == "failed" and e["attempts"] >= self.settings.max_article_attempts
                            for e in state.articles.values())
            stats["exhausted"] = exhausted
            stats["status"] = ("completed" if discovery_complete and not stats["failed"] and not exhausted
                               else "partial")
        except SourceBlocked as exc:
            stats["status"] = "blocked"
            stats["errors"].append(str(exc))
        except CrawlStopped as exc:
            stats["status"] = "interrupted"
            stats["errors"].append(str(exc))
        except Exception as exc:
            stats["status"] = "failed"
            stats["errors"].append(f"{type(exc).__name__}: {exc}")
        finally:
            # Canonical article files survive even if a crash interrupts exports.
            # Export is replaced atomically and contains each touched ID once.
            for stage in ("bronze", "silver", "clean_silver"):
                records = [read_json(self.article_path(stage, source, key)) for key in dict.fromkeys(touched)]
                text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records if r is not None)
                write_text(self.root / "jobs" / job_id / stage / f"{source}.jsonl", text)
            for key in dict.fromkeys(touched):
                if state.articles[key]["status"] == "clean":
                    state.articles[key]["exported_job"] = job_id
            state.save()
            rejects = [{"article_id": key, "source": source, "url": state.articles[key]["url"],
                        "reason": state.articles[key].get("last_error")}
                       for key in dict.fromkeys(touched) if state.articles[key]["status"] == "rejected"]
            write_text(self.root / "jobs" / job_id / "rejects" / f"{source}.jsonl",
                       "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rejects))
            if import_now:
                self.import_to_db(source, stats)
            stats["phase"] = "finished"
            report(dict(stats))
        return stats

    def import_to_db(self, source, stats):
        if self.settings.db_sink:
            # A database outage must not fail the crawl: exports stay pending for the next job.
            try:
                stats["db"] = import_pending(self.root, source)
            except Exception as exc:
                stats["db"] = {"error": f"{type(exc).__name__}: {exc}"}
                stats["errors"].append(f"db_sink: {type(exc).__name__}: {exc}")

    def _discover(self, source, client, state, known, stats, report, catch_up=False):
        """Walk the listings and queue every new URL. Returns False when the walk was cut short by an error."""
        start = datetime.now(timezone.utc)
        last = state.value["last_discovery"]
        since = (datetime.fromisoformat(last) - timedelta(hours=self.settings.overlap_hours)
                 if last else start - timedelta(hours=self.settings.initial_lookback_hours))
        # Sitemap calendar names and URL timestamps use Vietnamese time.
        floor = start - timedelta(days=self.settings.catch_up_days)
        since = (floor if catch_up else max(since, floor)).astimezone(VN_TZ)
        stats["discovery_mode"] = ("catch_up" if catch_up else "bootstrap_recent_pages" if not known and source in ("baochinhphu", "nhandan", "tuoitre", "thanhnien", "vietnamnet", "vnexpress")
                                   else "incremental")
        discovery_complete = False

        def reached(urls, category):
            # Two articles, because a page can end with one old pinned item.
            times = [self.published_at(source, url, category, client) for url in urls[-2:]]
            return bool(times) and all(at is not None and at < since for at in times)

        try:
            for url, category in discover(source, client, known, since, self.settings, *([reached] if catch_up else [])):
                before = len(state.articles)
                state.add(url, category)
                stats["discovered"] += len(state.articles) - before
                if stats["discovered"] and stats["discovered"] % 20 == 0:
                    report(dict(stats))
            state.value["last_discovery"] = start.isoformat()
            state.save()
            discovery_complete = True
        except (SourceBlocked, CrawlStopped):
            raise
        except Exception as exc:
            stats["errors"].append(f"discovery: {type(exc).__name__}: {exc}")
        return discovery_complete

    def _process(self, source, client, state, stats, touched, report):
        """Fetch and clean every queued URL. Raises SourceBlocked/CrawlStopped after the running workers finish."""
        stats["phase"] = "processing"
        report(dict(stats))
        candidates = iter((key, dict(entry)) for key, entry in state.articles.items()
                          if entry["status"] in ("pending", "failed")
                          and entry["attempts"] < self.settings.max_article_attempts)
        with ThreadPoolExecutor(max_workers=self.settings.workers_per_source,
                                thread_name_prefix=source) as pool:
            pending = {}

            def fill():
                while len(pending) < self.settings.workers_per_source:
                    client.check()
                    item = next(candidates, None)
                    if item is None:
                        break
                    key, entry = item
                    pending[pool.submit(self.process_article, source, key, entry, client)] = key

            halted = None
            fill()
            while pending:
                done, _ = wait(pending, return_when=FIRST_COMPLETED)
                for future in done:
                    key = pending.pop(future)
                    entry = state.articles[key]
                    try:
                        status, reason = future.result()
                        entry.update(status=status, last_error=reason, updated_at=now_iso())
                        stats[status] += 1
                        touched.append(key)
                    except (SourceBlocked, CrawlStopped) as exc:
                        halted = halted or exc
                        # This page itself redirects (moved or removed): count it against the page, or every later job
                        # would stop here again.
                        if getattr(exc, "redirect_url", None) == entry["url"]:
                            entry.update(status="failed", attempts=entry["attempts"] + 1, last_error=str(exc),
                                         updated_at=now_iso())
                            stats["failed"] += 1
                            touched.append(key)
                    except Exception as exc:
                        entry.update(status="failed", attempts=entry["attempts"] + 1,
                                     last_error=f"{type(exc).__name__}: {exc}", updated_at=now_iso())
                        stats["failed"] += 1
                        if len(stats["errors"]) < 20:
                            stats["errors"].append(f"{entry['url']}: {entry['last_error']}")
                        touched.append(key)
                    state.save()
                    stats["processed"] += 1
                    report(dict(stats))
                if not halted:
                    try:
                        fill()
                    except (SourceBlocked, CrawlStopped) as exc:
                        halted = exc
            if halted:
                raise halted

    def run(self, job, report, retry_failed=False):
        # The worker assigns articles in published order within one batch. Days of articles arriving one source at a time
        # would break that order (-0.013 B-Cubed F1, experiments/clustering_selection/restart.py), so a catch-up reaches the
        # database only when every source is done.
        hold = self.settings.db_sink and any(self.catching_up(SourceState(self.root, s)) for s in job["sources"])
        with ThreadPoolExecutor(max_workers=len(job["sources"]), thread_name_prefix="source") as pool:
            futures = {pool.submit(self.run_source, source, job["id"],
                                   lambda value, s=source: report(s, value), retry_failed, not hold): source
                       for source in job["sources"]}
            results = {}
            for future, source in futures.items():
                try:
                    results[source] = future.result()
                except Exception as exc:
                    results[source] = {"status": "failed", "errors": [str(exc)]}
                    report(source, results[source])
        if hold:
            for source, stats in results.items():
                self.import_to_db(source, stats)
                report(source, stats)
        return results
