import io
import json
import os
import socket
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from app.ai.model import APIModel, ModelFailure, NoRedirect


class ModelTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {'DEEPSEEK_API_KEY': 'test-not-a-real-key',
                                         'AI_MODEL': 'deepseek-flash', 'AI_API_URL': 'https://api.deepseek.com/chat/completions', 'AI_TIMEOUT_SECONDS': '15'})
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_payload_and_response(self):
        class Opener:
            def open(inner, request, timeout):
                body = json.loads(request.data)
                self.assertEqual(body['model'], 'deepseek-flash')
                self.assertEqual(body['thinking']['type'], 'disabled')
                self.assertEqual(timeout, 3)
                return io.BytesIO(json.dumps({'choices': [{'message': {'content': '{}'}}]}).encode())
        with patch('app.ai.model.build_opener', return_value=Opener()):
            self.assertEqual(APIModel().generate([], 3), '{}')

    def test_errors_are_sanitized(self):
        errors = [(HTTPError('https://x', 429, 'secret', {}, None), 'MODEL_RATE_LIMIT'),
                  (HTTPError('https://x', 401, 'secret', {}, None), 'MODEL_HTTP_ERROR'),
                  (URLError(socket.timeout()), 'MODEL_TIMEOUT'),
                  (URLError('private diagnostic'), 'MODEL_NETWORK_ERROR')]
        for error, expected in errors:
            with patch('app.ai.model.build_opener') as opener:
                opener.return_value.open.side_effect = error
                with self.assertRaises(ModelFailure) as raised:
                    APIModel().generate([], 2)
                self.assertEqual(str(raised.exception), expected)

    def test_invalid_or_oversized_response(self):
        for body in (b'bad-json', b'{}', b'x' * (256 * 1024 + 1)):
            with patch('app.ai.model.build_opener') as opener:
                opener.return_value.open.return_value = io.BytesIO(body)
                with self.assertRaises(ModelFailure) as raised:
                    APIModel().generate([], 2)
                self.assertEqual(raised.exception.code, 'MODEL_INVALID_RESPONSE')

    def test_reject_unsafe_endpoint(self):
        for url in ('http://example.com', 'https://user:pass@example.com', 'https://example.com/#fragment'):
            with patch.dict(os.environ, {'AI_API_URL': url}):
                with self.assertRaises(ValueError):
                    APIModel()

    def test_redirect_disabled(self):
        self.assertIsNone(NoRedirect().redirect_request(None, None, 302, None, {}, 'https://other'))


if __name__ == '__main__':
    unittest.main()
