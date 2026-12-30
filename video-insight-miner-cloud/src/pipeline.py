from __future__ import annotations

import logging
import tempfile
from pathlib import Path
from typing import Callable, Optional

from src.analyzer import DEFAULT_MODEL, GeminiInsightAnalyzer
from src.cache import DEFAULT_CACHE_PATH, InsightCache
from src.filters import evaluate_hard_filters
from src.models import (
    AnalyzedVideoResult,
    FilterCriteria,
    FunnelDecision,
    PipelineOutput,
    PipelineStats,
    VideoMetadata,
)
from src.scanners.base import BasePlatformScanner
from src.transcript import download_audio_stream, fetch_youtube_captions

logger = logging.getLogger(__name__)
ProgressCallback = Callable[[str, int, int, str], None]


def _notify(
    callback: Optional[ProgressCallback],
    stage: str,
    current: int,
    total: int,
    message: str,
) -> None:
    if callback is not None:
        callback(stage, current, total, message)


def run_insight_pipeline(
    scanner: BasePlatformScanner,
    gemini_api_key: str,
    query: str,
    criteria: FilterCriteria,
    topic_context: str = "",
    output_language: str = "Tiếng Việt",
    model: str = DEFAULT_MODEL,
    cache_path: Path | str = DEFAULT_CACHE_PATH,
    progress_callback: Optional[ProgressCallback] = None,
) -> PipelineOutput:
    """Chạy toàn bộ pipeline: Rà video -> Lọc tương tác -> Lọc chủ đề -> Phân tích Bước 2 -> Tổng hợp."""
    stats = PipelineStats()
    funnel_decisions: list[FunnelDecision] = []
    cache = InsightCache(cache_path)
    analyzer = GeminiInsightAnalyzer(api_key=gemini_api_key, model=model)

    # Bước 1A: Rà video theo hashtag / từ khóa (hỗ trợ tới 1.000 video)
    _notify(
        progress_callback,
        "scan",
        0,
        1,
        f"Đang rà tối đa {criteria.max_results_to_scan} video cho '{query}' trên {scanner.platform_name}...",
    )

    def _on_scan_progress(cur: int, tot: int, msg: str) -> None:
        _notify(progress_callback, "scan", cur, max(tot, 1), msg)

    scanned_videos: list[VideoMetadata] = scanner.search_by_hashtag(
        query=query,
        max_results=criteria.max_results_to_scan,
        criteria=criteria,
        progress_callback=_on_scan_progress,
    )
    stats.total_scanned = len(scanned_videos)
    _notify(progress_callback, "scan", 1, 1, f"Đã rà được {stats.total_scanned} video.")

    if not scanned_videos:
        return PipelineOutput(
            platform=scanner.platform_name,
            query=query,
            topic_context=topic_context,
            stats=stats,
            funnel_decisions=funnel_decisions,
        )

    # Bước 1B: Lọc cứng theo tiêu chí tương tác & độ mới
    _notify(progress_callback, "hard_filter", 0, 1, "Đang lọc theo tiêu chí tương tác & thời gian...")
    hard_filtered, hard_rejected = evaluate_hard_filters(scanned_videos, criteria)
    funnel_decisions.extend(hard_rejected)
    stats.passed_hard_filter = len(hard_filtered)
    _notify(
        progress_callback,
        "hard_filter",
        1,
        1,
        f"Có {stats.passed_hard_filter}/{stats.total_scanned} video đạt tiêu chí tương tác.",
    )

    if not hard_filtered:
        return PipelineOutput(
            platform=scanner.platform_name,
            query=query,
            topic_context=topic_context,
            stats=stats,
            funnel_decisions=funnel_decisions,
        )

    # Giới hạn top ứng viên đưa vào AI lọc chủ đề để không vượt token khi quét 1.000 video
    ai_pool = hard_filtered[: criteria.max_candidates_for_ai_filter]
    ai_overflow = hard_filtered[criteria.max_candidates_for_ai_filter :]
    for v in ai_overflow:
        funnel_decisions.append(
            FunnelDecision(
                metadata=v,
                status="cutoff_top_n",
                reason=f"Đạt lọc cứng nhưng nằm ngoài Top {criteria.max_candidates_for_ai_filter} ứng viên đưa vào AI",
            )
        )

    # Bước 1C: Lọc mềm bằng AI (đúng chủ đề, loại spam hashtag)
    if criteria.use_ai_topic_filter:
        _notify(
            progress_callback,
            "topic_filter",
            0,
            1,
            f"AI đang kiểm tra độ liên quan chủ đề cho Top {len(ai_pool)} video...",
        )
        try:
            topic_filtered = analyzer.filter_relevant_videos(
                query=query,
                topic_context=topic_context,
                videos=ai_pool,
            )
            kept_ids = {v.video_id for v in topic_filtered}
            for v in ai_pool:
                if v.video_id not in kept_ids:
                    funnel_decisions.append(
                        FunnelDecision(
                            metadata=v,
                            status="filtered_ai_topic",
                            reason="AI đánh giá tiêu đề/mô tả không sát chủ đề mục tiêu",
                        )
                    )
        except Exception as exc:
            logger.exception("Lỗi lọc chủ đề bằng AI")
            stats.errors.append(f"Lỗi lọc chủ đề bằng AI (tự động giữ nguyên danh sách): {exc}")
            topic_filtered = ai_pool
    else:
        topic_filtered = ai_pool

    stats.passed_topic_filter = len(topic_filtered)
    _notify(
        progress_callback,
        "topic_filter",
        1,
        1,
        f"Có {stats.passed_topic_filter} video phù hợp chủ đề.",
    )

    candidates = topic_filtered[: criteria.max_videos_to_analyze]
    for v in topic_filtered[criteria.max_videos_to_analyze :]:
        funnel_decisions.append(
            FunnelDecision(
                metadata=v,
                status="cutoff_top_n",
                reason=f"Đạt mọi tiêu chí nhưng nằm ngoài Top {criteria.max_videos_to_analyze} phân tích Bước 2",
            )
        )

    results: list[AnalyzedVideoResult] = []
    total_candidates = len(candidates)

    # Bước 2: Lấy transcript / audio fallback và phân tích bằng Gemini
    for idx, video in enumerate(candidates, start=1):
        _notify(
            progress_callback,
            "analyze",
            idx - 1,
            total_candidates,
            f"[{idx}/{total_candidates}] Đang xử lý: {video.title[:60]}...",
        )

        # Kiểm tra cache trước
        if not criteria.bypass_cache:
            cached = cache.get(video.platform, video.video_id)
            if cached is not None:
                stats.cache_hits += 1
                results.append(
                    AnalyzedVideoResult(metadata=video, insight=cached, from_cache=True)
                )
                funnel_decisions.append(
                    FunnelDecision(
                        metadata=video,
                        status="analyzed",
                        reason="Đã phân tích (lấy từ SQLite Cache)",
                    )
                )
                _notify(
                    progress_callback,
                    "analyze",
                    idx,
                    total_candidates,
                    f"[{idx}/{total_candidates}] Lấy từ cache ($0): {video.title[:50]}",
                )
                continue

        try:
            captions = (
                fetch_youtube_captions(video.video_id)
                if video.platform == "youtube"
                else None
            )

            if captions:
                insight = analyzer.analyze_from_transcript(
                    query=query,
                    topic_context=topic_context,
                    video=video,
                    transcript=captions,
                    output_language=output_language,
                )
            elif criteria.allow_audio_fallback:
                if (
                    video.duration_sec is not None
                    and video.duration_sec > criteria.max_audio_duration_sec
                ):
                    reason = (
                        f"Không có phụ đề và thời lượng ({video.duration_sec}s) "
                        f"vượt giới hạn audio fallback ({criteria.max_audio_duration_sec}s)."
                    )
                    stats.errors.append(f"Bỏ qua '{video.title}': {reason}")
                    funnel_decisions.append(
                        FunnelDecision(metadata=video, status="error", reason=reason)
                    )
                    continue

                with tempfile.TemporaryDirectory(prefix="vim_audio_") as tmp_dir:
                    audio_path, mime_type = download_audio_stream(video.url, Path(tmp_dir))
                    insight = analyzer.analyze_from_audio(
                        query=query,
                        topic_context=topic_context,
                        video=video,
                        audio_path=audio_path,
                        mime_type=mime_type,
                        output_language=output_language,
                    )
            else:
                reason = "Không có phụ đề và đã tắt Audio Fallback."
                stats.errors.append(f"Bỏ qua '{video.title}': {reason}")
                funnel_decisions.append(
                    FunnelDecision(metadata=video, status="error", reason=reason)
                )
                continue

            cache.set(video, insight)
            results.append(AnalyzedVideoResult(metadata=video, insight=insight, from_cache=False))
            funnel_decisions.append(
                FunnelDecision(
                    metadata=video,
                    status="analyzed",
                    reason=f"Đã phân tích Bước 2 ({insight.transcript_source})",
                )
            )
        except Exception as exc:
            logger.exception("Lỗi khi phân tích video %s", video.video_id)
            stats.errors.append(f"Lỗi khi phân tích '{video.title}': {exc}")
            funnel_decisions.append(
                FunnelDecision(metadata=video, status="error", reason=str(exc))
            )

        _notify(
            progress_callback,
            "analyze",
            idx,
            total_candidates,
            f"[{idx}/{total_candidates}] Hoàn tất xử lý.",
        )

    stats.analyzed_count = len(results)

    # Bước 2B: Tổng hợp insight chung toàn đợt
    synthesis = None
    if results:
        _notify(progress_callback, "synthesize", 0, 1, "Đang tổng hợp Winning Patterns toàn đợt...")
        try:
            synthesis = analyzer.synthesize_batch(
                query=query,
                topic_context=topic_context,
                results=results,
                output_language=output_language,
            )
        except Exception as exc:
            logger.exception("Lỗi tổng hợp toàn đợt")
            stats.errors.append(f"Lỗi tổng hợp toàn đợt: {exc}")
        _notify(progress_callback, "synthesize", 1, 1, "Hoàn tất tổng hợp insight!")

    return PipelineOutput(
        platform=scanner.platform_name,
        query=query,
        topic_context=topic_context,
        stats=stats,
        results=results,
        funnel_decisions=funnel_decisions,
        synthesis=synthesis,
    )
