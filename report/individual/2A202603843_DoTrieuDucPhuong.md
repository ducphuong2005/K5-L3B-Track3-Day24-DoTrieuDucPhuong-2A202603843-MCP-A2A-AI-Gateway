# Báo cáo Day 24 · Track 3 · Đỗ Triệu Đức Phương · 2A202603843

Fork: https://github.com/ducphuong2005/K5-L3B-Track3-Day24-DoTrieuDucPhuong-2A202603843-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán `5e45217`.

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---|---|---|
| `fault=0` | 0 | 0 | Server không tiêm lỗi, nên các tool không cần retry. |
| `fault=0.05` | Khoảng 19 | 0 | Lỗi 503 ít xảy ra. Phần lớn tool sẽ thành công sau một lần gọi lại. |
| `fault=0.2` | Khoảng 87 | Khoảng 3 | Lỗi 503 nhiều hơn. Nếu cả 3 lần thử của một tool đều lỗi, case đó sẽ dùng fallback. |

Em dựa vào lần chạy `dev` ở CP4 có 361 yêu cầu cho 100 case. Gateway cho mỗi tool tối đa 3 lần thử, gồm lần đầu và tối đa 2 lần gọi lại. Với tỷ lệ lỗi là p, em ước tính số lần retry bằng 361 × (p + p²).

- Ở `fault=0`, có 0 retry và 0 case fallback, đúng dự đoán.
- Ở `fault=0.05`, có 17 retry, ít hơn dự đoán khoảng 19. Số case fallback là 0, đúng dự đoán.
- Ở `fault=0.2`, có 71 retry và 1 case fallback, thấp hơn dự đoán khoảng 87 retry và 3 case fallback. Lỗi 503 được tiêm ngẫu nhiên nên số đo của một lần chạy có thể lệch khỏi ước tính. Case bị lỗi dừng trước bước gọi policy, nên lượt này có 360 yêu cầu thay vì 361 như lần `fault=0`.

## 1. Thí nghiệm độ bền

Số lấy từ `results/runs.csv` (cột `note`, `requests`, `server_calls`, `retries`, `failures`,
`fallback_cases`).

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---|---|---|---|---|
| `fault=0` | `a173df3a036c` | 361 | 361 | 0 | 0 | 0 |
| `fault=0.05` | `a173df3a036c` | 361 | 378 | 17 | 0 | 0 |
| `fault=0.2` | `a173df3a036c` | 360 | 431 | 71 | 1 | 1 |

Giải thích bằng số (nêu metric và điều kiện cho mọi so sánh):

- Ở `fault=0.05`, hệ thống gọi lại 17 lần và xử lý đủ 100 case với 0 fallback. Ở `fault=0.2`, có 71 retry và 1 case fallback. Cột `failures` đếm yêu cầu thất bại sau khi đã hết lượt thử.
- Mỗi lần retry gọi server thêm một lần cho cùng yêu cầu. Cả ba lượt có 0 cache hit. Ở `fault=0.05`, server nhận thêm 17 lần gọi (378 − 361). Ở `fault=0.2`, server nhận thêm 71 lần gọi (431 − 360). Ở `fault=0`, chênh lệch là 0.
- Ở `fault=0.2`, `L3A_MOCK_067` gặp lỗi 503 cả 3 lần khi gọi `get_refunds`. Case này trả `insufficient_evidence`, trạng thái `needs_investigation`, confidence 0,2 và đề xuất hoàn 0 BRL. Hệ thống cần thêm dữ liệu để kết luận về khoản hoàn. 99 case còn lại vẫn được xử lý.

## 2. Naive so với resilient (`day24 simulate`)

| Kịch bản | Naive | Số lần gọi naive | Resilient | Số lần gọi resilient | Retry | Lần gọi trùng được gộp | LLM |
|---|---|---:|---|---:|---:|---:|---|
| `happy_path` | OK | 4 | OK | 4 | 0 | 0 | — |
| `transient_timeout` | CRASH | 2 | OK | 3 | 1 | 0 | — |
| `server_503_twice` | CRASH | 1 | OK | 4 | 2 | 0 | — |
| `hung_call` | OK | 2 | OK | 3 | 1 | 0 | — |
| `full_outage` | CRASH | 2 | FALLBACK | 4 | 2 | 0 | — |
| `not_found` | CRASH | 1 | FALLBACK | 1 | 0 | 0 | — |
| `bad_response` | CRASH | 2 | FALLBACK | 2 | 0 | 0 | — |
| `duplicate_calls` | OK | 5 | OK | 2 | 0 | 3 | — |
| `llm_primary_down` | CRASH | 1 | OK | 1 | 0 | 0 | `secondary` |
| `llm_bad_json` | CRASH | 1 | OK | 1 | 0 | 0 | `secondary` |
| `llm_all_down` | CRASH | 1 | FALLBACK | 1 | 0 | 0 | `rule_fallback` |

Trong `server_503_twice`, bản naive dừng ở lần gọi đầu. `resilience.py` nhận diện 503 là lỗi tạm thời và gọi lại 2 lần. Lần thử thứ 3 của tool lỗi thành công, nên bản resilient chạy xong.

Trong `duplicate_calls`, số lần gọi server giảm từ 5 xuống 2. Gateway tạo cùng khóa idempotency cho các yêu cầu có cùng case, tool và tham số. Các yêu cầu trùng dùng chung lời gọi đang chạy hoặc lấy lại kết quả đã lưu. Trong `full_outage`, cả 3 lần thử của tool lỗi đều thất bại. Gateway hết lượt retry, nên bản resilient trả fallback `insufficient_evidence`.

## 3. Phân tích 3 case

Mỗi case: lời khách nói gì, agent nào gọi tool nào, `evidence_ref` nào, kết luận và confidence.

### 3.1 Một case `insufficient_evidence`

<điền case_id và phân tích>

### 3.2 Một case có `data_conflicts`

<điền case_id và phân tích>

### 3.3 Một case bạn làm sai hoặc không chắc

<điền case_id, vì sao sai hoặc không chắc, sẽ sửa thế nào>

## 4. Giới hạn

Bài là **mô phỏng**. Với mỗi phần, nêu một hệ quả cụ thể cho kết luận của bạn:

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu theo cấu trúc Olist, có tình huống được tiêm thêm | <điền> |
| Lời khiếu nại sinh từ mẫu câu | <điền> |
| Gateway chạy local, lỗi tiêm ngẫu nhiên theo `--fault-rate` | <điền> |
| Chấm bằng scorer so với đáp án có sẵn | <điền> |

## 5. Ghi nhận hỗ trợ

AI đã dùng (công cụ, cho phần nào), tài liệu đã đọc, người đã trao đổi:

Em dùng Codex để hỗ trợ viết và kiểm tra workflow ở CP2–CP4, lập dự đoán, chạy thí nghiệm và trình bày số đo ở CP5. Phần thí nghiệm dựa trên `CHECKPOINTS.md`, `README.md` và `docs/resilience.md`.

## 6. Bonus (nếu làm)

<điền: bài nào, thư mục `advanced/...`, cách chạy, ảnh chụp hoặc GIF, test>
