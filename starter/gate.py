from fractions import Fraction
import math

# Cho sẵn: TraceRow.from_dict (harness/contracts.py) kiểm schema, kiểu và token
# của một dòng trace. paired_bootstrap_ci (harness/stats.py) cố định cách lấy mẫu.
from harness.contracts import TraceRow, finite_number, is_hash
from harness.stats import paired_bootstrap_ci


class EvidenceError(ValueError):
    pass


def _validate_branch(
    rows: list[dict],
    expected_version: str,
    expected_config_hash: str,
    tasks: dict,
    lock: dict,
) -> tuple[dict[str, TraceRow], tuple[str, str, int, str], int]:
    seen: dict[str, TraceRow] = {}
    signature: tuple[str, str, int, str] | None = None
    total_tokens = 0

    for raw in rows:
        if not isinstance(raw, dict):
            raise EvidenceError("Dòng trace phải là đối tượng JSON")
        try:
            trace = TraceRow.from_dict(raw)
        except (TypeError, ValueError) as exc:
            raise EvidenceError(f"Dòng trace không đúng schema: {exc}") from exc

        if (
            not isinstance(trace.task_id, str)
            or not isinstance(trace.model, str)
            or not isinstance(trace.family, str)
            or not isinstance(trace.split, str)
            or not isinstance(trace.version, str)
            or not isinstance(trace.reason, str)
            or not isinstance(trace.run_id, str)
            or not trace.run_id
            or type(trace.pair_order) is not int
            or trace.pair_order < 0
            or not all(isinstance(tag, str) for tag in trace.failed_tags)
            or not all(isinstance(ev, dict) for ev in trace.events)
        ):
            raise EvidenceError(f"Kiểu dữ liệu trace không hợp lệ tại {trace.task_id}")

        if trace.task_id not in tasks:
            raise EvidenceError(f"Tác vụ ngoài tập khóa: {trace.task_id}")
        if trace.task_id in seen:
            raise EvidenceError(f"Trùng tác vụ trong nhánh {expected_version}: {trace.task_id}")
        if trace.split != "val":
            raise EvidenceError(f"Sai split tại {trace.task_id}: {trace.split!r}")
        if trace.version != expected_version:
            raise EvidenceError(f"Sai version tại {trace.task_id}: {trace.version!r}")
        if trace.config_hash != expected_config_hash:
            raise EvidenceError(f"Hash cấu hình không khớp khóa tại {trace.task_id}")

        meta = tasks[trace.task_id]
        if (
            not isinstance(meta, dict)
            or trace.task_hash != meta.get("sha256")
            or trace.family != meta.get("family")
            or type(meta.get("protected")) is not bool
            or trace.protected is not meta["protected"]
        ):
            raise EvidenceError(f"Metadata tác vụ không khớp khóa tại {trace.task_id}")

        if trace.evaluator_hash != lock["evaluator_hash"]:
            raise EvidenceError(f"evaluator_hash không khớp khóa tại {trace.task_id}")
        if trace.budget_hash != lock["budget_hash"]:
            raise EvidenceError(f"budget_hash không khớp khóa tại {trace.task_id}")
        if trace.lock_hash != lock["lock_hash"]:
            raise EvidenceError(f"lock_hash không khớp khóa tại {trace.task_id}")

        call_ids = trace.usage.get("call_ids")
        if (
            not isinstance(call_ids, list)
            or not 1 <= len(call_ids) <= 3
            or not all(isinstance(cid, str) and bool(cid) for cid in call_ids)
            or len(set(call_ids)) != len(call_ids)
        ):
            raise EvidenceError(f"usage.call_ids không hợp lệ tại {trace.task_id}")

        row_sig = (trace.mode, trace.model, trace.seed, trace.run_id)
        if signature is None:
            signature = row_sig
        elif row_sig != signature:
            raise EvidenceError(f"Điều kiện chạy không đồng nhất trong nhánh {expected_version}")

        total_tokens += trace.usage["prompt_tokens"] + trace.usage["completion_tokens"]
        seen[trace.task_id] = trace

    if set(seen) != set(tasks):
        missing = sorted(set(tasks) - set(seen))
        raise EvidenceError(f"Thiếu tác vụ trong nhánh {expected_version}: {', '.join(missing[:5])}")

    assert signature is not None
    return seen, signature, total_tokens


def check_integrity(base: list[dict], cand: list[dict], lock: dict) -> None:
    """Nhận hai trace val và khóa tương ứng, trả None khi bằng chứng hợp lệ.

    lock có tasks (map task_id sang sha256, protected, family), lock_hash,
    base_hash, cand_hash, evaluator_hash, budget_hash. Mọi vi phạm sau, và mọi
    dòng làm TraceRow.from_dict ném lỗi, đều gây EvidenceError:

    1. Mỗi nhánh có đúng tập task_id của lock, không thiếu, trùng hoặc thừa.
    2. split là "val", version là "v0" ở base và "v1" ở cand.
    3. config_hash bằng base_hash hoặc cand_hash theo nhánh; task_hash, family,
       protected khớp mục tác vụ; evaluator_hash, budget_hash, lock_hash khớp.
    4. usage.call_ids là list gồm 1 đến 3 phần tử khác nhau.
    5. Cả hai nhánh cùng một bộ (mode, model, seed, run_id).
    6. pair_order: sắp task_id, cặp thứ i (từ 0) dùng hai số 2i và 2i+1. i chẵn
       thì v0 nhận 2i, i lẻ thì v1 nhận 2i. Ví dụ task a: v0=0, v1=1; task b:
       v1=2, v0=3.

    Ví dụ 39 trong 40 task_id là lỗi, CLI ghi ERROR và thoát 2.

    Xem docs/GUIDE.md § CP4, docs/CONTRACTS.md § Bằng chứng gate.
    """
    if not isinstance(base, list) or not isinstance(cand, list) or not isinstance(lock, dict):
        raise EvidenceError("Đầu vào kiểm tra toàn vẹn không hợp lệ")

    tasks = lock.get("tasks")
    if not isinstance(tasks, dict) or not tasks:
        raise EvidenceError("Tệp khóa thiếu danh sách tác vụ")

    for hash_key in ("lock_hash", "base_hash", "cand_hash", "evaluator_hash", "budget_hash"):
        if not is_hash(lock.get(hash_key)):
            raise EvidenceError(f"Tệp khóa thiếu hoặc sai {hash_key}")

    base_map, base_sig, total0 = _validate_branch(base, "v0", lock["base_hash"], tasks, lock)
    cand_map, cand_sig, total1 = _validate_branch(cand, "v1", lock["cand_hash"], tasks, lock)

    if base_sig != cand_sig:
        raise EvidenceError("Hai nhánh v0 và v1 khác mode, model, seed hoặc run_id")

    if total0 == 0 and total1 != 0:
        raise EvidenceError("Mẫu số token của nhánh v0 bằng 0 trong khi v1 khác 0")

    for index, task_id in enumerate(sorted(tasks)):
        expected_base = 2 * index if index % 2 == 0 else 2 * index + 1
        expected_cand = 2 * index + 1 if index % 2 == 0 else 2 * index
        if base_map[task_id].pair_order != expected_base or cand_map[task_id].pair_order != expected_cand:
            raise EvidenceError(f"Sai thứ tự xen kẽ pair_order tại {task_id}")


def paired_table(base, cand, protected: set[str]) -> dict:
    """Nhận hai trace đã kiểm và tập ID protected, trả bảng kết quả ghép cặp.

    Khóa kết quả gồm n11, b, c, n00, c_protected và flips. Ghép theo task_id
    dù thứ tự list khác nhau. Không có cặp đổi kết quả thì flips rỗng.
    Ví dụ 2 cặp từ trượt thành đạt và 1 cặp protected từ đạt thành trượt
    cho b=2, c=1, c_protected=1. Bằng chứng lỗi thuộc check_integrity.

    Xem docs/STATS.md § Bảng ghép cặp.
    """
    base_by_id = {row["task_id"]: row for row in base}
    cand_by_id = {row["task_id"]: row for row in cand}
    if set(base_by_id) != set(cand_by_id) or len(base_by_id) != len(base) or len(cand_by_id) != len(cand):
        raise EvidenceError("Hai nhánh không khớp tập task_id khi lập bảng ghép cặp")

    n11 = 0
    b = 0
    c = 0
    n00 = 0
    c_protected = 0
    flips: list[dict] = []

    for task_id in sorted(base_by_id):
        row0 = base_by_id[task_id]
        row1 = cand_by_id[task_id]
        p0 = bool(row0["passed"])
        p1 = bool(row1["passed"])
        is_protected = task_id in protected
        if p0 and p1:
            n11 += 1
        elif (not p0) and p1:
            b += 1
            flips.append({
                "task_id": task_id,
                "family": row0["family"],
                "direction": "b",
                "protected": is_protected,
            })
        elif p0 and (not p1):
            c += 1
            if is_protected:
                c_protected += 1
            flips.append({
                "task_id": task_id,
                "family": row0["family"],
                "direction": "c",
                "protected": is_protected,
            })
        else:
            n00 += 1

    return {
        "n11": n11,
        "b": b,
        "c": c,
        "n00": n00,
        "c_protected": c_protected,
        "flips": flips,
    }


def mcnemar_exact(b: int, c: int) -> float:
    """Nhận số nguyên không âm b, c và trả xác suất McNemar exact hai phía.

    Giá trị nằm trong [0, 1]. Không có cặp bất đồng thì p=1. Đầu vào ngoài
    miền gây ValueError. Ví dụ b=10, c=4 cho p xấp xỉ 0,1796.

    Xem docs/STATS.md § McNemar exact.
    """
    if type(b) is not int or type(c) is not int or b < 0 or c < 0:
        raise ValueError("b và c phải là số nguyên không âm")
    m = b + c
    if m == 0:
        return 1.0
    tail = min(b, c)
    numerator = 2 * sum(math.comb(m, i) for i in range(tail + 1))
    denominator = 1 << m
    if numerator >= denominator:
        return 1.0
    return float(Fraction(numerator, denominator))


def decide(stats: dict, prereg: dict) -> tuple[str, list[str]]:
    """Nhận thống kê val hợp lệ và ngưỡng khóa, trả quyết định cùng lý do.

    ACCEPT khi thỏa mọi ngưỡng gate, danh sách lý do khi đó rỗng hoặc chứa
    ghi chú. REJECT trả đúng một chuỗi tiếng Việt cho mỗi ngưỡng bị vi phạm,
    chỉ áp alpha nếu require_significance bật. Giá trị bằng
    ngưỡng được chấp nhận. Ví dụ gain=3 với min_net_gain=4 cho REJECT,
    CLI thoát 1. EvidenceError và ERROR thuộc bước kiểm bằng chứng.

    Xem docs/BENCHMARK.md § Ngưỡng, docs/CONTRACTS.md § Bằng chứng gate.
    """
    b = stats["b"]
    c = stats["c"]
    c_protected = stats["c_protected"]
    critical = stats["critical"]
    token_inc = stats["token_increase_pct"]
    p_value = stats["p_value"]

    if any(type(v) is not int for v in (b, c, c_protected, critical)):
        raise ValueError("Chỉ số đếm thống kê phải là số nguyên")
    if not finite_number(token_inc) or not finite_number(p_value):
        raise ValueError("Chỉ số phần trăm token và p_value phải là số hữu hạn")
    if type(prereg["require_significance"]) is not bool:
        raise ValueError("require_significance phải là boolean")

    reasons: list[str] = []
    net_gain = b - c
    if net_gain < prereg["min_net_gain"]:
        reasons.append(f"Tăng ròng b - c = {net_gain} thấp hơn ngưỡng min_net_gain ({prereg['min_net_gain']})")
    if c > prereg["max_broken"]:
        reasons.append(f"Số bài bị làm hỏng c = {c} vượt ngưỡng max_broken ({prereg['max_broken']})")
    if c_protected > prereg["max_protected_broken"]:
        reasons.append(
            f"Số bài protected bị làm hỏng c_protected = {c_protected} "
            f"vượt ngưỡng max_protected_broken ({prereg['max_protected_broken']})"
        )
    if critical > prereg["max_critical"]:
        reasons.append(f"Số lỗi nghiêm trọng critical = {critical} vượt ngưỡng max_critical ({prereg['max_critical']})")
    if token_inc > prereg["max_token_increase_pct"]:
        reasons.append(
            f"Tăng token {token_inc:.2f} % vượt ngưỡng max_token_increase_pct ({prereg['max_token_increase_pct']} %)"
        )
    if prereg["require_significance"] and p_value > prereg["alpha"]:
        reasons.append(f"Giá trị p = {p_value:.4f} vượt ngưỡng alpha ({prereg['alpha']})")

    if reasons:
        return "REJECT", reasons
    return "ACCEPT", []
