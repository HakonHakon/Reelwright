import re
"""Real browser regression checks; run with PLAYWRIGHT_BROWSERS_PATH configured.

Uses temporary project data and an isolated local server, never the live studio.
"""
import io
import threading
import time

import pytest
from PIL import Image

from conftest import launch_browser

playwright = pytest.importorskip('playwright.sync_api')


@pytest.fixture
def mobile_server(tmp_path, monkeypatch):
    import socket
    import uvicorn
    from studio import settings, store, planner
    from studio.app import app
    monkeypatch.setattr(settings, 'DATA_ROOT', str(tmp_path))
    monkeypatch.setattr(settings, 'SETTINGS_PATH', str(tmp_path / 'settings.json'))
    settings.save({'image': {'width': 640, 'height': 360}, 'style_defaults': {'default_engine': 'wan', 'default_frame_source': 'zimage'}})
    sid = store.create_series('Mobile Test')['id']
    eid = store.create_episode(sid, 'Pilot')['id']
    shot = planner.new_shot(id='S01_SH01', order=0)
    store.update_episode(sid, eid, lambda e: e['shots'].append(shot))
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, log_level='error'))
    thread = threading.Thread(target=server.run, daemon=True); thread.start()
    for _ in range(100):
        if server.started: break
        time.sleep(.05)
    yield f'http://127.0.0.1:{port}', sid, eid
    server.should_exit = True; thread.join(timeout=5)


def photo():
    image = Image.new('RGB', (1000, 800), 'red')
    image.paste(Image.new('RGB', (1000, 400), 'blue'), (0,400))
    data = io.BytesIO(); image.save(data, format='JPEG')
    return {'name': 'phone.jpg', 'mimeType': 'image/jpeg', 'buffer': data.getvalue()}


def test_assistant_chat_turn_populates_story_for_project_creation(mobile_server):
    base, _sid, _eid = mobile_server
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
        page.route('**/api/status', lambda route: route.fulfill(json={'comfy': False, 'comfy_host': 'local',
                   'ollama_models': [], 'loras': [], 'missing': []}))
        page.route('**/api/ai', lambda route: route.fulfill(json={
            'connections': [], 'types': {}, 'presets': [], 'defaults': {'planner': 'ollama:qwen3.6', 'vision': 'ollama:qwen2.5vl'},
            'labels': {'planner': 'Ollama planner', 'vision': 'Ollama vision'},
            'choices': {'text': [{'ref': 'ollama:qwen3.6', 'label': 'Ollama · qwen3.6'}], 'image': []},
            'chatgpt_plan': {'status': 'disconnected', 'sharing': False},
        }))
        page.route('**/api/chatgpt/status', lambda route: route.fulfill(json={'status': 'disconnected', 'sharing': False}))
        page.route('**/api/models', lambda route: route.fulfill(json=[
            {'engine': 'infinitetalk', 'id': 'infinitetalk', 'name': 'InfiniteTalk · local', 'available': True},
        ]))
        page.route('**/api/assistant/chat', lambda route: route.fulfill(json={
            'reply': 'Great—here is a draft you can review.',
            'story_draft': 'A musician walks through the rain and performs a confident final chorus.',
            'project_name': 'Rain Notes', 'episode_title': 'The Hook', 'ready_to_build': True,
        }))
        page.goto(f'{base}/#/assistant')
        playwright.expect(page.get_by_role('heading', name='Create with Assistant')).to_be_visible()
        page.locator('#assistant-message').fill('A music video about a musician walking in rain.')
        page.locator('#assistant-send').tap()
        playwright.expect(page.locator('#assistant-story')).to_have_value(
            'A musician walks through the rain and performs a confident final chorus.')
        playwright.expect(page.locator('#assistant-build')).to_be_enabled()
        browser.close()


def test_ai_models_chatgpt_plan_sign_in_flow(mobile_server):
    base, _sid, _eid = mobile_server
    state = {"connected": False, "started": False}
    ai_view = {
        "connections": [{"id": "chatgpt_plan", "name": "ChatGPT plan", "type": "chatgpt_plan",
                        "base_url": "https://api.openai.com/v1", "api_key_env": "", "text_model": "",
                        "image_model": "", "max_refs": 0, "extra_models": "", "enabled": True,
                        "key": "ChatGPT plan" if state["connected"] else ""}],
        "types": {"chatgpt_plan": "ChatGPT plan (sign in)"}, "presets": [],
        "defaults": {"planner": "ollama:qwen3.6", "vision": "ollama:qwen2.5vl"},
        "labels": {"planner": "Ollama planner", "vision": "Ollama vision"},
        "choices": {"text": [{"ref": "ollama:qwen3.6", "label": "Ollama · qwen3.6"}], "image": []},
        "chatgpt_plan": {"status": "connected" if state["connected"] else "disconnected",
                         "sharing": state["connected"], "identity": {"email": "user@example.test"} if state["connected"] else {},
                             "profile_id": "profile-1" if state["connected"] else "",
                             "profiles": [{"id": "profile-1", "label": "user@example.test", "sharing": True,
                                           "status": "connected"}] if state["connected"] else []},
    }
    def current_ai():
        return {
            **ai_view,
            "connections": [{**ai_view["connections"][0], "key": "ChatGPT plan" if state["connected"] else ""}],
            "chatgpt_plan": {"status": "connected" if state["connected"] else "disconnected",
                             "sharing": state["connected"],
                             "identity": {"email": "user@example.test"} if state["connected"] else {},
                             "profile_id": "profile-1" if state["connected"] else "",
                             "profiles": [{"id": "profile-1", "label": "user@example.test", "sharing": True,
                                           "status": "connected"}] if state["connected"] else []},
        }
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1024, "height": 768})
        page.route("**/api/status", lambda route: route.fulfill(json={"comfy": False, "comfy_host": "local",
                   "ollama_models": [], "loras": [], "missing": []}))
        page.route("**/api/ai", lambda route: route.fulfill(json=current_ai()))
        page.route("**/api/chatgpt/status", lambda route: route.fulfill(json=current_ai()["chatgpt_plan"]))
        page.route("**/api/chatgpt/connect", lambda route: (state.update(started=True) or route.fulfill(json={
            "attempt_id": "attempt", "status": "pending", "authorization_url": "https://auth.openai.com/authorize",
        })))
        page.route("**/api/chatgpt/connect/attempt", lambda route: (state.update(connected=True) or route.fulfill(json={
            "status": "connected", "error": "",
        })))
        page.route("**/api/chatgpt/models", lambda route: route.fulfill(json={"models": [{"slug": "gpt-test", "display_name": "GPT test"}]}))
        page.route("https://auth.openai.com/**", lambda route: route.fulfill(status=200, body="Sign in mock"))
        page.goto(f"{base}/#/ai")
        button = page.get_by_role("button", name="Continue with ChatGPT")
        playwright.expect(button).to_be_visible()
        button.click()
        playwright.expect(page.get_by_role("button", name="Reconnect selected account")).to_be_visible(timeout=5000)
        assert state["started"] and state["connected"]
        browser.close()



def test_installable_shell_and_offline_recovery(mobile_server):
    import requests
    base,sid,eid=mobile_server
    with playwright.sync_playwright() as p:
        browser=p.chromium.launch(headless=True)
        context=browser.new_context(viewport={'width':390,'height':844},is_mobile=True,has_touch=True)
        page=context.new_page()
        page.goto(base)
        page.evaluate('navigator.serviceWorker.ready')
        page.wait_for_function('navigator.serviceWorker.controller !== null')
        assert page.evaluate('window.isSecureContext')
        manifest=page.evaluate('fetch(document.querySelector("link[rel=manifest]").href).then(r=>r.json())')
        assert manifest['display']=='standalone'
        page.evaluate('fetch("/api/series").then(r=>r.json())')
        cached=page.evaluate('caches.keys().then(keys=>Promise.all(keys.map(k=>caches.open(k).then(c=>c.keys().then(rs=>rs.map(r=>r.url))))))')
        assert not any('/api/' in url or '/media/' in url for group in cached for url in group)
        context.set_offline(True)
        page.reload()
        page.get_by_role('heading',name='Your studio is offline').wait_for()
        context.set_offline(False)
        page.get_by_role('link',name='Try again').click()
        page.get_by_role('heading',name='Projects',exact=True).wait_for()
        assert len(requests.get(base+'/api/series').json())==1
        browser.close()


def test_home_projects_default_to_recent_then_keep_manual_order(mobile_server):
    base, _, _ = mobile_server
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(base)
        page.evaluate("""async () => {
          await fetch('/api/series', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({name: 'Newer project'})
          });
        }""")
        page.reload()
        page.get_by_role('heading', name='Projects', exact=True).wait_for()
        cards = page.locator('.sheet h3')
        assert cards.all_text_contents() == ['Newer project', 'Mobile Test']

        page.get_by_role('button', name='Move Newer project down').click()
        page.wait_for_function("document.querySelector('.sheet h3')?.textContent === 'Mobile Test'")
        assert cards.all_text_contents() == ['Mobile Test', 'Newer project']
        page.reload()
        page.wait_for_function("document.querySelector('.sheet h3')?.textContent === 'Mobile Test'")
        assert cards.all_text_contents() == ['Mobile Test', 'Newer project']
        browser.close()
