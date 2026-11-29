---
title: ViDub Studio
emoji: 🎬
colorFrom: yellow
colorTo: red
sdk: docker
app_port: 7860
pinned: false
license: mit
short_description: Lồng tiếng video tự động đa nhân vật, dịch máy đẳng thời
---

# ViDub Studio (VSub Studio)

Bản chạy thử trên Hugging Face Spaces của đồ án tốt nghiệp *Ứng dụng lồng tiếng video tự động
đa nhân vật với dịch máy đa ngữ ràng buộc đẳng thời* (Hoàng Thanh Trà, 11_ĐH_CNPM2, HCMUNRE).

- Mã nguồn: https://github.com/thtra04/DuAnLongTieng
- Cơ sở dữ liệu: PostgreSQL (Neon) qua biến bí mật `VSUB_DATABASE_URL`.
- Máy chủ miễn phí không có GPU: dùng mô hình nghe `small`, video ngắn (≤ 3 phút) để chờ không quá lâu.
- Mở bằng đường dẫn trực tiếp `https://<tên-space>.hf.space` (không mở trong khung nhúng) để cookie đăng nhập hoạt động.
