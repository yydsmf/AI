import hashlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLabel, QMenu, QMessageBox

from gpt_desktop.core import load_json_file
from gpt_desktop.novel_storage import save_project_file
from gpt_desktop.novel_utils import _new_chapter
from gpt_desktop.novel_writing_tab import NovelWritingTab
from gpt_desktop.zhuque_report import ZhuqueReport, ZhuqueReportDialog, _DistributionBar, _RatioRing


def example_response():
    return {
        "status": "success",
        "labels_ratio": {"0": 0.0, "1": 0.8733, "2": 0.1267},
        "softmax_confidence": 0.9999,
        "ratio_confidence": 1,
        "segment_labels": [
            {"order": 3, "label": 1, "conf": 0.9999, "text": "结尾", "position": [9, 11]},
            {"order": 1, "label": 1, "conf": 0.999, "text": "开场对白", "position": [0, 4]},
            {"order": 2, "label": 2, "conf": 0.8, "text": "转场\n叙述", "position": [4, 9]},
        ],
        "makers_models_usage": {"total_tokens": 42},
    }


class ZhuqueReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def chapter_tab(self, text, key="test-key"):
        chapter = _new_chapter(0)
        chapter.update(title="第一章", text=text)
        tab = NovelWritingTab(config={"novel": {"zhuque_api_key": key}}, background_runner=True)
        self.addCleanup(tab.close)
        tab.current_project["chapters"] = [chapter]
        tab._reload_chapter_list(0)
        return tab, chapter

    def test_charts_render_and_filter_shows_original_text(self):
        report = ZhuqueReport(example_response())
        dialog = ZhuqueReportDialog(report, "第一章", is_merge=True, checked_at="2026-11-26", text_chars=11)
        dialog.show()
        self.app.processEvents()
        self.assertEqual(report.tokens, 42)
        self.assertEqual(dialog.table.rowCount(), 3)
        self.assertEqual(dialog.table.item(0, 0).text(), "1")
        self.assertEqual(dialog.table.item(0, 3).text(), "36.36%")
        self.assertEqual(dialog.detail.toPlainText(), "开场对白")

        dialog.label_filter.setCurrentIndex(dialog.label_filter.findData(2))
        self.assertEqual(dialog.table.rowCount(), 1)
        self.assertEqual(dialog.detail.toPlainText(), "转场\n叙述")
        self.assertIn("接口位置 4", dialog.detail_title.text())
        self.assertEqual(dialog.table.item(0, 4).text(), "80.00%")

        bar = dialog.findChild(_DistributionBar).grab().toImage()
        self.assertEqual(bar.pixelColor(bar.width() // 5, 6).name(), "#ef7881")
        self.assertEqual(bar.pixelColor(bar.width() // 2, 6).name(), "#e7b25e")
        ring = dialog.findChild(_RatioRing).grab().toImage()
        self.assertEqual(ring.pixelColor(ring.width() - 10, ring.height() // 2).name(), "#ef7881")

        dialog.label_filter.setCurrentIndex(dialog.label_filter.findData(0))
        self.assertEqual(dialog.table.rowCount(), 0)
        self.assertFalse(dialog.detail.toPlainText())
        dialog.close()

    def test_missing_fields_do_not_turn_into_zero_percent(self):
        report = ZhuqueReport({"segment_labels": [{"label": {}, "conf": "error"}, None]})
        dialog = ZhuqueReportDialog(report, "第一章", is_merge=False, checked_at="2026-11-26", text_chars=0)
        self.assertEqual(report.ratios, {0: None, 1: None, 2: None})
        self.assertEqual(dialog.table.item(0, 1).text(), "未知")
        self.assertEqual(dialog.table.item(0, 4).text(), "未返回")
        dialog.close()
        empty = ZhuqueReportDialog(ZhuqueReport({}), "", is_merge=True, checked_at="2026-11-26", text_chars=10)
        self.assertEqual(empty.table.rowCount(), 0)
        self.assertIn("未返回片段", empty.detail.placeholderText())
        empty.close()

    def test_optimization_actions_are_additive_and_disabled_for_stale_report(self):
        source = "开场对白转场\n叙述结尾"
        dialog = ZhuqueReportDialog(
            ZhuqueReport(example_response(), source_text=source), "第一章",
            is_merge=True, checked_at="2026-11-27", text_chars=len(source),
            source_text=source,
        )
        self.addCleanup(dialog.close)
        requested = []
        dialog.optimization_requested.connect(requested.append)
        self.assertTrue(dialog.combined_optimize_button.isEnabled())
        dialog.combined_optimize_button.click()
        self.assertEqual(requested, ["combined"])

        stale = ZhuqueReportDialog(
            ZhuqueReport(example_response()), "第一章",
            is_merge=True, checked_at="2026-11-27", text_chars=len(source),
            source_text=source, stale=True,
        )
        self.addCleanup(stale.close)
        self.assertFalse(stale.combined_optimize_button.isEnabled())

    def test_report_has_redetection_button(self):
        dialog = ZhuqueReportDialog(
            ZhuqueReport(example_response()), "第一章", is_merge=True,
            checked_at="2026-11-27", text_chars=11,
        )
        self.addCleanup(dialog.close)
        requested = []
        dialog.redetection_requested.connect(lambda: requested.append(True))
        self.assertEqual(dialog.redetect_button.text(), "重新检测")
        dialog.redetect_button.click()
        self.assertEqual(requested, [True])

    def test_redetection_button_bypasses_legacy_history_cache(self):
        text = "开场对白转场\n叙述结尾"
        tab, chapter = self.chapter_tab(text)
        chapter["zhuque_detection"] = {
            "mode": "merge",
            "text_sha256": hashlib.sha256(text.encode()).hexdigest(),
            "labels_ratio": {"0": 0, "1": 1, "2": 0},
            "checked_at": "2026-11-26 08:29:12",
            "segment_count": 3,
        }

        with patch("gpt_desktop.novel_writing_tab.ZhuqueDetectionWorker") as worker:
            tab.detect_current_chapter_zhuque(True)
            worker.assert_not_called()
            old_dialog = tab.findChild(ZhuqueReportDialog)
            self.assertIsNotNone(old_dialog)
            self.assertIn("旧报告未保存明细", old_dialog.count_label.text())

            old_dialog.redetect_button.click()
            worker.assert_called_once_with("test-key", text, is_merge=True)
            self.assertFalse(old_dialog.redetect_button.isEnabled())
            self.assertEqual(old_dialog.redetect_button.text(), "检测中…")

            tab._on_zhuque_detection_ready(example_response())
            self.assertEqual(chapter["zhuque_detection"]["merge"]["segment_count"], 3)
            self.assertIn("segment_labels", chapter["zhuque_detection"]["merge"])
            tab._cleanup_zhuque_worker()
            self.assertTrue(old_dialog.redetect_button.isEnabled())
            self.assertEqual(old_dialog.redetect_button.text(), "重新检测")

    def test_button_opens_merge_and_api_menu(self):
        tab, _ = self.chapter_tab("第一章正文")
        menu = tab.findChild(QMenu)
        self.assertIsNotNone(menu)
        self.assertEqual([action.text() for action in menu.actions()], ["整章检测", "配置API"])
        with patch.object(tab, "detect_current_chapter_zhuque") as detect:
            menu.actions()[0].trigger()
            detect.assert_called_once_with(True)
        with patch.object(tab, "_prompt_zhuque_api_key") as configure:
            menu.actions()[1].trigger()
            configure.assert_called_once_with()

    def test_first_chapter_detection_opens_report_without_changing_body(self):
        tab, chapter = self.chapter_tab("开场对白\n\n转场叙述")
        self.assertEqual(tab.current_chapter_index, 0)
        with patch("gpt_desktop.novel_writing_tab.ZhuqueDetectionWorker") as worker, patch.object(
            QMessageBox, "information"
        ) as information:
            tab.detect_current_chapter_zhuque(True)
            worker.assert_called_once_with("test-key", chapter["text"], is_merge=True)
            information.assert_not_called()
        tab._on_zhuque_detection_ready(example_response())
        dialog = tab.findChild(ZhuqueReportDialog)
        self.assertIsNotNone(dialog)
        self.assertEqual(chapter["zhuque_detection"]["merge"]["ai_segments"], 2)
        self.assertEqual(tab.chapter_text.toPlainText(), "开场对白\n\n转场叙述")
        dialog.close()
        tab._cleanup_zhuque_worker()
        with patch("gpt_desktop.novel_writing_tab.ZhuqueDetectionWorker") as worker, patch.object(
            tab, "_note_project_dirty"
        ) as dirty:
            tab.detect_current_chapter_zhuque(True)
            worker.assert_not_called()
            dirty.assert_not_called()

    def test_changed_body_keeps_report_viewable_without_replacing_record(self):
        tab, chapter = self.chapter_tab("原送检正文")
        with patch("gpt_desktop.novel_writing_tab.ZhuqueDetectionWorker"):
            tab.detect_current_chapter_zhuque(True)
        tab.chapter_text.setPlainText("已经改过的正文")
        tab._on_zhuque_detection_ready(example_response())

        dialog = tab.findChild(ZhuqueReportDialog)
        self.assertIsNotNone(dialog)
        self.assertFalse(chapter.get("zhuque_detection"))
        self.assertEqual(dialog.text_chars, len("原送检正文"))
        dialog.close()

    def test_saved_history_is_reused_after_reopening_without_api_key(self):
        text = "开场对白转场\n叙述结尾"
        tab, chapter = self.chapter_tab(text)
        response = example_response()
        response["segment_labels"][0]["text"] = "接口改过的结尾"
        with patch("gpt_desktop.novel_writing_tab.ZhuqueDetectionWorker"):
            tab.detect_current_chapter_zhuque(True)
        tab._on_zhuque_detection_ready(response)
        report_record = chapter["zhuque_detection"]["merge"]
        self.assertNotIn("text", report_record["segment_labels"][0])
        self.assertEqual(report_record["segment_labels"][2]["text"], "接口改过的结尾")

        with TemporaryDirectory() as directory:
            path = Path(directory) / "project.json"
            save_project_file(path, tab.current_project)
            project = load_json_file(path, {})
        reopened, _ = self.chapter_tab(text, key="")
        reopened.current_project = project
        reopened._reload_chapter_list(0)
        reopened.chapter_title.setText("只改标题")
        with patch("gpt_desktop.novel_writing_tab.ZhuqueDetectionWorker") as worker, patch.object(
            reopened, "_prompt_zhuque_api_key"
        ) as prompt:
            reopened.detect_current_chapter_zhuque(True)
            worker.assert_not_called()
            prompt.assert_not_called()

        dialog = reopened.findChild(ZhuqueReportDialog)
        self.assertIsNotNone(dialog)
        self.assertEqual(dialog.report.tokens, 42)
        self.assertEqual(dialog.table.rowCount(), 3)
        self.assertEqual(dialog.detail.toPlainText(), "开场对白")
        dialog.table.selectRow(2)
        self.assertEqual(dialog.detail.toPlainText(), "接口改过的结尾")
        self.assertTrue(any("历史结果" in label.text() and report_record["checked_at"] in label.text()
                            for label in dialog.findChildren(QLabel)))

    def test_legacy_summary_and_segment_history_are_kept_separately(self):
        text = "开场对白转场\n叙述结尾"
        tab, chapter = self.chapter_tab(text)
        legacy_record = {
            "mode": "merge", "text_sha256": hashlib.sha256(text.encode()).hexdigest(),
            "labels_ratio": {"1": 0.8733, "2": 0.1267, "0": 0.0},
            "checked_at": "2026-11-26 02:37:11", "segment_count": 3,
        }
        chapter["zhuque_detection"] = legacy_record
        with patch("gpt_desktop.novel_writing_tab.ZhuqueDetectionWorker") as worker:
            tab.detect_current_chapter_zhuque(True)
            worker.assert_not_called()
            dialog = tab.findChild(ZhuqueReportDialog)
            self.assertIn("旧报告未保存明细", dialog.count_label.text())
            self.assertEqual(dialog.report.ratios[1], 0.8733)
            dialog.close()
            tab.detect_current_chapter_zhuque(False)
            worker.assert_called_once_with("test-key", text, is_merge=False)

        tab._on_zhuque_detection_ready(example_response())
        tab._cleanup_zhuque_worker()
        self.assertEqual(chapter["zhuque_detection"]["merge"], legacy_record)
        with patch.object(tab, "_show_zhuque_report") as show, patch(
            "gpt_desktop.novel_writing_tab.ZhuqueDetectionWorker"
        ) as worker:
            tab.detect_current_chapter_zhuque(False)
            self.assertEqual(len(show.call_args.args[0].segments), 3)
            tab.detect_current_chapter_zhuque(True)
            self.assertEqual(show.call_args.args[0].summary_segment_count, 3)
            worker.assert_not_called()
            edited = "新场对白转场\n叙述结尾"
            tab.chapter_text.setPlainText(edited)
            tab.detect_current_chapter_zhuque(True)
            worker.assert_called_once_with("test-key", edited, is_merge=True)
