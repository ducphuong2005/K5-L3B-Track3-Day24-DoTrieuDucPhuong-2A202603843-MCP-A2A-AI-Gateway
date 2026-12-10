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

Các ref dưới đây lấy từ trace của lượt `final` với `fault=0`.

### 3.1 Một case `insufficient_evidence`

**`L3A_MOCK_007`.** Khách nói đã trả tiền cho đơn nhưng chưa nhận được tin gì. Order Agent gọi `get_order` và nhận `found=false` (`ev_MOCK_an6tktigv9_9JxNnrp1haAPZhfln-hC9`). MCP xác nhận nguồn tra cứu không tìm thấy đơn. Vì vậy em chưa thể xác minh lời khai về khoản thanh toán. Output là `insufficient_evidence`, confidence **0,2**, chuyển sang kiểm tra thủ công và đề xuất hoàn **0 BRL** trong lần đánh giá này.

### 3.2 Một case có `data_conflicts`

**`L3A_MOCK_021`.** Khách báo giao trễ 22 ngày và yêu cầu bồi thường. Order Agent gọi `get_order` (`ev_MOCK_uRgiAGTZ3f1iY0mvWfTYX_gurI8q9SlH`). Bản ghi đơn báo giao ngày 08/01/2018, còn `get_shipment` của Shipment Agent (`ev_MOCK_7HyLId4Hyu0UzpopM47bsTrsSZOmFFO2`) báo giao ngày 09/01/2018. Policy Agent gọi `get_policy` với chủ đề `data_sources` (`ev_MOCK_e2cVjXKuBT6gl7jrTMiyQQfQs8z6GuvC`) và chọn ngày trong tracking. Output ghi `shipment` là nguồn được chọn trong `data_conflicts`.

So với ngày hẹn 18/12/2017, tracking cho thấy đơn giao trễ 22 ngày. Tracking ghi bàn giao lúc 18:59 ngày 29/11/2017, trước hạn 03:31 ngày 04/12/2017 từ `get_order_items` (`ev_MOCK_hcBFwIR-562c5UiUUkvViLkVCZp_9AR9`). Policy giao trễ (`ev_MOCK_CR0GdpWVZS58Sngqz9ezCf63fE6qiQzH`) quy trách nhiệm cho hãng vận chuyển và yêu cầu hoàn phí giao hàng. Output là `late_delivery_logistics`, confidence **0,95**, đề xuất hoàn **14,10 BRL**.

### 3.3 Một case bạn làm sai hoặc không chắc

**`L3A_MOCK_067`.** Khách hỏi khoản hoàn cho đơn đã hủy. Ở `fault=0.2`, Refund Agent gọi `get_refunds` 3 lần và cả 3 đều trả 503. Workflow chỉ có thể trả `insufficient_evidence`, confidence **0,2**. Ở lượt `final` với `fault=0`, `get_refunds` cho thấy khoản hoàn **167,49 BRL** có trạng thái `failed` (`ev_MOCK_1HUhJZyiLZ9Is6gr-O7615dJGQdcilBL`). Policy Agent dùng `refund_sla` (`ev_MOCK_seM_oIA0Y136Dob2gyc6sLA-G233CnDN`) để đề xuất thực hiện lại khoản hoàn. Output cuối là `refund_failed`, confidence **0,95**.

Điểm em muốn cải thiện là giữ lại ref của đơn khi Refund Agent hết lượt thử. Có thể dùng `gateway.try_call()` để lưu bằng chứng đã có và ghi rõ tool nào bị lỗi trước khi chuyển case sang kiểm tra thủ công.

## 4. Giới hạn

Bài là **mô phỏng**. Với mỗi phần, nêu một hệ quả cụ thể cho kết luận của bạn:

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu theo cấu trúc Olist, có tình huống được tiêm thêm | Các ví dụ hoàn tiền và trừ trùng giúp kiểm luật của lab. Bộ 100 case chưa cho biết các lỗi này xảy ra thường xuyên tới đâu trong thực tế. |
| Lời khiếu nại sinh từ mẫu câu | Workflow định tuyến bằng cụm từ tiếng Anh. Khi câu viết tự do, có lỗi chính tả hoặc gộp nhiều vấn đề, workflow có thể chọn sai agent. |
| Gateway chạy local, lỗi tiêm ngẫu nhiên theo `--fault-rate` | Ở `fault=0.2`, em đo được 1 case fallback trong 100 case. Kết quả có thể khác khi nhiều dịch vụ gặp lỗi cùng lúc hoặc khi lỗi kéo dài. |
| Chấm bằng scorer so với đáp án có sẵn | Kết quả kiểm tra cho biết bài đáp ứng schema và yêu cầu về evidence. Nó chưa cho biết người xử lý khiếu nại có đồng ý với các đề xuất trong tình huống thật hay không. |

## 5. Ghi nhận hỗ trợ

AI đã dùng (công cụ, cho phần nào), tài liệu đã đọc, người đã trao đổi:

Em dùng Codex để hỗ trợ viết và kiểm tra workflow ở CP2–CP4, lập dự đoán, chạy thí nghiệm và trình bày số đo ở CP5. Ở CP6, Codex hỗ trợ đọc trace, viết phần phân tích, mô tả thiết kế và kiểm tra gói nộp. Tài liệu dùng gồm `CHECKPOINTS.md`, `README.md`, `docs/GUIDE.md`, `docs/resilience.md` và `SUBMISSION.md`.

## 6. Bonus (nếu làm)

### MCP Apps · Duyệt kết quả

Em mở host demo và duyệt `L3A_MOCK_001`, `L3A_MOCK_007` và `L3A_MOCK_021`. Em đánh dấu case `L3A_MOCK_021` để kiểm tra bằng chứng. Giao diện vẫn hiển thị kết quả ban đầu và ghi đánh dấu riêng. Test MCP chạy in-process kiểm metadata, HTML, liên kết evidence, mã case không hợp lệ và đánh dấu trùng. [Cách chạy MCP Apps](../../advanced/mcp_apps/README.md)

![MCP Apps hiển thị kết quả và xác nhận đã đánh dấu case](../../advanced/mcp_apps/media/review.png)

### AG-UI · Timeline và chat

Em chạy mock server với `fault=0.05` và điều tra `L3A_MOCK_021`. Trong lượt chụp ảnh, `get_order` và lần gọi `get_policy` cuối mỗi tool retry 1 lần rồi thành công. Timeline báo hoàn tất. Khi em hỏi “Hoàn bao nhiêu?”, chat trả lời **14,10 BRL** từ output đã có. Test kiểm thứ tự SSE, áp dụng JSON Patch, hỏi trong cùng thread và kết thúc bằng `RUN_ERROR` khi solver lỗi. [Cách chạy AG-UI](../../advanced/ag_ui/README.md)

![AG-UI hiển thị hai lượt retry, timeline và câu trả lời về tiền hoàn](../../advanced/ag_ui/media/timeline-chat.png)

Em dùng Codex để hỗ trợ triển khai, kiểm thử và chụp ảnh hai bài bonus.
