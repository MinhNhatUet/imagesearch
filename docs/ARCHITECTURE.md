# Kiến trúc: VieImage

Phiên bản 30/11/2026, mô tả đúng hệ thống đang chạy. Sơ đồ: `docs/so_do/vieimage/` (kiến trúc, offline, online, triển khai). Yêu cầu sản phẩm ở `PRD.md`.

## 1. Tổng thể

```mermaid
flowchart LR
    subgraph LOC["Dự án lọc ảnh (../loc_anh, độc lập)"]
        LA["Duyệt ảnh, tải bài báo, NER"]
    end
    subgraph OFF["offline/ (máy này, timer 30 phút)"]
        UP["update.sh"]
        IN[("offline/input/<br/>file người dùng điền")]
    end
    subgraph BE["be/ (FastAPI, 127.0.0.1:8100)"]
        API["API + đăng nhập"]
        S["Tìm kiếm: hiểu câu, encoder ONNX,<br/>Qdrant, đồ thị, trộn RRF"]
    end
    subgraph DB["db/"]
        PG[("PostgreSQL 16")]
        QD[("Qdrant 1.13")]
        NJ[("Neo4j 5.26")]
        FS[("File dữ liệu chạy")]
    end
    FE["fe/ (React) trên Netlify"] -- "Cloudflare tunnel" --> API
    LA -- "LOC_ANH_DATA: CSV duyệt,<br/>HTML bài, NER, incoming/" --> UP
    IN --> UP
    UP --> FS & QD & NJ & PG
    UP -- "reload" --> API
    API --> S --> QD & NJ & PG
    S --> FS
    PG -. "Neon (managed)" .- API
    UP -- "deploy/push_data.sh" --> ONL["Server online (Oracle, chưa dựng)"]
```

| Thư mục | Vai trò |
|---|---|
| `fe/` | React 18 + Vite + Tailwind + Motion. Bản build cùng các trang `/login`, `/admin` nằm trong `fe/web/`; API phục vụ chúng ở `/`, `/login`, `/admin`, `/static`. |
| `be/` | Package Python `imgsearch` (`be/src`), test, `run_api.sh`, `Dockerfile`, venv. Code của luồng offline nằm chung package vì API dùng lại các module build (graph, embed, attributes). |
| `db/` | `docker-compose.yml` (PostgreSQL, Qdrant, Neo4j, chỉ nghe trên localhost) và toàn bộ dữ liệu chạy (`config.DATA`). |
| `offline/` | `update.sh` (pipeline) và `input/` (địa chỉ, giáo xứ, nhóm leaf_label, bộ câu đã chấm; `config.INPUTS`). |
| `deploy/` | Bản online: compose cho Oracle, bootstrap, đẩy dữ liệu. |

## 2. Luồng tìm kiếm (online)

1. **Hiểu câu, không dùng LLM**: sửa chính tả, tách ý ("và", "hoặc", dấu phẩy, chấm phẩy), nhận diện entity và đơn vị hành chính, lập kế hoạch nhiều bước (tối đa 2 bước) trên đồ thị nạp sẵn trong bộ nhớ (Neo4j chỉ phục vụ trang admin). Địa chính mặc định `cu_moi`: đọc theo 63 tỉnh cũ trước, ảnh mà 34 tỉnh mới thêm vào lấp phần còn lại của trang. "<loại> <lớp> ở <nơi>" ("sân bay cấp 4E ở Hà Nội") lọc theo lớp rồi mới theo loại.
2. **Mã hoá câu hỏi** bằng ONNX Runtime chạy ngay trong tiến trình: `e5-small` cho câu mô tả ảnh, `siglip2-base` (phần text) để so với vector ảnh, cộng BM25 sparse cho tên riêng. Có cache LRU cho vector câu hỏi.
3. **Truy vấn Qdrant một lần** cho mọi nhánh, gồm các collection `images_v1` (vector `cap`, `img`, `bm25`), `images_v1_desc` và `passages_v1` (đoạn văn kiến thức). Danh sách entity lấy từ đồ thị dùng để lọc hoặc đẩy hạng.
4. **Trộn kết quả**: RRF có trọng số theo loại câu; chia suất để mỗi ý đều có ảnh trong top 10. Nhánh ảnh quá 150 ms thì bị bỏ, kết quả đánh dấu `degraded`. Reranker cross-encoder (MiniLM, 20 ứng viên đầu) gộp với thứ hạng tìm kiếm bằng RRF (`1/(10+hạng) + 0,25/(10+hạng rerank)`); bật bằng `IMGSEARCH_RERANK=1`.
4b. **Câu "<loại> … nhất"** (`kinds.py`, `search/service_modes.py`): chỉ ảnh đúng loại được xếp theo số đo (chiều cao, diện tích, chiều dài, năm xây; tượng/tháp/tòa nhà "lớn" là cao), thêm 3 nơi lớn nhất cùng loại từ đồ thị khi tìm kiếm bỏ sót. Ảnh admin đã gỡ (`hidden_images`, gồm ảnh link chết) không bao giờ ra kết quả.
5. **Trả về** top-k, kèm lý do (đường đi trên đồ thị, dữ kiện), `timings_ms`, và `image_url` gốc. `/images/<id>.jpg` chỉ redirect về URL gốc. Có cache kết quả LRU, bị xoá mỗi lần `/admin/reload`.

**Tìm ảnh bằng ảnh** (chi tiết: PRD mục 12.6):
- `/search/similar`: dùng lại vector `img` đã lưu của một ảnh trong kho.
- `/search/image`: mã hoá ảnh tải lên bằng phần ảnh của SigLIP2 xuất sang ONNX (`db/models/siglip2-base/vision.onnx`, tạo bằng `embed/onnx_export_vision.py`), không cần PyTorch.
- Cả hai đều tìm trên vector `img` của `images_v1`, cùng bộ lọc tenant và ảnh bị gỡ như tìm bằng chữ.

Các endpoint chính: `/search`, `/search/image`, `/search/similar`, `/search/agent` (LLM qua endpoint tương thích OpenAI, khoá trong biến `OPENAI_*`; lỗi, hết hạn mức hoặc thiếu khoá thì quay về tìm thường), `/healthz`, `/api/me/*`, `/api/admin/*`, `/admin/reload`.

**Bảo mật**: phiên đăng nhập lưu trong PostgreSQL; quyền user/admin; service token gửi qua header `X-Imgsearch-Token`; request có session mà đổi dữ liệu thì phải có CSRF token; mọi response có CSP nghiêm ngặt và `no-referrer`.

## 3. Luồng offline (`offline/update.sh`, systemd timer 30 phút)

| Bước | Việc |
|---|---|
| 0 | Đọc câu trả lời của admin cho các câu hỏi lần trước (ví dụ số ảnh giảm mạnh, chất lượng tụt) |
| 1 | Lấy ảnh mới trong `LOC_ANH_DATA/incoming/` đưa vào hàng đợi duyệt; sync CSV 03 + 09 và ảnh đã duyệt trên `/admin`, ra danh sách mới / đổi / gỡ. Không có gì mới thì dừng |
| 2 | Embed câu mô tả và ảnh (tải `image_url` về file tạm rồi xoá), dựng thuộc tính, ghi vào Qdrant |
| 3 | Làm giàu (cần mạng, lỗi không làm dừng pipeline): Wikidata/Wikipedia, bài báo nguồn, trích dữ kiện, đoạn văn |
| 4 | Số đo (`external/sizes.py`: Wikidata trước, bài báo sau, gộp nút trùng tên) → graph2 (NER, Gemini tới khi hết quota, người, địa danh, danh mục) → nạp Neo4j → bản phục vụ trong PostgreSQL → API reload |
| 5 | Cổng chất lượng: Recall@10 trên `testset_chot` so với mốc đã chấp nhận |
| 6 | Đẩy dữ liệu lên server online (`deploy/push_data.sh`, cần `ORACLE_HOST`) |
| 7 | Viết `db/review/CAN_DUYET.md`: những gì đang chờ người xử lý |

Chạy riêng, ngoài luồng 30 phút: mô tả ảnh bằng Gemini Flash (`external/gemini_desc.py`, ghép vào văn bản của vector `cap` qua `descriptions.py`; dừng chờ khi hết hạn mức) và kiểm tra link ảnh (link chết thật, kiểm lại bằng curl, vào phần gỡ ảnh của admin).

Chỉ xử lý phần thay đổi (delta). Hash của bản ghi được giữ ổn định, nên chạy lại không phải embed lại ảnh cũ.

## 4. Lưu trữ

| Kho | Chứa gì |
|---|---|
| PostgreSQL | `users`, `sessions`, `audit_log`, `review_items` (hộp câu hỏi), `incoming_*` (ảnh mới chờ duyệt), `hidden_images`, `entity_corrections`, `saved_images`, `search_history`, `serving_*` (bản phục vụ của ảnh, entity, thuộc tính, wiki) |
| Qdrant | `images_v1`, `images_v1_desc`, `passages_v1` |
| Neo4j | Đồ thị ngữ nghĩa: dựng ở `db/graph2/`, `graph2.legacy` chuyển sang `db/graph/*.jsonl`, rồi nạp vào Neo4j. File JSONL là nguồn gốc; Neo4j không chạy thì dùng store trong bộ nhớ |
| File `db/` | `current/` (bản ghi), `embeddings/`, `graph/`, `graph2/`, `external/` (gồm `gemini_desc/` mô tả LLM, `wikidata/sizes.jsonl` số đo), `attributes/`, `models/` (ONNX), `eval/`, `review/`, `state/`, `backup/`, log |

## 5. Ranh giới với dự án lọc ảnh

`imgsearch` không import gì từ `loc_anh`; hai bên chỉ trao đổi qua file trong `LOC_ANH_DATA` (mặc định `../loc_anh/work`):

- `general_10m_part_03.csv`, `general_10m_part_09.csv`: chỉ đọc các dòng `approve = yes`.
- `.pages_raw/<sha1(url)>.html.gz`: HTML gốc của bài báo. `be` tự tách chữ bằng bản sao riêng của bộ tách (`external/page_text.py`).
- `ner_ket_qua.jsonl`: kết quả NER của bài báo.
- `incoming/`: CSV ảnh mới. Pipeline lấy vào, chuyển file sang `done/` hoặc `loi/`.
- `entity_xa_huyen_tinh_*.csv`: địa chỉ cấp xã / huyện / tỉnh.

## 6. Triển khai

- **Đang chạy (30/11)**: API trong Docker trên máy này (`deploy/docker-compose.local.yml`), ra Internet qua Cloudflare quick tunnel; `deploy/local_up.sh` trỏ trang web (Netlify chính, Vercel dự phòng) sang địa chỉ tunnel mới sau mỗi lần khởi động. PostgreSQL trên Neon, đăng nhập qua Supabase.
- **Máy offline (máy này)**: chạy pipeline và API local. Dịch vụ là systemd user unit `imgsearch-api` và `imgsearch-pipeline.timer`; database chạy bằng `docker compose -f db/docker-compose.yml --env-file .env`.
- **Online**: server Oracle Always Free (ARM, 2 OCPU / 12 GB) chạy API, Qdrant, Neo4j, PostgreSQL và `cloudflared`. Không mở cổng public nào: Cloudflare Tunnel trỏ về `api:8100`.
  - Code lên server qua GitHub Actions (rsync rồi `docker compose up --build`). Image build từ gốc repo với `be/Dockerfile` và chỉ lấy `be/src`, `be/requirements.txt`, `fe/web`.
  - Dữ liệu lên server chỉ qua `deploy/push_data.sh`.
- **Mã nguồn**: mỗi file code dưới 300 dòng (quy tắc 30/11); `search/multihop.py` và `search/service.py` là mặt tiền, phần thân nằm ở `hop_*.py` và `service_*.py`.
- **Một file `.env`** ở gốc: khoá LLM, mật khẩu database, service token, `VITE_*` cho frontend.
- **Không đưa lên git**: `db/`, `be/tests/`, `offline/`, `logs/`, `_migrate/`, `.env`, và mọi tài liệu trong `docs/` trừ `PRD.md` và `ARCHITECTURE.md`.

## 7. Giới hạn hiện tại và hướng mở rộng

| Hiện tại | Khi lớn lên |
|---|---|
| Một tiến trình API, cache LRU trong tiến trình | Nhiều tiến trình sau load balancer, cache bằng Redis |
| ONNX trên CPU | GPU + Triton, dynamic batching |
| Embed tuần tự, mỗi ảnh một request | Hàng đợi tải song song theo từng site |
| Pipeline là script shell + systemd | Airflow hoặc Dagster |
| Docker Compose | Kubernetes |
