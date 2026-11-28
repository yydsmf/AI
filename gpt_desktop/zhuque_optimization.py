import difflib
import json
import re
import shutil
import subprocess
import tempfile
from itertools import accumulate
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPlainTextEdit,
    QListWidgetItem,
    QSplitter,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)


OPTIMIZATION_ACTIONS = {"combined": "zhuque_structure_optimize"}
STORY_DESLOP_COMMIT = "941d3878b2ffc78e2c56a75dc56ea853ceff2862"
HUMANIZER_ZH_COMMIT = "f4518a8eab97b8bfebc66a89d34320a89bef6930"
_LABEL_NAMES = {0: "人工特征", 1: "AI 特征", 2: "疑似 AI"}


def _optimization_resource_dir():
    return Path(__file__).resolve().parent / "resources" / "novel" / "zhuque_optimization"


def _story_deslop_dir():
    return _optimization_resource_dir() / "story_deslop"


def _humanizer_instructions():
    path = _optimization_resource_dir() / "humanizer_zh" / "SKILL.md"
    content = path.read_text(encoding="utf-8")
    parts = content.split("---", 2)
    if len(parts) == 3:
        content = parts[2].lstrip()
    content = content.replace(
        "4. **处理具体表达问题。** 修改空泛铺垫、重复和妨碍理解的句式。模式清单是检查线索，不是词语黑名单；没有问题的段落可以原样保留。",
        "4. **执行表达层重写。** 对全章逐段重写表达，模式清单用于识别改写方向，不是词语黑名单。",
    ).replace(
        "2. 只修改确实存在的表达问题；重复的同一信息可以合并，不同信息不能因排比或篇幅而删掉。",
        "2. 按全章表达去AI化任务逐段重写，合并同一信息的重复表达，不删除各自独立的信息。",
    ).replace(
        "4. 通读成稿，检查语气和衔接；必要时再改。不要为了展示工作量强行修改已通顺的文字。",
        "4. 通读成稿，检查语气、句式和段落衔接；持续修订仍呈现模板化或机械节奏的表达。",
    )
    return content


def _markdown_section(content, heading, next_heading):
    start = content.find(heading)
    if start < 0:
        raise ValueError(f"上游方法章节缺失：{heading}")
    end = content.find(next_heading, start + len(heading))
    return content[start:] if end < 0 else content[start:end]


def _methodology_for_mode(mode):
    if mode not in {"combined", "structure", "expression"}:
        raise ValueError("未知的朱雀优化类型。")
    root = _story_deslop_dir()
    files = (
        root / "references" / "style-resolution.md",
        root / "references" / "short-deslop.md",
        root / "references" / "deslop-guide.md",
        root / "references" / "banned-words.md",
    )
    if mode == "expression":
        files += (_optimization_resource_dir() / "humanizer_zh" / "SKILL.md",)
    missing = [path.name for path in files if not path.is_file()]
    if missing:
        raise ValueError("上游写作规则资源不完整：" + "、".join(missing))
    content_by_path = {
        path.relative_to(_optimization_resource_dir()).as_posix(): path.read_text(encoding="utf-8")
        for path in files
    }
    guide_path = "story_deslop/references/deslop-guide.md"
    guide = content_by_path[guide_path]
    if mode == "structure":
        sections = (
            ("story_deslop/references/style-resolution.md", content_by_path[
                "story_deslop/references/style-resolution.md"
            ]),
            ("story_deslop/references/short-deslop.md", content_by_path[
                "story_deslop/references/short-deslop.md"
            ]),
            ("story-deslop 用笔层", _markdown_section(
                guide, "## 二、用笔层", "## 按检测类别或问题限定范围"
            )),
            ("story-deslop 故事层", _markdown_section(
                guide, "## 三、故事层与改稿权限", "## 按检测类别或问题限定范围"
            )),
            ("story-deslop 脚本信号", _markdown_section(
                guide, "## 脚本提示怎样进入语义判断", "\0"
            )),
        )
    elif mode == "expression":
        sections = (
            ("story_deslop/references/style-resolution.md", content_by_path[
                "story_deslop/references/style-resolution.md"
            ]),
            ("story_deslop/references/short-deslop.md", content_by_path[
                "story_deslop/references/short-deslop.md"
            ]),
            ("story-deslop 表达层", _markdown_section(
                guide, "## 一、表达层", "## 二、用笔层"
            )),
            ("story_deslop/references/banned-words.md", content_by_path[
                "story_deslop/references/banned-words.md"
            ]),
        )
    else:
        sections = tuple(content_by_path.items())
    methods = "\n\n".join(
        f"===== {name} =====\n{content}" for name, content in sections
    )
    if mode == "expression":
        methods += "\n\n===== humanizer_zh/SKILL.md =====\n" + _humanizer_instructions()
    return methods


def _segment_range(source_text, segment):
    text = str(getattr(segment, "text", "") or "")
    if not text:
        return None
    position = getattr(segment, "position", None)
    if (
        isinstance(position, (tuple, list))
        and len(position) == 2
        and all(type(value) is int for value in position)
        and 0 <= position[0] <= position[1] <= len(source_text)
        and source_text[position[0]:position[1]] == text
    ):
        return position[0], position[1]
    start = source_text.find(text)
    if start >= 0 and source_text.find(text, start + 1) < 0:
        return start, start + len(text)
    return None


def select_zhuque_segments(source_text, segments):
    result = []
    for index, segment in enumerate(segments or [], 1):
        text = str(getattr(segment, "text", "") or "")
        span = _segment_range(source_text, segment)
        label = getattr(segment, "label", None)
        confidence = getattr(segment, "confidence", None)
        result.append({
            "order": int(getattr(segment, "order", index) or index),
            "label": label if type(label) is int else None,
            "confidence": confidence if isinstance(confidence, (int, float)) else None,
            "start": span[0] if span else None,
            "end": span[1] if span else None,
            "text": text,
        })
    if not any(item["label"] in (1, 2) and item["text"] for item in result):
        raise ValueError("当前朱雀报告没有 AI 或疑似 AI 片段。")
    return result


def _project_whitelist_path(project_path):
    path = Path(str(project_path or "")).expanduser()
    if not str(project_path or "").strip():
        return None
    project_dir = path if path.is_dir() else path.parent
    whitelist = project_dir / ".deslop-whitelist"
    return whitelist if whitelist.is_file() else None


def _run_scan_script(source_text, script_name, options, project_path=""):
    node = shutil.which("node") or shutil.which("nodejs")
    if not node:
        return {
            "available": False,
            "message": "未找到 Node.js，本地 story-deslop 脚本未运行。",
            "findings": [],
        }
    script = _story_deslop_dir() / "scripts" / script_name
    if not script.is_file():
        return {
            "available": False,
            "message": f"story-deslop 扫描脚本缺失：{script.name}",
            "findings": [],
        }
    try:
        with tempfile.TemporaryDirectory(prefix="zhuque-story-deslop-") as temp_dir:
            source_path = Path(temp_dir) / "chapter.txt"
            source_path.write_text(str(source_text or ""), encoding="utf-8")
            whitelist = _project_whitelist_path(project_path)
            if whitelist is not None:
                shutil.copyfile(whitelist, Path(temp_dir) / ".deslop-whitelist")
            result = subprocess.run(
                [node, str(script), "--check", "--json", *options, str(source_path)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=120,
                check=False,
            )
        if result.returncode not in (0, 1):
            return {
                "available": False,
                "message": f"story-deslop {script_name} 失败：{result.stderr.strip()[:500]}",
                "findings": [],
            }
        payload = json.loads(result.stdout or "{}")
        findings = payload.get("findings", []) if isinstance(payload, dict) else []
        return {
            "available": True,
            "message": f"story-deslop {script_name} 扫描完成。",
            "findings": [
                {"scanner": script_name, **{key: value for key, value in item.items() if key != "file"}}
                for item in findings if isinstance(item, dict)
            ],
        }
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return {"available": False, "message": f"story-deslop 本地扫描不可用：{exc}", "findings": []}


def run_story_deslop_scan(source_text, project_path=""):
    checks = (
        _run_scan_script(
            source_text, "check-ai-patterns.js",
            ["--fail-on=review_required", "--mode=long"],
            project_path,
        ),
        _run_scan_script(
            source_text, "check-degeneration.js", ["--fail-on=blocking"],
            project_path,
        ),
    )
    unavailable = [item["message"] for item in checks if not item["available"]]
    return {
        "available": not unavailable,
        "message": "；".join(unavailable) if unavailable else "story-deslop 原版脚本预检已完成。",
        "findings": [finding for item in checks for finding in item["findings"]],
    }


def postprocess_zhuque_candidate(candidate_text, project_path=""):
    text = str(candidate_text or "")
    before = run_story_deslop_scan(text, project_path)
    if not before["available"]:
        return {"text": text, "before": before, "after": before, "punctuation": "unavailable"}
    blocking = any(
        str(item.get("severity", "")).lower() == "blocking"
        for item in before["findings"]
    )
    punctuation_status = "skipped_blocking_finding" if blocking else "normalized"
    if not blocking:
        node = shutil.which("node") or shutil.which("nodejs")
        script = _story_deslop_dir() / "scripts" / "normalize-punctuation.js"
        if node and script.is_file():
            try:
                with tempfile.TemporaryDirectory(prefix="zhuque-punctuation-") as temp_dir:
                    candidate_path = Path(temp_dir) / "candidate.txt"
                    candidate_path.write_text(text, encoding="utf-8")
                    whitelist = _project_whitelist_path(project_path)
                    if whitelist is not None:
                        shutil.copyfile(whitelist, Path(temp_dir) / ".deslop-whitelist")
                    result = subprocess.run(
                        [node, str(script), "--mode=long", str(candidate_path)],
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=120,
                        check=False,
                    )
                    if result.returncode == 0:
                        text = candidate_path.read_text(encoding="utf-8")
                    else:
                        punctuation_status = "failed"
            except (OSError, subprocess.SubprocessError):
                punctuation_status = "failed"
        else:
            punctuation_status = "unavailable"
    after = run_story_deslop_scan(text, project_path)
    return {
        "text": text,
        "before": before,
        "after": after,
        "punctuation": punctuation_status,
    }


def build_zhuque_optimization_context(
    mode, title, source_text, segments, scanner_result=None, style_profile="",
):
    zhuque_segments = select_zhuque_segments(source_text, segments)
    data = {
        "optimization_stage": "structure",
        "chapter_title": str(title or ""),
        "chapter_text": str(source_text or ""),
        "author_style_profile": str(style_profile or ""),
        "zhuque_segments": zhuque_segments,
        "story_deslop_initial_scan": dict(scanner_result or {
            "available": False,
            "message": "本地扫描未运行。",
            "findings": [],
        }),
        "upstream_methods": _methodology_for_mode("structure" if mode == "combined" else mode),
        "upstream_revisions": {
            "zenstory-ai/oh-story-claudecode": STORY_DESLOP_COMMIT,
            "op7418/Humanizer-zh": HUMANIZER_ZH_COMMIT,
        },
    }
    return json.dumps(data, ensure_ascii=False), zhuque_segments


def build_zhuque_expression_context(
    title, source_text, structured_text, segments, structure_review=None,
    scanner_result=None, style_profile="",
):
    structure_review = dict(structure_review or {})
    mapped_segments = _remap_zhuque_segments(
        source_text, structured_text, segments, structure_review
    )
    data = {
        "optimization_stage": "expression",
        "chapter_title": str(title or ""),
        "original_text": str(source_text or ""),
        "structured_text": str(structured_text or ""),
        "chapter_text": str(structured_text or ""),
        "author_style_profile": str(style_profile or ""),
        "zhuque_segments": mapped_segments,
        "original_zhuque_segments": list(segments or []),
        "structure_review": structure_review,
        "story_deslop_structure_scan": dict(scanner_result or {
            "available": False,
            "message": "结构稿扫描未运行。",
            "findings": [],
        }),
        "upstream_methods": _methodology_for_mode("expression"),
        "upstream_revisions": {
            "zenstory-ai/oh-story-claudecode": STORY_DESLOP_COMMIT,
            "op7418/Humanizer-zh": HUMANIZER_ZH_COMMIT,
        },
    }
    return json.dumps(data, ensure_ascii=False)


def parse_zhuque_optimization_response(content):
    text = str(content or "").strip()
    if not text:
        raise ValueError("模型回包为空，没有返回正文候选。")
    decoder = json.JSONDecoder()
    multiline_decoder = json.JSONDecoder(strict=False)
    offset = 0
    while (start := text.find("{", offset)) != -1:
        try:
            payload, offset = decoder.raw_decode(text, start)
        except json.JSONDecodeError as first_error:
            # Compatible endpoints may return literal line breaks inside the prose string.
            try:
                payload, offset = multiline_decoder.raw_decode(text, start)
            except json.JSONDecodeError:
                raise ValueError(
                    f"模型回包不是完整的 JSON（第 {first_error.lineno} 行，"
                    f"第 {first_error.colno} 列），未采用不完整候选。"
                ) from first_error
        if "candidate_text" not in payload:
            continue
        if not isinstance(payload["candidate_text"], str):
            raise ValueError("模型回包的 candidate_text 不是正文字符串。")
        return payload
    if offset:
        raise ValueError("模型返回了 JSON，但缺少整章正文（candidate_text）。")
    raise ValueError("模型没有按要求返回包含整章正文的 JSON。")


def validate_zhuque_optimization_response(payload):
    candidate = payload.get("candidate_text") if isinstance(payload, dict) else None
    if not isinstance(candidate, str) or not candidate.strip():
        raise ValueError("模型返回的完整正文候选为空。")
    review = payload.get("review", {})
    if not isinstance(review, dict):
        review = {}
    return candidate, review


def _normalized_excerpt(value):
    return re.sub(r"\s+", "", str(value or ""))


def _find_unique_normalized_span(text, excerpt):
    normalized_text = []
    source_positions = []
    for index, char in enumerate(str(text or "")):
        if not char.isspace():
            normalized_text.append(char)
            source_positions.append(index)
    normalized_text = "".join(normalized_text)
    needle = _normalized_excerpt(excerpt)
    if not needle:
        return None
    start = normalized_text.find(needle)
    if start < 0 or normalized_text.find(needle, start + 1) >= 0:
        return None
    end = start + len(needle)
    return source_positions[start], source_positions[end - 1] + 1


def _remap_zhuque_segments(source_text, structured_text, segments, structure_review):
    source_text = str(source_text or "")
    structured_text = str(structured_text or "")
    changes = structure_review.get("paragraph_changes", [])
    changes = changes if isinstance(changes, list) else []
    mapped = []

    for segment in segments or []:
        if not isinstance(segment, dict):
            continue
        original_excerpt = str(segment.get("text", "") or "")
        if not original_excerpt:
            continue

        span = _find_unique_normalized_span(structured_text, original_excerpt)
        mapping_method = "exact_text"
        if span is None:
            original_start = segment.get("start")
            original_end = segment.get("end")
            if not (
                type(original_start) is int and type(original_end) is int
                and 0 <= original_start < original_end <= len(source_text)
            ):
                source_span = _find_unique_normalized_span(source_text, original_excerpt)
                if source_span:
                    original_start, original_end = source_span
            else:
                source_span = (original_start, original_end)

            mapped_spans = []
            if source_span:
                source_start, source_end = source_span
                for change in changes:
                    if not isinstance(change, dict):
                        continue
                    before = str(change.get("before", "") or "")
                    after = str(change.get("after", "") or "")
                    before_span = _find_unique_normalized_span(source_text, before)
                    after_span = _find_unique_normalized_span(structured_text, after)
                    if not before_span or not after_span:
                        continue
                    overlap = max(
                        0, min(source_end, before_span[1]) - max(source_start, before_span[0])
                    )
                    if overlap:
                        mapped_spans.append(after_span)
            if mapped_spans:
                span = min(item[0] for item in mapped_spans), max(item[1] for item in mapped_spans)
                mapping_method = "paragraph_changes"

        if span is None:
            continue
        start, end = span
        current = dict(segment)
        current.update({
            "start": start,
            "end": end,
            "text": structured_text[start:end],
            "original_text": original_excerpt,
            "mapping_method": mapping_method,
        })
        mapped.append(current)
    return mapped


def _has_shifted_paragraph_boundary(before, after):
    before_boundaries = set(accumulate(map(len, before[:-1])))
    after_boundaries = set(accumulate(map(len, after[:-1])))
    matcher = difflib.SequenceMatcher(None, "".join(before), "".join(after), autojunk=False)
    # A boundary inside shared text is comparable; a punctuation count alone is not.
    for left, right, size in matcher.get_matching_blocks():
        before_offsets = {offset - left for offset in before_boundaries if left < offset < left + size}
        after_offsets = {offset - right for offset in after_boundaries if right < offset < right + size}
        if before_offsets != after_offsets:
            return True
    return False


def _verified_paragraph_changes(source_text, candidate):
    def paragraph_spans(text):
        return [match for match in re.finditer(r"[^\r\n]+", text) if match[0].strip()]

    source_spans = paragraph_spans(source_text)
    candidate_spans = paragraph_spans(candidate)
    source_paragraphs = [_normalized_excerpt(match[0]) for match in source_spans]
    candidate_paragraphs = [_normalized_excerpt(match[0]) for match in candidate_spans]
    matcher = difflib.SequenceMatcher(None, source_paragraphs, candidate_paragraphs, autojunk=False)
    changes = []
    for tag, left_start, left_end, right_start, right_end in matcher.get_opcodes():
        # Standalone insertion or omission is not evidence of regrouping existing prose.
        if tag != "replace":
            continue
        before_count, after_count = left_end - left_start, right_end - right_start
        if before_count == after_count and not _has_shifted_paragraph_boundary(
            source_paragraphs[left_start:left_end], candidate_paragraphs[right_start:right_end],
        ):
            continue
        operation = "split" if before_count == 1 else "merge" if after_count == 1 else "recompose"
        location = f"原文第 {left_start + 1} 段" if before_count == 1 else f"原文第 {left_start + 1} 至 {left_end} 段"
        reason = (
            f"正文对比核验：此处由 {before_count} 段调整为 {after_count} 段。"
            if before_count != after_count else "正文对比核验：段数相同，但原有文本的分段位置已改变。"
        )
        changes.append({
            "location": location, "operation": operation, "reason": reason,
            "before": source_text[source_spans[left_start].start():source_spans[left_end - 1].end()],
            "after": candidate[candidate_spans[right_start].start():candidate_spans[right_end - 1].end()],
        })
    return changes


def validate_zhuque_structure_response(source_text, payload):
    candidate, review = validate_zhuque_optimization_response(payload)
    verified_changes = _verified_paragraph_changes(source_text, candidate)
    if not verified_changes:
        raise ValueError("结构阶段没有可核验的正文段落拆分、合并或重组，表达阶段未启动。")
    return candidate, {**review, "paragraph_changes": verified_changes}


def _scan_summary(scan_result):
    if not isinstance(scan_result, dict) or not scan_result.get("available"):
        return "改后复扫不可用：" + str((scan_result or {}).get("message", "未运行"))
    findings = scan_result.get("findings", [])
    if not findings:
        return "改后复扫：无脚本命中"
    lines = [f"改后复扫：{len(findings)} 项脚本提示"]
    for finding in findings:
        location = ":".join(
            str(finding[key]) for key in ("line", "column")
            if type(finding.get(key)) is int
        )
        scanner = str(finding.get("scanner", "story-deslop"))
        severity = str(finding.get("severity", "提示"))
        kind = str(finding.get("type", ""))
        message = str(finding.get("message", ""))
        lines.append(" · ".join(part for part in (
            f"{scanner} {location}".strip(), severity, kind, message,
        ) if part))
    return "\n".join(lines)


def _review_summary(review):
    lines = [
        f"{label}：{review[key]}"
        for key, label in (
            ("paragraph_structure", "段落结构"),
            ("expression", "表达"),
            ("craft", "用笔"),
            ("story", "故事"),
        )
        if isinstance(review.get(key), str) and review[key].strip()
    ]
    for issue in review.get("issues", []) if isinstance(review.get("issues"), list) else []:
        if not isinstance(issue, dict):
            continue
        layer = str(issue.get("layer", "审查"))
        location = str(issue.get("location", "位置未标明"))
        lines.append(f"\n[{layer}] {location}")
        for key, label in (
            ("original", "原文"),
            ("reader_loss", "读感问题"),
            ("missing_basis", "依据缺口"),
            ("proposed_change", "处理建议"),
        ):
            value = str(issue.get(key, "") or "").strip()
            if value and not (key == "missing_basis" and value in {"无", "无。", "不适用"}):
                lines.append(f"{label}：{value}")
    for change in review.get("paragraph_changes", []) if isinstance(review.get("paragraph_changes"), list) else []:
        if not isinstance(change, dict):
            continue
        location = str(change.get("location", "段落位置未标明") or "段落位置未标明")
        operation = str(change.get("operation", "调整") or "调整")
        reason = str(change.get("reason", "") or "").strip()
        detail = f"\n[段落{operation}] {location}"
        if reason:
            detail += f"\n原因：{reason}"
        lines.append(detail)
    unresolved = review.get("unresolved", [])
    if isinstance(unresolved, list) and unresolved:
        lines.append("\n待作者判断：" + "；".join(
            str(item) for item in unresolved if str(item).strip()
        ))
    return "\n".join(lines)


class ZhuqueOptimizationPreviewDialog(QDialog):
    def __init__(
        self, mode, title, source_text, candidate_text, *, zhuque_segments=None,
        review=None, postprocess=None, parent=None,
    ):
        super().__init__(parent)
        self.mode = mode
        self.source_text = str(source_text or "")
        self._candidate_text = str(candidate_text or "")
        self.zhuque_segments = list(zhuque_segments or [])
        self.review = review if isinstance(review, dict) else {}
        self.postprocess = postprocess if isinstance(postprocess, dict) else {}
        self._diff_opcodes = difflib.SequenceMatcher(
            None, self.source_text, self._candidate_text, autojunk=False
        ).get_opcodes()
        self.setWindowTitle("朱雀优化候选预览")
        self.setMinimumSize(760, 560)
        self.resize(1040, 760)

        root = QVBoxLayout(self)
        heading = QLabel(f"{title or '当前章节'} · 结构+表达优化")
        heading.setWordWrap(True)
        root.addWidget(heading)
        review_text = _review_summary(self.review)
        scan_text = _scan_summary(self.postprocess.get("after"))
        self.diagnostic_label = QPlainTextEdit()
        self.diagnostic_label.setReadOnly(True)
        self.diagnostic_label.setMaximumHeight(170)
        self.diagnostic_label.setAccessibleName("三层审查结论与改后脚本复扫结果")
        self.diagnostic_label.setPlainText("\n\n".join(
            part for part in (review_text, scan_text) if part
        ))
        root.addWidget(self.diagnostic_label)

        splitter = QSplitter(Qt.Horizontal)
        self.patch_list = QListWidget()
        self.segment_list = self.patch_list
        self.patch_list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.patch_list.setAccessibleName("朱雀检测原始分段")
        splitter.addWidget(self.patch_list)

        compare = QSplitter(Qt.Horizontal)
        before_panel = QWidget()
        before_layout = QVBoxLayout(before_panel)
        before_layout.setContentsMargins(0, 0, 0, 0)
        before_layout.addWidget(QLabel("原文"))
        self.before_view = QTextEdit()
        self.before_view.setReadOnly(True)
        self.before_view.setAccessibleName("完整原文")
        before_layout.addWidget(self.before_view, 1)
        after_panel = QWidget()
        after_layout = QVBoxLayout(after_panel)
        after_layout.setContentsMargins(0, 0, 0, 0)
        after_layout.addWidget(QLabel("修改后正文"))
        self.after_view = QTextEdit()
        self.after_view.setReadOnly(True)
        self.after_view.setAccessibleName("完整候选正文，修改段落标绿")
        after_layout.addWidget(self.after_view, 1)
        self._scroll_syncing = False
        self.before_view.verticalScrollBar().valueChanged.connect(
            lambda value: self._sync_scrollbar(self.before_view, self.after_view, value)
        )
        self.after_view.verticalScrollBar().valueChanged.connect(
            lambda value: self._sync_scrollbar(self.after_view, self.before_view, value)
        )
        compare.addWidget(before_panel)
        compare.addWidget(after_panel)
        compare.setStretchFactor(0, 1)
        compare.setStretchFactor(1, 1)
        splitter.addWidget(compare)
        splitter.setStretchFactor(1, 1)
        root.addWidget(splitter, 1)

        legend = QHBoxLayout()
        changed_label = QLabel("修改句/段")
        changed_label.setStyleSheet("color: #62d394;")
        legend.addWidget(changed_label)
        legend.addStretch(1)
        root.addLayout(legend)

        for segment in self.zhuque_segments:
            order = segment.get("order", "?")
            label = _LABEL_NAMES.get(segment.get("label"), "未知")
            item = QListWidgetItem(f"片段 {order} · {label}")
            item.setToolTip(str(segment.get("text", "")))
            item.setData(Qt.UserRole, ("segment", order))
            self.patch_list.addItem(item)
        self.patch_list.currentRowChanged.connect(self._show_list_item)

        buttons = QDialogButtonBox(QDialogButtonBox.Apply | QDialogButtonBox.Cancel)
        self.apply_button = buttons.button(QDialogButtonBox.Apply)
        self.apply_button.setText("应用完整正文")
        self.apply_button.setEnabled(self._candidate_text != self.source_text)
        self.apply_button.clicked.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self._render_bodies()
        if self.patch_list.count():
            self.patch_list.setCurrentRow(0)

    def candidate_text(self):
        return self._candidate_text

    @staticmethod
    def _qt_cursor_offset(text, offset):
        return len(text[:max(0, offset)].encode("utf-16-le")) // 2

    def _select_and_scroll(self, editor, text, start, end):
        cursor = QTextCursor(editor.document())
        cursor.setPosition(self._qt_cursor_offset(text, end))
        cursor.setPosition(self._qt_cursor_offset(text, start), QTextCursor.KeepAnchor)
        editor.setTextCursor(cursor)
        editor.ensureCursorVisible()

    def _sync_scrollbar(self, source, target, value):
        if self._scroll_syncing:
            return
        self._scroll_syncing = True
        try:
            source_bar = source.verticalScrollBar()
            target_bar = target.verticalScrollBar()
            ratio = value / source_bar.maximum() if source_bar.maximum() else 0
            target_bar.setValue(round(ratio * target_bar.maximum()))
        finally:
            self._scroll_syncing = False

    def _map_source_offset_to_candidate(self, source_offset, *, right_edge=False):
        delta = 0
        for tag, source_start, source_end, candidate_start, candidate_end in self._diff_opcodes:
            if source_offset < source_start:
                return source_offset + delta
            if tag == "equal":
                if source_start <= source_offset <= source_end:
                    return candidate_start + source_offset - source_start
                delta = candidate_end - source_end
                continue
            if source_offset == source_start:
                return candidate_start
            if source_offset == source_end:
                return candidate_end
            if source_start < source_offset < source_end:
                return candidate_end if right_edge else candidate_start
            delta = candidate_end - source_end
        return source_offset + delta

    def _show_segment(self, order):
        segment = next((item for item in self.zhuque_segments if item.get("order") == order), None)
        if not segment:
            return
        start, end = segment.get("start"), segment.get("end")
        if type(start) is not int or type(end) is not int:
            return
        candidate_start = self._map_source_offset_to_candidate(start)
        candidate_end = self._map_source_offset_to_candidate(end, right_edge=True)
        self._scroll_syncing = True
        try:
            self._select_and_scroll(self.before_view, self.source_text, start, end)
            self._select_and_scroll(self.after_view, self._candidate_text, candidate_start, candidate_end)
        finally:
            self._scroll_syncing = False

    def _show_list_item(self, row):
        if 0 <= row < self.patch_list.count():
            kind, value = self.patch_list.item(row).data(Qt.UserRole)
            if kind == "segment":
                self._show_segment(value)

    @staticmethod
    def _line_span(text, start, end):
        start = min(max(0, start), len(text))
        end = min(max(start, end), len(text))
        line_start = text.rfind("\n", 0, start) + 1
        line_end = text.find("\n", end)
        if line_end < 0:
            line_end = len(text)
        return line_start, line_end

    def _render_bodies(self):
        self.before_view.setPlainText(self.source_text)
        changed_ranges = []
        for tag, _i1, _i2, j1, j2 in self._diff_opcodes:
            if tag == "equal":
                continue
            start, end = self._line_span(self._candidate_text, j1, j2)
            if end > start:
                changed_ranges.append((start, end))
        merged = []
        for start, end in sorted(changed_ranges):
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], end))
            else:
                merged.append((start, end))
        normal = QTextCharFormat()
        changed = QTextCharFormat()
        changed.setForeground(QColor("#62d394"))
        self.after_view.clear()
        cursor = QTextCursor(self.after_view.document())
        offset = 0
        for start, end in merged:
            cursor.insertText(self._candidate_text[offset:start], normal)
            cursor.insertText(self._candidate_text[start:end], changed)
            offset = end
        cursor.insertText(self._candidate_text[offset:], normal)


__all__ = [
    "OPTIMIZATION_ACTIONS",
    "ZhuqueOptimizationPreviewDialog",
    "build_zhuque_expression_context",
    "build_zhuque_optimization_context",
    "parse_zhuque_optimization_response",
    "postprocess_zhuque_candidate",
    "run_story_deslop_scan",
    "select_zhuque_segments",
    "validate_zhuque_optimization_response",
    "validate_zhuque_structure_response",
]
