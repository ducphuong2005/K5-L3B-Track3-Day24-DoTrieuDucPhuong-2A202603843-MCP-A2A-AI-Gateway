# Báo cáo Day 24 · Track 3 · Đỗ Triệu Đức Phương · 2A202603843

Fork: https://github.com/ducphuong2005/K5-L3B-Track3-Day24-DoTrieuDucPhuong-2A202603843-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán: Sẽ ghi mã của commit này trước khi chạy.

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---|---|---|
| `fault=0` | 0 | 0 | Server không tiêm lỗi, nên các tool không cần retry. |
| `fault=0.05` | Khoảng 19 | 0 | Lỗi 503 ít xảy ra. Phần lớn tool sẽ thành công sau một lần gọi lại. |
| `fault=0.2` | Khoảng 87 | Khoảng 3 | Lỗi 503 nhiều hơn. Nếu cả 3 lần thử của một tool đều lỗi, case đó sẽ dùng fallback. |

Em dựa vào lần chạy `dev` ở CP4 có 361 yêu cầu cho 100 case. Gateway cho mỗi tool tối đa 3 lần thử, gồm lần đầu và tối đa 2 lần gọi lại. Với tỷ lệ lỗi là p, em ước tính số lần retry bằng 361 × (p + p²).

<điền đối chiếu>

## 1. Thí nghiệm độ bền

Số lấy từ `results/runs.csv` (cột `note`, `requests`, `server_calls`, `retries`, `failures`,
`fallback_cases`).

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---|---|---|---|---|
| `fault=0` | 0 | 0 | Server không tiêm lỗi, nên các tool không cần retry. | <điền> | <điền> | <điền> |
| `fault=0.05` | Khoảng 19 | 0 | Lỗi 503 ít xảy ra. Phần lớn tool sẽ thành công sau một lần gọi lại. | <điền> | <điền> | <điền> |
| `fault=0.2` | Khoảng 87 | Khoảng 3 | Lỗi 503 nhiều hơn. Nếu cả 3 lần thử của một tool đều lỗi, case đó sẽ dùng fallback. | <điền> | <điền> | <điền> |

Giải thích bằng số (nêu metric và điều kiện cho mọi so sánh):

- Retry che được lỗi tới mức `fault` nào? <điền>
- Vì sao `server_calls` lớn hơn `requests` khi có lỗi, và lớn hơn bao nhiêu? <điền>
- Case nào bị fallback ở `fault=0.2`, và điều đó ảnh hưởng gì tới kết luận của case? <điền>

## 2. Naive so với resilient (`day24 simulate`)

<điền bảng kết quả `day24 simulate`>

Một kịch bản naive crash hoặc gọi trùng, và cơ chế nào trong `resilience.py` sửa nó: <điền>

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

<điền>

## 6. Bonus (nếu làm)

<điền: bài nào, thư mục `advanced/...`, cách chạy, ảnh chụp hoặc GIF, test>
