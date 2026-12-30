from __future__ import annotations

import csv
import io

from src.models import PipelineOutput


def export_to_csv_bytes(output: PipelineOutput) -> bytes:
    """Xuất danh sách insight ra CSV (UTF-8 BOM để mở trực tiếp bằng Excel không lỗi tiếng Việt)."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "Platform",
            "Video ID",
            "Title",
            "Channel",
            "URL (Bước 3)",
            "Views",
            "Likes",
            "Comments",
            "Engagement Rate (%)",
            "Duration (s)",
            "Is Short",
            "Published At",
            "Transcript Source",
            "Hook Type",
            "Hook",
            "Core Angle",
            "Script Structure",
            "Pain Points",
            "Key Takeaways",
            "CTA",
            "Step 3 Visual Checklist",
            "Summary",
        ]
    )

    for item in output.results:
        m = item.metadata
        ins = item.insight
        writer.writerow(
            [
                m.platform,
                m.video_id,
                m.title,
                m.channel,
                m.url,
                m.views,
                m.likes if m.likes is not None else "",
                m.comments if m.comments is not None else "",
                m.engagement_rate if m.engagement_rate is not None else "",
                m.duration_sec if m.duration_sec is not None else "",
                "Yes" if m.is_short else "No",
                m.published_at.strftime("%Y-%m-%d") if m.published_at else "",
                ins.transcript_source,
                ins.hook_type,
                ins.hook,
                ins.core_angle,
                ins.script_structure,
                " | ".join(ins.pain_points),
                " | ".join(ins.key_takeaways),
                ins.cta,
                " | ".join(ins.step3_visual_checklist),
                ins.summary,
            ]
        )

    return buffer.getvalue().encode("utf-8-sig")


def export_to_markdown(output: PipelineOutput) -> str:
    """Xuất báo cáo Markdown gọn đẹp (dán thẳng vào Notion / Obsidian)."""
    lines: list[str] = [
        f"# Báo cáo Video Insight: `{output.query}`",
        "",
        f"- **Nền tảng**: {output.platform}",
        f"- **Ngữ cảnh chủ đề**: {output.topic_context or output.query}",
        (
            f"- **Thống kê phễu**: Đã quét {output.stats.total_scanned} → "
            f"Đạt tương tác {output.stats.passed_hard_filter} → "
            f"Đúng chủ đề {output.stats.passed_topic_filter} → "
            f"Đã phân tích {output.stats.analyzed_count} (Cache hit: {output.stats.cache_hits})"
        ),
        "",
    ]

    if output.synthesis:
        s = output.synthesis
        lines.extend(["## 1. Tổng hợp Winning Patterns", ""])
        if s.winning_hooks:
            lines.append("### Hook hiệu quả nổi bật")
            lines.extend([f"- {h}" for h in s.winning_hooks])
            lines.append("")
        if s.common_pain_points:
            lines.append("### Pain points lặp lại nhiều")
            lines.extend([f"- {p}" for p in s.common_pain_points])
            lines.append("")
        if s.content_angles:
            lines.append("### Góc khai thác nội dung")
            lines.extend([f"- {a}" for a in s.content_angles])
            lines.append("")
        if s.next_video_ideas:
            lines.append("### Ý tưởng nội dung gợi ý")
            lines.extend([f"- {idea}" for idea in s.next_video_ideas])
            lines.append("")

    lines.extend(["## 2. Chi tiết từng video (Bước 2 → Link Bước 3)", ""])
    for idx, item in enumerate(output.results, start=1):
        m = item.metadata
        ins = item.insight
        er_str = f"{m.engagement_rate}%" if m.engagement_rate is not None else "N/A"
        lines.extend(
            [
                f"### {idx}. {m.title}",
                f"- **Kênh**: {m.channel} | **Views**: {m.views:,} | **ER**: {er_str} | **Nguồn**: `{ins.transcript_source}`",
                f"- **Link gốc (Bước 3)**: [{m.url}]({m.url})",
                f"- **Tóm tắt**: {ins.summary}",
                f"- **Hook ({ins.hook_type})**: {ins.hook}",
                f"- **Góc tiếp cận**: {ins.core_angle}",
                f"- **Cấu trúc kịch bản**: {ins.script_structure}",
            ]
        )
        if ins.pain_points:
            lines.append("- **Pain points**: " + "; ".join(ins.pain_points))
        if ins.key_takeaways:
            lines.append("- **Key takeaways**:")
            lines.extend([f"  - {t}" for t in ins.key_takeaways])
        if ins.cta:
            lines.append(f"- **CTA**: {ins.cta}")
        if ins.step3_visual_checklist:
            lines.append("- **Checklist quan sát hình ảnh (Bước 3)**:")
            lines.extend([f"  - [ ] {c}" for c in ins.step3_visual_checklist])
        lines.append("")

    return "\n".join(lines).strip() + "\n"


def export_to_json_str(output: PipelineOutput) -> str:
    """Xuất toàn bộ PipelineOutput sang JSON chuẩn UTF-8."""
    return output.model_dump_json(indent=2)
