# PLAN · Day 24 · Track 3 · Multi-Agent MCP + AI Gateway

- Học viên: **ThanDucTrung** · MSSV **2A202603449** · variant **L3A**
- Hạn nộp: **23:59 ngày 10/12/2026 (UTC+7)**
- Việc chính: viết `solve_case()` trong [src/student_agent/workflow.py](src/student_agent/workflow.py),
  chạy thí nghiệm độ bền, điền [ARCHITECTURE.md](ARCHITECTURE.md) và báo cáo cá nhân, đóng gói, nộp.

---

## 0. Tóm tắt hiện trạng repo (sau khi đọc source)

| Thành phần | Trạng thái | Ghi chú |
|---|---|---|
| `workflow.py` | **chưa làm**: `raise NotImplementedError` | nơi duy nhất cần viết code chính |
| `resilience.py` | có sẵn: idempotency, retry 3 lần, backoff + jitter, `try_call` | chỉ được sửa `TRANSIENT_MARKERS`, `NOT_FOUND_MARKERS`, `RetryPolicy` |
| `fallback.py`, `cli.py` | có sẵn: case gặp `GatewayError` → `insufficient_evidence` | **không sửa** `cli.py` |
| `trace.py` | `TraceWriter.emit(...)` tự validate schema | `evidence_refs` ≤ 20 / event |
| `llm_gateway.py` | tuỳ chọn, có failover + circuit breaker + rule fallback | **không cần dùng**, regex đủ |
| `verify.py` | 9 mục kiểm tra trước khi nộp | **không sửa** |
| `.venv`, `.env`, `inputs/`, `mock-data/` | **chưa có** | phải làm Bước 1 |
| `ARCHITECTURE.md` | còn `TODO` | phải điền hết |
| `report/individual/2A202603449_ThanDucTrung.md` | chưa có | chép từ `TEMPLATE.md` |

### Những bẫy đọc được từ source (rất quan trọng)

1. **`verify` mục 5** quét mọi file `.py` trong `src/student_agent/` **không thuộc** danh sách
   starter: nếu chứa chuỗi `world.json`, `audit.jsonl` hoặc `mock-data` (kể cả trong comment,
   docstring) → FAIL. ⇒ Trong `workflow.py` và module mới **không được viết 3 chuỗi đó ở đâu cả**.
2. **`verify` mục 9** đếm chữ `TODO` trong `ARCHITECTURE.md` (kể cả trong câu văn) → phải bằng 0.
3. **`verify` mục 8**: đúng 1 file `report/individual/2A202603449_*.md`, không còn `<điền`,
   ≥ 8 con số, có chữ `mô phỏng` và `Ghi nhận hỗ trợ`.
4. **`verify` mục 6**: `results/runs.csv` cần ≥ 3 giá trị `--note` khác nhau, và dòng cuối phải có
   `workflow_sha` == hash hiện tại của `workflow.py` ⇒ **sửa `workflow.py` sau lần run cuối là FAIL**.
5. **Trần 60 điểm** nếu commit dự đoán **sau** lần `day24 run --note "fault=..."` đầu tiên.
6. Bài chấm theo `outputs/` của **lần run cuối** ⇒ lần cuối phải là server `fault-rate 0`.
7. `evidence_refs` phải do server cấp cho key của mình; đổi `MCP_API_KEY` hoặc xoá audit ⇒ phải run lại.
8. Gọi tool với entity ngoài scope case ⇒ `outside the scope of case` (invalid_request, không retry)
   ⇒ case rơi fallback. Chỉ dùng id lấy từ `case["referenced_order_ids"]` và từ evidence trả về.
9. Scorer: `semantic 45%`, `evidence 15%` (F1: thiếu nhóm evidence bắt buộc bị trừ, **trích
   evidence thừa/sai domain cũng bị trừ**), `provenance 15%`, `consistency 10%`, `schema 5%`,
   `calibration 5%` (confidence ≈ xác suất đúng), `workflow 5%`. `efficiency = 0` với L3A ⇒
   gọi thêm tool không mất điểm, nhưng **chỉ trích dẫn ref liên quan**.

---

## 1. Cài đặt & dữ liệu (≈15 phút) · Checkpoint 0:00

```powershell
py -3 -m venv .venv
Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
Copy-Item .env.example .env
powershell -ExecutionPolicy Bypass -File scripts\download_data.ps1
```

- [ ] Sửa `.env`: `MCP_API_KEY=sk-team-2A202603449_<chuỗi ngẫu nhiên ≥ 5 ký tự>` (phần sau
      `sk-team-` ≥ 16 ký tự, chỉ `[A-Za-z0-9_-]`). **Không đổi key sau khi đã run thật.**
- [ ] `pytest -q` PASS.
- [ ] `day24 validate-inputs` → `OK: l3a / olist-v2 / 100 cases`.
- [ ] Terminal riêng: `day24 mock-server` (để chạy suốt buổi).
- [ ] `day24 mcp-tools` → 9 tool: `get_order`, `get_order_items`, `get_payments`, `get_shipment`,
      `get_refunds`, `get_seller`, `get_customer`, `get_product`, `get_policy`.

## 2. Khảo sát dữ liệu (≈15 phút) · Checkpoint 0:15

Mục tiêu: biết **chính xác** hình dạng dữ liệu và **nội dung 5 policy** trước khi viết luật.

- [ ] Viết tạm một solver khảo sát (dùng `day24 run --solver ...` hoặc vài dòng trong `solve_case`)
      gọi cho vài case: `get_order`, `get_order_items`, `get_payments`, `get_shipment`,
      `get_refunds`, và `get_policy` với cả 5 topic `refund`, `late_delivery`, `refund_sla`,
      `payments`, `data_sources`. In ra stdout để đọc.
- [ ] Ghi lại nội dung policy (tỉ lệ hoàn, bên chịu trách nhiệm, mã hành động, SLA hoàn tiền,
      nguồn tin cậy khi xung đột). **Mọi con số tiền hoàn, party, action lấy từ đây, không đoán.**
- [ ] Ghi lại cấu trúc `get_refunds` (trường status, `refund_id`, hạn xử lý, lý do lỗi) – phần này
      là dữ liệu bổ sung, không có trong Olist nên phải xem thực tế.
- [ ] Đọc lướt `inputs/*.json` để xem các mẫu câu khiếu nại (phục vụ regex phân loại lời khách).
- [ ] Xoá code khảo sát khỏi `workflow.py` khi xong (không để lại chuỗi bị cấm, mục 0.1).

Hình dạng dữ liệu đã biết từ `src/evidence_mock/olist_world.py`:

| Tool | Trường dùng được |
|---|---|
| `get_order` | `order_id`, `customer_id`, `order_status` (`delivered`, `canceled`, `unavailable`, ...), `order_purchase_timestamp`, `order_approved_at`, `order_delivered_carrier_date`, `order_delivered_customer_date`, `order_estimated_delivery_date`; không tồn tại ⇒ `{"order_id", "found": false}` |
| `get_order_items` | `{order_id, found, items: [{item_id ("<oid>#n"), product_id, seller_id, shipping_limit_date, price, freight_value}]}` |
| `get_payments` | `{order_id, found, payments: [{payment_reference, authorization_id, payment_sequential, payment_type, payment_installments, payment_value, status, captured_at}]}` |
| `get_shipment` | `shipment_id`, `carrier_id`, `handed_to_carrier_at`, `shipping_limit_date` (max các item), `estimated_delivery_date`, `delivered_at`, `status`, `tracking[]`; không có ⇒ `found: false` |
| `get_refunds` | `{order_id, found, refunds: [...]}` (xem thực tế ở bước 2) |
| `get_policy(topic)` | `{topic, ...luật}` |

Định dạng thời gian: `"YYYY-MM-DD HH:MM:SS"`.

## 3. Thiết kế `solve_case` (code chính) · Checkpoint 0:30 → 2:00

### 3.1 Cấu trúc module

Có thể tách ra file mới trong `src/student_agent/` (được phép), ví dụ:

```
src/student_agent/
  workflow.py        solve_case(): coordinator + gọi các agent + verifier
  agents.py          OrderAgent, PaymentAgent, ShipmentAgent, RefundAgent, PolicyAgent
  rules.py           phân loại lời khách (regex), luật quyết định primary_issue, tính tiền hoàn
  verifier.py        kiểm invariant, hạ cấp kết luận
```

> Nhớ: `results.workflow_sha` chỉ hash `workflow.py`, nhưng vẫn coi mọi file là "đóng băng" sau
> lần run cuối. Và không file nào được chứa chuỗi `mock-data` / `world.json` / `audit.jsonl`.

### 3.2 Helper trace (dùng chung)

- `assign(agent, code)` → `task_assigned` (actor `coordinator`, `target=agent`, `decision_code`).
- `consumed(agent, tool, ev)` → `tool_result_consumed` (`tool_name`, `evidence_refs=[ref]`).
- `handoff(agent, code)` → `handoff` (actor agent, `target="coordinator"`).
- `policy_decided(code, refs)` (tuỳ chọn, actor `policy-agent`).
- `verified(code, refs)` → `verification_completed` (actor `verifier`, `PASS` hoặc lý do hạ cấp).
- Giữ một `EvidenceBag` trong case: `{ref: (agent, tool, domain)}` để verifier đối chiếu.

### 3.3 Luồng một case

```
case_received (CLI)
 └─ Coordinator: đọc lời khách → claimed_issue (regex), order_id = referenced_order_ids[0]
     ├─ order-agent   : get_order (+ get_order_items)          → ORDER_FOUND | ORDER_NOT_FOUND
     │     not found  → insufficient_evidence, trích ref get_order (bằng chứng vắng mặt), dừng
     ├─ payment-agent : get_payments                            → PAYMENT_DUPLICATE | OVERCHARGE | SPLIT_OK | PAID | NONE
     ├─ shipment-agent: get_shipment                            → LATE_SELLER | LATE_LOGISTICS | ON_TIME | NO_SHIPMENT
     ├─ refund-agent  : get_refunds                             → REFUND_PENDING | REFUND_FAILED | NONE
     ├─ policy-agent  : get_policy(topic theo issue) (+ data_sources nếu xung đột)
     ├─ Coordinator: ghép output nháp
     └─ verifier: kiểm invariant → PASS | DOWNGRADE_<lý do>
case_finalized (CLI)
```

- Dùng `gateway.try_call(...)` cho các agent để tự hạ cấp (`needs_investigation`, confidence thấp)
  khi một nguồn lỗi, thay vì để CLI fallback (fallback CLI không có `task_assigned`/`handoff` ⇒
  điểm workflow thấp).
- Các agent độc lập có thể gọi song song bằng `asyncio.gather` (cùng một case, idempotency an toàn).
- Chỉ gọi `get_seller`/`get_product`/`get_customer` với id lấy từ evidence; **không** gọi với id đoán.
  Với `unavailable_order_paid` thường `items: []` ⇒ `seller_ids` rỗng, không gọi `get_seller`.

### 3.4 Luật quyết định `primary_issue` (dựa trên evidence, lời khách chỉ để định hướng)

Thứ tự kiểm tra gợi ý (chỉnh sau khi xem policy + dữ liệu thật ở Bước 2):

1. **`insufficient_evidence`**: order `found=false`, hoặc thiếu evidence bắt buộc cho loại vấn đề
   (nguồn lỗi sau retry). Confidence thấp (≈ 0.2–0.4), refund 0, `needs_investigation`.
2. **Refund** (nếu khách nói về hoàn tiền hoặc có bản ghi refund):
   - đang xử lý và còn trong hạn `refund_sla` → `refund_pending`;
   - lỗi phía cổng thanh toán → `refund_failed` (party `payment_provider`).
3. **Trạng thái đơn**:
   - `order_status == "canceled"` và có capture → `canceled_order_paid`;
   - `order_status == "unavailable"` và có capture → `unavailable_order_paid`.
4. **Thanh toán** (khi có nhiều capture hoặc khách kêu bị trừ tiền):
   - `expected = Σ(price + freight_value)` của items;
   - có ≥ 2 capture **cùng `authorization_id` và cùng `payment_value`** → `duplicate_charge`;
   - `Σ payment_value > expected + 0.01` → `payment_mismatch` (tiền thừa = chênh lệch);
   - nhiều capture, tổng ≈ expected → `valid_split_payment` (`no_action`, refund 0).
5. **Giao hàng** (khi khách kêu trễ):
   - trễ = **ngày** của `delivered_at` > **ngày** của `estimated_delivery_date` (so ngày lịch, bỏ giờ);
   - nếu trễ: `handed_to_carrier_at` > `shipping_limit_date` muộn nhất (so **cả ngày và giờ**)
     → `late_delivery_seller` (party `seller`, `party_id=seller_id`); ngược lại →
     `late_delivery_logistics` (party `logistics_provider`, `party_id=carrier_id`);
   - không trễ mà khách nói trễ → `unsupported_claim` (`no_action`).
6. Evidence **có** nhưng nói ngược lời khách → `unsupported_claim`; **không có** evidence → `insufficient_evidence`.

Phân biệt bằng regex lời khách (`claimed_issue`): `charged twice|double`, `canceled`,
`unavailable|out of stock`, `late|delay|days`, `refund`, `split|installment`... Lời khách chỉ dùng
để chọn nhánh kiểm tra và phát hiện `unsupported_claim`; **số tiền/số ngày khách nói không bao giờ
được dùng làm kết quả**.

### 3.5 Xung đột nguồn (`data_conflicts`)

- So `order.order_delivered_customer_date` vs `shipment.delivered_at` (và nếu cần
  `order_estimated_delivery_date` vs `shipment.estimated_delivery_date`,
  `order_delivered_carrier_date` vs `shipment.handed_to_carrier_at`).
- Lệch ⇒ policy-agent gọi `get_policy(topic="data_sources")`, dùng nguồn được tin để kết luận, ghi:
  `{"field": "delivered_at", "sources": ["order", "shipment"], "selected_source": "<theo policy>", "resolution_code": "<MÃ>"}`.
- Trích ref `data_sources` policy và cả 2 ref nguồn.

### 3.6 Ghép output (theo `contracts/schemas/l3a-output-v2.schema.json`)

- `assessment`: `primary_issue`, `case_status` (`action_required` | `no_action` | `needs_investigation`),
  `confidence` ∈ [0,1].
- `affected_entities`: `order_ids`, `item_ids`, `seller_ids`, `payment_references`, `shipment_ids`
  — **chỉ entity liên quan tới kết luận** (ví dụ duplicate: chỉ 2 payment_reference trùng).
- `root_cause_analysis.ranked_causes`: `cause_code` khớp `^[A-Z][A-Z0-9_]{2,79}$`
  (ví dụ `DUPLICATE_CAPTURE`, `SELLER_LATE_HANDOVER`, `CARRIER_DELAY`, ...).
- `responsible_parties`: theo policy (`seller`/`platform`/`logistics_provider`/`payment_provider`/`customer`/`unknown`).
- `evidence_refs`: ≤ 30, duy nhất, **chỉ các ref đã `tool_result_consumed`** và liên quan
  (bảng "Evidence cần xem" trong [docs/GUIDE.md](docs/GUIDE.md) + ref policy).
- `financial_resolution`: `currency="BRL"`, `recommended_refund_brl = round(Σ lines, 2)`,
  `refund_lines[{reason_code, amount_brl, entity_id}]` với `entity_id` là order_id / payment_reference / refund_id.
- `resolution_actions`: mã hành động lấy từ policy, duy nhất, ≤ 8.

### 3.7 Verifier (không gọi tool)

Kiểm trước khi trả output; fail thì **hạ cấp** (không "sửa cho đẹp"), ghi `verification_completed`:

- [ ] `round(Σ refund_lines.amount_brl, 2) == recommended_refund_brl`.
- [ ] `no_action` ⇒ refund 0; `action_required` ⇒ có ≥ 1 action; `needs_investigation` ⇒ có
      action escalate.
- [ ] `insufficient_evidence` ⇒ confidence thấp (≤ 0.4), refund 0.
- [ ] Mọi `evidence_refs` ∈ `EvidenceBag` của **case này** và đã có `tool_result_consumed`.
- [ ] Entity trong `affected_entities` xuất hiện trong evidence (đúng order, đúng payment_reference).
- [ ] Nếu party là `seller` thì `party_id` là seller_id trong items.
- [ ] Confidence: dữ liệu rõ ràng ≈ 0.85–0.95; có xung đột / phải suy luận ≈ 0.6–0.75; hạ cấp ≈ 0.2–0.4.

### 3.8 Vòng phát triển

1. Order agent + nhánh `insufficient_evidence` → `day24 run --note "dev"` → `day24 validate`.
2. Payment agent (5 loại thanh toán: `duplicate_charge`, `payment_mismatch`, `valid_split_payment`,
   `canceled_order_paid`, `unavailable_order_paid`) → run lại. **Checkpoint 1:15**.
3. Shipment + refund + policy + `data_conflicts` (`late_delivery_*`, `refund_*`, `unsupported_claim`).
4. Verifier. Mở vài file `outputs/` + `traces/trace.jsonl`, so với lời khách.
5. Thống kê phân bố `primary_issue` trên 100 case (script nhỏ đọc `outputs/`) để phát hiện luật lệch.
6. Mục tiêu **Checkpoint 2:00**: `day24 run --note "dev"` → `Fallback cases: 0`, `day24 validate` OK.

> Mọi lần chạy khi đang code dùng `--note "dev"` (có thể `dev2`, `dev3`...). **Chưa** dùng `fault=...`.

## 4. Thí nghiệm độ bền (≈30 phút) · Checkpoint 2:00

**Đóng băng code trước** (để `workflow_sha` của 3 lần fault và lần final giống nhau).

- [ ] Chép `report/individual/TEMPLATE.md` → `report/individual/2A202603449_ThanDucTrung.md`.
- [ ] Điền **mục 0 (dự đoán)** có cơ chế. Gợi ý lập luận:
      - `fault=0`: retries 0, fallback 0 (không có lỗi tiêm).
      - `fault=0.05`: retries ≈ `server_calls × 0.05` (ví dụ ~N×0.05), fallback ≈ 0 vì xác suất
        3 lần lỗi liên tiếp = 0.05³ ≈ 0.0001/lời gọi.
      - `fault=0.2`: retries ≈ `0.2 × server_calls`, xác suất hết retry = 0.2³ = 0.008/lời gọi ⇒
        với ~N lời gọi logic thì kỳ vọng ≈ 0.008·N lời gọi thất bại ⇒ vài case hạ cấp/fallback.
      (Thay N = số `requests` của lần `dev` cuối.)
- [ ] **Commit dự đoán TRƯỚC lần chạy fault đầu tiên**:
      ```powershell
      git add report/individual/2A202603449_ThanDucTrung.md
      git commit -m "Du doan thi nghiem"
      ```
- [ ] Với mỗi F ∈ {0, 0.05, 0.2}: dừng server, `day24 mock-server --fault-rate F`, rồi
      `day24 run --note "fault=F"`. (`fault=0.2` mất ~1,5 phút, bình thường.)
- [ ] Đọc stderr `FALLBACK <case>: ...` (nếu có). Nếu thông báo lỗi không khớp marker, cập nhật
      `TRANSIENT_MARKERS`/`NOT_FOUND_MARKERS` trong `resilience.py` (chỉ phần được phép sửa) và ghi
      chuỗi lỗi vào mục 5 ARCHITECTURE.md. Lỗi server tiêm là `"503 service unavailable, try again"`,
      đã khớp marker sẵn.
- [ ] `day24 simulate` → chép bảng vào mục 2 báo cáo.

## 5. ARCHITECTURE.md (≈15 phút)

Điền đủ 7 mục, **xoá mọi chữ `TODO`** (kể cả trong đoạn hướng dẫn):

1. System overview: sơ đồ luồng thật của mình.
2. Agent ownership: bảng actor → tool được phép gọi (order: `get_order`, `get_order_items`,
   `get_seller`, `get_product`; payment: `get_payments`; shipment: `get_shipment`; refund:
   `get_refunds`; policy: `get_policy`; coordinator & verifier: không gọi tool). Thêm hàng Refund.
3. Giao tiếp: envelope coordinator ↔ agent (case_id, order_id, task code; kết quả = facts + refs +
   decision_code), điều kiện handoff, không có vòng lặp (DAG cố định, mỗi agent chạy 1 lần/case).
4. Evidence lifecycle: validate envelope (đã có trong `mcp_gateway`), lưu ref vào `EvidenceBag`,
   emit `tool_result_consumed`, map ref → claim, `forget_case` sau mỗi case.
5. Failure policy: điền 2 hàng còn `TODO` — **Source conflict** (không retry; `get_policy(data_sources)`;
   ghi `data_conflicts`; confidence giảm) và **Invalid specialist result** (không retry; verifier hạ
   cấp `needs_investigation`; `verification_completed` với `DOWNGRADE_...`).
6. Verification invariants: liệt kê như mục 3.7.
7. Reproducibility: Python 3.11+, `pip install -e ".[dev]"`, rules-only (không LLM), chạy tuần tự
   từng case, không random seed trong logic, lệnh chạy, `RetryPolicy` mặc định.

## 6. Báo cáo cá nhân (≈25 phút) · Checkpoint 2:30

File `report/individual/2A202603449_ThanDucTrung.md`:

- [ ] Mục 1: bảng 3 dòng `fault=0/0.05/0.2` **chép đúng từ `results/runs.csv`** (`workflow_sha`,
      `requests`, `server_calls`, `retries`, `failures`, `fallback_cases`). Lệch số ⇒ trần 60 điểm.
- [ ] Giải thích bằng số: retry che lỗi tới mức fault nào; vì sao `server_calls > requests` khi có
      lỗi (mỗi retry là một server call; `server_calls ≈ requests − cache_hits + retries`).
- [ ] Mục 2: bảng `day24 simulate` + một kịch bản (vd. `server_503_twice` naive CRASH → resilient
      OK nhờ `_call_with_retry`; hoặc `duplicate_calls` 5 → 2 nhờ idempotency key + in-flight join).
- [ ] Mục 3: 3 case khó — 1 `insufficient_evidence`, 1 có `data_conflicts`, 1 case sai/không chắc;
      ghi lời khách, agent → tool → `evidence_ref`, kết luận, confidence.
- [ ] Mục 4: 4 phần **mô phỏng** (dữ liệu, lời khiếu nại, gateway + lỗi tiêm, cách chấm), mỗi phần
      1 hệ quả cụ thể.
- [ ] Mục 5 **Ghi nhận hỗ trợ**: AI (Claude Code: đọc source, lập plan, hỗ trợ code phần nào), tài liệu, người.
- [ ] Mọi so sánh có **metric + điều kiện**. Không còn `<điền`. Điền URL fork, mã commit dự đoán.

## 7. Chạy cuối, đóng gói, nộp (≈15 phút) · Checkpoint 2:30–3:00

```powershell
# Terminal server: dừng server cũ, chạy lại KHÔNG có --fault-rate
day24 mock-server

# Terminal làm việc
pytest -q
day24 run --note "final"          # phải là lần run CUỐI, Fallback cases: 0
day24 validate
day24 package                     # tạo submission/submission.zip
day24 verify --mssv 2A202603449   # 9 mục đều [PASS]
```

- [ ] Sau `final` **không sửa** `workflow.py` (nếu sửa: run `final` lại + `package` lại).
- [ ] Commit & push:
      ```powershell
      git add -- src/student_agent/ ARCHITECTURE.md results/runs.csv submission/submission.zip
      git add -- report/individual/2A202603449_ThanDucTrung.md
      git diff --cached --name-only   # KHÔNG có .env
      git commit -m "Nop bai Day 24 Track 3"
      git push
      ```
- [ ] Fork **Public**, mở được trong cửa sổ ẩn danh.
- [ ] Nộp link fork lên LMS trước 23:59 10/12/2026.

## 8. Bonus (tuỳ chọn, +5 mỗi bài, sau khi bài chính xong)

`python -m pip install -e ".[dev,advanced]"`, code để trong `advanced/` có README.

- **MCP Apps** ([docs/advanced/01-mcp-apps.md](docs/advanced/01-mcp-apps.md)): server `case-review`
  chỉ đọc `outputs/` + `traces/`; `review_case` có UI `ui://case-review/review.html`;
  `flag_case` (visibility `["app"]`, idempotent, ghi `review/flags.jsonl`); test in-process; ảnh chụp.
- **AG-UI** ([docs/advanced/02-ag-ui.md](docs/advanced/02-ag-ui.md)): bọc `ObservingGateway` /
  `ObservingTrace`, stream SSE `RUN_STARTED → STEP_*/TOOL_CALL_*/STATE_DELTA → RUN_FINISHED`;
  chat trả lời chỉ từ output; test thứ tự sự kiện; ảnh chụp.

> Lưu ý: code bonus **không đặt trong `src/student_agent/`** nếu có nhắc tới các file của server,
> để không dính `verify` mục 5.

---

## 9. Phân bổ thời gian & mức ưu tiên điểm

| Mốc | Việc | Điểm liên quan |
|---|---|---|
| 0:00–0:15 | Setup, dữ liệu, server | điều kiện để làm |
| 0:15–0:30 | Khảo sát dữ liệu + policy | nền cho 45% semantic |
| 0:30–1:15 | Order + payment agent, schema hợp lệ | scorer (50 điểm) |
| 1:15–2:00 | Shipment, refund, policy, conflict, verifier | scorer |
| 2:00–2:30 | Dự đoán → commit → 3 run fault → simulate | 20 điểm thí nghiệm |
| 2:30–3:00 | ARCHITECTURE (10) + báo cáo (20) + final run + verify + nộp | 30 điểm |

Nếu thiếu thời gian: ưu tiên (1) output đúng schema cho 100 case + trace đủ event, (2) commit dự đoán
đúng thứ tự và 3 run fault, (3) ARCHITECTURE + báo cáo đủ mục để `verify` PASS, rồi mới tinh chỉnh
luật nghiệp vụ.

## 10. Checklist cuối cùng

- [ ] `pytest -q` PASS
- [ ] `results/runs.csv` có `dev`, `fault=0`, `fault=0.05`, `fault=0.2`, `final` (final là dòng cuối)
- [ ] Commit "Du doan thi nghiem" có thời điểm **trước** dòng `fault=` đầu tiên trong `runs.csv`
- [ ] `day24 verify --mssv 2A202603449` → 9/9 PASS
- [ ] `ARCHITECTURE.md` 0 `TODO`; báo cáo 0 `<điền`
- [ ] Không commit `.env`, `inputs/`, `outputs/`, `traces/`, `mock-data/`, `case-set.json`
- [ ] Không sửa `tests/`, `contracts/`, `src/evidence_mock/`, `verify.py`, `submission.py`,
      `results.py`, `cli.py`, `scripts/`, `.github/`
- [ ] Giải thích được mọi dòng trong `workflow.py` (coach có thể hỏi: dòng quyết định
      `primary_issue`; vì sao `insufficient_evidence` chứ không phải `unsupported_claim`; lỗi 503 đi
      qua `mcp_gateway` → `classify` → `_call_with_retry` → `GatewayError` → `try_call`/fallback CLI)
