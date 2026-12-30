from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any, Optional

from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from src.models import AnalyzedVideoResult, BatchSynthesis, VideoInsight, VideoMetadata

logger = logging.getLogger(__name__)

DEFAULT_MODEL = "gemini-2.5-flash"
INLINE_AUDIO_LIMIT_BYTES = 15 * 1024 * 1024  # 15 MB
RETRY_DELAYS_SEC = (2, 5, 10)


class _TopicFilterResponse(BaseModel):
    relevant_video_ids: list[str] = Field(
        default_factory=list,
        description="Danh sách video_id thực sự phù hợp với chủ đề mục tiêu",
    )


class _GeminiInsightPayload(BaseModel):
    """Schema trung gian để Gemini trả về insight chuẩn hóa."""

    transcript_excerpt: str = Field(
        default="",
        description="Bản ghi ngắn hoặc trích đoạn lời thoại quan trọng nhất (tối đa ~600 ký tự)",
    )
    hook: str = Field(description="Câu mở đầu 3-5 giây đầu tiên gây chú ý")
    hook_type: str = Field(
        description="Phân loại hook (vd: Câu hỏi, Gây sốc, Đánh vào nỗi đau, Kết quả trước, Kể chuyện)"
    )
    core_angle: str = Field(description="Góc tiếp cận / luận điểm chính của video")
    script_structure: str = Field(
        description="Cấu trúc kịch bản (vd: Hook -> Problem -> Solution -> CTA)"
    )
    pain_points: list[str] = Field(
        default_factory=list,
        description="Các nỗi đau / nhu cầu / câu hỏi của khán giả được đề cập",
    )
    key_takeaways: list[str] = Field(
        default_factory=list,
        description="3-5 ý đắt giá nhất rút ra từ video",
    )
    cta: str = Field(default="", description="Lời kêu gọi hành động (nếu có)")
    step3_visual_checklist: list[str] = Field(
        default_factory=list,
        description="2-3 gợi ý cụ thể để người dùng tự kiểm tra phần hình ảnh/dựng khi mở link Bước 3",
    )
    summary: str = Field(description="Tóm tắt nội dung video trong 2-3 câu")


class GeminiInsightAnalyzer:
    """Dùng Gemini API để lọc chủ đề, phân tích Bước 2 (transcript/audio) và tổng hợp pattern."""

    def __init__(self, api_key: str, model: str = DEFAULT_MODEL) -> None:
        clean_key = (api_key or "").strip()
        if not clean_key:
            raise ValueError("Thiếu Gemini API Key.")
        self.client = genai.Client(api_key=clean_key)
        self.model = model

    def _generate_json(
        self,
        contents: Any,
        schema: type[BaseModel],
        temperature: float = 0.3,
    ) -> str:
        """Gọi Gemini với Structured Output và tự động retry khi gặp lỗi 429 / 503 tạm thời."""
        last_exc: Optional[Exception] = None
        for attempt in range(len(RETRY_DELAYS_SEC) + 1):
            try:
                response = self.client.models.generate_content(
                    model=self.model,
                    contents=contents,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_schema=schema,
                        temperature=temperature,
                    ),
                )
                text = getattr(response, "text", None)
                if not text:
                    raise RuntimeError(
                        "Gemini trả về phản hồi rỗng (có thể bị chặn bởi bộ lọc an toàn hoặc hết token)."
                    )
                return text
            except Exception as exc:
                last_exc = exc
                err_str = str(exc).upper()
                is_transient = any(
                    token in err_str
                    for token in ("429", "RESOURCE_EXHAUSTED", "503", "UNAVAILABLE", "OVERLOADED")
                )
                if is_transient and attempt < len(RETRY_DELAYS_SEC):
                    delay = RETRY_DELAYS_SEC[attempt]
                    logger.warning("Gemini tạm quá tải (%s). Thử lại sau %ss...", exc, delay)
                    time.sleep(delay)
                    continue
                raise

        raise RuntimeError(f"Gọi Gemini thất bại: {last_exc}")

    def filter_relevant_videos(
        self,
        query: str,
        topic_context: str,
        videos: list[VideoMetadata],
    ) -> list[VideoMetadata]:
        """Lọc mềm bằng AI trong 1 request duy nhất để loại bỏ video spam hashtag / lạc đề."""
        if not videos:
            return []

        lines = []
        for idx, v in enumerate(videos, start=1):
            desc_snippet = " ".join((v.description or "").split())[:220]
            tags_str = ", ".join(v.hashtags[:8])
            lines.append(
                f"{idx}. video_id={v.video_id} | title={v.title} | channel={v.channel} "
                f"| hashtags=[{tags_str}] | desc={desc_snippet}"
            )

        topic_desc = topic_context.strip() or query
        prompt = (
            "Bạn là chuyên gia nghiên cứu nội dung video.\n"
            f"Từ khóa/Hashtag tìm kiếm: {query}\n"
            f"Chủ đề mục tiêu người dùng cần nghiên cứu: {topic_desc}\n\n"
            "Hãy xem danh sách video dưới đây và chọn ra những `video_id` THỰC SỰ liên quan "
            "đến chủ đề mục tiêu (loại bỏ các video spam hashtag, clickbait lạc đề hoặc nội dung không liên quan).\n"
            "Nếu một video có khả năng liên quan hợp lý, hãy giữ lại.\n\n"
            "Danh sách video:\n" + "\n".join(lines)
        )

        raw_json = self._generate_json(
            contents=prompt,
            schema=_TopicFilterResponse,
            temperature=0.1,
        )
        parsed = _TopicFilterResponse.model_validate_json(raw_json)
        allowed_ids = set(parsed.relevant_video_ids)
        return [v for v in videos if v.video_id in allowed_ids]

    def analyze_from_transcript(
        self,
        query: str,
        topic_context: str,
        video: VideoMetadata,
        transcript: str,
        output_language: str = "Tiếng Việt",
    ) -> VideoInsight:
        """Phân tích Bước 2 từ phụ đề/transcript có sẵn."""
        prompt = self._build_insight_prompt(
            query=query,
            topic_context=topic_context,
            video=video,
            output_language=output_language,
            transcript=transcript,
        )

        raw_json = self._generate_json(
            contents=prompt,
            schema=_GeminiInsightPayload,
            temperature=0.3,
        )
        payload = _GeminiInsightPayload.model_validate_json(raw_json)
        return VideoInsight(
            video_id=video.video_id,
            transcript_source="captions",
            transcript_excerpt=transcript[:1200] + ("..." if len(transcript) > 1200 else ""),
            hook=payload.hook,
            hook_type=payload.hook_type,
            core_angle=payload.core_angle,
            script_structure=payload.script_structure,
            pain_points=payload.pain_points,
            key_takeaways=payload.key_takeaways,
            cta=payload.cta,
            step3_visual_checklist=payload.step3_visual_checklist,
            summary=payload.summary,
        )

    def analyze_from_audio(
        self,
        query: str,
        topic_context: str,
        video: VideoMetadata,
        audio_path: Path,
        mime_type: str,
        output_language: str = "Tiếng Việt",
    ) -> VideoInsight:
        """Audio Fallback: gửi trực tiếp file audio cho Gemini nghe và rút insight Bước 2."""
        prompt = self._build_insight_prompt(
            query=query,
            topic_context=topic_context,
            video=video,
            output_language=output_language,
            transcript=None,
        )

        file_size = audio_path.stat().st_size
        uploaded_file = None
        try:
            if file_size <= INLINE_AUDIO_LIMIT_BYTES:
                audio_bytes = audio_path.read_bytes()
                candidate_mimes = [mime_type]
                if mime_type == "audio/webm":
                    candidate_mimes.append("video/webm")
                elif mime_type == "audio/mp4":
                    candidate_mimes.append("audio/aac")

                raw_json = None
                last_err: Optional[Exception] = None
                for cand_mime in candidate_mimes:
                    try:
                        audio_part = types.Part.from_bytes(
                            data=audio_bytes,
                            mime_type=cand_mime,
                        )
                        raw_json = self._generate_json(
                            contents=[prompt, audio_part],
                            schema=_GeminiInsightPayload,
                            temperature=0.3,
                        )
                        break
                    except Exception as exc:
                        last_err = exc
                        if "MIME" in str(exc).upper() or "INVALID_ARGUMENT" in str(exc).upper():
                            continue
                        raise

                if raw_json is None:
                    raise last_err or RuntimeError("Không thể gửi file audio cho Gemini.")
            else:
                uploaded_file = self.client.files.upload(file=str(audio_path))
                raw_json = self._generate_json(
                    contents=[prompt, uploaded_file],
                    schema=_GeminiInsightPayload,
                    temperature=0.3,
                )
        finally:
            if uploaded_file is not None:
                try:
                    self.client.files.delete(name=uploaded_file.name)
                except Exception:
                    pass

        payload = _GeminiInsightPayload.model_validate_json(raw_json)
        return VideoInsight(
            video_id=video.video_id,
            transcript_source="audio_gemini",
            transcript_excerpt=payload.transcript_excerpt,
            hook=payload.hook,
            hook_type=payload.hook_type,
            core_angle=payload.core_angle,
            script_structure=payload.script_structure,
            pain_points=payload.pain_points,
            key_takeaways=payload.key_takeaways,
            cta=payload.cta,
            step3_visual_checklist=payload.step3_visual_checklist,
            summary=payload.summary,
        )

    def synthesize_batch(
        self,
        query: str,
        topic_context: str,
        results: list[AnalyzedVideoResult],
        output_language: str = "Tiếng Việt",
    ) -> Optional[BatchSynthesis]:
        """Tổng hợp pattern chung từ toàn bộ các video đã phân tích trong đợt quét."""
        if not results:
            return None

        items_text = []
        for idx, item in enumerate(results, start=1):
            m = item.metadata
            ins = item.insight
            er_str = f"{m.engagement_rate}%" if m.engagement_rate is not None else "N/A"
            items_text.append(
                f"Video {idx}: {m.title} (Views: {m.views:,}, ER: {er_str})\n"
                f"- Hook ({ins.hook_type}): {ins.hook}\n"
                f"- Angle: {ins.core_angle}\n"
                f"- Structure: {ins.script_structure}\n"
                f"- Pain points: {'; '.join(ins.pain_points)}\n"
                f"- Takeaways: {'; '.join(ins.key_takeaways)}"
            )

        topic_desc = topic_context.strip() or query
        prompt = (
            f"Bạn là chuyên gia chiến lược nội dung video. Hãy trả lời bằng {output_language}.\n"
            f"Chủ đề nghiên cứu: {topic_desc} (Hashtag/Query: {query})\n\n"
            "Dựa trên kết quả phân tích các video có tương tác tốt dưới đây, hãy tổng hợp:\n"
            "1. Top pattern mở đầu (winning_hooks) hiệu quả nhất.\n"
            "2. Các nỗi đau / nhu cầu lặp lại nhiều nhất (common_pain_points).\n"
            "3. Các góc khai thác nội dung nổi bật (content_angles).\n"
            "4. 3-5 ý tưởng video cụ thể có thể làm tiếp theo (next_video_ideas).\n\n"
            + "\n\n".join(items_text)
        )

        raw_json = self._generate_json(
            contents=prompt,
            schema=BatchSynthesis,
            temperature=0.4,
        )
        return BatchSynthesis.model_validate_json(raw_json)

    @staticmethod
    def _build_insight_prompt(
        query: str,
        topic_context: str,
        video: VideoMetadata,
        output_language: str,
        transcript: Optional[str],
    ) -> str:
        topic_desc = topic_context.strip() or query
        source_instruction = (
            f"Transcript lời thoại của video:\n\"\"\"\n{transcript}\n\"\"\""
            if transcript is not None
            else "Hãy nghe kỹ file audio đính kèm, trích xuất ý chính lời thoại vào `transcript_excerpt` và phân tích toàn bộ nội dung nói."
        )

        return (
            f"Bạn là chuyên gia phân tích kịch bản và insight video ngắn/dài. "
            f"Hãy trả lời toàn bộ các trường bằng {output_language}, ngắn gọn, sắc bén và thực tế.\n\n"
            f"Chủ đề người dùng đang nghiên cứu: {topic_desc} (Query: {query})\n"
            f"Thông tin video:\n"
            f"- Tiêu đề: {video.title}\n"
            f"- Kênh: {video.channel}\n"
            f"- Lượt xem: {video.views:,} | Engagement Rate: {video.engagement_rate}%\n"
            f"- Thời lượng: {video.duration_sec}s | Shorts: {video.is_short}\n\n"
            f"{source_instruction}\n\n"
            "Yêu cầu phân tích Bước 2:\n"
            "- Xác định chính xác Hook mở đầu và loại hook.\n"
            "- Rút ra góc tiếp cận cốt lõi (core_angle), cấu trúc kịch bản (script_structure), "
            "nỗi đau khán giả (pain_points), điểm đắt giá (key_takeaways), CTA.\n"
            "- Đề xuất 2-3 mục trong `step3_visual_checklist` để khi người dùng bấm vào link gốc "
            "tự xem hình ảnh (Bước 3), họ biết chính xác cần chú ý gì (ví dụ: cảnh 3s đầu, text overlay, "
            "cách minh họa/B-roll ở đoạn cao trào, nhịp dựng)."
        )
