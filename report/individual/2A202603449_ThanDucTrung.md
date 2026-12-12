# Báo cáo Day 24 · Track 3 · Than Duc Trung · 2A202603449

Fork: https://github.com/DucTrung611/K5-L3A-Track3-Day24-ThanDucTrung-2A202603449-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán: `702f8e9974453b06b677431935e6107d4907fa58` (10/12/2026 12:21:21 +07, tức 05:21:21Z),
trước lần chạy `fault=0` đầu tiên lúc 05:21:48Z trong `results/runs.csv`.

Cơ sở: lần chạy `dev` (server không lỗi) gửi **561** lời gọi logic (`requests`) cho 100 case, không
có lời gọi lặp nên `cache_hits = 0`. Server tiêm lỗi `503` độc lập cho mỗi lần gọi với xác suất `p`;
`ResilientGateway` thử tối đa 3 lần. Mỗi lời gọi logic có số retry kỳ vọng `p + p²` và thất bại hẳn
với xác suất `p³`. Agent dùng `try_call`, nên lời gọi thất bại không làm CLI fallback mà làm case
tự hạ cấp thành `insufficient_evidence`: dự đoán `fallback_cases = 0` ở mọi điều kiện, còn số case
bị hạ cấp ≈ số `failures`.

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---|---|---|
| `fault=0` | 0 | 0 | Không có lỗi tiêm; `server_calls = requests = 561` |
| `fault=0.05` | ≈ 29 (561 × (0.05 + 0.0025)) | 0 | `p³ = 0.000125` ⇒ kỳ vọng 0,07 lời gọi thất bại hẳn: retry che hết; `server_calls ≈ 590` |
| `fault=0.2` | ≈ 135 (561 × (0.2 + 0.04)) | 0 (CLI), nhưng ≈ 4 case hạ cấp | `p³ = 0.008` ⇒ kỳ vọng 561 × 0,008 ≈ 4,5 lời gọi thất bại hẳn (`failures` ≈ 4); `server_calls ≈ 695`; `requests` giảm nhẹ vì case hạ cấp bỏ qua policy agent |

Sau khi chạy: dự đoán nào sai, sai vì cơ chế gì?

| Điều kiện | `retries` dự đoán → thực tế | `failures` dự đoán → thực tế | `fallback_cases` dự đoán → thực tế |
|---|---|---|---|
| `fault=0` | 0 → 0 | 0 → 0 | 0 → 0 |
| `fault=0.05` | ≈ 29 → **20** | 0 → 0 | 0 → 0 |
| `fault=0.2` | ≈ 135 → **135** | ≈ 4,5 → **6** | 0 → 0 (6 case hạ cấp) |

- Cơ chế đúng: `fallback_cases = 0` ở cả ba điều kiện vì agent dùng `try_call`; lỗi hiện ra ở
  cột `failures` và thành case tự hạ cấp chứ không thành fallback của CLI. `requests` ở `fault=0.2`
  giảm đúng như dự đoán (561 → 543).
- Lệch về số lượng, không lệch về cơ chế: ở `fault=0.05` thực tế 20 retry, thấp hơn kỳ vọng 29.
  Số lần lỗi là biến ngẫu nhiên nhị thức (561 lời gọi, `p ≈ 0,05`), độ lệch chuẩn ≈ √(561 × 0,05) ≈
  5,3, nên 20 cách kỳ vọng khoảng 1,7 độ lệch chuẩn: nằm trong dao động của một lần chạy. Ở
  `fault=0.2`, 6 lời gọi thất bại hẳn so với kỳ vọng 4,5 (độ lệch chuẩn ≈ 2,1) cũng là dao động
  ngẫu nhiên. Dự đoán của tôi chỉ nêu giá trị kỳ vọng mà không nêu khoảng dao động: đó là chỗ thiếu.

## 1. Thí nghiệm độ bền

Số lấy từ `results/runs.csv` (cột `note`, `requests`, `server_calls`, `retries`, `failures`,
`fallback_cases`).

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---|---|---|---|---|
| `fault=0` | `0266ac94ef02` | 561 | 561 | 0 | 0 | 0 |
| `fault=0.05` | `0266ac94ef02` | 561 | 581 | 20 | 0 | 0 |
| `fault=0.2` | `0266ac94ef02` | 543 | 678 | 135 | 6 | 0 |

Cả ba lần chạy dùng cùng `workflow_sha` `0266ac94ef02`, giống lần `final` (561 / 561 / 0 / 0 / 0),
nên khác biệt chỉ do `--fault-rate`.

Giải thích bằng số (nêu metric và điều kiện cho mọi so sánh):

- Retry che được lỗi tới mức `fault` nào? Ở `fault=0.05`, 20 lần lỗi tạm thời đều được retry
  che hết: `failures = 0`, 0 case bị hạ cấp, 100/100 case cho cùng kết luận như `fault=0`. Ở
  `fault=0.2`, retry che được 537/543 lời gọi logic (98,9 %) với 135 retry, nhưng 6 lời gọi gặp lỗi
  cả 3 lần (`failures = 6`), làm 6/100 case bị hạ cấp. Vậy với `max_attempts = 3`, retry che hoàn
  toàn ở `fault=0.05` và bắt đầu để lọt lỗi ở `fault=0.2`, đúng bậc `p³` (0,000125 so với 0,008
  mỗi lời gọi).
- Vì sao `server_calls` lớn hơn `requests` khi có lỗi, và lớn hơn bao nhiêu? Mỗi retry là một lần
  gọi server nữa cho cùng một lời gọi logic, và `cache_hits = 0` (không agent nào hỏi lại cùng một
  thứ), nên `server_calls = requests + retries`: `fault=0.05`: 581 = 561 + 20 (hơn 20, tức +3,6 %);
  `fault=0.2`: 678 = 543 + 135 (hơn 135, tức +24,9 %). Mỗi lần gọi lỗi vẫn bị server ghi audit, nên
  audit có nhiều dòng hơn số evidence được trích dẫn.
- Case nào bị fallback ở `fault=0.2`, và điều đó ảnh hưởng gì tới kết luận của case? CLI không
  fallback case nào (`fallback_cases = 0`); 6 case tự hạ cấp thành `insufficient_evidence` /
  `needs_investigation`, confidence 0,3, hoàn 0 BRL:
  `L3A_MOCK_010`, `L3A_MOCK_063`, `L3A_MOCK_089` (`get_order` lỗi, 0 ref);
  `L3A_MOCK_059` (`get_order_items` lỗi), `L3A_MOCK_067` (`get_payments` lỗi),
  `L3A_MOCK_099` (`get_policy` lỗi). Ở `fault=0` các case này là `unavailable_order_paid` (hoàn
  1528,99), `late_delivery_seller` có `data_conflicts` (hoàn 7,79), `unsupported_claim`,
  `payment_mismatch` (hoàn 15,68), `refund_failed` (hoàn 167,49) và `refund_failed` (hoàn 119,30):
  kết luận đúng bị thay bằng "cần điều tra thêm", nhưng không case nào bị đoán sai hay hoàn sai tiền.
  `requests` giảm 18 (561 → 543) vì case hạ cấp không gọi tiếp các agent sau:
  010 (−5), 063 (−6), 089 (−5), 059 (−1, bỏ policy), 067 (−1, bỏ policy), 099 (0).

## 2. Naive so với resilient (`day24 simulate`)

| Kịch bản | Naive | Lời gọi naive | Resilient | Lời gọi | Retry | Dedup | LLM |
|---|---|---|---|---|---|---|---|
| `happy_path` | OK | 4 | OK | 4 | 0 | 0 | - |
| `transient_timeout` | CRASH (`TimeoutError`) | 2 | OK | 3 | 1 | 0 | - |
| `server_503_twice` | CRASH (`503 service unavailable`) | 1 | OK | 4 | 2 | 0 | - |
| `hung_call` | OK | 2 | OK | 3 | 1 | 0 | - |
| `full_outage` | CRASH | 2 | FALLBACK `insufficient_evidence` | 4 | 2 | 0 | - |
| `not_found` | CRASH | 1 | FALLBACK `insufficient_evidence` | 1 | 0 | 0 | - |
| `bad_response` | CRASH | 2 | FALLBACK `insufficient_evidence` | 2 | 0 | 0 | - |
| `duplicate_calls` | OK | 5 | OK | 2 | 0 | 3 | - |
| `llm_primary_down` | CRASH (`overloaded`) | 1 | OK | 1 | 0 | 0 | secondary |
| `llm_bad_json` | CRASH (`no JSON object`) | 1 | OK | 1 | 0 | 0 | secondary |
| `llm_all_down` | CRASH | 1 | FALLBACK về luật | 1 | 0 | 0 | rule_fallback |

Hai kịch bản và cơ chế sửa trong `resilience.py`:

- `server_503_twice`: naive gọi `get_order` 1 lần, nhận `503` và crash cả lần chạy. Resilient:
  `classify()` thấy chuỗi `503`/`unavailable` ⇒ `ErrorKind.TRANSIENT`, `_call_with_retry` chờ
  backoff (0,5 s rồi 1 s, ±25 % jitter) và gọi lại, lần thứ 3 thành công: 4 lời gọi server, 2 retry,
  kết quả OK.
- `duplicate_calls`: naive gửi 5 lời gọi giống hệt lên server (mỗi lời gọi bị audit và sinh ref
  mới). Resilient chỉ gửi 2: `idempotency_key(case_id, tool, args)` trùng nên lời gọi lặp lấy từ
  cache `_results` hoặc gộp vào future đang chạy trong `_inflight` (dedup 3).

## 3. Phân tích 3 case

Mỗi case: lời khách nói gì, agent nào gọi tool nào, `evidence_ref` nào, kết luận và confidence.

Ref là của lần chạy `final` (ref nằm trong `submission/submission.zip`).

### 3.1 Một case `insufficient_evidence`

**`L3A_MOCK_007`**. Khách nói: *"I paid for order 17730abfa8... and never heard back. What
happened?"* (`claim = payment`).

- coordinator → order-agent `LOOKUP_ORDER`; order-agent gọi `get_order` → ref
  `ev_MOCK_jK6OqhXz3NjzhlZVe6hknD0T9Zln6a57`, `data = {"order_id": ..., "found": false}`, có
  warning `entity not found in source system`. Order-agent handoff `ORDER_NOT_FOUND`.
- Coordinator dừng, không giao cho payment/shipment/refund: không có đơn thì không có payment,
  shipment hay seller nào để tra, và gọi `get_seller` với id đoán là vi phạm luật evidence.
- Kết luận: `insufficient_evidence`, `needs_investigation`, confidence 0,3, hoàn 0 BRL,
  `ESCALATE_TO_MANUAL_REVIEW`, cause `ORDER_NOT_FOUND`, trích dẫn đúng 1 ref (bằng chứng vắng mặt).
  Verifier: `PASS`.
- Vì sao không phải `unsupported_claim`: `unsupported_claim` cần evidence **có** và nói ngược lời
  khách (ví dụ đơn giao đúng hạn). Ở đây không có evidence nào về khoản đã trả; hệ thống không biết
  khách đúng hay sai, chỉ biết đơn không tồn tại trong nguồn. 9/100 case rơi vào nhánh này.

### 3.2 Một case có `data_conflicts`

**`L3A_MOCK_021`**. Khách nói: *"Order be8e8221... arrived 22 days late. I want compensation."*
(`claim = late`).

- order-agent: `get_order` (`ev_MOCK_tm9gjQu7_H9ZQ1-LwSb1I98C16bpHVB1`),
  `get_order_items` (`ev_MOCK_VIdDG7k9Kjjj5kR__bs2eUkpUBnq6txI`): 1 item, `freight_value` 14,10,
  `shipping_limit_date` 2017-12-04 03:31:44.
- shipment-agent: `get_shipment` (`ev_MOCK_Ec44eX2di0AWk25elVV1qWvJtz88W3Yi`): bàn giao 2017-11-29
  18:59:01, hẹn 2017-12-18, giao **2018-01-09** 19:35:24, hãng `carrier_loggi`.
- Xung đột: order ghi `order_delivered_customer_date = 2018-01-08 17:35:24`, shipment ghi
  `delivered_at = 2018-01-09 19:35:24`. Policy-agent lấy `late_delivery`
  (`ev_MOCK_ofv8DRs5CaVKpRtQkXXKQpeUUJ1Wutyt`) và `data_sources`
  (`ev_MOCK__X8JW2HZV8TuUJ7R8Q7zpbSyyvyhirhE`: *carrier tracking (shipment) is authoritative*).
  Output ghi `data_conflicts = [{field: delivered_at, sources: [order, shipment],
  selected_source: shipment, resolution_code: CARRIER_TRACKING_AUTHORITATIVE}]`.
- Suy luận: theo shipment, giao trễ 22 ngày lịch (09/01 so với 18/12); theo order là 21 ngày, cả
  hai đều trễ nên xung đột không đổi loại vấn đề. Bàn giao 29/11 trước hạn 04/12 ⇒ lỗi hãng vận
  chuyển.
- Kết luận: `late_delivery_logistics`, `action_required`, confidence **0,85** (thấp hơn 0,92 vì có
  xung đột), hoàn **14,10 BRL** = tổng `freight_value`, party `logistics_provider` `carrier_loggi`.
  Lời khách "22 days" trùng với số đo, nhưng số đó lấy từ shipment chứ không lấy từ lời khách.
  Payment và refund đã được tra (`SINGLE_CAPTURE`, `NO_REFUND`) nhưng không trích dẫn vì không hỗ
  trợ kết luận.

### 3.3 Một case bạn làm sai hoặc không chắc

**`L3A_MOCK_005`** (đơn `unavailable`). Khách nói: *"Order 68664ce4...: item out of stock and I was
charged anyway."*

- order-agent: `get_order` (`ev_MOCK_G3mxIFLzpshB6py_K6v_OsdAK_qAko4C`, `order_status =
  unavailable`), `get_order_items` (`ev_MOCK_8NoEi6Z-wIeVMVeaMmckSoDhEc13AUuL`, `items: []`);
  payment-agent: `get_payments` (`ev_MOCK_Xc4hmLqbnGoQsb-OtTURA8zQth66Aymt`, 1 capture 245,66);
  policy-agent: `refund` (`ev_MOCK_EMla-pgPZnexQ09-rDlLOPJ8IfbhMmmT`: hoàn toàn bộ, dòng hoàn theo
  `order_id`).
- Kết luận: `unavailable_order_paid`, hoàn **245,66 BRL**, confidence 0,92. Phần này tôi chắc vì
  policy nói rõ.
- Chỗ không chắc: **bên chịu trách nhiệm**. Tôi ghi `seller` với `party_id = null` (hết hàng thường
  do seller), nhưng `items: []` nên không có evidence nào chỉ ra seller nào, và policy `refund`
  không nói ai chịu trách nhiệm. Cũng có thể đáp án là `platform` (sàn đã nhận tiền cho đơn không
  thể giao) hoặc `unknown`. Vấn đề tương tự ở 9 case `canceled_order_paid`/`unavailable_order_paid`
  khác, và ở cách tôi chọn `payment_provider` cho `duplicate_charge`, `platform` cho
  `payment_mismatch`, `no_action` cho `refund_pending`.
- Sẽ sửa thế nào: nếu có thêm thông tin (ví dụ `get_policy` có trường `responsibility` cho đơn
  hết hàng như topic `late_delivery`), đọc bên chịu trách nhiệm từ policy thay vì hard-code; còn
  nếu không có, ghi `unknown` kèm confidence thấp hơn cho riêng trường này sẽ trung thực hơn là
  đoán `seller`.

## 4. Giới hạn

Bài là **mô phỏng**. Với mỗi phần, nêu một hệ quả cụ thể cho kết luận của bạn:

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu theo cấu trúc Olist, có tình huống được tiêm thêm | Mỗi đơn có tối đa 1 refund, mỗi case đúng 1 đơn, xung đột nguồn chỉ là lệch ngày giao 1–2 ngày giữa order và shipment. Luật của tôi (lấy `refunds[-1]`, chỉ xét `referenced_order_ids[0]`) đúng trên bộ này nhưng sẽ sai với đơn có nhiều refund hoặc khiếu nại về nhiều đơn |
| Lời khiếu nại sinh từ mẫu câu | Cả 100 câu là tiếng Anh theo khoảng 20 mẫu, nên 8 regex của `classify_claim` phủ hết. Với tin nhắn thật (tiếng Việt/Bồ Đào Nha, viết tắt, nhiều ý) regex sẽ bỏ sót; khi đó các nhánh dựa vào `claim` (`valid_split_payment`, `unsupported_claim`) dễ sai nhất |
| Gateway chạy local, lỗi tiêm ngẫu nhiên theo `--fault-rate` | Lỗi chỉ có một loại (`503`), độc lập giữa các lần gọi và không có độ trễ, nên 3 lần retry với backoff ngắn là đủ. Lỗi thật thường theo đợt (outage kéo dài vài phút), khi đó cả 3 lần retry cùng thất bại và số case hạ cấp tăng nhanh hơn mô hình `p³` |
| Chấm bằng scorer so với đáp án có sẵn | Những lựa chọn policy không nói rõ (bên chịu trách nhiệm cho đơn huỷ, trạng thái của refund pending, mã hành động) được chấm theo một đáp án cố định; một quyết định hợp lý về nghiệp vụ vẫn có thể mất điểm `semantic`, và điểm không đo được mức hài lòng của khách |

## 5. Ghi nhận hỗ trợ

- **AI**: Claude Code (Anthropic) được dùng để đọc toàn bộ source và tài liệu của repo, lập
  `PLAN.md`, viết script khảo sát dữ liệu qua MCP (ngoài repo), viết `solve_case` trong
  `workflow.py`, điền nháp `ARCHITECTURE.md` và các mục 0, 2, 4 của báo cáo này. Tôi đã đọc lại và
  chịu trách nhiệm giải thích từng dòng trong `workflow.py`. Claude Code cũng viết code, test,
  README của hai bonus trong `advanced/` và chụp ảnh demo bằng Playwright.
- **Tài liệu**: `README.md`, `docs/GUIDE.md`, `docs/mock-server.md`, `docs/resilience.md`,
  `RUBRIC.md`, `RULES.md`, contract trong `contracts/`; bài đọc về idempotency (Stripe) và retry
  với jitter (AWS Builders' Library) trong `docs/READING.md`.
- **Người**: không trao đổi với bạn học về bài này.

## 6. Bonus (nếu làm)

Làm cả hai bonus. Code ở `advanced/`, cách chạy ở
[advanced/README.md](../../advanced/README.md). Test: `pytest advanced -q` cho 17 passed.
`solve_case` và các file được bảo vệ không bị sửa.

### 6.1 MCP Apps: server `case-review`

**Code:** `advanced/case_review/server.py` và `review.html`.

**Tool:**

| Tool | Gắn với | Đầu vào / đầu ra |
|---|---|---|
| `review_case` | `_meta.ui.resourceUri = ui://case-review/review.html` | Trả text cho host không hỗ trợ Apps, kèm `structuredContent`: assessment, refund lines, parties, conflicts, timeline trace, evidence ref → agent đã consume hoặc "không liên kết" |
| `flag_case` | `visibility=["app"]` | Ghi `review/flags.jsonl`, idempotent |
| `list_cases`, `list_flagged` | | |

**Ràng buộc:**

- Server chỉ đọc `outputs/` và `traces/`.
- `case_id` được kiểm tra bằng `CASE_ID_PATTERN`, và đường dẫn phải nằm trong `outputs/`.
- UI là HTML tự chứa, chỉ dùng `textContent`, kiểm tra `event.source === window.parent`, và nói
  JSON-RPC qua `postMessage`:
  - `ui/initialize` → `initialized`;
  - nhận `tool-input`/`tool-result`;
  - gọi `tools/call flag_case`;
  - gửi `size-changed`.

**Test:** `advanced/tests/test_case_review.py`, gồm 10 test với `mcp.Client(server)` in-process.

**Demo:**

- Host là `advanced/case_review/dev_host.py`, một host tối giản tự viết theo đặc tả
  ext-apps 2026-01-26, không dùng `basic-host`.
- Đã duyệt 3 case (021, 007, 005) và đánh dấu case 005 với `WRONG_RESPONSIBLE_PARTY`. Đây chính là
  chỗ không chắc ở mục 3.3.

Case 021: xung đột nguồn, confidence 0,85

![MCP Apps case 021](../../advanced/screenshots/mcp-apps-review-021.png)

Case 007: `insufficient_evidence`, ref của lần chạy `final`

![MCP Apps case 007](../../advanced/screenshots/mcp-apps-review-007.png)

Case 005 được đánh dấu qua `tools/call flag_case`

![MCP Apps case 005 flagged](../../advanced/screenshots/mcp-apps-review-005-flagged.png)

### 6.2 AG-UI: timeline điều tra + chat

**Code:** `advanced/agui/`. `ObservingGateway`/`ObservingTrace` bọc `ResilientGateway`/`TraceWriter`
rồi truyền vào `solve_case` không sửa. Mỗi loại sự kiện được chuyển thành event AG-UI như sau:

| Nguồn | Event AG-UI |
|---|---|
| Lời gọi MCP | `TOOL_CALL_START/ARGS/END/RESULT`. `RESULT` chỉ mang tóm tắt: `evidence_ref`, `domain`, `found`, `retries` |
| `task_assigned` / `handoff` | `STEP_STARTED` / `STEP_FINISHED` |
| Mỗi trace event | `STATE_DELTA add /timeline/-` |
| Output cuối | `STATE_DELTA replace /output` + tin nhắn tóm tắt |

**Chạy:**

- Backend Starlette `POST /agent` chạy solver trong `asyncio.Task` và encode SSE bằng
  `EventEncoder`.
- Lỗi solver trả về `RUN_ERROR`. Nếu client đóng kết nối, task bị huỷ.
- Trace demo ghi riêng vào `traces/agui-trace.jsonl`.
- Chat trả lời bằng luật, chỉ từ output của cùng `threadId`; không dùng LLM.
- Frontend tự parse SSE từ `fetch` và tự áp JSON Patch.

**Test:** `advanced/tests/test_agui.py`, gồm 7 test chạy `solve_case` thật trên evidence source giả:

- thứ tự event;
- snapshot + delta → `status="done"` và đủ 5 loại event;
- hỏi tiếp trong cùng thread;
- solver lỗi → `RUN_ERROR`;
- `case_id` sai;
- tool lỗi 2 lần → `retries=2`, run vẫn hoàn tất.

**Demo:**

- Mock server chạy `--fault-rate 0.05`, với audit để ở file riêng nên không trộn vào audit của lần
  chạy chấm. Ref trong ảnh là của lần chạy demo, không phải lần `final`.
- Ở case 003, `get_policy` bị 503 và được retry 1 lần (↻1; timeline có khoảng backoff khoảng 0,6 s
  trước `get_policy`), run vẫn `xong`.
- Chat trả lời "hoàn bao nhiêu?" và "ai chịu trách nhiệm?" từ output vừa có.

Timeline case 021

![AG-UI case 021](../../advanced/screenshots/agui-run-021.png)

Retry dưới fault 0,05 và chat

![AG-UI retry + chat](../../advanced/screenshots/agui-run-003-retry-chat.png)
