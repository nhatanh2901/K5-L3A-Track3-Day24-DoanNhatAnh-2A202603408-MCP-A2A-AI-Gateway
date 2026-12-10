# Báo cáo Day 26 · Track 3 · Doan Nhat Anh · 2A202603408

Fork: Chưa xác nhận URL fork nộp bài.
Commit cuối: Sẽ cập nhật sau lần chạy cuối và đóng gói.

## 0. Dự đoán (ghi trước thí nghiệm)

Các dự đoán dưới đây đã được xác nhận trước khi chạy `day26 run`. Ước tính giả định khoảng 400
MCP requests; số thực tế có thể khác theo số tool mỗi case và fault injection ngẫu nhiên.

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---:|---:|---|
| `fault=0` | 0 | 0 | Không tiêm lỗi transient nên không cần retry hay fallback. |
| `fault=0.05` | 21 | 0 | Retry kỳ vọng xấp xỉ `400 × (0.05 + 0.05²)`; lỗi cả ba lần có xác suất `0.05³`. |
| `fault=0.2` | 96 | 3 | Retry kỳ vọng xấp xỉ `400 × (0.2 + 0.2²)`; lỗi cả ba lần có xác suất `0.2³`. |

Commit dự đoán: Sẽ ghi mã commit tại đây trước thí nghiệm đầu tiên.

Đối chiếu sau khi chạy: Chưa thực hiện; không thay số dự đoán bằng số đo trước khi có
`results/runs.csv`.

## 1. Thí nghiệm độ bền

Chưa chạy với Evidence Gateway vì bộ case và dữ liệu Olist chưa được tải. Bảng này sẽ được điền
chỉ từ `results/runs.csv`, không dùng số dự đoán ở mục 0 thay cho số đo.

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---:|---:|---:|---:|---:|
| `fault=0` | Chưa chạy | — | — | — | — | — |
| `fault=0.05` | Chưa chạy | — | — | — | — | — |
| `fault=0.2` | Chưa chạy | — | — | — | — | — |

Phân tích retry và fallback sẽ được bổ sung sau khi có số đo. Số lần `server_calls` có thể cao
hơn `requests` do retry gửi thêm lần gọi tới MCP server.

## 2. Naive so với resilient (`day26 simulate`)

Đây là kết quả mô phỏng offline từ `day26 simulate`, không phải số đo Evidence Gateway:

| Kịch bản | Naive | Calls | Resilient | Calls | Retry | Dedup | LLM |
|---|---|---:|---|---:|---:|---:|---|
| `happy_path` | OK | 4 | OK | 4 | 0 | 0 | — |
| `transient_timeout` | CRASH | 2 | OK | 3 | 1 | 0 | — |
| `server_503_twice` | CRASH | 1 | OK | 4 | 2 | 0 | — |
| `hung_call` | OK | 2 | OK | 3 | 1 | 0 | — |
| `full_outage` | CRASH | 2 | FALLBACK | 4 | 2 | 0 | — |
| `not_found` | CRASH | 1 | FALLBACK | 1 | 0 | 0 | — |
| `bad_response` | CRASH | 2 | FALLBACK | 2 | 0 | 0 | — |
| `duplicate_calls` | OK | 5 | OK | 2 | 0 | 3 | — |
| `llm_primary_down` | CRASH | 1 | OK | 1 | 0 | 0 | secondary |
| `llm_bad_json` | CRASH | 1 | OK | 1 | 0 | 0 | secondary |
| `llm_all_down` | CRASH | 1 | FALLBACK | 1 | 0 | 0 | rule_fallback |

Ví dụ `duplicate_calls`: naive gọi server 5 lần, còn resilient gọi 2 lần và gộp 3 yêu cầu trùng.
Idempotency và gộp lời gọi đang chạy trong `resilience.py` tránh gọi trùng. Với `full_outage`,
naive crash sau lỗi 503 còn resilient retry có giới hạn rồi trả fallback `insufficient_evidence`.

## 3. Phân tích 3 case

Chưa thể chọn case hoặc nêu `evidence_ref` trước khi chạy hệ thống với MCP. Mục này sẽ dùng case
và ref thực tế từ `outputs/` và `traces/`.

### 3.1 Case `insufficient_evidence`

Chưa có output thực tế để phân tích.

### 3.2 Case có `data_conflicts`

Chưa có output thực tế để phân tích.

### 3.3 Case làm sai hoặc chưa chắc

Chưa có output thực tế để phân tích.

## 4. Giới hạn

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu Olist 2016–2018 có bổ sung tình huống giả lập | Không thể suy rộng kết quả thành hiệu năng của sàn thương mại hiện tại. |
| Lời khiếu nại sinh tự động từ mẫu câu tiếng Anh | Kết quả phân loại chưa chứng minh xử lý được ngôn ngữ tự nhiên đa ngôn ngữ hoặc lời khai thực tế. |
| Gateway local và lỗi 503 được tiêm ngẫu nhiên | Số retry/fallback phản ánh mức fault đã đặt trong mô phỏng, không đại diện cho lỗi mạng production. |
| Scorer so với đáp án có sẵn | Điểm đo độ khớp với bộ đáp án, không chứng minh chất lượng xử lý của nhân viên hỗ trợ khách hàng. |

## 5. Ghi nhận hỗ trợ

Đã dùng Copilot AI để đọc yêu cầu, triển khai và rà soát workflow, kiểm tra schema/trace, và soạn
nháp kiến trúc cùng báo cáo. Đã đọc `README.md`, `RULES.md`, `RUBRIC.md`, `SUBMISSION.md`,
`docs/GUIDE.md`, `docs/mock-server.md` và `docs/resilience.md`. Phần code và kết luận cuối cùng
cần được người nộp kiểm tra, hiểu và chịu trách nhiệm giải thích.

## 6. Bonus

Chưa thực hiện bonus MCP Apps hoặc AG-UI.
