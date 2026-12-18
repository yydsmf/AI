import re
import uuid
from copy import deepcopy

from .novel_utils import (
    _canonicalize_character_record,
    _chinese_numeral_to_int,
    _character_activity_stats,
    _character_merge_key,
    _compact_text,
    _dedupe_text_lines,
    _ensure_foreshadow_codes,
    _infer_foreshadow_status,
    _merge_foreshadow_status,
    _lore_activity_stats,
    _merge_foreshadow_description_without_bloat,
    _merge_text_lines_without_duplicates,
    _normalize_foreshadow_chapter_ref,
    _normalize_foreshadow_code,
    _normalize_name_list,
    _prepare_character_candidate,
    _project_without_private_notes,
    _record_alias_keys,
    _stable_character_notes_context,
    _stable_foreshadow_description_context,
    _story_order_from_text,
)

try:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
except Exception:
    Document = None
    WD_ALIGN_PARAGRAPH = None


def _read_docx_text(path):
    if Document is None:
        raise RuntimeError("当前环境缺少 python-docx，无法导入 Word 文档。")
    doc = Document(path)
    lines = []
    for para in doc.paragraphs:
        text = str(para.text or "").strip()
        if text:
            lines.append(text)
    for table in doc.tables:
        for row in table.rows:
            cells = []
            for cell in row.cells:
                cell_text = "\n".join(
                    str(para.text or "").strip()
                    for para in cell.paragraphs
                    if str(para.text or "").strip()
                )
                if cell_text:
                    cells.append(cell_text)
            if cells:
                lines.append("\n".join(cells))
    return "\n".join(lines)


def _read_txt_text(path):
    last_error = None
    for encoding in ("utf-8", "utf-8-sig", "gb18030", "utf-16", "utf-16-le", "utf-16-be"):
        try:
            with open(path, "r", encoding=encoding) as f:
                return f.read()
        except UnicodeDecodeError as e:
            last_error = e
            continue
    if last_error:
        raise last_error
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


_FRAMEWORK_STAGE_HEADING_RE = re.compile(
    r"^第\s*([一二两三四五六七八九十百千万零〇\d]+)\s*(阶段|卷|篇|部)\s*[：:]\s*(.+)$"
)
_FRAMEWORK_CHAPTER_RANGE_RE = re.compile(
    r"^(?:(?:章节|章数|范围|字数与章节|章节范围)\s*[：:]\s*)?第?\s*"
    r"([一二两三四五六七八九十百千万零〇\d]+)\s*章?\s*"
    r"[—–~～\-至到]\s*第?\s*([一二两三四五六七八九十百千万零〇\d]+)\s*章"
    r"(?:\s*[：:]\s*(.+)|\s*[，,；;].*)?$"
)
_FRAMEWORK_NUMBERED_EVENT_RE = re.compile(r"^(\d{1,5})\s*[.．、)）]\s*(.+)$")
_FRAMEWORK_MAJOR_HEADING_RE = re.compile(r"^[一二两三四五六七八九十百千万]+、\s*\S+")
_FRAMEWORK_EXPLICIT_TITLE_RE = re.compile(
    r"^(?:\d{1,5}\s*[.．、)）]\s*)?第\s*"
    r"([一二两三四五六七八九十百千万零〇\d]+)\s*章\s*"
    r"(?:[：:]\s*.+|《[^》]+》(?:.*)?)$"
)
_FRAMEWORK_SCOPE_HEADING_RE = re.compile(
    r"^第\s*[一二两三四五六七八九十百千万零〇\d]+\s*(?:阶段|卷|篇|部)(?:\s*[：:].*)?$"
)
_FRAMEWORK_PLACEHOLDER_CHAPTER_TITLE_RE = re.compile(
    r"^(?:第?\s*[一二两三四五六七八九十百千万零〇\d]+\s*[章节]|章节\s*[一二两三四五六七八九十百千万零〇\d]+)$"
)
_FRAMEWORK_EVENT_SECTION_LABELS = {
    "核心目标",
    "主要剧情",
    "第一卷中期剧情",
    "卷尾反转",
    "卷尾反转：",
    "感情高潮",
    "女主高光",
    "最终开放式结尾",
}
_FRAMEWORK_STAGE_METADATA_RE = re.compile(
    r"^(?:字数与章节|章节范围|章节字数|阶段(?:地点|境界|主题|概要|人物|人物关系|关系)|"
    r"章节细纲|本阶段(?:地点|境界|主题|概要|人物|人物关系|关系))\s*[：:：]?"
)


def _is_framework_scope_title(value):
    text = str(value or "").strip()
    text = text.strip(" \t\r\n\"'“”‘’《》「」『』【】[]()（）")
    text = re.sub(r"^\s*\d{1,5}\s*[.．、)）]\s*", "", text)
    return bool(
        _FRAMEWORK_CHAPTER_RANGE_RE.match(text)
        or _FRAMEWORK_SCOPE_HEADING_RE.match(text)
    )


_FRAMEWORK_EXPLICIT_CHAPTER_PREFIX_RE = re.compile(
    r"^(?:\d{1,5}\s*[.．、)）]\s*)?第\s*"
    r"([一二两三四五六七八九十百千万零〇\d]+)\s*章\s*"
)


def _parse_framework_explicit_chapter_line(value):
    """Parse a chapter heading and any same-line outline text.

    Framework documents in the wild use both ``第1章：标题`` and
    ``第1章《标题》正文``.  The brackets provide an unambiguous boundary
    between the title and inline outline; colon-style headings retain the
    complete remainder as the title for backwards compatibility.
    """
    line = str(value or "").strip()
    match = _FRAMEWORK_EXPLICIT_CHAPTER_PREFIX_RE.match(line)
    if not match:
        return None
    chapter_index = _chinese_numeral_to_int(match.group(1))
    if not chapter_index:
        return None
    remainder = line[match.end():].strip()
    # Number-only headings are common in complete imported outlines.
    # Leave the story title empty so the chapter worker can name it naturally.
    if not remainder:
        return {"index": int(chapter_index), "title": "", "inline_outline": ""}
    inline_outline = ""
    if remainder.startswith("《"):
        closing = remainder.find("》", 1)
        if closing < 0:
            return None
        title = remainder[1:closing].strip()
        inline_outline = remainder[closing + 1:].strip(" \t:：")
    else:
        remainder = remainder.lstrip("：:").strip()
        title = remainder
    if not title:
        return None
    return {
        "index": int(chapter_index),
        "title": title,
        "inline_outline": inline_outline,
    }


def _framework_explicit_chapter_records(lines):
    """Collect chapter headings and the prose immediately following each one."""
    records = {}
    current = None
    for raw_line in lines:
        line = str(raw_line or "").strip()
        if not line:
            continue
        parsed = _parse_framework_explicit_chapter_line(line)
        if parsed:
            current = parsed
            records.setdefault(parsed["index"], parsed)
            if parsed["inline_outline"]:
                records[parsed["index"]]["outline_lines"] = [parsed["inline_outline"]]
            continue
        if current is None:
            continue
        if (
            _FRAMEWORK_STAGE_HEADING_RE.match(line)
            or re.match(r"^《[^》]+》\s*第\s*[一二两三四五六七八九十百千万零〇\d]+\s*(?:阶段|卷|篇|部)", line)
            or _FRAMEWORK_CHAPTER_RANGE_RE.match(line)
            or re.match(r"^第\s*[一二两三四五六七八九十百千万零〇\d]+\s*阶段(?:人物|章节细纲)\s*$", line)
            or _FRAMEWORK_MAJOR_HEADING_RE.match(line)
        ):
            current = None
            continue
        records.setdefault(current["index"], current).setdefault("outline_lines", []).append(line)
    for record in records.values():
        record["outline"] = "\n".join(
            str(value or "").strip()
            for value in record.get("outline_lines", [])
            if str(value or "").strip()
        ).strip()
    return records


def _is_framework_placeholder_chapter_title(value):
    text = str(value or "").strip()
    text = text.strip(" \t\r\n\"'“”‘’《》「」『』【】[]()（）")
    text = re.sub(r"[：:、.．,，。;；\-—]+$", "", text).strip()
    return bool(_FRAMEWORK_PLACEHOLDER_CHAPTER_TITLE_RE.match(text))


def _framework_ai_display_title(value):
    """Turn a compact AI chapter anchor into a safe display title.

    ``anchor`` is semantic locator metadata, not source prose.  It may be a
    short title generated by the model, or it may repeat a numbered heading
    from the source.  Keep the useful semantic part while never treating a
    range/volume heading as a chapter title.
    """
    text = str(value or "").strip()
    if not text:
        return ""
    parsed = _parse_framework_explicit_chapter_line(text)
    if parsed:
        text = str(parsed.get("title", "") or "").strip()
    else:
        text = re.sub(
            r"^\s*第\s*[一二两三四五六七八九十百千万零〇\d]+\s*章\s*"
            r"[:：、.\-—]*\s*",
            "",
            text,
        ).strip()
    if not text or _is_framework_scope_title(text) or _is_framework_placeholder_chapter_title(text):
        return ""
    return text.strip(" \t\r\n\"'“”‘’《》「」『』【】[]()（）")


def _framework_stage_event_texts(lines):
    values = []
    seen = set()
    for raw_line in lines:
        line = str(raw_line or "").strip()
        if not line or _FRAMEWORK_MAJOR_HEADING_RE.match(line):
            break
        if _parse_framework_explicit_chapter_line(line) or _is_framework_scope_title(line):
            continue
        if _FRAMEWORK_STAGE_METADATA_RE.match(line):
            continue
        if line in _FRAMEWORK_EVENT_SECTION_LABELS:
            continue
        numbered = _FRAMEWORK_NUMBERED_EVENT_RE.match(line)
        if numbered:
            line = str(numbered.group(2) or "").strip()
        line = line.lstrip("> ").strip()
        if not line or line in seen:
            continue
        seen.add(line)
        values.append(line)
    return values


def _framework_chapter_event_text(chapter_index, record):
    record = record if isinstance(record, dict) else {}
    outline = str(record.get("outline", "") or "").strip()
    if outline:
        return outline
    title = str(record.get("title", "") or "").strip()
    return title or f"第{int(chapter_index)}章"


def _framework_stage_story_notes(lines):
    """Keep source stage rules and closing prose outside numbered story events."""
    kept = []
    in_chapter = False
    for raw in lines:
        line = str(raw or "").strip()
        if not line:
            continue
        if _FRAMEWORK_MAJOR_HEADING_RE.match(line):
            break
        if _parse_framework_explicit_chapter_line(line):
            in_chapter = True
            continue
        if line in {"阶段高潮", "阶段反转", "结尾钩子", "最终高潮", "最终反转", "结尾场景"}:
            in_chapter = False
        if in_chapter or _FRAMEWORK_NUMBERED_EVENT_RE.match(line) or _is_framework_scope_title(line):
            continue
        if line not in {"主要剧情", "章节细纲"}:
            kept.append(line)
    return "\n".join(kept)


def _extract_structured_framework_chapter_plan(text):
    lines = [str(line or "").strip() for line in str(text or "").splitlines()]
    explicit_records = _framework_explicit_chapter_records(lines)
    explicit_titles = {
        index: str(record.get("title", "") or "").strip()
        for index, record in explicit_records.items()
    }

    stage_positions = [index for index, line in enumerate(lines) if _FRAMEWORK_STAGE_HEADING_RE.match(line)]
    stages = []
    stage_notes_by_range = {}
    known_stage_ranges = {}

    def remember_notes(start, end, notes):
        previous = stage_notes_by_range.get((start, end), "")
        if notes and notes not in previous:
            stage_notes_by_range[(start, end)] = "\n".join(part for part in (previous, notes) if part)

    def append_stage(name, start_chapter, end_chapter, event_texts):
        event_texts = [str(value or "").strip() for value in event_texts if str(value or "").strip()]
        if not event_texts or start_chapter <= 0 or end_chapter < start_chapter:
            return
        # A document can repeat a stage in its overview and detailed outlines.
        # Do not turn those copies into duplicate stages/event ledgers.
        if any(stage["start_chapter"] == start_chapter and stage["end_chapter"] == end_chapter for stage in stages):
            return
        stage_id = f"S{len(stages) + 1:02d}"
        stages.append({
            "id": stage_id,
            "name": str(name or f"第{start_chapter}-{end_chapter}章").strip(),
            "start_chapter": int(start_chapter),
            "end_chapter": int(end_chapter),
            "events": [
                {
                    "id": f"{stage_id}-E{event_index:02d}",
                    "order": event_index,
                    "text": event_text,
                }
                for event_index, event_text in enumerate(event_texts, 1)
            ],
        })

    for stage_offset, stage_position in enumerate(stage_positions):
        stage_match = _FRAMEWORK_STAGE_HEADING_RE.match(lines[stage_position])
        if not stage_match:
            continue
        block_end = stage_positions[stage_offset + 1] if stage_offset + 1 < len(stage_positions) else len(lines)
        # A later book-level section (pacing, relationship notes, title list)
        # is not part of the final stage, even if it contains chapter ranges.
        block_end = next(
            (index for index in range(stage_position + 1, block_end)
             if _FRAMEWORK_MAJOR_HEADING_RE.match(lines[index])), block_end
        )
        ranges = []
        stage_key = (_chinese_numeral_to_int(stage_match.group(1)), stage_match.group(2))
        stage_name = stage_match.group(3).strip()
        # Example: 第一阶段：旧城醒龙（第001-020章，约十万字）
        inline_scope = re.search(r"[（(]\s*(第?\s*[一二两三四五六七八九十百千万零〇\d]+\s*章?\s*[—–~～\-至到]\s*第?\s*[一二两三四五六七八九十百千万零〇\d]+\s*章[^）)]*)[）)]", stage_name)
        inline_range = _FRAMEWORK_CHAPTER_RANGE_RE.match(inline_scope.group(1)) if inline_scope else None
        if inline_range:
            ranges.append({
                "position": stage_position,
                "start_chapter": _chinese_numeral_to_int(inline_range.group(1)),
                "end_chapter": _chinese_numeral_to_int(inline_range.group(2)),
                "title": "",
            })
            stage_name = stage_name[:inline_scope.start()].strip()
        for index in range(stage_position + 1, block_end):
            match = _FRAMEWORK_CHAPTER_RANGE_RE.match(lines[index])
            if not match:
                continue
            start_chapter = _chinese_numeral_to_int(match.group(1))
            end_chapter = _chinese_numeral_to_int(match.group(2))
            if not start_chapter or not end_chapter or end_chapter < start_chapter:
                continue
            ranges.append({
                "position": index,
                "start_chapter": int(start_chapter),
                "end_chapter": int(end_chapter),
                "title": str(match.group(3) or "").strip(),
            })
        if not ranges and stage_key in known_stage_ranges:
            start, end = known_stage_ranges[stage_key]
            ranges.append({"position": stage_position, "start_chapter": start, "end_chapter": end, "title": ""})
        if not ranges:
            continue

        parent = ranges[0]
        start_chapter = parent["start_chapter"]
        end_chapter = parent["end_chapter"]
        if not start_chapter or not end_chapter or end_chapter < start_chapter:
            continue
        known_stage_ranges[stage_key] = (start_chapter, end_chapter)
        stage_label = f"第{stage_match.group(1)}{stage_match.group(2)}：{stage_name}"
        remember_notes(start_chapter, end_chapter, _framework_stage_story_notes(
            lines[stage_position + 1:block_end]
        ))
        child_ranges = []
        previous_end = start_chapter - 1
        for item in ranges[1:]:
            if not item["title"]:
                continue
            if item["start_chapter"] < start_chapter or item["end_chapter"] > end_chapter:
                continue
            if item["start_chapter"] <= previous_end:
                continue
            child_ranges.append(item)
            previous_end = item["end_chapter"]

        if child_ranges:
            opening_end = child_ranges[0]["start_chapter"] - 1
            opening_events = [
                _framework_chapter_event_text(index, explicit_records.get(index, {}))
                for index in sorted(explicit_titles)
                if start_chapter <= index <= opening_end
            ]
            append_stage(f"{stage_label}（开篇）", start_chapter, opening_end, opening_events)
            for child_index, child in enumerate(child_ranges):
                child_block_end = (
                    child_ranges[child_index + 1]["position"]
                    if child_index + 1 < len(child_ranges)
                    else block_end
                )
                child_notes = lines[parent["position"] + 1:child_ranges[0]["position"]]
                child_notes += lines[child["position"] + 1:child_block_end]
                remember_notes(child["start_chapter"], child["end_chapter"], _framework_stage_story_notes(child_notes))
                child_events = _framework_stage_event_texts(
                    lines[child["position"] + 1:child_block_end]
                )
                child_chapter_events = [
                    _framework_chapter_event_text(index, explicit_records.get(index, {}))
                    for index in sorted(explicit_records)
                    if child["start_chapter"] <= index <= child["end_chapter"]
                ]
                if all(
                    str(explicit_records.get(index, {}).get("outline", "") or "").strip()
                    for index in range(child["start_chapter"], child["end_chapter"] + 1)
                ):
                    child_events = child_chapter_events
                elif not child_events:
                    child_events = [
                        _framework_chapter_event_text(index, explicit_records.get(index, {}))
                        for index in sorted(explicit_records)
                        if child["start_chapter"] <= index <= child["end_chapter"]
                    ]
                child_label = f"第{child['start_chapter']}-{child['end_chapter']}章：{child['title']}"
                append_stage(
                    child_label,
                    child["start_chapter"],
                    child["end_chapter"],
                    child_events,
                )
            continue

        chapter_events = [
            _framework_chapter_event_text(index, explicit_records.get(index, {}))
            for index in sorted(explicit_records)
            if start_chapter <= index <= end_chapter
        ]
        if all(
            str(explicit_records.get(index, {}).get("outline", "") or "").strip()
            for index in range(start_chapter, end_chapter + 1)
        ):
            append_stage(stage_label, start_chapter, end_chapter, chapter_events)
            continue

        numbered_events = {}
        for index in range(parent["position"] + 1, block_end):
            line = lines[index]
            if _FRAMEWORK_MAJOR_HEADING_RE.match(line):
                break
            event_match = _FRAMEWORK_NUMBERED_EVENT_RE.match(line)
            if not event_match:
                continue
            relative_index = int(event_match.group(1))
            event_text = str(event_match.group(2) or "").strip()
            if relative_index >= 1 and event_text and relative_index not in numbered_events:
                numbered_events[relative_index] = event_text
        if not numbered_events:
            append_stage(stage_label, start_chapter, end_chapter, chapter_events)
            continue
        event_count = max(numbered_events)
        if sorted(numbered_events) != list(range(1, event_count + 1)):
            continue
        append_stage(
            stage_label,
            start_chapter,
            end_chapter,
            [numbered_events[relative_index] for relative_index in range(1, event_count + 1)],
        )

    for stage in stages:
        notes = stage_notes_by_range.get((stage["start_chapter"], stage["end_chapter"]), "")
        if notes:
            stage["summary"] = notes
    chapters = []
    for chapter_index in sorted(explicit_titles):
        stage_label = ""
        for stage in stages:
            if int(stage["start_chapter"]) <= chapter_index <= int(stage["end_chapter"]):
                stage_label = stage["name"]
                break
        record = explicit_records.get(chapter_index, {})
        title = str(explicit_titles[chapter_index] or "").strip()
        outline = str(record.get("outline", "") or "").strip()
        chapters.append({
            "index": chapter_index,
            "title": title,
            "target_words": "",
            "narrative_stage": stage_label,
            "chapter_function": "",
            "conflict_intensity": "",
            "setup_ratio": "",
            "character_task": "",
            "mainline_task": "",
            "outline": outline,
            "characters": [],
            "settings": [],
            "ending_hook": "",
            "forbidden": "",
            "source_event_ids": [],
            "source": "explicit_chapter_constraint",
        })
    summary = "\n".join(
        f"{stage['name']}（第{stage['start_chapter']}-{stage['end_chapter']}章）"
        for stage in stages
    )
    return {"summary": summary, "chapters": chapters, "stages": stages}


def _build_local_framework_chapter_plan(text, semantic_analysis=None, ai_locations=None):
    """Restore source chapter text locally after AI semantic classification.

    The parser only locates source boundaries and preserves text. It never
    decides whether an outline is good enough for writing; that decision lives
    in ``framework_analysis.chapter_outline_mode``.
    """
    plan = _extract_structured_framework_chapter_plan(text)
    location_plan = _extract_framework_chapter_plan_from_locations(text, ai_locations)
    local_by_index = {
        int(item.get("index", 0) or 0): item
        for item in plan.get("chapters", [])
        if isinstance(item, dict) and int(item.get("index", 0) or 0) > 0
    }
    location_by_index = {
        int(item.get("index", 0) or 0): item
        for item in location_plan.get("chapters", [])
        if isinstance(item, dict) and int(item.get("index", 0) or 0) > 0
    }
    location_metadata_by_index = {}
    for raw_location in ai_locations if isinstance(ai_locations, list) else []:
        if not isinstance(raw_location, dict):
            continue
        try:
            location_index = int(raw_location.get("index", 0) or 0)
        except (TypeError, ValueError):
            location_index = 0
        if location_index > 0:
            location_metadata_by_index[location_index] = raw_location
    # Local parsing remains the first choice. AI locations fill only gaps, so
    # a parser variation cannot overwrite a reliably recovered local chapter.
    for index, item in location_by_index.items():
        local_item = local_by_index.get(index)
        if not local_item or not str(local_item.get("outline", "") or "").strip():
            local_by_index[index] = deepcopy(item)
        else:
            local_item["characters"] = _normalize_name_list(item.get("characters", []))
            if isinstance(item.get("source_location"), dict):
                local_item["source_location"] = deepcopy(item["source_location"])
        local_item = local_by_index.get(index)
        if local_item:
            # Number-only headings have no source title.  In that case the
            # AI's compact semantic anchor is the only available chapter
            # title, and it must survive local source-text restoration.
            ai_title = _framework_ai_display_title(
                location_metadata_by_index.get(index, {}).get("anchor", "")
            )
            current_title = str(local_item.get("title", "") or "").strip()
            if ai_title and (
                not current_title
                or _is_framework_placeholder_chapter_title(current_title)
            ):
                local_item["title"] = ai_title
    # The model's anchor is often a semantic short title rather than literal
    # source text.  In that case the compact locator cannot be resolved into
    # ``location_by_index``, but it is still valid metadata for a chapter that
    # the local parser recovered by its number-only heading.
    for index, raw_location in location_metadata_by_index.items():
        local_item = local_by_index.get(index)
        if not local_item:
            continue
        ai_title = _framework_ai_display_title(raw_location.get("anchor", ""))
        current_title = str(local_item.get("title", "") or "").strip()
        if ai_title and (
            not current_title
            or _is_framework_placeholder_chapter_title(current_title)
        ):
            local_item["title"] = ai_title
    # Character indexing is independent from boundary recovery. Even when a
    # compact AI location cannot be resolved verbatim, the local parser may
    # still have recovered that chapter's original outline, so preserve the
    # AI-provided linked characters on the local chapter.
    for index, raw_location in location_metadata_by_index.items():
        local_item = local_by_index.get(index)
        if not local_item:
            continue
        characters = _normalize_name_list(raw_location.get("characters", []))
        if characters:
            local_item["characters"] = characters
    if local_by_index:
        plan["chapters"] = [
            local_by_index[index] for index in sorted(local_by_index)
        ]
    if location_plan.get("chapters") and not plan.get("chapters"):
        plan["chapters"] = deepcopy(location_plan["chapters"])
    analysis = semantic_analysis if isinstance(semantic_analysis, dict) else {}
    missing = {
        int(value) for value in analysis.get("chapter_outline_missing", [])
        if str(value).strip().isdigit()
    }
    mode = str(analysis.get("chapter_outline_mode", "") or "").strip().lower()
    plan["source"] = (
        "ai_chapter_locator"
        if location_plan.get("chapters") and not local_by_index
        else "local_framework_parser"
    )
    plan["chapter_locations"] = [
        deepcopy(item)
        for item in (ai_locations if isinstance(ai_locations, list) else [])
        if isinstance(item, dict)
    ]
    plan["semantic_outline_mode"] = mode
    plan["semantic_outline_missing"] = sorted(missing)
    plan["source_text_preserved"] = bool(str(text or "").strip())
    # For mapping completeness, use the AI's outline count, not the overall
    # planning chapter count. A framework may state an approximate total
    # count while containing a shorter detailed outline.
    expected_count = int(analysis.get("chapter_outline_count", 0) or 0)
    resolved_indexes = {
        int(item.get("index", 0) or 0)
        for item in plan.get("chapters", [])
        if isinstance(item, dict)
    }
    mapping_complete = bool(plan.get("chapters")) and (
        not expected_count
        or all(index in resolved_indexes for index in range(1, expected_count + 1))
    )
    plan["local_mapping_status"] = "mapped" if mapping_complete else (
        "pending" if str(text or "").strip() else "unavailable"
    )
    if location_plan.get("unresolved_chapters"):
        # The AI location is only a fallback locator. When the local parser
        # has already recovered the same chapter's original outline, an
        # approximate or paraphrased anchor must not block direct import.
        # This is common when a document puts the chapter heading and its
        # outline on separate lines: the model may point at the outline line
        # and use a short semantic anchor that is not copied verbatim.
        locally_recovered = {
            int(chapter.get("index", 0) or 0)
            for chapter in plan.get("chapters", [])
            if isinstance(chapter, dict)
            and str(chapter.get("outline", "") or "").strip()
        }
        plan["unresolved_chapters"] = sorted(
            set(location_plan["unresolved_chapters"]) - locally_recovered
        )
    for chapter in plan.get("chapters", []):
        try:
            index = int(chapter.get("index", 0) or 0)
        except (TypeError, ValueError):
            index = 0
        chapter["source"] = "local_framework_parser"
        if isinstance(chapter.get("source_location"), dict):
            chapter["source"] = "ai_chapter_locator"
        chapter["source_text_preserved"] = bool(str(chapter.get("outline", "") or "").strip())
        chapter["characters"] = _normalize_name_list(chapter.get("characters", []))
        chapter["semantic_outline_status"] = "missing" if index in missing else (
            "complete" if mode == "reuse" else "unclassified"
        )
    # Do not copy chapter prose into stage events. The chapter record is the
    # single source of truth; stages retain only boundaries and summaries.
    for stage in plan.get("stages", []):
        stage["events"] = []
        stage["source"] = "local_framework_parser"
    return plan


def _framework_numbered_source(text):
    """Stable line addresses for AI-selected original passages, not format parsing."""
    return "\n".join(f"L{index:06d}: {line}" for index, line in enumerate(str(text or "").strip().splitlines(), 1))


def _framework_source_span(text, reference):
    lines = str(text or "").strip().splitlines()
    if not isinstance(reference, dict):
        raise ValueError("AI没有返回有效的原文位置。")
    try:
        start, end = int(reference["start_line"]), int(reference["end_line"])
    except (KeyError, ValueError, TypeError):
        raise ValueError("AI返回的原文行号无效。")
    if not (1 <= start <= end <= len(lines)):
        raise ValueError("AI返回的原文范围越界，不能沿用未经核实的提纲。")
    passage = "\n".join(lines[start - 1:end]).strip()
    if not passage:
        raise ValueError("AI选中的原文提纲为空。")
    return passage


def _framework_location_line_number(value):
    """Normalize an AI line address such as ``L000123`` or ``123``."""
    if isinstance(value, bool):
        return 0
    match = re.search(r"\d+", str(value or "").strip())
    try:
        return int(match.group(0)) if match else 0
    except (TypeError, ValueError):
        return 0


def _framework_location_chapter(text, location, next_start_line=0):
    """Restore one chapter from a compact AI-provided source span.

    The model only supplies boundaries. The actual chapter prose always comes
    from the original imported text, so this helper never accepts returned
    prose as a substitute for the source.
    """
    source_lines = str(text or "").splitlines()
    if not isinstance(location, dict) or not source_lines:
        return None
    try:
        index = int(location.get("index", 0) or 0)
    except (TypeError, ValueError):
        index = 0
    start = _framework_location_line_number(
        location.get("start_line", location.get("start", ""))
    )
    end = _framework_location_line_number(
        location.get("end_line", location.get("end", ""))
    )
    if start <= 0 or start > len(source_lines):
        return None
    if end <= 0:
        end = (
            _framework_location_line_number(next_start_line) - 1
            if _framework_location_line_number(next_start_line) > start
            else len(source_lines)
        )
    if end < start or end > len(source_lines):
        return None
    raw_lines = [str(line or "").strip() for line in source_lines[start - 1:end]]
    raw_lines = [line for line in raw_lines if line]
    if not raw_lines:
        return None
    first = _parse_framework_explicit_chapter_line(raw_lines[0])
    title = ""
    if first:
        title = str(first.get("title", "") or "").strip()
        if first.get("inline_outline"):
            raw_lines[0] = str(first["inline_outline"]).strip()
        else:
            raw_lines = raw_lines[1:]
    anchor = str(location.get("anchor", "") or "").strip()
    anchor_verified = not anchor or anchor in str(source_lines[start - 1])
    if anchor and not anchor_verified:
        return None
    if not first and anchor and anchor_verified and raw_lines[0] == anchor:
        title = anchor
        raw_lines = raw_lines[1:]
    if not title and anchor and anchor_verified:
        title = anchor
    outline = "\n".join(raw_lines).strip()
    return {
        "index": index,
        "title": title,
        "outline": outline,
        "characters": _normalize_name_list(location.get("characters", [])),
        "source": "ai_chapter_locator",
        "source_location": {
            "start_line": f"L{start:06d}",
            "end_line": f"L{end:06d}",
            **({"anchor": anchor} if anchor else {}),
        },
        "source_location_verified": bool(anchor_verified),
    }


def _extract_framework_chapter_plan_from_locations(text, locations):
    """Resolve compact AI chapter locations without copying AI story text."""
    raw_locations = locations if isinstance(locations, list) else []
    normalized = []
    seen_indexes = set()
    seen_spans = []
    for position, raw in enumerate(raw_locations, 1):
        if not isinstance(raw, dict):
            continue
        item = deepcopy(raw)
        try:
            index = int(item.get("index", position) or position)
        except (TypeError, ValueError):
            index = position
        item["index"] = index
        if index <= 0 or index in seen_indexes:
            continue
        normalized.append(item)
        seen_indexes.add(index)
    normalized.sort(key=lambda item: int(item.get("index", 0) or 0))
    chapters = []
    unresolved = []
    for position, location in enumerate(normalized):
        next_start = (
            normalized[position + 1].get("start_line", "")
            if position + 1 < len(normalized)
            else ""
        )
        chapter = _framework_location_chapter(text, location, next_start)
        if not chapter or not str(chapter.get("outline", "") or "").strip():
            unresolved.append(int(location.get("index", 0) or 0))
            continue
        start = _framework_location_line_number(
            chapter.get("source_location", {}).get("start_line", "")
        )
        end = _framework_location_line_number(
            chapter.get("source_location", {}).get("end_line", "")
        )
        if any(start <= old_end and old_start <= end for old_start, old_end in seen_spans):
            unresolved.append(int(chapter.get("index", 0) or 0))
            continue
        seen_spans.append((start, end))
        chapters.append(chapter)
    chapters.sort(key=lambda item: int(item.get("index", 0) or 0))
    return {
        "summary": "",
        "chapters": chapters,
        "stages": [],
        "source": "ai_chapter_locator",
        "source_text_preserved": bool(str(text or "").strip()),
        "local_mapping_status": "mapped_by_ai" if chapters and not unresolved else "pending",
        "unresolved_chapters": sorted(set(unresolved)),
    }


def _extract_framework_planning_parameters(text, plan=None):
    """Read explicit book/chapter sizes; never mistake a stage's size for the book."""
    text = str(text or "")
    number = r"([\d,，]+(?:\.\d+)?|[一二两三四五六七八九十百千万零〇]+)"
    result = {}

    def read_number(value):
        value = value.replace(",", "").replace("，", "")
        return float(value) if re.fullmatch(r"\d+(?:\.\d+)?", value) else _chinese_numeral_to_int(value)

    patterns = {
        "target_words": (
            rf"(?:全书|整本|总字数|目标总字数|小说总字数|小说篇幅|小说字数|总篇幅|正文规划)"
            rf"[^\n。；;]{{0,12}}?{number}\s*(万)?\s*字",
        ),
        "average_chapter_words": (
            rf"(?:每章|单章|单章节)\s*(?:字数|目标字数)?\s*[：:=为约大概左右]*\s*{number}\s*(万)?\s*字",
        ),
        "total_chapter_count": (
            r"(?:全书|正文规划|总共|共计|合计|总章数|总章节数|章节总数|预计章节数)"
            r"[^\n。；;]{0,12}?([\d,，]+)\s*章",
        ),
    }
    for key, candidates in patterns.items():
        for pattern in candidates:
            match = re.search(pattern, text)
            if not match:
                continue
            value = read_number(match.group(1))
            if key != "total_chapter_count" and match.group(2):
                value *= 10000
            if value > 0:
                result[key] = int(value)
                break
    # Typical one-line declaration: 全书计划约50万字，250章，每章约2000字。
    for line in text.splitlines():
        if not re.search(r"全书|总字数|目标总字数|总篇幅|正文规划", line):
            continue
        match = re.search(r"(?:[，,；;、]|^)[\s约共计]*([\d,，]+)\s*章(?:[，,；;。]|$)", line)
        if match:
            result.setdefault("total_chapter_count", int(match.group(1).replace(",", "").replace("，", "")))
            break
    if "target_words" not in result:
        for line in text.splitlines():
            if not re.search(r"(?:正文规划|全书|整本)(?:为|约|计划|规划|篇幅|字数)", line):
                continue
            match = re.search(rf"(?:约|共|总计|合计)\s*{number}\s*(万)?\s*字", line)
            if match:
                result["target_words"] = int(read_number(match.group(1)) * (10000 if match.group(2) else 1))
                break
    plan = plan if isinstance(plan, dict) else _extract_structured_framework_chapter_plan(text)
    stages = plan.get("stages", [])
    expected = 1
    for stage in stages if isinstance(stages, list) else []:
        if stage.get("start_chapter") != expected:
            break
        expected = stage["end_chapter"] + 1
    else:
        if expected > 1:
            stage_count = expected - 1
            total = result.get("target_words", 0)
            average = result.get("average_chapter_words", 0)
            # A partial stage map must not override an explicit overall size.
            if not (total and average) or stage_count >= (total + average - 1) // average:
                result.setdefault("total_chapter_count", stage_count)
    # Only derive a missing size when the other two are explicit.
    total = result.get("target_words", 0)
    count = result.get("total_chapter_count", 0)
    average = result.get("average_chapter_words", 0)
    if total and count and not average:
        result["average_chapter_words"] = max(1, round(total / count))
    elif average and count and not total:
        result["target_words"] = average * count
    return result


def _framework_story_section(text, heading, stop_headings):
    """Copy an existing prose section without asking AI to reinterpret it."""
    lines = str(text or "").splitlines()
    collected = []
    active = False
    for raw in lines:
        line = raw.strip()
        if not active:
            if line.startswith(heading + "：") or line.startswith(heading + ":"):
                return line[len(heading) + 1:].strip()
            active = line.rstrip("：:") == heading
            continue
        if line.rstrip("：:") in stop_headings or _FRAMEWORK_MAJOR_HEADING_RE.match(line):
            break
        if line:
            collected.append(line)
    return "\n".join(collected)


def _merge_framework_chapter_plans(ai_plan, structured_plan):
    ai_plan = ai_plan if isinstance(ai_plan, dict) else {}
    structured_plan = structured_plan if isinstance(structured_plan, dict) else {}
    structured_chapters = structured_plan.get("chapters", [])
    structured_chapters = structured_chapters if isinstance(structured_chapters, list) else []
    ai_by_index = {}
    for fallback_index, item in enumerate(
        ai_plan.get("chapters", []) if isinstance(ai_plan.get("chapters"), list) else [], 1
    ):
        if not isinstance(item, dict):
            continue
        try:
            index = int(item.get("index", fallback_index) or fallback_index)
        except Exception:
            index = fallback_index
        ai_by_index[index] = item

    explicit_by_index = {}
    for fallback_index, item in enumerate(structured_chapters, 1):
        if not isinstance(item, dict):
            continue
        try:
            index = int(item.get("index", fallback_index) or fallback_index)
        except Exception:
            index = fallback_index
        explicit_by_index[index] = item

    merged = []
    for index in sorted(set(ai_by_index) | set(explicit_by_index)):
        ai_item = ai_by_index.get(index, {})
        explicit_item = explicit_by_index.get(index, {})
        item = deepcopy(ai_item if isinstance(ai_item, dict) else {})
        if not item:
            item = deepcopy(explicit_item)
        item["index"] = index
        explicit_title = str(explicit_item.get("title", "") or "").strip() if isinstance(explicit_item, dict) else ""
        if explicit_title:
            # A real title written in the source remains authoritative.
            item["title"] = explicit_title
        elif not str(item.get("title", "") or "").strip():
            # A number-only source heading has no title of its own.  Preserve
            # the AI short anchor when one was returned; otherwise the UI can
            # continue to show its normal numeric fallback.
            item["title"] = ""
        explicit_outline = str(explicit_item.get("outline", "") or "").strip() if isinstance(explicit_item, dict) else ""
        if explicit_outline:
            item["outline"] = explicit_outline
        explicit_location = (
            explicit_item.get("source_location")
            if isinstance(explicit_item, dict) else None
        )
        if isinstance(explicit_location, dict):
            item["source_location"] = deepcopy(explicit_location)
        explicit_stage = str(explicit_item.get("narrative_stage", "") or "").strip() if isinstance(explicit_item, dict) else ""
        if explicit_stage and not str(item.get("narrative_stage", "") or "").strip():
            item["narrative_stage"] = explicit_stage
        explicit_characters = _normalize_name_list(
            explicit_item.get("characters", [])
            if isinstance(explicit_item, dict) else []
        )
        if explicit_characters and not _normalize_name_list(item.get("characters", [])):
            item["characters"] = explicit_characters
        item["source_event_ids"] = []
        item["source"] = "explicit_chapter_constraint"
        merged.append(item)
    structured_summary = str(structured_plan.get("summary", "") or "").strip()
    ai_summary = str(ai_plan.get("summary", "") or "").strip()
    summary = structured_summary
    if ai_summary and ai_summary not in summary:
        summary = f"{summary}\n\nAI阶段摘要：\n{ai_summary}".strip()
    structured_stages = structured_plan.get("stages", [])
    structured_stages = structured_stages if isinstance(structured_stages, list) else []
    ai_stages = ai_plan.get("stages", [])
    ai_stages = ai_stages if isinstance(ai_stages, list) else []
    locally_recovered_indexes = {
        int(item.get("index", 0) or 0)
        for item in merged
        if isinstance(item, dict)
        and str(item.get("outline", "") or "").strip()
    }
    unresolved = {
        int(value)
        for value in (
            list(structured_plan.get("unresolved_chapters", []) or [])
            + list(ai_plan.get("unresolved_chapters", []) or [])
        )
        if str(value).strip().isdigit()
    }
    unresolved -= locally_recovered_indexes
    result = {
        "summary": summary,
        "chapters": merged,
        # The source parser is authoritative when it found explicit stage
        # ranges. Otherwise retain the AI's source-grounded stage response.
        "stages": deepcopy(structured_stages or ai_stages),
        "source": "local_framework_parser" if structured_chapters or structured_stages else str(ai_plan.get("source", "") or ""),
        "semantic_outline_mode": str(ai_plan.get("semantic_outline_mode", "") or ""),
        "semantic_outline_missing": list(ai_plan.get("semantic_outline_missing", []) or []),
        "source_text_preserved": bool(
            structured_plan.get("source_text_preserved")
            or ai_plan.get("source_text_preserved")
        ),
        "local_mapping_status": str(
            structured_plan.get("local_mapping_status")
            or ai_plan.get("local_mapping_status")
            or ""
        ).strip(),
        "unresolved_chapters": sorted(unresolved),
        "chapter_locations": deepcopy(
            structured_plan.get("chapter_locations")
            or ai_plan.get("chapter_locations")
            or []
        ),
    }
    if not result["chapters"] and not result["stages"]:
        return deepcopy(ai_plan)
    return result


def _write_docx_text(path, title, chapters, center_chapter_headings=False):
    if Document is None:
        raise RuntimeError("当前环境缺少 python-docx，无法导出 Word 文档。")
    doc = Document()
    title_para = doc.add_heading(str(title or "未命名小说"), 0)
    if center_chapter_headings and WD_ALIGN_PARAGRAPH is not None:
        title_para.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for index, chap in enumerate(chapters if isinstance(chapters, list) else [], 1):
        if not isinstance(chap, dict):
            continue
        text = str(chap.get("text", "") or "").strip()
        if not text:
            continue
        heading = str(chap.get("title", "") or f"第 {index} 章").strip()
        heading_para = doc.add_heading(heading, level=1)
        if center_chapter_headings and WD_ALIGN_PARAGRAPH is not None:
            heading_para.alignment = WD_ALIGN_PARAGRAPH.CENTER
        for para in text.splitlines():
            para = para.strip()
            if para:
                doc.add_paragraph(para)
    doc.save(path)


def _unique_keep_order(values, limit=80):
    seen = set()
    out = []
    for value in values:
        value = str(value or "").strip()
        if not value or value in seen:
            continue
        seen.add(value)
        out.append(value)
        if len(out) >= limit:
            break
    return out


def _extract_import_candidates(text):
    text = str(text or "")
    compact = re.sub(r"\s+", "", text)
    common_words = {
        "他们", "我们", "你们", "自己", "这个", "那个", "什么", "没有", "不是", "已经", "突然", "只是",
        "时候", "地方", "事情", "眼前", "身后", "面前", "声音", "所有", "一个", "一种",
    }
    names = []
    for match in re.findall(r"[\u4e00-\u9fff]{2,4}", compact):
        if match in common_words:
            continue
        if match.endswith(("说道", "看着", "知道", "觉得", "起来", "下去", "里面", "这里", "那里")):
            continue
        names.append(match)

    place_keywords = "府|宫|城|镇|村|山|宗|门|阁|楼|院|司|部|军|营|帮|派|国|朝|殿|寺|谷|湖|江|河"
    lore = []
    for match in re.findall(rf"[\u4e00-\u9fff]{{2,8}}(?:{place_keywords})", compact):
        lore.append(match)
    for match in re.findall(r"[\u4e00-\u9fff]{1,6}(?:令|符|剑|刀|玉|珠|书|卷|印|冠|甲|丹|药)", compact):
        lore.append(match)

    foreshadows = []
    for sentence in re.split(r"[。！？!?；;]\s*", text):
        s = sentence.strip()
        if not s:
            continue
        if any(k in s for k in ("秘密", "真相", "失踪", "旧案", "线索", "疑点", "隐藏", "身份", "遗物", "谜")):
            foreshadows.append(s[:60])

    character_candidates = []
    lore_candidates = [{"name": name, "type": "其他", "description": "文档导入候选"} for name in _unique_keep_order(lore, 40)]
    for name in _unique_keep_order(names, 40):
        char_item, lore_item = _prepare_character_candidate(
            {"name": name, "role": "", "goal": "", "secret": "", "personality": "", "voice": "", "notes": "文档导入候选"},
            default_notes="文档导入候选",
        )
        if char_item:
            character_candidates.append(char_item)
        elif lore_item:
            lore_candidates.append(lore_item)

    return {
        "characters": character_candidates,
        "lore": lore_candidates,
        "foreshadows": [
            {
                "name": item,
                "status": "未埋",
                "setup_chapter": "",
                "payoff_chapter": "",
                "description": "文档导入候选",
            }
            for item in _unique_keep_order(foreshadows, 40)
        ],
        "project_materials": {"bible": "", "world_rules": "", "timeline": "", "summary": ""},
    }


def _candidate_detail_text(kind, item):
    if not isinstance(item, dict):
        return ""
    if kind == "characters":
        lines = [
            f"姓名：{item.get('name', '')}",
            f"年龄：{item.get('age', '')}",
            f"性别：{item.get('gender', '')}",
            f"身份：{item.get('role', '')}",
            f"人物目标：{item.get('goal', '')}",
            f"隐藏秘密：{item.get('secret', '')}",
            f"人物性格/特点：{item.get('personality', '')}",
            f"语言风格：{item.get('voice', '')}",
            f"长期备注：{item.get('notes', '')}",
        ]
    elif kind == "lore":
        lines = [
            f"名称：{item.get('name', '')}",
            f"类型：{item.get('type', '')}",
            f"说明：{item.get('description', '')}",
        ]
    else:
        lines = [
            f"名称：{item.get('name', '')}",
            f"状态：{item.get('status', '')}",
            f"埋设章节：{item.get('setup_chapter', '')}",
            f"回收章节：{item.get('payoff_chapter', '')}",
            f"说明：{item.get('description', '')}",
        ]
    return "\n".join(str(x) for x in lines if str(x).strip())


def _append_candidate_note(description, label, value):
    description = str(description or "").strip()
    value = str(value or "").strip()
    if not value:
        return description
    line = f"{label}：{value}"
    if line in description.splitlines():
        return description
    return f"{description}\n{line}".strip() if description else line


def _candidate_field(item, *keys, default=""):
    item = item if isinstance(item, dict) else {}
    for key in keys:
        if key in item and str(item.get(key, "") or "").strip():
            return item.get(key)
    return default


def _candidate_group(data, *keys, default=None):
    data = data if isinstance(data, dict) else {}
    for key in keys:
        value = data.get(key)
        if value:
            return value
    return default


def _candidate_name(item):
    return str(_candidate_field(item, "name", "姓名", "名称", "名字", "伏笔名", "线索名", "标题") or "").strip()


_PROJECT_MATERIAL_ALIASES = {
    "bible": ("bible", "小说圣经", "圣经", "故事圣经", "作品圣经", "核心设定"),
    "world_rules": ("world_rules", "世界观", "规则", "世界规则", "设定规则", "世界观规则", "世界设定"),
    "timeline": ("timeline", "时间线", "时间顺序", "事件线", "剧情时间线"),
    "summary": ("summary", "摘要", "阶段摘要", "全局摘要", "故事摘要", "剧情摘要"),
}
_PROJECT_MATERIAL_KEYS = ("bible", "world_rules", "timeline", "summary")
_MANUAL_PROJECT_MATERIAL_KEYS = {"bible", "world_rules"}
_AUTO_PROJECT_MATERIAL_KEYS = ()


def _project_material_key(value):
    text = _compact_text(value).lower()
    if not text:
        return ""
    for key, aliases in _PROJECT_MATERIAL_ALIASES.items():
        for alias in aliases:
            alias_text = _compact_text(alias).lower()
            if text == alias_text or alias_text in text:
                return key
    return ""


_LORE_DESCRIPTION_PLACEHOLDERS = {"AI 分析候选", "文档导入候选"}
_CANDIDATE_INTERNAL_MARKER_RE = re.compile(
    r"^(?:(?:补充|新增|补充说明)\s*[：:]\s*)?"
    r"(?:A\s*I\s*分析\s*候选|文档导入候选)"
    r"(?:\s*[：:]\s*)?",
    flags=re.IGNORECASE,
)
_LOW_VALUE_DOSSIER_TEXTS = {
    "偏远地点暂不影响主线",
    "普通背景线索暂不影响主线",
    "暂不影响主线",
    "已处理",
    "已回收",
    "无需回收",
    "处理完毕",
}
_FORESHADOW_MERGE_TARGET_LABELS = ("合并目标", "合并到", "目标伏笔")
_FORESHADOW_TARGET_CODE_LABELS = ("命中编号", "伏笔编号", "目标编号", "target_code", "merge_target_code")


def _chapter_ref_lookup_key(value):
    text = str(value or "").strip()
    if not text:
        return ""
    text = text.splitlines()[0].strip()
    for _i in range(4):
        cleaned = re.sub(r"^(?:伏笔按章比对|章节|当前章节标题|来源)[：:]\s*", "", text).strip()
        if cleaned == text:
            break
        text = cleaned
    text = re.sub(r"^第\s*[一二两三四五六七八九十百千万零〇\d]+\s*章\s*[：:、.\-—]?\s*", "", text).strip()
    return _compact_text(text)


def _chapter_source_label_map(project):
    project = project if isinstance(project, dict) else {}
    chapters = project.get("chapters", [])
    chapters = chapters if isinstance(chapters, list) else []
    labels = {}
    for index, chapter in enumerate(chapters, 1):
        if not isinstance(chapter, dict):
            continue
        title = str(chapter.get("title", "") or "").strip()
        if not title:
            continue
        label = title if re.search(r"第\s*[一二两三四五六七八九十百千万零〇\d]+\s*章", title) else f"第{index}章：{title}"
        for key in {title, label, _chapter_ref_lookup_key(title), _chapter_ref_lookup_key(label)}:
            compact = _compact_text(key)
            if compact and compact not in labels:
                labels[compact] = label
    return labels


def _foreshadow_resolved_chapter_label(item, chapter_labels=None, fallback_value=""):
    item = item if isinstance(item, dict) else {}
    chapter_labels = chapter_labels if isinstance(chapter_labels, dict) else {}
    for key in (
        "_resolved_chapter_label",
        "payoff_chapter",
        "回收章节",
        "兑现章节",
        "揭晓章节",
        "setup_chapter",
        "埋设章节",
        "铺垫章节",
        "出现章节",
        "evidence",
        "依据章节",
        "章节依据",
        "chapter_title",
        "_source_label",
        "source_label",
    ):
        raw = str(item.get(key, "") or "").strip()
        if not raw:
            continue
        for line in raw.splitlines():
            label = _foreshadow_resolved_chapter_label_from_text(line, chapter_labels)
            if label:
                return label
    return _foreshadow_resolved_chapter_label_from_text(fallback_value, chapter_labels)


def _foreshadow_resolved_chapter_label_from_text(value, chapter_labels=None):
    text = str(value or "").strip()
    if not text:
        return ""
    text = text.splitlines()[0].strip()
    for _i in range(4):
        cleaned = re.sub(r"^(?:伏笔按章比对|章节|当前章节标题|来源)[：:]\s*", "", text).strip()
        if cleaned == text:
            break
        text = cleaned
    compact = _compact_text(text)
    lookup_key = _chapter_ref_lookup_key(text)
    for key in (compact, lookup_key):
        if key and key in (chapter_labels or {}):
            return chapter_labels[key]
    if re.search(r"第\s*[一二两三四五六七八九十百千万零〇\d]+\s*章", text):
        return text
    return ""


def _foreshadow_source_item(item, chapter_labels=None, fallback_value=""):
    item = item if isinstance(item, dict) else {}
    source = _foreshadow_resolved_chapter_label(item, chapter_labels, fallback_value)
    if not source:
        return item
    copy = dict(item)
    copy["_resolved_chapter_label"] = source
    return copy


def _foreshadow_chapter_field_source_item(item, field, value, chapter_labels=None):
    item = item if isinstance(item, dict) else {}
    value = _normalize_foreshadow_chapter_ref(value)
    source = ""
    if field in {"setup_chapter", "payoff_chapter"}:
        source = _foreshadow_resolved_chapter_label_from_text(value, chapter_labels)
    if not source:
        return item, str(value or "").strip()
    copy = dict(item)
    copy["_resolved_chapter_label"] = source
    return copy, source


def _foreshadow_chapter_update_text(field, value):
    value = str(value or "").strip()
    if not value:
        return ""
    label = "埋设章节" if field == "setup_chapter" else "回收章节" if field == "payoff_chapter" else ""
    if not label:
        return ""
    return f"{label}更新为：{value}"


def _is_low_value_dossier_text(value):
    compact = re.sub(r"[。！？!?；;，,、\s]+", "", str(value or ""))
    return bool(compact) and any(marker in compact for marker in _LOW_VALUE_DOSSIER_TEXTS)


def _foreshadow_candidate_target_names(item):
    item = item if isinstance(item, dict) else {}
    values = []
    for key in ("_merge_target", "merge_target", "合并目标", "合并到", "目标伏笔"):
        value = str(item.get(key, "") or "").strip()
        if value:
            values.append(value)
    label_pattern = "|".join(re.escape(label) for label in _FORESHADOW_MERGE_TARGET_LABELS)
    source = "\n".join(str(item.get(key, "") or "") for key in ("description", "notes"))
    for match in re.findall(rf"(?:{label_pattern})[：:]\s*([^\n。；;]+)", source):
        values.append(match)
    names = []
    for value in values:
        names.extend(_normalize_name_list(value))
    return _unique_keep_order(names, 12)


def _foreshadow_candidate_target_keys(item):
    return {
        _compact_text(name)
        for name in _foreshadow_candidate_target_names(item)
        if _compact_text(name)
    }


def _foreshadow_code_key(value):
    code = _normalize_foreshadow_code(value)
    return f"code:{code}" if code else ""


def _foreshadow_record_code_key(item):
    item = item if isinstance(item, dict) else {}
    return _foreshadow_code_key(item.get("code", "") or item.get("foreshadow_code", ""))


def _foreshadow_candidate_target_codes(item):
    item = item if isinstance(item, dict) else {}
    values = []
    for key in (
        "_target_code",
        "target_code",
        "merge_target_code",
        "foreshadow_code",
        "命中编号",
        "伏笔编号",
        "目标编号",
    ):
        value = str(item.get(key, "") or "").strip()
        if value:
            values.append(value)
    label_pattern = "|".join(re.escape(label) for label in _FORESHADOW_TARGET_CODE_LABELS)
    source = "\n".join(str(item.get(key, "") or "") for key in ("description", "notes"))
    for match in re.findall(rf"(?:{label_pattern})[：:]\s*([Ff]?\s*\d{{1,7}}|[Ff]\s*0*\d{{1,7}})", source):
        values.append(match)
    codes = []
    seen = set()
    for value in values:
        code = _normalize_foreshadow_code(value)
        if code and code not in seen:
            seen.add(code)
            codes.append(code)
    return codes[:8]


def _foreshadow_candidate_target_code_keys(item):
    return {
        _foreshadow_code_key(code)
        for code in _foreshadow_candidate_target_codes(item)
        if _foreshadow_code_key(code)
    }


def _foreshadow_candidate_identity_keys(item):
    item = item if isinstance(item, dict) else {}
    keys = _record_alias_keys(item, name_key="name")
    record_code_key = _foreshadow_record_code_key(item)
    if record_code_key:
        keys.add(record_code_key)
    target_code_keys = _foreshadow_candidate_target_code_keys(item)
    if target_code_keys:
        keys.update(target_code_keys)
    else:
        keys.update(_foreshadow_candidate_target_keys(item))
    return {key for key in keys if key}


def _foreshadow_review_action_text(item):
    item = item if isinstance(item, dict) else {}
    action = str(_candidate_field(item, "review_action", "体检建议", "处理建议", "建议动作", "action") or "").strip()
    if action:
        return action
    for key in ("description", "notes"):
        source = str(item.get(key, "") or "")
        for match in re.findall(r"(?:体检建议|处理建议|建议动作|action)[：:]\s*([^\n]+)", source):
            text = str(match or "").strip()
            if text:
                return text
    return ""


def _foreshadow_status_from_review_action(action):
    action = re.sub(r"\s+", "", str(action or ""))
    if not action:
        return ""
    if any(term in action for term in ("无需回收", "不必回收", "不用回收", "无须回收", "不需要回收", "无需追踪")):
        return "无需回收"
    if any(term in action for term in ("移出伏笔", "移除伏笔", "废弃", "弃用", "作废")):
        return "废弃"
    if any(term in action for term in ("已回收", "回收完成", "兑现完成")):
        return "已回收"
    return ""


def _foreshadow_candidate_is_terminal_review(item):
    item = item if isinstance(item, dict) else {}
    is_review_candidate = bool(
        _foreshadow_review_action_text(item)
        or _foreshadow_candidate_target_code_keys(item)
        or _foreshadow_candidate_target_keys(item)
    )
    if not is_review_candidate:
        return False
    status_text = str(item.get("status", "") or "").strip()
    status = _foreshadow_status_from_review_action(status_text) or (
        _infer_foreshadow_status({"status": status_text}, preserve_manual=False) if status_text else ""
    )
    if status in {"已回收", "无需回收", "废弃"}:
        return True
    return bool(_foreshadow_status_from_review_action(_foreshadow_review_action_text(item)))


def _foreshadow_terminal_review_description(value):
    lines = []
    for raw in str(value or "").splitlines():
        line = str(raw or "").strip()
        if not line:
            continue
        if re.match(r"^补充[：:]", line):
            break
        lines.append(line)
    cleaned = _dedupe_text_lines("\n".join(lines))
    return cleaned or _dedupe_text_lines(value)


def _foreshadow_review_order_from_text(value):
    text = str(value or "")
    if not text.strip():
        return 10 ** 9
    hits = []
    order = _story_order_from_text(text)
    if order != 10 ** 9:
        hits.append(order)
    label_pattern = r"(?:章节|章|集|回|场)\s*[：:\-]?\s*(?:第\s*)?([一二两三四五六七八九十百千万零〇\d]+)"
    for match in re.finditer(label_pattern, text, flags=re.IGNORECASE):
        raw = str(match.group(1) or "").strip()
        if not raw:
            continue
        order = _story_order_from_text(f"第{raw}章")
        if order != 10 ** 9:
            hits.append(order)
    return min(hits) if hits else 10 ** 9


def _foreshadow_terminal_review_order(item):
    item = item if isinstance(item, dict) else {}

    def first_known_order(values):
        hits = []
        for value in values:
            order = _foreshadow_review_order_from_text(value)
            if order != 10 ** 9:
                hits.append(order)
        return min(hits) if hits else 10 ** 9

    high_confidence = []
    for key in ("payoff_chapter", "回收章节", "兑现章节", "揭晓章节", "payoff", "evidence", "依据章节", "章节依据", "证据"):
        high_confidence.append(item.get(key, ""))
    for key in ("description", "notes"):
        source = str(item.get(key, "") or "")
        for match in re.findall(r"(?:章节依据|依据章节|证据|evidence)[：:]\s*([^\n]+)", source, flags=re.IGNORECASE):
            high_confidence.append(match)
    order = first_known_order(high_confidence)
    if order != 10 ** 9:
        return order

    medium_confidence = []
    for key in ("review_reason", "判断依据", "reason", "_source_label", "source_label"):
        medium_confidence.append(item.get(key, ""))
    for key in ("description", "notes"):
        source = str(item.get(key, "") or "")
        for match in re.findall(r"(?:判断依据|reason)[：:]\s*([^\n]+)", source, flags=re.IGNORECASE):
            medium_confidence.append(match)
    order = first_known_order(medium_confidence)
    if order != 10 ** 9:
        return order

    return first_known_order((item.get("description", ""), item.get("notes", "")))


def _foreshadow_terminal_review_should_replace(existing, incoming):
    if not (_foreshadow_candidate_is_terminal_review(existing) and _foreshadow_candidate_is_terminal_review(incoming)):
        return False
    return _foreshadow_terminal_review_order(incoming) < _foreshadow_terminal_review_order(existing)


def _lore_description_core(value):
    text = str(value or "").strip()
    previous = None
    while previous != text:
        previous = text
        text = re.sub(r"^(?:补充|新增|补充说明)[：:]\s*", "", text).strip()
    return text


def _strip_internal_candidate_markers(value):
    """Remove internal empty-candidate labels without removing real notes."""
    kept = []
    for raw in str(value or "").splitlines():
        line = str(raw or "").strip()
        if not line:
            continue
        for _ in range(2):
            compact = _compact_text(line)
            if compact in {"AI分析候选", "文档导入候选"}:
                line = ""
                break
            cleaned = _CANDIDATE_INTERNAL_MARKER_RE.sub("", line, count=1).strip()
            if cleaned == line:
                break
            line = cleaned
        if line:
            kept.append(line)
    return _dedupe_text_lines("\n".join(kept))


def _stable_lore_description_delta(value):
    kept = []
    placeholder_keys = {_compact_text(item) for item in _LORE_DESCRIPTION_PLACEHOLDERS}
    for raw in str(value or "").splitlines():
        core = _lore_description_core(raw)
        if not core or _compact_text(core) in placeholder_keys:
            continue
        kept.append(str(raw or "").strip())
    return _dedupe_text_lines("\n".join(kept))


def _normalize_ai_candidates(data):
    data = data if isinstance(data, dict) else {}
    out = {"characters": [], "lore": [], "foreshadows": [], "project_materials": {}}

    def merge_source_labels(existing, incoming):
        labels = []
        seen = set()
        for value in (existing, incoming):
            for line in str(value or "").splitlines():
                line = line.strip()
                if not line or line in seen:
                    continue
                seen.add(line)
                labels.append(line)
        return "\n".join(labels)

    def source_label_from_item(item):
        item = item if isinstance(item, dict) else {}
        return str(item.get("_source_label", "") or item.get("source_label", "") or "").strip()

    def attach_candidate_metadata(target, source):
        if not isinstance(target, dict):
            return target
        source_label = source_label_from_item(source)
        if source_label:
            target["_source_label"] = merge_source_labels(target.get("_source_label", ""), source_label)
        return target

    def merge_candidate_text(existing, incoming, append=False):
        old = _strip_internal_candidate_markers(existing)
        new = _strip_internal_candidate_markers(incoming)
        if append:
            cleaned_old = _dedupe_text_lines(old)
            if not new:
                return cleaned_old
            if not cleaned_old or cleaned_old in {"AI 分析候选", "文档导入候选"}:
                return _dedupe_text_lines(new)
            merged, _did_change = _merge_text_lines_without_duplicates(cleaned_old, new)
            return merged
        if not new:
            return old
        if not old or old in {"AI 分析候选", "文档导入候选"}:
            return new
        if new == old or new in old:
            return old
        if old in new:
            return new
        return old

    def merge_into_group(group_key, item):
        if not isinstance(item, dict):
            return
        item = dict(item)
        if group_key == "characters":
            item["notes"] = _strip_internal_candidate_markers(item.get("notes", ""))
        if group_key == "lore":
            item["description"] = _stable_lore_description_delta(item.get("description", ""))
        elif group_key == "foreshadows":
            item["description"] = _strip_internal_candidate_markers(item.get("description", ""))
        name = str(item.get("name", "") or "").strip()
        if not name:
            return
        target = out[group_key]
        def merge_keys(value):
            keys = _record_alias_keys(value, name_key="name")
            if group_key == "characters":
                keys.add(_character_merge_key(value))
            elif group_key == "foreshadows":
                keys = _foreshadow_candidate_identity_keys(value)
            return {key for key in keys if key}

        if group_key == "foreshadows" and _foreshadow_candidate_is_terminal_review(item):
            item = dict(item)
            item["description"] = _foreshadow_terminal_review_description(item.get("description", ""))
        item_keys = merge_keys(item)
        existing = None
        for candidate in target:
            if merge_keys(candidate) & item_keys:
                existing = candidate
                break
        if existing is None:
            attach_candidate_metadata(item, item)
            target.append(item)
            return
        if group_key == "foreshadows" and _foreshadow_candidate_is_terminal_review(existing):
            if _foreshadow_terminal_review_should_replace(existing, item):
                replacement = deepcopy(item)
                existing.clear()
                existing.update(replacement)
            return
        incoming_terminal = group_key == "foreshadows" and _foreshadow_candidate_is_terminal_review(item)
        if group_key == "characters" and name != str(existing.get("name", "") or "").strip():
            existing_name = str(existing.get("name", "") or "").strip()
            if existing_name:
                existing["notes"] = merge_candidate_text(existing.get("notes", ""), f"别称：{existing_name}", append=True)
            if _character_merge_key(item) == name:
                existing["name"] = name
            else:
                existing["notes"] = merge_candidate_text(existing.get("notes", ""), f"别称：{name}", append=True)
        elif group_key in {"lore", "foreshadows"} and name != str(existing.get("name", "") or "").strip():
            if not (
                group_key == "foreshadows"
                and (_foreshadow_candidate_target_keys(item) or _foreshadow_candidate_target_code_keys(item))
            ):
                existing["description"] = merge_candidate_text(existing.get("description", ""), f"别称：{name}", append=True)
        for field, value in item.items():
            if field == "name":
                continue
            if group_key == "characters" and field in {"age", "gender"} and str(existing.get(field, "") or "").strip():
                continue
            if group_key == "foreshadows" and field == "status":
                if item.get("_status_explicit"):
                    existing["status"] = _merge_foreshadow_status(existing.get("status", ""), value)
                continue
            if field in {"_source_label", "source_label"}:
                existing["_source_label"] = merge_source_labels(existing.get("_source_label", ""), value)
                continue
            if field == "_status_explicit":
                if value:
                    existing["_status_explicit"] = True
                continue
            if group_key == "lore" and field == "description":
                value = _stable_lore_description_delta(value)
            if incoming_terminal and field == "description":
                cleaned = _foreshadow_terminal_review_description(value)
                if cleaned and cleaned != str(existing.get(field, "") or "").strip():
                    existing[field] = cleaned
                continue
            existing[field] = merge_candidate_text(
                existing.get(field, ""),
                value,
                append=field in {"notes", "description"},
            )

    def valid_items(key, *aliases):
        items = _candidate_group(data, key, *aliases, default=[])
        for item in items if isinstance(items, list) else []:
            name = _candidate_name(item)
            if isinstance(item, dict) and name:
                yield item, name

    for item, name in valid_items("characters", "人物", "人物卡", "角色", "角色列表", "character_candidates"):
        normalized_item = {
            "name": name,
            "age": str(_candidate_field(item, "age", "apparent_age", "public_age", "外显年龄", "年龄") or ""),
            "gender": str(_candidate_field(item, "gender", "性别") or ""),
            "role": str(_candidate_field(item, "role", "身份", "角色定位", "人物身份", "定位") or ""),
            "goal": str(_candidate_field(item, "goal", "目标", "人物目标", "动机", "诉求") or ""),
            "secret": str(_candidate_field(item, "secret", "秘密", "隐藏秘密", "隐情") or ""),
            "personality": str(_candidate_field(item, "personality", "traits", "人物性格", "人物特点", "性格特点", "人物性格/特点") or ""),
            "voice": str(_candidate_field(item, "voice", "语言风格", "说话风格", "口吻") or ""),
            "notes": str(_candidate_field(item, "notes", "备注", "说明", "关系变化", "人物关系", "description") or ""),
        }
        char_item, lore_item = _prepare_character_candidate(normalized_item, default_notes="")
        if char_item:
            attach_candidate_metadata(char_item, item)
            merge_into_group("characters", char_item)
        elif lore_item:
            attach_candidate_metadata(lore_item, item)
            merge_into_group("lore", lore_item)
    for item, name in valid_items("lore", "设定", "设定库", "世界观设定", "资料设定", "settings"):
        normalized_item = {
            "name": name,
            "type": str(_candidate_field(item, "type", "类型", "类别", "设定类型") or "其他"),
            "description": str(_candidate_field(item, "description", "说明", "描述", "设定说明", "备注", "规则") or ""),
        }
        attach_candidate_metadata(normalized_item, item)
        merge_into_group("lore", normalized_item)
    for item, name in valid_items("foreshadows", "伏笔", "伏笔线索", "线索", "悬念", "clues"):
        raw_status = str(_candidate_field(item, "status", "状态", "伏笔状态", "建议状态", "suggested_status") or "").strip()
        review_action = str(_candidate_field(item, "review_action", "体检建议", "处理建议", "建议动作", "action") or "").strip()
        action_status = _foreshadow_status_from_review_action(raw_status) or _foreshadow_status_from_review_action(
            review_action or _foreshadow_review_action_text(item)
        )
        normalized_status = raw_status or action_status
        review_reason = str(_candidate_field(item, "review_reason", "reason", "理由", "判断依据", "原因") or "").strip()
        merge_target = str(_candidate_field(item, "merge_target", "合并到", "合并目标", "目标伏笔") or "").strip()
        merge_target_code = str(_candidate_field(
            item,
            "target_code",
            "_target_code",
            "merge_target_code",
            "foreshadow_code",
            "命中编号",
            "伏笔编号",
            "目标编号",
        ) or "").strip()
        evidence = str(_candidate_field(item, "evidence", "依据章节", "证据", "章节依据", "证据章节") or "").strip()
        description = str(_candidate_field(item, "description", "说明", "描述", "伏笔说明", "备注") or "")
        for label, value in (
            ("体检建议", review_action),
            ("合并目标", merge_target),
            ("命中编号", _normalize_foreshadow_code(merge_target_code)),
            ("判断依据", review_reason),
            ("章节依据", evidence),
        ):
            description = _append_candidate_note(description, label, value)
        normalized = {
            "name": name,
            "status": normalized_status,
            "setup_chapter": _normalize_foreshadow_chapter_ref(
                _candidate_field(item, "setup_chapter", "埋设章节", "铺垫章节", "出现章节", "setup")
            ),
            "payoff_chapter": _normalize_foreshadow_chapter_ref(
                _candidate_field(item, "payoff_chapter", "回收章节", "兑现章节", "揭晓章节", "payoff")
            ),
            "description": description,
        }
        source_code = _normalize_foreshadow_code(item.get("code", ""))
        if source_code:
            normalized["code"] = source_code
        if merge_target:
            normalized["_merge_target"] = merge_target
        if merge_target_code:
            normalized["_target_code"] = _normalize_foreshadow_code(merge_target_code)
        normalized["_status_explicit"] = bool(normalized_status)
        if normalized_status:
            normalized["status"] = action_status or _infer_foreshadow_status(normalized, preserve_manual=False)
        attach_candidate_metadata(normalized, item)
        merge_into_group("foreshadows", normalized)
    materials = _candidate_group(data, "project_materials", "项目资料", "资料草案", "项目材料", "全局资料", default={})
    material_sources = []
    if isinstance(materials, dict):
        material_sources.append(materials)
    elif isinstance(materials, list):
        for item in materials:
            if not isinstance(item, dict):
                continue
            material_key = _project_material_key(
                _candidate_field(item, "key", "type", "类型", "字段", "名称", "标题", "category")
            )
            if not material_key:
                material_key = _project_material_key(
                    " ".join(str(k) for k in item.keys())
                )
            if not material_key:
                continue
            value = _candidate_field(item, "content", "内容", "text", "正文", "value", "说明", "description")
            if value:
                material_sources.append({material_key: value})
    material_sources.append(data)
    for source in material_sources:
        if isinstance(source, dict):
            for key in _PROJECT_MATERIAL_KEYS:
                out["project_materials"][key] = merge_candidate_text(
                    out["project_materials"].get(key, ""),
                    str(_candidate_field(source, *_PROJECT_MATERIAL_ALIASES[key]) or "").strip(),
                    append=True,
                )
    return out


def _apply_import_candidates(project, candidates, checked):
    project = project if isinstance(project, dict) else {}
    _ensure_foreshadow_codes(project)
    candidates = candidates if isinstance(candidates, dict) else {}
    checked = checked if isinstance(checked, dict) else {}
    result = {
        "added": {"characters": 0, "lore": 0, "foreshadows": 0},
        "merged": {"characters": 0, "lore": 0, "foreshadows": 0},
        "materials": {"bible": False, "world_rules": False, "timeline": False, "summary": False},
        "removed_candidates": 0,
    }

    chars = project.setdefault("characters", [])
    lore = project.setdefault("lore", [])
    foreshadows = project.setdefault("foreshadow_items", [])
    chapter_labels = _chapter_source_label_map(project)

    def useful(value):
        return bool(_strip_internal_candidate_markers(value))

    def merge_text(existing, incoming, append=False):
        raw_old = str(existing or "").strip()
        old = _strip_internal_candidate_markers(raw_old)
        new = _strip_internal_candidate_markers(incoming)
        if append:
            cleaned_old = _dedupe_text_lines(old)
            if not useful(new):
                return cleaned_old, cleaned_old != raw_old
            if not cleaned_old or cleaned_old in {"AI 分析候选", "文档导入候选"}:
                cleaned_new = _dedupe_text_lines(new)
                return cleaned_new, cleaned_new != old
            merged, did_change = _merge_text_lines_without_duplicates(cleaned_old, new)
            return merged, did_change or merged != raw_old
        if not useful(new):
            return old, old != raw_old
        if not old or old in {"AI 分析候选", "文档导入候选"}:
            return new, new != raw_old
        if new == old or new in old:
            return old, False
        if append and old not in new:
            return f"{old}\n补充：{new}", True
        if len(new) > len(old) * 1.4 and old in new:
            return new, True
        return old, False

    def merge_item(key, target_item, incoming, fields, append_fields=()):
        changed = False
        for field in fields:
            incoming_value = incoming.get(field, "") if isinstance(incoming, dict) else ""
            incoming_source = incoming
            if key == "characters" and field in {"age", "gender"}:
                if str(target_item.get(field, "") or "").strip():
                    continue
            if key == "foreshadows":
                if field in {"setup_chapter", "payoff_chapter"}:
                    incoming_source, incoming_value = _foreshadow_chapter_field_source_item(
                        incoming,
                        field,
                        incoming_value,
                        chapter_labels,
                    )
                else:
                    incoming_source = _foreshadow_source_item(incoming, chapter_labels, incoming_value)
            if key == "foreshadows" and field == "status":
                if not incoming.get("_status_explicit"):
                    continue
                incoming_value = _merge_foreshadow_status(target_item.get(field, ""), incoming_value)
                if incoming_value != str(target_item.get(field, "") or "").strip():
                    target_item[field] = incoming_value
                    changed = True
                continue
            if key == "lore" and field == "description":
                incoming_value = _stable_lore_description_delta(incoming_value)
            if key == "foreshadows" and field == "description" and field in append_fields:
                existing_description = _strip_internal_candidate_markers(
                    target_item.get(field, "")
                )
                incoming_value = _strip_internal_candidate_markers(incoming_value)
                merged, did_change = _merge_foreshadow_description_without_bloat(
                    existing_description,
                    incoming_value,
                    incoming_source,
                )
            else:
                merged, did_change = merge_text(
                    target_item.get(field, ""),
                    incoming_value,
                    append=field in append_fields,
                )
            if did_change:
                target_item[field] = merged
                changed = True
                if key == "foreshadows" and field in {"setup_chapter", "payoff_chapter"}:
                    update_text = _foreshadow_chapter_update_text(field, merged)
                    if update_text:
                        merged_desc, desc_changed = _merge_foreshadow_description_without_bloat(
                            target_item.get("description", ""),
                            update_text,
                            incoming_source,
                        )
                        if desc_changed:
                            target_item["description"] = merged_desc
                            changed = True
        return changed

    def replace_linked_character(old_name, new_name):
        old_name = str(old_name or "").strip()
        new_name = str(new_name or "").strip()
        if not old_name or not new_name or old_name == new_name:
            return
        for chap in project.get("chapters", []) if isinstance(project.get("chapters", []), list) else []:
            if not isinstance(chap, dict) or not isinstance(chap.get("linked_characters"), list):
                continue
            linked = []
            seen = set()
            changed = False
            for value in chap.get("linked_characters", []):
                text = str(value or "").strip()
                if text == old_name:
                    text = new_name
                    changed = True
                if text and text not in seen:
                    seen.add(text)
                    linked.append(text)
            if changed:
                chap["linked_characters"] = linked

    def merge_key(key, item):
        if key == "characters":
            return _character_merge_key(item)
        return str(item.get("name", "") if isinstance(item, dict) else "").strip()

    def merge_keys(key, item):
        if not isinstance(item, dict):
            return set()
        keys = _record_alias_keys(item, name_key="name")
        if key == "characters":
            keys.add(_character_merge_key(item))
        elif key == "foreshadows":
            keys = _foreshadow_candidate_identity_keys(item)
        return {value for value in keys if value}

    def project_record_from_candidate(item):
        data = deepcopy(item)
        if isinstance(data, dict):
            for field in list(data.keys()):
                if str(field).startswith("_") or field in {"source_label"}:
                    data.pop(field, None)
        return data

    def append_foreshadow_review_note(target_item, incoming, target_code, old_name, old_status):
        target_item = target_item if isinstance(target_item, dict) else {}
        incoming = incoming if isinstance(incoming, dict) else {}
        code = _normalize_foreshadow_code(target_code) or _normalize_foreshadow_code(target_item.get("code", ""))
        title = str(old_name or target_item.get("name", "") or incoming.get("name", "") or "").strip()
        suggested_status = str(incoming.get("status", "") or target_item.get("status", "") or "").strip()
        description_source = incoming.get("description", "")
        if _foreshadow_candidate_is_terminal_review(incoming):
            description_source = _foreshadow_terminal_review_description(description_source)
        description = _dedupe_text_lines(description_source)
        lines = []
        if code:
            lines.append(f"命中编号：{code}")
        if title:
            lines.append(f"原伏笔标题：{title}")
        if suggested_status:
            lines.append(f"建议状态：{suggested_status}")
        if description:
            lines.append(f"建议说明：{description}")
        if old_status:
            lines.append(f"原状态：{old_status}")
        note = "\n".join(lines).strip()
        if not note:
            return False
        existing = str(target_item.get("notes", "") or "").strip()
        if note in existing:
            return False
        target_item["notes"] = f"{existing}\n\n{note}".strip() if existing else note
        return True

    def is_closed_foreshadow_status(value):
        status = _infer_foreshadow_status({"status": value}, preserve_manual=False) if str(value or "").strip() else ""
        return status in {"已回收", "无需回收", "废弃"}

    skipped_candidate_indexes = {}

    def apply_group(key, target, fields, append_fields=(), status_infer=None):
        existing = {}
        existing_aliases = {}
        duplicates = []
        merged_count = 0
        for x in target:
            if not isinstance(x, dict) or not str(x.get("name", "") or "").strip():
                continue
            if key == "characters":
                old_name, new_name = _canonicalize_character_record(x)
                replace_linked_character(old_name, new_name)
            item_key = merge_key(key, x)
            if not item_key:
                continue
            alias_keys = merge_keys(key, x) or {item_key}
            existing_item = None
            for alias_key in alias_keys:
                existing_item = existing_aliases.get(alias_key)
                if existing_item is not None:
                    break
            if existing_item is not None:
                alias_changed = False
                name = str(x.get("name", "") or "").strip()
                existing_name = str(existing_item.get("name", "") or "").strip()
                if name and name != existing_name:
                    if key == "characters":
                        existing_item["notes"], alias_changed = merge_text(
                            existing_item.get("notes", ""),
                            f"别称：{name}",
                            append=True,
                        )
                    elif key in {"lore", "foreshadows"}:
                        existing_item["description"], alias_changed = merge_text(
                            existing_item.get("description", ""),
                            f"别称：{name}",
                            append=True,
                        )
                if merge_item(key, existing_item, x, fields, append_fields):
                    merged_count += 1
                elif alias_changed:
                    merged_count += 1
                for alias_key in alias_keys:
                    existing_aliases[alias_key] = existing_item
                duplicates.append(x)
            else:
                existing[item_key] = x
                for alias_key in alias_keys:
                    existing_aliases[alias_key] = x
        for duplicate in duplicates:
            if duplicate in target:
                target.remove(duplicate)
        items = candidates.get(key, [])
        added_count = 0
        skipped_indexes = set()
        for i in checked.get(key, []):
            if i < 0 or i >= len(items):
                continue
            item = items[i]
            name = str(item.get("name", "") if isinstance(item, dict) else "").strip()
            if not name:
                continue
            item_key = merge_key(key, item)
            alias_keys = merge_keys(key, item) or {item_key}
            target_code_keys = _foreshadow_candidate_target_code_keys(item) if key == "foreshadows" else set()
            target_keys = set() if target_code_keys else (_foreshadow_candidate_target_keys(item) if key == "foreshadows" else set())
            existing_item = None
            matched_by_target = False
            matched_by_code = False
            search_keys = list(target_code_keys) + list(target_keys) + [
                value for value in alias_keys if value not in target_keys and value not in target_code_keys
            ]
            for alias_key in search_keys:
                existing_item = existing_aliases.get(alias_key)
                if existing_item is not None:
                    matched_by_target = alias_key in target_keys
                    matched_by_code = alias_key in target_code_keys
                    break
            if existing_item is not None:
                old_name = str(existing_item.get("name", "") or "").strip()
                old_status = str(existing_item.get("status", "") or "").strip()
                is_targeted_foreshadow_review = key == "foreshadows" and (matched_by_target or matched_by_code)
                if is_targeted_foreshadow_review and is_closed_foreshadow_status(old_status):
                    continue
                if name != str(existing_item.get("name", "") or "").strip():
                    if key == "characters":
                        existing_item["notes"], alias_changed = merge_text(
                            existing_item.get("notes", ""),
                            f"别称：{name}",
                            append=True,
                        )
                    elif key in {"lore", "foreshadows"}:
                        if is_targeted_foreshadow_review:
                            alias_changed = False
                        else:
                            existing_item["description"], alias_changed = merge_text(
                                existing_item.get("description", ""),
                                f"别称：{name}",
                                append=True,
                            )
                    else:
                        alias_changed = False
                else:
                    alias_changed = False
                merge_fields = ("status",) if is_targeted_foreshadow_review else fields
                merge_append_fields = () if is_targeted_foreshadow_review else append_fields
                changed = merge_item(key, existing_item, item, merge_fields, merge_append_fields) or alias_changed
                if (
                    is_targeted_foreshadow_review
                    and item.get("_status_explicit")
                    and old_status != str(existing_item.get("status", "") or "").strip()
                ):
                    note_changed = append_foreshadow_review_note(
                        existing_item,
                        item,
                        item.get("_target_code") or next(iter(target_code_keys), ""),
                        old_name,
                        old_status,
                    )
                    changed = changed or note_changed
                if changed:
                    merged_count += 1
                continue
            if key == "foreshadows" and (target_keys or target_code_keys):
                skipped_indexes.add(i)
                continue
            data = project_record_from_candidate(item)
            if key == "lore":
                data["description"] = _stable_lore_description_delta(data.get("description", ""))
            data.setdefault("id", uuid.uuid4().hex)
            if status_infer is not None:
                data["status"] = status_infer(data)
            target.append(data)
            existing[item_key] = data
            for alias_key in merge_keys(key, data) or {item_key}:
                existing_aliases[alias_key] = data
            added_count += 1
        if skipped_indexes:
            result.setdefault("skipped", {}).setdefault(key, 0)
            result["skipped"][key] += len(skipped_indexes)
            skipped_candidate_indexes.setdefault(key, set()).update(skipped_indexes)
        return added_count, merged_count

    result["added"]["characters"], result["merged"]["characters"] = apply_group(
        "characters",
        chars,
        ("age", "gender", "role", "goal", "secret", "personality", "voice", "notes"),
        append_fields=("notes",),
    )
    result["added"]["lore"], result["merged"]["lore"] = apply_group(
        "lore",
        lore,
        ("type", "description"),
        append_fields=("description",),
    )
    result["added"]["foreshadows"], result["merged"]["foreshadows"] = apply_group(
        "foreshadows",
        foreshadows,
        ("status", "setup_chapter", "payoff_chapter", "description"),
        append_fields=("description",),
        status_infer=lambda item: _infer_foreshadow_status(item, preserve_manual=False),
    )

    materials = candidates.get("project_materials", {})
    if isinstance(materials, dict):
        material_keys = _PROJECT_MATERIAL_KEYS
        selected = checked.get("project_materials", None)
        if isinstance(selected, list):
            selected_keys = set()
            for item in selected:
                if isinstance(item, int) and 0 <= item < len(material_keys):
                    selected_keys.add(material_keys[item])
                elif str(item) in material_keys:
                    selected_keys.add(str(item))
        else:
            selected_keys = set(_AUTO_PROJECT_MATERIAL_KEYS)
        for key in material_keys:
            if key not in selected_keys:
                continue
            merged, did_change = merge_text(project.get(key, ""), materials.get(key, ""), append=True)
            if did_change:
                project[key] = merged
                result["materials"][key] = True
                materials[key] = ""

    for key, indexes in checked.items():
        if key == "project_materials":
            continue
        skipped_indexes = skipped_candidate_indexes.get(key, set())
        items = candidates.get(key, [])
        for i in sorted(indexes, reverse=True):
            if i in skipped_indexes:
                continue
            if 0 <= i < len(items):
                del items[i]
                result["removed_candidates"] += 1
    return result


def _candidate_dossier_detail_score(item, fields):
    item = item if isinstance(item, dict) else {}
    score = 0
    for field, weight in fields:
        value = str(item.get(field, "") or "").strip()
        if not value:
            continue
        compact = _compact_text(value)
        if compact in {"AI分析候选", "文档导入候选", "后续处理", "待后续处理", "待补充", "待定"}:
            continue
        score += weight + min(60, len(compact) // 4)
    return score


def _rank_candidate_dossier_characters(project):
    project = project if isinstance(project, dict) else {}
    characters = project.get("characters", [])
    characters = characters if isinstance(characters, list) else []
    activity = _character_activity_stats(project)
    ranked = []
    for index, item in enumerate(characters):
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "") or "").strip()
        if not name:
            continue
        stat = activity.get(name, {})
        count = int(stat.get("chapters", 0) or 0)
        detail_score = _candidate_dossier_detail_score(
            item,
            (
                ("role", 160),
                ("goal", 120),
                ("secret", 120),
                ("personality", 100),
                ("voice", 80),
                ("age", 60),
                ("gender", 50),
                ("notes", 50),
            ),
        )
        if count <= 0 and detail_score <= 0:
            continue
        score = count * 1000 + detail_score
        ranked.append((-score, -count, index, item))
    ranked.sort()
    return [item for _score, _count, _index, item in ranked]


def _rank_candidate_dossier_lore(project):
    project = project if isinstance(project, dict) else {}
    lore_items = project.get("lore", [])
    lore_items = lore_items if isinstance(lore_items, list) else []
    activity = _lore_activity_stats(project)
    ranked = []
    for index, item in enumerate(lore_items):
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "") or "").strip()
        if not name:
            continue
        stat = activity.get(name, {})
        count = int(stat.get("chapters", 0) or 0)
        stable_desc = _stable_lore_description_delta(item.get("description", ""))
        detail_score = _candidate_dossier_detail_score(
            {"type": item.get("type", ""), "description": stable_desc},
            (("type", 80), ("description", 180)),
        )
        if count <= 0 and (not stable_desc or _is_low_value_dossier_text(stable_desc)):
            continue
        score = count * 1000 + detail_score
        ranked.append((-score, -count, index, item))
    ranked.sort()
    return [item for _score, _count, _index, item in ranked]


def _rank_candidate_dossier_foreshadows(project):
    project = project if isinstance(project, dict) else {}
    items = project.get("foreshadow_items", [])
    items = items if isinstance(items, list) else []
    ranked = []
    status_weight = {"已埋": 5000, "未埋": 4500, "其他": 2400, "已回收": 900, "无需回收": 120, "废弃": 0}
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "") or "").strip()
        if not name:
            continue
        status = _infer_foreshadow_status(item)
        score = status_weight.get(status, status_weight["其他"])
        if str(item.get("setup_chapter", "") or "").strip():
            score += 420
        if str(item.get("payoff_chapter", "") or "").strip():
            score += 360 if status in {"未埋", "已埋"} else 180
        score += _candidate_dossier_detail_score(item, (("description", 220),))
        desc_text = _compact_text(item.get("description", ""))
        if desc_text in {"AI分析候选", "文档导入候选", "后续处理", "待后续处理", "待回收"}:
            score -= 500
        if status in {"已回收", "无需回收", "废弃"} and _is_low_value_dossier_text(desc_text):
            continue
        ranked.append((-score, index if status in {"未埋", "已埋"} else -index, item))
    ranked.sort()
    return [item for _score, _tie_index, item in ranked]


def _candidate_analysis_dossier_text(project):
    project = _project_without_private_notes(project)
    _ensure_foreshadow_codes(project)
    context_parts = []
    meta = project.get("meta", {}) if isinstance(project.get("meta"), dict) else {}
    meta_lines = []
    for label, key in (("书名", "title"), ("类型", "genre"), ("风格", "style"), ("故事核心", "premise")):
        value = str(meta.get(key, "") or "").strip()
        if value:
            meta_lines.append(f"{label}：{value}")
    if meta_lines:
        context_parts.append("项目基础：\n" + "\n".join(meta_lines))
    for label, key in (
        ("小说圣经", "bible"),
        ("世界观/规则", "world_rules"),
        ("时间线", "timeline"),
        ("阶段摘要", "summary"),
    ):
        value = _dedupe_text_lines(project.get(key, ""))
        if value:
            context_parts.append(f"{label}：\n{value}")
    character_lines = []
    for item in _rank_candidate_dossier_characters(project):
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "") or "").strip()
        if not name:
            continue
        detail = "｜".join(
            f"{label}：{str(item.get(key, '') or '').strip()}"
            for label, key in (
                ("外显年龄", "age"),
                ("性别", "gender"),
                ("身份", "role"),
                ("目标", "goal"),
                ("秘密", "secret"),
                ("性格/特点", "personality"),
                ("语言风格", "voice"),
            )
            if str(item.get(key, "") or "").strip()
        )
        notes = _stable_character_notes_context(item.get("notes", ""))
        if notes:
            detail = f"{detail}｜已有长期备注：{notes}" if detail else f"已有长期备注：{notes}"
        character_lines.append(f"- {name}｜{detail}" if detail else f"- {name}")
    if character_lines:
        context_parts.append(
            "已有主要人物（同名/别称请合并，不要重复新增）：\n"
            + "\n".join(character_lines)
        )
    lore_lines = []
    for item in _rank_candidate_dossier_lore(project):
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "") or "").strip()
        if not name:
            continue
        typ = str(item.get("type", "") or "其他").strip()
        desc = _stable_lore_description_delta(item.get("description", ""))
        lore_lines.append(f"- {name}｜{typ}｜{desc}" if desc else f"- {name}｜{typ}")
    if lore_lines:
        context_parts.append(
            "已有设定库（同名/别称请合并，不要重复新增）：\n"
            + "\n".join(lore_lines)
        )
    foreshadow_lines = []
    for item in _rank_candidate_dossier_foreshadows(project):
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "") or "").strip()
        if not name:
            continue
        code = _normalize_foreshadow_code(item.get("code", ""))
        head = f"{code}｜{name}" if code else name
        status = str(item.get("status", "") or "").strip()
        route = " -> ".join(
            str(item.get(key, "") or "").strip()
            for key in ("setup_chapter", "payoff_chapter")
            if str(item.get(key, "") or "").strip()
        )
        route = f"｜{route}" if route else ""
        desc = _stable_foreshadow_description_context(item.get("description", ""))
        tail = f"｜{desc}" if desc else ""
        foreshadow_lines.append(f"- {head}｜{status}{route}{tail}")
    if foreshadow_lines:
        context_parts.append(
            "已有伏笔（继续补充状态/章节，不要重复新增）：\n"
            + "\n".join(foreshadow_lines)
        )
    if not context_parts:
        return ""
    return "【已有项目档案】\n" + "\n\n".join(context_parts)


def _candidate_analysis_text(project, last_import_text="", chapter_ids=None, include_dossier=True):
    text = str(last_import_text or "").strip()
    if text and chapter_ids is None:
        return text
    project = _project_without_private_notes(project)
    parts = []
    if include_dossier:
        dossier = _candidate_analysis_dossier_text(project)
        if dossier:
            parts.append(dossier)
    chapters = project.get("chapters", [])
    ids = {str(x) for x in chapter_ids} if chapter_ids is not None else None
    for chap in chapters if isinstance(chapters, list) else []:
        if not isinstance(chap, dict):
            continue
        if ids is not None and str(chap.get("id", "") or "") not in ids:
            continue
        text_body = str(chap.get("text", "") or "").strip()
        if not text_body:
            continue
        parts.append(str(chap.get("title", "") or ""))
        outline = str(chap.get("outline", "") or "").strip()
        if outline:
            parts.append("章节提纲：\n" + outline)
        linked = chap.get("linked_characters", [])
        linked_names = _normalize_name_list(linked if isinstance(linked, list) else str(linked or ""))
        if linked_names:
            parts.append("关联人物：\n" + "、".join(linked_names))
        parts.append("正文：\n" + text_body)
        summary = str(chap.get("summary", "") or "").strip()
        if summary:
            parts.append("摘要：\n" + summary)
        key_facts = str(chap.get("key_facts", "") or "").strip()
        if key_facts:
            parts.append("关键事实：\n" + key_facts)
    return "\n".join(parts).strip()


def _foreshadow_review_dossier_text(project):
    project = _project_without_private_notes(project)
    _ensure_foreshadow_codes(project)
    parts = []
    meta = project.get("meta", {}) if isinstance(project.get("meta"), dict) else {}
    meta_lines = []
    for label, key in (("书名", "title"), ("类型", "genre"), ("风格", "style"), ("故事核心", "premise")):
        value = str(meta.get(key, "") or "").strip()
        if value:
            meta_lines.append(f"{label}：{value}")
    if meta_lines:
        parts.append("【作品信息】\n" + "\n".join(meta_lines))

    foreshadow_lines = []
    for index, item in enumerate(project.get("foreshadow_items", []) if isinstance(project.get("foreshadow_items"), list) else [], 1):
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "") or "").strip()
        if not name:
            continue
        desc = _stable_foreshadow_description_context(item.get("description", ""))
        code = _normalize_foreshadow_code(item.get("code", "")) or f"F{index:04d}"
        line_parts = [
            f"编号：{code}",
            f"名称：{name}",
            f"状态：{str(item.get('status', '') or '').strip()}",
            f"埋设：{str(item.get('setup_chapter', '') or '').strip()}",
            f"回收：{str(item.get('payoff_chapter', '') or '').strip()}",
        ]
        if desc:
            line_parts.append(f"说明：{desc}")
        foreshadow_lines.append("｜".join(part for part in line_parts if part and not part.endswith("：")))
    if foreshadow_lines:
        parts.append("【现有伏笔列表】\n" + "\n".join(foreshadow_lines))
    return "\n\n".join(parts).strip()


def _foreshadow_review_chapter_chunks(project, chapter_ids=None):
    project = _project_without_private_notes(project)
    chapters = project.get("chapters", [])
    chapters = chapters if isinstance(chapters, list) else []
    ids = {str(x) for x in chapter_ids} if chapter_ids is not None else None
    selected = []
    for index, chap in enumerate(chapters, 1):
        if not isinstance(chap, dict):
            continue
        chapter_id = str(chap.get("id", "") or "")
        if ids is not None and chapter_id not in ids:
            continue
        body = str(chap.get("text", "") or "").strip()
        if not body:
            continue
        title = str(chap.get("title", "") or "").strip() or f"第 {index} 章"
        text = "\n".join([
            f"当前章节标题：{title}",
            f"当前章节ID：{chapter_id}" if chapter_id else "",
            "正文：",
            body,
        ]).strip()
        selected.append({
            "text": text,
            "index": len(selected) + 1,
            "total": 0,
            "chapter_id": chapter_id,
            "chapter_title": title,
        })
    total = len(selected)
    for item in selected:
        item["total"] = total
    return selected


def _foreshadow_review_context(project):
    dossier = _foreshadow_review_dossier_text(project)
    chunks = _foreshadow_review_chapter_chunks(project)
    chapter_text = "\n\n".join(str(item.get("text", "") or "").strip() for item in chunks)
    return "\n\n".join(part for part in (dossier, "【章节正文】\n" + chapter_text if chapter_text else "") if part).strip()
