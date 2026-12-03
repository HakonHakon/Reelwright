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



def _open_frame_card(page, shot='S01_SH01'):
    """Per-shot frame cards live in the collapsed "All frames & advanced tools" section of the Create tab."""
    page.locator('.ms-library > summary').tap()
    card = page.locator(f'[data-card="{shot}"]')
    if 'folded' in (card.get_attribute('class') or ''):
        page.locator(f'[data-card-fold="{shot}"]').first.tap()
    playwright.expect(card).not_to_have_class(re.compile(r'\bfolded\b'))

def test_frames_identity_source_and_composition_preview(mobile_server, tmp_path):
    from studio import store
    base, sid, eid = mobile_server
    for name, color in [('composition.png', 'blue'), ('identity.png', 'red')]:
        Image.new('RGB', (64, 96), color).save(tmp_path / name)
    def prepare(ep):
        ep['shots'][0]['frame_source'] = 'qwen_refs'
        ep['shots'][0]['frame']['candidates'] = [
            {'file': 'identity.png', 'source': 'qwen_refs', 'composition': 'composition.png'}]
    store.update_episode(sid, eid, prepare)
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.route('**/api/status', lambda route: route.fulfill(json={'comfy': False,
                   'comfy_host': 'local', 'ollama_models': [], 'loras': [], 'missing': []}))
        page.route('**/frames', lambda route: route.fulfill(json={'id': 'identity-test'}))
        page.goto(f'{base}/#/s/{sid}/e/{eid}/frames')
        _open_frame_card(page)
        playwright.expect(page.locator('#src-S01_SH01 option:checked')).to_have_text('Z-Image + Qwen identity')
        page.locator('.cand-more summary').tap()
        page.get_by_role('button', name='View composition before identity', exact=True).tap()
        playwright.expect(page.locator('#lightbox.on')).to_be_visible()
        playwright.expect(page.locator('#lb-img')).to_have_attribute('src', '/media/composition.png')
        page.keyboard.press('Escape')
        page.locator('#src-S01_SH01').select_option('qwen_refs')
        with page.expect_request('**/frames') as request:
            page.locator('[data-render]').tap()
        assert request.value.post_data_json['source'] == 'qwen_refs'
        assert not page.evaluate('document.documentElement.scrollWidth > innerWidth')
        assert not errors, errors
        browser.close()


def test_shot_blocking_can_be_reviewed_and_edited_without_prompt_overrides(mobile_server):
    from studio import store
    base, sid, eid = mobile_server
    store.save_character(sid, store.new_character('Maryam', appearance='dark hair', outfits={'default': 'cream sweater'}))
    plan = {'camera': 'eye level outside', 'layout': 'closed bakery window between camera and subject',
            'moment': 'waiting behind glass', 'lighting': 'warm inside, blue night outside',
            'subjects': [{'id':'maryam', 'position':'right', 'space':'inside', 'depth':'background',
                          'zone':'inside behind glass', 'pose':'standing', 'facing':'outward',
                          'gaze_target':'offscreen', 'gaze_direction':'toward street left', 'expression':'guarded',
                          'visibility':'upper_body', 'wardrobe_state':'dry'}],
            'props': [], 'constraints': ['Only one woman']}
    def prepare(ep):
        ep['shots'][0].update(characters=[{'id':'maryam'}], first_frame=plan)
    store.update_episode(sid, eid, prepare)
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={'width':390,'height':844}, is_mobile=True, has_touch=True)
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.route('**/api/status', lambda route: route.fulfill(json={'comfy':False,'comfy_host':'local',
                   'ollama_models':[],'loras':[],'missing':[]}))
        page.goto(f'{base}/#/s/{sid}/e/{eid}/shots')
        page.locator('.sr-toggle').tap()
        page.locator('.sr-blocking summary').tap()
        zone = page.locator('[data-f="first_frame.subjects.0.zone"]')
        playwright.expect(zone).to_have_value('inside behind glass')
        zone.fill('inside, one metre behind the closed glass')
        page.locator('.sr-prompts summary').tap()
        playwright.expect(page.locator('[data-f="image_prompt_override"]')).to_be_disabled()
        with page.expect_response('**/shots'):
            page.locator('#save').tap()
        assert store.get_episode(sid,eid)['shots'][0]['first_frame']['subjects'][0]['zone'] == 'inside, one metre behind the closed glass'
        assert not page.evaluate('document.documentElement.scrollWidth > innerWidth')
        assert not errors, errors
        browser.close()


@pytest.mark.parametrize('engine', ['chromium', 'webkit'])
def test_touch_crop_upload_and_mobile_layout(mobile_server, engine, tmp_path):
    from studio import store
    base,sid,eid = mobile_server
    with playwright.sync_playwright() as p:
        browser = launch_browser(p, engine)
        context = browser.new_context(viewport={'width':390,'height':844},is_mobile=True,has_touch=True)
        page = context.new_page(); errors=[]
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.route('**/api/status', lambda route: route.fulfill(json={'comfy':False,'comfy_host':'local','ollama_models':[],'loras':[],'missing':[]}))
        page.goto(f'{base}/#/s/{sid}/e/{eid}/frames')
        with page.expect_file_chooser() as chooser:
            page.locator('.ms-editor [data-upframe]').tap()
        chooser.value.set_files(photo())
        page.wait_for_function('!document.querySelector("#ck").disabled')
        page.locator('#cs').fill('50')
        before = page.locator('#cb').bounding_box()
        box = page.locator('#cb')
        if engine == 'chromium':
            session=context.new_cdp_session(page)
            session.send('Input.dispatchTouchEvent', {'type':'touchStart','touchPoints':[{'x':before['x']+20,'y':before['y']+20}]})
            session.send('Input.dispatchTouchEvent', {'type':'touchMove','touchPoints':[{'x':before['x']+45,'y':before['y']+45}]})
            session.send('Input.dispatchTouchEvent', {'type':'touchEnd','touchPoints':[]})
        else:
            page.mouse.move(before['x']+20,before['y']+20);page.mouse.down()
            page.mouse.move(before['x']+45,before['y']+45,steps=5);page.mouse.up()
        after=box.bounding_box()
        assert after['x'] > before['x'] and after['y'] > before['y']
        # Background job completion must not discard the active crop.
        page.route('**/api/jobs', lambda route: route.fulfill(json=[{'id':'done','status':'done','title':'Test','progress':[1,1],'log':[],'error':''}]))
        page.evaluate('App.lastJobs.done="running"; pollJobs()')
        assert page.locator('#ck').is_visible()
        page.set_viewport_size({'width':844,'height':390})
        page.wait_for_timeout(100)
        playwright.expect(page.locator('#ck')).to_be_in_viewport()
        page.set_viewport_size({'width':390,'height':844})
        page.wait_for_timeout(300)
        page.locator('#ck').tap()
        page.wait_for_timeout(1000)
        page.screenshot(path=str(tmp_path/'crop-result.png'))
        page.get_by_text('Uploaded and selected.', exact=True).wait_for(timeout=5000)
        episode=store.get_episode(sid,eid)
        assert len(episode['shots'][0]['frame']['candidates']) == 1
        assert episode['shots'][0]['frame']['selected'] == 0
        saved=Image.open(store.abs_media(episode['shots'][0]['frame']['candidates'][0]['file']))
        assert saved.getpixel((320,180))[2] > 200
        # Cancelling resolves the upload and allows the exact same photo to be chosen again.
        page.locator('.ms-editor [data-upframe]').set_input_files(photo())
        page.locator('#cn').tap()
        page.wait_for_function('!App.interactionBusy',timeout=5000)
        page.locator('.ms-editor [data-upframe]').set_input_files(photo())
        page.locator('#cn').wait_for()
        page.keyboard.press('Escape')
        page.wait_for_function('!App.interactionBusy',timeout=5000)
        page.locator('.ms-editor [data-upend]').set_input_files(photo())
        page.wait_for_function('!document.querySelector("#ck").disabled')
        page.locator('#ck').tap(); page.get_by_text('End frame set.', exact=True).wait_for()
        assert store.get_episode(sid,eid)['shots'][0]['end_frame']
        from pillow_heif import from_pillow
        heic=tmp_path/'phone.heic';from_pillow(Image.new('RGB',(200,160),'green')).save(heic)
        page.locator('.ms-editor [data-upframe]').set_input_files(str(heic))
        page.wait_for_function('!document.querySelector("#ck").disabled')
        page.locator('#ck').tap()
        page.wait_for_function('!App.interactionBusy')
        assert len(store.get_episode(sid,eid)['shots'][0]['frame']['candidates'])==2
        for width in [320,390,768,1440]:
            page.set_viewport_size({'width':width,'height':844})
            for tab in ['story','shots','frames','takes','cut']:
                page.goto(f'{base}/#/s/{sid}/e/{eid}/{tab}')
                page.locator('#tab').wait_for()
                page.wait_for_timeout(50)
                assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth + 1'), (engine,width,tab)
        page.set_viewport_size({'width':390,'height':844})
        page.evaluate('setCollapsed(true)')
        page.locator('#menu-btn').tap()
        playwright.expect(page.locator('#nav').get_by_text('Settings',exact=True)).to_be_visible()
        page.locator('#menu-backdrop').tap(position={'x':370,'y':600})  # clear of any toast at the top
        assert not page.evaluate('document.querySelector("#app").classList.contains("menu")')
        page.screenshot(path=str(tmp_path/f'{engine}-mobile.png'))
        assert not errors, errors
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


def test_character_reference_correction_model_settings(mobile_server):
    from studio import settings
    base, sid, eid = mobile_server
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.route('**/api/status', lambda route: route.fulfill(json={'comfy': False, 'comfy_host': 'local',
                    'ollama_models': [], 'loras': [], 'missing': []}))
        page.goto(f'{base}/#/models')
        page.locator('#face-model').select_option('minimax_identity')
        page.get_by_text('Local character reference files', exact=True).tap()
        page.locator('#identity-unet').fill('custom-ref2va.safetensors')
        page.locator('#save-models').tap()
        page.get_by_text('Model settings saved.', exact=True).first.wait_for()
        cfg = settings.load()['face_correction']
        assert cfg['model'] == 'minimax_identity'
        assert cfg['identity_unet'] == 'custom-ref2va.safetensors'
        assert cfg['identity_lora'] == 'h3_character_swap_v1.5.safetensors'
        page.goto(f'{base}/#/s/{sid}/e/{eid}/takes')
        assert page.locator('#face-S01_SH01').input_value() == 'minimax_identity'
        page.goto(f'{base}/#/models')
        page.locator('#face-model').select_option('qwen_identity')
        page.locator('#save-models').tap()
        page.get_by_text('Model settings saved.', exact=True).first.wait_for()
        page.goto(f'{base}/#/s/{sid}/e/{eid}/takes')
        assert page.locator('#face-S01_SH01').input_value() == 'qwen_identity'
        from studio import store
        store.save_character(sid, store.new_character('Maryam', appearance='dark hair', outfits={'default': 'cream sweater'}))
        def one_character_with_a_frame(e):   # face correction is offered for single-character shots
            e['shots'][0]['characters'] = [{'id': 'maryam', 'position': 'center', 'outfit': 'default'}]
            e['shots'][0]['frame']['candidates'].append({'file': 'source.png', 'source': 'upload'})
        store.update_episode(sid, eid, one_character_with_a_frame)
        page.goto(f'{base}/#/s/{sid}/e/{eid}/frames')
        _open_frame_card(page)
        sent = []
        def submit(route):
            sent.append(route.request.post_data_json)
            route.fulfill(json={'id': 'qwen-test'})
        page.route('**/frame_correction', submit)
        page.locator('[data-qwenface="0"]').tap()
        page.wait_for_function('true'); [page.wait_for_timeout(100) for _ in range(30) if not sent]  # the request is asynchronous
        assert sent == [{'index': 0}]
        assert not errors, errors
        browser.close()


@pytest.mark.parametrize('engine', ['chromium', 'webkit'])
def test_music_upload_asks_before_lipsync_and_selects_the_singer(mobile_server, engine, monkeypatch):
    import shutil
    import subprocess
    import wave
    from pathlib import Path
    from studio import store, planner, settings
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
        pytest.skip('requires ffmpeg and ffprobe')
    base, sid, eid = mobile_server
    for name in ['Hakon', 'Maryam']:
        store.save_character(sid, store.new_character(name))
    def prepare(ep):
        ep['shots'][0]['characters'] = [{'id': 'hakon'}]
        ep['shots'][0]['takes']['items'] = [{'file': 'hakon.mp4'}]
        second = planner.new_shot(id='S02_SH01', order=1)
        second['characters'] = [{'id': 'maryam'}]
        second['takes']['items'] = [{'file': 'maryam.mp4'}]
        ep['shots'].append(second)
    store.update_episode(sid, eid, prepare)
    for name in ['hakon', 'maryam']:
        subprocess.run(['ffmpeg', '-y', '-v', 'error', '-f', 'lavfi', '-i',
                        'color=c=blue:s=64x96:r=30:d=1', '-c:v', 'libx264',
                        str(Path(settings.DATA_ROOT) / f'{name}.mp4')], check=True)
    wav = io.BytesIO()
    with wave.open(wav, 'wb') as audio:
        audio.setnchannels(1); audio.setsampwidth(2); audio.setframerate(16000)
        audio.writeframes(b'\x00\x00' * 16000)
    upload = {'name': 'song.wav', 'mimeType': 'audio/wav', 'buffer': wav.getvalue()}
    with playwright.sync_playwright() as p:
        browser = launch_browser(p, engine)
        page = browser.new_page(viewport={'width':390, 'height':844}, is_mobile=True, has_touch=True)
        errors, submitted = [], []
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.route('**/api/status', lambda route: route.fulfill(json={'comfy':False, 'comfy_host':'local',
                    'ollama_models':[], 'loras':[], 'missing':[]}))
        def submit(*args, **params):
            submitted.append({'shot_ids': [c['shot_id'] for c in params['timeline'] if c['sync']],
                              'audio_offset': params['audio_offset'], 'isolate_vocals': params['isolate_vocals']})
            return {'id': 'lip-test', 'title': 'Lip-sync test'}
        monkeypatch.setattr('studio.app._submit', submit)
        page.goto(f'{base}/#/s/{sid}/e/{eid}/cut')
        page.locator('#mfile').set_input_files(upload)
        page.locator('#msave').tap()
        page.get_by_text('Would you like to lip-sync the video to the voice in this upload?', exact=True).wait_for()
        assert not submitted
        page.locator('#ask-no').tap()
        assert not submitted
        # Saving volume alone must not prompt or submit again.
        page.locator('#mvol').fill('0.5'); page.locator('#msave').tap()
        playwright.expect(page.locator('#modal')).to_be_hidden()
        page.locator('#mfile').set_input_files(upload)
        page.locator('#msave').tap(); page.locator('#ask-yes').tap()
        page.locator('#lip-character').select_option('maryam')
        assert page.locator('[data-lip-shot="S02_SH01"]').is_checked()
        assert not page.locator('[data-lip-shot="S01_SH01"]').is_checked()
        page.locator('#lip-offset').fill('0.2')
        page.locator('#lip-vocals').uncheck()
        assert not page.evaluate('document.documentElement.scrollWidth > innerWidth')
        with page.expect_request('**/lipsync'):
            page.locator('#lip-run').tap()
        playwright.expect(page.locator('#modal')).to_be_hidden()
        assert submitted == [{'shot_ids':['S02_SH01'], 'audio_offset':.2, 'isolate_vocals':False}]
        assert not errors, errors
        browser.close()
