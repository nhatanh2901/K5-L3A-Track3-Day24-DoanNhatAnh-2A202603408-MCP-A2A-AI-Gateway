# Báo cáo Day 26 · Track 3 · Doan Nhat Anh · 2A202603408

Fork: https://github.com/nhatanh2901/K5-L3A-Track3-Day24-DoanNhatAnh-2A202603408-MCP-A2A-AI-Gateway
Commit cuối: Sẽ ghi mã commit chứa code, số đo và submission ZIP.

## 0. Dự đoán (ghi trước thí nghiệm)

Các dự đoán dưới đây đã được xác nhận trước khi chạy `day26 run`. Ước tính giả định khoảng 400
MCP requests; số thực tế có thể khác theo số tool mỗi case và fault injection ngẫu nhiên.

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---:|---:|---|
| `fault=0` | 0 | 0 | Không tiêm lỗi transient nên không cần retry hay fallback. |
| `fault=0.05` | 21 | 0 | Retry kỳ vọng xấp xỉ `400 × (0.05 + 0.05²)`; lỗi cả ba lần có xác suất `0.05³`. |
| `fault=0.2` | 96 | 3 | Retry kỳ vọng xấp xỉ `400 × (0.2 + 0.2²)`; lỗi cả ba lần có xác suất `0.2³`. |

Commit dự đoán: `198bb26` (đã commit trước mọi `day26 run`).

Đối chiếu theo số đo cuối trong `results/runs.csv`: `fault=0` khớp dự đoán; `fault=0.05` có 26
retry, cao hơn dự đoán 5, nhưng vẫn không có lỗi cuối hay case fallback. Ở `fault=0.2`, có 120
retry, cao hơn dự đoán 24; `failures=1`, còn `fallback_cases=0`. Lệch số retry là do fault injection
ngẫu nhiên. Dự đoán 3 fallback ở `fault=0.2` không xảy ra theo metric CLI của lần chạy này.

## 1. Thí nghiệm độ bền

Số liệu dưới đây lấy từ ba lần chạy cùng `workflow_sha=1333e3aafb96`. `results/runs.csv` còn giữ
lần chạy thăm dò `fault=0` trước đó (`workflow_sha=eed76f63c6fb`, 429 requests). Lần chạy đầu cho
thấy agent chưa định tuyến đúng lời phàn nàn về “package/promised date” và policy trả về các câu
quy tắc dạng văn bản; mình bổ sung nhận diện, ánh xạ policy và chạy lại cả ba điều kiện để số đo
được so sánh trên cùng phiên bản code.

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---:|---:|---:|---:|---:|
| `fault=0` | `1333e3aafb96` | 478 | 478 | 0 | 0 | 0 |
| `fault=0.05` | `1333e3aafb96` | 478 | 504 | 26 | 0 | 0 |
| `fault=0.2` | `1333e3aafb96` | 478 | 598 | 120 | 1 | 0 |

Ở `fault=0`, không phát sinh retry (`0/478`) hay lỗi. Ở `fault=0.05`, retry xử lý được 26 lỗi
tạm thời; `server_calls` nhiều hơn `requests` đúng 26 và `failures=0`. Ở `fault=0.2`, có 120
retry; `server_calls` nhiều hơn `requests` đúng 120. Một lời gọi `get_order_items` của
`L3A_MOCK_027` vẫn lỗi transient sau giới hạn thử lại. Workflow hạ case đó xuống
`insufficient_evidence`, không đoán kết quả. Vì solver đã xử lý lỗi bên trong và không ném lỗi lên
CLI, cột `fallback_cases` vẫn là 0; đây là số fallback do CLI ghi nhận, không phải tổng số case
`insufficient_evidence` vốn có trong bộ dữ liệu. Trong ba mức đã đo, lỗi cuối và suy giảm nội bộ
bắt đầu xuất hiện ở `fault=0.2`, chưa xuất hiện ở `fault=0.05`.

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

Các refs bên dưới lấy từ outputs/trace của lần chạy thật với MCP.

### 3.1 Case `insufficient_evidence`

Case `L3A_MOCK_028`: khách nói thanh toán có vấn đề. `get_order` trả `found=false`
(`ev_MOCK_XaOD1YImirKpLkqOWIlngJZCQfzA7Ly3`); `get_order_items` và `get_payments` cũng không có
bản ghi (`ev_MOCK_dlfXP4PvxKz3w0C0l-dws-Dmso26nvAW`,
`ev_MOCK_zOHQZJ5ZgC3_r2iOedPmW3IQpeO7SGQk`). Không có evidence xác nhận đơn hay khoản trừ tiền,
nên kết luận là `insufficient_evidence`, confidence 0.2, hoàn 0 BRL và chuyển kiểm tra thủ công.

### 3.2 Case có `data_conflicts`

Case `L3A_MOCK_021`: khách báo giao trễ 22 ngày. Order ghi ngày giao `2018-01-08`, còn shipment
ghi `2018-01-09`; ngày dự kiến là `2017-12-18`. Theo policy `data_sources`, tracking của hãng vận
chuyển được ưu tiên. Các refs gồm order `ev_MOCK_udwf42Do0FeMjmw2tgU1aHww9Zw0TO1W`, item
`ev_MOCK_lfCguKyFCKCkQg8Uo3b9ZvvrKyUWOSIM`, shipment
`ev_MOCK_ANmzAtEEmVa7B9lqs1pTppSR-OvMAjri`, policy nguồn
`ev_MOCK_CeFI6zhFXLxmXsUt9TTWgKGlb8dWiqia` và policy giao trễ
`ev_MOCK_BoTjSnll_GJT5BVspsEZ7uLa7MksWI-u`. Output ghi `data_conflicts` chọn shipment, phân loại
`late_delivery_logistics`, bên chịu trách nhiệm `carrier_loggi`, và đề xuất hoàn phí vận chuyển
14.10 BRL. Hãng nhận hàng ngày `2017-11-29`, sau đó ngày giao hàng thực tế muộn hơn hạn dự kiến;
seller đã bàn giao trước `shipping_limit_date`, nên policy quy trách nhiệm cho logistics.

### 3.3 Case làm sai hoặc chưa chắc

Case `L3A_MOCK_045` là case mình chưa hoàn toàn chắc: khách nói chưa nhận hàng, nhưng order và
tracking ghi đã giao ngày `2018-03-16`, trước ngày dự kiến `2018-04-11`. Refs liên quan là order
`ev_MOCK_xXc5mZazO6mlX6sqOUxuk-7jOSzYPFHU`, shipment
`ev_MOCK_XA4I00NB-WZLEUvaySRTyhzxw61R2Rxa`, policy
`ev_MOCK_-B4kr8nD18bI3BYXhSgMEHNzbU6LyE-7` và kết quả không có refund
`ev_MOCK_Vo255iJ6xYPvWMeqZfFbw4yyEBlERY8A`. Workflow kết luận `unsupported_claim`, không hoàn
tiền. Tuy vậy, timestamp `delivered` từ hệ thống không tự chứng minh đúng khách đã nhận kiện hàng;
đây là giới hạn evidence và lý do không nên diễn giải điểm confidence 0.95 như một sự thật tuyệt
đối.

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
