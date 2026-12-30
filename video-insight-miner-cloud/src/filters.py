from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

from src.models import FilterCriteria, FunnelDecision, VideoMetadata


def compute_engagement_rate(
    views: int,
    likes: Optional[int],
    comments: Optional[int],
) -> Optional[float]:
    """Tính tỷ lệ tương tác (%) = (likes + comments) / views * 100.

    Trả về None nếu views <= 0 hoặc cả likes lẫn comments đều không có dữ liệu.
    """
    if views <= 0:
        return None
    if likes is None and comments is None:
        return None
    total_interactions = (likes or 0) + (comments or 0)
    return round((total_interactions / views) * 100.0, 2)


def enrich_video_metrics(video: VideoMetadata) -> VideoMetadata:
    """Tính và cập nhật engagement_rate cho VideoMetadata."""
    er = compute_engagement_rate(video.views, video.likes, video.comments)
    return video.model_copy(update={"engagement_rate": er})


def evaluate_hard_filters(
    videos: list[VideoMetadata],
    criteria: FilterCriteria,
    now: Optional[datetime] = None,
) -> tuple[list[VideoMetadata], list[FunnelDecision]]:
    """Lọc cứng và trả về (danh sách đạt chuẩn đã sắp xếp, danh sách bị loại kèm lý do)."""
    reference_now = now or datetime.now(timezone.utc)
    cutoff_dt = (
        reference_now - timedelta(days=criteria.max_age_days)
        if criteria.max_age_days > 0
        else None
    )

    passed: list[VideoMetadata] = []
    rejected: list[FunnelDecision] = []

    for raw_video in videos:
        video = enrich_video_metrics(raw_video)

        if video.views < criteria.min_views:
            rejected.append(
                FunnelDecision(
                    metadata=video,
                    status="filtered_views",
                    reason=f"Views ({video.views:,}) < Min Views ({criteria.min_views:,})",
                )
            )
            continue

        if criteria.min_engagement_rate > 0:
            if video.engagement_rate is None:
                rejected.append(
                    FunnelDecision(
                        metadata=video,
                        status="filtered_er",
                        reason="Không có dữ liệu Like/Comment để tính ER",
                    )
                )
                continue
            if video.engagement_rate < criteria.min_engagement_rate:
                rejected.append(
                    FunnelDecision(
                        metadata=video,
                        status="filtered_er",
                        reason=f"ER ({video.engagement_rate}%) < Min ER ({criteria.min_engagement_rate}%)",
                    )
                )
                continue

        if criteria.video_type == "shorts" and not video.is_short:
            rejected.append(
                FunnelDecision(
                    metadata=video,
                    status="filtered_type",
                    reason="Chỉ lấy Shorts nhưng đây là Video dài",
                )
            )
            continue
        if criteria.video_type == "long" and video.is_short:
            rejected.append(
                FunnelDecision(
                    metadata=video,
                    status="filtered_type",
                    reason="Chỉ lấy Video dài nhưng đây là Shorts",
                )
            )
            continue

        if cutoff_dt is not None:
            if video.published_at is None:
                rejected.append(
                    FunnelDecision(
                        metadata=video,
                        status="filtered_age",
                        reason=f"Chưa xác minh được ngày đăng (yêu cầu trong {criteria.max_age_days} ngày gần nhất)",
                    )
                )
                continue
            pub = video.published_at
            if pub.tzinfo is None:
                pub = pub.replace(tzinfo=timezone.utc)
            if pub < cutoff_dt:
                rejected.append(
                    FunnelDecision(
                        metadata=video,
                        status="filtered_age",
                        reason=f"Đăng ngày {pub.strftime('%Y-%m-%d')}, cũ hơn {criteria.max_age_days} ngày",
                    )
                )
                continue

        passed.append(video)

    # Ưu tiên video có engagement_rate cao, sau đó đến lượt xem cao
    passed.sort(
        key=lambda v: (
            v.engagement_rate if v.engagement_rate is not None else -1.0,
            v.views,
        ),
        reverse=True,
    )
    return passed, rejected


def apply_hard_filters(
    videos: list[VideoMetadata],
    criteria: FilterCriteria,
    now: Optional[datetime] = None,
) -> list[VideoMetadata]:
    """Wrapper giữ tương thích ngược: chỉ trả về danh sách video đạt lọc cứng."""
    passed, _ = evaluate_hard_filters(videos, criteria, now=now)
    return passed
