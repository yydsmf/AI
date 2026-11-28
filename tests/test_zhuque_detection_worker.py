import unittest
from unittest.mock import patch

from gpt_desktop.workers import ZhuqueDetectionWorker


class FakeResponse:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self.payload = payload
        self.closed = False

    def json(self):
        return self.payload

    def close(self):
        self.closed = True


class FakeSession:
    def __init__(self, response):
        self.response = response
        self.closed = False
        self.calls = []
        self.trust_env = True

    def post(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return self.response

    def close(self):
        self.closed = True


class ZhuqueDetectionWorkerTests(unittest.TestCase):
    def test_run_posts_documented_payload_and_emits_result(self):
        response = FakeResponse(
            200,
            {
                "status": "success",
                "labels_ratio": {"0": 0, "1": 0.9, "2": 0.1},
                "segment_labels": [],
            },
        )
        session = FakeSession(response)
        worker = ZhuqueDetectionWorker("secret", "第一段\n\n第二段", is_merge=False)
        results = []
        failures = []
        worker.result_ready.connect(results.append)
        worker.failed.connect(failures.append)
        with patch("gpt_desktop.workers.requests.Session", return_value=session):
            worker.run()

        self.assertEqual(failures, [])
        self.assertEqual(results[0]["status"], "success")
        self.assertFalse(session.trust_env)
        self.assertEqual(len(session.calls), 1)
        args, kwargs = session.calls[0]
        self.assertEqual(args[0], "https://ai-gateway.edgeone.link/v1/providers/zhuque-text/classify")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer secret")
        self.assertEqual(kwargs["json"], {"text": "第一段\n\n第二段", "is_merge": False})
        self.assertEqual(kwargs["timeout"], (10, 90))
        self.assertTrue(response.closed)
        self.assertTrue(session.closed)

    def test_http_error_uses_api_message(self):
        response = FakeResponse(401, {"msg": "invalid key"})
        session = FakeSession(response)
        worker = ZhuqueDetectionWorker("secret", "正文")
        failures = []
        worker.failed.connect(failures.append)
        with patch("gpt_desktop.workers.requests.Session", return_value=session):
            worker.run()
        self.assertEqual(failures, ["朱雀接口错误 401：invalid key"])

    def test_empty_text_fails_without_network_request(self):
        worker = ZhuqueDetectionWorker("secret", " ")
        failures = []
        worker.failed.connect(failures.append)
        with patch("gpt_desktop.workers.requests.Session") as session_factory:
            worker.run()
        session_factory.assert_not_called()
        self.assertEqual(failures, ["当前章节没有可检测的正文。"])


if __name__ == "__main__":
    unittest.main()
