from pathlib import Path

from src.cache import InsightCache
from src.models import VideoInsight, VideoMetadata


def test_sqlite_cache_roundtrip(tmp_path: Path):
    db_file = tmp_path / "test_cache.db"
    cache = InsightCache(db_file)

    assert cache.count() == 0
    assert cache.get("youtube", "abc123") is None

    meta = VideoMetadata(
        platform="youtube",
        video_id="abc123",
        url="https://www.youtube.com/watch?v=abc123",
        title="Test video",
        views=5000,
    )
    insight = VideoInsight(
        video_id="abc123",
        transcript_source="captions",
        hook="Bạn đang lãng phí 2 tiếng mỗi ngày?",
        hook_type="Câu hỏi đánh vào nỗi đau",
        core_angle="Dùng 3 quy tắc lọc việc quan trọng",
        script_structure="Hook -> Problem -> 3 Tips -> CTA",
        pain_points=["Quá tải công việc"],
        key_takeaways=["Ưu tiên 1 việc lớn nhất buổi sáng"],
        cta="Đăng ký kênh",
        step3_visual_checklist=["Xem chữ overlay 3s đầu"],
        summary="Tóm tắt ngắn gọn.",
    )

    cache.set(meta, insight)
    assert cache.count() == 1

    loaded = cache.get("youtube", "abc123")
    assert loaded is not None
    assert loaded.hook == insight.hook
    assert loaded.step3_visual_checklist == insight.step3_visual_checklist

    removed = cache.clear()
    assert removed == 1
    assert cache.count() == 0
