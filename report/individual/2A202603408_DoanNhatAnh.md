# Báo cáo Day 24 · Track 3 · Doan Nhat Anh · 2A202603408

Fork: https://github.com/nhatanh2901/K5-L3A-Track3-Day24-DoanNhatAnh-2A202603408-MCP-A2A-AI-Gateway
Commit dự đoán trước thí nghiệm: `444b623`.

## 0. Dự đoán (ghi trước thí nghiệm)

Dự đoán Day 24 được commit trước lần chạy fault đầu tiên. Ước tính dựa trên khoảng 478
MCP requests ở 100 case; số lần thử lại thực tế phụ thuộc fault injection ngẫu nhiên.

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---:|---:|---|
| `fault=0` | 0 | 0 | Không tiêm lỗi transient nên không cần retry hay fallback. |
| `fault=0.05` | 25 | 0 | Retry kỳ vọng xấp xỉ `478 × (0.05 + 0.05²)`; lỗi cả ba lần có xác suất `0.05³`. |
| `fault=0.2` | 115 | 0 | Retry kỳ vọng xấp xỉ `478 × (0.2 + 0.2²)`; workflow có thể hạ lỗi MCP còn lại xuống `insufficient_evidence`, không nhất thiết thành fallback CLI. |

Ước tính retries dùng `N × (p + p²)` cho tối đa ba lần thử. `fallback_cases` là số do CLI ghi nhận,
không phải tổng số output `insufficient_evidence`.

## 1. Thí nghiệm độ bền

Bảng dưới đây dùng ba lần chạy Day 24 cùng `workflow_sha=1333e3aafb96`. `results/runs.csv` giữ
nguyên các dòng lịch sử từ lần chạy Day 26 trước khi chuyển repo; các số dưới đây là những dòng
Day 24 bắt đầu lúc 04:29Z ngày 10/12/2026.

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---:|---:|---:|---:|---:|
| `fault=0` | `1333e3aafb96` | 478 | 478 | 0 | 0 | 0 |
| `fault=0.05` | `1333e3aafb96` | 478 | 504 | 26 | 0 | 0 |
| `fault=0.2` | `1333e3aafb96` | 478 | 597 | 119 | 0 | 0 |

Ở `fault=0`, không có retry hay lỗi cuối (`0/478`). Ở `fault=0.05`, có 26 retry, khớp chênh lệch
`server_calls - requests` là 26; dự đoán 25, lệch 1 do lấy mẫu ngẫu nhiên. Ở `fault=0.2`, có 119
retry, chênh lệch vật lý cũng là 119; dự đoán 115, lệch 4. Cả hai lượt fault đều kết thúc với
`failures=0` và `fallback_cases=0`: retry đã xử lý hết lỗi tiêm trong các lượt chạy này. Đây là kết
quả của một mẫu ngẫu nhiên, không đảm bảo không có lỗi cuối ở mọi lượt chạy cùng fault-rate.

Lượt chạy cuối `note=final` cũng dùng 478 requests, không retry, không lỗi và không fallback.
`day24 validate` xác nhận 100 outputs và 1534 trace events.

## 2. Naive so với resilient (`day24 simulate`)

Đây là kết quả mô phỏng offline, không phải số đo Evidence Gateway:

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

Trong `duplicate_calls`, naive gọi server 5 lần còn resilient gọi 2 lần và gộp 3 yêu cầu trùng.
Idempotency và coalescing trong `resilience.py` tránh lời gọi lặp. Với `full_outage`, retry có giới
hạn rồi trả fallback `insufficient_evidence` thay vì crash.

## 3. Phân tích 3 case

Các refs bên dưới được cấp trong lần chạy cuối và đối chiếu với trace.

### 3.1 Case `insufficient_evidence`

Khách ở case `L3A_MOCK_028` báo có vấn đề với thanh toán và yêu cầu kiểm tra đơn. `order-agent` gọi
`get_order` (`ev_MOCK_Uz3zRG-BlC8UECG1EJE58U5QOAZ1jU4E`) và `get_order_items`
(`ev_MOCK_PBAgGS6OT436jA9kiKZQ9F0d2GeZ_lj9`); `payment-agent` gọi `get_payments`
(`ev_MOCK_95iNNnWRMkL4ZoGyQhNWFZ6sHNtWou4s`). Các evidence không đủ để xác định vấn đề thanh toán,
nên output là `insufficient_evidence`, trạng thái `needs_investigation`, confidence 0.2, hoàn
0 BRL và chuyển kiểm tra thủ công.

### 3.2 Case có `data_conflicts`

Ở `L3A_MOCK_021`, khách nói đơn đến trễ 22 ngày. `order-agent` gọi `get_order`
(`ev_MOCK_ORhz9fLADXftguki_6QCYqh4JkmLWsJV`) và `get_order_items`
(`ev_MOCK_FwFsOsyNbYF-Fw4qGCpuNqUbDKXC8asi`); `payment-agent` gọi `get_payments`
(`ev_MOCK_r_c-_np_sshJPTOQ-y9egOdDVjeSxWIA`); `shipment-agent` gọi `get_shipment`
(`ev_MOCK_9ThgT97_nGYozitk7rZPq6tdovXewuAf`). `policy-agent` lấy chính sách phân xử nguồn
(`ev_MOCK_9RTt1TsSrg7sqlk4zc3suDw1QYOk4kTj`) và chính sách giao trễ
(`ev_MOCK_Ob3HewSAbh1ivuvRQ9K-noyJu-UlqZlq`).

Order ghi giao `2018-01-08`, shipment ghi `2018-01-09`, còn ngày dự kiến là `2017-12-18`. Policy
chọn `shipment.delivered_at`; output ghi conflict `delivered_at`, phân loại `late_delivery_logistics`,
chịu trách nhiệm là `carrier_loggi`, và đề xuất hoàn phí vận chuyển 14.10 BRL. Dữ liệu cho thấy
seller bàn giao trước `shipping_limit_date`, nên trách nhiệm được quy về logistics.

### 3.3 Case chưa chắc

Ở `L3A_MOCK_045`, khách nói chưa nhận hàng và yêu cầu hoàn tiền. Trace ghi các lượt gọi của
`order-agent` (`get_order`: `ev_MOCK_FJYy4RzkLBCEgoKtdgmSnJoi7AViBPdC`,
`get_order_items`: `ev_MOCK_pQxaHH6WRa1QZlauNAPNhLBkOToGixGs`), `payment-agent` (`get_payments`:
`ev_MOCK_HG-qoZ15guwcba35C1rdp3vC30gsZ68_`), `shipment-agent` (`get_shipment`:
`ev_MOCK_X_13OkL_zrSsK8bw4jzB0iw6LN6o0YrO`), `refund-agent` (`get_refunds`:
`ev_MOCK_m9IAm1_Pb-Thlz725HFAOtdLaQG4lohJ`) và `policy-agent` (`get_policy`:
`ev_MOCK_E9r0w9K-6kCygFE5R_ui3U-2tgVaiJVB`).

Order và tracking ghi đã giao `2018-03-16`, trước ngày dự kiến `2018-04-11`; workflow kết luận
`unsupported_claim`, `no_action`, confidence 0.95, không hoàn tiền. Đây là kết luận chưa chắc: trạng
thái `delivered` tự nó không chứng minh đúng khách đã nhận kiện hàng. Cần thêm bằng chứng giao nhận
(ví dụ xác nhận người nhận hoặc proof-of-delivery) trước khi coi khiếu nại là sai.

## 4. Giới hạn

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu Olist 2016–2018 có bổ sung tình huống giả lập | Không thể suy rộng kết quả thành hiệu năng của sàn thương mại hiện tại. |
| Lời khiếu nại sinh tự động từ mẫu câu tiếng Anh | Kết quả phân loại chưa chứng minh xử lý được ngôn ngữ đa ngôn ngữ hoặc lời khai thực tế. |
| Gateway local và lỗi 503 được tiêm ngẫu nhiên | Số retry/fallback chỉ phản ánh fault-rate mô phỏng, không đại diện cho lỗi production; kết quả một lượt không đảm bảo cho lượt sau. |
| Scorer so với đáp án có sẵn | Điểm đo độ khớp với bộ đáp án, không chứng minh chất lượng xử lý của nhân viên hỗ trợ khách hàng. |

## 5. Ghi nhận hỗ trợ

Đã dùng Copilot AI để đọc yêu cầu, triển khai và rà soát workflow, kiểm tra schema/trace, và soạn
nháp kiến trúc cùng báo cáo. Đã đọc `README.md`, `RULES.md`, `RUBRIC.md`, `SUBMISSION.md`,
`docs/GUIDE.md`, `docs/mock-server.md` và `docs/resilience.md`. Phần code và kết luận cuối cùng
cần được người nộp kiểm tra, hiểu và chịu trách nhiệm giải thích.

## 6. Bonus

Chưa thực hiện bonus MCP Apps hoặc AG-UI.
