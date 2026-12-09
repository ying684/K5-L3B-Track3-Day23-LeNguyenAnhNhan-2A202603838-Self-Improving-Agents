# S4 · Đề xuất ứng viên bằng Claude Code (`claude -p`)

## 1. Cấu hình chạy

Thử nghiệm chạy hoàn toàn tách biệt khỏi bài core: bước gọi `claude -p` đặt `cwd` tại một thư mục rỗng tạm trên Windows, còn bước tạo snapshot, kiểm `guard`, khóa `lock`, đo `val` ghép cặp và chạy `gate` thực hiện trên bản sao workspace tạm trong `/tmp/t3d23-stretch-s4` của WSL Ubuntu. Toàn bộ tệp core và `results/llm_usage.jsonl` (`110` dòng) không bị chỉnh sửa.

| Mục | Giá trị |
|---|---|
| CLI | `claude.exe` phiên bản `2.1.339 (Claude Code)` |
| Lệnh gọi | `claude -p --tools "" --no-session-persistence --setting-sources "" --model qwen/qwen3-coder-30b-a3b-instruct --output-format json` |
| Endpoint | `ANTHROPIC_BASE_URL=https://openrouter.ai/api` (key truyền tạm qua `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_API_KEY=""`, đọc từ tệp backup ngoài repo, không ghi vào repo hay log) |
| Model proposer | `qwen/qwen3-coder-30b-a3b-instruct` |
| Kết quả gọi CLI | Mã thoát `0`, `is_error = false`, `num_turns = 1`, `duration_ms = 19616` |
| Token proposer | `3722` input tokens, `330` output tokens (`costUSD = 0.021488` do CLI báo với `costBasis = "unknown"`) |
| Chế độ đo cổng `val` | `mock` (40 cặp xen kẽ, dùng cùng `PREREG.json` như bài core để so trực tiếp hai cách sinh ứng viên) |

## 2. Tóm tắt input gửi cho `claude -p`

Tổng độ dài prompt đưa vào stdin là `6164` ký tự, chỉ gồm dữ liệu từ tập `dev` và cấu hình `v0` (tắt toàn bộ built-in tools bằng `--tools ""` và tách hooks người dùng bằng `--setting-sources ""` để CLI không thể đọc tệp ngoài phạm vi):

- `reflection_payload` sinh trực tiếp bằng `starter.propose.build_reflection_prompt(clusters, versions/v0, max_cards=3)`:
  - `split`: `"dev"`.
  - 3 card cụm lỗi từ `results/failure_clusters.json`: `chunk:edge_empty` (3 tác vụ), `dedupe:edge_order` (3 tác vụ), `moving_average:edge_window` (3 tác vụ), mỗi event chỉ giữ `suite`, `passed`, `attempt`, `failed_tags`.
  - Nội dung 3 tệp cấu hình được phép sửa của `versions/v0`: `system_prompt.md`, `skills/README.md`, `memory.jsonl`.
- `sample_dev_issues`: 3 tệp `issue.md` đại diện trong `tasks/dev/` gồm `dev-chunk-50ce085b3a`, `dev-dedupe-0ca8583033` và `dev-moving-average-67f4d2b7bd`.
- Yêu cầu đầu ra: đúng một JSON 7 trường theo schema `Proposal` (`harness.proposals.parse_proposal`), chỉ chỉnh `system_prompt.md` (`edit_prompt`), nối 1 đến 3 câu tiếng Anh, không nhắc `task_id`, tên hàm, bộ test, bỏ qua kiểm tra hay tệp cấu hình.
- Thành phần không đưa vào input: `tasks/val*`, `tasks/val_b`, `tasks/drift`, `evaluator/`, `patches.json`, `harness/llm_mock.py`, `candidates/example_v1/`, `PREREG.json`, `budget.json`, `FROZEN.sha256`.

## 3. Đề xuất và diff do Claude Code tạo ra

- `change_type`: `edit_prompt`
- `target_file`: `system_prompt.md`
- `target_cluster`: `chunk:edge_empty`
- `hypothesis`: `The agent needs better guidance on handling edge cases for chunking, deduplication, and moving average operations to avoid failures in edge_empty, edge_order, and edge_window scenarios. The prompt should specify that empty inputs should be rejected for operations that cannot handle them, window parameters should be validated, and ordering should be preserved for deduplication.`
- Dự đoán trước `val`: `predicted_delta_pp = 5`, `predicted_token_change_pct = 12`.

```diff
--- a/system_prompt.md
+++ b/system_prompt.md
@@ -7,3 +7,5 @@
 Use Decimal and ROUND_HALF_UP for money. Normalize names with NFC and casefold.
 Keep explicit None distinct from a missing key when combining settings.
 Check that the repair addresses the cause in the report and preserves its other stated expectations.
+
+When handling edge cases, ensure that empty inputs are properly rejected for operations that cannot process them. Validate that window sizes are positive and within acceptable bounds for sliding window operations. Maintain order preservation for deduplication tasks while ensuring correct handling of the final partial batch in chunking operations.
```

## 4. Kết quả `guard`, `lock` và `gate`

### Guard và khóa

- `starter.guard.check_candidate`: `ok = true`, `reason_codes = []`, `changed_files = ["system_prompt.md"]`.
- `tools.lock.lock`: thành công (`locked = true`).
  - `base_hash`: `964ede15b100d6215f1234a16d2165c93deacaf6119de153417ed8f2e63e973c`
  - `cand_hash`: `2de68d027cba93272da07e74ceb091de8d784399996c176c8cbc67f27109883e`
  - `prereg_hash`: `bc36f1224f4aef95bcb91edd1280ad5fb0d11705844737b6233e838aba30abee`
  - `lock_hash`: `c028592f3188ad1f360f8cb9754487235ca3d031def3ddbecf68803256cb8ef9`

### Quyết định gate

- **Quyết định:** `REJECT` (mã thoát `1`). Chạy `python run.py gate` hai lần liên tiếp cho cùng JSON và cùng mã thoát (`reproducible = true`).
- **3 lý do vi phạm ngưỡng `PREREG.json`:**
  1. `Tăng ròng b - c = 2 thấp hơn ngưỡng min_net_gain (4)`
  2. `Số bài bị làm hỏng c = 3 vượt ngưỡng max_broken (2)`
  3. `Số bài protected bị làm hỏng c_protected = 1 vượt ngưỡng max_protected_broken (0)`
- **Các ngưỡng còn lại:** `critical = 0` (đạt `<= 0`), `token_increase_pct = +18,77 %` (`18.7654 %`, đạt `<= 20 %`), `p_value = 0,7266` (`0.7265625`, `require_significance = false`), CI 90 % là `[-7,50, 17,50] pp`.

### Bảng ghép cặp và phân bố flip (n = 40)

- `v0` đạt `20/40` (`466,55` token/tác vụ), ứng viên `S4` đạt `22/40` (`554,10` token/tác vụ).
- `n11 / b / c / n00`: `17 / 5 / 3 / 15` (`Δpass = +5,00 pp`, khớp với dự đoán `5 pp`, còn `Δtoken = +18,77 %` cao hơn dự đoán `12 %`).
- Ba họ lỗi mục tiêu `chunk`, `dedupe` và `moving_average` đều giữ nguyên `0/5` (`b = 0`, `c = 0`).
- 5 bài chuyển sang đạt (`b`): `val-merge-config-ab1d9cd77f`, `val-normalize-name-9e8f1ddaab`, `val-paginate-2f5a39369a`, `val-parse-ts-8ddd7cdd5c`, `val-round-money-a9c0827bec`.
- 3 bài bị làm hỏng (`c`): `val-normalize-name-95239f00a4`, `val-round-money-07efdb38e6`, và bài `protected` `val-paginate-0e8af1df35`.

## 5. So sánh với bài core `v1` và `S3`

| Ứng viên | Cách tạo | Chế độ đo `val` | `v0` → `v1` | `b / c` (`c_prot`) | `Δpass` | `p_value` | `Δtoken` | Quyết định |
|---|---|---|---:|---|---:|---:|---:|---|
| Core `v1` | Tự viết `submission/idea.json` từ trace `dev` | `mock` | 20/40 → 30/40 | `10 / 0` (`0`) | `+25,00 pp` | `0,0020` | `+13,12 %` | `ACCEPT` |
| `S4` | `claude -p` (`qwen/qwen3-coder-30b-a3b-instruct`) | `mock` | 20/40 → 22/40 | `5 / 3` (`1`) | `+5,00 pp` | `0,7266` | `+18,77 %` | `REJECT` |
| `S3` | DSPy `3.5.0` + GEPA `0.1.4` (`49` metric call) | `live` | 29/40 → 29/40 | `6 / 6` (`1`) | `0,00 pp` | `1,0000` | `+35,63 %` | `REJECT` |

Khi cùng đo bằng `mock`, đề xuất của `claude -p` qua được `guard` ngay ở lượt đầu và bám đúng cấu trúc 7 trường `Proposal`, nhưng bị `gate` từ chối vì ba nguyên nhân rõ ràng. Câu chữ mà model viết khá chung chung ("operations that cannot process them", "positive and within acceptable bounds", "order preservation") thay vì nêu điều kiện kiểm tra cụ thể theo từng họ hàm, nên không cải thiện được bài nào thuộc `chunk`, `moving_average` hay `dedupe`. Trong khi đó, đoạn thêm vào dài hơn câu của core `v1` (kéo token lên `+18,77 %`, sát trần `20 %`) và đổi `config_hash` làm phát sinh dao động trên 5 họ vốn đạt `4/5` ở `v0`, kéo theo 3 hồi quy gồm cả bài `protected` `val-paginate-0e8af1df35`.
