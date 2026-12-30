from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from src.analyzer import GeminiInsightAnalyzer, _GeminiInsightPayload, _TopicFilterResponse
from src.models import BatchSynthesis, FilterCriteria, VideoMetadata
from src.pipeline import run_insight_pipeline
from src.scanners.base import BasePlatformScanner


class _FakeScanner(BasePlatformScanner):
    platform_name = "youtube"

    def __init__(self, videos: list[VideoMetadata]) -> None:
        self._videos = videos

    def search_by_hashtag(
        self,
        query: str,
        max_results: int = 30,
        criteria=None,
        progress_callback=None,
    ) -> list[VideoMetadata]:
        return self._videos[:max_results]


def _make_fake_gemini_client():
    """Tạo mock google.genai.Client trả về JSON hợp lệ theo đúng response_schema."""
    client = MagicMock()

    def fake_generate_content(model, contents, config):
        schema = config.response_schema
        if schema is _TopicFilterResponse:
            return SimpleNamespace(
                text=_TopicFilterResponse(relevant_video_ids=["vid_cap", "vid_audio"]).model_dump_json()
            )
        if schema is _GeminiInsightPayload:
            return SimpleNamespace(
                text=_GeminiInsightPayload(
                    transcript_excerpt="Xin chào, đây là mẹo tăng hiệu suất làm việc.",
                    hook="Bạn đang mất 3 tiếng mỗi ngày vì lỗi này?",
                    hook_type="Câu hỏi đánh vào nỗi đau",
                    core_angle="Tập trung vào 1 việc lớn nhất buổi sáng",
                    script_structure="Hook -> Problem -> Solution -> CTA",
                    pain_points=["Mất tập trung", "Làm việc lan man"],
                    key_takeaways=["Tắt thông báo 90 phút đầu ngày"],
                    cta="Lưu video để áp dụng",
                    step3_visual_checklist=["Xem text overlay 3 giây đầu"],
                    summary="Video hướng dẫn cách tập trung buổi sáng.",
                ).model_dump_json()
            )
        if schema is BatchSynthesis:
            return SimpleNamespace(
                text=BatchSynthesis(
                    winning_hooks=["Câu hỏi đánh thẳng vào thời gian bị lãng phí"],
                    common_pain_points=["Mất tập trung"],
                    content_angles=["Tối giản thói quen buổi sáng"],
                    next_video_ideas=["Thử thách 90 phút không điện thoại"],
                ).model_dump_json()
            )
        raise AssertionError(f"Unexpected schema: {schema}")

    client.models.generate_content.side_effect = fake_generate_content
    return client


def test_full_pipeline_captions_audio_and_cache(tmp_path: Path):
    now = datetime.now(timezone.utc)
    videos = [
        VideoMetadata(
            video_id="vid_cap",
            url="https://www.youtube.com/shorts/vid_cap",
            title="Video có phụ đề",
            views=10000,
            likes=500,
            comments=100,
            duration_sec=45,
            is_short=True,
            published_at=now - timedelta(days=3),
        ),
        VideoMetadata(
            video_id="vid_audio",
            url="https://www.youtube.com/shorts/vid_audio",
            title="Video không phụ đề dùng audio fallback",
            views=8000,
            likes=400,
            comments=80,
            duration_sec=40,
            is_short=True,
            published_at=now - timedelta(days=5),
        ),
        VideoMetadata(
            video_id="vid_low",
            url="https://www.youtube.com/shorts/vid_low",
            title="Video ít view bị lọc cứng",
            views=100,
            likes=1,
            comments=0,
            duration_sec=30,
            is_short=True,
            published_at=now - timedelta(days=1),
        ),
    ]

    scanner = _FakeScanner(videos)
    cache_file = tmp_path / "pipeline_cache.db"
    criteria = FilterCriteria(
        min_views=1000,
        min_engagement_rate=1.0,
        max_age_days=30,
        max_results_to_scan=10,
        max_videos_to_analyze=5,
        use_ai_topic_filter=True,
        allow_audio_fallback=True,
    )

    def fake_captions(video_id: str):
        return "Transcript mẫu cho video có phụ đề." if video_id == "vid_cap" else None

    def fake_download_audio(url: str, output_dir: Path):
        audio_file = output_dir / "vid_audio.m4a"
        audio_file.write_bytes(b"fake-audio-bytes")
        return audio_file, "audio/mp4"

    fake_client = _make_fake_gemini_client()

    with (
        patch("src.analyzer.genai.Client", return_value=fake_client),
        patch("src.pipeline.fetch_youtube_captions", side_effect=fake_captions),
        patch("src.pipeline.download_audio_stream", side_effect=fake_download_audio),
    ):
        # Lượt chạy 1: phân tích mới (1 captions + 1 audio_gemini)
        out1 = run_insight_pipeline(
            scanner=scanner,
            gemini_api_key="fake-key",
            query="#productivity",
            criteria=criteria,
            cache_path=cache_file,
        )

        assert out1.stats.total_scanned == 3
        assert out1.stats.passed_hard_filter == 2
        assert out1.stats.passed_topic_filter == 2
        assert out1.stats.analyzed_count == 2
        assert out1.stats.cache_hits == 0
        assert out1.stats.errors == []
        assert out1.synthesis is not None

        sources = {r.metadata.video_id: r.insight.transcript_source for r in out1.results}
        assert sources == {"vid_cap": "captions", "vid_audio": "audio_gemini"}
        statuses = {d.metadata.video_id: d.status for d in out1.funnel_decisions}
        assert statuses == {
            "vid_low": "filtered_views",
            "vid_cap": "analyzed",
            "vid_audio": "analyzed",
        }

        # Lượt chạy 2: cả 2 video phải trả về từ SQLite cache
        out2 = run_insight_pipeline(
            scanner=scanner,
            gemini_api_key="fake-key",
            query="#productivity",
            criteria=criteria,
            cache_path=cache_file,
        )
        assert out2.stats.analyzed_count == 2
        assert out2.stats.cache_hits == 2
        assert all(r.from_cache for r in out2.results)


def test_analyzer_retries_on_429():
    fake_client = MagicMock()
    calls = {"n": 0}

    def flaky_generate_content(model, contents, config):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("429 RESOURCE_EXHAUSTED: rate limit")
        return SimpleNamespace(
            text=_TopicFilterResponse(relevant_video_ids=["v1"]).model_dump_json()
        )

    fake_client.models.generate_content.side_effect = flaky_generate_content

    with (
        patch("src.analyzer.genai.Client", return_value=fake_client),
        patch("src.analyzer.time.sleep", return_value=None),
    ):
        analyzer = GeminiInsightAnalyzer(api_key="fake-key")
        v = VideoMetadata(video_id="v1", url="https://youtube.com/watch?v=v1", title="Test")
        res = analyzer.filter_relevant_videos("#test", "test", [v])
        assert [x.video_id for x in res] == ["v1"]
        assert calls["n"] == 2
