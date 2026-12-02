# PRD: VieImage, tìm ảnh địa điểm Việt Nam

Phiên bản 02/12/2026. Tài liệu gồm hai phần: **A. Yêu cầu sản phẩm** (mục 1–9) và **B. Kiến trúc chi tiết** (mục 10–19). `ARCHITECTURE.md` là bản tóm tắt kiến trúc; khi hai tài liệu khác nhau, tài liệu này đúng hơn. Slide trình bày (`docs/slide/`) không đổi theo bản này.

---

# A. Yêu cầu sản phẩm

## 1. Bối cảnh và vấn đề

Dự án lọc ảnh riêng (`../loc_anh`) đã chọn lọc hàng chục nghìn ảnh địa điểm Việt Nam (nhà thờ, chùa, lăng, cầu, chợ, cửa hàng, trường học…) từ báo điện tử. Mỗi ảnh gắn với một địa điểm (entity) và bài báo nguồn.

Người dùng cần tìm đúng ảnh bằng **một câu tiếng Việt tự nhiên**, không phải bằng tên file hay từ khoá:

| Loại câu | Ví dụ | Khó ở đâu |
|---|---|---|
| Một ý, tên riêng | "nhà thờ Phát Diệm", "nha tho phat diem" | Gõ không dấu, sai chính tả, tên trùng |
| Một ý, mô tả hình ảnh | "cây cầu sắt sơn đỏ bắc qua sông" | Không có tên; phải hiểu nội dung ảnh |
| Một ý, thuộc tính | "chùa ở Huế", "sân bay cấp 4E ở Hà Nội" | Lọc theo địa chính và loại |
| Nhiều ý | "chùa Một Cột và hồ Gươm", "cầu Long Biên; chợ Đồng Xuân" | Mỗi ý phải có ảnh trong top 10 |
| Nhiều bước (multi-hop) | "lăng của con vua Gia Long" | Phải suy luận trên quan hệ giữa các entity |
| So sánh nhất | "tòa nhà cao nhất Hà Nội" | Cần số đo, không chỉ độ giống |

## 2. Mục tiêu

| # | Mục tiêu | Đo bằng |
|---|---|---|
| G1 | Trả đúng ảnh cho cả 3 loại câu | Recall@10 trên bộ test chính thức, theo từng loại |
| G2 | Nhanh đủ để gõ là thấy | p90/p95 độ trễ đầu-cuối tại API |
| G3 | Giải thích được vì sao ảnh được chọn | Mỗi kết quả có lý do (ý nào khớp, đường đi trên đồ thị, dữ kiện) |
| G4 | Dữ liệu luôn mới mà không tụt chất lượng | Pipeline 30 phút, cổng chất lượng chặn bản kém |
| G5 | Có người kiểm soát mọi thay đổi dữ liệu | Hàng đợi duyệt, hộp câu hỏi cho admin |

## 3. Người dùng và vai trò

| Vai trò | Cần gì | Quyền |
|---|---|---|
| Khách (chưa đăng nhập) | Xem trang giới thiệu | Bị chuyển tới trang đăng nhập khi tìm |
| Người dùng (đăng ký mở) | Tìm bằng câu, bằng ảnh, ảnh tương tự; lưu ảnh; xem và xoá lịch sử; đổi mật khẩu | `user` |
| Quản trị viên | Duyệt ảnh mới; trả lời câu hỏi của pipeline; gỡ ảnh; sửa đồ thị (nút, cạnh, tên); quản lý tài khoản; xem nhật ký | `admin` (email trong `IMGSEARCH_ADMIN_EMAILS`) |
| Công cụ nội bộ (pipeline, MCP, benchmark) | Gọi API không qua phiên đăng nhập | Service token, header `X-Imgsearch-Token` |

## 4. Phạm vi dữ liệu

- **Nguồn:** chỉ ảnh `approve = yes` của dự án lọc ảnh (`general_10m_part_03.csv`, `general_10m_part_09.csv`), cộng ảnh mới được admin duyệt trên `/admin`.
- **Quy mô (01/12/2026):** 46.494 ảnh, 5.551 địa điểm; 45.703 ảnh có mô tả do LLM nhìn ảnh viết; đồ thị khoảng 29.554 nút và 77.463 cạnh; 498 ảnh bị gỡ khỏi tìm kiếm (465 do link chết, kiểm tra 30/11).
- **Không lưu bản sao ảnh.** Trang web và bước embed đều lấy ảnh qua `image_url` gốc; `/images/<id>.jpg` chỉ redirect.
- **Kiến thức ngoài:** Wikidata, Wikipedia tiếng Việt, bài báo nguồn, danh mục đơn vị hành chính (63 tỉnh cũ và 34 tỉnh mới sau sáp nhập 2025), danh mục giáo xứ.

## 5. Tính năng

### 5.1. Người dùng

| # | Tính năng | Chi tiết | Trạng thái |
|---|---|---|---|
| F1 | Tìm bằng câu | Một ý, nhiều ý (và, hoặc, cùng với, dấu phẩy, chấm phẩy), nhiều bước (tối đa 2 bước trên đồ thị). Sửa chính tả, chấp nhận gõ không dấu | Đang chạy |
| F2 | Tìm ảnh tương tự | Từ một kết quả: dùng lại vector ảnh đã lưu trong Qdrant, không mã hoá lại (mục 12.6) | Đang chạy |
| F2b | Tìm bằng ảnh tải lên | Ảnh ≤ 10 MB, mã hoá bằng phần ảnh của SigLIP2 xuất sang ONNX, chạy cả nơi không có PyTorch (mục 12.6) | Đang chạy |
| F3 | Lý do cho từng ảnh | Ý nào của câu được đáp ứng, đường đi trên đồ thị, dữ kiện (số đo, năm xây…) | Đang chạy |
| F4 | Chế độ địa chính | `cu` (63 tỉnh), `moi` (34 tỉnh), `cu_moi` (mặc định: cũ trước, mới bổ sung phần còn lại) | Đang chạy |
| F5 | Câu so sánh nhất | "<loại> cao / lớn / dài / cổ nhất": xếp theo số đo (Wikidata trước, bài báo sau) đúng loại được hỏi, thêm 3 nơi lớn nhất từ đồ thị khi tìm kiếm bỏ sót | Đang chạy |
| F6 | Gợi ý khi gõ | `/api/suggest` | Đang chạy |
| F7 | Tài khoản | Đăng ký, đăng nhập (mật khẩu hoặc Supabase), lưu ảnh, lịch sử tìm, đổi mật khẩu | Đang chạy |
| F8 | Tìm có LLM hỗ trợ | `/search/agent`: LLM (endpoint tương thích OpenAI, khoá trong biến `OPENAI_*`) tách và viết lại câu dài; có hạn mức chi phí; lỗi hoặc hết hạn mức thì quay về tìm thường | Đang chạy |

### 5.2. Quản trị

| # | Tính năng | Chi tiết | Trạng thái |
|---|---|---|---|
| A1 | Duyệt ảnh mới | Hàng đợi `incoming`: quét thư mục, tải CSV lên, duyệt hoặc loại từng ảnh, nhập hàng loạt | Đang chạy |
| A2 | Hộp câu hỏi của pipeline | `review/{queue}`: pipeline hỏi khi số ảnh giảm mạnh, chất lượng tụt, dữ kiện mâu thuẫn; admin trả lời, xuất và nhập CSV | Đang chạy |
| A3 | Gỡ ảnh | Ẩn hoặc hiện lại một ảnh; ảnh link chết tự vào đây | Đang chạy |
| A4 | Sửa đồ thị | Tìm nút, xem lân cận, thêm, sửa, xoá nút và cạnh (truy vấn Neo4j) | Đang chạy |
| A5 | Thống kê ảnh | Số ảnh theo entity, lịch sử thay đổi, xuất CSV | Đang chạy |
| A6 | Tài khoản và nhật ký | Tạo, sửa, xoá tài khoản; xem `audit_log` | Đang chạy |
| A7 | Nạp lại dữ liệu | `/admin/reload` sau mỗi lần pipeline chạy xong | Đang chạy |

### 5.3. Hệ thống

| # | Tính năng | Chi tiết | Trạng thái |
|---|---|---|---|
| S1 | Cập nhật tự động | Pipeline 30 phút một lần, chỉ xử lý phần thay đổi | Đang chạy (máy local) |
| S2 | Cổng chất lượng | Recall@10 trên `testset_chot` không được tụt so với mốc đã chấp nhận; tụt thì giữ bản cũ và hỏi admin | Đang chạy |
| S3 | Mô tả ảnh bằng LLM | Gemini Flash nhìn ảnh viết mô tả, ghép vào văn bản tìm kiếm | Đang chạy |
| S4 | Kiểm tra link ảnh | Link chết thật (kiểm lại bằng curl) vào phần gỡ ảnh | Đang chạy |
| S5 | Giảm tải khi quá tải | Bỏ nhánh chậm, trả kết quả từ các nhánh còn lại, đánh dấu `degraded` | Đang chạy |

## 6. Yêu cầu phi chức năng

### 6.1. Chất lượng và tốc độ

| Hạng mục | Mục tiêu | Đo được (bộ `testset_chot_v2`, 760 câu, 46.494 ảnh; lần chạy tốt nhất `chot_v2r2_20261201`) | Đạt? |
|---|---|---|---|
| Recall@10 tổng | **≥ 0,90** (nâng từ 0,85 ngày 01/12) | 0,916 | Đạt |
| Recall@10 một ý | ≥ 0,90 | 0,889 (tên riêng 1,000 / 0,989; thuộc tính 0,921; **mô tả hình ảnh 0,647**) | Chưa |
| Recall@10 nhiều ý | ≥ 0,90 | 0,883 (Hit@10 1,000; độ phủ ý 0,941; yếu nhất “A và B” 0,827, “A; B” 0,844) | Chưa |
| Recall@10 nhiều bước | ≥ 0,90 | 0,944 (15 dạng; thấp nhất “place + modifier” 0,868) | Đạt |
| Hit@10 tổng | Tham khảo | 0,992 | |
| Độ trễ, 1 request | p90 ≤ 300 ms, p95 ≤ 500 ms | p50 104, p90 172, p95 190 ms (30/11, cache lạnh, 16 CPU không GPU, client cùng máy) | Đạt |
| Độ trễ, 10 đồng thời | Tham khảo | p90 952 ms, 25% `degraded` | |
| Tìm có LLM | p90 < 3 s | Chưa đo p90; một lượt gọi LLM ngắn khoảng 2,3 s (02/12) | Chưa đo |

**Định nghĩa** (`be/src/imgsearch/eval/metrics.py`):
- **Recall@10:** số ảnh đúng trong top 10 chia cho min(10, số ảnh đúng).
- **Hit@10:** tỉ lệ câu có ít nhất một ảnh đúng trong top 10.
- **Độ phủ ý:** với câu nhiều ý, tỉ lệ ý có ít nhất một ảnh đúng trong top 10.

**Quy tắc đo:**
- Chỉ báo cáo trên bộ test chính thức. Bộ cũ giữ lại nhưng không báo.
- Mọi số độ trễ phải kèm quy mô kho ảnh, số request đồng thời, phần cứng, vị trí client, trạng thái cache và tỉ lệ lỗi / `degraded`.

### 6.2. Khác

| Hạng mục | Yêu cầu |
|---|---|
| Ổn định | Cùng câu, cùng dữ liệu thì cùng kết quả giữa các lần khởi động (đã sửa lỗi phụ thuộc `PYTHONHASHSEED`, 30/11) |
| Khởi động | Trên Heroku phải mở cổng `$PORT` trong 60 giây |
| Bảo mật | Phiên lưu ở PostgreSQL; CSRF cho request đổi dữ liệu; CSP nghiêm ngặt, `no-referrer`; cookie `Secure` khi chạy online; không bao giờ log mật khẩu hoặc khoá |
| Riêng tư | Lịch sử tìm của ai người đó xem và xoá được |
| Mã nguồn | Mỗi file code dưới 300 dòng |
| Cấu hình | Một file `.env` cho toàn dự án; không đưa lên git |

## 7. Ngoài phạm vi

- Tự duyệt ảnh: việc này thuộc dự án lọc ảnh và admin.
- Lưu hoặc phục vụ bản sao ảnh; CDN.
- Đồ thị quá 2 bước.
- Ứng dụng di động riêng.

## 8. Quy tắc đã chốt

- Không xoá hoặc gộp dữ liệu khi admin chưa đồng ý. Thêm thuộc tính thì được.
- Ảnh từ báo vẫn giữ (chấp nhận logo báo); chỉ loại ảnh quảng cáo và ảnh có số điện thoại.
- Mỗi file code dưới 300 dòng.
- Lên GitHub chỉ có `be/`, `fe/`, `deploy/`, `README.md`, `docs/PRD.md`, `docs/ARCHITECTURE.md`. Không đưa dữ liệu, test và luồng offline.
- Reranker giữ tắt: A/B 30/11 cho Recall@10 0,856 khi bật so với 0,875 khi tắt, và p90 323 ms.

## 9. Rủi ro và việc còn mở

| Rủi ro / việc | Ảnh hưởng | Hướng xử lý |
|---|---|---|
| Recall một ý (0,889) và nhiều ý (0,883) dưới 0,90 | Chưa đạt G1 cho từng loại | Nhiều ý: chia suất top 10 theo ý. Mô tả hình ảnh: tách lỗi do thiếu nhãn với lỗi tìm sai, có thể cần chấm thêm |
| Nhãn câu mô tả hình ảnh chỉ gồm ảnh đã được chấm | Recall bị tính thấp hơn thực tế | Chấm thêm các ảnh hệ thống trả về mà chưa ai xem |
| Tài khoản Heroku chỉ dùng được tối đa Standard-2X (1 GB RAM); Performance cần “lịch sử thanh toán” (`verifiedplus_required`) | App cần khoảng 2,5 GB nên chưa chạy được trên Heroku | Gửi ticket Heroku Support xin bật Performance dyno; image đủ tính năng đã nằm sẵn trên registry |
| Heroku không có ổ đĩa lâu dài | Mỗi lần dữ liệu vector đổi phải build lại image (khoảng 8–9 GB) | Xếp lớp data trước code trong Dockerfile; về lâu dài dùng Qdrant Cloud hoặc VM có ổ đĩa |
| Neo4j Aura Free, Prisma Postgres dùng thử | Có hạn mức và hạn dùng | Đồ thị vẫn dựng lại được từ JSONL; Neon có bản dump trong `db/backup/` |

---

# B. Kiến trúc chi tiết

## 10. Tổng thể

```mermaid
flowchart LR
    subgraph SRC["Nguồn"]
        LA["Dự án lọc ảnh<br/>(CSV duyệt, HTML bài, NER, incoming/)"]
        EXT["Wikidata · Wikipedia · Gemini"]
    end
    subgraph OFF["Offline (máy local, 30 phút)"]
        UP["offline/update.sh"]
    end
    subgraph STORE["Kho"]
        FS[("File db/<br/>bản ghi, đồ thị JSONL, mô hình")]
        QD[("Qdrant<br/>images_v1 · images_v1_desc · passages_v1")]
        PG[("PostgreSQL (Neon)<br/>người dùng, phiên, duyệt, bản phục vụ")]
        NJ[("Neo4j (Aura)<br/>đồ thị cho admin")]
    end
    subgraph ON["Online"]
        API["FastAPI imgsearch<br/>hiểu câu · encoder ONNX · trộn RRF"]
        WEB["Web React (fe/web)"]
    end
    LA --> UP
    EXT --> UP
    UP --> FS & QD & PG & NJ
    UP -- "/admin/reload" --> API
    WEB --> API
    API --> QD & PG & NJ
    API --> FS
```

| Thư mục | Vai trò |
|---|---|
| `fe/` | React 18 + Vite + Tailwind + Motion. Các trang: giới thiệu, đăng nhập, tìm kiếm, admin. Bản build nằm ở `fe/web/`, API phục vụ luôn |
| `be/` | Package Python `imgsearch` (`be/src`): API, tìm kiếm, và các module build mà pipeline offline dùng lại |
| `db/` | `docker-compose.yml` (PostgreSQL, Qdrant, Neo4j cho máy local) và toàn bộ dữ liệu chạy |
| `offline/` | `update.sh` và `input/` (file người điền: địa chỉ, giáo xứ, nhóm nhãn, câu đã chấm) |
| `deploy/` | Cấu hình các nơi triển khai: Heroku, Docker Compose (local, Oracle), Vercel, Netlify, HuggingFace Space |

## 11. Mô hình dữ liệu

### 11.1. Bản ghi ảnh

Mỗi ảnh là một bản ghi trong `db/current/` và `serving_images` (PostgreSQL), gồm:

- **Định danh:** `image_id`, `image_url`, URL bài báo, `tenant_id`.
- **Văn bản:** caption, tên entity và các tên phụ, mô tả do LLM viết.
- **Phân loại:** loại địa điểm (`leaf_label`).
- **Địa chính:** cả cũ và mới, ở cấp xã / huyện / tỉnh.
- **Thuộc tính:** số đo, năm xây, lớp (ví dụ cấp sân bay).
- **Hash nội dung:** giữ ổn định, nên chạy lại pipeline không phải embed lại ảnh cũ.

### 11.2. Qdrant

| Collection | Vector | Mô hình | Kích thước | Dùng cho |
|---|---|---|---|---|
| `images_v1` | `cap` (dense, cosine) | `multilingual-e5-small` | 384 | Câu so với caption, tên và mô tả của ảnh |
| `images_v1` | `img` (dense, cosine) | `siglip2-base-patch16-256` | 768 | Câu (phần text của SigLIP2) so với nội dung ảnh |
| `images_v1` | `bm25` (sparse, IDF) | BM25 | n/a | Tên riêng, từ hiếm |
| `images_v1_desc` | dense | e5-small | 384 | Nhánh mô tả LLM (đang tắt: `IMGSEARCH_DESC_WEIGHT=0`) |
| `passages_v1` | dense | e5-small | 384 | Đoạn văn kiến thức (Wikipedia, bài báo) cho câu cần kiến thức |

Payload có `tenant_id`, `entity_ids` và các trường lọc. Ảnh bị gỡ được loại bằng `must_not HasId`.

### 11.3. Đồ thị tri thức

- **Dựng:** từ `db/graph2/`, rồi `graph2.legacy` chuyển sang `db/graph/*.jsonl`. File JSONL là nguồn gốc.
- **Nút:** địa điểm, người, đơn vị hành chính (cũ và mới), danh mục, giáo phận / giáo xứ.
- **Cạnh:** nằm ở, thuộc, con của, xây bởi, thờ, an táng tại…
- **Nguồn quan hệ:** tên địa điểm (phần trong ngoặc và sau dấu gạch), Wikidata (hàng xóm tới 2 bước), bài báo (NER rồi Gemini trích quan hệ), danh mục.
- **Khi chạy:** API nạp JSONL vào bộ nhớ (`IMGSEARCH_GRAPH_BACKEND=memory`) để tìm kiếm. Neo4j chỉ phục vụ trang sửa đồ thị của admin.

### 11.4. PostgreSQL

| Bảng | Nội dung |
|---|---|
| `users`, `sessions` | Tài khoản (vai trò `user` / `admin`) và phiên đăng nhập |
| `audit_log` | Mọi thao tác của admin |
| `review_items` | Hộp câu hỏi của pipeline |
| `incoming_*` | Ảnh mới chờ duyệt |
| `hidden_images` | Ảnh bị gỡ (admin gỡ hoặc link chết) |
| `entity_corrections` | Đính chính tên địa điểm |
| `saved_images`, `search_history` | Dữ liệu cá nhân của người dùng |
| `serving_*` | Bản phục vụ của ảnh, entity, thuộc tính, wiki, để API không phải đọc file khi chạy online |

## 12. Luồng tìm kiếm

```mermaid
sequenceDiagram
    participant U as Web
    participant A as API /search
    participant P as Hiểu câu
    participant E as Encoder ONNX
    participant G as Đồ thị (RAM)
    participant Q as Qdrant
    U->>A: q, k=10, dia_chinh
    A->>A: Cache kết quả (LRU 5.000)
    A->>P: sửa chính tả, tách ý, nhận entity, định tuyến
    P->>G: kế hoạch nhiều bước (≤ 2 bước)
    G-->>P: entity đích, đường đi
    P->>E: mã hoá từng ý (e5-small, SigLIP2 text)
    E-->>P: vector (cache LRU 10.000)
    P->>Q: một lần gọi, nhiều nhánh (cap, img, bm25, lọc entity)
    Q-->>A: danh sách theo nhánh
    A->>A: trộn RRF theo loại câu, chia suất theo ý
    A-->>U: top 10 + lý do + timings_ms
```

### 12.1. Hiểu câu, không dùng LLM

1. **Chính tả** (`search/spelling.py`): sửa lỗi gõ, thêm dấu. Bộ test lỗi gõ đạt 0,980 khi bật, 0,877 khi tắt.
2. **Phủ định:** "không phải X" loại các ảnh thuộc entity X.
3. **Tách ý** (`search/intents.py`): theo "và", "hoặc", "cùng với", dấu phẩy, chấm phẩy. Tên riêng có chứa từ nối (ví dụ "Hồ Hoàn Kiếm và đền Ngọc Sơn" khi là một tên) thì giữ nguyên.
4. **Nhận entity và địa chính** (`search/entities.py`): khớp tên, tên phụ, tên không dấu; đơn vị hành chính theo chế độ địa chính.
5. **Định tuyến** (`search/multihop.py:route`): một ý, nhiều ý, nhiều bước, hoặc so sánh nhất. Phần thân nằm ở `hop_*.py`.
6. **Kế hoạch đồ thị:** đi tối đa 2 bước từ entity nguồn theo quan hệ trong câu; mỗi ý có kế hoạch riêng.

### 12.2. Truy hồi

- **Mã hoá:** ONNX Runtime chạy ngay trong tiến trình. Batcher gom các câu đến cùng lúc; nhánh caption và nhánh ảnh dùng hàng đợi riêng.
- **Truy vấn Qdrant:** gom mọi nhánh của mọi ý vào một lần gọi `query_batch_points`.
- **Deadline nhánh ảnh:** 150 ms (`IMGSEARCH_IMG_DEADLINE_MS`). Quá hạn hoặc hàng đợi đầy thì bỏ nhánh ảnh và đánh dấu `degraded`.

### 12.3. Trộn và xếp hạng

- **RRF:** `điểm = Σ trọng_số_nhánh / (60 + hạng)`.
- **Trọng số theo loại câu:**

| Loại câu | `cap` | `bm25` | `img` |
|---|---|---|---|
| Có tên riêng | 1,0 | 2,0 | 1,0 |
| Mô tả hình ảnh | 1,0 | 0,5 | 2,0 |

- **Nhiều ý:** mỗi ý được trộn riêng, rồi chia suất để ý nào cũng có ảnh trong top 10.
- **Chế độ `cu_moi`:** kết quả theo địa chính cũ trước, ảnh mà địa chính mới thêm vào lấp phần còn lại.
- **Reranker** (cross-encoder MiniLM ONNX int8, 20 ứng viên đầu): có, nhưng tắt mặc định (xem mục 8).

### 12.4. Kết quả trả về

- Mỗi ảnh có `image_id`, `image_url` gốc, tên entity, điểm, lý do (ý khớp, đường đi trên đồ thị, dữ kiện) và cờ `degraded`.
- Kèm `timings_ms` cho từng bước.

### 12.5. Các chế độ khác

| Endpoint | Cách làm |
|---|---|
| `/search/similar` | Lấy vector `img` đã lưu của ảnh nguồn, tìm lân cận, loại chính ảnh đó |
| `/search/image` | Mã hoá ảnh tải lên bằng phần ảnh của SigLIP2 (ONNX), tìm trên vector `img` (mục 12.6) |
| `/search/agent` | LLM (endpoint tương thích OpenAI, mặc định `gpt-6-luna`) tách và viết lại câu; lỗi, hết hạn mức hoặc thiếu khoá thì quay về `/search`, kết quả ghi `agent.used` và lý do |
| Câu so sánh nhất | `kinds.py`, `search/service_modes.py`: lọc đúng loại, xếp theo số đo |

### 12.6. Tìm ảnh bằng ảnh

Hai đường, cùng một không gian vector `img` (SigLIP2, 768 chiều, cosine) đã dùng khi index ảnh:

| | Ảnh tương tự (`/search/similar`) | Ảnh tải lên (`/search/image`) |
|---|---|---|
| Đầu vào | `image_id` của một ảnh đã có trong kho | File ảnh người dùng gửi (multipart, ≤ 10 MB) |
| Lấy vector | Dùng lại vector `img` đã lưu của ảnh đó trong Qdrant, không mã hoá lại | Tiền xử lý (resize 256×256, chuẩn hoá theo `image_processor/`) rồi chạy `vision.onnx`, ra vector đã chuẩn hoá L2 |
| Truy vấn | Qdrant `query_points(using="img")` với id ảnh nguồn, loại chính ảnh đó | Qdrant `query_points(using="img")` với vector vừa tính |
| Bộ lọc | tenant, ảnh bị gỡ (giống tìm bằng chữ) | như bên trái |
| Thời gian | chỉ một lần gọi Qdrant | mã hoá khoảng 250 ms trên CPU + một lần gọi Qdrant |

**Encoder ảnh (`embed/onnx_encoders.py:OnnxImageEncoder`):**
- **Nguồn:** phần ảnh của `google/siglip2-base-patch16-256`, xuất một lần bằng `python -m imgsearch.embed.onnx_export_vision`. Bước này cần PyTorch và mạng để tải trọng số; nó so đầu ra ONNX với PyTorch trước khi giữ lại (cosine ≥ 0,9999).
- **File:** `db/models/siglip2-base/vision.onnx` (khoảng 354 MB) và `image_processor/` (cấu hình resize, chuẩn hoá).
- **Khi chạy:** chỉ cần ONNX Runtime và Pillow, không cần PyTorch hay tải gì từ HuggingFace. Vì vậy chạy được trong image Heroku.
- **Kiểm tra (02/12):** gửi lên một ảnh đã có trong kho thì ảnh đó đứng đầu với điểm 0,9936, tức vector khớp với dữ liệu đã index.
- **Dự phòng:** nếu thiếu `vision.onnx`, API dùng encoder PyTorch (`embed/encoders.py`), cần cả PyTorch lẫn trọng số.

**Lỗi trả về:**
- File không phải ảnh: **400**.
- Encoder thiếu hoặc lỗi phía server: **503** "image search unavailable", có ghi log. Trước 02/12 mọi lỗi đều thành 400 "cannot read image", nên lỗi thiếu trọng số trông như lỗi do người dùng.

## 13. API

| Nhóm | Endpoint |
|---|---|
| Tìm kiếm | `GET /search`, `/search/similar`, `/search/agent`; `POST /search/image`; bản `/api/...` tương ứng cho web; `GET /api/suggest` |
| Trang | `GET /`, `/login`, `/admin`, `/ui/`; `GET /images/{id}.jpg` (redirect về URL gốc) |
| Tài khoản | `POST /api/register`, `/api/login`, `/api/login/supabase`, `/api/logout`, `/api/me/password`; `GET /api/me` |
| Cá nhân | `GET/POST /api/me/saved`, `/api/me/saved/delete`; `GET /api/me/history`, `POST /api/me/history/delete` |
| Admin: ảnh | `/api/admin/incoming` (+ `/scan`, `/upload`), `/api/admin/images/decide`, `/import`, `/stats`, `/history`, `/entities`, `/entity`, `/export.csv`, `/images/{id}/hide`, `/api/admin/hidden` |
| Admin: hộp câu hỏi | `GET/POST /api/admin/review/{queue}`, `/import`, `/export.csv` |
| Admin: đồ thị | `/api/admin/graph/search`, `/neighborhood`, `/node` (GET/POST/PATCH/DELETE), `/edge`, `/edge/delete` |
| Admin: hệ thống | `/api/admin/users` (CRUD), `/api/admin/audit`, `POST /admin/reload` |
| Sức khoẻ | `GET /healthz`: collection, mô hình, trạng thái đồ thị, nguồn dữ liệu |

**Xác thực:**
- Web dùng cookie phiên. Mọi request đổi dữ liệu phải gửi kèm CSRF token.
- Công cụ nội bộ dùng `X-Imgsearch-Token`.
- CORS chỉ cho các origin trong `IMGSEARCH_ALLOWED_ORIGINS`.

## 14. Luồng offline

```mermaid
flowchart TB
    S0["0. Đọc câu trả lời của admin"] --> S1["1. Lấy ảnh mới, đồng bộ CSV<br/>ra danh sách mới / đổi / gỡ"]
    S1 -->|"không có gì mới"| STOP(["Dừng"])
    S1 --> S2["2. Embed caption và ảnh<br/>(tải image_url vào file tạm), thuộc tính → Qdrant"]
    S2 --> S3["3. Làm giàu: Wikidata, Wikipedia,<br/>bài báo, dữ kiện, đoạn văn"]
    S3 --> S4["4. Số đo → graph2 → JSONL → Neo4j<br/>→ bản phục vụ PostgreSQL → /admin/reload"]
    S4 --> S5{"5. Cổng chất lượng<br/>Recall@10 testset_chot"}
    S5 -->|"tụt"| ASK["Giữ bản cũ, hỏi admin"]
    S5 -->|"đạt"| S6["6. Đẩy dữ liệu lên server online"]
    S6 --> S7["7. Viết db/review/CAN_DUYET.md"]
```

- **Chỉ xử lý phần thay đổi.** Bước 3 cần mạng; lỗi ở bước này không làm dừng pipeline.
- **Chạy riêng, ngoài luồng 30 phút:**
  - mô tả ảnh bằng Gemini Flash (`external/gemini_desc.py`, dừng chờ khi hết hạn mức);
  - kiểm tra link ảnh;
  - xuất ONNX cho mô hình (`embed/onnx_export.py`).
- **Ranh giới với dự án lọc ảnh:** không import code của nhau, chỉ trao đổi qua file trong `LOC_ANH_DATA`:
  - CSV đã duyệt;
  - `.pages_raw/<sha1(url)>.html.gz`;
  - `ner_ket_qua.jsonl`;
  - thư mục `incoming/` (xong thì chuyển sang `done/` hoặc `loi/`);
  - `entity_xa_huyen_tinh_*.csv`.

## 15. Triển khai

### 15.1. Các môi trường

| Môi trường | Thành phần | Trạng thái 02/12 |
|---|---|---|
| Máy local (máy phát triển và chạy pipeline) | Docker Compose: PostgreSQL, Qdrant, Neo4j; API `imgsearch-online-api` | Qdrant, PostgreSQL chạy; API và Neo4j tắt sau demo |
| Online qua tunnel (dùng cho demo 01/12) | API local → Cloudflare quick tunnel; web trên Netlify (Vercel dự phòng); Netlify có đường dự phòng `/b/api`; `deploy/local_up.sh` trỏ web sang tunnel mới | Tắt; bật lại bằng `deploy/local_up.sh` |
| **Heroku** (quyết định 01/12) | Một dyno chạy API + Qdrant (dữ liệu nằm trong image); PostgreSQL trên Neon; Neo4j Aura; đăng nhập Supabase; LLM qua `OPENAI_*` | Image release v7 đã lên (chữ, ảnh tải lên, AI). Chưa chạy: Basic/Standard thiếu RAM (R15), Performance chờ Heroku mở khoá |
| Oracle Always Free | Compose đầy đủ + Cloudflare Tunnel | Chưa dựng |

### 15.2. Image Heroku (`deploy/heroku/`)

```mermaid
flowchart TB
    subgraph IMG["Image registry.heroku.com/img-search/web"]
        L1["python:3.12-slim + binary Qdrant 1.13.4"]
        L2["/data: mô hình ONNX (e5-small, SigLIP2 chữ + ảnh), đồ thị, thuộc tính, wiki, đoạn văn (2,6 GB)"]
        L3["/qdrant/storage: images_v1, images_v1_desc, passages_v1 (2,6 GB)"]
        L4["Thư viện Python, không có PyTorch · ONNX cho câu hỏi và cho ảnh tải lên"]
        L5["be/src, fe/web, start.sh"]
        L1 --> L2 --> L3 --> L4 --> L5
    end
    subgraph DYNO["Dyno lúc chạy (start.sh)"]
        Q["qdrant :6333 (chờ tối đa 30 s)"] --> U["uvicorn :$PORT"]
    end
    IMG --> DYNO
    U --> NEON[("Neon PostgreSQL")]
    U --> AURA[("Neo4j Aura")]
    U --> SB["Supabase Auth"]
```

- **Thứ tự lớp:** dữ liệu trước, thư viện và code sau. Sửa code thì Docker dùng lại 5 GB dữ liệu; chỉ khi index đổi mới phải chép lại.
- **Không có PyTorch:** câu hỏi (e5-small, phần chữ của SigLIP2) và ảnh tải lên (phần ảnh của SigLIP2, `vision.onnx`) đều mã hoá bằng ONNX; Dockerfile báo lỗi nếu torch lọt vào.
- **Tìm bằng AI:** khoá LLM đặt bằng biến `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `OPENAI_MODEL`, `OPENAI_BUDGET_USD` của Heroku.
- **Cấu hình:** biến môi trường của Heroku: `IMGSEARCH_PG_DSN`, `IMGSEARCH_SUPABASE_*`, `IMGSEARCH_NEO4J_*`, `IMGSEARCH_ADMIN_EMAILS`, `IMGSEARCH_ALLOWED_ORIGINS`, `IMGSEARCH_SERVICE_TOKEN`, `IMGSEARCH_RERANK=0`, `IMGSEARCH_DESC_WEIGHT=0`. Địa chỉ Qdrant cố định là `127.0.0.1` trong image.
- **Cập nhật dữ liệu:** `bash deploy/heroku/build.sh` gom dữ liệu, chép Qdrant từ container local, build, đẩy và release.
- **Đẩy image:** dùng `docker buildx` với `oci-mediatypes=false` và tắt provenance/SBOM. `docker push` của Docker 29 gửi OCI index kèm attestation và registry Heroku trả `unsupported` (02/12).
- **Khởi động:** `IMGSEARCH_BACKGROUND_START=1` mở cổng ngay (khoảng 15 s) và nạp dữ liệu chạy nền (khoảng 110 s), trả 503 trong lúc nạp; đáp ứng giới hạn 60 s của Heroku.
- **RAM (đo 02/12):** tiến trình API khoảng 2,2 GB, gồm 2 mô hình + 2 tokenizer khoảng 1,2 GB (riêng tokenizer SigLIP2 khoảng 300 MB) và dữ liệu khoảng 0,8 GB; Qdrant thêm khoảng 0,3 GB. Cần dyno ≥ 2,5 GB (Performance-M sát mức, Performance-L thoải mái).
- **Bản int8 cho máy nhỏ:** `IMGSEARCH_ONNX_VARIANT=int8` dùng `model.int8.onnx` / `vision.int8.onnx` (SigLIP2 chữ 1.077 → 269 MB, ảnh 354 → 94 MB). RAM chỉ giảm từ khoảng 2,5 xuống 2,0 GB vì tokenizer và dữ liệu không đổi, nên vẫn không vừa 1 GB. Chưa đo chất lượng của bản int8.
- **Giới hạn của Heroku:** phải mở cổng trong 60 giây (R10); không có ổ đĩa lâu dài, nên mọi ghi của Qdrant mất khi dyno khởi động lại. Điều này chấp nhận được vì Qdrant online chỉ đọc.

### 15.3. Sao lưu

- **Neon:** dump `db/backup/neon_imagesearch_20261201.dump` (20 bảng), đã khôi phục thử sang Prisma Postgres; số dòng khớp.
- **Đồ thị:** dựng lại được từ `db/graph/*.jsonl` bằng `imgsearch.graph.neo4j_load`.
- **Qdrant:** dựng lại được từ `db/embeddings/`.

## 16. Bảo mật

- **Mật khẩu:** scrypt (n=2^15, r=8, p=1, salt 16 byte), tối thiểu 10 ký tự.
- **Phiên:** token ngẫu nhiên 32 byte trong cookie `HttpOnly`, `SameSite=Strict`, `Secure` khi chạy online; PostgreSQL chỉ lưu SHA-256 của token.
- **Request đổi dữ liệu:** phải có CSRF token.
- **Header phản hồi:** CSP nghiêm ngặt, `Referrer-Policy: no-referrer`.
- **Admin:** mọi thao tác ghi vào `audit_log`; quyền admin chỉ cấp theo danh sách email.
- **Khoá và mật khẩu:** chỉ nằm trong `.env` hoặc biến môi trường của nền tảng; không vào git, log hay image.
- **Kho dữ liệu local** chỉ nghe trên `127.0.0.1`. Online không mở cổng database ra ngoài.

## 17. Đánh giá

| Bộ test | Nội dung | Dùng cho |
|---|---|---|
| `testset_chot_v2_scored.jsonl` | 760 câu: một ý 120 (tên thường, tên có tiền tố, thuộc tính, mô tả hình ảnh); nhiều ý 240 (8 dạng nối); nhiều bước 400 | **Chính thức** |
| `testset_coverage_v1` | 196 câu phủ đủ trường hợp | Kiểm tra độ phủ (0,904) |
| `testset_knowledge_v1` | 161 câu cần kiến thức | Câu hỏi kiến thức |
| `eval/typos.py` | Câu gõ sai | Sửa chính tả |

- **Lệnh:** `python -m imgsearch.eval.intent_bench --testset <bộ> [--quality-only] --out <tên>.json`.
- **Trượt khi:** tổng hoặc bất kỳ loại nào dưới 0,90, hoặc p90/p95 vượt mục tiêu.
- **Kết quả từng câu:** ghi vào `<tên>.perquery.jsonl` (ảnh trả về, ảnh đúng, recall) để soi câu trượt.
- **Nhãn:** nhãn nhiều bước lấy từ chính đồ thị, nên chỉ đo khâu hiểu câu và xếp hạng, không đo độ đầy đủ của đồ thị. Nhãn mô tả hình ảnh gồm ảnh người đã chấm, phần còn lại do Claude chấm.

## 18. Vận hành

| Việc | Cách làm |
|---|---|
| Chạy local | `docker compose -f db/docker-compose.yml --env-file .env up -d`, rồi `be/run_api.sh` (đặt `OPENBLAS_NUM_THREADS=1`) |
| Nạp lại sau pipeline | `POST /admin/reload` (pipeline tự gọi) |
| Deploy Heroku | `bash deploy/heroku/build.sh` |
| Kiểm tra | `GET /healthz`; log Heroku; `db/review/CAN_DUYET.md` |
| Nhật ký dự án | `scripts/project_log.py`, ghi vào `logs/prompts/` |

## 19. Giới hạn hiện tại và hướng mở rộng

| Hiện tại | Khi lớn lên |
|---|---|
| Một tiến trình API, cache LRU trong tiến trình | Nhiều tiến trình sau load balancer, cache Redis |
| Qdrant nằm trong image Heroku | Qdrant Cloud hoặc máy có ổ đĩa lâu dài; cập nhật không cần build lại image |
| ONNX trên CPU | GPU + Triton, dynamic batching |
| Embed tuần tự | Hàng đợi tải song song theo từng site |
| Pipeline là script shell + timer | Airflow hoặc Dagster |
| Docker Compose / một dyno | Kubernetes |
