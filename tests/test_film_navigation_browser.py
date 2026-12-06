"""Browser coverage for the Film-only episode navigation."""
import socket
import threading
import time

import pytest
import uvicorn

from conftest import launch_browser
from studio.app import app
from test_lipsync import film

playwright = pytest.importorskip("playwright.sync_api")


@pytest.fixture
def episode_server(film, monkeypatch):
    client, sid, eid, _shots, _music = film
    monkeypatch.setattr("studio.app._submit", lambda *args, **kwargs: {"id": "test"})
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}", sid, eid
    server.should_exit = True
    thread.join(timeout=5)


def test_takes_deep_link_redirects_to_film_and_legacy_episode_is_read_only(episode_server):
    base, sid, eid = episode_server
    with playwright.sync_playwright() as p:
        browser = launch_browser(p, "chromium")
        context = browser.new_context(viewport={"width": 1280, "height": 900}, service_workers="block")
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("**/api/status", lambda route: route.fulfill(json={"comfy": False, "comfy_host": "local", "ollama_models": [], "loras": [], "missing": []}))
        page.goto(f"{base}/#/s/{sid}/e/{eid}/takes")
        page.wait_for_function("location.hash.endsWith('/film')")
        page.locator("#convert-film").wait_for()
        assert page.locator('nav[aria-label="Episode stages"] a').count() == 1
        assert page.locator('nav[aria-label="Episode stages"] a .tl').inner_text() == "Film"
        assert page.locator(".take-editor, #take-library").count() == 0
        assert not errors, errors
        browser.close()
