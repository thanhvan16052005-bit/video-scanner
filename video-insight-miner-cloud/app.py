from __future__ import annotations

import os
import re

import streamlit as st
from dotenv import load_dotenv

from src.analyzer import DEFAULT_MODEL
from src.cache import DEFAULT_CACHE_PATH, InsightCache
from src.exporters import export_to_csv_bytes, export_to_json_str, export_to_markdown
from src.models import FilterCriteria, PipelineOutput
from src.pipeline import run_insight_pipeline
from src.scanners.youtube import YouTubeScanner

load_dotenv()

st.set_page_config(
    page_title="Video Insight Miner",
    page_icon="🎬",
    layout="wide",
)


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", text.strip()).strip("_")
    return slug[:40] or "video_insights"


def _render_sidebar() -> dict:
    with st.sidebar:
        st.header("⚙️ Cấu hình (BYOK)")
        st.caption(
            "API key chỉ lưu tạm trong phiên trình duyệt của bạn, không gửi về bất kỳ server trung gian nào."
        )

        gemini_key = st.text_input(
            "Gemini API Key *",
            value=os.getenv("GEMINI_API_KEY", ""),
            type="password",
            help="Lấy miễn phí tại https://aistudio.google.com/apikey",
        )
        youtube_key = st.text_input(
            "YouTube Data API Key (Tùy chọn)",
            value=os.getenv("YOUTUBE_API_KEY", ""),
            type="password",
            help="Để trống sẽ dùng yt-dlp mặc định. Nhập key giúp quét nhanh & ổn định hơn khi deploy lên cloud.",
        )

        st.divider()
        st.header("🎯 Nguồn & Chủ đề")
        platform = st.selectbox(
            "Nền tảng",
            options=["YouTube (Shorts & Video)", "TikTok (Sắp ra mắt)"],
            index=0,
        )
        query = st.text_input(
            "Hashtag / Từ khóa *",
            placeholder="vd: #productivity hoặc #ai_tools",
        )
        topic_context = st.text_area(
            "Mô tả ngắn chủ đề (giúp AI lọc chính xác hơn)",
            placeholder="vd: Mẹo quản lý thời gian cho dân văn phòng, không lấy video giải trí/spam",
            height=80,
        )
        output_language = st.selectbox(
            "Ngôn ngữ báo cáo",
            options=["Tiếng Việt", "English"],
            index=0,
        )

        st.divider()
        st.header("🔎 Tiêu chí lọc (Bước 1)")
        video_type_label = st.selectbox(
            "Loại video",
            options=["Tất cả", "Chỉ Shorts (≤ 60s)", "Chỉ Video dài (> 60s)"],
            index=0,
        )
        video_type_map = {
            "Tất cả": "all",
            "Chỉ Shorts (≤ 60s)": "shorts",
            "Chỉ Video dài (> 60s)": "long",
        }

        col1, col2 = st.columns(2)
        with col1:
            min_views = st.number_input("Min Views", min_value=0, value=1000, step=500)
        with col2:
            min_er = st.number_input(
                "Min ER (%)",
                min_value=0.0,
                max_value=100.0,
                value=0.0,
                step=0.5,
                help="(Likes + Comments) / Views × 100. Đặt 0 nếu không lọc theo ER.",
            )

        max_age_days = st.number_input(
            "Đăng trong N ngày gần nhất (0 = mọi lúc)",
            min_value=0,
            max_value=3650,
            value=365,
            step=30,
        )

        has_yt_key = bool(youtube_key.strip())
        scan_limit = 1000 if has_yt_key else 300
        default_scan = 100 if has_yt_key else 30
        max_scan = st.slider(
            f"Số video rà quét tối đa (tối đa {scan_limit})",
            min_value=10,
            max_value=scan_limit,
            value=min(default_scan, scan_limit),
            step=10,
            help=(
                "Đã mở khóa tối đa 1.000 video qua YouTube Data API v3!"
                if has_yt_key
                else "Chế độ yt-dlp 2 pha hỗ trợ tối đa 300 video. Nhập thêm YouTube Data API Key (miễn phí) ở trên để mở khóa tới 1.000 video."
            ),
        )
        max_analyze = st.slider(
            "Số video phân tích sâu Bước 2 tối đa", min_value=1, max_value=30, value=5
        )

        with st.expander("Tùy chọn nâng cao"):
            model = st.text_input("Gemini Model", value=DEFAULT_MODEL)
            use_ai_topic_filter = st.checkbox(
                "Dùng AI lọc loại video spam hashtag", value=True
            )
            allow_audio_fallback = st.checkbox(
                "Audio Fallback (khi video không có phụ đề)", value=True
            )
            max_audio_min = st.slider(
                "Giới hạn thời lượng Audio Fallback (phút)", min_value=1, max_value=20, value=10
            )
            bypass_cache = st.checkbox("Bỏ qua Cache (phân tích lại từ đầu)", value=False)

            cache = InsightCache(DEFAULT_CACHE_PATH)
            st.caption(f"SQLite Cache hiện có: **{cache.count()}** video đã phân tích.")
            if st.button("🗑️ Xóa Cache cục bộ", use_container_width=True):
                removed = cache.clear()
                st.success(f"Đã xóa {removed} mục cache.")

        run_clicked = st.button(
            "🚀 Bắt đầu rà & rút Insight",
            type="primary",
            use_container_width=True,
        )

    return {
        "gemini_key": gemini_key,
        "youtube_key": youtube_key,
        "platform": platform,
        "query": query,
        "topic_context": topic_context,
        "output_language": output_language,
        "model": model,
        "criteria": FilterCriteria(
            min_views=int(min_views),
            min_engagement_rate=float(min_er),
            max_age_days=int(max_age_days),
            video_type=video_type_map[video_type_label],
            max_results_to_scan=int(max_scan),
            max_videos_to_analyze=int(max_analyze),
            use_ai_topic_filter=use_ai_topic_filter,
            allow_audio_fallback=allow_audio_fallback,
            max_audio_duration_sec=int(max_audio_min) * 60,
            bypass_cache=bypass_cache,
        ),
        "run_clicked": run_clicked,
    }


def _render_results(output: PipelineOutput) -> None:
    s = output.stats
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Đã rà quét", s.total_scanned)
    c2.metric("Đạt lọc tương tác", s.passed_hard_filter)
    c3.metric("Đúng chủ đề", s.passed_topic_filter)
    c4.metric("Đã phân tích (Bước 2)", s.analyzed_count)
    c5.metric("Tiết kiệm từ Cache", s.cache_hits)

    if s.errors:
        with st.expander(
            f"⚠️ Có {len(s.errors)} cảnh báo / lỗi phân tích",
            expanded=(s.analyzed_count == 0),
        ):
            for err in s.errors:
                st.warning(err)

    if not output.results and not output.funnel_decisions:
        st.info(
            "Không tìm thấy video nào cho từ khóa này. Hãy thử từ khóa hoặc hashtag khác."
        )
        return

    if not output.results:
        st.info(
            "Không có video nào hoàn tất phân tích Bước 2. Hãy mở tab **🔍 Phễu lọc** bên dưới để xem lý do từng video bị loại."
        )

    tab_synth, tab_videos, tab_funnel, tab_export = st.tabs(
        [
            "🧠 Tổng hợp Winning Patterns",
            f"🎬 Chi tiết Video ({len(output.results)}) — Bước 2 → Bước 3",
            f"🔍 Phễu lọc ({len(output.funnel_decisions)} video)",
            "📥 Xuất báo cáo (Export)",
        ]
    )

    with tab_synth:
        if output.synthesis:
            syn = output.synthesis
            col_a, col_b = st.columns(2)
            with col_a:
                st.subheader("🪝 Hook hiệu quả nổi bật")
                for h in syn.winning_hooks:
                    st.markdown(f"- {h}")

                st.subheader("🎯 Góc khai thác nội dung")
                for angle in syn.content_angles:
                    st.markdown(f"- {angle}")

            with col_b:
                st.subheader("💢 Pain points lặp lại nhiều")
                for p in syn.common_pain_points:
                    st.markdown(f"- {p}")

                st.subheader("💡 Ý tưởng video gợi ý tiếp theo")
                for idea in syn.next_video_ideas:
                    st.markdown(f"- {idea}")
        else:
            st.info("Chưa có dữ liệu tổng hợp cho đợt quét này.")

    with tab_videos:
        for idx, item in enumerate(output.results, start=1):
            m = item.metadata
            ins = item.insight
            er_str = f"{m.engagement_rate}%" if m.engagement_rate is not None else "N/A"
            badge = "⚡ Cache" if item.from_cache else (
                "📝 Phụ đề" if ins.transcript_source == "captions" else "🎙️ Audio Gemini"
            )
            kind = "Shorts" if m.is_short else "Video dài"

            with st.container(border=True):
                top_left, top_right = st.columns([4, 1])
                pub_str = m.published_at.strftime("%Y-%m-%d") if m.published_at else "N/A"
                with top_left:
                    st.markdown(f"### {idx}. {m.title}")
                    st.caption(
                        f"Kênh: **{m.channel or 'N/A'}** · {kind} · 📅 {pub_str} · 👁️ {m.views:,} views · "
                        f"🔥 ER: {er_str} · {badge}"
                    )
                with top_right:
                    st.link_button(
                        "Mở video gốc (Bước 3) ↗",
                        url=m.url,
                        use_container_width=True,
                        type="secondary",
                    )

                st.markdown(f"**Tóm tắt:** {ins.summary}")

                col_l, col_r = st.columns(2)
                with col_l:
                    st.markdown(f"**🪝 Hook ({ins.hook_type}):** {ins.hook}")
                    st.markdown(f"**🧭 Góc tiếp cận:** {ins.core_angle}")
                    st.markdown(f"**🧱 Cấu trúc kịch bản:** {ins.script_structure}")
                    if ins.cta:
                        st.markdown(f"**📣 CTA:** {ins.cta}")

                with col_r:
                    if ins.pain_points:
                        st.markdown("**💢 Pain points:**")
                        for pp in ins.pain_points:
                            st.markdown(f"- {pp}")
                    if ins.key_takeaways:
                        st.markdown("**✨ Key takeaways:**")
                        for tk in ins.key_takeaways:
                            st.markdown(f"- {tk}")

                if ins.step3_visual_checklist:
                    st.info(
                        "**👀 Checklist quan sát hình ảnh khi bạn xem video gốc (Bước 3):**\n"
                        + "\n".join(f"- {c}" for c in ins.step3_visual_checklist)
                    )

                if ins.transcript_excerpt:
                    with st.expander("Xem trích đoạn Transcript đã phân tích"):
                        st.write(ins.transcript_excerpt)

    with tab_funnel:
        st.caption(
            "Danh sách toàn bộ video đã rà được cùng trạng thái qua từng vòng lọc — giúp kiểm tra ngay vì sao một video được chọn hoặc bị loại."
        )
        status_labels = {
            "analyzed": "✅ Đã phân tích Bước 2",
            "cutoff_top_n": "🟡 Đạt chuẩn (ngoài Top N)",
            "filtered_ai_topic": "🤖 AI lọc lệch chủ đề",
            "filtered_views": "👁️ Thiếu Views",
            "filtered_er": "🔥 Thiếu ER / Like-Comment",
            "filtered_type": "🎞️ Khác loại Shorts/Dài",
            "filtered_age": "📅 Cũ hơn giới hạn ngày",
            "error": "❌ Lỗi khi phân tích",
        }
        f_col1, f_col2 = st.columns([2, 1])
        with f_col1:
            search_txt = st.text_input(
                "Tìm theo tiêu đề / kênh / video_id",
                placeholder="Gõ từ khóa để tìm nhanh video bạn muốn kiểm tra...",
            )
        with f_col2:
            selected_statuses = st.multiselect(
                "Lọc trạng thái",
                options=list(status_labels.keys()),
                format_func=lambda k: status_labels[k],
                default=[],
            )

        rows = []
        for dec in output.funnel_decisions:
            if selected_statuses and dec.status not in selected_statuses:
                continue
            m = dec.metadata
            if search_txt.strip():
                needle = search_txt.strip().lower()
                haystack = f"{m.title} {m.channel} {m.video_id}".lower()
                if needle not in haystack:
                    continue
            rows.append(
                {
                    "Trạng thái": status_labels.get(dec.status, dec.status),
                    "Tiêu đề": m.title,
                    "Kênh": m.channel,
                    "Ngày đăng": m.published_at.strftime("%Y-%m-%d") if m.published_at else "N/A",
                    "Views": m.views,
                    "ER (%)": m.engagement_rate,
                    "Loại": "Shorts" if m.is_short else "Video dài",
                    "Lý do": dec.reason,
                    "Link": m.url,
                }
            )

        if rows:
            st.dataframe(
                rows,
                use_container_width=True,
                hide_index=True,
                column_config={
                    "Link": st.column_config.LinkColumn("Link gốc", display_text="Mở ↗"),
                    "Views": st.column_config.NumberColumn("Views", format="%d"),
                },
            )
        else:
            st.info("Không có video nào khớp bộ lọc tìm kiếm.")

    with tab_export:
        slug = _slugify(output.query)
        st.write("Tải kết quả về để lưu trữ, chia sẻ nhóm hoặc dán trực tiếp vào Notion / Excel.")

        e1, e2, e3 = st.columns(3)
        with e1:
            st.download_button(
                "📊 Tải CSV (Excel / Sheets)",
                data=export_to_csv_bytes(output),
                file_name=f"{slug}_insights.csv",
                mime="text/csv",
                use_container_width=True,
            )
        with e2:
            st.download_button(
                "📝 Tải Markdown (Notion / Obsidian)",
                data=export_to_markdown(output).encode("utf-8"),
                file_name=f"{slug}_insights.md",
                mime="text/markdown",
                use_container_width=True,
            )
        with e3:
            st.download_button(
                "🧩 Tải JSON",
                data=export_to_json_str(output).encode("utf-8"),
                file_name=f"{slug}_insights.json",
                mime="application/json",
                use_container_width=True,
            )


def main() -> None:
    st.title("🎬 Video Insight Miner")
    st.markdown(
        "Rà video theo **hashtag & tiêu chí tương tác** → AI trích xuất **Hook, Kịch bản, Pain points (Bước 2)** "
        "→ Dẫn link gốc & checklist để bạn tự xem hình ảnh **(Bước 3)**."
    )

    cfg = _render_sidebar()

    if cfg["run_clicked"]:
        if "TikTok" in cfg["platform"]:
            st.warning(
                "TikTok Scanner đang ở trạng thái placeholder cho phiên bản tiếp theo. "
                "Vui lòng chọn **YouTube (Shorts & Video)**."
            )
        elif not cfg["gemini_key"].strip():
            st.error("Vui lòng nhập **Gemini API Key** ở thanh bên trái trước khi chạy.")
        elif not cfg["query"].strip():
            st.error("Vui lòng nhập **Hashtag hoặc Từ khóa** cần rà quét.")
        else:
            scanner = YouTubeScanner(youtube_api_key=cfg["youtube_key"])
            progress_bar = st.progress(0, text="Đang khởi tạo pipeline...")
            status_box = st.empty()

            stage_weights = {
                "scan": (0.0, 0.2),
                "hard_filter": (0.2, 0.3),
                "topic_filter": (0.3, 0.4),
                "analyze": (0.4, 0.9),
                "synthesize": (0.9, 1.0),
            }

            def on_progress(stage: str, current: int, total: int, message: str) -> None:
                start, end = stage_weights.get(stage, (0.0, 1.0))
                ratio = (current / total) if total > 0 else 1.0
                pct = min(max(start + (end - start) * ratio, 0.0), 1.0)
                progress_bar.progress(pct, text=message)
                status_box.caption(message)

            try:
                output = run_insight_pipeline(
                    scanner=scanner,
                    gemini_api_key=cfg["gemini_key"],
                    query=cfg["query"],
                    criteria=cfg["criteria"],
                    topic_context=cfg["topic_context"],
                    output_language=cfg["output_language"],
                    model=cfg["model"],
                    progress_callback=on_progress,
                )
                st.session_state["last_output"] = output
                progress_bar.progress(1.0, text="Hoàn tất!")
                status_box.empty()
            except Exception as exc:
                st.error(f"Đã xảy ra lỗi khi chạy pipeline: {exc}")

    last_output: PipelineOutput | None = st.session_state.get("last_output")
    if last_output is not None:
        _render_results(last_output)
    else:
        st.info(
            "👈 Nhập **Gemini API Key** và **Hashtag/Từ khóa** ở thanh bên trái rồi nhấn **Bắt đầu rà & rút Insight**."
        )


if __name__ == "__main__":
    main()
