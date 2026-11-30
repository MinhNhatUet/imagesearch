# Dấu Việt: tìm ảnh địa điểm Việt Nam

Tìm ảnh bằng câu tiếng Việt (một ý, nhiều ý, nhiều bước qua đồ thị) hoặc bằng ảnh, trên các ảnh đã được duyệt từ báo điện tử.

- Sản phẩm: [`docs/PRD.md`](docs/PRD.md)
- Kiến trúc: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)

## Cấu trúc

| Thư mục | Chứa gì |
|---|---|
| `fe/` | Frontend React (Vite, Tailwind). `fe/web/` là các trang và bản build mà API phục vụ |
| `be/` | Backend: package `imgsearch` (`be/src`), `run_api.sh`, `Dockerfile`, `requirements.txt` |
| `db/` | `docker-compose.yml` (PostgreSQL, Qdrant, Neo4j) và toàn bộ dữ liệu chạy. *Không đưa lên git* |
| `offline/` | Pipeline `update.sh` và `input/` (file người dùng điền). *Không đưa lên git* |
| `deploy/` | Server online (Oracle + Cloudflare Tunnel) |
| `docs/` | Chỉ `PRD.md` và `ARCHITECTURE.md` được đưa lên git |

Toàn dự án dùng **một file `.env`** ở gốc; mẫu ở `.env.example`. Ảnh đã duyệt lấy từ dự án lọc ảnh riêng `../loc_anh/` qua biến `LOC_ANH_DATA`.

## Cài đặt lần đầu

```bash
cp .env.example .env && chmod 600 .env        # rồi điền mật khẩu và khoá
python3 -m venv be/.venv
be/.venv/bin/pip install torch --index-url https://download.pytorch.org/whl/cpu
be/.venv/bin/pip install -r be/requirements.txt
(cd fe && npm ci)
```

## Chạy (từ thư mục gốc)

```bash
docker compose -f db/docker-compose.yml --env-file .env up -d   # PostgreSQL 5432, Qdrant 6333, Neo4j 7687
be/run_api.sh start                                              # API + web ở http://127.0.0.1:8100
offline/update.sh                                                # một lượt pipeline (bình thường do timer 30 phút chạy)
(cd fe && npm run dev)                                           # phát triển frontend ở :5173
```

## API

| Endpoint | Mô tả |
|---|---|
| `GET /search?q=...&k=10` | Tìm bằng câu: ảnh, lý do, các ý đã tách, `timings_ms`, `degraded` |
| `POST /search/image` (multipart `file`) | Tìm bằng ảnh tải lên |
| `GET /search/similar?image_id=...` | Ảnh giống một ảnh đã có |
| `GET /search/agent?q=...` | Tìm có LLM hỗ trợ; lỗi thì quay về tìm thường |
| `GET /images/<id>.jpg` | Chuyển hướng về ảnh gốc |
| `/login`, `/api/login`, `/api/logout`, `/api/me` | Đăng nhập; công cụ nội bộ gửi header `X-Imgsearch-Token` |
| `/admin`, `/api/admin/*`, `POST /admin/reload` | Quản trị: duyệt ảnh mới, hộp câu hỏi, gỡ ảnh, tài khoản, nạp lại dữ liệu |
| `GET /healthz` | Trạng thái |

## Test và đánh giá (chỉ trên máy này)

```bash
cd be && PYTHONPATH=src .venv/bin/python -m pytest -q tests
PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.eval.intent_bench --testset testset_chot.jsonl --out ten.json
```

Số liệu được báo cáo chỉ đo trên `db/eval/testset_chot.jsonl`. Kết quả mới nhất ở `docs/PRD.md` mục 5.
