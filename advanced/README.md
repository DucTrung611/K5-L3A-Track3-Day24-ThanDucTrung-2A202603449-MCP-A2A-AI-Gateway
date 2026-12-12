# Bài nâng cao: MCP Apps + AG-UI

Hai bonus của Day 24 (L3A). Code nằm trong `advanced/`; `solve_case` và các file
được bảo vệ của repo không bị sửa.

| Bonus | Thư mục | Đề |
|---|---|---|
| MCP Apps: duyệt case có người kiểm tra | [case_review/](case_review/) | [docs/advanced/01-mcp-apps.md](../docs/advanced/01-mcp-apps.md) |
| AG-UI: timeline điều tra realtime + chat | [agui/](agui/) | [docs/advanced/02-ag-ui.md](../docs/advanced/02-ag-ui.md) |

Mọi lệnh dưới đây chạy **từ thư mục gốc repo**, sau khi đã có `outputs/` và `traces/trace.jsonl`
(`day24 run ...`). Ví dụ dùng PowerShell trên Windows; trên bash, thay
`$env:PYTHONPATH = "advanced";` bằng `PYTHONPATH=advanced`.

```powershell
pip install -e ".[dev,advanced]"
.\.venv\Scripts\python.exe -m pytest advanced -q      # 17 test
```

## 1. MCP Apps: `case-review`

| File | Vai trò |
|---|---|
| `case_review/server.py` | MCP server: `review_case` (gắn `ui://case-review/review.html`), `flag_case` (`visibility=["app"]`), `list_cases`, `list_flagged` |
| `case_review/review.html` | UI tự chứa: `ui/initialize` → `initialized` → nhận `tool-input`/`tool-result` → `tools/call flag_case`, `size-changed` |
| `case_review/dev_host.py`, `host.html` | Host demo tối giản: iframe `sandbox="allow-scripts"`, phần host của giao thức postMessage |

Chạy:

```powershell
# MCP server (Streamable HTTP) cho host bất kỳ hỗ trợ MCP Apps, ví dụ ext-apps examples/basic-host
$env:PYTHONPATH = "advanced"; .\.venv\Scripts\python.exe -m case_review.server --root . --port 8020
# → http://127.0.0.1:8020/mcp

# Hoặc host demo đi kèm (gọi server in-process), mở http://127.0.0.1:8021/?case=L3A_MOCK_021
$env:PYTHONPATH = "advanced"; .\.venv\Scripts\python.exe -m case_review.dev_host --root . --port 8021
```

Ghi chú:

- Ảnh demo dùng `dev_host.py` (host tự viết theo đặc tả ext-apps 2026-01-26), **không** dùng
  `examples/basic-host`.
- Server chỉ đọc `outputs/` và `traces/trace.jsonl`. Flag được ghi vào `review/flags.jsonl`.
- `case_id` được kiểm tra bằng `CASE_ID_PATTERN` và phải nằm trong `outputs/`.
  `reason_code` phải khớp `^[A-Z][A-Z0-9_]{2,79}$`.

Test ([tests/test_case_review.py](tests/test_case_review.py), client in-process `mcp.Client(server)`):

- `_meta.ui.resourceUri` và `visibility=["app"]`;
- MIME `text/html;profile=mcp-app`;
- phát hiện evidence ref không có `tool_result_consumed`;
- từ chối `../secrets`;
- `flag_case` idempotent;
- `outputs/` không bị sửa.

## 2. AG-UI: timeline + chat

| File | Vai trò |
|---|---|
| `agui/observing.py` | `ObservingGateway` (cùng `call`/`try_call` với `ResilientGateway`) → `TOOL_CALL_START/ARGS/END/RESULT`; `ObservingTrace` → `STEP_*` + `STATE_DELTA add /timeline/-` |
| `agui/runner.py` | `AguiRunner.stream(RunAgentInput)`: chạy `solve_case` trong `asyncio.Task`, đọc queue, `EventEncoder` → SSE; chat trả lời từ output của thread |
| `agui/app.py` | Starlette: `GET /`, `GET /cases`, `POST /agent` (SSE); trace demo ghi riêng `traces/agui-trace.jsonl` |
| `agui/index.html` | Frontend tự parse SSE từ `fetch` (`ReadableStream`), tự áp JSON Patch |

Chạy demo có lỗi giả lập (audit để riêng, không trộn vào audit của lần chạy chấm):

```powershell
.\.venv\Scripts\day24.exe mock-server --fault-rate 0.05 --audit $env:TEMP\agui-audit.jsonl
$env:PYTHONPATH = "advanced"; .\.venv\Scripts\python.exe -m agui.app --root . --port 8030
# mở http://127.0.0.1:8030/?case=L3A_MOCK_021 → "Điều tra" → hỏi "hoàn bao nhiêu?", "ai chịu trách nhiệm?"
```

Cột **Retry** hiện `↻ n` khi `ResilientGateway` phải thử lại tool call đó. `TOOL_CALL_RESULT`
chỉ mang tóm tắt: `tool`, `ok`, `evidence_ref`, `domain`, `found`, `retries` và `error`.

Test ([tests/test_agui.py](tests/test_agui.py), chạy `solve_case` thật trên một evidence source giả):

- quy tắc thứ tự event:
  - `RUN_STARTED` đầu tiên, kết thúc bằng `RUN_FINISHED`/`RUN_ERROR`;
  - `TEXT_MESSAGE_*` cùng `messageId`;
  - mỗi `toolCallId` có đủ 4 event;
  - `STEP_*` khớp nhau;
- snapshot cộng delta cho ra `status="done"`, đúng `output.case_id` và đủ 5 loại event;
- câu hỏi tiếp theo trong cùng `threadId`;
- solver lỗi → `RUN_ERROR`;
- `case_id` sai → `RUN_ERROR`;
- tool lỗi 2 lần rồi thành công → `retries=2` và run vẫn hoàn tất.

## Ảnh chụp

| Ảnh | Nội dung |
|---|---|
| [mcp-apps-review-021.png](screenshots/mcp-apps-review-021.png) | Case 021: xung đột nguồn, `late_delivery_logistics`, confidence 0.85 |
| [mcp-apps-review-007.png](screenshots/mcp-apps-review-007.png) | Case 007: `insufficient_evidence` |
| [mcp-apps-review-005-flagged.png](screenshots/mcp-apps-review-005-flagged.png) | Case 005 được đánh dấu `WRONG_RESPONSIBLE_PARTY` qua `tools/call flag_case` |
| [agui-run-021.png](screenshots/agui-run-021.png) | AG-UI: 6 step, 7 tool call, timeline, tóm tắt trong chat |
| [agui-run-003-retry-chat.png](screenshots/agui-run-003-retry-chat.png) | Mock `--fault-rate 0.05`: `get_policy` retry 1 lần (↻1), run vẫn `xong`; chat trả lời số tiền hoàn và bên chịu trách nhiệm |

Ở ảnh cuối, khung chat còn các tóm tắt từ những lần chạy trước. Mình đã chạy lần lượt nhiều case
cho tới khi gặp một lỗi 503 ngẫu nhiên.

## Câu hỏi thảo luận

**MCP Apps**

1. **Tách server duyệt khỏi Evidence Gateway:**
   - Quyền khác nhau: Gateway là nguồn sự thật, chỉ đọc và có audit. Server duyệt chỉ đọc
     output của agent và ghi flag của người.
   - Gộp hai vai trò thì một UI có thể tạo hoặc sửa `ev_...`, làm hỏng provenance.
   - Tách ra cũng giúp cấp key, giới hạn tool và audit riêng cho từng bên.
2. **Khi nào cần người duyệt trước khi hoàn tiền:**
   - `confidence` < 0.9;
   - có `data_conflicts`;
   - `status = needs_investigation`;
   - số tiền vượt một ngưỡng, ví dụ lớn hơn 500 BRL (case 010 hoàn 1528.99 BRL);
   - bên chịu trách nhiệm là `seller` mà không có id;
   - verifier đã hạ cấp output.
3. **Dữ liệu không được đi qua `postMessage`:**
   - API key/`.env` và token;
   - prompt và chain-of-thought;
   - toàn bộ `data` của evidence (PII như địa chỉ, thông tin thanh toán);
   - đường dẫn file nội bộ.

   UI chỉ nhận dữ liệu đã tóm tắt mà nó cần để hiển thị.

**AG-UI**

1. **`TOOL_CALL_RESULT` chỉ mang tóm tắt** vì:
   - frontend là vùng kém tin cậy;
   - evidence có dữ liệu khách hàng;
   - payload lớn làm stream chậm.

   `evidence_ref` cùng `domain` là đủ để truy vết qua audit khi cần.
2. **Snapshot so với delta:** gửi `STATE_SNAPSHOT` khi
   - run bắt đầu;
   - client mới kết nối hoặc kết nối lại;
   - client báo áp patch lỗi;
   - state đổi nhiều đến mức delta còn lớn hơn snapshot.

   Trong suốt run thì dùng delta nhỏ (`add /timeline/-`).
3. **Người dùng đóng tab giữa chừng:**
   - Runner huỷ task `solve_case` khi generator SSE bị đóng (`finally` → `task.cancel()`),
     nên không còn gọi MCP thừa.
   - Nhờ idempotency key, chạy lại sau sẽ không tạo tác dụng phụ trùng.
   - Nếu cần chạy tiếp ngầm, có thể lưu kết quả theo `threadId` để client kết nối lại và nhận
     `STATE_SNAPSHOT`.
