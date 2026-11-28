import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from gpt_desktop.core import normalize_config
from gpt_desktop.novel_workflow_models import (
    CHAPTER_ACTION_WORKFLOW_KEYS,
    CHAPTER_PLAN_WORKFLOW_KEYS,
    NOVEL_WORKFLOW_OPTIONS,
    WIZARD_STEP_WORKFLOW_KEYS,
    NovelWorkflowModelsDialog,
    resolve_workflow_selection,
)


_QT_APP = QApplication.instance() or QApplication([])


class NovelWorkflowModelsTests(unittest.TestCase):
    def setUp(self):
        self.provider_a = {
            "id": "provider-a",
            "name": "厂商 A",
            "base_url": "https://a.example",
            "api_key": "key-a",
        }
        self.provider_b = {
            "id": "provider-b",
            "name": "厂商 B",
            "base_url": "https://b.example",
            "api_key": "key-b",
        }
        self.config = {
            "providers": [self.provider_a, self.provider_b],
            "model_cache": {
                "provider-a": ["model-a1", "model-a2"],
                "provider-b": ["model-b1"],
            },
            "novel": {
                "provider_id": "provider-a",
                "model": "model-a1",
                "workflow_models": {},
            },
        }

    def test_workflow_list_contains_the_eleven_approved_stages(self):
        self.assertEqual(len(NOVEL_WORKFLOW_OPTIONS), 11)
        self.assertEqual(
            WIZARD_STEP_WORKFLOW_KEYS,
            {
                "premise": "wizard_story",
                "bible": "wizard_bible",
                "stage_plan": "wizard_stage_plan",
            },
        )
        self.assertEqual(
            CHAPTER_ACTION_WORKFLOW_KEYS,
            {
                "draft": "prose_expansion",
                "prose_review": "prose_review",
                "memory_finalize": "chapter_memory",
                "memory_repair": "chapter_status_repair",
                "memory_reconcile": "ten_chapter_reconciliation",
            },
        )
        self.assertEqual(
            CHAPTER_PLAN_WORKFLOW_KEYS,
            {
                "event_placement": "chapter_plan_event_placement",
                "outline_generation": "chapter_plan_outline_generation",
            },
        )

    def test_configured_workflow_selection_overrides_default(self):
        self.config["novel"]["workflow_models"] = {
            "prose_expansion": {
                "provider_id": "provider-b",
                "model": "model-b1",
            },
        }

        provider, model, error = resolve_workflow_selection(
            self.config,
            "prose_expansion",
            (self.provider_a, "model-a1", ""),
        )

        self.assertIs(provider, self.provider_b)
        self.assertEqual(model, "model-b1")
        self.assertEqual(error, "")

    def test_unconfigured_or_removed_workflow_uses_default(self):
        fallback = (self.provider_a, "model-a2", "")
        for selection in (
            {},
            {"provider_id": "missing", "model": "model-x"},
            {"provider_id": "provider-b", "model": ""},
        ):
            with self.subTest(selection=selection):
                self.config["novel"]["workflow_models"] = {
                    "chapter_plan_event_placement": selection
                }
                provider, model, error = resolve_workflow_selection(
                    self.config, "chapter_plan_event_placement", fallback
                )
                self.assertIs(provider, self.provider_a)
                self.assertEqual(model, "model-a2")
                self.assertEqual(error, "")

    def test_legacy_chapter_plan_selection_applies_to_both_new_stages(self):
        self.config["novel"]["workflow_models"] = {
            "chapter_plan": {"provider_id": "provider-b", "model": "model-b1"},
        }
        fallback = (self.provider_a, "model-a1", "")

        for workflow_key in CHAPTER_PLAN_WORKFLOW_KEYS.values():
            with self.subTest(workflow_key=workflow_key):
                provider, model, error = resolve_workflow_selection(
                    self.config, workflow_key, fallback
                )
                self.assertIs(provider, self.provider_b)
                self.assertEqual(model, "model-b1")
                self.assertEqual(error, "")

    def test_stage_specific_selection_overrides_legacy_chapter_plan_selection(self):
        self.config["novel"]["workflow_models"] = {
            "chapter_plan": {"provider_id": "provider-a", "model": "model-a2"},
            "chapter_plan_outline_generation": {
                "provider_id": "provider-b",
                "model": "model-b1",
            },
        }
        provider, model, error = resolve_workflow_selection(
            self.config,
            "chapter_plan_outline_generation",
            (self.provider_a, "model-a1", ""),
        )

        self.assertIs(provider, self.provider_b)
        self.assertEqual(model, "model-b1")
        self.assertEqual(error, "")

    def test_missing_default_reports_configuration_error(self):
        provider, model, error = resolve_workflow_selection(
            self.config,
            "chapter_plan_outline_generation",
            (None, "", ""),
        )
        self.assertIsNone(provider)
        self.assertEqual(model, "")
        self.assertTrue(error)

    def test_dialog_returns_only_explicit_cached_choices(self):
        dialog = NovelWorkflowModelsDialog(self.config)
        self.addCleanup(dialog.deleteLater)

        provider_combo, model_combo = dialog._rows["prose_expansion"]
        provider_combo.setCurrentIndex(provider_combo.findData("provider-b"))
        model_combo.setCurrentIndex(model_combo.findData("model-b1"))
        plan_provider_combo, plan_model_combo = dialog._rows[
            "chapter_plan_outline_generation"
        ]
        plan_provider_combo.setCurrentIndex(plan_provider_combo.findData("provider-b"))
        plan_model_combo.setCurrentIndex(plan_model_combo.findData("model-b1"))

        saved = dialog.workflow_models()
        self.assertEqual(
            saved["prose_expansion"],
            {"provider_id": "provider-b", "model": "model-b1"},
        )
        self.assertEqual(
            saved["chapter_plan_outline_generation"],
            {"provider_id": "provider-b", "model": "model-b1"},
        )

    def test_dialog_seeds_both_chapter_plan_stages_from_legacy_selection(self):
        self.config["novel"]["workflow_models"] = {
            "chapter_plan": {"provider_id": "provider-b", "model": "model-b1"},
        }
        dialog = NovelWorkflowModelsDialog(self.config)
        self.addCleanup(dialog.deleteLater)

        for workflow_key in CHAPTER_PLAN_WORKFLOW_KEYS.values():
            provider_combo, model_combo = dialog._rows[workflow_key]
            self.assertEqual(provider_combo.currentData(), "provider-b")
            self.assertEqual(model_combo.currentData(), "model-b1")
        saved = dialog.workflow_models()
        for workflow_key in CHAPTER_PLAN_WORKFLOW_KEYS.values():
            self.assertEqual(
                saved[workflow_key],
                {"provider_id": "provider-b", "model": "model-b1"},
            )

    def test_config_normalization_keeps_only_complete_workflow_choices(self):
        config = normalize_config({
            "providers": [self.provider_a],
            "novel": {
                "workflow_models": {
                    "prose_expansion": {
                        "provider_id": " provider-a ",
                        "model": " model-a1 ",
                    },
                    "chapter_plan": {"provider_id": "provider-a", "model": ""},
                    "bad_entry": "invalid",
                },
            },
        })
        self.assertEqual(
            config["novel"]["workflow_models"],
            {"prose_expansion": {"provider_id": "provider-a", "model": "model-a1"}},
        )


if __name__ == "__main__":
    unittest.main()
