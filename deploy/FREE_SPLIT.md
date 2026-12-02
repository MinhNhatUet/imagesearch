# Triển khai miễn phí, mỗi phần một nơi

| Phần | Nơi | Gói free |
|---|---|---|
| DB | Neon (PostgreSQL) + Qdrant Cloud (vector) | Neon 0,5 GB; Qdrant 1 GB RAM / 4 GB disk |
| BE | Hugging Face Space (Docker) | 2 vCPU / 16 GB, ngủ sau 48 giờ không có ai vào |
| FE | Vercel | Hobby |
| Auth | Supabase Auth | 50k người dùng/tháng |

Neo4j không dùng: graph chạy trong bộ nhớ của API (`IMGSEARCH_GRAPH_BACKEND=memory`).
Vercel proxy `/api`, `/search`, `/images` sang Space, nên với trình duyệt FE và BE cùng một domain:
cookie phiên và kiểm tra CSRF vẫn chạy như cũ.

## Đăng ký (một lần, đều không cần thẻ)

1. **Neon** → New project, chọn vùng Singapore → Connection string → điền vào `.env`: `IMGSEARCH_PG_DSN=postgresql://...?sslmode=require`.
2. **Qdrant Cloud** → Free cluster → điền `IMGSEARCH_QDRANT_URL=https://...:6333` và `IMGSEARCH_QDRANT_API_KEY=`.
3. **Supabase** → New project → Project Settings → API: lấy URL và anon (publishable) key, điền cả hai cặp
   `IMGSEARCH_SUPABASE_URL` / `IMGSEARCH_SUPABASE_ANON_KEY` và `VITE_SUPABASE_URL` / `VITE_SUPABASE_ANON_KEY`.
   Authentication → Sign In / Providers → Email: tắt *Confirm email* nếu không muốn chờ email (SMTP free gửi được rất ít thư mỗi giờ).
   Điền email admin vào `IMGSEARCH_ADMIN_EMAILS=`.
4. **Vercel** → đăng nhập bằng GitHub → Account Settings → Tokens → điền `VERCEL_TOKEN=`.

## Deploy

```bash
pip install huggingface_hub
python deploy/push_hf.py          # dữ liệu -> dataset private, Qdrant + Postgres từ _migrate/, code -> Space
# Space: https://<user>-imgsearch.hf.space ; điền BACKEND_HOST=<user>-imgsearch.hf.space
bash deploy/push_vercel.sh        # FE -> Vercel, in ra https://<tên>.vercel.app
# điền IMGSEARCH_ALLOWED_ORIGINS=https://<tên>.vercel.app, rồi:
python deploy/push_hf.py --code-only
```

Supabase → Authentication → URL Configuration: đặt Site URL là địa chỉ Vercel.
