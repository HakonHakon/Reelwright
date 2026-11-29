import json
import os
import time
import urllib.parse

import pytest
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from studio import chatgpt_plan


class FakeKeyring:
    priority = 1
    __module__ = "keyring.backends.SecretService"

    def __init__(self):
        self.values = {}

    def set_password(self, service, username, password):
        self.values[(service, username)] = password

    def get_password(self, service, username):
        return self.values.get((service, username))

    def delete_password(self, service, username):
        self.values.pop((service, username), None)


def use_fake_keyring(monkeypatch):
    fake = FakeKeyring()
    monkeypatch.setattr(chatgpt_plan, "_keyring", lambda: fake)
    return fake


class StreamResponse:
    status_code = 200
    ok = True

    def iter_lines(self, decode_unicode=True):
        yield 'data: {"type":"response.output_text.delta","delta":"{\\"ok\\":true}"}'
        yield 'data: {"type":"response.completed"}'

    def close(self):
        pass


def test_sign_in_uses_loopback_pkce_dynamic_registration(monkeypatch, tmp_path):
    monkeypatch.setattr(chatgpt_plan, "_profile_path", lambda: str(tmp_path / "chatgpt-plan.json"))
    use_fake_keyring(monkeypatch)
    opened = []
    monkeypatch.setattr(chatgpt_plan.webbrowser, "open", lambda url, new=0: opened.append(url) or True)
    result = chatgpt_plan.begin_sign_in()
    try:
        assert result["status"] == "pending"
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(opened[0]).query)
        assert query["client_id"] == ["dynamic_agent_client"]
        assert query["agent_name_hint"] == ["Reelwright"]
        assert query["ext_agent_host_id"][0].startswith("urn:uuid:")
        assert query["redirect_uri"][0].startswith("http://127.0.0.1:")
        assert query["code_challenge_method"] == ["S256"]
        assert "chatgpt.tokens.use.direct" in query["scope"][0].split()
        assert os.name == "nt" or os.stat(tmp_path / "chatgpt-plan.json").st_mode & 0o777 == 0o600   # Windows has no owner-only mode bits
    finally:
        chatgpt_plan._close_pending(result["attempt_id"])
        chatgpt_plan._pending.pop(result["attempt_id"], None)


def test_status_never_returns_credentials(monkeypatch, tmp_path):
    monkeypatch.setattr(chatgpt_plan, "_profile_path", lambda: str(tmp_path / "chatgpt-plan.json"))
    keyring = use_fake_keyring(monkeypatch)
    chatgpt_plan._write({"host_id": "urn:uuid:test", "profile": {
        "profile_id": "profile", "client_id": "oaiapp_test", "name": "User",
        "email": "user@example.test", "subject": "subject", "id_token": "id-secret",
        "access_token": "access-secret", "refresh_token": "refresh-secret",
        "expires_at": 9999999999, "scopes": ["resource.invoke", "chatgpt.tokens.use.direct"],
    }})
    status = chatgpt_plan.status()
    assert status["status"] == "connected" and status["sharing"] is True
    assert status["identity"]["email"] == "user@example.test"
    assert all(key not in status for key in ("access_token", "refresh_token", "id_token", "client_id"))
    raw = json.loads((tmp_path / "chatgpt-plan.json").read_text())
    assert "profile" not in raw and "access_token" not in raw["profiles"][0]
    assert any("access-secret" in secret for secret in keyring.values.values())


def test_profiles_can_be_switched_without_exposing_tokens(monkeypatch, tmp_path):
    monkeypatch.setattr(chatgpt_plan, "_profile_path", lambda: str(tmp_path / "chatgpt-plan.json"))
    use_fake_keyring(monkeypatch)
    chatgpt_plan._write({"host_id": "urn:uuid:test", "profiles": [
        {"profile_id": "one", "client_id": "client-one", "label": "one@example.test",
         "email": "one@example.test", "subject": "one", "access_token": "secret-one",
         "refresh_token": "refresh-one", "expires_at": 9999999999, "scopes": ["resource.invoke", "chatgpt.tokens.use.direct"]},
        {"profile_id": "two", "client_id": "client-two", "label": "two@example.test",
         "email": "two@example.test", "subject": "two", "access_token": "secret-two",
         "refresh_token": "refresh-two", "expires_at": 9999999999, "scopes": ["resource.invoke", "chatgpt.tokens.use.direct"]},
    ], "active_profile_id": "one"})
    switched = chatgpt_plan.select_profile("two")
    assert switched["identity"]["email"] == "two@example.test"
    assert all("access_token" not in item and "refresh_token" not in item for item in switched["profiles"])
    assert chatgpt_plan._profile()["client_id"] == "client-two"


def test_returning_sign_in_reuses_issued_client_and_account_hint(monkeypatch, tmp_path):
    monkeypatch.setattr(chatgpt_plan, "_profile_path", lambda: str(tmp_path / "chatgpt-plan.json"))
    use_fake_keyring(monkeypatch)
    chatgpt_plan._write({"host_id": "urn:uuid:host", "profiles": [
        {"profile_id": "one", "client_id": "oaiapp_issued", "label": "one@example.test",
         "email": "one@example.test", "subject": "subject-one", "id_token": "expired-id-token",
         "refresh_token": "refresh", "expires_at": 1, "scopes": []},
    ], "active_profile_id": "one"})
    result = chatgpt_plan.begin_sign_in(launch_browser=False)
    try:
        params = urllib.parse.parse_qs(urllib.parse.urlsplit(result["authorization_url"]).query)
        assert params["client_id"] == ["oaiapp_issued"]
        assert params["id_token_hint"] == ["expired-id-token"]
        assert params["login_hint"] == ["one@example.test"]
        assert "agent_name_hint" not in params
    finally:
        chatgpt_plan._close_pending(result["attempt_id"])
        chatgpt_plan._pending.pop(result["attempt_id"], None)


def test_disconnect_revokes_local_credentials_but_keeps_account_mapping(monkeypatch, tmp_path):
    monkeypatch.setattr(chatgpt_plan, "_profile_path", lambda: str(tmp_path / "chatgpt-plan.json"))
    use_fake_keyring(monkeypatch)
    chatgpt_plan._write({"host_id": "urn:uuid:test", "profiles": [
        {"profile_id": "one", "client_id": "client-one", "label": "one@example.test",
         "email": "one@example.test", "subject": "one", "access_token": "secret",
         "expires_at": 9999999999, "scopes": ["chatgpt.tokens.use.direct"]},
    ], "active_profile_id": "one"})
    result = chatgpt_plan.disconnect()
    saved = json.loads((tmp_path / "chatgpt-plan.json").read_text())
    assert result["status"] == "disconnected"
    assert saved["profiles"][0]["client_id"] == "client-one"
    assert saved["profiles"][0]["email"] == "one@example.test"
    assert "access_token" not in saved["profiles"][0] and "id_token" not in saved["profiles"][0]


def test_sign_in_identity_requires_signature_issuer_audience_and_nonce(monkeypatch):
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    class Key:
        key = private.public_key()

    class JWKClient:
        def __init__(self, *_args, **_kwargs):
            pass

        def get_signing_key_from_jwt(self, _token):
            return Key()

    class Discovery:
        ok = True

        def raise_for_status(self):
            pass

        def json(self):
            return {"issuer": "https://auth.openai.com", "jwks_uri": "https://auth.openai.com/jwks"}

    monkeypatch.setattr(chatgpt_plan.requests, "get", lambda *args, **kwargs: Discovery())
    monkeypatch.setattr(jwt, "PyJWKClient", JWKClient)
    now = int(time.time())
    token = jwt.encode({
        "iss": "https://auth.openai.com", "aud": "client-1", "sub": "account-1",
        "nonce": "nonce-1", "iat": now, "exp": now + 3600, "email": "user@example.test",
    }, private, algorithm="RS256")
    identity = chatgpt_plan._verify_identity(token, "client-1", "nonce-1")
    assert identity["sub"] == "account-1" and identity["email"] == "user@example.test"
    with pytest.raises(chatgpt_plan.ChatGPTPlanError, match="identity"):
        chatgpt_plan._verify_identity(token, "client-1", "wrong-nonce")


def test_plan_inference_requires_explicit_assistant_context(monkeypatch):
    monkeypatch.setattr(chatgpt_plan, "_access_token", lambda: pytest.fail("Must block before token use"))
    with pytest.raises(chatgpt_plan.ChatGPTPlanError, match="Assistant workflow"):
        chatgpt_plan.chat_json("model", "system", "user", {"type": "object"})


def test_plan_inference_is_non_stored_and_requires_completion(monkeypatch):
    captured = {}
    monkeypatch.setattr(chatgpt_plan, "_access_token", lambda: "test-oauth-token")

    def fake_post(url, headers, json, stream, timeout):
        captured.update(url=url, headers=headers, body=json, stream=stream, timeout=timeout)
        return StreamResponse()

    monkeypatch.setattr(chatgpt_plan.requests, "post", fake_post)
    with chatgpt_plan.assistant_plan_use():
        result = chatgpt_plan.chat_json(
            "model", "system", "user", {"type": "object", "properties": {"ok": {"type": "boolean"}}}
        )
    assert result == {"ok": True}
    assert captured["url"] == chatgpt_plan.RESPONSES_URL
    assert captured["headers"]["Authorization"] == "Bearer test-oauth-token"
    assert captured["body"]["store"] is False and captured["body"]["stream"] is True
