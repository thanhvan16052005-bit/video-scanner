from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

MAX_TRANSCRIPT_CHARS = 24000


def _join_snippets(snippets: Any) -> str:
    """Gộp danh sách đoạn phụ đề từ youtube-transcript-api (hỗ trợ cả v0.x và v1.x)."""
    parts: list[str] = []
    for item in snippets:
        text = item.get("text", "") if isinstance(item, dict) else getattr(item, "text", "")
        cleaned = " ".join(str(text).split())
        if cleaned:
            parts.append(cleaned)
    full_text = " ".join(parts).strip()
    if len(full_text) > MAX_TRANSCRIPT_CHARS:
        return full_text[:MAX_TRANSCRIPT_CHARS] + " ...[truncated]"
    return full_text


def fetch_youtube_captions(
    video_id: str,
    preferred_languages: Optional[list[str]] = None,
) -> Optional[str]:
    """Lấy phụ đề YouTube có sẵn (ưu tiên thủ công -> tự động -> ngôn ngữ bất kỳ).

    Trả về None nếu video không có phụ đề hoặc không thể truy cập.
    """
    from youtube_transcript_api import YouTubeTranscriptApi

    langs = preferred_languages or ["vi", "en"]

    try:
        # Tương thích cả youtube-transcript-api v1.x (instance method) và v0.x (classmethod)
        if hasattr(YouTubeTranscriptApi, "list_transcripts"):
            transcript_list = YouTubeTranscriptApi.list_transcripts(video_id)
        else:
            api = YouTubeTranscriptApi()
            transcript_list = api.list(video_id)

        transcript_obj = None
        try:
            transcript_obj = transcript_list.find_manually_created_transcript(langs)
        except Exception:
            try:
                transcript_obj = transcript_list.find_generated_transcript(langs)
            except Exception:
                # Lấy bất kỳ phụ đề nào khả dụng đầu tiên
                for candidate in transcript_list:
                    transcript_obj = candidate
                    break

        if transcript_obj is None:
            return None

        fetched = transcript_obj.fetch()
        text = _join_snippets(fetched)
        return text or None
    except Exception:
        return None


def download_audio_stream(video_url: str, output_dir: Path) -> tuple[Path, str]:
    """Tải stream audio nhẹ nhất (m4a/webm) bằng yt-dlp mà không cần cài ffmpeg.

    Trả về (đường_dẫn_file, mime_type).
    """
    import yt_dlp

    output_dir.mkdir(parents=True, exist_ok=True)
    outtmpl = str(output_dir / "%(id)s.%(ext)s")

    ydl_opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "format": "bestaudio[ext=m4a]/bestaudio[ext=webm]/bestaudio",
        "outtmpl": outtmpl,
        "socket_timeout": 30,
        "noplaylist": True,
    }

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(video_url, download=True)
        downloaded_path = Path(ydl.prepare_filename(info))

    if not downloaded_path.exists():
        # Fallback tìm file bất kỳ vừa tải trong thư mục tạm
        files = list(output_dir.glob("*"))
        if not files:
            raise FileNotFoundError("Không tìm thấy file audio sau khi tải bằng yt-dlp.")
        downloaded_path = files[0]

    ext = downloaded_path.suffix.lower()
    mime_map = {
        ".m4a": "audio/mp4",
        ".mp4": "audio/mp4",
        ".webm": "audio/webm",
        ".mp3": "audio/mpeg",
        ".ogg": "audio/ogg",
        ".opus": "audio/ogg",
        ".wav": "audio/wav",
    }
    mime_type = mime_map.get(ext, "audio/mp4")
    return downloaded_path, mime_type
