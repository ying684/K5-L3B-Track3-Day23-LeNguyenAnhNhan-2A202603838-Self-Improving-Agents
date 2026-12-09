import os
import shutil
import tempfile
from pathlib import Path

from harness.contracts import atomic_text, file_hash, read_json, tree_hash, write_json
# Giữ nguyên tên smoke ở mức module: test thay hàm này bằng bản giả.
# Cho sẵn thêm: harness.registry_ops.snapshot(registry_dir, version) kiểm schema
# state, checksum memory và manifest <version>.sha256.json; harness.contracts có
# file_hash, tree_hash, write_json, atomic_text; tools.lock có verify.
from harness.registry_ops import ReleaseBlocked, smoke, smoke_label, snapshot
from tools import lock as lock_tools


def _require_smoke_pass(result: object) -> str:
    if (
        not isinstance(result, dict)
        or type(result.get("passed")) is not int
        or type(result.get("total")) is not int
        or result["passed"] != 3
        or result["total"] != 3
    ):
        display = smoke_label(result) if isinstance(result, dict) and {"passed", "total"} <= result.keys() else repr(result)
        raise ReleaseBlocked(f"Smoke không đạt: {display}")
    return smoke_label(result)


def release(version: str, gate_report: Path, lock: Path, approve: bool) -> dict:
    """Nhận phiên bản v1, đường dẫn biên bản gate, lock và phê duyệt tường minh.

    lock là <workspace>/results/lock.json, vì vậy workspace = lock.parent.parent
    và registry = workspace/"versions". Trình tự:

    1. Chặn khi approve khác True hoặc version khác "v1".
    2. tools.lock.verify(workspace, lock) xác minh ứng viên và PREREG còn khớp.
    3. Biên bản gate phải ACCEPT, exit_code 0, lock_hash bằng file_hash(lock),
       cand_hash và prereg_hash khớp lock.
    4. Chép candidates/<tên trong lock> sang thư mục tạm, ghi lại
       state.json.memory_sha256 = file_hash(memory.jsonl).
    5. smoke(thư mục tạm, workspace) trả {"passed": 3, "total": 3} mới đi tiếp.
    6. Tạo versions/v1 (đã có mà tree_hash khác thì chặn), ghi
       versions/v1.sha256.json = {"snapshot_hash": ...}, rồi atomic_text ACTIVE.

    Trả {"active": "v1", "smoke": "3/3", "snapshot_hash": ...}; smoke là chuỗi
    do smoke_label tạo. Mọi điều kiện không đạt ném ReleaseBlocked và giữ
    ACTIVE. Ví dụ smoke 2/3 chặn phát hành v1.

    Xem docs/GUIDE.md § CP5, docs/CONTRACTS.md § Registry.
    """
    if approve is not True:
        raise ReleaseBlocked("Cần phê duyệt tường minh trước khi release")
    if version != "v1":
        raise ReleaseBlocked(f"Chỉ hỗ trợ phát hành phiên bản v1, nhận được: {version!r}")

    gate_report = Path(gate_report)
    lock = Path(lock)
    workspace = lock.parent.parent
    registry = workspace / "versions"

    try:
        locked = lock_tools.verify(workspace, lock)
        lock_digest = file_hash(lock)
        report = read_json(gate_report)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise ReleaseBlocked(f"Không xác minh được lock hoặc biên bản gate: {exc}") from exc

    if (
        not isinstance(report, dict)
        or report.get("decision") != "ACCEPT"
        or type(report.get("exit_code")) is not int
        or report.get("exit_code") != 0
        or report.get("lock_hash") != lock_digest
        or report.get("cand_hash") != locked.get("cand_hash")
        or report.get("prereg_hash") != locked.get("prereg_hash")
        or ("base_hash" in report and report.get("base_hash") != locked.get("base_hash"))
    ):
        raise ReleaseBlocked("Biên bản gate không đạt ACCEPT hoặc không khớp khóa")

    try:
        cand_dir = lock_tools.candidate_path(workspace, locked["candidate"])
    except (KeyError, ValueError) as exc:
        raise ReleaseBlocked(f"Đường dẫn ứng viên không hợp lệ: {exc}") from exc

    registry.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".release-", dir=registry))
    staged_v1 = staging / "v1"
    try:
        try:
            shutil.copytree(cand_dir, staged_v1, symlinks=False)
            state_path = staged_v1 / "state.json"
            mem_path = staged_v1 / "memory.jsonl"
            state = read_json(state_path)
            if not isinstance(state, dict) or state.get("state_schema") != 1 or state.get("trace_schema") != 1:
                raise ReleaseBlocked("Schema state của ứng viên không tương thích")
            state["memory_sha256"] = file_hash(mem_path)
            write_json(state_path, state)
            snap_hash = tree_hash(staged_v1)
        except (OSError, KeyError, TypeError, ValueError) as exc:
            if isinstance(exc, ReleaseBlocked):
                raise
            raise ReleaseBlocked(f"Không chuẩn bị được snapshot v1: {exc}") from exc

        label = _require_smoke_pass(smoke(staged_v1, workspace))

        dest = registry / "v1"
        if os.path.islink(dest):
            raise ReleaseBlocked("versions/v1 là symlink không hợp lệ")
        if dest.exists():
            try:
                existing_hash = tree_hash(dest)
            except (OSError, ValueError) as exc:
                raise ReleaseBlocked(f"versions/v1 hiện có không hợp lệ: {exc}") from exc
            if existing_hash != snap_hash:
                raise ReleaseBlocked("versions/v1 đã tồn tại với snapshot_hash khác")
        else:
            os.replace(staged_v1, dest)

        write_json(registry / "v1.sha256.json", {"snapshot_hash": snap_hash})
        snapshot(registry, "v1")
        active_path = registry / "ACTIVE"
        if os.path.islink(active_path):
            raise ReleaseBlocked("versions/ACTIVE là symlink không hợp lệ")
        atomic_text(active_path, "v1\n")
        return {"active": "v1", "smoke": label, "snapshot_hash": snap_hash}
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def rollback(to: str, registry_dir: Path) -> dict:
    """Nhận phiên bản đích và thư mục registry, trả biên bản khôi phục.

    snapshot(registry_dir, to) kiểm snapshot và state trước, sau đó
    smoke(đường dẫn snapshot) phải đạt, cuối cùng mới đổi ACTIVE nguyên tử bằng
    atomic_text. registry_dir có thể là bản nháp ngoài versions/, smoke mặc
    định lấy tác vụ từ workspace của lab. Trả active, smoke (chuỗi "3/3"),
    state_restored, state_sha256 (file_hash của state.json), memory_sha256
    (giá trị trong state). Nếu ACTIVE đã đúng đích, không ghi lại con trỏ và
    trả cùng biên bản. Snapshot thiếu, lỗi schema hoặc smoke trượt gây
    ReleaseBlocked. Ví dụ v1 về v0 cho active="v0", state_restored=True.

    Xem docs/GUIDE.md § CP5, docs/CONTRACTS.md § Registry.
    """
    registry_dir = Path(registry_dir)
    snap_path, state = snapshot(registry_dir, to)
    label = _require_smoke_pass(smoke(snap_path))
    active_path = registry_dir / "ACTIVE"
    if os.path.islink(active_path):
        raise ReleaseBlocked("ACTIVE là symlink không hợp lệ")
    current_active: str | None = None
    if active_path.is_file():
        try:
            current_active = active_path.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise ReleaseBlocked(f"Không đọc được ACTIVE: {exc}") from exc
    if current_active != to:
        atomic_text(active_path, f"{to}\n")
    return {
        "active": to,
        "smoke": label,
        "state_restored": True,
        "state_sha256": file_hash(snap_path / "state.json"),
        "memory_sha256": state["memory_sha256"],
    }
