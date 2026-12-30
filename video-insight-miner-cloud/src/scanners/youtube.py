from __future__ import annotations

import logging
import re
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import requests

from src.filters import enrich_video_metrics
from src.models import FilterCriteria, VideoMetadata
from src.scanners.base import BasePlatformScanner, ScanProgressCallback

logger = logging.getLogger(__name__)

HASHTAG_RE = re.compile(r"#[\w\u00C0-\u024F\u1E00-\u1EFF]+", re.UNICODE)
SINGLE_HASHTAG_RE = re.compile(r"^#([\w\u00C0-\u024F\u1E00-\u1EFF]+)$", re.UNICODE)
ISO_DURATION_RE = re.compile(
    r"^PT(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?(?:(?P<seconds>\d+)S)?$"
)


def extract_hashtags(text: str) -> list[str]:
    """Trích xuất danh sách hashtag duy nhất (giữ nguyên thứ tự) từ tiêu đề/mô tả."""
    seen: set[str] = set()
    result: list[str] = []
    for match in HASHTAG_RE.findall(text or ""):
        lower = match.lower()
        if lower not in seen:
            seen.add(lower)
            result.append(match)
    return result


def parse_iso8601_duration(duration_str: str) -> Optional[int]:
    """Chuyển đổi thời lượng ISO 8601 của YouTube API (vd: PT1M25S) sang số giây."""
    if not duration_str:
        return None
    match = ISO_DURATION_RE.match(duration_str.strip())
    if not match:
        return None
    hours = int(match.group("hours") or 0)
    minutes = int(match.group("minutes") or 0)
    seconds = int(match.group("seconds") or 0)
    return hours * 3600 + minutes * 60 + seconds


def _youtube_search_sp_for_age(max_age_days: int) -> Optional[str]:
    """Ánh xạ số ngày tối đa sang tham số lọc ngày đăng (sp) chính thức của YouTube Search."""
    if max_age_days <= 0:
        return None
    if max_age_days <= 1:
        return "EgIIAg%253D%253D"  # Last 24 hours
    if max_age_days <= 7:
        return "EgIIAw%253D%253D"  # This week
    if max_age_days <= 31:
        return "EgIIBA%253D%253D"  # This month
    if max_age_days <= 366:
        return "EgIIBQ%253D%253D"  # This year
    return None


def _build_api_query_slices(
    max_results: int,
    criteria: Optional[FilterCriteria],
    now: Optional[datetime] = None,
) -> list[dict[str, Any]]:
    """Tạo danh sách các lát truy vấn (order + khung thời gian) để vượt trần ~500 video/query."""
    ref_now = now or datetime.now(timezone.utc)
    max_age = criteria.max_age_days if criteria else 0
    video_type = criteria.video_type if criteria else "all"

    base_extra: dict[str, Any] = {}
    if video_type == "shorts":
        # YouTube API videoDuration='short' lọc video dưới 4 phút (phù hợp Shorts <= 3 phút)
        base_extra["videoDuration"] = "short"

    def _iso(dt: datetime) -> str:
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    if max_results <= 50:
        params: dict[str, Any] = {"order": "relevance", **base_extra}
        if max_age > 0:
            params["publishedAfter"] = _iso(ref_now - timedelta(days=max_age))
        return [params]

    slices: list[dict[str, Any]] = []
    # Lát 1 & 2: Toàn dải thời gian với relevance & viewCount
    for order in ("relevance", "viewCount"):
        p: dict[str, Any] = {"order": order, **base_extra}
        if max_age > 0:
            p["publishedAfter"] = _iso(ref_now - timedelta(days=max_age))
        slices.append(p)

    # Nếu cần > 300 video, chia thêm lát theo khung thời gian để gom vượt mốc 500 -> 1.000
    if max_results > 300:
        window_days = max_age if max_age > 0 else 730
        boundaries = [0, 14, 45, 120, 240, 365, 730]
        filtered_bounds = [b for b in boundaries if b < window_days] + [window_days]
        for i in range(len(filtered_bounds) - 1):
            newer_days = filtered_bounds[i]
            older_days = filtered_bounds[i + 1]
            p_slice: dict[str, Any] = {
                "order": "viewCount",
                "publishedAfter": _iso(ref_now - timedelta(days=older_days)),
                **base_extra,
            }
            if newer_days > 0:
                p_slice["publishedBefore"] = _iso(ref_now - timedelta(days=newer_days))
            slices.append(p_slice)

        # Thêm lát mới nhất theo ngày đăng
        p_date: dict[str, Any] = {"order": "date", **base_extra}
        if max_age > 0:
            p_date["publishedAfter"] = _iso(ref_now - timedelta(days=max_age))
        slices.append(p_date)

    return slices


class YouTubeScanner(BasePlatformScanner):
    """Scanner cho YouTube (Shorts & Video dài), hỗ trợ quét quy mô lớn tới 1.000 video.

    - Có `youtube_api_key`: YouTube Data API v3 phân trang + chia lát thời gian + batch videos.list (tối đa 1.000 video).
    - Không có key: `yt-dlp` 2 pha (Pha 1 quét phẳng siêu nhanh -> lọc sơ bộ Views/Loại -> Pha 2 tải chi tiết Top ứng viên).
    """

    platform_name = "youtube"

    def __init__(self, youtube_api_key: Optional[str] = None) -> None:
        self.youtube_api_key = (youtube_api_key or "").strip() or None

    def search_by_hashtag(
        self,
        query: str,
        max_results: int = 30,
        criteria: Optional[FilterCriteria] = None,
        progress_callback: Optional[ScanProgressCallback] = None,
    ) -> list[VideoMetadata]:
        clean_query = query.strip()
        if not clean_query:
            return []

        if self.youtube_api_key:
            return self._search_via_api(clean_query, max_results, criteria, progress_callback)
        return self._search_via_ytdlp_two_phase(
            clean_query, max_results, criteria, progress_callback
        )

    # ------------------------------------------------------------------
    # Mode 1: YouTube Data API v3 (Paginated + Time-Sliced up to 1,000)
    # ------------------------------------------------------------------
    def _search_via_api(
        self,
        query: str,
        max_results: int,
        criteria: Optional[FilterCriteria],
        progress_callback: Optional[ScanProgressCallback],
    ) -> list[VideoMetadata]:
        target_count = min(max(max_results, 1), 1000)
        slices = _build_api_query_slices(target_count, criteria)

        ordered_ids: list[str] = []
        seen_ids: set[str] = set()

        for slice_idx, slice_params in enumerate(slices, start=1):
            if len(ordered_ids) >= target_count:
                break

            page_token: Optional[str] = None
            # Giới hạn tối đa 6 trang/lát (300 ID/lát) để tránh đốt quota vô ích
            max_pages = 10 if len(slices) == 1 else 6
            for _ in range(max_pages):
                if len(ordered_ids) >= target_count:
                    break

                remaining = target_count - len(ordered_ids)
                req_params: dict[str, Any] = {
                    "part": "id",
                    "q": query,
                    "type": "video",
                    "maxResults": min(50, max(remaining, 10)),
                    "key": self.youtube_api_key,
                    **slice_params,
                }
                if page_token:
                    req_params["pageToken"] = page_token

                resp = requests.get(
                    "https://www.googleapis.com/youtube/v3/search",
                    params=req_params,
                    timeout=20,
                )
                resp.raise_for_status()
                data = resp.json()

                added_this_page = 0
                for item in data.get("items", []):
                    vid = item.get("id", {}).get("videoId")
                    if vid and vid not in seen_ids:
                        seen_ids.add(vid)
                        ordered_ids.append(vid)
                        added_this_page += 1
                        if len(ordered_ids) >= target_count:
                            break

                if progress_callback:
                    progress_callback(
                        len(ordered_ids),
                        target_count,
                        f"YouTube API: đã gom {len(ordered_ids)}/{target_count} video (lát {slice_idx}/{len(slices)})...",
                    )

                page_token = data.get("nextPageToken")
                if not page_token or added_this_page == 0:
                    break

        if not ordered_ids:
            return []

        return self._hydrate_via_api(ordered_ids, progress_callback)

    def _hydrate_via_api(
        self,
        video_ids: list[str],
        progress_callback: Optional[ScanProgressCallback],
    ) -> list[VideoMetadata]:
        """Lấy full metadata bằng videos.list theo batch 50 ID (chỉ tốn 1 unit/batch)."""
        results: list[VideoMetadata] = []
        total = len(video_ids)

        for start in range(0, total, 50):
            batch = video_ids[start : start + 50]
            resp = requests.get(
                "https://www.googleapis.com/youtube/v3/videos",
                params={
                    "part": "snippet,statistics,contentDetails",
                    "id": ",".join(batch),
                    "key": self.youtube_api_key,
                },
                timeout=20,
            )
            resp.raise_for_status()
            data = resp.json()

            for item in data.get("items", []):
                vid = item.get("id", "")
                snippet = item.get("snippet", {})
                stats = item.get("statistics", {})
                content = item.get("contentDetails", {})

                title = snippet.get("title", "")
                description = snippet.get("description", "")
                duration_sec = parse_iso8601_duration(content.get("duration", ""))
                is_short = duration_sec is not None and duration_sec <= 60
                url = (
                    f"https://www.youtube.com/shorts/{vid}"
                    if is_short
                    else f"https://www.youtube.com/watch?v={vid}"
                )

                published_at: Optional[datetime] = None
                raw_pub = snippet.get("publishedAt")
                if raw_pub:
                    try:
                        published_at = datetime.fromisoformat(raw_pub.replace("Z", "+00:00"))
                    except ValueError:
                        published_at = None

                thumbs = snippet.get("thumbnails", {})
                thumbnail_url = (
                    thumbs.get("high", {}).get("url")
                    or thumbs.get("medium", {}).get("url")
                    or thumbs.get("default", {}).get("url")
                )

                views = int(stats.get("viewCount", 0) or 0)
                likes = int(stats["likeCount"]) if "likeCount" in stats else None
                comments = int(stats["commentCount"]) if "commentCount" in stats else None

                meta = VideoMetadata(
                    platform=self.platform_name,
                    video_id=vid,
                    url=url,
                    title=title,
                    channel=snippet.get("channelTitle", ""),
                    description=description,
                    hashtags=extract_hashtags(f"{title} {description}"),
                    views=views,
                    likes=likes,
                    comments=comments,
                    duration_sec=duration_sec,
                    published_at=published_at,
                    thumbnail_url=thumbnail_url,
                    is_short=is_short,
                )
                results.append(enrich_video_metrics(meta))

            if progress_callback:
                progress_callback(
                    min(start + len(batch), total),
                    total,
                    f"YouTube API: đã tải thông số chi tiết {min(start + len(batch), total)}/{total} video...",
                )

        return results

    # ------------------------------------------------------------------
    # Mode 2: yt-dlp 2-Phase Fast Scan (No API Key required)
    # ------------------------------------------------------------------
    def _search_via_ytdlp_two_phase(
        self,
        query: str,
        max_results: int,
        criteria: Optional[FilterCriteria],
        progress_callback: Optional[ScanProgressCallback],
    ) -> list[VideoMetadata]:
        import yt_dlp

        target_count = min(max(max_results, 1), 300)
        flat_opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "ignoreerrors": True,
            "extract_flat": "in_playlist",
            "playlistend": target_count,
            "socket_timeout": 20,
        }

        sources: list[str] = []
        max_age_days = criteria.max_age_days if criteria else 0
        sp_param = _youtube_search_sp_for_age(max_age_days)
        encoded_q = urllib.parse.quote_plus(query)

        if sp_param:
            # Ưu tiên tuyệt đối URL YouTube Search có lọc ngày đăng native (sp=...)
            sources.append(f"https://www.youtube.com/results?search_query={encoded_q}&sp={sp_param}")
            # Bổ sung thêm sắp xếp theo ngày đăng mới nhất để bắt thêm video mới
            if max_age_days <= 31:
                sources.append(f"https://www.youtube.com/results?search_query={encoded_q}&sp=CAI%253D")
        else:
            tag_match = SINGLE_HASHTAG_RE.match(query)
            video_type = criteria.video_type if criteria else "all"
            if tag_match:
                tag = tag_match.group(1)
                if video_type == "shorts":
                    sources.append(f"https://www.youtube.com/hashtag/{tag}/shorts")
                elif video_type == "long":
                    sources.append(f"https://www.youtube.com/hashtag/{tag}/videos")
                else:
                    sources.append(f"https://www.youtube.com/hashtag/{tag}/videos")
                    sources.append(f"https://www.youtube.com/hashtag/{tag}/shorts")
            sources.append(f"ytsearch{target_count}:{query}")

        video_type = criteria.video_type if criteria else "all"

        flat_videos: list[VideoMetadata] = []
        seen_ids: set[str] = set()

        with yt_dlp.YoutubeDL(flat_opts) as ydl:
            for src_idx, source_url in enumerate(sources, start=1):
                if len(flat_videos) >= target_count:
                    break
                if progress_callback:
                    progress_callback(
                        len(flat_videos),
                        target_count,
                        f"Pha 1 (yt-dlp): đang quét nhanh nguồn {src_idx}/{len(sources)}...",
                    )
                try:
                    info = ydl.extract_info(source_url, download=False)
                except Exception as exc:
                    logger.warning("Bỏ qua nguồn %s do lỗi: %s", source_url, exc)
                    continue

                if not info:
                    continue

                for entry in info.get("entries") or []:
                    if not entry or not entry.get("id"):
                        continue
                    vid = str(entry["id"])
                    if vid in seen_ids:
                        continue
                    seen_ids.add(vid)

                    title = entry.get("title") or ""
                    duration_raw = entry.get("duration")
                    duration_sec = int(duration_raw) if duration_raw is not None else None
                    raw_url = entry.get("url") or entry.get("webpage_url") or ""
                    if raw_url.startswith("http"):
                        url = raw_url
                    elif "/shorts/" in source_url:
                        url = f"https://www.youtube.com/shorts/{vid}"
                    else:
                        url = f"https://www.youtube.com/watch?v={vid}"

                    is_short = (
                        "/shorts/" in url
                        or "/shorts" in source_url
                        or (duration_sec is not None and duration_sec <= 60)
                    )
                    views = int(entry.get("view_count") or 0)

                    flat_videos.append(
                        VideoMetadata(
                            platform=self.platform_name,
                            video_id=vid,
                            url=url,
                            title=title,
                            channel=entry.get("channel") or entry.get("uploader") or "",
                            description=entry.get("description") or "",
                            hashtags=extract_hashtags(title),
                            views=views,
                            duration_sec=duration_sec,
                            is_short=is_short,
                        )
                    )
                    if len(flat_videos) >= target_count:
                        break

        if not flat_videos:
            return []

        # Lọc sơ bộ theo Views & Loại video để chọn ứng viên xứng đáng tải chi tiết ở Pha 2
        min_views = criteria.min_views if criteria else 0
        max_to_analyze = criteria.max_videos_to_analyze if criteria else 5
        hydrate_budget = min(len(flat_videos), max(25, max_to_analyze * 4))

        eligible_for_hydrate = [
            v
            for v in flat_videos
            if (v.views >= min_views or v.views == 0)
            and (
                video_type == "all"
                or (video_type == "shorts" and v.is_short)
                or (video_type == "long" and not v.is_short)
            )
        ]
        eligible_for_hydrate.sort(key=lambda v: v.views, reverse=True)
        to_hydrate = eligible_for_hydrate[:hydrate_budget]
        hydrate_ids = {v.video_id for v in to_hydrate}

        if progress_callback:
            progress_callback(
                0,
                len(to_hydrate),
                f"Pha 2 (yt-dlp): đang tải chi tiết Likes/Comments cho Top {len(to_hydrate)}/{len(flat_videos)} ứng viên...",
            )

        hydrated_map: dict[str, VideoMetadata] = {}

        def _fetch_single(vid_meta: VideoMetadata) -> VideoMetadata:
            detail_opts: dict[str, Any] = {
                "quiet": True,
                "no_warnings": True,
                "skip_download": True,
                "ignoreerrors": True,
                "socket_timeout": 15,
            }
            try:
                with yt_dlp.YoutubeDL(detail_opts) as detail_ydl:
                    entry = detail_ydl.extract_info(vid_meta.url, download=False)
                if not entry:
                    return vid_meta

                title = entry.get("title") or vid_meta.title
                description = entry.get("description") or ""
                duration_raw = entry.get("duration")
                duration_sec = (
                    int(duration_raw) if duration_raw is not None else vid_meta.duration_sec
                )
                webpage_url = entry.get("webpage_url") or vid_meta.url
                is_short = (
                    "/shorts/" in webpage_url
                    or vid_meta.is_short
                    or (duration_sec is not None and duration_sec <= 60)
                )

                published_at: Optional[datetime] = None
                upload_date = entry.get("upload_date")
                if upload_date and len(str(upload_date)) == 8:
                    try:
                        published_at = datetime.strptime(str(upload_date), "%Y%m%d").replace(
                            tzinfo=timezone.utc
                        )
                    except ValueError:
                        published_at = None
                if published_at is None:
                    ts = entry.get("timestamp") or entry.get("release_timestamp")
                    if ts is not None:
                        try:
                            published_at = datetime.fromtimestamp(int(ts), tz=timezone.utc)
                        except (ValueError, TypeError, OSError):
                            published_at = None

                views = int(entry.get("view_count") or vid_meta.views or 0)
                likes = (
                    int(entry["like_count"]) if entry.get("like_count") is not None else None
                )
                comments = (
                    int(entry["comment_count"])
                    if entry.get("comment_count") is not None
                    else None
                )

                return enrich_video_metrics(
                    VideoMetadata(
                        platform=self.platform_name,
                        video_id=vid_meta.video_id,
                        url=webpage_url,
                        title=title,
                        channel=entry.get("channel") or entry.get("uploader") or vid_meta.channel,
                        description=description,
                        hashtags=extract_hashtags(f"{title} {description}"),
                        views=views,
                        likes=likes,
                        comments=comments,
                        duration_sec=duration_sec,
                        published_at=published_at,
                        thumbnail_url=entry.get("thumbnail"),
                        is_short=is_short,
                    )
                )
            except Exception:
                return vid_meta

        completed = 0
        with ThreadPoolExecutor(max_workers=4) as executor:
            futures = [executor.submit(_fetch_single, v) for v in to_hydrate]
            for fut in as_completed(futures):
                meta = fut.result()
                hydrated_map[meta.video_id] = meta
                completed += 1
                if progress_callback:
                    progress_callback(
                        completed,
                        len(to_hydrate),
                        f"Pha 2 (yt-dlp): đã tải chi tiết {completed}/{len(to_hydrate)} ứng viên...",
                    )

        # Trả về toàn bộ danh sách đã quét (các ứng viên top đã có đủ Likes/Comments, phần còn lại giữ nguyên để hiển thị trong phễu)
        final_list: list[VideoMetadata] = []
        for v in flat_videos:
            if v.video_id in hydrate_ids and v.video_id in hydrated_map:
                final_list.append(hydrated_map[v.video_id])
            else:
                final_list.append(enrich_video_metrics(v))
        return final_list
