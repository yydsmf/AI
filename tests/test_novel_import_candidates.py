import unittest

from gpt_desktop.novel_import import (
    _merge_framework_chapter_plans,
    _apply_import_candidates,
    _candidate_detail_text,
    _candidate_analysis_dossier_text,
    _candidate_analysis_text,
    _extract_import_candidates,
    _extract_structured_framework_chapter_plan,
    _extract_framework_chapter_plan_from_locations,
    _build_local_framework_chapter_plan,
    _extract_framework_planning_parameters,
    _foreshadow_review_chapter_chunks,
    _foreshadow_review_context,
    _foreshadow_review_dossier_text,
    _normalize_ai_candidates,
    _rank_candidate_dossier_characters,
    _parse_framework_explicit_chapter_line,
    _is_framework_scope_title,
)
from gpt_desktop.novel_utils import _new_chapter, _normalize_project
from gpt_desktop.novel_utils import _sanitize_import_candidates_for_long_form


class NovelImportCandidateTests(unittest.TestCase):
    def test_character_age_gender_survive_candidate_review_ranking_and_import(self):
        candidates = _normalize_ai_candidates({
            "characters": [
                {"name": "林澈", "age": "20岁", "gender": "女"},
                {"name": "林澈", "age": "300岁", "gender": "女性"},
            ],
        })

        self.assertEqual(len(candidates["characters"]), 1)
        candidate = candidates["characters"][0]
        self.assertEqual(candidate["age"], "20岁")
        self.assertEqual(candidate["gender"], "女")
        detail = _candidate_detail_text("characters", candidate)
        self.assertIn("年龄：20岁", detail)
        self.assertIn("性别：女", detail)
        self.assertEqual(
            _rank_candidate_dossier_characters({"characters": [{
                "name": "林澈", "age": "20岁", "gender": "女",
            }]}),
            [{"name": "林澈", "age": "20岁", "gender": "女"}],
        )

        project = {
            "characters": [{"id": "character-1", "name": "林澈", "age": "30岁", "gender": ""}],
            "lore": [],
            "foreshadow_items": [],
            "chapters": [],
        }
        _apply_import_candidates(project, candidates, {"characters": [0]})
        self.assertEqual(project["characters"][0]["age"], "30岁")
        self.assertEqual(project["characters"][0]["gender"], "女")

    def test_candidate_and_review_dossiers_keep_complete_input_fields(self):
        text = "开头" + "保留资料" * 1100 + "末尾关键事实。"
        project = {
            **{key: key + text for key in ("bible", "world_rules", "summary", "timeline")},
            "characters": [{"name": "陈序", "notes": "人物" + text}],
            "lore": [{"name": "钟楼", "description": "建筑" + text}],
            "foreshadow_items": [{"name": "钟声", "description": "线索" + text}],
        }
        dossier = _candidate_analysis_dossier_text(project)
        for key in ("bible", "world_rules", "summary", "timeline", "人物", "建筑", "线索"):
            self.assertIn(key + text, dossier)
        self.assertIn("线索" + text, _foreshadow_review_dossier_text(project))

    def test_ai_compact_locations_restore_source_without_returning_outline_text(self):
        text = "\n".join([
            "《测试书》",
            "一些不规则说明",
            "【开篇】",
            "第1节：醒来",
            "主角在雨夜睁开眼。",
            "第2节：出门",
            "主角推门看见陌生人。",
        ])
        plan = _extract_framework_chapter_plan_from_locations(text, [
            {"index": 1, "start_line": "L000004", "end_line": "L000005", "anchor": "第1节：醒来", "characters": ["主角"]},
            {"index": 2, "start_line": "L000006", "end_line": "L000007", "anchor": "第2节：出门", "characters": ["主角", "陌生人"]},
        ])
        self.assertEqual(plan["local_mapping_status"], "mapped_by_ai")
        self.assertEqual([item["title"] for item in plan["chapters"]], ["第1节：醒来", "第2节：出门"])
        self.assertEqual(plan["chapters"][0]["outline"], "主角在雨夜睁开眼。")
        self.assertEqual(plan["chapters"][1]["characters"], ["主角", "陌生人"])
        self.assertNotIn("outline", plan["chapters"][0]["source_location"])

    def test_ai_location_failure_is_pending_not_semantic_generate(self):
        text = "书名：测试\n第一段故事没有明确章节格式。"
        plan = _build_local_framework_chapter_plan(
            text,
            {"chapter_outline_mode": "reuse", "chapter_outline_count": 1},
            [{"index": 1, "start_line": "L009999", "end_line": "L010000"}],
        )
        self.assertEqual(plan["local_mapping_status"], "pending")
        self.assertEqual(plan["semantic_outline_mode"], "reuse")
        self.assertEqual(plan["chapters"], [])

    def test_ai_location_anchor_mismatch_is_unresolved(self):
        plan = _extract_framework_chapter_plan_from_locations(
            "第1节：醒来\n主角睁开眼。",
            [{
                "index": 1,
                "start_line": "L000001",
                "end_line": "L000002",
                "anchor": "第1节：出门",
            }],
        )
        self.assertEqual(plan["local_mapping_status"], "pending")
        self.assertEqual(plan["unresolved_chapters"], [1])

    def test_local_recovery_clears_locator_failure_and_keeps_ai_characters(self):
        text = "\n".join([
            "第一阶段：开局（第001-001章，约五千字）",
            "第001章",
            "主角在雨夜醒来，林晚站在门外。",
        ])
        plan = _build_local_framework_chapter_plan(
            text,
            {"chapter_outline_mode": "reuse", "chapter_outline_count": 1},
            [{
                "index": 1,
                "start_line": "L000003",
                "end_line": "L000003",
                "anchor": "并不存在的锚点",
                "characters": ["主角", "林晚"],
            }],
        )
        self.assertEqual(plan["local_mapping_status"], "mapped")
        self.assertEqual(plan["unresolved_chapters"], [])
        self.assertEqual(plan["chapters"][0]["characters"], ["主角", "林晚"])

    def test_merge_does_not_keep_unresolved_for_locally_recovered_chapter(self):
        merged = _merge_framework_chapter_plans(
            {
                "chapters": [{
                    "index": 1,
                    "title": "AI短锚点",
                    "outline": "",
                }],
                "local_mapping_status": "pending",
                "unresolved_chapters": [1],
            },
            {
                "chapters": [{
                    "index": 1,
                    "title": "",
                    "outline": "原始章节细纲。",
                }],
                "local_mapping_status": "mapped",
                "unresolved_chapters": [],
            },
        )
        self.assertEqual(merged["local_mapping_status"], "mapped")
        self.assertEqual(merged["unresolved_chapters"], [])
        self.assertEqual(merged["chapters"][0]["title"], "AI短锚点")
        self.assertEqual(merged["chapters"][0]["outline"], "原始章节细纲。")

    def test_semantic_ai_anchor_titles_survive_number_only_source_headings(self):
        text = "\n".join([
            "第一阶段：开局（第001-002章）",
            "第001章",
            "江夜在觉醒台上取回前世记忆。",
            "第002章",
            "林晚照站到江夜身旁。",
        ])
        plan = _build_local_framework_chapter_plan(
            text,
            {"chapter_outline_mode": "reuse", "chapter_outline_count": 2},
            [
                {"index": 1, "start_line": "L000002", "end_line": "L000003",
                 "anchor": "觉醒日取回力量", "characters": ["江夜"]},
                {"index": 2, "start_line": "L000004", "end_line": "L000005",
                 "anchor": "林晚照站到身旁", "characters": ["江夜", "林晚照"]},
            ],
        )
        self.assertEqual(plan["local_mapping_status"], "mapped")
        self.assertEqual(
            [item["title"] for item in plan["chapters"]],
            ["觉醒日取回力量", "林晚照站到身旁"],
        )
    def test_number_only_chapter_headings_keep_original_outline_without_fake_title(self):
        plan = _extract_structured_framework_chapter_plan("第一阶段：旧城醒龙（第001-002章，约一万字）\n第001章\n江夜在觉醒台上取回前世记忆，实际仍是无极境。\n第002章\n林晚照站到江夜身旁，教官收回了轻蔑的话。")
        self.assertEqual([c["index"] for c in plan["chapters"]], [1, 2])
        self.assertEqual([c["title"] for c in plan["chapters"]], ["", ""])
        self.assertEqual(plan["chapters"][0]["outline"], "江夜在觉醒台上取回前世记忆，实际仍是无极境。")
        self.assertEqual(len(plan["stages"][0]["events"]), 2)
        self.assertEqual(plan["stages"][0]["name"], "第一阶段：旧城醒龙")

    def test_repeated_stage_overview_and_detailed_outlines_do_not_duplicate_stages(self):
        text = "\n".join([
            "第一阶段：旧城醒龙（第001-002章，约一万字）", "江夜醒来，林晚照逐渐相信他。",
            "第一阶段落点：教官不再轻视他。", "第二阶段：天门入世（第003-004章，约一万字）",
            "江夜打开了城外的天门。", "二、主要人物", "姓名：江夜",
            "《天门开时我无敌》第一阶段：旧城醒龙", "第一阶段：旧城醒龙",
            "每章约五千字正文容量，以下为可直接扩写的故事提纲。",
            "第001章", "江夜醒来。", "第002章", "林晚照相信了他。",
            "《天门开时我无敌》第二阶段：天门入世", "第二阶段：天门入世",
            "第003章", "江夜走到天门前。", "第004章", "门后的声音喊出了他的名字。",
        ])
        plan = _extract_structured_framework_chapter_plan(text)
        self.assertEqual([(s["start_chapter"], s["end_chapter"]) for s in plan["stages"]], [(1, 2), (3, 4)])
        self.assertEqual([len(s["events"]) for s in plan["stages"]], [2, 2])
        self.assertEqual(plan["chapters"][1]["outline"], "林晚照相信了他。")
        self.assertIn("教官不再轻视他", plan["stages"][0]["summary"])
        self.assertNotIn("天门入世", plan["stages"][0]["summary"])
        self.assertNotIn("姓名", plan["stages"][1]["summary"])

    def test_title_only_chapters_do_not_become_fake_imported_outlines(self):
        plan = _extract_structured_framework_chapter_plan("第001章\n第2章：病房来客")
        self.assertEqual([c["outline"] for c in plan["chapters"]], ["", ""])

    def test_chinese_chapter_word_size_and_full_book_declaration(self):
        result = _extract_framework_planning_parameters("正文规划为五个阶段、100章，约50万字。\n每章约五千字正文容量，以下为可直接扩写的故事提纲。")
        self.assertEqual(result, {"target_words": 500000, "average_chapter_words": 5000, "total_chapter_count": 100})

    def test_partial_stage_count_does_not_override_full_book_word_sizes(self):
        text = "全书约50万字，每章约5000字。\n第一阶段：开局\n章节范围：第1-20章\n1. 江夜醒来。"
        result = _extract_framework_planning_parameters(text)
        self.assertEqual(result["target_words"], 500000)
        self.assertEqual(result["average_chapter_words"], 5000)
        self.assertNotIn("total_chapter_count", result)

    def test_stage_realm_climax_and_hook_notes_survive_event_extraction(self):
        text = "第一阶段：旧城醒龙\n阶段境界：公开淬骨，实际无极。\n章节范围：第1-2章\n主要剧情\n1. 江夜走到觉醒台上。\n2. 林晚照向他走来。\n阶段高潮\n教官不再敢开口。\n结尾钩子\n天门里有人叫出了夜帝。"
        stage = _extract_structured_framework_chapter_plan(text)["stages"][0]
        self.assertEqual(len(stage["events"]), 2)
        self.assertIn("实际无极", stage["summary"])
        self.assertIn("教官不再敢开口", stage["summary"])
        self.assertIn("天门里有人叫出了夜帝", stage["summary"])

    def test_partial_title_list_does_not_replace_stage_story_events(self):
        plan = _extract_structured_framework_chapter_plan("\n".join([
            "第一阶段：医圣苏醒", "章节：第1—3章", "主要剧情",
            "1. 他在病房醒来。", "2. 他发现旧伤尚未痊愈。", "3. 他救醒邻床老人。",
            "六、开篇建议标题", "第1章：归来", "第2章：病房里的老人",
        ]))
        self.assertEqual(len(plan["stages"]), 1)
        self.assertEqual([e["text"] for e in plan["stages"][0]["events"]],
                         ["他在病房醒来。", "他发现旧伤尚未痊愈。", "他救醒邻床老人。"])

    def test_partial_chapter_outlines_do_not_hide_remaining_stage_events(self):
        plan = _extract_structured_framework_chapter_plan("\n".join([
            "第一阶段：归来", "章节：第1—3章",
            "1. 他醒来。", "2. 她赶到病房。", "3. 老人忽然倒下。",
            "六、开篇细纲", "第1章《归来》他醒来后走出病房，想起失去的千年。",
        ]))
        self.assertEqual(len(plan["stages"][0]["events"]), 3)
        self.assertIn("走出病房", plan["chapters"][0]["outline"])

    def test_final_stage_is_not_replaced_by_later_relationship_ranges(self):
        plan = _extract_structured_framework_chapter_plan("\n".join([
            "第一阶段：两界之门", "章节：第1—2章", "1. 遗迹里的门打开了。",
            "2. 病人喊出了医圣的名字。", "五、整体节奏", "感情节奏",
            "1—2章：两人互相信任。", "六、建议标题", "第1章：门外来客",
        ]))
        self.assertEqual(plan["stages"][0]["name"], "第一阶段：两界之门")
        self.assertEqual(len(plan["stages"][0]["events"]), 2)
        self.assertEqual(plan["stages"][0]["events"][-1]["text"], "病人喊出了医圣的名字。")

    def test_framework_sizes_read_book_not_stage_words(self):
        text = "全书计划约50万字，250章，每章约2000字。\n第一阶段：苏醒\n章节：第1—25章\n字数：约5万字"
        self.assertEqual(_extract_framework_planning_parameters(text), {
            "target_words": 500000, "average_chapter_words": 2000, "total_chapter_count": 250,
        })

    def test_framework_sizes_support_split_declarations(self):
        self.assertEqual(_extract_framework_planning_parameters(
            "总字数：500,000字\n总章节数：250章\n单章目标字数：2000字"
        ), {"target_words": 500000, "total_chapter_count": 250, "average_chapter_words": 2000})

    def test_framework_sizes_derive_missing_average_from_explicit_count(self):
        result = _extract_framework_planning_parameters("全书约50万字\n总章数：250章")
        self.assertEqual(result["average_chapter_words"], 2000)

    def test_framework_sizes_do_not_invent_book_words_from_stage_word_label(self):
        result = _extract_framework_planning_parameters("第一阶段：开局\n字数：5万字\n每阶段25章")
        self.assertNotIn("target_words", result)
        self.assertNotIn("total_chapter_count", result)

    def test_framework_explicit_count_wins_over_word_ratio(self):
        result = _extract_framework_planning_parameters("全书约50万字，170章，每章约3000字。")
        self.assertEqual(result["total_chapter_count"], 170)

    def test_framework_plan_keeps_ai_stages_when_source_has_no_explicit_stage_ranges(self):
        ai_plan = {
            "summary": "全书分三阶段推进。",
            "stages": [{
                "id": "S01",
                "name": "开篇试探",
                "start_chapter": 1,
                "end_chapter": 10,
                "events": [{"id": "S01-E01", "order": 1, "text": "主角发现异常。"}],
            }],
            "chapters": [],
        }

        merged = _merge_framework_chapter_plans(ai_plan, {"summary": "", "chapters": [], "stages": []})

        self.assertEqual(merged["stages"], ai_plan["stages"])

    def test_framework_scope_title_detection_distinguishes_single_chapters(self):
        self.assertTrue(_is_framework_scope_title("4—10章：新婚立威"))
        self.assertTrue(_is_framework_scope_title("第51—100章"))
        self.assertTrue(_is_framework_scope_title("字数与章节：第1—20章，约10万字；每章约5000字。"))
        self.assertTrue(_is_framework_scope_title("第二卷：首辅夫人搞钱"))
        self.assertFalse(_is_framework_scope_title("第一章：新婚夜，她被指控通奸"))
        self.assertFalse(_is_framework_scope_title("半日查出三千两亏空"))

    def test_framework_explicit_chapter_parser_supports_bracket_and_colon_titles(self):
        bracket = _parse_framework_explicit_chapter_line("第 1 章《灰烬醒来·早餐店插队》母亲葬礼后的雨夜")
        self.assertEqual(bracket["index"], 1)
        self.assertEqual(bracket["title"], "灰烬醒来·早餐店插队")
        self.assertEqual(bracket["inline_outline"], "母亲葬礼后的雨夜")

        colon = _parse_framework_explicit_chapter_line("第2章：学校的废灵牌")
        self.assertEqual(colon["index"], 2)
        self.assertEqual(colon["title"], "学校的废灵牌")
        self.assertEqual(colon["inline_outline"], "")

    def test_structured_framework_plan_keeps_split_chapter_outlines_and_stage_realms(self):
        lines = [
            "第1阶段：灰烬醒来",
            "字数与章节：第1—20章，约10万字；每章约5000字。",
            "阶段境界：引灵境为男主在这一阶段对外展现的实力境界。",
            "第1阶段章节细纲",
        ]
        for index in range(1, 21):
            title = "灰烬醒来·早餐店插队" if index == 1 else f"灰烬醒来·第{index}章"
            lines.extend([
                f"第{index}章《{title}》",
                (
                    "母亲葬礼后的雨夜，林烬在早餐店替苏晚出头；"
                    "林烬对外展现出的境界，仍是引灵境。"
                ),
            ])

        plan = _extract_structured_framework_chapter_plan("\n".join(lines))

        self.assertEqual(len(plan["chapters"]), 20)
        self.assertEqual(len(plan["stages"]), 1)
        self.assertEqual(plan["chapters"][0]["index"], 1)
        self.assertEqual(plan["chapters"][0]["title"], "灰烬醒来·早餐店插队")
        self.assertIn("引灵境", plan["chapters"][0]["outline"])
        self.assertEqual((plan["stages"][0]["start_chapter"], plan["stages"][0]["end_chapter"]), (1, 20))
        self.assertEqual(len(plan["stages"][0]["events"]), 20)
        self.assertEqual(plan["stages"][0]["events"][0]["order"], 1)
        self.assertIn("引灵境", plan["stages"][0]["events"][0]["text"])

    def test_structured_framework_plan_supports_same_line_outline(self):
        plan = _extract_structured_framework_chapter_plan(
            "\n".join([
                "第一阶段：开局",
                "章节范围：第1到2章",
                "第1章《雨夜醒来》主角在旧宅觉醒，仍对外隐藏真实境界。",
                "第2章：早餐店冲突",
                "主角当众击退挑衅者。",
            ])
        )

        self.assertEqual([item["index"] for item in plan["chapters"]], [1, 2])
        self.assertIn("旧宅觉醒", plan["chapters"][0]["outline"])
        self.assertIn("当众击退", plan["chapters"][1]["outline"])
        self.assertEqual(len(plan["stages"][0]["events"]), 2)

    def test_framework_tables_are_not_forced_into_generic_candidates(self):
        text = """二、主要人物
第二阶段：单元委托与名声扩散
| 姓名 | 身份 | 人物目标 | 隐藏秘密 | 语言风格 | 备注 |
|---|---|---|---|---|---|
| 唐果 | 女主播客户 | 摆脱合同陷阱和情感诈骗 | 她曾配合公司骗过粉丝 | 快语速，外向伪装坚强 | 单元案关键人物 |
| 蒋书宁 | 职场新人 | 证明上司骚扰事实 | 她偷偷录音但不敢拿出来 | 怯弱细声，后期坚定 | 现实向情绪点 |
| 何雅琴 | 豪门原配 | 找丈夫转移资产证据 | 她并不想离婚，只想保住女儿 | 端庄克制，句句留余地 | 展现复杂女性选择 |
设定一
名称
谎言回收店
"""

        candidates = _extract_import_candidates(text)

        self.assertFalse(
            any(
                "原框架明确人物表" in str(item.get("notes", ""))
                for item in candidates["characters"]
                if isinstance(item, dict)
            )
        )

    def test_candidate_analysis_text_includes_linked_characters(self):
        chapter = _new_chapter(0)
        chapter["title"] = "第一章 旧案"
        chapter["outline"] = "赵明进入王城。"
        chapter["text"] = "赵明进入王城，开始追查旧案。"
        chapter["linked_characters"] = ["赵明", "迟到主角"]
        chapter["summary"] = "两人开始调查旧案。"
        project = {"chapters": [chapter]}

        text = _candidate_analysis_text(project, "", [chapter["id"]])

        self.assertIn("关联人物", text)
        self.assertIn("赵明、迟到主角", text)

    def test_candidate_analysis_text_skips_outline_only_planned_chapters(self):
        planned = _new_chapter(0)
        planned["title"] = "第一章 规划"
        planned["outline"] = "这是 AI 章节规划生成的提纲，还没有正文。"
        written = _new_chapter(1)
        written["title"] = "第二章 正文"
        written["outline"] = "已有正文的章节可以进入候选分析。"
        written["text"] = "赵明进入王城，发现旧案告示。"
        project = {"chapters": [planned, written]}

        text = _candidate_analysis_text(project, "", [planned["id"], written["id"]], include_dossier=False)

        self.assertNotIn("第一章 规划", text)
        self.assertNotIn("还没有正文", text)
        self.assertIn("第二章 正文", text)
        self.assertIn("赵明进入王城", text)

    def test_foreshadow_review_uses_existing_items_and_full_chapter_body(self):
        chapter = _new_chapter(0)
        chapter["title"] = "第二章 真相"
        chapter["text"] = "赵明在内库发现调包记录，虎符失踪已经解释清楚。"
        chapter["summary"] = "赵明查明虎符失踪真相。"
        chapter["key_facts"] = "虎符失踪已经由内库调包解释清楚。"
        project = {
            "meta": {"title": "长篇测试"},
            "foreshadow_items": [
                {
                    "name": "虎符失踪",
                    "status": "已埋",
                    "setup_chapter": "第一章 旧案",
                    "payoff_chapter": "",
                    "description": "半枚虎符首次出现。",
                }
            ],
            "chapters": [chapter],
        }

        dossier = _foreshadow_review_dossier_text(project)
        chunks = _foreshadow_review_chapter_chunks(project)
        context = _foreshadow_review_context(project)

        self.assertIn("【现有伏笔列表】", dossier)
        self.assertIn("虎符失踪", dossier)
        self.assertEqual(len(chunks), 1)
        self.assertIn("当前章节标题：第二章 真相", chunks[0]["text"])
        self.assertNotIn("【现有伏笔列表】", chunks[0]["text"])
        self.assertIn("赵明在内库发现调包记录", chunks[0]["text"])
        self.assertNotIn("摘要：", chunks[0]["text"])
        self.assertNotIn("关键事实：", chunks[0]["text"])
        self.assertIn("【章节正文】", context)
        self.assertIn("赵明在内库发现调包记录", context)

    def test_candidate_analysis_text_includes_existing_project_dossier(self):
        chapter = _new_chapter(0)
        chapter["title"] = "第二章 入城"
        chapter["text"] = "赵明继续追查虎符失踪。"
        project = {
            "meta": {"title": "长篇测试", "premise": "旧案重启。"},
            "bible": "核心设定：旧案牵动三代人。",
            "timeline": "第一章旧案重启。",
            "summary": "赵明已经拿到缺页卷宗。",
            "characters": [
                {
                    "name": "赵明",
                    "role": "主角",
                    "goal": "查清旧案",
                    "secret": "",
                    "voice": "克制",
                    "notes": "长期追查旧案，不轻易暴露真实判断。\nAI 分析候选",
                },
            ],
            "lore": [
                {"name": "王城", "type": "地点", "description": "故事主舞台。"},
            ],
            "foreshadow_items": [
                {"name": "虎符失踪", "status": "已埋", "setup_chapter": "第一章", "payoff_chapter": ""},
            ],
            "chapters": [chapter],
        }

        text = _candidate_analysis_text(project, "", [chapter["id"]])

        self.assertIn("【已有项目档案】", text)
        self.assertIn("已有主要人物", text)
        self.assertIn("赵明", text)
        self.assertIn("已有长期备注", text)
        self.assertIn("长期追查旧案", text)
        self.assertNotIn("AI 分析候选", text)
        self.assertIn("已有设定库", text)
        self.assertIn("王城", text)
        self.assertIn("已有伏笔", text)
        self.assertIn("虎符失踪", text)
        self.assertIn("第二章 入城", text)

        body_only = _candidate_analysis_text(project, "", [chapter["id"]], include_dossier=False)
        dossier = _candidate_analysis_dossier_text(project)

        self.assertNotIn("【已有项目档案】", body_only)
        self.assertIn("第二章 入城", body_only)
        self.assertIn("【已有项目档案】", dossier)
        self.assertIn("虎符失踪", dossier)

    def test_ai_analysis_materials_do_not_include_private_global_note(self):
        chapter = _new_chapter(0)
        chapter["title"] = "第一章 入城"
        chapter["outline"] = "赵明进入王城。"
        chapter["text"] = "赵明在王城看见旧案告示。"
        project = {
            "meta": {"title": "长篇测试", "premise": "旧案重启。"},
            "draft_note": "私有备注锚点：这句话不能交给 AI。",
            "bible": "核心设定：旧案牵动三代人。",
            "summary": "赵明已经入城。",
            "foreshadow_items": [
                {"name": "虎符失踪", "status": "已埋", "description": "半枚虎符首次出现。"},
            ],
            "chapters": [chapter],
        }

        candidate_text = _candidate_analysis_text(project, "", [chapter["id"]])
        candidate_dossier = _candidate_analysis_dossier_text(project)
        foreshadow_dossier = _foreshadow_review_dossier_text(project)
        foreshadow_chunks = _foreshadow_review_chapter_chunks(project)
        foreshadow_context = _foreshadow_review_context(project)

        self.assertNotIn("私有备注锚点", candidate_text)
        self.assertNotIn("私有备注锚点", candidate_dossier)
        self.assertNotIn("私有备注锚点", foreshadow_dossier)
        self.assertNotIn("私有备注锚点", foreshadow_context)
        self.assertTrue(foreshadow_chunks)
        self.assertNotIn("私有备注锚点", foreshadow_chunks[0]["text"])

    def test_candidate_analysis_dossier_prioritizes_active_late_character(self):
        characters = [
            {"name": f"路人角色{i:02d}", "role": "", "goal": "", "secret": "", "voice": "", "notes": ""}
            for i in range(45)
        ]
        characters.append({
            "name": "迟到主角",
            "role": "主角",
            "goal": "查明终局真相",
            "secret": "",
            "voice": "克制",
            "notes": "",
        })
        chapters = []
        for i in range(3):
            chapter = _new_chapter(i)
            chapter["title"] = f"第{i + 1}章"
            chapter["linked_characters"] = ["迟到主角"]
            chapter["summary"] = "迟到主角推进主线。"
            chapters.append(chapter)
        project = {"characters": characters, "chapters": chapters}

        dossier = _candidate_analysis_dossier_text(project)

        self.assertIn("迟到主角", dossier)
        self.assertIn("查明终局真相", dossier)
        self.assertNotIn("路人角色44", dossier)

    def test_candidate_analysis_dossier_prioritizes_active_late_lore(self):
        lore = [
            {"name": f"旧设定{i:02d}", "type": "其他", "description": ""}
            for i in range(45)
        ]
        lore.append({
            "name": "终局法庭",
            "type": "地点",
            "description": "审判主线秘密的核心地点。",
        })
        chapters = []
        for i in range(3):
            chapter = _new_chapter(i)
            chapter["title"] = f"第{i + 1}章"
            chapter["summary"] = "众人在终局法庭发现新证据。"
            chapters.append(chapter)
        project = {"lore": lore, "chapters": chapters}

        dossier = _candidate_analysis_dossier_text(project)

        self.assertIn("终局法庭", dossier)
        self.assertIn("审判主线秘密", dossier)
        self.assertNotIn("旧设定44", dossier)

    def test_candidate_analysis_dossier_recalls_lore_from_generic_stage_terms(self):
        chapters = []
        for i in range(3):
            chapter = _new_chapter(i)
            chapter["title"] = f"第{i + 1}章"
            chapter["outline"] = "主角回到主舞台，在朝堂继续调查旧案。"
            chapters.append(chapter)
        project = {
            "lore": [
                {"name": f"普通设定{i:02d}", "type": "地点", "description": "偏远地点，暂不影响主线。"}
                for i in range(45)
            ] + [
                {"name": "王城", "type": "地点", "description": "故事主舞台，朝堂和旧案卷宗都在这里交汇。"},
            ],
            "chapters": chapters,
        }

        dossier = _candidate_analysis_dossier_text(project)

        self.assertIn("王城", dossier)
        self.assertIn("故事主舞台", dossier)
        self.assertNotIn("普通设定44", dossier)

    def test_candidate_analysis_dossier_keeps_lore_description_without_semantic_filtering(self):
        project = {
            "lore": [
                {
                    "name": "慕白资本",
                    "type": "势力",
                    "description": (
                        "慕白资本控制多条融资渠道，是沈家在资本布局中的核心工具，"
                        "本章中苏明宇将项目资料发往慕白资本邮箱，沈慕白追问泄露范围。"
                    ),
                }
            ]
        }

        dossier = _candidate_analysis_dossier_text(project)

        self.assertIn("慕白资本控制多条融资渠道", dossier)
        self.assertIn("发往慕白资本邮箱", dossier)
        self.assertIn("追问泄露范围", dossier)

    def test_candidate_analysis_dossier_prioritizes_open_late_foreshadow(self):
        foreshadows = [
            {
                "name": f"旧线索{i:02d}",
                "status": "已回收",
                "setup_chapter": "第一章",
                "payoff_chapter": f"第{i + 2}章",
                "description": "已处理。",
            }
            for i in range(61)
        ]
        foreshadows.append({
            "name": "终局密钥",
            "status": "已埋",
            "setup_chapter": "第六十章",
            "payoff_chapter": "",
            "description": "仍待回收，关系最终真相。",
        })
        project = {"foreshadow_items": foreshadows}

        dossier = _candidate_analysis_dossier_text(project)

        self.assertIn("终局密钥", dossier)
        self.assertIn("仍待回收", dossier)
        self.assertNotIn("旧线索00", dossier)

    def test_normalize_ai_candidates_merges_duplicate_items_in_same_result(self):
        data = {
            "characters": [
                {
                    "name": "皇上赵明",
                    "role": "皇帝",
                    "goal": "",
                    "notes": "旧候选",
                },
                {
                    "name": "赵明",
                    "role": "皇帝",
                    "goal": "稳住朝局",
                    "notes": "新候选",
                },
            ],
            "lore": [
                {"name": "琉璃塔", "type": "地点", "description": "别称：白塔\n藏有旧案卷宗。"},
                {"name": "白塔", "type": "地点", "description": "塔顶有钟。"},
            ],
            "foreshadows": [
                {"name": "虎符失踪", "status": "已埋", "description": "别称：半枚虎符\n牵出兵权。"},
                {"name": "半枚虎符", "status": "已埋", "payoff_chapter": "第二十章", "description": "真相揭晓。"},
            ],
            "project_materials": {
                "summary": "皇商账册缺页牵出旧案。\n补充：皇商账册缺页牵出旧案。",
            },
        }

        normalized = _normalize_ai_candidates(data)

        self.assertEqual(len(normalized["characters"]), 1)
        self.assertEqual(normalized["characters"][0]["name"], "赵明")
        self.assertEqual(normalized["characters"][0]["goal"], "稳住朝局")
        self.assertIn("别称：皇上赵明", normalized["characters"][0]["notes"])
        self.assertIn("补充：新候选", normalized["characters"][0]["notes"])
        self.assertEqual(len(normalized["lore"]), 1)
        self.assertEqual(normalized["lore"][0]["description"].count("藏有旧案卷宗。"), 1)
        self.assertIn("别称：白塔", normalized["lore"][0]["description"])
        self.assertIn("补充：塔顶有钟。", normalized["lore"][0]["description"])
        self.assertEqual(len(normalized["foreshadows"]), 1)
        self.assertEqual(normalized["foreshadows"][0]["payoff_chapter"], "第二十章")
        self.assertIn("别称：半枚虎符", normalized["foreshadows"][0]["description"])
        self.assertIn("补充：真相揭晓。", normalized["foreshadows"][0]["description"])
        self.assertEqual(normalized["project_materials"]["summary"].count("皇商账册缺页牵出旧案。"), 1)

    def test_normalize_ai_candidates_drops_internal_empty_candidate_markers(self):
        normalized = _normalize_ai_candidates({
            "characters": [{
                "name": "苏晚晴",
                "notes": "人物关系已改变。\n补充：AI 分析候选",
            }],
            "foreshadows": [{
                "name": "未完关系",
                "description": "AI 分析候选\n判断依据：双方仍未完成选择。",
            }],
        })

        self.assertEqual(normalized["characters"][0]["notes"], "人物关系已改变。")
        self.assertEqual(
            normalized["foreshadows"][0]["description"],
            "判断依据：双方仍未完成选择。",
        )
        self.assertNotIn("AI 分析候选", repr(normalized))

    def test_apply_import_candidates_drops_marker_but_keeps_real_supplement(self):
        project = {
            "characters": [{
                "name": "苏晚晴",
                "notes": "原有备注。\n补充：AI 分析候选",
            }],
            "foreshadow_items": [{
                "name": "未完关系",
                "description": "原有说明。",
            }],
        }
        candidates = {
            "characters": [{
                "name": "苏晚晴",
                "notes": "补充：AI 分析候选\n新的真实状态。",
            }],
            "foreshadows": [{
                "name": "未完关系",
                "description": "补充：AI 分析候选\n判断依据：双方仍未完成选择。",
            }],
        }

        _apply_import_candidates(
            project,
            candidates,
            {"characters": [0], "foreshadows": [0]},
        )

        self.assertNotIn("AI 分析候选", repr(project))
        self.assertIn("补充：新的真实状态。", project["characters"][0]["notes"])
        self.assertIn("补充：判断依据：双方仍未完成选择。", project["foreshadow_items"][0]["description"])

    def test_normalize_ai_candidates_keeps_lore_description_without_semantic_filtering(self):
        data = {
            "lore": [
                {
                    "name": "慕白资本",
                    "type": "势力",
                    "description": (
                        "慕白资本控制多条融资渠道，是沈家在资本布局中的核心工具，"
                        "本章中苏明宇将项目资料发往慕白资本邮箱，沈慕白在危机爆发后追问泄露范围。"
                    ),
                }
            ],
        }

        normalized = _normalize_ai_candidates(data)

        description = normalized["lore"][0]["description"]
        self.assertIn("慕白资本控制多条融资渠道", description)
        self.assertIn("发往慕白资本邮箱", description)
        self.assertIn("追问泄露范围", description)

    def test_long_form_candidate_cleanup_keeps_ai_content_without_semantic_filtering(self):
        project = {
            "characters": [
                {"name": "沈慕白", "role": "主角", "goal": "", "secret": "", "voice": "", "notes": ""}
            ],
            "lore": [
                {"name": "慕白资本", "type": "组织", "description": "核心组织"}
            ],
            "foreshadow_items": [
                {"name": "旧钟声", "status": "已埋", "setup_chapter": "第一章", "payoff_chapter": "", "description": ""}
            ],
            "chapters": [],
        }
        candidates = {
            "characters": [
                {
                    "name": "沈慕白",
                    "notes": "沈慕白对信息泄露极度敏感，会优先追查责任链。\n本章沈慕白追问泄露范围。",
                }
            ],
            "lore": [
                {
                    "name": "慕白资本",
                    "type": "组织",
                    "description": "慕白资本控制多条融资渠道，是沈家资本布局的核心工具。\n本章项目资料发往慕白资本邮箱。",
                }
            ],
            "foreshadows": [
                {
                    "name": "旧钟声",
                    "status": "未埋",
                    "description": "旧钟声代表密室开启，已埋，待在琉璃塔章节回收。\n本章又提到旧钟声。",
                }
            ],
            "project_materials": {},
        }

        cleaned, report = _sanitize_import_candidates_for_long_form(project, candidates)

        self.assertEqual(len(cleaned["characters"]), 1)
        self.assertIn("极度敏感", cleaned["characters"][0]["notes"])
        self.assertIn("追问泄露范围", cleaned["characters"][0]["notes"])
        self.assertEqual(len(cleaned["lore"]), 1)
        self.assertIn("控制多条融资渠道", cleaned["lore"][0]["description"])
        self.assertIn("发往慕白资本邮箱", cleaned["lore"][0]["description"])
        self.assertEqual(len(cleaned["foreshadows"]), 1)
        self.assertIn("代表密室开启", cleaned["foreshadows"][0]["description"])
        self.assertIn("本章又提到", cleaned["foreshadows"][0]["description"])
        self.assertEqual(report["trimmed"]["characters"], 0)
        self.assertEqual(report["trimmed"]["lore"], 0)
        self.assertEqual(report["trimmed"]["foreshadows"], 0)

    def test_normalize_ai_candidates_accepts_chinese_field_aliases(self):
        data = {
            "characters": [
                {
                    "姓名": "赵明",
                    "身份": "主角",
                    "人物目标": "查清旧案",
                    "隐藏秘密": "不知道父亲曾改过证词",
                    "语言风格": "克制",
                    "备注": "与迟到主角结盟。",
                }
            ],
            "lore": [
                {"名称": "王城", "类别": "地点", "说明": "旧案调查的主舞台。"},
            ],
            "foreshadows": [
                {
                    "伏笔名": "虎符失踪",
                    "状态": "已埋",
                    "埋设章节": "第一章",
                    "回收章节": "第二十章",
                    "说明": "牵出兵权交易。",
                }
            ],
            "project_materials": {
                "小说圣经": "旧案牵动三代人。",
                "世界观": "王城贵族名册不可伪造。",
                "时间线": "第一章旧案重启。",
                "阶段摘要": "赵明拿到缺页卷宗。",
            },
        }

        normalized = _normalize_ai_candidates(data)

        self.assertEqual(normalized["characters"][0]["name"], "赵明")
        self.assertEqual(normalized["characters"][0]["role"], "主角")
        self.assertEqual(normalized["characters"][0]["goal"], "查清旧案")
        self.assertIn("迟到主角结盟", normalized["characters"][0]["notes"])
        self.assertEqual(normalized["lore"][0]["name"], "王城")
        self.assertEqual(normalized["lore"][0]["type"], "地点")
        self.assertIn("旧案调查的主舞台", normalized["lore"][0]["description"])
        self.assertEqual(normalized["foreshadows"][0]["name"], "虎符失踪")
        self.assertEqual(normalized["foreshadows"][0]["setup_chapter"], "第一章")
        self.assertEqual(normalized["foreshadows"][0]["payoff_chapter"], "第二十章")
        self.assertIn("旧案牵动三代人", normalized["project_materials"]["bible"])
        self.assertIn("贵族名册", normalized["project_materials"]["world_rules"])
        self.assertIn("第一章旧案重启", normalized["project_materials"]["timeline"])
        self.assertIn("缺页卷宗", normalized["project_materials"]["summary"])

    def test_normalize_ai_candidates_formats_numeric_foreshadow_chapters(self):
        normalized = _normalize_ai_candidates({
            "伏笔": [
                {
                    "伏笔名": "钥匙失踪",
                    "状态": "已埋",
                    "埋设章节": "7",
                    "回收章节": "14",
                    "说明": "钥匙后续揭示密室入口。",
                }
            ]
        })

        item = normalized["foreshadows"][0]
        self.assertEqual(item["setup_chapter"], "第7章")
        self.assertEqual(item["payoff_chapter"], "第14章")

    def test_normalize_ai_candidates_keeps_existing_foreshadow_code(self):
        normalized = _normalize_ai_candidates({
            "foreshadows": [{
                "code": "F0012",
                "name": "旧案线索",
                "status": "已埋",
                "description": "第二卷继续追踪。",
            }]
        })

        self.assertEqual(normalized["foreshadows"][0]["code"], "F0012")

    def test_normalize_project_formats_numeric_foreshadow_chapters(self):
        project = _normalize_project({
            "foreshadow_items": [
                {
                    "name": "钥匙失踪",
                    "status": "已埋",
                    "setup_chapter": "7",
                    "payoff_chapter": "14",
                    "description": "钥匙后续揭示密室入口。",
                }
            ],
            "import_candidates": {
                "foreshadows": [
                    {
                        "name": "旧钟声",
                        "status": "已埋",
                        "setup_chapter": "3",
                        "payoff_chapter": "12",
                        "description": "钟声牵出旧案。",
                    }
                ]
            },
        })

        item = project["foreshadow_items"][0]
        candidate = project["import_candidates"]["foreshadows"][0]
        self.assertEqual(item["setup_chapter"], "第7章")
        self.assertEqual(item["payoff_chapter"], "第14章")
        self.assertEqual(candidate["setup_chapter"], "第3章")
        self.assertEqual(candidate["payoff_chapter"], "第12章")

    def test_normalize_ai_candidates_accepts_chinese_top_level_groups(self):
        data = {
            "人物": [
                {"姓名": "赵明", "身份": "主角", "人物目标": "查清旧案"},
            ],
            "设定": [
                {"名称": "王城", "类别": "地点", "说明": "旧案调查的主舞台。"},
            ],
            "伏笔": [
                {
                    "伏笔名": "虎符失踪",
                    "状态": "已埋",
                    "埋设章节": "第一章",
                    "回收章节": "第二十章",
                    "说明": "牵出兵权交易。",
                }
            ],
            "项目资料": {
                "小说圣经": "旧案牵动三代人。",
                "世界观": "王城贵族名册不可伪造。",
                "时间线": "第一章旧案重启。",
                "阶段摘要": "赵明拿到缺页卷宗。",
            },
        }

        normalized = _normalize_ai_candidates(data)

        self.assertEqual(normalized["characters"][0]["name"], "赵明")
        self.assertEqual(normalized["characters"][0]["goal"], "查清旧案")
        self.assertEqual(normalized["lore"][0]["name"], "王城")
        self.assertEqual(normalized["foreshadows"][0]["name"], "虎符失踪")
        self.assertIn("旧案牵动三代人", normalized["project_materials"]["bible"])
        self.assertIn("缺页卷宗", normalized["project_materials"]["summary"])

    def test_normalize_ai_candidates_accepts_top_level_material_fields(self):
        data = {
            "characters": [],
            "小说圣经": "旧案牵动三代人。",
            "世界观规则": "王城贵族名册不可伪造。",
            "剧情时间线": "第一章旧案重启。",
            "故事摘要": "赵明拿到缺页卷宗。",
        }

        normalized = _normalize_ai_candidates(data)

        self.assertIn("旧案牵动三代人", normalized["project_materials"]["bible"])
        self.assertIn("贵族名册", normalized["project_materials"]["world_rules"])
        self.assertIn("第一章旧案重启", normalized["project_materials"]["timeline"])
        self.assertIn("缺页卷宗", normalized["project_materials"]["summary"])

    def test_normalize_ai_candidates_accepts_material_list_items(self):
        data = {
            "项目资料": [
                {"类型": "小说圣经", "内容": "旧案牵动三代人。"},
                {"类型": "世界观规则", "内容": "王城贵族名册不可伪造。"},
                {"名称": "剧情时间线", "说明": "第一章旧案重启。"},
                {"标题": "阶段摘要", "正文": "赵明拿到缺页卷宗。"},
            ],
        }

        normalized = _normalize_ai_candidates(data)

        self.assertIn("旧案牵动三代人", normalized["project_materials"]["bible"])
        self.assertIn("贵族名册", normalized["project_materials"]["world_rules"])
        self.assertIn("第一章旧案重启", normalized["project_materials"]["timeline"])
        self.assertIn("缺页卷宗", normalized["project_materials"]["summary"])

    def test_apply_import_candidates_merges_project_materials_and_clears_selected_values(self):
        project = {"bible": "已有圣经"}
        candidates = {
            "characters": [],
            "lore": [],
            "foreshadows": [],
            "project_materials": {
                "bible": "主线矛盾升级。",
                "world_rules": "",
                "timeline": "第1章旧案重启。",
                "summary": "",
            },
        }

        result = _apply_import_candidates(
            project,
            candidates,
            {"project_materials": ["bible", "timeline"]},
        )

        self.assertTrue(result["materials"]["bible"])
        self.assertTrue(result["materials"]["timeline"])
        self.assertIn("已有圣经", project["bible"])
        self.assertIn("主线矛盾升级", project["bible"])
        self.assertEqual(project["timeline"], "第1章旧案重启。")
        self.assertEqual(candidates["project_materials"]["bible"], "")
        self.assertEqual(candidates["project_materials"]["timeline"], "")

    def test_apply_import_candidates_does_not_auto_merge_project_materials(self):
        project = {"bible": "已有圣经。", "world_rules": "已有规则。"}
        candidates = {
            "characters": [],
            "lore": [],
            "foreshadows": [],
            "project_materials": {
                "bible": "新主线矛盾。",
                "world_rules": "新世界规则。",
                "timeline": "第1章旧案重启。",
                "summary": "赵明拿到缺页卷宗。",
            },
        }

        result = _apply_import_candidates(project, candidates, {})

        self.assertNotIn("新主线矛盾", project["bible"])
        self.assertNotIn("新世界规则", project["world_rules"])
        self.assertNotIn("timeline", project)
        self.assertNotIn("summary", project)
        self.assertFalse(result["materials"]["bible"])
        self.assertFalse(result["materials"]["world_rules"])
        self.assertFalse(result["materials"]["timeline"])
        self.assertFalse(result["materials"]["summary"])
        self.assertEqual(candidates["project_materials"]["bible"], "新主线矛盾。")
        self.assertEqual(candidates["project_materials"]["world_rules"], "新世界规则。")
        self.assertEqual(candidates["project_materials"]["timeline"], "第1章旧案重启。")
        self.assertEqual(candidates["project_materials"]["summary"], "赵明拿到缺页卷宗。")

    def test_apply_import_candidates_dedupes_project_material_lines(self):
        repeated = "皇商账册缺页牵出旧案。"
        project = {
            "summary": f"{repeated}\n补充：{repeated}",
            "timeline": "第1章旧案重启。",
        }
        candidates = {
            "characters": [],
            "lore": [],
            "foreshadows": [],
            "project_materials": {
                "summary": f"{repeated}\n赵明拿到半枚虎符。",
                "timeline": "第1章旧案重启。\n第2章入城调查。",
            },
        }

        _apply_import_candidates(
            project,
            candidates,
            {"project_materials": ["summary", "timeline"]},
        )

        self.assertEqual(project["summary"].count(repeated), 1)
        self.assertIn("补充：赵明拿到半枚虎符。", project["summary"])
        self.assertEqual(project["timeline"].count("第1章旧案重启。"), 1)
        self.assertIn("补充：第2章入城调查。", project["timeline"])

    def test_apply_import_candidates_dedupes_repeated_character_notes(self):
        repeated = "允许赵国图继续陈述，最终决定和亲从长计议。"
        existing_only = "被赵国图称为临时奶来的李顺儿子；认可赵国图做得比预想更好。"
        new_line = "早朝准奏设立流民夜市。"
        project = {
            "characters": [
                {
                    "name": "皇上",
                    "role": "皇帝",
                    "goal": "",
                    "secret": "",
                    "voice": "",
                    "notes": f"{repeated}\n补充：{repeated}\n补充：{existing_only}",
                }
            ]
        }
        candidates = {
            "characters": [
                {
                    "name": "皇上",
                    "role": "",
                    "goal": "",
                    "secret": "",
                    "voice": "",
                    "notes": f"{repeated}\n{existing_only}\n{new_line}",
                }
            ],
            "lore": [],
            "foreshadows": [],
            "project_materials": {},
        }

        _apply_import_candidates(project, candidates, {"characters": [0]})

        notes = project["characters"][0]["notes"]
        self.assertEqual(notes.count(repeated), 1)
        self.assertEqual(notes.count(existing_only), 1)
        self.assertIn(f"补充：{new_line}", notes)

    def test_apply_import_candidates_merges_slash_alias_character_names(self):
        project = {
            "characters": [
                {
                    "name": "赵父",
                    "role": "赵图图之父，赵国公",
                    "goal": "",
                    "secret": "",
                    "voice": "",
                    "notes": "早期人物卡。",
                }
            ]
        }
        candidates = {
            "characters": [
                {
                    "name": "赵父 / 赵国公",
                    "role": "赵图图之父；赵国公",
                    "goal": "管教赵图图",
                    "secret": "",
                    "voice": "冷峻毒舌",
                    "notes": "后续补充。",
                }
            ],
            "lore": [],
            "foreshadows": [],
            "project_materials": {},
        }

        result = _apply_import_candidates(project, candidates, {"characters": [0]})

        self.assertEqual(len(project["characters"]), 1)
        self.assertEqual(project["characters"][0]["name"], "赵父")
        self.assertEqual(result["merged"]["characters"], 1)
        self.assertEqual(project["characters"][0]["goal"], "管教赵图图")
        self.assertIn("别称：赵父 / 赵国公", project["characters"][0]["notes"])
        self.assertIn("补充：后续补充。", project["characters"][0]["notes"])

    def test_normalize_project_dedupes_existing_character_notes(self):
        repeated = "允许赵国图继续陈述，最终决定和亲从长计议。"
        project = _normalize_project({
            "characters": [
                {
                    "name": "皇上",
                    "role": "皇帝",
                    "notes": f"{repeated}\n补充：{repeated}",
                }
            ]
        })

        self.assertEqual(project["characters"][0]["notes"].count(repeated), 1)

    def test_normalize_project_dedupes_existing_project_materials(self):
        repeated = "皇商账册缺页牵出旧案。"
        project = _normalize_project({
            "summary": f"{repeated}\n补充：{repeated}",
            "timeline": "第1章旧案重启。\n补充：第1章旧案重启。",
            "draft_note": "重复句。\n重复句。",
        })

        self.assertEqual(project["summary"].count(repeated), 1)
        self.assertEqual(project["timeline"].count("第1章旧案重启。"), 1)
        self.assertEqual(project["draft_note"].count("重复句。"), 2)

    def test_apply_import_candidates_keeps_lore_description_without_semantic_filtering(self):
        project = {
            "lore": [
                {
                    "name": "慕白资本",
                    "type": "势力",
                    "description": "表面体面，实际掌控多条资本渠道。",
                }
            ]
        }
        candidates = {
            "characters": [],
            "lore": [
                {
                    "name": "慕白资本",
                    "type": "势力",
                    "description": (
                        "慕白资本控制多条融资渠道，是沈家在资本布局中的核心工具，"
                        "本章中苏明宇将项目资料发往慕白资本邮箱，沈慕白追问泄露范围。"
                    ),
                }
            ],
            "foreshadows": [],
            "project_materials": {},
        }

        _apply_import_candidates(project, candidates, {"lore": [0]})

        description = project["lore"][0]["description"]
        self.assertIn("补充：慕白资本控制多条融资渠道", description)
        self.assertIn("发往慕白资本邮箱", description)
        self.assertIn("追问泄露范围", description)

    def test_apply_import_candidates_dedupes_lore_and_foreshadow_descriptions(self):
        lore_line = "夜市只许低调经营一段时间。"
        foreshadow_line = "账册缺页后续牵出皇商。"
        project = {
            "lore": [
                {"name": "流民夜市", "type": "地点", "description": f"{lore_line}\n补充：{lore_line}"}
            ],
            "foreshadow_items": [
                {
                    "name": "账册缺页",
                    "status": "已埋",
                    "setup_chapter": "",
                    "payoff_chapter": "",
                    "description": f"{foreshadow_line}\n补充：{foreshadow_line}",
                }
            ],
        }
        candidates = {
            "characters": [],
            "lore": [
                {"name": "流民夜市", "type": "地点", "description": f"{lore_line}\n夜市由书院暗中担保。"}
            ],
            "foreshadows": [
                {"name": "账册缺页", "status": "已埋", "description": f"{foreshadow_line}\n牵出兵权交易。"}
            ],
            "project_materials": {},
        }

        _apply_import_candidates(project, candidates, {"lore": [0], "foreshadows": [0]})

        self.assertEqual(project["lore"][0]["description"].count(lore_line), 1)
        self.assertIn("补充：夜市由书院暗中担保。", project["lore"][0]["description"])
        self.assertEqual(project["foreshadow_items"][0]["description"].count(foreshadow_line), 1)
        self.assertIn("补充：牵出兵权交易。", project["foreshadow_items"][0]["description"])

    def test_apply_import_candidates_limits_foreshadow_description_supplements(self):
        project = {
            "foreshadow_items": [
                {
                    "name": "旧钟声",
                    "status": "已埋",
                    "setup_chapter": "第一章",
                    "payoff_chapter": "",
                    "description": "钟声提示旧案未结。\n补充：第一章：钟声在夜里响起。\n补充：第二章：钟声又在王城出现。",
                }
            ],
        }
        candidates = {
            "characters": [],
            "lore": [],
            "foreshadows": [
                {
                    "name": "旧钟声",
                    "payoff_chapter": "第三章",
                    "description": "赵明确认钟声来自旧案密室。\n章节依据：第三章打开密室。",
                }
            ],
            "project_materials": {},
        }

        _apply_import_candidates(project, candidates, {"foreshadows": [0]})

        description = project["foreshadow_items"][0]["description"]
        self.assertEqual(description.count("补充："), 2)
        self.assertIn("补充：第一章：钟声在夜里响起。", description)
        self.assertIn("补充：第三章：赵明确认钟声来自旧案密室。；章节依据：第三章打开密室。", description)
        self.assertNotIn("第二章：钟声又在王城出现。", description)

    def test_apply_import_candidates_adds_chapter_source_to_foreshadow_updates(self):
        project = {
            "chapters": [
                {"title": "五行缺五行，系统缺大德"},
                {"title": "破庙请神，神也想跑路"},
            ],
            "foreshadow_items": [
                {
                    "name": "系统来源",
                    "status": "已埋",
                    "setup_chapter": "",
                    "payoff_chapter": "",
                    "description": "本季结尾需揭示系统真正来源。",
                }
            ],
        }
        candidates = {
            "characters": [],
            "lore": [],
            "foreshadows": [
                {
                    "name": "系统来源",
                    "setup_chapter": "五行缺五行，系统缺大德",
                    "description": "四大开系统首次绑定苏不孝时出现异常乱码。",
                }
            ],
            "project_materials": {},
        }

        _apply_import_candidates(project, candidates, {"foreshadows": [0]})

        item = project["foreshadow_items"][0]
        self.assertEqual(item["setup_chapter"], "第1章：五行缺五行，系统缺大德")
        self.assertIn("补充：第1章：五行缺五行，系统缺大德：埋设章节更新为：第1章：五行缺五行，系统缺大德", item["description"])
        self.assertIn("补充：第1章：五行缺五行，系统缺大德：四大开系统首次绑定苏不孝时出现异常乱码。", item["description"])

        candidates["foreshadows"] = [
            {
                "name": "系统来源",
                "payoff_chapter": "破庙请神，神也想跑路",
                "description": "",
            }
        ]
        _apply_import_candidates(project, candidates, {"foreshadows": [0]})

        self.assertEqual(item["payoff_chapter"], "第2章：破庙请神，神也想跑路")

    def test_apply_import_candidates_merges_lore_and_foreshadow_by_alias(self):
        project = {
            "lore": [
                {"name": "琉璃塔", "type": "地点", "description": "别称：白塔\n藏有旧案卷宗。"}
            ],
            "foreshadow_items": [
                {
                    "name": "虎符失踪",
                    "status": "已埋",
                    "setup_chapter": "",
                    "payoff_chapter": "",
                    "description": "别称：半枚虎符\n牵出兵权。",
                }
            ],
        }
        candidates = {
            "characters": [],
            "lore": [
                {"name": "白塔", "type": "地点", "description": "塔顶有钟。"}
            ],
            "foreshadows": [
                {"name": "半枚虎符", "status": "已埋", "payoff_chapter": "第二十章", "description": "真相揭晓。"}
            ],
            "project_materials": {},
        }

        _apply_import_candidates(project, candidates, {"lore": [0], "foreshadows": [0]})

        self.assertEqual(len(project["lore"]), 1)
        self.assertEqual(project["lore"][0]["name"], "琉璃塔")
        self.assertIn("补充：塔顶有钟。", project["lore"][0]["description"])
        self.assertEqual(len(project["foreshadow_items"]), 1)
        self.assertEqual(project["foreshadow_items"][0]["name"], "虎符失踪")
        self.assertEqual(project["foreshadow_items"][0]["payoff_chapter"], "第二十章")
        self.assertIn("补充：第二十章：真相揭晓。", project["foreshadow_items"][0]["description"])

    def test_apply_import_candidates_keeps_existing_foreshadow_status_without_explicit_candidate_status(self):
        project = {
            "foreshadow_items": [
                {
                    "name": "虎符失踪",
                    "status": "已埋",
                    "setup_chapter": "第二章",
                    "payoff_chapter": "",
                    "description": "半枚虎符首次出现。",
                }
            ]
        }
        candidates = _normalize_ai_candidates({
            "foreshadows": [
                {
                    "name": "虎符失踪",
                    "description": "后续牵出兵权交易。",
                }
            ]
        })

        _apply_import_candidates(project, candidates, {"foreshadows": [0]})

        self.assertEqual(project["foreshadow_items"][0]["status"], "已埋")
        self.assertIn("后续牵出兵权交易", project["foreshadow_items"][0]["description"])

    def test_apply_import_candidates_updates_explicit_foreshadow_recovery(self):
        project = {
            "foreshadow_items": [
                {
                    "name": "虎符失踪",
                    "status": "已埋",
                    "setup_chapter": "第二章",
                    "payoff_chapter": "",
                    "description": "半枚虎符首次出现。",
                }
            ]
        }
        candidates = _normalize_ai_candidates({
            "foreshadows": [
                {
                    "name": "虎符失踪",
                    "status": "已回收",
                    "payoff_chapter": "第十二章 真相",
                    "description": "本章揭晓虎符失踪真相，确认牵出兵权交易。",
                }
            ]
        })

        _apply_import_candidates(project, candidates, {"foreshadows": [0]})

        self.assertEqual(project["foreshadow_items"][0]["status"], "已回收")
        self.assertEqual(project["foreshadow_items"][0]["payoff_chapter"], "第十二章 真相")
        self.assertIn("揭晓虎符失踪真相", project["foreshadow_items"][0]["description"])

    def test_apply_import_candidates_updates_foreshadow_by_review_merge_target(self):
        project = {
            "foreshadow_items": [
                {
                    "code": "F0007",
                    "name": "雨后状态",
                    "status": "已埋",
                    "setup_chapter": "第八章",
                    "payoff_chapter": "",
                    "description": "第八章结尾已经进入雨后。",
                }
            ]
        }
        candidates = _normalize_ai_candidates({
            "foreshadows": [
                {
                    "name": "第九章不应再次下雨",
                    "status": "已回收",
                    "payoff_chapter": "第九章",
                    "description": "第九章开头重复写雨水，应按第八章雨后状态修正。",
                    "merge_target": "雨后状态",
                    "review_action": "更新状态",
                    "review_reason": "命中旧伏笔的天气连续性。",
                }
            ]
        })

        result = _apply_import_candidates(project, candidates, {"foreshadows": [0]})

        self.assertEqual(len(project["foreshadow_items"]), 1)
        self.assertEqual(project["foreshadow_items"][0]["name"], "雨后状态")
        self.assertEqual(project["foreshadow_items"][0]["status"], "已回收")
        self.assertEqual(project["foreshadow_items"][0]["payoff_chapter"], "")
        self.assertEqual(project["foreshadow_items"][0]["description"], "第八章结尾已经进入雨后。")
        self.assertNotIn("重复写雨水", project["foreshadow_items"][0]["description"])
        self.assertNotIn("别称：第九章不应再次下雨", project["foreshadow_items"][0]["description"])
        self.assertEqual(result["added"]["foreshadows"], 0)
        self.assertEqual(result["merged"]["foreshadows"], 1)
        self.assertEqual(result["removed_candidates"], 1)
        self.assertIn("命中编号：F0007", project["foreshadow_items"][0]["notes"])
        self.assertIn("原伏笔标题：雨后状态", project["foreshadow_items"][0]["notes"])
        self.assertIn("建议状态：已回收", project["foreshadow_items"][0]["notes"])
        self.assertIn("建议说明：第九章开头重复写雨水", project["foreshadow_items"][0]["notes"])

    def test_apply_import_candidates_keeps_unmatched_review_target_as_candidate(self):
        project = {
            "foreshadow_items": [
                {
                    "name": "虎符失踪",
                    "status": "已埋",
                    "setup_chapter": "第二章",
                    "payoff_chapter": "",
                    "description": "半枚虎符首次出现。",
                }
            ]
        }
        candidates = _normalize_ai_candidates({
            "foreshadows": [
                {
                    "name": "陌生线索",
                    "status": "已回收",
                    "description": "AI 认为应更新旧伏笔，但目标名当前不存在。",
                    "merge_target": "不存在的旧伏笔",
                    "review_action": "更新状态",
                }
            ]
        })

        result = _apply_import_candidates(project, candidates, {"foreshadows": [0]})

        self.assertEqual(len(project["foreshadow_items"]), 1)
        self.assertEqual(project["foreshadow_items"][0]["name"], "虎符失踪")
        self.assertEqual(len(candidates["foreshadows"]), 1)
        self.assertEqual(result["added"]["foreshadows"], 0)
        self.assertEqual(result["merged"]["foreshadows"], 0)
        self.assertEqual(result["removed_candidates"], 0)
        self.assertEqual(result["skipped"]["foreshadows"], 1)

    def test_apply_import_candidates_updates_foreshadow_by_target_code(self):
        project = {
            "foreshadow_items": [
                {
                    "code": "F0007",
                    "name": "雨后状态",
                    "status": "已埋",
                    "setup_chapter": "第八章",
                    "payoff_chapter": "",
                    "description": "第八章结尾已经进入雨后。",
                }
            ]
        }
        candidates = _normalize_ai_candidates({
            "foreshadows": [
                {
                    "name": "第九章不应再次下雨",
                    "status": "已回收",
                    "payoff_chapter": "第九章",
                    "description": "第九章开头重复写雨水，应按编号命中旧伏笔修正。",
                    "target_code": "F0007",
                    "review_action": "更新状态",
                }
            ]
        })

        _apply_import_candidates(project, candidates, {"foreshadows": [0]})

        self.assertEqual(project["foreshadow_items"][0]["status"], "已回收")
        self.assertEqual(project["foreshadow_items"][0]["payoff_chapter"], "")
        self.assertEqual(project["foreshadow_items"][0]["description"], "第八章结尾已经进入雨后。")
        self.assertIn("命中编号：F0007", project["foreshadow_items"][0]["notes"])
        self.assertIn("原伏笔标题：雨后状态", project["foreshadow_items"][0]["notes"])

    def test_apply_import_candidates_keeps_terminal_review_note_to_first_batch(self):
        project = {
            "foreshadow_items": [
                {
                    "code": "F0055",
                    "name": "陈景川与陈远山景辰总部正面交锋",
                    "status": "已埋",
                    "setup_chapter": "章节 4",
                    "payoff_chapter": "",
                    "description": "预设二人在景辰总部正面交锋。",
                }
            ]
        }
        candidates = _normalize_ai_candidates({
            "foreshadows": [
                {
                    "name": "陈景川与陈远山景辰总部正面交锋",
                    "status": "废弃",
                    "description": (
                        "原伏笔预设交锋场域为景辰京城总部，但正文实际推进为陈家老宅家族会议。\n"
                        "体检建议：移出伏笔\n"
                        "合并目标：陈家老宅权限边界会议\n"
                        "判断依据：旧伏笔与 F0065 明显重复且场域已被正文修正。\n"
                        "章节依据：章节 7 与章节 8。\n"
                        "补充：体检建议：更新状态\n"
                        "补充：命中编号：F0065\n"
                        "补充：判断依据：章节 8 中另一个规范伏笔已经回收。"
                    ),
                    "target_code": "F0055",
                    "review_action": "移出伏笔",
                    "merge_target": "陈家老宅权限边界会议",
                }
            ]
        })

        _apply_import_candidates(project, candidates, {"foreshadows": [0]})

        notes = project["foreshadow_items"][0]["notes"]
        self.assertEqual(project["foreshadow_items"][0]["status"], "废弃")
        self.assertIn("命中编号：F0055", notes)
        self.assertIn("建议状态：废弃", notes)
        self.assertIn("体检建议：移出伏笔", notes)
        self.assertIn("合并目标：陈家老宅权限边界会议", notes)
        self.assertNotIn("命中编号：F0065", notes)
        self.assertNotIn("另一个规范伏笔已经回收", notes)

    def test_foreshadow_move_out_review_action_defaults_to_discard_status(self):
        project = {
            "foreshadow_items": [
                {
                    "code": "F0021",
                    "name": "旧总部交锋",
                    "status": "已埋",
                    "setup_chapter": "章节 3",
                    "payoff_chapter": "",
                    "description": "原计划在总部发生正面交锋。",
                }
            ]
        }
        candidates = _normalize_ai_candidates({
            "foreshadows": [
                {
                    "name": "旧总部交锋",
                    "description": "正文已经改为陈家老宅会议，不再作为长期伏笔保留。",
                    "target_code": "F0021",
                    "review_action": "移出伏笔",
                }
            ]
        })

        item = candidates["foreshadows"][0]
        self.assertEqual(item["status"], "废弃")
        self.assertTrue(item.get("_status_explicit"))

        _apply_import_candidates(project, candidates, {"foreshadows": [0]})

        target = project["foreshadow_items"][0]
        self.assertEqual(target["status"], "废弃")
        self.assertEqual(target["description"], "原计划在总部发生正面交锋。")
        self.assertIn("命中编号：F0021", target["notes"])
        self.assertIn("建议状态：废弃", target["notes"])
        self.assertIn("体检建议：移出伏笔", target["notes"])

    def test_foreshadow_no_need_review_action_updates_status(self):
        project = {
            "foreshadow_items": [
                {
                    "code": "F0022",
                    "name": "白兔挂件去向",
                    "status": "已埋",
                    "setup_chapter": "第三章",
                    "payoff_chapter": "",
                    "description": "白兔挂件被短暂提到。",
                }
            ]
        }
        candidates = _normalize_ai_candidates({
            "foreshadows": [
                {
                    "name": "白兔挂件去向",
                    "description": "第十章主线已经收束，该挂件不影响主谜题、人物命运或情绪闭环。",
                    "target_code": "F0022",
                    "review_action": "无需回收",
                    "evidence": "第十章 终局",
                    "review_reason": "低价值道具线，不需要继续占用后文注意力。",
                }
            ]
        })

        item = candidates["foreshadows"][0]
        self.assertEqual(item["status"], "无需回收")
        self.assertTrue(item.get("_status_explicit"))

        _apply_import_candidates(project, candidates, {"foreshadows": [0]})

        target = project["foreshadow_items"][0]
        self.assertEqual(target["status"], "无需回收")
        self.assertEqual(target["description"], "白兔挂件被短暂提到。")
        self.assertIn("命中编号：F0022", target["notes"])
        self.assertIn("建议状态：无需回收", target["notes"])
        self.assertIn("体检建议：无需回收", target["notes"])
        self.assertIn("章节依据：第十章 终局", target["notes"])
        self.assertIn("判断依据：低价值道具线", target["notes"])

    def test_foreshadow_suggested_status_and_evidence_aliases_are_parsed(self):
        candidates = _normalize_ai_candidates({
            "foreshadows": [
                {
                    "name": "陌生短信发送者身份",
                    "建议状态": "无需回收",
                    "description": "短信只推动苏念转向自保，不影响主谜题闭合。",
                    "target_code": "F0013",
                    "证据章节": "第八章 她说不想死",
                    "判断依据": "一次性催化线，不需要继续占用后文伏笔空间。",
                }
            ]
        })

        item = candidates["foreshadows"][0]
        self.assertEqual(item["status"], "无需回收")
        self.assertEqual(item["_target_code"], "F0013")
        self.assertTrue(item.get("_status_explicit"))
        self.assertIn("章节依据：第八章 她说不想死", item["description"])
        self.assertIn("判断依据：一次性催化线", item["description"])

    def test_apply_import_candidates_skips_closed_foreshadow_review_target(self):
        for closed_status in ("已回收", "无需回收", "废弃"):
            with self.subTest(closed_status=closed_status):
                project = {
                    "foreshadow_items": [
                        {
                            "code": "F0007",
                            "name": "雨后状态",
                            "status": closed_status,
                            "setup_chapter": "第八章",
                            "payoff_chapter": "第九章",
                            "description": "第八章结尾已经进入雨后。",
                        }
                    ]
                }
                candidates = _normalize_ai_candidates({
                    "foreshadows": [
                        {
                            "name": "第十章又写雨水",
                            "status": "已回收",
                            "description": "第十章再次命中旧伏笔，但该伏笔已经关闭。",
                            "target_code": "F0007",
                            "review_action": "更新状态",
                        }
                    ]
                })

                result = _apply_import_candidates(project, candidates, {"foreshadows": [0]})

                item = project["foreshadow_items"][0]
                self.assertEqual(item["status"], closed_status)
                self.assertEqual(item["description"], "第八章结尾已经进入雨后。")
                self.assertNotIn("notes", item)
                self.assertEqual(len(candidates["foreshadows"]), 0)
                self.assertEqual(result["merged"]["foreshadows"], 0)
                self.assertEqual(result["removed_candidates"], 1)

    def test_foreshadow_review_dossier_uses_stable_codes(self):
        project = {
            "foreshadow_items": [
                {"code": "F0007", "name": "雨后状态", "status": "已埋", "description": "雨后。"}
            ]
        }
        dossier = _foreshadow_review_dossier_text(project)

        self.assertIn("编号：F0007", dossier)
        self.assertIn("名称：雨后状态", dossier)
        self.assertNotIn("1.", dossier)

    def test_apply_import_candidates_does_not_downgrade_recovered_foreshadow(self):
        project = {
            "foreshadow_items": [
                {
                    "name": "虎符失踪",
                    "status": "已回收",
                    "setup_chapter": "第二章",
                    "payoff_chapter": "第十二章",
                    "description": "真相已经揭晓。",
                }
            ]
        }
        candidates = _normalize_ai_candidates({
            "foreshadows": [
                {
                    "name": "虎符失踪",
                    "status": "已埋",
                    "description": "再次提到虎符。",
                }
            ]
        })

        _apply_import_candidates(project, candidates, {"foreshadows": [0]})

        self.assertEqual(project["foreshadow_items"][0]["status"], "已回收")
        self.assertIn("再次提到虎符", project["foreshadow_items"][0]["description"])

    def test_ai_foreshadow_candidate_without_status_stays_unjudged_until_new_import(self):
        candidates = _normalize_ai_candidates({
            "foreshadows": [
                {
                    "name": "半枚虎符",
                    "description": "后续牵出兵权交易。",
                }
            ]
        })

        self.assertEqual(candidates["foreshadows"][0]["status"], "")
        self.assertFalse(candidates["foreshadows"][0].get("_status_explicit"))

        project = {"foreshadow_items": []}
        _apply_import_candidates(project, candidates, {"foreshadows": [0]})

        self.assertEqual(project["foreshadow_items"][0]["status"], "未埋")
        self.assertIn("后续牵出兵权交易", project["foreshadow_items"][0]["description"])

    def test_foreshadow_review_metadata_is_kept_in_candidate_description(self):
        candidates = _normalize_ai_candidates({
            "foreshadows": [
                {
                    "name": "虎符失踪",
                    "status": "已回收",
                    "payoff_chapter": "第二章 真相",
                    "description": "真相已经揭晓。",
                    "review_action": "更新状态",
                    "review_reason": "正文已解释虎符失踪原因。",
                    "evidence": "第二章 真相",
                }
            ]
        })

        item = candidates["foreshadows"][0]

        self.assertEqual(item["status"], "已回收")
        self.assertTrue(item.get("_status_explicit"))
        self.assertIn("体检建议：更新状态", item["description"])
        self.assertIn("判断依据：正文已解释虎符失踪原因。", item["description"])
        self.assertIn("章节依据：第二章 真相", item["description"])

    def test_foreshadow_review_target_code_prevents_cross_target_candidate_merge(self):
        candidates = _normalize_ai_candidates({
            "foreshadows": [
                {
                    "name": "陈景川与陈远山景辰总部正面交锋",
                    "status": "废弃",
                    "description": "总部交锋场域已被正文修正。",
                    "target_code": "F0055",
                    "merge_target": "陈家老宅权限边界会议",
                    "review_action": "移出伏笔",
                },
                {
                    "name": "陈家老宅权限边界会议",
                    "status": "已回收",
                    "description": "家族会议已正式发生。",
                    "target_code": "F0065",
                    "review_action": "更新状态",
                },
            ]
        })

        self.assertEqual(len(candidates["foreshadows"]), 2)
        by_code = {item.get("_target_code"): item for item in candidates["foreshadows"]}
        self.assertIn("F0055", by_code)
        self.assertIn("F0065", by_code)
        self.assertNotIn("家族会议已正式发生", by_code["F0055"]["description"])

    def test_foreshadow_review_keeps_earliest_terminal_chapter(self):
        candidates = _normalize_ai_candidates({
            "foreshadows": [
                {
                    "name": "陈景川与陈远山景辰总部正面交锋",
                    "status": "废弃",
                    "description": "第九章后续再次提到该旧线索。",
                    "target_code": "F0055",
                    "review_action": "移出伏笔",
                    "evidence": "第九章",
                },
                {
                    "name": "陈景川与陈远山景辰总部正面交锋",
                    "status": "废弃",
                    "description": "章节 7 首次证明总部交锋场域已被正文修正。",
                    "target_code": "F0055",
                    "review_action": "移出伏笔",
                    "evidence": "章节 7 陈家老宅通知",
                },
            ]
        })

        self.assertEqual(len(candidates["foreshadows"]), 1)
        item = candidates["foreshadows"][0]
        self.assertIn("章节 7", item["description"])
        self.assertNotIn("第九章后续", item["description"])


if __name__ == "__main__":
    unittest.main()
