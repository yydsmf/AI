from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFrame,
    QGridLayout,
    QLabel,
    QSizePolicy,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from .core import get_provider
from .widgets import WideComboBox


NOVEL_WORKFLOW_OPTIONS = (
    ("wizard_story", "向导第一步：故事定位"),
    ("wizard_bible", "向导第二步：故事底盘"),
    ("wizard_stage_plan", "向导第三步：十万字阶段规划"),
    ("chapter_plan_event_placement", "AI章节规划：阶段事件定位"),
    ("chapter_plan_outline_generation", "AI章节规划：章节提纲生成"),
    ("prose_expansion", "正文扩写"),
    ("prose_review", "正文审读／修补"),
    ("chapter_memory", "章节资料与长期记忆整理"),
    ("chapter_status_repair", "章节状态修复"),
    ("ten_chapter_reconciliation", "十章边界对账"),
    ("volume_continuation", "续卷流程"),
)

WIZARD_STEP_WORKFLOW_KEYS = {
    "premise": "wizard_story",
    "bible": "wizard_bible",
    "stage_plan": "wizard_stage_plan",
}

CHAPTER_PLAN_WORKFLOW_KEYS = {
    "event_placement": "chapter_plan_event_placement",
    "outline_generation": "chapter_plan_outline_generation",
}

CHAPTER_ACTION_WORKFLOW_KEYS = {
    "draft": "prose_expansion",
    "prose_review": "prose_review",
    "memory_finalize": "chapter_memory",
    "memory_repair": "chapter_status_repair",
    "memory_reconcile": "ten_chapter_reconciliation",
}


def resolve_workflow_selection(config, workflow_key, fallback_selection):
    config = config if isinstance(config, dict) else {}
    novel_config = config.get("novel", {})
    workflow_models = (
        novel_config.get("workflow_models", {})
        if isinstance(novel_config, dict) else {}
    )
    selections = []
    if isinstance(workflow_models, dict):
        selections.append(workflow_models.get(workflow_key, {}))
        if workflow_key in CHAPTER_PLAN_WORKFLOW_KEYS.values():
            selections.append(workflow_models.get("chapter_plan", {}))
    for selection in selections:
        if not isinstance(selection, dict):
            continue
        provider_id = str(selection.get("provider_id", "") or "").strip()
        model = str(selection.get("model", "") or "").strip()
        provider = get_provider(config, provider_id) if provider_id and model else None
        if provider:
            return provider, model, ""

    if isinstance(fallback_selection, tuple) and len(fallback_selection) == 3:
        provider, model, error = fallback_selection
        if provider and str(model or "").strip() and not error:
            return provider, str(model).strip(), ""
        if error:
            return provider, str(model or ""), error
    return None, "", "请先选择厂商和模型。"


class NovelWorkflowModelsDialog(QDialog):
    def __init__(self, config, parent=None):
        super().__init__(parent)
        self.setWindowTitle("流程模型")
        self.setMinimumSize(760, 480)
        self.resize(840, 610)
        self._config = config if isinstance(config, dict) else {}
        self._rows = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(8)

        row_host = QWidget()
        row_host.setObjectName("workflow_models_content")
        content_layout = QVBoxLayout(row_host)
        content_layout.setContentsMargins(2, 2, 2, 2)
        content_layout.setSpacing(6)

        header = QWidget()
        header_layout = QGridLayout(header)
        header_layout.setContentsMargins(8, 0, 8, 0)
        header_layout.setHorizontalSpacing(10)
        header_layout.setVerticalSpacing(0)
        for column, title in enumerate(("流程", "厂商", "模型")):
            label = QLabel(title)
            label.setObjectName("workflow_model_header")
            header_layout.addWidget(label, 0, column)
        header_layout.setColumnStretch(0, 22)
        header_layout.setColumnStretch(1, 22)
        header_layout.setColumnStretch(2, 34)
        content_layout.addWidget(header)

        novel = self._config.get("novel", {})
        novel = novel if isinstance(novel, dict) else {}
        saved = novel.get("workflow_models", {})
        saved = saved if isinstance(saved, dict) else {}
        legacy_chapter_plan = saved.get("chapter_plan", {})
        legacy_chapter_plan = (
            legacy_chapter_plan if isinstance(legacy_chapter_plan, dict) else {}
        )
        providers = self._config.get("providers", [])
        providers = [item for item in providers if isinstance(item, dict)] if isinstance(providers, list) else []

        for workflow_key, label in NOVEL_WORKFLOW_OPTIONS:
            value = saved.get(workflow_key, {})
            value = value if isinstance(value, dict) else {}
            if workflow_key in CHAPTER_PLAN_WORKFLOW_KEYS.values() and not value:
                value = legacy_chapter_plan
            provider_id = str(value.get("provider_id", "") or "").strip()
            model = str(value.get("model", "") or "").strip()

            row = QFrame()
            row.setObjectName("workflow_model_row")
            row.setFixedHeight(46)
            row.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            row_layout = QGridLayout(row)
            row_layout.setContentsMargins(8, 4, 8, 4)
            row_layout.setHorizontalSpacing(10)
            row_layout.setVerticalSpacing(0)

            name_label = QLabel(label)
            name_label.setObjectName("workflow_model_name")
            name_label.setWordWrap(False)

            provider_combo = WideComboBox()
            provider_combo.addItem("跟随当前小说模型", "")
            for provider in providers:
                pid = str(provider.get("id", "") or "").strip()
                if pid:
                    provider_combo.addItem(str(provider.get("name", "未命名") or "未命名"), pid)
            provider_index = provider_combo.findData(provider_id)
            provider_combo.setCurrentIndex(provider_index if provider_index >= 0 else 0)

            model_combo = WideComboBox()
            model_combo.setMinimumContentsLength(16)
            self._rows[workflow_key] = (provider_combo, model_combo)
            provider_combo.currentIndexChanged.connect(
                lambda _index, key=workflow_key: self._populate_models(key)
            )
            self._populate_models(workflow_key, model)

            row_layout.addWidget(name_label, 0, 0)
            row_layout.addWidget(provider_combo, 0, 1)
            row_layout.addWidget(model_combo, 0, 2)
            row_layout.setColumnStretch(0, 22)
            row_layout.setColumnStretch(1, 22)
            row_layout.setColumnStretch(2, 34)
            content_layout.addWidget(row)

        content_layout.addStretch(1)
        row_host.setStyleSheet(
            "QWidget#workflow_models_content { background: transparent; border: none; }"
            "QLabel#workflow_model_header { color: #9da3ad; font-size: 12px;"
            " font-weight: 600; padding: 0 0 2px 0; }"
            "QFrame#workflow_model_row { background: #22252b; border: 1px solid #3a3f49;"
            " border-radius: 5px; }"
            "QFrame#workflow_model_row:hover { background: #292f38; border-color: #687488; }"
            "QLabel#workflow_model_name { color: #d9dde4; font-weight: 600;"
            " background: transparent; border: none; }"
        )

        scroll = QScrollArea()
        scroll.setObjectName("workflow_models_scroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet(
            "QScrollArea#workflow_models_scroll { background: transparent; border: none; }"
            "QScrollArea#workflow_models_scroll QWidget { background: transparent; }"
        )
        scroll.setWidget(row_host)
        root.addWidget(scroll, 1)

        buttons = QDialogButtonBox()
        save_button = buttons.addButton("保存", QDialogButtonBox.AcceptRole)
        cancel_button = buttons.addButton("取消", QDialogButtonBox.RejectRole)
        save_button.clicked.connect(self.accept)
        cancel_button.clicked.connect(self.reject)
        root.addWidget(buttons)

    def _populate_models(self, workflow_key, preferred_model=""):
        provider_combo, model_combo = self._rows[workflow_key]
        provider_id = str(provider_combo.currentData() or "").strip()
        model_combo.blockSignals(True)
        model_combo.clear()
        if not provider_id:
            model_combo.addItem("跟随当前小说模型", "")
            model_combo.setEnabled(False)
            model_combo.blockSignals(False)
            return

        model_combo.setEnabled(True)
        cache = self._config.get("model_cache", {})
        cached_models = cache.get(provider_id, []) if isinstance(cache, dict) else []
        models = [str(item).strip() for item in cached_models if str(item).strip()] if isinstance(cached_models, list) else []
        if preferred_model and preferred_model not in models:
            models.insert(0, preferred_model)
        if not models:
            model_combo.addItem("（请先刷新该厂商的模型列表）", "")
            model_combo.setEnabled(False)
        else:
            model_combo.addItem("选择模型", "")
            for model in models:
                model_combo.addItem(model, model)
            index = model_combo.findData(preferred_model)
            model_combo.setCurrentIndex(index if index >= 0 else 0)
        model_combo.blockSignals(False)

    def workflow_models(self):
        result = {}
        for workflow_key, (provider_combo, model_combo) in self._rows.items():
            provider_id = str(provider_combo.currentData() or "").strip()
            model = str(model_combo.currentData() or "").strip()
            if provider_id and model:
                result[workflow_key] = {"provider_id": provider_id, "model": model}
        return result
