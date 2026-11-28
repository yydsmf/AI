import hashlib
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from gpt_desktop.novel_utils import _new_chapter, _project_meta_text
from gpt_desktop.novel_writing_tab import NovelWritingTab
from gpt_desktop.workers import NovelWritingWorker
from gpt_desktop.zhuque_optimization import (
    ZhuqueOptimizationPreviewDialog,
    _review_summary,
    build_zhuque_expression_context,
    build_zhuque_optimization_context,
    parse_zhuque_optimization_response,
    postprocess_zhuque_candidate,
    run_story_deslop_scan,
    validate_zhuque_optimization_response,
    validate_zhuque_structure_response,
)


ROOT = Path(__file__).resolve().parents[1]
RESOURCE_ROOT = ROOT / "gpt_desktop/resources/novel/zhuque_optimization"
PINNED_RESOURCE_SHA256 = {
    "story_deslop/SKILL.md": "d49766f1e4f08351a6b30f668cab9d257fd0562391396e4ac08d46e6b3b3ac39",
    "story_deslop/references/deslop-guide.md": "777be384dd5b7ae8101c93dad1db5fd0f32ae441cf85b37d0e250594f0464476",
    "story_deslop/references/short-deslop.md": "cde227ded22f8c6f7ace994a937f0470aafd5669413a62f7915efdb6be74a45c",
    "story_deslop/references/style-resolution.md": "466b6d66756c0cce6c94887262d8c8f9c457fbc74871d7207493509e36d48315",
    "story_deslop/references/banned-words.md": "af9745721694d1abe8b9c62071ff0c809a184b5ce96d43534c25ac71b8413fd4",
    "story_deslop/scripts/check-ai-patterns.js": "cba29b7f2eb111d989dea3d9aac15bf519927ed228e476768616f4da0425fd01",
    "story_deslop/scripts/check-degeneration.js": "2eb919a4b5b5a7fdfda53a48a94ca9c7a39a6790a809a3395fe2dfd7fb597168",
    "story_deslop/scripts/normalize-punctuation.js": "7878501392482365f385f279889b9e75b5934ad889cfdf37166a8873c0900db7",
    "story_deslop/scripts/style-whitelist.js": "398018c5acff324009493d1e7661f8864bf62d6d95616d00fa5141cc86eb3908",
    "story_deslop/LICENSE": "52c71355258924a967927780245f70677b38ff7d073c03f9096df33888f34653",
    "humanizer_zh/SKILL.md": "95627fd4437d886f98032ccc62d79136e6310f1fc04e354bb86431795ff206df",
    "humanizer_zh/README.md": "c4f42c5f590b2845608c3913754e0339db0783481efb6d5ec90144fb721bd1d4",
    "humanizer_zh/LICENSE": "aa00e74769e1b9d8e7fa7094dbfcca9b129a0ded6dce1cf4da050b99146d2fa7",
    "humanizer_zh/tests/fixtures/cases.json": "6a62586ee93dd9695976cd45271036f2a92be4f74e1b3b9b6c21a411c8497c0e",
    "humanizer_zh/tests/fixtures/structure.md": "d2d0c2740d28c44b7aac88e81aed8d50dc6ad90cc08f93a5a00c6ada1d6368e2",
    "humanizer_zh/tests/check_structure.py": "82ba1f91aab7a70abf039e79009fb1b77c036aa892925e5e3df5c2550d20230a",
    "humanizer_zh/tests/README.md": "ece3c1f808c4ef2ad8ac7ccb0977138cbc6f842455c725703b5bf780ae3cc36c",
}


class ZhuqueOptimizationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.body = "开头保留原文。\n\n这是朱雀标记的风险句。\n最后一段保留。"
        start = self.body.index("这是朱雀")
        self.risk_segment = SimpleNamespace(
            order=2,
            label=1,
            confidence=0.99,
            text="这是朱雀标记的风险句。",
            position=(start, start + len("这是朱雀标记的风险句。")),
        )
        self.human_segment = SimpleNamespace(
            order=1,
            label=0,
            confidence=0.42,
            text="开头保留原文。",
            position=(0, len("开头保留原文。")),
        )

    def test_vendored_upstream_skills_references_scripts_and_licenses_are_exact(self):
        for packaged, expected_hash in PINNED_RESOURCE_SHA256.items():
            with self.subTest(packaged=packaged):
                self.assertEqual(hashlib.sha256((RESOURCE_ROOT / packaged).read_bytes()).hexdigest(), expected_hash)
        notices = (RESOURCE_ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
        self.assertIn("941d3878b2ffc78e2c56a75dc56ea853ceff2862", notices)
        self.assertIn("f4518a8eab97b8bfebc66a89d34320a89bef6930", notices)

    def test_context_contains_full_chapter_all_zhuque_segments_and_structure_methods(self):
        body = "\n".join(f"第{i}段正文包含足够内容，保持完整上下文。" for i in range(80))
        segments = []
        for index, line in enumerate(body.splitlines(), 1):
            start = body.index(line)
            segments.append(SimpleNamespace(
                order=index,
                label=1 if index % 2 else 0,
                confidence=0.9,
                text=line,
                position=(start, start + len(line)),
            ))
        context, mapped = build_zhuque_optimization_context(
            "combined", "第一章", body, segments,
            scanner_result={"available": True, "message": "done", "findings": [{"type": "review", "line": 1}]},
            style_profile="当前项目已选文风档案",
        )
        payload = json.loads(context)
        self.assertEqual(payload["chapter_text"], body)
        self.assertEqual(payload["zhuque_segments"], mapped)
        self.assertEqual(len(mapped), 80)
        self.assertEqual(payload["author_style_profile"], "当前项目已选文风档案")
        self.assertEqual(payload["optimization_stage"], "structure")
        self.assertIn("===== story_deslop/references/style-resolution.md =====", payload["upstream_methods"])
        self.assertNotIn("Humanizer-zh", payload["upstream_methods"])
        self.assertEqual(payload["story_deslop_initial_scan"]["findings"][0]["type"], "review")

    def test_expression_context_uses_structured_draft_and_drops_conflicting_rules(self):
        original = "原始章节第一段。\n\n原始章节第二段。"
        structured = "结构调整后的第一段。\n结构调整后的第二段。\n\n第二场。"
        segments = [{
            "order": 2,
            "label": 1,
            "start": original.index("原始章节第二段。"),
            "end": len(original),
            "text": "原始章节第二段。",
        }]
        context = build_zhuque_expression_context(
            "第一章", original, structured, segments,
            structure_review={
                "structure": "已重排段落。",
                "paragraph_changes": [{
                    "before": "原始章节第二段。",
                    "after": "结构调整后的第二段。",
                }],
            },
            scanner_result={"available": True, "findings": []},
            style_profile="当前文风",
        )
        payload = json.loads(context)

        self.assertEqual(payload["optimization_stage"], "expression")
        self.assertEqual(payload["original_text"], original)
        self.assertEqual(payload["structured_text"], structured)
        self.assertEqual(payload["chapter_text"], structured)
        self.assertEqual(payload["original_zhuque_segments"], segments)
        self.assertEqual(len(payload["zhuque_segments"]), 1)
        self.assertEqual(payload["zhuque_segments"][0]["text"], "结构调整后的第二段。")
        self.assertEqual(
            payload["zhuque_segments"][0]["start"], structured.index("结构调整后的第二段。")
        )
        self.assertEqual(payload["zhuque_segments"][0]["mapping_method"], "paragraph_changes")
        self.assertIn("Humanizer-zh", payload["upstream_methods"])
        self.assertNotIn("保证通过 AI 检测器", payload["upstream_methods"])
        self.assertNotIn("没有问题的段落可以原样保留", payload["upstream_methods"])

    def test_expression_context_does_not_reuse_stale_offsets_when_segment_is_unmapped(self):
        original = "前文风险句，位置在这里。\n\n后文。"
        structured = "重排后的新段落在前。\n\n前文风险句也被彻底改写。\n\n后文。"
        segment = {
            "order": 1,
            "label": 2,
            "start": 0,
            "end": len("前文风险句，位置在这里。"),
            "text": "前文风险句，位置在这里。",
        }

        payload = json.loads(build_zhuque_expression_context(
            "第一章", original, structured, [segment], structure_review={}
        ))

        self.assertEqual(payload["zhuque_segments"], [])
        self.assertEqual(payload["original_zhuque_segments"], [segment])

    def test_context_has_no_local_fragment_count_or_character_caps(self):
        text_parts = [f"风险段{i:03d}字。" for i in range(40)]
        body = "\n".join(text_parts)
        segments = []
        cursor = 0
        for order, text in enumerate(text_parts, 1):
            segments.append(SimpleNamespace(
                order=order,
                label=1,
                confidence=0.5,
                text=text,
                position=(cursor, cursor + len(text)),
            ))
            cursor += len(text) + 1
        context, mapped = build_zhuque_optimization_context(
            "combined", "長章", body, segments
        )
        payload = json.loads(context)
        self.assertEqual(payload["chapter_text"], body)
        self.assertEqual(len(mapped), 40)

    def test_response_parser_accepts_full_candidate_and_preserves_complete_text(self):
        candidate = "完整章节第一段。\n\n完整章节第二段，结构也已经调整。"
        response = json.dumps({
            "candidate_text": candidate,
            "review": {"expression": "调整重复表达", "craft": "重整段落节奏", "story": "因果保持", "unresolved": []},
        }, ensure_ascii=False)
        payload = parse_zhuque_optimization_response(f"```json\n{response}\n```")
        final_text, review = validate_zhuque_optimization_response(payload)
        self.assertEqual(final_text, candidate)
        self.assertEqual(review["craft"], "重整段落节奏")
        with self.assertRaises(ValueError):
            parse_zhuque_optimization_response('{"issues": []}')

    def test_response_parser_tolerates_literal_line_breaks_but_not_truncated_prose(self):
        content = '{"candidate_text":"第一段。\n\n第二段。","review":{}}'
        self.assertEqual(parse_zhuque_optimization_response(content)["candidate_text"], "第一段。\n\n第二段。")
        with self.assertRaisesRegex(ValueError, "不是完整的 JSON"):
            parse_zhuque_optimization_response(content[:-6])

    def test_response_parser_distinguishes_missing_and_wrong_candidate_type(self):
        with self.assertRaisesRegex(ValueError, "缺少整章正文"):
            parse_zhuque_optimization_response('{"review":{"candidate_text":"这不是顶层正文"}}')
        with self.assertRaisesRegex(ValueError, "不是正文字符串"):
            parse_zhuque_optimization_response('{"candidate_text":["第一段","第二段"]}')

    def test_three_api_protocols_deliver_candidate_after_metadata(self):
        candidate = "走到门前。\n\n他抬手敲了两下。"
        content = '{"analysis":"编辑说明"}\n' + json.dumps({"candidate_text": candidate}, ensure_ascii=False)
        cases = (
            ("https://openai.example/v1", "gpt-4.1", [
                {"choices": [{"delta": {"content": content}, "finish_reason": "stop"}]},
            ]),
            ("https://anthropic.example", "claude-3.7-sonnet", [
                {"type": "content_block_delta", "delta": {"type": "text_delta", "text": content}},
                {"type": "message_delta", "delta": {"stop_reason": "end_turn"}},
                {"type": "message_stop"},
            ]),
            ("https://gemini.example", "gemini-2.5-pro", [
                {"candidates": [{"content": {"parts": [{"text": content}]}, "finishReason": "STOP"}]},
            ]),
        )
        for base_url, model, events in cases:
            for action in ("zhuque_structure_optimize", "zhuque_expression_optimize"):
                with self.subTest(model=model, action=action):
                    lines = [("data: " + json.dumps(event)).encode() for event in events]
                    response = SimpleNamespace(
                        status_code=200, headers={}, close=lambda: None,
                        iter_lines=lambda **kwargs: iter(lines),
                    )
                    worker = NovelWritingWorker(base_url, "key", model, action, '{"chapter_text":"正文"}')
                    delivered, errors = [], []
                    worker.result_ready.connect(lambda _, text: delivered.append(text))
                    worker.failed.connect(errors.append)
                    with patch.object(worker, "_post_stream_request_interruptibly", return_value=response):
                        worker.run()
                    self.assertEqual(errors, [])
                    self.assertEqual(delivered, [content])
                    self.assertEqual(parse_zhuque_optimization_response(delivered[0])["candidate_text"], candidate)

    def test_structure_response_rejects_wording_punctuation_and_standalone_omission(self):
        for candidate in (
            self.body.replace("标记", "识别"),
            self.body.replace("风险句。", "风险句；还有一句。"),
            self.body.replace("\n最后一段保留。", ""),
            self.body.replace("\n\n", "\n"),
        ):
            with self.subTest(candidate=candidate), self.assertRaisesRegex(ValueError, "没有可核验"):
                validate_zhuque_structure_response(self.body, {
                    "candidate_text": candidate,
                    "review": {"paragraph_changes": [{"operation": "split"}]},
                })

    def test_structure_response_builds_evidence_from_both_drafts(self):
        structured = "开头保留原文。\n\n这是朱雀标记的\n风险句。\n最后一段保留。"
        for model_review in ({}, {"paragraph_changes": [{"before": "模型概述，不是原句"}]}):
            with self.subTest(model_review=model_review):
                candidate, review = validate_zhuque_structure_response(self.body, {
                    "candidate_text": structured, "review": model_review,
                })
                self.assertEqual(candidate, structured)
                change, = review["paragraph_changes"]
                self.assertEqual(change["operation"], "split")
                self.assertEqual(change["before"], "这是朱雀标记的风险句。")
                self.assertEqual(change["after"], "这是朱雀标记的\n风险句。")
                self.assertEqual(change["location"], "原文第 2 段")

    def test_structure_response_recognizes_moved_boundary_at_same_paragraph_count(self):
        original = "他推开门。灯忽然灭了。\n人群开始后退。"
        structured = "他推开门。\n灯忽然灭了。人群开始后退。"
        _, review = validate_zhuque_structure_response(original, {"candidate_text": structured})
        change, = review["paragraph_changes"]
        self.assertEqual(change["operation"], "recompose")
        self.assertEqual(change["before"], original)
        self.assertEqual(change["after"], structured)

    def test_story_deslop_original_scanners_run_on_full_text(self):
        result = run_story_deslop_scan("这不是结束，而是另一场冲突的开始。")
        if not result["available"]:
            self.skipTest(result["message"])
        self.assertTrue(any(item["type"] == "not-is-comparison" for item in result["findings"]))

    def test_book_local_deslop_whitelist_is_used_without_parent_inheritance(self):
        if not (shutil.which("node") or shutil.which("nodejs")):
            self.skipTest("Node.js is unavailable")
        with tempfile.TemporaryDirectory(prefix="zhuque-whitelist-test-") as temp_dir:
            project_dir = Path(temp_dir) / "book"
            project_dir.mkdir()
            (project_dir / "project.json").write_text("{}", encoding="utf-8")
            (project_dir / ".deslop-whitelist").write_text(
                "这不是结束，而是另一场冲突的开始。\n", encoding="utf-8"
            )
            result = run_story_deslop_scan(
                "这不是结束，而是另一场冲突的开始。", project_dir / "project.json"
            )
        if not result["available"]:
            self.skipTest(result["message"])
        self.assertFalse(any(item["type"] == "not-is-comparison" for item in result["findings"]))

    def test_postprocess_uses_upstream_punctuation_script_then_rescans(self):
        result = postprocess_zhuque_candidate("第一段……\n---\n第二段——他说完了。")
        if not result["after"]["available"]:
            self.skipTest(result["after"]["message"])
        self.assertEqual(result["punctuation"], "normalized")
        self.assertNotIn("---", result["text"])
        self.assertIn("第一段……", result["text"])
        self.assertTrue(result["before"]["available"])
        self.assertTrue(result["after"]["available"])

    def test_preview_reuses_only_zhuque_segments_and_shows_full_green_candidate(self):
        candidate = self.body.replace("这是朱雀标记的风险句。", "他把那句话咽了回去。")
        segments = [
            {"order": 1, "label": 0, "start": 0, "end": len("开头保留原文。"), "text": "开头保留原文。"},
            {"order": 2, "label": 1, "start": self.risk_segment.position[0], "end": self.risk_segment.position[1], "text": self.risk_segment.text},
            {"order": 3, "label": 2, "start": self.body.index("最后"), "end": len(self.body), "text": "最后一段保留。"},
        ]
        dialog = ZhuqueOptimizationPreviewDialog(
            "combined", "第一章", self.body, candidate,
            zhuque_segments=segments,
            review={"expression": "表达已整理", "craft": "重排段落", "story": "事实未变"},
            postprocess={"after": {"available": True, "findings": []}},
        )
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.patch_list.count(), len(segments))
        self.assertEqual(dialog.before_view.toPlainText(), self.body)
        self.assertEqual(dialog.after_view.toPlainText(), candidate)
        self.assertTrue(dialog.apply_button.isEnabled())
        self.assertIn("#62d394", dialog.after_view.toHtml())
        self.assertEqual(dialog.candidate_text(), candidate)
        self.assertIn("重排段落", dialog.diagnostic_label.toPlainText())
        self.assertIn("改后复扫：无脚本命中", dialog.diagnostic_label.toPlainText())
        dialog.patch_list.setCurrentRow(1)
        before_cursor = dialog.before_view.textCursor()
        after_cursor = dialog.after_view.textCursor()
        replacement = "他把那句话咽了回去。"
        self.assertEqual(before_cursor.selectedText(), self.risk_segment.text)
        self.assertEqual(after_cursor.selectedText(), replacement)
        self.assertEqual(
            before_cursor.position(),
            dialog._qt_cursor_offset(self.body, self.risk_segment.position[0]),
        )
        self.assertEqual(
            after_cursor.position(),
            dialog._qt_cursor_offset(candidate, candidate.index(replacement)),
        )
        self.assertNotIn("表达 ·", [dialog.patch_list.item(i).text() for i in range(dialog.patch_list.count())])

    def test_deleted_content_is_not_rendered_in_right_hand_full_text(self):
        candidate = self.body.replace("这是朱雀标记的风险句。", "")
        dialog = ZhuqueOptimizationPreviewDialog("combined", "第一章", self.body, candidate)
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.after_view.toPlainText(), candidate)
        self.assertNotIn("这是朱雀标记的风险句。", dialog.after_view.toPlainText())

    def test_comparison_scrollbars_stay_synchronized(self):
        body = "\n\n".join(f"第{i}段：" + "正文内容" * 12 + "。" for i in range(80))
        dialog = ZhuqueOptimizationPreviewDialog("combined", "长章", body, body)
        self.addCleanup(dialog.close)
        dialog.show()
        self.app.processEvents()
        before_bar = dialog.before_view.verticalScrollBar()
        after_bar = dialog.after_view.verticalScrollBar()
        self.assertGreater(before_bar.maximum(), 0)
        before_bar.setValue(round(before_bar.maximum() * 0.6))
        self.app.processEvents()
        self.assertEqual(after_bar.value(), round(after_bar.maximum() * 0.6))

    def test_three_api_protocols_support_both_full_chapter_stages(self):
        chapter_text = "章节正文" * 9000
        cases = (
            ("https://openai.example/v1", "gpt-4.1", "openai", True),
            ("https://anthropic.example", "claude-3.7-sonnet", "anthropic", False),
            ("https://gemini.example", "gemini-2.5-pro", "gemini", True),
        )
        for base_url, model, protocol, json_mode in cases:
            for action, stage_text in (
                ("zhuque_structure_optimize", "正在优化结构层..."),
                ("zhuque_expression_optimize", "正在优化表达层..."),
            ):
                with self.subTest(protocol=protocol, action=action):
                    stage_context = json.dumps({
                        "chapter_text": chapter_text,
                        "original_text": chapter_text,
                        "structured_text": chapter_text,
                        "zhuque_segments": [],
                        "upstream_methods": "pinned methods",
                    }, ensure_ascii=False)
                    worker = NovelWritingWorker(base_url, "key", model, action, stage_context)
                    self.assertEqual(worker.api_protocol, protocol)
                    self.assertEqual(worker._uses_json_response_format(), json_mode)
                    self.assertGreaterEqual(worker._max_tokens_for_request(), len(chapter_text) * 2)
                    self.assertEqual(worker._response_char_limit(), 0)
                    self.assertFalse(worker.diagnostics["context_truncated"])
                    self.assertIsNone(worker.diagnostics["context_limit"])
                    prompt = worker._action_prompt()
                    self.assertIn("candidate_text", prompt)
                    self.assertIn("完整", prompt)
                    self.assertNotIn("不以规避或保证通过任何检测器为目标", prompt)
                    self.assertNotIn("没有明确阅读收益的内容原样保留", prompt)
                    self.assertEqual(worker._initial_progress_text(), stage_text)
                    if action == "zhuque_structure_optimize":
                        self.assertIn("直接对比原文与 candidate_text", prompt)
                        self.assertIn("实际段落结构改造", prompt)
                        self.assertNotIn("Humanizer-zh", prompt)
                    else:
                        self.assertIn("structured_text", prompt)
                        self.assertIn("全章逐段重写表达", prompt)
                        self.assertIn("段落边界和段落数量不受结构稿限制", prompt)
                        self.assertIn("拆分、合并或重组段落", prompt)
                        self.assertNotIn("保留已建立的段落结构", prompt)
                        self.assertIn("paragraph_changes", prompt)
                        self.assertIn("Humanizer-zh", prompt)

    def test_preview_review_shows_paragraph_structure_conclusion(self):
        summary = _review_summary({
            "paragraph_structure": "第3段在动作切换处拆为两段。",
            "craft": "保留竖屏短段。",
        })

        self.assertIn("段落结构：第3段在动作切换处拆为两段。", summary)
        self.assertIn("用笔：保留竖屏短段。", summary)
        self.assertIn("[段落split] 第3段", _review_summary({
            "paragraph_changes": [{"location": "第3段", "operation": "split", "reason": "动作转折"}],
        }))

    def test_provider_selection_and_preview_confirmation_remain_unchanged(self):
        chapter = _new_chapter(0)
        chapter.update(title="第一章", text=self.body)
        tab = NovelWritingTab(config={}, background_runner=True)
        self.addCleanup(tab.close)
        tab.current_project["chapters"] = [chapter]
        tab._reload_chapter_list(0)
        provider = {
            "base_url": "https://gemini.example",
            "api_key": "selected-key",
            "proxy_url": "",
            "proxy_mode": "不使用代理",
        }
        with patch.object(
            tab, "_current_novel_ai_selection", return_value=(provider, "gemini-2.5-pro", "")
        ), patch("gpt_desktop.novel_writing_tab.run_story_deslop_scan", return_value={
            "available": True, "message": "done", "findings": [],
        }), patch("gpt_desktop.novel_writing_tab.NovelWritingWorker") as worker:
            tab._start_zhuque_optimization("combined", "第一章", self.body, [self.risk_segment])
            worker.assert_called_once()
            self.assertEqual(worker.call_args.args[:4], (
                "https://gemini.example", "selected-key", "gemini-2.5-pro", "zhuque_structure_optimize",
            ))
            worker.return_value.start.assert_called_once_with()
        self.assertEqual(tab.chapter_text.toPlainText(), self.body)

    def test_structure_result_starts_expression_call_and_old_worker_cannot_clear_it(self):
        chapter = _new_chapter(0)
        chapter.update(title="第一章", text=self.body)
        tab = NovelWritingTab(config={}, background_runner=True)
        self.addCleanup(tab.close)
        tab.current_project["chapters"] = [chapter]
        tab._reload_chapter_list(0)
        request_id = "two-stage-request"
        structured = "开头保留原文。\n\n这是朱雀标记的\n风险句。\n最后一段保留。"
        tab._zhuque_optimization_target = {
            "request_id": request_id,
            "stage": "structure",
            "action": "zhuque_structure_optimize",
            "mode": "combined",
            "title": "第一章",
            "text": self.body,
            "chapter_id": chapter["id"],
            "chapter_index": 0,
            "project_path": "",
            "zhuque_segments": [{"order": 2, "label": 1, "text": self.risk_segment.text}],
            "provider": {
                "base_url": "https://gemini.example",
                "api_key": "selected-key",
                "proxy_url": "",
                "proxy_mode": "不使用代理",
            },
            "model": "gemini-2.5-pro",
            "style_profile": "当前文风",
        }
        first_worker = SimpleNamespace(deleteLater=unittest.mock.Mock())
        structure_response = json.dumps({
            "candidate_text": structured,
            "review": {
                "structure": "重组风险动作段落。",
                "craft": "压缩重复解释。",
                "story": "因果与事件保持。",
                "paragraph_changes": [{
                    "location": "第2段",
                    "before": "模型概述，不是引文。",
                    "after": "模型概述，不是候选正文。",
                }],
                "issues": [],
                "unresolved": [],
            },
        }, ensure_ascii=False)

        with patch("gpt_desktop.novel_writing_tab.run_story_deslop_scan", return_value={
            "available": True, "message": "done", "findings": [],
        }), patch("gpt_desktop.novel_writing_tab.NovelWritingWorker") as worker:
            tab._on_zhuque_optimization_stage_ready(
                request_id, "structure", first_worker,
                "zhuque_structure_optimize", structure_response,
            )
            worker.assert_called_once_with(
                "https://gemini.example", "selected-key", "gemini-2.5-pro",
                "zhuque_expression_optimize", unittest.mock.ANY,
                "", "不使用代理",
            )
            expression_context = json.loads(worker.call_args.args[4])
            self.assertEqual(expression_context["original_text"], self.body)
            self.assertEqual(expression_context["structured_text"], structured)
            change, = expression_context["structure_review"]["paragraph_changes"]
            self.assertEqual(change["before"], self.risk_segment.text)
            self.assertIn(change["after"], structured)
            self.assertEqual(tab._zhuque_optimization_target["stage"], "expression")
            second_worker = tab.zhuque_optimization_worker

            tab._cleanup_zhuque_optimization_worker(first_worker, request_id)
            self.assertIs(tab.zhuque_optimization_worker, second_worker)
            self.assertEqual(tab._zhuque_optimization_target["stage"], "expression")

            final_candidate = (
                "开头保留原文。\n\n这个风险提示让他停下来看了第二遍。\n"
                "风险句。\n最后一段保留。"
            )
            expression_response = json.dumps({
                "candidate_text": final_candidate,
                "review": {
                    "expression": "重写了高风险句的叙述方式。",
                    "paragraph_changes": [{
                        "location": "结构稿第2段",
                        "operation": "recompose",
                        "before": "风险句。",
                        "after": "这个风险提示让他停下来看了第二遍。风险句。",
                        "reason": "让动作与反应衔接自然。",
                    }],
                    "issues": [],
                    "unresolved": [],
                },
            }, ensure_ascii=False)
            previous_project_stats = tab.project_meta_label.text()

            class AcceptedPreview:
                instance = None

                def __init__(self, *args, **kwargs):
                    self.args = args
                    self.kwargs = kwargs
                    AcceptedPreview.instance = self

                def exec(self):
                    return QDialog.Accepted

                def candidate_text(self):
                    return final_candidate

            with patch(
                "gpt_desktop.novel_writing_tab.ZhuqueOptimizationPreviewDialog", AcceptedPreview
            ), patch(
                "gpt_desktop.novel_writing_tab.postprocess_zhuque_candidate",
                return_value={"text": final_candidate, "after": {"available": True, "findings": []}},
            ), patch.object(QMessageBox, "information") as information:
                tab._on_zhuque_optimization_stage_ready(
                    request_id, "expression", second_worker,
                    "zhuque_expression_optimize", expression_response,
                )

            self.assertEqual(worker.call_count, 1)
            self.assertEqual(tab.chapter_text.toPlainText(), final_candidate)
            self.assertEqual(chapter["text"], final_candidate)
            self.assertNotEqual(tab.project_meta_label.text(), previous_project_stats)
            self.assertEqual(
                tab.project_meta_label.text(),
                _project_meta_text(tab.current_project, tab._project_title()),
            )
            preview_review = AcceptedPreview.instance.kwargs["review"]
            self.assertEqual(preview_review["expression"], "重写了高风险句的叙述方式。")
            self.assertEqual(
                [change["operation"] for change in preview_review["paragraph_changes"]],
                ["split", "recompose"],
            )
            information.assert_not_called()
            tab._cleanup_zhuque_optimization_worker(second_worker, request_id)
            self.assertIsNone(tab.zhuque_optimization_worker)
            self.assertFalse(tab._zhuque_optimization_target)

    def test_structure_stage_failure_stops_before_expression_request(self):
        chapter = _new_chapter(0)
        chapter.update(title="第一章", text=self.body)
        tab = NovelWritingTab(config={}, background_runner=True)
        self.addCleanup(tab.close)
        tab.current_project["chapters"] = [chapter]
        tab._reload_chapter_list(0)
        for payload, expected_error in (
            ({"review": {}}, "缺少整章正文"),
            ({
                "candidate_text": self.body.replace("风险句。", "风险句；还有一句。"),
                "review": {"paragraph_changes": [{
                    "location": "第二段", "operation": "split", "reason": "调整节奏",
                    "before": "原文不存在的句子", "after": "风险句。",
                }]},
            }, "没有可核验"),
        ):
            with self.subTest(expected_error=expected_error):
                tab._zhuque_optimization_target = {
                    "request_id": "failed-structure", "stage": "structure", "text": self.body,
                }
                response = json.dumps(payload, ensure_ascii=False)
                with patch("gpt_desktop.novel_writing_tab.NovelWritingWorker") as worker, patch.object(
                    QMessageBox, "warning"
                ) as warning, patch.object(tab, "_log_novel_diagnostic") as log:
                    tab._on_zhuque_optimization_stage_ready(
                        "failed-structure", "structure", object(),
                        "zhuque_structure_optimize", response,
                    )
                worker.assert_not_called()
                warning.assert_called_once()
                self.assertEqual(warning.call_args.args[1], "朱雀结构优化失败")
                self.assertIn(expected_error, warning.call_args.args[2])
                self.assertEqual(log.call_args.kwargs["failure_source"], "validation")
                self.assertEqual(log.call_args.kwargs["response_chars"], len(response))
                self.assertEqual(tab.chapter_text.toPlainText(), self.body)


if __name__ == "__main__":
    unittest.main()
