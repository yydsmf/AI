from contextlib import redirect_stdout
from hashlib import sha256
from io import BytesIO, StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import zhuque_novel_eval as evaluation


def result(human, ai, suspected, **extra):
    return {"status": "success", "labels_ratio": {"0": human, "1": ai, "2": suspected}, **extra}


class ZhuqueNovelEvalTests(unittest.TestCase):
    def test_request_uses_documented_provider_and_auth(self):
        with patch.object(evaluation, "HTTPSConnection") as connect:
            connection = connect.return_value
            response = connection.getresponse.return_value
            response.status = 200
            response.read = BytesIO(json.dumps(result(1, 0, 0)).encode()).read
            self.assertEqual(evaluation.request_scores("sample", "token", False), result(1, 0, 0))
            connect.assert_called_once_with("ai-gateway.edgeone.link", timeout=60)
            (method, endpoint), options = connection.request.call_args
            self.assertEqual((method, endpoint), ("POST", "/v1/providers/zhuque-text/classify"))
            self.assertEqual(options["headers"]["Authorization"], "Bearer token")
            self.assertEqual(json.loads(options["body"]), {"text": "sample", "is_merge": False})
            connection.close.assert_called_once()

    def test_submit_saves_raw_response_and_local_metadata(self):
        api_result = result(0, 0.75, 0.25, segment_labels=[{"order": 1, "label": 1, "text": "sample"}])
        with TemporaryDirectory() as directory:
            source = Path(directory) / "chapter.txt"
            output = Path(directory) / "paragraphs.json"
            source.write_text("sample", encoding="utf-8-sig")
            display = StringIO()
            with patch.dict(evaluation.os.environ, {"MAKERS_MODELS_KEY": "token"}), patch.object(
                evaluation, "request_scores", return_value=api_result
            ) as request, redirect_stdout(display):
                evaluation.submit(source, output, paragraphs=True)
                with self.assertRaisesRegex(ValueError, "new .json"):
                    evaluation.submit(source, output, paragraphs=True)
            request.assert_called_once_with("sample", "token", is_merge=False)
            saved = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(saved["segment_labels"], api_result["segment_labels"])
            self.assertFalse(saved["local_eval"]["is_merge"])
            self.assertEqual(saved["local_eval"]["text_sha256"], sha256(b"sample").hexdigest())
            self.assertIn("#1 AI: sample", display.getvalue())
            with self.assertRaisesRegex(ValueError, "diagnosis"):
                evaluation.read_score(output)

    def test_compare_does_not_count_ai_moved_into_suspected_as_improvement(self):
        with TemporaryDirectory() as directory:
            before, after = [Path(directory) / name for name in ("a", "b")]
            for folder in (before, after):
                folder.mkdir()
            for name, a, b in (
                ("01.json", result(0.3, 0.6, 0.1), result(0.3, 0.2, 0.5)),
                ("02.json", result(0.5, 0.4, 0.1), result(0.8, 0.1, 0.1)),
            ):
                for folder, data in ((before, a), (after, b)):
                    (folder / name).write_text(json.dumps(data), encoding="utf-8")
            display = StringIO()
            with redirect_stdout(display):
                evaluation.compare(before, after)
            self.assertIn("AI -40.00 pp; AI + Suspected +0.00 pp", display.getvalue())
            self.assertIn("Median change: AI -35.00 pp; AI + Suspected -15.00 pp", display.getvalue())
            self.assertIn("Chapters down on both measures: 1/2", display.getvalue())
            (after / "02.json").unlink()
            with self.assertRaisesRegex(ValueError, "02.json"):
                evaluation.compare(before, after)

    def test_invalid_service_scores_fail_explicitly(self):
        for invalid in ({"status": "error"}, result(0, 1.1, 0), result(0, float("nan"), 0)):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                evaluation.ratios(invalid)

    def test_missing_key_does_not_send_text_or_create_report(self):
        with TemporaryDirectory() as directory:
            source = Path(directory) / "chapter.txt"
            output = Path(directory) / "chapter.json"
            source.write_text("sample", encoding="utf-8")
            with patch.dict(evaluation.os.environ, {"MAKERS_MODELS_KEY": ""}), patch.object(
                evaluation, "request_scores"
            ) as request, self.assertRaisesRegex(ValueError, "MAKERS_MODELS_KEY"):
                evaluation.submit(source, output, paragraphs=False)
            request.assert_not_called()
            self.assertFalse(output.exists())
