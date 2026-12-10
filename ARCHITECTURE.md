# Thiết kế workflow · Day 24 · Track 3

## 1. Tổng quan hệ thống

CLI đọc 100 khiếu nại rồi gọi `solve_case(case, gateway, trace)` lần lượt. Coordinator dùng lời khách để chọn nhánh điều tra. Các agent dùng evidence MCP để kết luận. Verifier kiểm kết quả trước khi CLI ghi JSON vào `outputs/` và tổng hợp trace vào `traces/trace.jsonl`.

```text
Input → Coordinator → Order Agent → Payment, Shipment hoặc Refund Agent
                   → Policy Agent → Verifier → Output
          Các agent gọi MCP và ghi sự kiện vào trace
```

## 2. Quyền gọi tool của từng agent

| Actor | Dữ liệu đầu vào | Tool được gọi | Kết quả bàn giao |
|---|---|---|---|
| Coordinator | Case, lời khách, kết quả của các agent | — | Chọn nhánh, ghép kết luận và đưa cho verifier |
| Order Agent | `case_id`, mã đơn trong input | `get_order`, `get_order_items` | Trạng thái đơn, danh sách item, giá và phí vận chuyển |
| Payment Agent | Mã đơn, trạng thái đơn, item | `get_payments` | Capture hợp lệ, khoản trùng hoặc khoản chênh lệch |
| Shipment Agent | Mã đơn, mốc ngày trong bản ghi đơn và item | `get_shipment` | Ngày giao, mốc bàn giao và mã hãng vận chuyển |
| Refund Agent | Mã đơn, thời điểm nhận khiếu nại | `get_refunds` | Trạng thái, số tiền và thời hạn của lần hoàn |
| Policy Agent | Chủ đề cần xác minh | `get_policy` | Policy thanh toán, hoàn tiền, giao trễ, SLA hoặc nguồn dữ liệu |
| Verifier | Output nháp và các phản hồi MCP đã nhận | — | Kết quả kiểm tra hoặc lý do hạ cấp |

## 3. Giao tiếp giữa các agent

Mỗi lượt truy vấn và mỗi sự kiện trace dùng cùng một `case_id`. Coordinator ghi `task_assigned` khi giao việc. Agent ghi `tool_result_consumed` cho phản hồi đã đọc và `handoff` khi trả kết quả kèm mã quyết định và ref. CLI ghi `case_received` và `case_finalized` ở đầu và cuối.

Order Agent tra mã đơn trước. Nếu MCP trả `found=false`, workflow chốt thiếu bằng chứng. Nếu có đơn, khiếu nại về tiến độ hoàn tiền đi qua Refund Agent, khiếu nại giao hàng đi qua Shipment Agent, còn lại qua Payment Agent. Luồng đi một chiều. Gateway xử lý timeout và retry cho từng tool.

## 4. Vòng đời evidence

MCP gateway kiểm phản hồi theo `mcp-evidence-response-v1`. Workflow lưu bản ghi theo `evidence_ref` trong bộ nhớ của từng case. Output và trace chỉ dùng ref từ các phản hồi đã nhận. Khi MCP trả `found=false`, ref chứng minh rằng nguồn đã được tra và không tìm thấy thực thể. Gateway xóa cache của case khi CLI xử lý xong.

Với xung đột ngày giao, Policy Agent gọi `get_policy(topic="data_sources")`. Nếu policy chỉ định tracking, workflow dùng ngày giao từ shipment và ghi hai nguồn cùng nguồn đã chọn trong `data_conflicts`. Trễ giao hàng được xét theo ngày lịch. Trách nhiệm bàn giao được xét theo cả ngày và giờ, so với hạn muộn nhất trong các item.

## 5. Xử lý lỗi

| Tình huống | Cách xử lý | Sự kiện hoặc kết quả |
|---|---|---|
| Timeout, 503 hoặc 429 | Gateway thử tối đa 3 lần tính cả lần đầu. Thời gian chờ tăng dần và có jitter. Timeout mỗi lần gọi là 60 giây. | Hết lượt thử thì CLI ghi `FALLBACK_TOOL_TRANSIENT` và tiếp tục case khác. |
| MCP trả `found=false` khi tra đơn | Dùng ref của phản hồi làm bằng chứng thiếu dữ liệu. | Order Agent bàn giao `ORDER_NOT_FOUND`. Output là `insufficient_evidence`. |
| Gateway nhận lỗi `not_found` hoặc phản hồi không đúng contract | Dừng yêu cầu, không retry. CLI tạo fallback cho case. | `FALLBACK_TOOL_NOT_FOUND` hoặc `FALLBACK_TOOL_INVALID_RESPONSE`. |
| Xung đột ngày giao | Hỏi policy nguồn dữ liệu. Nếu không chọn được nguồn, chuyển case sang điều tra thêm. | `data_conflicts` ghi nguồn đã chọn hoặc mã `UNRESOLVED`. |
| Verifier phát hiện output nháp sai | Hạ xuống `insufficient_evidence`, confidence 0,2 và hoàn 0 BRL. | `verification_completed` ghi lý do. |
| Yêu cầu lặp lại trong cùng case | Gateway cache theo case, tool và tham số, đồng thời gộp lời gọi đang chạy. | Bộ đếm `cache_hits` và `inflight_joins` ghi nhận việc tái sử dụng. |

Ở lượt `fault=0.2`, `get_refunds` của `L3A_MOCK_067` trả `503 service unavailable, try again` cả 3 lần. CLI dùng fallback cho case này và chạy tiếp.

## 6. Các kiểm tra trước khi chốt

- Ref trích dẫn phải do gateway trả trong case hiện tại. Mã đơn, item, seller, shipment, payment và mã đích của dòng hoàn phải khớp dữ liệu trong evidence đã trích.
- Tổng các dòng hoàn phải bằng số tiền hoàn đề xuất. Workflow tính tiền bằng cent và verifier đối chiếu lại ở mức hai chữ số thập phân.
- `action_required` phải có hành động. `no_action` và `needs_investigation` có số tiền hoàn bằng 0.
- Confidence nằm trong khoảng 0 đến 1. `insufficient_evidence` phải có confidence thấp và trạng thái `needs_investigation`.
- CLI kiểm schema của output trước khi lưu. Khi đóng gói và verify, công cụ kiểm thêm ref có trong audit và thuộc key của người nộp.

## 7. Cách chạy lại

Lần chạy cuối dùng Python 3.13.5 trên macOS, schema `day24-l3a-output-v2` và tập `olist-v2`. Yêu cầu phiên bản thư viện nằm trong `pyproject.toml`. Workflow dùng luật và từ khóa tiếng Anh để định tuyến, chạy tuần tự từng case và không gọi LLM. Server lỗi mô phỏng chọn ngẫu nhiên các lời gọi gặp lỗi, nên số retry có thể thay đổi giữa các lượt cùng tỷ lệ lỗi.

Cài project bằng `python -m pip install -e ".[dev]"`, chuẩn bị dữ liệu bằng `sh scripts/download_data.sh` và cấu hình `.env` theo README. Dùng một terminal cho server và một terminal khác cho lệnh client, từ thư mục gốc của repo.

```sh
day24 mock-server
```

```sh
python -m pytest -q
day24 run --note final
day24 validate
day24 package
day24 verify --mssv 2A202603843
```

Thí nghiệm CP5 dùng các mức lỗi 0, 0,05 và 0,2. Bảng số đo, dự đoán và các lệnh mô phỏng nằm trong báo cáo cá nhân và `results/runs.csv`.
