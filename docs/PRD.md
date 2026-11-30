# PRD: Dấu Việt, tìm ảnh địa điểm Việt Nam

Phiên bản 29/11/2026. Kiến trúc kỹ thuật ở `ARCHITECTURE.md`.

## 1. Vấn đề

Hàng chục nghìn ảnh địa điểm Việt Nam (nhà thờ, chùa, lăng, cầu, chợ, cửa hàng…) đã được người duyệt chọn lọc từ báo điện tử. Người dùng cần tìm đúng ảnh bằng một câu tiếng Việt tự nhiên, kể cả khi câu gồm nhiều ý hoặc phải suy luận qua quan hệ ("lăng của con vua Gia Long"). Tìm theo tên file hay từ khoá đơn thuần không làm được việc này.

## 2. Người dùng

| Vai trò | Cần gì |
|---|---|
| Người dùng (đăng ký mở) | Gõ câu, nhận 10 ảnh đúng nhất kèm lý do; tìm bằng ảnh; lưu ảnh; xem lịch sử tìm |
| Quản trị viên | Duyệt ảnh mới trước khi vào hệ thống, trả lời các câu hỏi của pipeline, gỡ ảnh, quản lý tài khoản, đính chính tên địa điểm |
| Công cụ nội bộ (pipeline, MCP, benchmark) | Gọi API bằng service token |

## 3. Phạm vi dữ liệu

- Chỉ ảnh `approve = yes` do dự án lọc ảnh riêng (`../loc_anh`) bàn giao: file `general_10m_part_03.csv`, `general_10m_part_09.csv` cộng ảnh mới đã được duyệt ở `/admin`.
- Hiện có 46.494 ảnh và 5.551 địa điểm (entity).
- Không lưu bản sao ảnh: trang hiển thị và bước embed đều lấy ảnh qua `image_url` gốc.

## 4. Tính năng

| # | Tính năng | Trạng thái |
|---|---|---|
| F1 | Tìm bằng câu (text-to-image), ba loại câu: một ý, nhiều ý, nhiều bước (multi-hop, tối đa 2 bước trên đồ thị) | Đang chạy |
| F2 | Tìm bằng ảnh tải lên, và "tìm ảnh tương tự" từ một kết quả | Đang chạy |
| F3 | Lý do cho từng ảnh: đường đi trên đồ thị, dữ kiện, ý nào của câu được đáp ứng | Đang chạy |
| F4 | Hai chế độ địa chính: cũ và mới (sau sáp nhập 2025), mặc định là mới | Đang chạy |
| F5 | Đăng nhập, phân quyền user/admin, CSRF, CSP nghiêm ngặt | Đang chạy |
| F6 | Admin: hàng đợi "Duyệt ảnh mới", hộp câu hỏi của pipeline, gỡ ảnh, đính chính tên, tài khoản | Đang chạy |
| F7 | Cập nhật tự động 30 phút một lần, có cổng chất lượng; chất lượng tụt thì giữ bản cũ và hỏi admin | Đang chạy |
| F8 | Tìm kiếm có LLM hỗ trợ (`/search/agent`): tách và viết lại câu, lỗi thì quay về tìm thường | Có code, chờ khoá API đúng |
| F9 | Bản online trên server Oracle | Có script, chưa dựng server |

## 5. Yêu cầu phi chức năng

| Hạng mục | Mục tiêu | Đo được 29/11 (bộ test chính thức `testset_chot`, 761 câu, cache lạnh, 1 request) |
|---|---|---|
| Chất lượng | Recall@10 > 0,85 trên toàn bộ bộ test | 0,871: một ý 0,838, nhiều ý 0,828, nhiều bước 0,906; Hit@10 0,986. **Đạt** |
| Tốc độ | p90 ≤ 300 ms, p95 ≤ 500 ms, đo đầu-cuối tại API | p50 60 ms, p90 102 ms, p95 112 ms. **Đạt** |
| Online (2 nhân ARM, mô phỏng) | Cùng mục tiêu | Recall@10 0,865, p90 230 ms (deadline nhánh ảnh 150 ms) |
| Agentic | p90 < 3 s | Chưa đo |

- Quá tải: bỏ nhánh chậm, trả kết quả từ các nhánh còn lại, đánh dấu `degraded`.
- Mọi số đo chỉ báo trên một bộ test chính thức (`testset_chot.jsonl`). Các bộ cũ vẫn giữ nhưng không báo cáo.

## 6. Ngoài phạm vi

- Tự duyệt ảnh. Việc duyệt thuộc dự án lọc ảnh và admin.
- Lưu hoặc phục vụ bản sao ảnh. Hiện chưa có CDN.
- Đồ thị quá 2 bước.

## 7. Quy tắc đã chốt

- Không xoá hoặc gộp dữ liệu khi admin chưa đồng ý. Thêm thuộc tính thì được.
- Ảnh từ báo vẫn giữ (logo báo chấp nhận được); chỉ loại ảnh quảng cáo và ảnh có số điện thoại.
- Toàn dự án dùng một file `.env`. Lên GitHub chỉ có code `be/`, `fe/`, `deploy/` cùng `README.md` và hai tài liệu này; không đưa lên dữ liệu, test và luồng offline.
