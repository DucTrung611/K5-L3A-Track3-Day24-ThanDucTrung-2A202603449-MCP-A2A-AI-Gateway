# Báo cáo Day 24 · Track 3 · Than Duc Trung · 2A202603449

Fork: https://github.com/DucTrung611/K5-L3A-Track3-Day24-ThanDucTrung-2A202603449-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán: <điền mã commit>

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

<điền đối chiếu>

## 1. Thí nghiệm độ bền

Số lấy từ `results/runs.csv` (cột `note`, `requests`, `server_calls`, `retries`, `failures`,
`fallback_cases`).

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---|---|---|---|---|
| `fault=0` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |
| `fault=0.05` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |
| `fault=0.2` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |

Giải thích bằng số (nêu metric và điều kiện cho mọi so sánh):

- Retry che được lỗi tới mức `fault` nào? <điền>
- Vì sao `server_calls` lớn hơn `requests` khi có lỗi, và lớn hơn bao nhiêu? <điền>
- Case nào bị fallback ở `fault=0.2`, và điều đó ảnh hưởng gì tới kết luận của case? <điền>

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
| Dữ liệu theo cấu trúc Olist, có tình huống được tiêm thêm | Mỗi đơn có tối đa 1 refund, mỗi case đúng 1 đơn, xung đột nguồn chỉ là lệch ngày giao 1–2 ngày giữa order và shipment. Luật của tôi (lấy `refunds[-1]`, chỉ xét `referenced_order_ids[0]`) đúng trên bộ này nhưng sẽ sai với đơn có nhiều refund hoặc khiếu nại về nhiều đơn |
| Lời khiếu nại sinh từ mẫu câu | Cả 100 câu là tiếng Anh theo khoảng 20 mẫu, nên 8 regex của `classify_claim` phủ hết. Với tin nhắn thật (tiếng Việt/Bồ Đào Nha, viết tắt, nhiều ý) regex sẽ bỏ sót; khi đó các nhánh dựa vào `claim` (`valid_split_payment`, `unsupported_claim`) dễ sai nhất |
| Gateway chạy local, lỗi tiêm ngẫu nhiên theo `--fault-rate` | Lỗi chỉ có một loại (`503`), độc lập giữa các lần gọi và không có độ trễ, nên 3 lần retry với backoff ngắn là đủ. Lỗi thật thường theo đợt (outage kéo dài vài phút), khi đó cả 3 lần retry cùng thất bại và số case hạ cấp tăng nhanh hơn mô hình `p³` |
| Chấm bằng scorer so với đáp án có sẵn | Những lựa chọn policy không nói rõ (bên chịu trách nhiệm cho đơn huỷ, trạng thái của refund pending, mã hành động) được chấm theo một đáp án cố định; một quyết định hợp lý về nghiệp vụ vẫn có thể mất điểm `semantic`, và điểm không đo được mức hài lòng của khách |

## 5. Ghi nhận hỗ trợ

- **AI**: Claude Code (Anthropic) được dùng để đọc toàn bộ source và tài liệu của repo, lập
  `PLAN.md`, viết script khảo sát dữ liệu qua MCP (ngoài repo), viết `solve_case` trong
  `workflow.py`, điền nháp `ARCHITECTURE.md` và các mục 0, 2, 4 của báo cáo này. Tôi đã đọc lại và
  chịu trách nhiệm giải thích từng dòng trong `workflow.py`.
- **Tài liệu**: `README.md`, `docs/GUIDE.md`, `docs/mock-server.md`, `docs/resilience.md`,
  `RUBRIC.md`, `RULES.md`, contract trong `contracts/`; bài đọc về idempotency (Stripe) và retry
  với jitter (AWS Builders' Library) trong `docs/READING.md`.
- **Người**: không trao đổi với bạn học về bài này.

## 6. Bonus (nếu làm)

Không làm bài nâng cao.
