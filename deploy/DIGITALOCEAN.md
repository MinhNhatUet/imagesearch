# Triển khai online trên DigitalOcean

Dùng lại nguyên bộ của Oracle (`docker-compose.oracle.yml`, `oracle_bootstrap.sh`, `push_data.sh`, `deploy.yml`):
không có gì riêng cho Oracle, chỉ cần một máy Ubuntu có Docker. Tên file và secret vẫn là `ORACLE_*`, chỉ đổi giá trị.

1. **Tạo Droplet**: Ubuntu 24.04 x64, Basic, khuyên dùng **8 GB RAM** (4 GB dễ thiếu: Neo4j + Qdrant + PostgreSQL + mô hình).
   Authentication → SSH key → dán `~/.ssh/imgsearch_oracle.pub`.
2. **Cài đặt server**:
   `scp -i ~/.ssh/imgsearch_oracle deploy/oracle_bootstrap.sh root@<IP>:` rồi `ssh -i ~/.ssh/imgsearch_oracle root@<IP> bash oracle_bootstrap.sh`.
3. **Tunnel Cloudflare**: như bước 3 trong `ORACLE.md`; dán token vào `/srv/imgsearch/deploy/oracle.env`.
   Không cần mở cổng; nên bật Cloud Firewall của DigitalOcean chỉ cho vào cổng 22.
4. **GitHub secrets** (Settings → Secrets → Actions): `ORACLE_HOST=root@<IP>`, `ORACLE_SSH_KEY` = nội dung `~/.ssh/imgsearch_oracle`.
   Chạy lại workflow `deploy` (Actions → deploy → Run workflow) hoặc push vào `main`.
5. **Đẩy dữ liệu lần đầu**: `ORACLE_HOST=root@<IP>` trong `.env`, rồi `deploy/push_data.sh --full`.

Droplet có nhiều lõi hơn 2 thì có thể tăng `IMGSEARCH_IMAGE_THREADS` / `IMGSEARCH_IMG_DEADLINE_MS` trong compose, nhưng đo lại trước (skill `image-search-evaluation`).
