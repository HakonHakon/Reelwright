"""Real browser coverage for room/camera selection in the existing Film tab."""
import json
import socket
import threading
import time

import pytest
import uvicorn

from conftest import launch_browser
from test_studio_locations3d import library, render_project
from studio import app as web, store
from tools.locations.camera_kit import create_kit
from tools.locations.versions import tree_files

playwright = pytest.importorskip('playwright.sync_api')


@pytest.fixture
def browser_project(render_project, library, monkeypatch):
    sid, eid, _ = render_project
    spec = json.loads((library / 'build_spec.json').read_text())
    spec['cameras'] = create_kit(spec)
    spec['prop_states'] = {'default': {}, 'tidy': {}}
    (library / 'build_spec.json').write_text(json.dumps(spec))
    (library / 'approval.json').write_text(json.dumps({'approved_at': 'fixture', 'location_id': 'room',
                                                      'version': 'v001', 'files': tree_files(library)}))
    queued = []
    monkeypatch.setattr(web, '_submit', lambda kind, title, fn, **kw: queued.append(kw) or {'id': 'browser-render'})
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(web.app, host='127.0.0.1', port=port, log_level='error'))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(.05)
    yield f'http://127.0.0.1:{port}', sid, eid, queued
    server.should_exit = True
    thread.join(timeout=5)


def test_mobile_room_picker_and_named_camera_update_real_film_state(browser_project):
    base, sid, eid, queued = browser_project
    with playwright.sync_playwright() as p:
        browser = launch_browser(p, 'chromium')
        page = browser.new_page(viewport={'width': 390, 'height': 844}, service_workers='block')
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.route('**/api/status', lambda route: route.fulfill(json={'comfy': False, 'comfy_host': 'local', 'ollama_models': [], 'loras': [], 'missing': []}))
        page.goto(f'{base}/#/s/{sid}/e/{eid}/film/cast')
        page.locator("[data-film-open='SC1']").click()
        try:
            page.locator('[data-location3d]').wait_for(timeout=10000)
        except Exception:
            print('BROWSER URL', page.url, 'ERRORS', errors, 'BODY', page.locator('body').inner_text()[:2500])
            raise
        assert page.locator('[data-location3d]').input_value() == 'room@v001'
        with page.expect_response('**/location3d'):
            page.locator('[data-location3d-light]').select_option('night')
        page.wait_for_function("document.querySelector('[data-location3d-light]')?.value === 'night'")
        assert store.get_episode(sid, eid)['film']['scenes'][0]['set3d']['light'] == 'night'
        with page.expect_response('**/location3d'):
            page.locator('[data-location3d-state]').select_option('tidy')
        page.wait_for_function("document.querySelector('[data-location3d-state]')?.value === 'tidy'")
        binding = store.get_episode(sid, eid)['film']['scenes'][0]['set3d']
        assert binding['prop_state'] == 'tidy' and binding['light'] == 'night'
        page.locator('[data-render3d]').click()
        page.wait_for_timeout(200)
        assert queued[-1]['scene_id'] == 'SC1'
        page.goto(f'{base}/#/s/{sid}/e/{eid}/film/beats')
        page.locator("[data-film-open='B1']").click()
        dialog = page.get_by_role('dialog')
        dialog.locator('[data-camera3d-name]').select_option('cam.demo.a.MCU')
        with page.expect_response('**/film/3d/render'):
            dialog.locator('[data-camera3d-save]').click()
        current = store.get_episode(sid, eid)['film']['scenes'][0]['beats'][0]
        assert current['present'] == ['a'] and current['framing'] == 'medium close-up'
        assert queued[-1]['beat_ids'] == ['B1']
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
        assert not errors, errors
        browser.close()
