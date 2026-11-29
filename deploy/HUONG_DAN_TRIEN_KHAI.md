# Triển khai ViDub Studio lên mạng (PostgreSQL + máy chủ cloud)

Ứng dụng chạy được ba kiểu, cùng một mã nguồn, chọn bằng biến môi trường:

| Kiểu | CSDL | Cách chạy |
|---|---|---|
| Một máy (bộ cài Windows) | SQLite `data/vsub.db` | `run.py`, không cần đặt gì |
| Máy chủ riêng / Docker | PostgreSQL trong compose | `docker compose up -d` |
| Cloud miễn phí | PostgreSQL Neon + Hugging Face Spaces | mục 3 |

Biến môi trường dùng chung:

| Biến | Ý nghĩa |
|---|---|
| `VSUB_DATABASE_URL` | `postgresql+psycopg://user:mat_khau@host:5432/ten_csdl` (bỏ trống → SQLite) |
| `PORT` / `VSUB_PORT` | cổng lắng nghe (cloud giao qua `PORT`) |
| `VSUB_FORWARDED_ALLOW_IPS` | `*` khi đứng sau máy chủ đệm HTTPS của cloud |
| `VSUB_DATA_DIR` | thư mục video tải lên, kết quả, mô hình |
| `VSUB_ASR_MODEL` | mô hình nghe mặc định (`small` trên máy không GPU) |

## 1. PostgreSQL trên máy mình (đã làm trên máy phát triển)

```powershell
# psql của PostgreSQL 17
CREATE ROLE vidub LOGIN PASSWORD 'vidub2026';
CREATE DATABASE vidub OWNER vidub ENCODING 'UTF8' TEMPLATE template0;
```

```powershell
$env:VSUB_DATABASE_URL = "postgresql+psycopg://vidub:vidub2026@localhost:5432/vidub"
uv run python run.py --migrate-sqlite datasub.db   # chép dữ liệu SQLite cũ, chạy một lần
uv run python run.py                                   # từ đây mọi thứ đọc/ghi PostgreSQL
```

Bộ test chạy trên PostgreSQL (CI cũng chạy như vậy, việc "pytest (PostgreSQL 17)"):

```powershell
$env:VSUB_TEST_DATABASE_URL = "postgresql+psycopg://vidub:vidub2026@localhost:5432/vidub_test"
uv run python -m pytest tests -q
```

## 2. Docker Compose (máy chủ riêng, VPS)

`docker compose up -d --build` dựng ba dịch vụ: `vsub` (ứng dụng), `db` (postgres:17), `redis` (hàng đợi).
Đổi mật khẩu CSDL bằng biến `VIDUB_DB_PASSWORD` trong tệp `.env`. Cổng 8000 chỉ mở ở loopback,
đặt nginx/Caddy phía trước để có HTTPS.

## 3. Cloud miễn phí: Neon (PostgreSQL) + Hugging Face Spaces (ứng dụng)

Chọn cặp này vì Spaces miễn phí cho 2 vCPU, 16 GB RAM (đủ nạp Whisper `small` và VieNeu-TTS),
còn Neon cho PostgreSQL 0,5 GB miễn phí, đều không cần thẻ.

### 3.1 Tạo CSDL Neon
1. Đăng ký https://neon.tech (đăng nhập bằng GitHub), *New project*, tên `vidub`, vùng Singapore.
2. Trong *Connection details* chọn **Pooled connection**, copy chuỗi dạng
   `postgresql://neondb_owner:...@ep-xxx-pooler.ap-southeast-1.aws.neon.tech/neondb?sslmode=require`.
3. Đổi đầu chuỗi `postgresql://` thành `postgresql+psycopg://` → đó là `VSUB_DATABASE_URL`.
4. (Tuỳ chọn) chép dữ liệu cũ từ máy mình lên Neon:
   ```powershell
   $env:VSUB_DATABASE_URL = "postgresql+psycopg://neondb_owner:...@.../neondb?sslmode=require"
   uv run python run.py --migrate-sqlite datasub.db
   ```

### 3.2 Tạo Space
1. Đăng ký https://huggingface.co, *New Space*: tên `vidub-studio`, SDK **Docker** (Blank), Public, CPU basic (free).
2. *Settings → Variables and secrets*:
   - Secret `VSUB_DATABASE_URL` = chuỗi ở 3.1.
   - Variable `VSUB_ASR_MODEL` = `small`; Variable `VSUB_FORWARDED_ALLOW_IPS` = `*`.
   - (Tuỳ chọn) Secret `VSUB_AI_KEY` nếu muốn dịch AI.
3. Lấy token ghi tại *Settings → Access Tokens* (quyền *Write*).
4. Trên GitHub repo → *Settings → Secrets and variables → Actions*:
   - Secret `HF_TOKEN` = token vừa lấy; Variable `HF_SPACE` = `ten-tai-khoan/vidub-studio`.
5. Chạy workflow *Đẩy lên Hugging Face Space* (tab Actions → Run workflow). Space dựng ảnh Docker 8–12 phút.
6. Mở `https://ten-tai-khoan-vidub-studio.hf.space`. Lần đầu chưa có tài khoản: vào tab *Logs* của Space không chạy
   lệnh được, nên tạo mã mời từ máy mình nhưng trỏ cùng CSDL Neon:
   ```powershell
   $env:VSUB_DATABASE_URL = "<chuỗi Neon>"
   uv run python run.py --invite
   ```
   rồi đăng ký bằng mã đó trên trang web; `run.py --make-admin <tên>` cấp quyền quản trị cũng chạy như vậy.

### 3.3 Giới hạn của bản miễn phí
- Không GPU: nghe video 1 phút mất khoảng 1–2 phút với `small`; lồng tiếng VieNeu-TTS chạy trên CPU chậm hơn
  máy phát triển 3–5 lần. Nhân bản giọng và tách nhạc nền (cần torch) không bật trong ảnh mặc định.
- Ổ đĩa của Space không bền: video đã tải lên và kết quả mất khi Space khởi động lại; tài khoản, phim, tập,
  nhân vật, giọng nằm trong Neon nên còn nguyên.
- Space ngủ sau 48 giờ không ai dùng, lần mở lại mất ~1 phút.

### 3.4 Thay thế: Render.com
Render Web Service (Docker) miễn phí chỉ có 512 MB RAM, không đủ nạp Whisper; chỉ dùng được khi đặt
`VSUB_ASR_MODEL=tiny`. Cách làm tương tự: *New Web Service* từ GitHub repo, Environment thêm `VSUB_DATABASE_URL`
(Render có PostgreSQL miễn phí 90 ngày hoặc dùng Neon), `PORT` do Render tự đặt.
