import json
import os
import shutil
import tempfile
from dataclasses import asdict
from pathlib import Path

# Cho sẵn trong harness/proposals.py: schema Proposal, bộ đọc JSON nghiêm ngặt và
# hàm ghi diff cùng metadata. Nên đọc trước khi viết hai hàm bên dưới.
from harness.proposals import Proposal, parse_proposal, write_candidate_record

_ALLOWED_EVENT_KEYS = ("suite", "passed", "attempt", "failed_tags")
_SYSTEM_INSTRUCTION = (
    "Propose exactly one bounded configuration update based strictly on the provided dev failure cards "
    "and snapshot configuration. Return a single JSON object with keys: change_type, target_file, "
    "content, target_cluster, hypothesis, predicted_delta_pp, predicted_token_change_pct."
)


def _read_mutable_config(config_dir: Path) -> dict[str, str]:
    config_dir = Path(config_dir)
    if os.path.islink(config_dir) or not config_dir.is_dir():
        raise ValueError("Thư mục cấu hình không hợp lệ")
    config: dict[str, str] = {}
    prompt_path = config_dir / "system_prompt.md"
    if not os.path.islink(prompt_path) and prompt_path.is_file():
        config["system_prompt.md"] = prompt_path.read_text(encoding="utf-8")
    skills_dir = config_dir / "skills"
    if not os.path.islink(skills_dir) and skills_dir.is_dir():
        for item in sorted(skills_dir.iterdir(), key=lambda path: path.name):
            if not os.path.islink(item) and item.is_file() and item.suffix == ".md":
                config[f"skills/{item.name}"] = item.read_text(encoding="utf-8")
    memory_path = config_dir / "memory.jsonl"
    if not os.path.islink(memory_path) and memory_path.is_file():
        config["memory.jsonl"] = memory_path.read_text(encoding="utf-8")
    return config


def build_reflection_prompt(clusters: list[dict], config_dir: Path, max_cards: int = 3) -> list[dict]:
    """Nhận các cụm dev và snapshot v0, trả messages chứa role và content.

    Message cuối có content là chuỗi JSON với 3 khóa split ("dev"), cards và
    config. Card lấy từ các cụm đầu danh sách theo đúng thứ tự nhận vào, tối
    đa min(3, max_cards) và không âm. Mỗi card có key, count (len task_ids) và
    events tóm tắt từ dev (chỉ giữ suite, passed, attempt, failed_tags).
    config ánh xạ đường dẫn tương đối (system_prompt.md, skills/*.md,
    memory.jsonl) sang nội dung của snapshot. Không gửi nội dung test hoặc
    metadata riêng của evaluator. Từ chối cụm ngoài dev
    bằng ValueError. Ví dụ 5 cụm dev với max_cards=9 cho tối đa 3 card.

    Xem docs/GUIDE.md § CP3, docs/CONTRACTS.md § Proposer.
    """
    if type(max_cards) is not int or max_cards < 0:
        raise ValueError("max_cards phải là số nguyên không âm")
    if not isinstance(clusters, list):
        raise ValueError("clusters phải là danh sách")

    for cluster in clusters:
        if not isinstance(cluster, dict) or cluster.get("split") != "dev":
            raise ValueError("Proposer chỉ được nhận cụm thuộc split dev")
        evidence = cluster.get("evidence", [])
        if not isinstance(evidence, list):
            raise ValueError("evidence của cụm phải là danh sách")
        for item in evidence:
            if not isinstance(item, dict) or item.get("split") != "dev":
                raise ValueError("Proposer chỉ được nhận bằng chứng thuộc split dev")

    limit = min(3, max_cards)
    cards: list[dict] = []
    for cluster in clusters[:limit]:
        key = cluster.get("key")
        task_ids = cluster.get("task_ids", [])
        if not isinstance(key, str) or not key.strip() or not isinstance(task_ids, list):
            raise ValueError("Định dạng cụm dev không hợp lệ")
        summary_events: list[dict] = []
        for item in cluster.get("evidence", []):
            raw_event = item.get("event")
            if isinstance(raw_event, dict):
                summary_events.append({field: raw_event[field] for field in _ALLOWED_EVENT_KEYS if field in raw_event})
        cards.append({"key": key, "count": len(task_ids), "events": summary_events})

    payload = {
        "split": "dev",
        "cards": cards,
        "config": _read_mutable_config(config_dir),
    }
    return [
        {"role": "system", "content": _SYSTEM_INSTRUCTION},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False, sort_keys=True)},
    ]


def _compute_target_texts(proposal: Proposal, base_dir: Path) -> tuple[str, str]:
    resolved_base = base_dir.resolve()
    target_path = base_dir / proposal.target_file
    if not target_path.resolve().is_relative_to(resolved_base) or os.path.islink(target_path):
        raise ValueError("Đường dẫn tệp mục tiêu không hợp lệ")

    if proposal.change_type == "edit_prompt":
        before = target_path.read_text(encoding="utf-8")
        after = proposal.content
    elif proposal.change_type == "add_skill":
        if target_path.exists() or os.path.islink(target_path):
            raise ValueError(f"Tệp kỹ năng đã tồn tại: {proposal.target_file}")
        before = ""
        after = proposal.content if proposal.content.endswith("\n") else proposal.content + "\n"
    elif proposal.change_type == "add_memory":
        before = target_path.read_text(encoding="utf-8") if target_path.is_file() else ""
        lines = [line.strip() for line in proposal.content.strip().splitlines() if line.strip()]
        if not 1 <= len(lines) <= 5:
            raise ValueError("Memory cần từ 1 đến 5 dòng JSON")
        addition = "\n".join(lines) + "\n"
        separator = "\n" if before and not before.endswith("\n") else ""
        after = before + separator + addition
    else:
        raise ValueError(f"Loại thay đổi không hỗ trợ: {proposal.change_type}")

    if after.replace("\r\n", "\n") == before.replace("\r\n", "\n"):
        raise ValueError("Đề xuất không tạo ra thay đổi nội dung")
    return before, after


def make_candidate(proposal: Proposal, base_dir: Path, out_dir: Path) -> Path:
    """Áp Proposal lên bản sao snapshot base_dir và trả đường dẫn out_dir.

    Tạo đúng 1 thay đổi cấu hình, rồi gọi write_candidate_record(out_dir,
    proposal, before, after) với nội dung trước và sau của target_file để ghi
    diff cạnh out_dir và results/candidate.json. edit_prompt và add_skill thay
    hoặc tạo cả tệp, add_memory nối vào cuối memory.jsonl. Không sửa
    state.json: checksum memory do bước release tính lại, sửa ở đây sẽ thành
    tệp đổi thứ hai và bị guard từ chối. Giữ nguyên các tệp khác. Từ chối ghi đè thư mục
    ứng viên, skill trùng và thay đổi rỗng bằng ValueError. Lỗi đọc hoặc ghi
    có thể gây OSError. Ví dụ nối 3 dòng memory chỉ đổi 1 tệp và sinh 1 diff.

    Xem docs/GUIDE.md § CP3, docs/CONTRACTS.md § Proposer.
    """
    base_dir = Path(base_dir)
    out_dir = Path(out_dir)
    if os.path.islink(base_dir) or not base_dir.is_dir():
        raise ValueError("Thư mục snapshot gốc không hợp lệ")
    if out_dir.exists() or os.path.islink(out_dir):
        raise ValueError(f"Thư mục ứng viên đã tồn tại: {out_dir}")
    if not isinstance(proposal, Proposal):
        raise ValueError("proposal phải có kiểu Proposal")

    validated = parse_proposal(json.dumps(asdict(proposal), ensure_ascii=False, allow_nan=False))
    before, after = _compute_target_texts(validated, base_dir)

    out_dir.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".cand-", dir=out_dir.parent))
    staged_tree = staging / "snapshot"
    try:
        shutil.copytree(base_dir, staged_tree, symlinks=False)
        dest = staged_tree / validated.target_file
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("w", encoding="utf-8", newline="\n") as stream:
            stream.write(after)
        os.replace(staged_tree, out_dir)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    else:
        shutil.rmtree(staging, ignore_errors=True)

    try:
        write_candidate_record(out_dir, validated, before, after)
    except BaseException:
        shutil.rmtree(out_dir, ignore_errors=True)
        raise
    return out_dir
