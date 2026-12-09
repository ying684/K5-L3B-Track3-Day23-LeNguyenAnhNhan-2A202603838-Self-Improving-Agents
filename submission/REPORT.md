# Báo cáo quyết định

## Điều kiện đo

| Mục | Ghi nhận |
|---|---|
| Mode và model thực dùng | _(điền)_ |
| Lý do chọn ngưỡng trước val | Giữ bộ ngưỡng trong `PREREG.template.json` và chốt trước khi tạo ứng viên v1: `min_net_gain = 4` đòi hỏi tăng ròng tối thiểu 10 pp trên 40 cặp val để tránh nhiễu 1–2 bài; `max_broken = 2` chặn phương án tăng điểm nhờ đổi lấy nhiều hồi quy; `max_protected_broken = 0`, `max_critical = 0` và `smoke_required = 3` là mức bắt buộc để không làm hỏng nhóm bài quan trọng hoặc phát hành bản lỗi; `max_token_increase_pct = 20` hạn chế việc nhồi dài prompt; đặt `require_significance = false` với `alpha = 0.10` vì cỡ mẫu n = 40 khá nhỏ, vẫn tính và báo đầy đủ `p_value` cùng CI 90 %. |
| Có dùng ứng viên mẫu hoặc sửa tay không | _(điền)_ |

## Bảng từ bằng chứng

Chạy `python run.py report-tables` để sinh bảng sau. Không sửa tay.

<!-- tables:auto -->
| Chỉ số | Kết quả |
|---|---|
| Cấu hình khóa, ứng viên và cụm dev | _(điền)_ |
| Dự đoán, bảng ghép cặp và thống kê | _(điền)_ |
| Token, quyết định và rollback | _(điền)_ |
<!-- /tables:auto -->

## Lập luận

| Mục | Phân tích |
|---|---|
| Mỗi câu thêm vào dựa trên bằng chứng dev nào (task_id, bạn thấy gì) | _(điền)_ |
| Quyết định là gì, mỗi lý do ứng với ngưỡng nào | _(điền)_ |
| Δpass và Δtoken: dự đoán so với đo thật | _(điền)_ |
| Bài nào đổi đạt/trượt, thuộc nhóm lỗi nào. Nêu ít nhất một bài bị làm hỏng (c), nếu không có ghi c = 0 | _(điền)_ |
| Val còn hạn chế gì (ít mẫu, thiên lệch khi chọn ứng viên) | _(điền)_ |
| Held-out so với val, chưa có thì ghi CHƯA ĐO | _(điền)_ |
| Bước tiếp theo và cách kiểm chứng | _(điền)_ |
