# Architecture Record · Day 24 · Track 3

Thiết kế của `solve_case` trong [src/student_agent/workflow.py](src/student_agent/workflow.py).
Tài liệu chỉ ghi quyết định kiểm chứng được (luật, mã quyết định, sự kiện trace), không ghi prompt
hay chain-of-thought. Hệ thống chạy hoàn toàn bằng luật xác định, không dùng LLM.

## 1. System overview

```text
inputs/<case_id>.json
   │  (CLI ghi case_received)
   ▼
Coordinator ── classify_claim(customer_message) → claim (regex, chỉ để định hướng)
   │            order_id = referenced_order_ids[0]
   │
   ├─ task_assigned → order-agent    : get_order, get_order_items ─┐
   │     order found=false ─────────────► insufficient_evidence     │
   ├─ task_assigned → payment-agent  : get_payments                 │  ResilientGateway.try_call
   ├─ task_assigned → shipment-agent : get_shipment                 ├─ (idempotency, retry 3 lần,
   ├─ task_assigned → refund-agent   : get_refunds                  │   timeout, phân loại lỗi)
   │     có nguồn lỗi ──────────────────► insufficient_evidence     │        │
   │                                                                 │        ▼
   ├─ decide(): luật nghiệp vụ trên evidence → Decision              │   MCP Evidence Gateway
   ├─ task_assigned → policy-agent   : get_policy(topic) ───────────┘   (Bearer MCP_API_KEY)
   │     policy_decided
   ├─ build_output()
   └─ task_assigned → verifier (không gọi tool) → verification_completed (PASS | DOWNGRADE_*)
   ▼
outputs/<case_id>.json + traces/trace.jsonl  (CLI ghi case_finalized)
```

Các case chạy tuần tự (CLI lặp từng case); trong một case các agent chạy tuần tự theo thứ tự cố
định ở trên, nên trace của mỗi case luôn có cùng hình dạng và dễ đọc.

## 2. Agent ownership

| Actor | Input | Trách nhiệm | Output/handoff |
| --- | --- | --- | --- |
| Coordinator | `case` (input JSON) | Đọc lời khách bằng regex → `claim`; lấy `order_id` từ `referenced_order_ids`; giao việc; gọi `decide()` ghép kết luận; ghép output | `task_assigned` cho từng agent; output cuối |
| Order/item | `order_id` | `get_order`; nếu đơn tồn tại thì `get_order_items` (tiền hàng, phí ship, `shipping_limit_date`, seller) | `handoff` `ORDER_FOUND` / `ORDER_NOT_FOUND` / `ORDER_SOURCE_UNAVAILABLE` kèm ref |
| Payment | `order_id` | `get_payments`: các lần capture, `authorization_id`, số tiền | `handoff` `SINGLE_CAPTURE` / `MULTIPLE_CAPTURES` / `NO_CAPTURE` / `PAYMENT_SOURCE_UNAVAILABLE` |
| Shipment | `order_id` | `get_shipment`: ngày giao, ngày hẹn, ngày bàn giao, hãng vận chuyển | `handoff` `SHIPMENT_<STATUS>` / `NO_SHIPMENT` / `SHIPMENT_SOURCE_UNAVAILABLE` |
| Refund | `order_id` | `get_refunds`: trạng thái hoàn tiền, `expected_by`, `failure_reason` | `handoff` `REFUND_<STATUS>` / `NO_REFUND` / `REFUND_SOURCE_UNAVAILABLE` |
| Policy | danh sách topic do `decide()` chọn | `get_policy(topic)` cho đúng loại vấn đề (+ `data_sources` khi có xung đột) | `handoff` `POLICY_FOUND`; `policy_decided` với `decision_code = <PRIMARY_ISSUE>` |
| Verifier | output nháp + tập ref đã consume trong case | Kiểm invariant (mục 6), không gọi tool | `verification_completed` `PASS` hoặc `DOWNGRADE_<lý do>` |

Quyền gọi tool: mỗi agent chỉ gọi tool trong miền của mình (bảng trên). Coordinator và verifier
không gọi tool nào. `get_seller`, `get_product`, `get_customer` không được dùng vì không cần cho
kết luận nào; nhờ vậy không có lời gọi nào với id đoán (ví dụ đơn `unavailable` có `items: []`
nên không có `seller_id` để tra).

## 3. Giao tiếp giữa các agent

- **Envelope giao việc** (coordinator → agent): `case_id`, `order_id`, mã nhiệm vụ
  (`LOOKUP_ORDER`, `CHECK_PAYMENTS`, `CHECK_SHIPMENT`, `CHECK_REFUNDS`, `LOOKUP_POLICY`,
  `VERIFY_OUTPUT`), ghi bằng `task_assigned` (`target` = agent).
- **Envelope trả về** (agent → coordinator): evidence envelope lưu trong `Investigation.evidence`
  theo khoá tool, ref lưu trong `Investigation.consumed` (`ref → agent`), cộng `handoff` với
  `decision_code` tóm tắt kết quả và `evidence_refs` đã dùng.
- **Correlation**: mọi lời gọi và sự kiện mang `case_id` của case; idempotency key của gateway
  gồm `case_id`, và CLI gọi `forget_case` sau mỗi case nên evidence không đi qua case khác.
- **Điều kiện handoff**: agent luôn handoff đúng 1 lần, kể cả khi nguồn lỗi (mã
  `*_SOURCE_UNAVAILABLE`). Order agent trả `ORDER_NOT_FOUND` thì coordinator dừng, không giao cho
  payment/shipment/refund.
- **Timeout và vòng lặp**: timeout mỗi lời gọi do `RetryPolicy.call_timeout` (60 s). Luồng là DAG
  cố định, mỗi agent chạy tối đa 1 lần mỗi case, không có vòng lặp hay giao việc lại.
- Trace chỉ ghi sự kiện quan sát được và mã quyết định; `attributes` của
  `verification_completed` chỉ có `primary_issue` và `claim` (nhãn regex), không có nội dung lời khách.

## 4. Evidence lifecycle

1. Agent gọi `gateway.try_call(tool, case_id=..., **args)`.
2. `EvidenceGateway.call` đã validate envelope theo `mcp-evidence-response-v1` (sai contract →
   `invalid_response`, không dùng dữ liệu).
3. Nhận được thì `Investigation.fetch` lưu envelope theo khoá (`get_order`, `policy:refund`, ...),
   ghi `ref → agent`, và emit `tool_result_consumed` (`tool_name`, `evidence_refs=[ref]`).
4. `decide()` trả về `Decision.cite`: danh sách khoá evidence thật sự hỗ trợ kết luận (theo bảng
   "Evidence cần xem" của GUIDE + policy đã áp). `build_output` đổi khoá thành ref. Evidence đã lấy
   nhưng không liên quan (ví dụ refund rỗng ở case giao trễ) không được trích dẫn.
5. Verifier kiểm mọi ref trong output đều nằm trong `consumed` của chính case đó.
6. `found=false` vẫn là evidence: case đơn không tồn tại trích dẫn ref `get_order` đó.

## 5. Failure policy

| Failure | Retry? | Fallback | Trace event/code |
| --- | --- | --- | --- |
| MCP timeout / 5xx / 429 | Có: tối đa 3 lần, exponential backoff + jitter, `call_timeout` 60s (`resilience.py`). Lỗi tiêm của server là chuỗi `503 service unavailable, try again`, khớp marker `503`/`unavailable`/`try again` sẵn có | `try_call` trả `ok=False`; agent handoff `*_SOURCE_UNAVAILABLE`; coordinator hạ cấp case thành `insufficient_evidence` / `needs_investigation`, confidence 0.3, hoàn 0, giữ các ref đã nhận | `handoff` `*_SOURCE_UNAVAILABLE`, cause `SOURCE_UNAVAILABLE_<TOOL>` |
| Not found | Không: cache âm theo idempotency key. Với server này, entity thiếu trả evidence `found=false` chứ không phải lỗi | Đơn `found=false` → `insufficient_evidence`, trích dẫn ref `get_order` | `handoff` `ORDER_NOT_FOUND`, cause `ORDER_NOT_FOUND` |
| Response sai evidence contract | Không | Như lỗi nguồn: hạ cấp, không dùng dữ liệu đó | cause `SOURCE_UNAVAILABLE_<TOOL>` |
| LLM lỗi / timeout / JSON hỏng | Không áp dụng: hệ thống không dùng LLM, `classify_claim` là regex | Không cần | Không có |
| Source conflict | Không retry (dữ liệu không đổi khi gọi lại) | So `order` với `shipment` cho `delivered_at`, `estimated_delivery_date`, `handed_to_carrier_at`; lệch thì policy agent lấy `get_policy("data_sources")` (shipment là nguồn chuẩn), kết luận theo shipment, ghi `data_conflicts` (`selected_source="shipment"`, `resolution_code="CARRIER_TRACKING_AUTHORITATIVE"`), confidence giảm 0.92 → 0.85 | `tool_result_consumed` của `data_sources`, `policy_decided` |
| Invalid specialist result | Không | Verifier phát hiện vi phạm invariant (mục 6) thì thay output bằng `insufficient_evidence` / `needs_investigation`, confidence 0.3, hoàn 0, giữ ref thật; không sửa số cho khớp | `verification_completed` `DOWNGRADE_<LÝ_DO>` |
| Thiếu policy | Có (qua gateway) | Policy không lấy được thì hạ cấp như lỗi nguồn | cause `POLICY_SOURCE_UNAVAILABLE` |

Vì agent dùng `try_call`, `GatewayError` không thoát ra khỏi `solve_case`: lỗi nguồn thành case hạ
cấp có đủ `task_assigned`/`handoff`/`verification_completed`, thay vì fallback của CLI (cột
`fallback_cases` trong `runs.csv` chỉ đếm fallback của CLI). Số lời gọi thất bại sau retry xem ở
cột `failures`.

Kiểm thử offline: `day24 simulate` và `pytest` (xem `docs/resilience.md`).

## 6. Verification invariants

Verifier (`verify()` trong `workflow.py`) kiểm trước khi chốt, sai một điều là hạ cấp:

1. **Money totals**: `round(Σ refund_lines.amount_brl, 2) == recommended_refund_brl`; mọi dòng > 0.
2. **Status/refund/action**: `no_action` ⇒ không hoàn tiền; `action_required` ⇒ có ít nhất một
   `resolution_action`.
3. **Confidence bounds**: confidence ∈ [0, 1]; `insufficient_evidence` ⇒ confidence ≤ 0.4 và hoàn 0.
4. **Evidence ownership**: mọi ref trong output đã được `tool_result_consumed` trong chính case này.
5. **Claim linkage**: với kết luận khác `insufficient_evidence`, mọi evidence trong `Decision.cite`
   phải có thật (ví dụ giao trễ cần order + items + shipment + policy `late_delivery`), và mọi
   policy được trích phải nằm trong danh sách topic policy agent đã tra.
6. **Entity scope**: `payment_references`, `item_ids`, `seller_ids` trong `affected_entities` phải
   xuất hiện trong evidence payment/item của case.
7. **Responsibility**: party `seller` phải có `party_id` là seller trong items (hoặc `null` khi
   đơn không có item).
8. **Schema**: CLI validate output theo `l3a-output-v2` trước khi ghi file.

Mức confidence: 0.92 khi evidence quyết định thẳng; 0.85 khi phải giải quyết xung đột nguồn; 0.6
khi refund pending quá hạn SLA; 0.3 khi thiếu evidence.

## 7. Reproducibility

- Python 3.11, `python -m pip install -e ".[dev]"` (phụ thuộc pin theo khoảng trong
  `pyproject.toml`: `mcp>=2,<3`, `httpx2>=2,<3`, `jsonschema>=4.25,<5`).
- Không dùng LLM (`LLM_PROVIDER` để trống); không có random trong logic quyết định. Jitter của
  retry chỉ ảnh hưởng thời gian chờ, không ảnh hưởng kết luận.
- Concurrency: 1 case một lúc (vòng lặp của CLI), các agent trong case chạy tuần tự.
- `RetryPolicy` mặc định: `max_attempts=3`, `base_delay=0.5`, `max_delay=8`, `jitter=0.25`,
  `call_timeout=60`.
- Lệnh: `day24 mock-server [--fault-rate F]`, `day24 run --note "..."`, `day24 validate`,
  `day24 package`, `day24 verify --mssv 2A202603449`.
- Một lần chạy 100 case với server local không lỗi mất vài giây; dữ liệu cố định theo
  `day26-mock-world-v1` (kiểm bằng mã băm khi `build-world`).
- Không ghi API key vào tài liệu, trace hay output.
