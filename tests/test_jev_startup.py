from fastapi.testclient import TestClient

from backend.api import create_app


def test_backend_starts_without_interactive_jev_configuration(tmp_path):
    client = TestClient(create_app(tmp_path / 'startup.sqlite3'))
    assert client.get('/api/jev/status').json() == {'configured': False}


def test_jev_settings_verification_activates_validator_in_memory(tmp_path, monkeypatch):
    import httpx

    def respond(request):
        assert request.url == 'https://jev.example/v1/chat/completions'
        assert request.headers['Authorization'] == 'Bearer private-test-key'
        return httpx.Response(200, json={'choices': [{'message': {'content': '{"verdict":"valid","confidence":0.99,"reason":"Readable","anomalies":[]}'}, 'finish_reason': 'stop'}]})

    original_init = __import__('backend.ocr.jev', fromlist=['JevSemanticValidator']).JevSemanticValidator.__init__

    def init_with_mock(self, config, *, api_key=None, transport=None):
        original_init(self, config, api_key=api_key, transport=httpx.MockTransport(respond))

    monkeypatch.setattr('backend.ocr.jev.JevSemanticValidator.__init__', init_with_mock)
    client = TestClient(create_app(tmp_path / 'configured.sqlite3'))
    result = client.post('/api/jev/verify', json={
        'base_url': 'https://jev.example/v1', 'model': 'jev-model',
        'api_key': 'private-test-key', 'timeout': 5,
    })
    assert result.status_code == 200
    assert result.json() == {'configured': True, 'model': 'jev-model', 'verified': True}
    assert client.get('/api/jev/status').json() == {'configured': True}


def test_jev_settings_rejects_invalid_response_and_does_not_echo_key(tmp_path, monkeypatch):
    import httpx

    from backend.ocr.jev import JevSemanticValidator
    original_init = JevSemanticValidator.__init__

    def init_with_mock(self, config, *, api_key=None, transport=None):
        transport = httpx.MockTransport(lambda _request: httpx.Response(200, text='upstream page', headers={'content-type': 'text/plain'}))
        original_init(self, config, api_key=api_key, transport=transport)

    monkeypatch.setattr(JevSemanticValidator, '__init__', init_with_mock)
    client = TestClient(create_app(tmp_path / 'invalid.sqlite3'))
    result = client.post('/api/jev/verify', json={
        'base_url': 'https://jev.example/v1', 'model': 'jev-model',
        'api_key': 'private-test-key', 'timeout': 5,
    })
    assert result.status_code == 502
    assert 'private-test-key' not in result.text
    assert 'http_200_non_json_body; content_type=text/plain; body_kind=non_json_text_or_binary' in result.text
    assert client.get('/api/jev/status').json() == {'configured': False}


def test_jev_settings_rejects_invalid_payload_without_secret_echo(tmp_path):
    client = TestClient(create_app(tmp_path / 'invalid-input.sqlite3'))
    result = client.post('/api/jev/verify', json={
        'base_url': 'not a URL', 'model': 'jev-model',
        'api_key': 'private-test-key', 'timeout': 5,
    })
    assert result.status_code == 422
    assert 'private-test-key' not in result.text
