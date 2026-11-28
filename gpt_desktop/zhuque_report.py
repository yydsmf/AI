from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .widgets import WideComboBox


LABELS = {
    0: ("人工特征", "#68c89a"),
    2: ("疑似 AI", "#e7b25e"),
    1: ("AI 特征", "#ef7881"),
}
UNKNOWN_LABEL = ("未知", "#9ba2ad")
TRACK_COLOR = "#373b45"


def _ratio(value):
    return value if type(value) in (int, float) and 0 <= value <= 1 else None


def _percent(value):
    return f"{value:.2%}" if value is not None else "未返回"


def zhuque_chapter_records(chapter):
    saved = chapter.get("zhuque_detection")
    if not isinstance(saved, dict):
        return {}
    records = {mode: saved[mode] for mode in ("merge", "segments") if isinstance(saved.get(mode), dict)}
    legacy_mode = saved.get("mode")
    if legacy_mode in ("merge", "segments"):
        records.setdefault(legacy_mode, saved)
    return records


@dataclass(frozen=True)
class _Segment:
    order: int
    label: int | None
    confidence: float | None
    text: str
    position: tuple[int, int] | None


class ZhuqueReport:
    def __init__(self, payload, *, source_text=None):
        ratios = payload.get("labels_ratio")
        self.ratios = {
            label: _ratio(ratios.get(str(label))) if isinstance(ratios, dict) else None
            for label in LABELS
        }
        self.risk_ratio = _ratio(payload.get("ratio_confidence"))
        self.confidence = _ratio(payload.get("softmax_confidence"))
        usage = payload.get("makers_models_usage")
        tokens = usage.get("total_tokens") if isinstance(usage, dict) else None
        self.tokens = tokens if type(tokens) is int and tokens >= 0 else None
        self.segments = []
        entries = payload.get("segment_labels")
        saved_count = payload.get("segment_count")
        self.summary_segment_count = (
            saved_count if not isinstance(entries, list) and type(saved_count) is int and saved_count >= 0 else None
        )
        for index, item in enumerate(entries if isinstance(entries, list) else [], 1):
            if not isinstance(item, dict):
                continue
            order, label = item.get("order"), item.get("label")
            position = item.get("position")
            valid_position = (
                isinstance(position, (list, tuple)) and len(position) == 2
                and all(type(bound) is int for bound in position)
                and 0 <= position[0] <= position[1]
            )
            text = item.get("text")
            if source_text is not None and "text" not in item and valid_position and position[1] <= len(source_text):
                text = source_text[position[0]:position[1]]
            self.segments.append(_Segment(
                order if type(order) is int and order > 0 else index,
                label if type(label) is int and label in LABELS else None,
                _ratio(item.get("conf")),
                text if isinstance(text, str) else "",
                tuple(position) if valid_position else None,
            ))
        self.segments.sort(key=lambda segment: segment.order)

    def chapter_record(self, source_text):
        segments = []
        for segment in self.segments:
            entry = {"order": segment.order, "label": segment.label, "conf": segment.confidence}
            if segment.position is not None:
                entry["position"] = list(segment.position)
            # Use offsets only when they reproduce the exact text returned by the API.
            if (
                segment.position is None or segment.position[1] > len(source_text)
                or source_text[segment.position[0]:segment.position[1]] != segment.text
            ):
                entry["text"] = segment.text
            segments.append(entry)
        record = {
            "labels_ratio": {str(label): value for label, value in self.ratios.items() if value is not None},
            "ratio_confidence": self.risk_ratio,
            "softmax_confidence": self.confidence,
            "segment_count": len(self.segments),
            "human_segments": sum(segment.label == 0 for segment in self.segments),
            "ai_segments": sum(segment.label == 1 for segment in self.segments),
            "suspected_ai_segments": sum(segment.label == 2 for segment in self.segments),
            "segment_labels": segments,
        }
        if self.tokens is not None:
            record["makers_models_usage"] = {"total_tokens": self.tokens}
        return record


class _RatioRing(QWidget):
    def __init__(self, ratios):
        super().__init__()
        self.ratios = ratios
        self.setFixedSize(128, 128)
        self.setAccessibleName("人工、疑似 AI、AI 特征占比")

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(10, 10, -10, -10)
        painter.setPen(QPen(QColor(TRACK_COLOR), 13))
        painter.drawEllipse(rect)
        total = sum(value for value in self.ratios.values() if value is not None)
        # Reconcile rounding only when all three reported parts add up to a whole.
        scale = total if None not in self.ratios.values() and abs(total - 1) < 0.005 else 1
        if total <= scale:
            start = 90 * 16
            for label, value in self.ratios.items():
                span = round(360 * 16 * (value or 0) / scale)
                if span:
                    painter.setPen(QPen(QColor(LABELS[label][1]), 13, Qt.SolidLine, Qt.FlatCap))
                    painter.drawArc(rect, start, -span)
                    start -= span

        painter.setPen(QColor("#f1f2f4"))
        font = painter.font()
        font.setPointSize(17)
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(QRectF(0, 35, self.width(), 31), Qt.AlignCenter, _percent(self.ratios[1]))
        font.setPointSize(10)
        font.setBold(False)
        painter.setFont(font)
        painter.setPen(QColor("#b2b8c3"))
        painter.drawText(QRectF(0, 66, self.width(), 21), Qt.AlignCenter, "AI 特征")


class _DistributionBar(QWidget):
    def __init__(self, segments):
        super().__init__()
        self.segments = segments
        self.total_chars = sum(len(segment.text) for segment in segments)
        self.setFixedHeight(14)
        self.setAccessibleName("片段分布")
        self.setToolTip(
            "从左到右按接口返回的片段顺序排列，宽度按片段字符数计算。"
            if self.total_chars else "接口没有返回可绘制的片段原文。"
        )

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect())
        track = QPainterPath()
        track.addRoundedRect(rect, 4, 4)
        painter.fillPath(track, QColor(TRACK_COLOR))
        if not self.total_chars:
            return
        painter.setClipPath(track)
        offset = 0
        for segment in self.segments:
            end = offset + len(segment.text)
            color = LABELS.get(segment.label, UNKNOWN_LABEL)[1]
            left = round(rect.width() * offset / self.total_chars)
            right = round(rect.width() * end / self.total_chars)
            if right > left:
                painter.fillRect(QRectF(left, 0, right - left, rect.height()), QColor(color))
            offset = end


def _label(text, name=""):
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    if name:
        label.setObjectName(name)
    return label


class ZhuqueReportDialog(QDialog):
    optimization_requested = Signal(str)
    redetection_requested = Signal()

    def __init__(
        self, report, title, *, is_merge, checked_at, text_chars, stale=False,
        history=False, source_text="", parent=None,
    ):
        super().__init__(parent)
        self.report = report
        self.text_chars = text_chars
        self.source_text = str(source_text or "")
        self.setObjectName("zhuque_report")
        self.setWindowTitle("朱雀 AI 检测报告")
        self.setMinimumSize(610, 545)
        self.resize(800, 690)
        self.setStyleSheet("""
            QDialog#zhuque_report { background: #191b20; }
            QDialog#zhuque_report QLabel { background: transparent; color: #edf0f4; }
            QDialog#zhuque_report QLabel#report_title { font-size: 19px; font-weight: 700; }
            QDialog#zhuque_report QLabel#report_section { font-size: 14px; font-weight: 600; }
            QDialog#zhuque_report QLabel#report_meta { color: #aeb5c0; }
            QDialog#zhuque_report QTableWidget {
                background: #1d2026; alternate-background-color: #22262e; color: #edf0f4;
                border: 1px solid #343944; border-radius: 5px; gridline-color: #343944;
                selection-background-color: #34465d; selection-color: #ffffff;
            }
            QDialog#zhuque_report QTableWidget::item { padding: 0 7px; }
            QDialog#zhuque_report QHeaderView::section {
                background: #292d36; color: #e0e4ea; padding: 5px 7px; border: none;
            }
            QDialog#zhuque_report QPlainTextEdit {
                background: #1d2026; color: #edf0f4; border: 1px solid #343944;
                border-radius: 5px; padding: 6px;
            }
        """)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 12)
        root.setSpacing(8)
        heading = _label(title or "朱雀 AI 检测报告", "report_title")
        heading.setWordWrap(True)
        heading_row = QHBoxLayout()
        heading_row.addWidget(heading, 1)
        self.redetect_button = QPushButton("重新检测")
        self.redetect_button.setObjectName("ghost")
        self.redetect_button.setToolTip("对本报告所属章节的当前正文重新检测，不复用历史结果")
        self.redetect_button.clicked.connect(self.redetection_requested.emit)
        heading_row.addWidget(self.redetect_button, 0, Qt.AlignTop)
        root.addLayout(heading_row)
        mode = "整章检测" if is_merge else "分段检测"
        if history:
            mode += "（历史结果）"
        root.addWidget(_label(f"{mode}  ·  {checked_at}  ·  {text_chars:,} 字符", "report_meta"))
        if stale:
            root.addWidget(_label("本报告对应原送检版本，未写入当前章节。", "report_meta"))

        overview = QHBoxLayout()
        overview.setSpacing(18)
        overview.addWidget(_RatioRing(report.ratios), 0, Qt.AlignVCenter)
        legend = QGridLayout()
        legend.setHorizontalSpacing(10)
        for row, (label, (name, color)) in enumerate(LABELS.items()):
            swatch = QWidget()
            swatch.setFixedSize(10, 10)
            swatch.setStyleSheet(f"background: {color}; border-radius: 2px;")
            legend.addWidget(swatch, row, 0, Qt.AlignVCenter)
            legend.addWidget(_label(name), row, 1)
            legend.addWidget(_label(_percent(report.ratios[label])), row, 2, Qt.AlignRight)
        overview.addLayout(legend)
        overview.addStretch(1)
        metrics = QGridLayout()
        metrics.setHorizontalSpacing(14)
        for row, (label, value) in enumerate((
            ("整体风险占比", _percent(report.risk_ratio)),
            ("整体置信度", _percent(report.confidence)),
            ("Makers 用量", f"{report.tokens:,} tokens" if report.tokens is not None else "未返回"),
        )):
            metrics.addWidget(_label(label, "report_meta"), row, 0)
            metrics.addWidget(_label(value), row, 1, Qt.AlignRight)
        overview.addLayout(metrics)
        root.addLayout(overview)

        root.addWidget(_label("片段分布", "report_section"))
        root.addWidget(_DistributionBar(report.segments))

        toolbar = QHBoxLayout()
        toolbar.addWidget(_label("片段解析", "report_section"))
        self.count_label = _label("", "report_meta")
        toolbar.addWidget(self.count_label)
        toolbar.addStretch(1)
        self.label_filter = WideComboBox()
        self.label_filter.setAccessibleName("按片段分类筛选")
        self.label_filter.addItem("全部分类", None)
        for label in (1, 2, 0):
            self.label_filter.addItem(LABELS[label][0], label)
        self.label_filter.setMinimumWidth(118)
        self.label_filter.setEnabled(bool(report.segments))
        toolbar.addWidget(self.label_filter)
        root.addLayout(toolbar)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(("片段", "分类", "字符数", "占正文", "置信度", "原文预览"))
        self.table.horizontalHeaderItem(3).setToolTip("片段字符数 ÷ 送检正文字符数")
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(29)
        header = self.table.horizontalHeader()
        for column in range(5):
            header.setSectionResizeMode(column, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.Stretch)
        root.addWidget(self.table, 3)

        self.detail_title = _label("检测片段详情", "report_section")
        root.addWidget(self.detail_title)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setMinimumHeight(78)
        self.detail.setAccessibleName("检测片段原文")
        root.addWidget(self.detail, 2)

        buttons = QDialogButtonBox()
        self.combined_optimize_button = buttons.addButton(
            "结构+表达优化", QDialogButtonBox.ActionRole
        )
        self.combined_optimize_button.setToolTip(
            "一次调用按 story-deslop 与 Humanizer-zh 方法逐段审查结构和表达"
        )
        self.combined_optimize_button.clicked.connect(
            lambda: self.optimization_requested.emit("combined")
        )
        has_risk_segments = any(
            segment.label in (1, 2) and segment.text for segment in report.segments
        )
        self.combined_optimize_button.setEnabled(
            bool(self.source_text and has_risk_segments and not stale)
        )
        close = buttons.addButton("关闭", QDialogButtonBox.RejectRole)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        self.label_filter.currentIndexChanged.connect(self._populate_table)
        self.table.itemSelectionChanged.connect(self._show_segment)
        self._populate_table()
        close.setFocus()

    def set_redetection_running(self, running):
        self.redetect_button.setEnabled(not running)
        self.redetect_button.setText("检测中…" if running else "重新检测")

    def _populate_table(self):
        label = self.label_filter.currentData()
        all_segments = self.report.segments
        self.visible_segments = [segment for segment in all_segments if label is None or segment.label == label]
        count = len(self.visible_segments)
        if self.report.summary_segment_count is not None:
            count_text = f"共 {self.report.summary_segment_count} 个片段，旧报告未保存明细"
        elif label is not None:
            count_text = f"{count} / {len(all_segments)} 个片段"
        else:
            count_text = f"共 {count} 个片段"
        self.count_label.setText(count_text)
        self.table.blockSignals(True)
        self.table.clearContents()
        self.table.setRowCount(count)
        for row, segment in enumerate(self.visible_segments):
            name, color = LABELS.get(segment.label, UNKNOWN_LABEL)
            preview = " ".join(segment.text[:180].split())
            if len(segment.text) > 180:
                preview += "…"
            chars = len(segment.text)
            coverage = chars / self.text_chars if segment.text and self.text_chars else None
            values = (str(segment.order), name, f"{chars:,}" if segment.text else "未返回",
                      _percent(coverage), _percent(segment.confidence), preview)
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 1:
                    item.setForeground(QColor(color))
                if column in (0, 2, 3, 4):
                    item.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(row, column, item)
        if count:
            self.table.selectRow(0)
            self.table.scrollToTop()
        self.table.blockSignals(False)
        self._show_segment()

    def _show_segment(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            self.detail_title.setText("检测片段详情")
            self.detail.clear()
            if self.report.summary_segment_count is not None:
                message = "旧版报告只保存了汇总，未保存片段原文。"
            else:
                message = "没有符合筛选条件的片段。" if self.report.segments else "接口未返回片段详情。"
            self.detail.setPlaceholderText(message)
            return
        segment = self.visible_segments[rows[0].row()]
        name = LABELS.get(segment.label, UNKNOWN_LABEL)[0]
        position = f"  ·  接口位置 {segment.position[0]}–{segment.position[1]}" if segment.position else ""
        self.detail_title.setText(f"片段 {segment.order}  ·  {name}  ·  置信度 {_percent(segment.confidence)}{position}")
        self.detail.setPlaceholderText("接口未返回此片段的原文。")
        self.detail.setPlainText(segment.text)
