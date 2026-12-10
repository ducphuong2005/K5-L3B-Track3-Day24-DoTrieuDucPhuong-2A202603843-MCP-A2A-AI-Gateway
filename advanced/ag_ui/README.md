# AG-UI · Timeline điều tra và chat

Giao diện chọn case, chạy `solve_case` và cập nhật timeline từ SSE. Mỗi tool có một nhóm sự kiện riêng. Số retry hiện cạnh tên tool sau khi nhận kết quả. Sau lượt điều tra, chat trả lời về số tiền hoàn, bên chịu trách nhiệm hoặc ref từ output đã lưu trong cùng `threadId`. Chat dùng luật đơn giản và không gọi LLM.

## Cách chạy

Chạy từ thư mục gốc với môi trường ảo đã kích hoạt. Chuẩn bị dữ liệu và `.env` như bài chính.

```sh
python -m pip install -e ".[dev,advanced]"
day24 mock-server --fault-rate 0.05 --port 8002 --audit mock-data/agui-audit.jsonl
```

Ở terminal thứ hai:

```sh
MCP_ENDPOINT=http://127.0.0.1:8002/mcp python -m uvicorn advanced.ag_ui.server:app --host 127.0.0.1 --port 8013
```

Mở [giao diện điều tra](http://127.0.0.1:8013). Thử vài case nếu lượt đầu không có retry vì tỷ lệ lỗi được tiêm ngẫu nhiên. Audit và trace demo được lưu riêng. Frontend đọc SSE từ `fetch`, áp dụng các thao tác `add /timeline/-`, `replace /output` và `replace /status`. Mỗi lượt gửi snapshot đầu tiên để client có trạng thái gốc trước khi áp dụng delta.

```sh
python -m pytest -q advanced/ag_ui
```

Test dùng mock MCP có lỗi 503 tạm thời, kiểm thứ tự tool, step và message, áp dụng snapshot và patch, hỏi tiếp trong cùng thread, rồi kiểm đường lỗi kết thúc đúng bằng `RUN_ERROR`. Browser chỉ nhận tóm tắt tool và phần kết quả cần cho giao diện. Nếu client đóng kết nối SSE, backend hủy task điều tra và đóng phiên MCP. Kết quả chat lưu trong bộ nhớ của server demo và mất khi khởi động lại. [Tài liệu sự kiện AG-UI](https://docs.ag-ui.com/concepts/events)
