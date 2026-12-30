import json
from datetime import datetime, timezone

from src.exporters import export_to_csv_bytes, export_to_json_str, export_to_markdown
from src.models import (
    AnalyzedVideoResult,
    BatchSynthesis,
    PipelineOutput,
    PipelineStats,
    VideoInsight,
    VideoMetadata,
)


def _sample_output() -> PipelineOutput:
    meta = VideoMetadata(
        platform="youtube",
        video_id="vid01",
        url="https://www.youtube.com/shorts/vid01",
        title="3 mẹo quản lý thời gian",
        channel="Kênh Năng Suất",
        views=15000,
        likes=900,
        comments=150,
        duration_sec=50,
        is_short=True,
        engagement_rate=7.0,
        published_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
    )
    insight = VideoInsight(
        video_id="vid01",
        transcript_source="captions",
        hook="Đừng làm to-do list dài 20 dòng nữa!",
        hook_type="Phản trực giác",
        core_angle="Giới hạn tối đa 3 việc quan trọng nhất ngày",
        script_structure="Hook -> Sai lầm phổ biến -> Quy tắc 3 việc -> CTA",
        pain_points=["Làm cả ngày vẫn không xong việc chính"],
        key_takeaways=["Chọn 3 việc tối đa", "Làm việc khó nhất trước"],
        cta="Lưu lại để áp dụng sáng mai",
        step3_visual_checklist=["Kiểm tra text overlay ở 3 giây đầu", "Xem cách minh họa danh sách 3 việc"],
        summary="Video chia sẻ quy tắc 3 việc giúp tăng hiệu suất.",
    )
    return PipelineOutput(
        platform="youtube",
        query="#productivity",
        topic_context="Quản lý thời gian",
        stats=PipelineStats(
            total_scanned=10,
            passed_hard_filter=4,
            passed_topic_filter=2,
            analyzed_count=1,
            cache_hits=0,
        ),
        results=[AnalyzedVideoResult(metadata=meta, insight=insight, from_cache=False)],
        synthesis=BatchSynthesis(
            winning_hooks=["Phản trực giác về thói quen cũ"],
            common_pain_points=["Quá tải công việc hàng ngày"],
            content_angles=["Tối giản quy trình làm việc"],
            next_video_ideas=["Thử thách 7 ngày chỉ làm 3 việc/ngày"],
        ),
    )


def test_exporters_formats():
    out = _sample_output()

    csv_bytes = export_to_csv_bytes(out)
    assert csv_bytes.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM for Excel
    csv_text = csv_bytes.decode("utf-8-sig")
    assert "3 mẹo quản lý thời gian" in csv_text
    assert "https://www.youtube.com/shorts/vid01" in csv_text

    md_text = export_to_markdown(out)
    assert "# Báo cáo Video Insight: `#productivity`" in md_text
    assert "https://www.youtube.com/shorts/vid01" in md_text
    assert "- [ ] Kiểm tra text overlay ở 3 giây đầu" in md_text

    json_str = export_to_json_str(out)
    parsed = json.loads(json_str)
    assert parsed["query"] == "#productivity"
    assert len(parsed["results"]) == 1
