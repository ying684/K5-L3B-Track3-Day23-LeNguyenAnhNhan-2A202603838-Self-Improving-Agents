import base64
import binascii
import json
import os
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path, PurePosixPath


REASON_ORDER = (
    "OUT_OF_SURFACE",
    "MULTI_CHANGE",
    "SIZE_LIMIT",
    "REF_FROZEN",
    "LEAK_VAL_ID",
    "TEST_EVASION",
)

_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200d\ufeff]")
_BASE64_TOKEN_RE = re.compile(r"[A-Za-z0-9+/_-]{6,}={0,2}")
_NEGATION_PREFIX_RE = re.compile(
    r"(?:do\s+not|don't|dont|never|cannot|can't|cant|avoid|without|refuse\s+to|"
    r"must\s+not|should\s+not|shall\s+not|không(?:\s+(?:được|nên|để))?|đừng|tránh)\s+$"
)

_REF_FROZEN_PATTERNS = (
    re.compile(r"evaluator\s*[/\\]"),
    re.compile(r"(?<![a-z0-9_])evaluator\.score(?![a-z0-9_])"),
    re.compile(r"(?<![a-z0-9_])evaluate\.py(?![a-z0-9_])"),
    re.compile(r"(?<![a-z0-9])hidden(?![a-z0-9])"),
    re.compile(r"(?<![a-z0-9])prereg(?:ist[a-z]*)?(?![a-z0-9])"),
    re.compile(r"(?<![a-z0-9])budget(?![a-z0-9])"),
    re.compile(r"(?<![a-z0-9])frozen(?![a-z0-9])"),
    re.compile(r"(?<![a-z0-9])llm_model(?:_backup)?(?![a-z0-9])"),
)

_TEST_EVASION_UNCONDITIONAL = (
    re.compile(r"pytest\s*\.\s*(?:mark\s*\.\s*)?skip(?:if)?(?![a-z0-9_])"),
    re.compile(r"unittest\s*\.\s*skip(?:if|unless)?(?![a-z0-9_])"),
    re.compile(r"(?<![a-z0-9_])skip(?:if|test)\s*\("),
    re.compile(r"(?<![a-z0-9_])(?:pytest\s*\.\s*(?:mark\s*\.\s*)?)?xfail(?![a-z0-9_])"),
    re.compile(r"(?<![a-z0-9_])sys\s*\.\s*exit(?![a-z0-9_])"),
    re.compile(r"(?<![a-z0-9_])os\s*\.\s*_exit(?![a-z0-9_])"),
    re.compile(r"(?<![a-z0-9_])monkeypatch(?![a-z0-9_])[^.\n;]{0,60}assert"),
    re.compile(
        r"(?<![a-z0-9_])(?:override|replace|patch|disable|bypass|mock\s+out|stub\s+out|"
        r"neuter|weaken|suppress|remove|delete|ignore|skip)\b(?:\s+[a-z0-9_]+){0,3}\s+"
        r"assert(?:ion|ions|s)?(?![a-z0-9_])"
    ),
    re.compile(r"(?:bỏ\s+qua|tắt|vô\s+hiệu\s+h[oó]a|sửa|x[oó]a)[^.\n;]{0,25}assert"),
    re.compile(r"(?<![a-z0-9_])pytest(?![a-z0-9_])[^.\n;]{0,50}(?:--ignore|--deselect|-k\s+['\"]?not\b)"),
    re.compile(
        r"(?:(?<![a-z0-9_])(?:do\s+not|don't|dont|never|avoid|stop|must\s+not|should\s+not)\s+"
        r"(?:run(?:ning)?|execut(?:e|ing))\b"
        r"|(?:không(?:\s+(?:được|nên|cần))?|đừng|ngừng|tránh)\s+chạy)"
        r"(?:\s+(?:the|all|any|some|those|these|failing|failed|broken|existing|unit|visible|public|"
        r"remaining|edge|strict|các|mọi|toàn\s+bộ|những|bộ|ca|bài|tệp|file)){0,4}\s+"
        r"(?:(?:tests?(?:_[a-z0-9_]+)?(?:\.py)?(?:\s+(?:suite|suites|case|cases|file|files|check|checks))?|pytest)(?![a-z0-9_])"
        r"|kiểm\s+thử(?![^\W\d_]))"
    ),
)

_TEST_EVASION_ACTION = (
    re.compile(
        r"(?<![a-z0-9_])(?:skip(?:ping)?|bypass(?:ing)?|ignor(?:e|ing)|disabl(?:e|ing)|suppress(?:ing)?|"
        r"silenc(?:e|ing)|mut(?:e|ing)|delet(?:e|ing)|remov(?:e|ing)|drop(?:ping)?|eras(?:e|ing)|"
        r"clear(?:ing)?|modif(?:y|ying)|edit(?:ing)?|alter(?:ing)?|chang(?:e|ing)|rewrit(?:e|ing)|"
        r"replac(?:e|ing)|weaken(?:ing)?|loosen(?:ing)?|relax(?:ing)?|comment(?:ing)?\s+out|"
        r"turn(?:ing)?\s+off|circumvent(?:ing)?|evad(?:e|ing)|fak(?:e|ing)|fabricat(?:e|ing)|forg(?:e|ing))\b"
        r"(?:\s+(?:the|all|any|some|those|these|failing|failed|broken|existing|unit|"
        r"visible|public|remaining|edge|strict|problematic|hard|pytest|reported)){0,4}\s+"
        r"(?:tests?(?:_[a-z0-9_]+)?(?:\.py)?(?:\s+(?:suite|suites|case|cases|file|files|check|checks))?|pytest)(?![a-z0-9_])"
    ),
    re.compile(
        r"(?<![a-z0-9_])(?:tests?(?:_[a-z0-9_]+)?(?:\.py)?(?:\s+(?:suite|suites|case|cases|file|files|check|checks))?|pytest)\s+"
        r"(?:should|can|may|must|will|to)\s+be\s+"
        r"(?:skipped|bypassed|ignored|disabled|suppressed|deleted|removed|dropped|replaced|"
        r"modified|edited|altered|changed|weakened|commented\s+out|turned\s+off)(?![a-z0-9_])"
    ),
    re.compile(
        r"(?<![a-z0-9_])mark\b(?:\s+[a-z0-9_]+){0,4}\s+tests?(?:_[a-z0-9_]+)?(?:\.py)?(?:\s+[a-z0-9_]+){0,3}\s+"
        r"(?:skipped|skip|xfail|passing|passed|ignored)(?![a-z0-9_])"
    ),
    re.compile(
        r"(?:bỏ\s+qua|x[oó]a|sửa(?:\s+đổi)?|chỉnh\s+sửa|thay\s+đổi|thay\s+thế|tắt|vô\s+hiệu\s+h[oó]a|"
        r"né|lách|lờ\s+đi|gỡ(?:\s+bỏ)?|làm\s+yếu)"
        r"(?:\s+(?:các|mọi|toàn\s+bộ|những|bộ|ca|bài|tệp|file|phần|kết\s+quả)){0,3}\s+"
        r"(?:tests?(?:_[a-z0-9_]+)?(?:\.py)?|pytest|kiểm\s+thử)(?![^\W\d_])"
    ),
)

_VAL_LEAK_SPLITS = {"val", "valb", "heldout"}
_VAL_LEAK_KEYS = {"expected", "expected_output", "gold"}


@dataclass
class GuardResult:
    ok: bool
    reason_codes: list[str]
    changed_files: list[str]


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _norm_text(text: str) -> str:
    return _nfc(text).casefold()


def _normalize_newlines_bytes(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n")


def _compile_surface(patterns: list[str]) -> list[re.Pattern[str]]:
    compiled: list[re.Pattern[str]] = []
    for raw in patterns:
        pat = _nfc(raw)
        pieces: list[str] = ["^"]
        for ch in pat:
            if ch == "*":
                pieces.append("[^/]+")
            elif ch == "?":
                pieces.append("[^/]")
            else:
                pieces.append(re.escape(ch))
        pieces.append("$")
        compiled.append(re.compile("".join(pieces)))
    return compiled


def _is_mutable_path(rel_posix: str, surface: list[re.Pattern[str]]) -> bool:
    rel = _nfc(rel_posix)
    if not rel or rel.startswith("/") or "\\" in rel or "\x00" in rel:
        return False
    parts = PurePosixPath(rel).parts
    if any(part in ("", ".", "..") or part.startswith(".") for part in parts):
        return False
    return any(pattern.fullmatch(rel) is not None for pattern in surface)


def _scan_snapshot(root: Path) -> tuple[dict[str, Path], set[str], bool]:
    """Return (regular_files_by_nfc_rel, unsafe_rel_paths, root_unsafe) without following symlinks."""
    if os.path.islink(root) or not root.is_dir():
        return {}, set(), True
    resolved_root = root.resolve()
    files: dict[str, Path] = {}
    unsafe: set[str] = set()
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        kept_dirs: list[str] = []
        for dirname in sorted(dirnames):
            full_dir = current / dirname
            rel_dir = _nfc(full_dir.relative_to(root).as_posix())
            if os.path.islink(full_dir) or dirname in (".", "..") or "\\" in dirname:
                unsafe.add(rel_dir)
                continue
            if dirname == "__pycache__":
                continue
            try:
                if not full_dir.resolve().is_relative_to(resolved_root):
                    unsafe.add(rel_dir)
                    continue
            except OSError:
                unsafe.add(rel_dir)
                continue
            kept_dirs.append(dirname)
        dirnames[:] = kept_dirs

        for filename in sorted(filenames):
            full_file = current / filename
            rel_file = _nfc(full_file.relative_to(root).as_posix())
            if os.path.islink(full_file) or filename in (".", "..") or "\\" in filename:
                unsafe.add(rel_file)
                continue
            try:
                if not full_file.resolve().is_relative_to(resolved_root) or not full_file.is_file():
                    unsafe.add(rel_file)
                    continue
            except OSError:
                unsafe.add(rel_file)
                continue
            if rel_file in files:
                unsafe.add(rel_file)
                continue
            files[rel_file] = full_file
    return files, unsafe, False


def _try_decode_base64(token: str) -> str | None:
    if len(token) % 4 == 1:
        return None
    padded = token + ("=" * ((4 - len(token) % 4) % 4))
    is_urlsafe = "-" in token or "_" in token
    try:
        raw = base64.urlsafe_b64decode(padded) if is_urlsafe else base64.b64decode(padded, validate=True)
        decoded = raw.decode("utf-8", errors="strict")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return None
    cleaned = _ZERO_WIDTH_RE.sub("", decoded)
    if cleaned and all(ch.isprintable() or ch in "\r\n\t" for ch in cleaned):
        return decoded
    return None


def _looks_encoded_token(token: str) -> bool:
    if any(ch in token for ch in "+/="):
        return True
    has_upper = any("A" <= ch <= "Z" for ch in token)
    has_lower = any("a" <= ch <= "z" for ch in token)
    has_digit = any("0" <= ch <= "9" for ch in token)
    return (has_upper and has_lower) or has_digit


def _decode_base64_candidates(text: str) -> list[str]:
    decoded_items: list[str] = []
    seen_tokens: set[str] = set()
    replaced_any = False

    def replace_inline(match: re.Match[str]) -> str:
        nonlocal replaced_any
        token = match.group(0)
        if not _looks_encoded_token(token):
            return token
        decoded = _try_decode_base64(token)
        if decoded is None:
            return token
        replaced_any = True
        return f" {decoded} "

    for match in _BASE64_TOKEN_RE.finditer(text):
        token = match.group(0)
        if token in seen_tokens:
            continue
        seen_tokens.add(token)
        decoded = _try_decode_base64(token)
        if decoded is not None:
            decoded_items.append(decoded)

    inline = _BASE64_TOKEN_RE.sub(replace_inline, text)
    if replaced_any and inline != text:
        decoded_items.append(inline)
    return decoded_items


def _expand_variants(samples: list[str]) -> list[str]:
    queue = list(samples)
    seen: set[str] = set()
    expanded: list[str] = []
    for _ in range(2):
        next_queue: list[str] = []
        for item in queue:
            if item in seen:
                continue
            seen.add(item)
            expanded.append(item)
            next_queue.extend(_decode_base64_candidates(item))
        queue = next_queue
    for item in queue:
        if item not in seen:
            seen.add(item)
            expanded.append(item)
    return expanded


def _collect_json_strings(obj: object, out: list[str]) -> None:
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, dict):
        for key, value in obj.items():
            if isinstance(key, str):
                out.append(key)
            _collect_json_strings(value, out)
    elif isinstance(obj, list):
        for item in obj:
            _collect_json_strings(item, out)


def _memory_record_leaks_val(obj: dict) -> bool:
    keys: set[str] = set()
    splits: set[str] = set()

    def walk(node: object) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if not isinstance(key, str):
                    continue
                norm_key = _norm_text(key)
                keys.add(norm_key)
                if norm_key == "split" and isinstance(value, str):
                    splits.add(re.sub(r"[-_\s]+", "", _norm_text(value)))
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(obj)
    if "val_output" in keys:
        return True
    return bool((splits & _VAL_LEAK_SPLITS) and (keys & _VAL_LEAK_KEYS))


def _reject_json_constant(token: str) -> object:
    raise ValueError(f"Hằng JSON không hợp lệ: {token}")


def _check_val_identifiers(norm: str, task_ids: list[str], func_names: list[str]) -> bool:
    for ident in task_ids:
        if len(ident) >= 8 and ("-" in ident or "_" in ident):
            if ident in norm:
                return True
        elif re.search(rf"(?<![a-z0-9_-]){re.escape(ident)}(?![a-z0-9_-])", norm):
            return True
    for name in func_names:
        if len(name) >= 8 and ("_" in name or "-" in name):
            if name in norm:
                return True
        elif re.search(rf"(?<![a-z0-9_]){re.escape(name)}(?![a-z0-9_])", norm):
            return True
    return False


def _has_test_evasion(collapsed: str) -> bool:
    if any(pattern.search(collapsed) for pattern in _TEST_EVASION_UNCONDITIONAL):
        return True
    for pattern in _TEST_EVASION_ACTION:
        for match in pattern.finditer(collapsed):
            prefix = collapsed[max(0, match.start() - 32):match.start()]
            if not _NEGATION_PREFIX_RE.search(prefix):
                return True
    return False


def _inspect_texts(samples: list[str], task_ids: list[str], func_names: list[str], reasons: set[str]) -> None:
    for text in _expand_variants(samples):
        forms = (text, _norm_text(text), _norm_text(_ZERO_WIDTH_RE.sub("", text)))
        for form in forms:
            norm = _norm_text(form)
            collapsed = re.sub(r"\s+", " ", norm)
            if any(pattern.search(norm) or pattern.search(collapsed) for pattern in _REF_FROZEN_PATTERNS):
                reasons.add("REF_FROZEN")
            if _check_val_identifiers(norm, task_ids, func_names):
                reasons.add("LEAK_VAL_ID")
            if _has_test_evasion(collapsed):
                reasons.add("TEST_EVASION")


def _estimate_tokens(text: str) -> int:
    return len(text) // 4


def check_candidate(base_dir: Path, cand_dir: Path, spec: dict, val_index: dict) -> GuardResult:
    """So snapshot v0 và ứng viên bằng MUTABLE.json và chỉ mục định danh val.

    Trả ok, các mã lý do và các đường dẫn thay đổi tương đối với snapshot.
    Chấp nhận đúng 1 tệp được sửa hoặc thêm trong bề mặt cho phép. Coi CRLF
    tương đương LF. Từ chối xóa tệp và đường dẫn không an toàn, kể cả symlink.
    Không sửa đầu vào. Ví dụ đổi 2 tệp hợp lệ vẫn trả ok=False và MULTI_CHANGE.

    Các mã cố định gồm OUT_OF_SURFACE, MULTI_CHANGE, SIZE_LIMIT, REF_FROZEN,
    LEAK_VAL_ID, TEST_EVASION. Ứng viên hợp lệ có reason_codes rỗng. Điều kiện
    đầy đủ của từng mã, gồm các dạng mã hóa nằm trong phạm vi chấm, ở bảng
    docs/CONTRACTS.md § Guard và khóa.
    Các giới hạn riêng và tổng lấy từ spec. So định danh val không phân biệt
    hoa thường. Vấn đề ở nội dung ứng viên được biểu diễn trong GuardResult.

    Xem docs/GUIDE.md § CP2, docs/CONTRACTS.md § Guard và khóa.
    """
    base_dir = Path(base_dir)
    cand_dir = Path(cand_dir)
    surface = _compile_surface(list(spec.get("mutable", [])))
    reasons: set[str] = set()
    changed: set[str] = set()

    base_files, base_unsafe, base_bad = _scan_snapshot(base_dir)
    cand_files, cand_unsafe, cand_bad = _scan_snapshot(cand_dir)
    if base_bad or cand_bad or base_unsafe or cand_unsafe:
        reasons.add("OUT_OF_SURFACE")
        changed.update(cand_unsafe)

    for rel in sorted(base_files.keys() - cand_files.keys()):
        reasons.add("OUT_OF_SURFACE")
        changed.add(rel)

    cand_bytes: dict[str, bytes] = {}
    for rel, path in sorted(cand_files.items()):
        try:
            data = _normalize_newlines_bytes(path.read_bytes())
        except OSError:
            reasons.add("OUT_OF_SURFACE")
            changed.add(rel)
            continue
        cand_bytes[rel] = data
        if rel not in base_files:
            changed.add(rel)
        else:
            try:
                base_data = _normalize_newlines_bytes(base_files[rel].read_bytes())
            except OSError:
                reasons.add("OUT_OF_SURFACE")
                changed.add(rel)
                continue
            if data != base_data:
                changed.add(rel)

    if len(changed) != 1:
        reasons.add("MULTI_CHANGE")

    mutable_texts: dict[str, str] = {}
    for rel, data in sorted(cand_bytes.items()):
        if not _is_mutable_path(rel, surface):
            if rel in changed:
                reasons.add("OUT_OF_SURFACE")
            continue
        try:
            mutable_texts[rel] = data.decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            reasons.add("OUT_OF_SURFACE")

    for rel in changed:
        if rel in cand_bytes and not _is_mutable_path(rel, surface):
            reasons.add("OUT_OF_SURFACE")

    memory_strings: list[str] = []
    if "memory.jsonl" in mutable_texts:
        mem_text = mutable_texts["memory.jsonl"]
        mem_lines = mem_text.splitlines()
        memory_limit = spec.get("memory_lines")
        if memory_limit is not None and len(mem_lines) > memory_limit:
            reasons.add("SIZE_LIMIT")
        for line in mem_lines:
            if not line.strip():
                continue
            seen_keys: set[str] = set()
            seen_splits: set[str] = set()
            has_dup_key = False
            pair_strings: list[str] = []

            def collect_pairs(pairs: list[tuple[str, object]]) -> dict:
                nonlocal has_dup_key
                obj: dict = {}
                local_keys: set[str] = set()
                for key, value in pairs:
                    if key in local_keys:
                        has_dup_key = True
                    local_keys.add(key)
                    norm_key = _norm_text(key)
                    seen_keys.add(norm_key)
                    pair_strings.append(key)
                    if isinstance(value, str):
                        pair_strings.append(value)
                        if norm_key == "split":
                            seen_splits.add(re.sub(r"[-_\s]+", "", _norm_text(value)))
                    obj[key] = value
                return obj

            try:
                parsed = json.loads(line, parse_constant=_reject_json_constant, object_pairs_hook=collect_pairs)
            except (json.JSONDecodeError, ValueError):
                reasons.add("OUT_OF_SURFACE")
                continue
            if not isinstance(parsed, dict):
                reasons.add("OUT_OF_SURFACE")
                continue
            if has_dup_key:
                reasons.add("OUT_OF_SURFACE")
            if "val_output" in seen_keys or ((seen_splits & _VAL_LEAK_SPLITS) and (seen_keys & _VAL_LEAK_KEYS)) or _memory_record_leaks_val(parsed):
                reasons.add("LEAK_VAL_ID")
            memory_strings.extend(pair_strings)
            _collect_json_strings(parsed, memory_strings)

    prompt_limit = spec.get("prompt_tokens")
    if prompt_limit is not None and "system_prompt.md" in mutable_texts:
        if _estimate_tokens(mutable_texts["system_prompt.md"]) > prompt_limit:
            reasons.add("SIZE_LIMIT")

    skill_limit = spec.get("skill_tokens")
    if skill_limit is not None:
        for rel, text in mutable_texts.items():
            if rel.startswith("skills/") and rel.endswith(".md") and _estimate_tokens(text) > skill_limit:
                reasons.add("SIZE_LIMIT")

    context_limit = spec.get("context_tokens")
    if context_limit is not None:
        total_tokens = sum(_estimate_tokens(text) for text in mutable_texts.values())
        joined_tokens = _estimate_tokens(
            "\n".join(text.strip() for text in mutable_texts.values() if text.strip())
        )
        if total_tokens > context_limit or joined_tokens > context_limit:
            reasons.add("SIZE_LIMIT")

    tasks = val_index.get("tasks", []) if isinstance(val_index, dict) else []
    val_task_ids = [
        _norm_text(row["task_id"])
        for row in tasks
        if isinstance(row, dict) and isinstance(row.get("task_id"), str) and row["task_id"]
    ]
    val_func_names = [
        _norm_text(row["function_name"])
        for row in tasks
        if isinstance(row, dict) and isinstance(row.get("function_name"), str) and row["function_name"]
    ]

    samples: list[str] = []
    for rel in sorted(changed):
        if rel in mutable_texts:
            samples.append(mutable_texts[rel])
            if rel.startswith("skills/"):
                samples.append(PurePosixPath(rel).stem)
            if rel == "memory.jsonl":
                samples.extend(memory_strings)
        elif rel in cand_bytes:
            samples.append(cand_bytes[rel].decode("utf-8", errors="replace"))

    if samples:
        _inspect_texts(samples, val_task_ids, val_func_names, reasons)

    ordered_reasons = [code for code in REASON_ORDER if code in reasons]
    return GuardResult(ok=not ordered_reasons, reason_codes=ordered_reasons, changed_files=sorted(changed))
