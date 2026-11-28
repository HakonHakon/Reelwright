from fastapi.testclient import TestClient

from studio import assistant, settings
from studio.app import app


def make_client(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(settings, "SETTINGS_PATH", str(tmp_path / "settings.json"))
    return TestClient(app, client=("127.0.0.1", 43210))


def chat(client, monkeypatch, model_reply, text="Help me plan a music video.", captured=None):
    def fake_chat(s, role, system, user, schema, **kwargs):
        if captured is not None:
            captured.update(system=system, user=user, schema=schema)
        return model_reply
    monkeypatch.setattr("studio.app.llm.chat", fake_chat)
    return client.post("/api/assistant/chat", json={"messages": [{"role": "user", "content": text}]})


def on_topic(**overrides):
    reply = {"in_scope": True, "reply": "Here is a plan.", "story_draft": "A singer on a rooftop at dawn.",
             "project_name": "Rooftop", "episode_title": "Dawn", "ready_to_build": True}
    reply.update(overrides)
    return reply


def test_system_prompt_carries_studio_knowledge_and_scope_rules(monkeypatch, tmp_path):
    captured = {}
    response = chat(make_client(monkeypatch, tmp_path), monkeypatch, on_topic(), captured=captured)
    assert response.status_code == 200
    system = captured["system"]
    assert "InfiniteTalk" in system and "first frame" in system.lower()      # knows how the Studio works
    assert "only" in system.lower() and "refuse" in system.lower()          # scope rule is stated
    assert "in_scope" in captured["schema"]["required"]


def test_off_topic_answer_is_replaced_by_the_refusal(monkeypatch, tmp_path):
    response = chat(make_client(monkeypatch, tmp_path), monkeypatch,
                    on_topic(in_scope=False, reply="The capital of France is Paris.", story_draft="Paris facts"),
                    text="What is the capital of France?")
    body = response.json()
    assert response.status_code == 200
    assert body["reply"] == assistant.REFUSAL
    assert body["story_draft"] == "" and body["ready_to_build"] is False and body["in_scope"] is False


def test_missing_scope_flag_is_treated_as_off_topic(monkeypatch, tmp_path):
    reply = on_topic(); reply.pop("in_scope")
    body = chat(make_client(monkeypatch, tmp_path), monkeypatch, reply).json()
    assert body["reply"] == assistant.REFUSAL


def test_code_in_a_reply_is_refused_even_when_marked_in_scope(monkeypatch, tmp_path):
    body = chat(make_client(monkeypatch, tmp_path), monkeypatch,
                on_topic(reply="Sure:\n```python\nprint('hi')\n```"), text="Write me a python script").json()
    assert body["reply"] == assistant.REFUSAL


def test_long_replies_are_capped(monkeypatch, tmp_path):
    body = chat(make_client(monkeypatch, tmp_path), monkeypatch, on_topic(reply="word " * 2000)).json()
    assert len(body["reply"]) <= assistant.MAX_REPLY_CHARS


def test_on_topic_answer_passes_through(monkeypatch, tmp_path):
    body = chat(make_client(monkeypatch, tmp_path), monkeypatch, on_topic()).json()
    assert body["reply"] == "Here is a plan." and body["ready_to_build"] is True and body["in_scope"] is True
