# 🎬 Video Insight Miner

Công cụ mã nguồn mở (BYOK — Bring Your Own Key) giúp rà soát video YouTube theo **hashtag / từ khóa**, lọc theo **tiêu chí tương tác, ngày đăng & đúng chủ đề**, tự động trích xuất **Hook, Kịch bản, Pain points (Bước 2)** bằng Gemini API, và dẫn link gốc kèm **Checklist quan sát hình ảnh** để bạn tự xem nhanh **Bước 3**.

## Tính năng nổi bật
- **Chỉ cần 1 Gemini API Key duy nhất** để bắt đầu (lấy miễn phí tại [Google AI Studio](https://aistudio.google.com/apikey)).
- **Quét quy mô lớn (lên tới 1.000 video/lần)**:
  - Có **YouTube Data API Key** (miễn phí 10.000 units/ngày): tự động phân trang + chia lát thời gian + khử trùng → gom tới **1.000 video**.
  - Không có YouTube API Key: tự động chạy **`yt-dlp` 2 pha** (lọc ngày đăng native trên YouTube, quét nhanh tới **300 video**).
- **Lọc phễu 2 lớp + Tab Debug Phễu lọc**: Lọc cứng (`Min Views`, `Min ER %`, `Loại video`, `Ngày đăng`) → Lọc mềm bằng AI loại spam hashtag → Tab **🔍 Phễu lọc** hiển thị trạng thái & lý do của toàn bộ video đã quét.
- **Tiết kiệm tối đa chi phí**:
  - Ưu tiên lấy phụ đề có sẵn trên YouTube (**\$0** cho Speech-to-Text).
  - **Audio Fallback** (không cần cài `ffmpeg`) khi video không có phụ đề, gửi trực tiếp cho Gemini nghe và phân tích.
  - **SQLite Cache** theo `(platform, video_id)` tránh gọi lại AI với video đã phân tích.
- **Tổng hợp Winning Patterns** toàn đợt + xuất **CSV (Excel)**, **Markdown (Notion/Obsidian)**, **JSON**.

---

## Cài đặt & Chạy Local

Yêu cầu: Python 3.10+.

```bash
python -m venv .venv
# Windows (PowerShell):
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

pip install -r requirements.txt
streamlit run app.py
```

---

## Deploy miễn phí lên Streamlit Community Cloud (3 bước)

1. Tạo một GitHub repository mới (public hoặc private) và tải toàn bộ mã nguồn lên (không upload `.venv`, `.env`, `data/`).
2. Vào [share.streamlit.io](https://share.streamlit.io) → đăng nhập bằng GitHub → bấm **Create app**.
3. Chọn repository vừa tạo, đặt **Main file path** là `app.py` → bấm **Deploy**.

> **Mẹo khi chạy trên Cloud**: Khuyên dùng thêm **YouTube Data API Key** (miễn phí từ Google Cloud Console) để mở khóa quét tới 1.000 video và tránh YouTube hạn chế IP server.

---

## Deploy bằng Docker (Render / Railway / Fly.io / VPS)

```bash
docker build -t video-insight-miner .
docker run -p 8501:8501 video-insight-miner
```
