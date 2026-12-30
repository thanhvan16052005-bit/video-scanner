from datetime import datetime, timedelta, timezone

from src.filters import apply_hard_filters, compute_engagement_rate, evaluate_hard_filters
from src.models import FilterCriteria, VideoMetadata
from src.scanners.youtube import (
    _build_api_query_slices,
    _youtube_search_sp_for_age,
    extract_hashtags,
    parse_iso8601_duration,
)


def test_compute_engagement_rate():
    assert compute_engagement_rate(1000, 40, 10) == 5.0
    assert compute_engagement_rate(0, 10, 5) is None
    assert compute_engagement_rate(500, None, None) is None
    assert compute_engagement_rate(500, 25, None) == 5.0


def test_apply_hard_filters_and_sorting():
    now = datetime(2026, 12, 30, tzinfo=timezone.utc)
    videos = [
        VideoMetadata(
            video_id="v1",
            url="https://youtube.com/shorts/v1",
            title="Short viral",
            views=10000,
            likes=800,
            comments=200,
            duration_sec=45,
            is_short=True,
            published_at=now - timedelta(days=5),
        ),
        VideoMetadata(
            video_id="v2",
            url="https://youtube.com/shorts/v2",
            title="Short low views",
            views=200,
            likes=50,
            comments=10,
            duration_sec=30,
            is_short=True,
            published_at=now - timedelta(days=2),
        ),
        VideoMetadata(
            video_id="v3",
            url="https://youtube.com/watch?v=v3",
            title="Long video high views",
            views=50000,
            likes=1000,
            comments=500,
            duration_sec=420,
            is_short=False,
            published_at=now - timedelta(days=10),
        ),
        VideoMetadata(
            video_id="v4",
            url="https://youtube.com/shorts/v4",
            title="Old short",
            views=20000,
            likes=2000,
            comments=100,
            duration_sec=40,
            is_short=True,
            published_at=now - timedelta(days=400),
        ),
    ]

    criteria = FilterCriteria(
        min_views=1000,
        min_engagement_rate=2.0,
        max_age_days=180,
        video_type="all",
    )
    filtered = apply_hard_filters(videos, criteria, now=now)
    assert [v.video_id for v in filtered] == ["v1", "v3"]
    assert filtered[0].engagement_rate == 10.0
    assert filtered[1].engagement_rate == 3.0

    shorts_only = apply_hard_filters(
        videos,
        criteria.model_copy(update={"video_type": "shorts"}),
        now=now,
    )
    assert [v.video_id for v in shorts_only] == ["v1"]


def test_youtube_helpers():
    assert parse_iso8601_duration("PT45S") == 45
    assert parse_iso8601_duration("PT2M15S") == 135
    assert parse_iso8601_duration("PT1H2M3S") == 3723
    assert parse_iso8601_duration("invalid") is None

    tags = extract_hashtags("Mẹo #AI và #NăngSuất với #ai cho dân văn phòng")
    assert tags == ["#AI", "#NăngSuất"]

    slices_small = _build_api_query_slices(30, FilterCriteria(max_age_days=90))
    assert len(slices_small) == 1

    slices_1000 = _build_api_query_slices(1000, FilterCriteria(max_age_days=365))
    assert len(slices_1000) >= 6
    assert any("publishedBefore" in s for s in slices_1000)

    passed, rejected = evaluate_hard_filters(
        [
            VideoMetadata(
                video_id="ok",
                url="https://youtube.com/watch?v=ok",
                title="OK",
                views=5000,
                likes=250,
                comments=50,
                published_at=datetime.now(timezone.utc) - timedelta(days=5),
            ),
            VideoMetadata(video_id="low", url="https://youtube.com/watch?v=low", title="Low", views=100),
            VideoMetadata(
                video_id="nodate",
                url="https://youtube.com/watch?v=nodate",
                title="No date",
                views=9000,
                likes=500,
                comments=50,
                published_at=None,
            ),
        ],
        FilterCriteria(min_views=1000, min_engagement_rate=2.0, max_age_days=30),
    )
    assert [v.video_id for v in passed] == ["ok"]
    rej_map = {r.metadata.video_id: r.status for r in rejected}
    assert rej_map == {"low": "filtered_views", "nodate": "filtered_age"}

    assert _youtube_search_sp_for_age(0) is None
    assert _youtube_search_sp_for_age(7) == "EgIIAw%253D%253D"
    assert _youtube_search_sp_for_age(30) == "EgIIBA%253D%253D"
