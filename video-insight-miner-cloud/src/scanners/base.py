from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Callable, Optional

from src.models import FilterCriteria, VideoMetadata

ScanProgressCallback = Callable[[int, int, str], None]


class BasePlatformScanner(ABC):
    """Interface chung cho mọi nền tảng video (YouTube, TikTok, Reels...).

    Để thêm nền tảng mới (vd: TikTok qua Apify), chỉ cần kế thừa lớp này và
    implement `search_by_hashtag`.
    """

    platform_name: str = "base"

    @abstractmethod
    def search_by_hashtag(
        self,
        query: str,
        max_results: int = 30,
        criteria: Optional[FilterCriteria] = None,
        progress_callback: Optional[ScanProgressCallback] = None,
    ) -> list[VideoMetadata]:
        """Tìm danh sách video theo hashtag hoặc từ khóa."""
        raise NotImplementedError
