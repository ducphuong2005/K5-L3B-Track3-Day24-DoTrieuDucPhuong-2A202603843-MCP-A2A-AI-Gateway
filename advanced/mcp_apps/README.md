# MCP Apps · Duyệt kết quả

Server `case-review` đọc kết quả và trace của Day 24. Nó trả kết luận, số tiền hoàn, bên chịu trách nhiệm, xung đột nguồn, timeline và agent đã sử dụng từng ref. Ref thiếu sự kiện `tool_result_consumed` sẽ hiện **Không liên kết**. Nút đánh dấu chỉ ghi vào `review/flags.jsonl`. Cùng một case và lý do chỉ tạo một dòng.

## Chạy demo

Chạy từ thư mục gốc repo với môi trường ảo đã kích hoạt. Cần có `outputs/` và `traces/trace.jsonl` từ lần chạy Day 24. Nếu môi trường chưa có Uvicorn, cài bằng `python -m pip install -e ".[dev,advanced]"`.

```sh
python -m uvicorn advanced.mcp_apps.host:app --host 127.0.0.1 --port 8012
```

Mở [host demo](http://127.0.0.1:8012). Host này lấy HTML bằng `read_resource`, nhúng vào iframe sandbox và trao đổi JSON-RPC qua `postMessage`. Chọn một case rồi bấm **Đánh dấu để duyệt** nếu cần kiểm tra lại. Với host MCP Apps khác, cấu hình lệnh stdio sau và đặt thư mục làm việc ở repo.

```sh
python -m advanced.mcp_apps.server
```

Host dùng Streamable HTTP có thể kết nối tại `http://127.0.0.1:8011/mcp` sau khi chạy `python -m advanced.mcp_apps.server --http`. Tool `flag_case` công bố visibility `["app"]` để host dành nó cho giao diện. Tool `review_case` trả thêm phần tóm tắt dạng text để host chỉ hỗ trợ văn bản vẫn đọc được kết quả.

```sh
python -m pytest -q advanced/mcp_apps
```

## Giải thích

Tách server duyệt giúp phân biệt truy vấn dữ liệu với thao tác đánh dấu của người duyệt. Người duyệt nên xem lại nếu số tiền hoàn lớn, confidence thấp, nguồn mâu thuẫn hoặc thiếu liên kết evidence. Dữ liệu qua `postMessage` chỉ gồm phần kết quả và trace cần để duyệt. API key, prompt và nội dung suy luận không thuộc dữ liệu hiển thị. [Đặc tả MCP Apps](https://github.com/modelcontextprotocol/ext-apps)
