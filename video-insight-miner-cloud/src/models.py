from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field


class VideoMetadata(BaseModel):
    """Metadata chuẩn hóa của một video từ bất kỳ nền tảng nào."""

    platform: str = Field(default="youtube", description="Tên nền tảng (youtube, tiktok, ...)")
    video_id: str
    url: str
    title: str
    channel: str = ""
    description: str = ""
    hashtags: list[str] = Field(default_factory=list)
    views: int = 0
    likes: Optional[int] = None
    comments: Optional[int] = None
    duration_sec: Optional[int] = None
    published_at: Optional[datetime] = None
    thumbnail_url: Optional[str] = None
    is_short: bool = False
    engagement_rate: Optional[float] = Field(
        default=None,
        description="Tỷ lệ tương tác (%) = (likes + comments) / views * 100",
    )


class FilterCriteria(BaseModel):
    """Tiêu chí lọc cứng & cấu hình cho đợt quét."""

    min_views: int = Field(default=1000, ge=0)
    min_engagement_rate: float = Field(
        default=0.0,
        ge=0.0,
        description="Tỷ lệ tương tác tối thiểu (%). Đặt 0 để không lọc theo ER.",
    )
    max_age_days: int = Field(
        default=365,
        ge=0,
        description="Chỉ lấy video đăng trong N ngày gần nhất. Đặt 0 để bỏ qua.",
    )
    video_type: Literal["all", "shorts", "long"] = "all"
    max_results_to_scan: int = Field(default=30, ge=1, le=1000)
    max_videos_to_analyze: int = Field(default=5, ge=1, le=30)
    max_candidates_for_ai_filter: int = Field(
        default=50,
        ge=5,
        le=200,
        description="Số video tối đa (sau lọc cứng) đưa vào AI lọc chủ đề để tiết kiệm token.",
    )
    use_ai_topic_filter: bool = True
    allow_audio_fallback: bool = True
    max_audio_duration_sec: int = Field(default=600, ge=30, le=1800)
    bypass_cache: bool = False


class VideoInsight(BaseModel):
    """Kết quả phân tích nội dung Bước 2 + gợi ý quan sát Bước 3."""

    video_id: str
    transcript_source: Literal["captions", "audio_gemini"] = "captions"
    transcript_excerpt: str = Field(
        default="",
        description="Trích đoạn hoặc toàn bộ transcript đã dùng để phân tích.",
    )
    hook: str = Field(description="Câu mở đầu (3-5 giây đầu) gây chú ý")
    hook_type: str = Field(
        description="Loại hook (vd: Câu hỏi, Gây sốc, Đánh vào nỗi đau, Kết quả trước, Kể chuyện)"
    )
    core_angle: str = Field(description="Góc tiếp cận / luận điểm cốt lõi của video")
    script_structure: str = Field(
        description="Cấu trúc kịch bản (vd: Hook -> Problem -> Solution -> CTA)"
    )
    pain_points: list[str] = Field(
        default_factory=list,
        description="Các nỗi đau / vấn đề / mong muốn của khán giả được đề cập",
    )
    key_takeaways: list[str] = Field(
        default_factory=list,
        description="3-5 điểm đắt giá nhất rút ra từ nội dung",
    )
    cta: str = Field(default="", description="Lời kêu gọi hành động (nếu có)")
    step3_visual_checklist: list[str] = Field(
        default_factory=list,
        description="2-3 gợi ý cụ thể để người dùng kiểm tra phần hình ảnh khi bấm link làm Bước 3",
    )
    summary: str = Field(default="", description="Tóm tắt ngắn gọn 2-3 câu")


class AnalyzedVideoResult(BaseModel):
    """Kết hợp metadata + insight + trạng thái cache cho 1 video."""

    metadata: VideoMetadata
    insight: VideoInsight
    from_cache: bool = False


class BatchSynthesis(BaseModel):
    """Tổng hợp insight chung từ toàn bộ các video đạt chuẩn trong đợt quét."""

    winning_hooks: list[str] = Field(
        default_factory=list,
        description="Top pattern mở đầu (hook) lặp lại nhiều và hiệu quả nhất",
    )
    common_pain_points: list[str] = Field(
        default_factory=list,
        description="Các nỗi đau / chủ đề người xem quan tâm nhất",
    )
    content_angles: list[str] = Field(
        default_factory=list,
        description="Các góc khai thác nội dung nổi bật",
    )
    next_video_ideas: list[str] = Field(
        default_factory=list,
        description="3-5 ý tưởng video gợi ý dựa trên insight vừa cào",
    )


class FunnelDecision(BaseModel):
    """Ghi nhận trạng thái đi qua phễu của từng video đã quét để dễ debug/kiểm tra."""

    metadata: VideoMetadata
    status: Literal[
        "analyzed",
        "cutoff_top_n",
        "filtered_ai_topic",
        "filtered_views",
        "filtered_er",
        "filtered_type",
        "filtered_age",
        "error",
    ]
    reason: str = ""


class PipelineStats(BaseModel):
    """Thống kê phễu lọc của đợt chạy."""

    total_scanned: int = 0
    passed_hard_filter: int = 0
    passed_topic_filter: int = 0
    analyzed_count: int = 0
    cache_hits: int = 0
    errors: list[str] = Field(default_factory=list)


class PipelineOutput(BaseModel):
    """Đầu ra hoàn chỉnh của một đợt chạy pipeline."""

    platform: str
    query: str
    topic_context: str = ""
    stats: PipelineStats = Field(default_factory=PipelineStats)
    results: list[AnalyzedVideoResult] = Field(default_factory=list)
    funnel_decisions: list[FunnelDecision] = Field(default_factory=list)
    synthesis: Optional[BatchSynthesis] = None
