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
        assert page.locator(".take-editor, #take-library").count() == 0
        assert not errors, errors
        browser.close()


def test_advanced_workspace_shares_selected_shot_on_phone(episode_server):
    base, sid, eid = episode_server
    with playwright.sync_playwright() as p:
        browser = launch_browser(p, "chromium")
        page = browser.new_page(viewport={"width": 390, "height": 844}, service_workers="block")
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        assert page.request.post(f"{base}/api/s/{sid}/e/{eid}/convert_film").ok
        page.route("**/api/models", lambda route: route.fulfill(json=[
            {"id": "external-video", "engine": "openart_mcp", "name": "External Video · MCP", "available": True}
        ]))
        page.goto(f"{base}/#/s/{sid}/e/{eid}/film/beats")
        page.get_by_role("link", name="Advanced", exact=True).click()
        page.locator("[data-film-open='S02_SH01']").click()
        editor = page.get_by_role("dialog")
        editor.locator(".beat[data-beat='S02_SH01']").wait_for()
        assert page.evaluate("document.documentElement.scrollWidth === document.documentElement.clientWidth")
        editor.get_by_role("button", name="Close").click()
        assert page.locator("[data-film-open='S02_SH01']").evaluate("(el) => el === document.activeElement")
        page.get_by_role("link", name="Takes", exact=True).click()
        page.locator("[data-film-open='S02_SH01']").click()
        editor.locator(".film-advanced-take[data-beat='S02_SH01']").wait_for()
        options = editor.locator("[data-manual-video-model] option")
        assert options.count() > 5
        assert options.filter(has_text="External Video").count() == 1
        editor.locator("[data-take-preview]").first.wait_for()
        editor.get_by_role("button", name="Close").click()
        page.get_by_role("link", name="Timeline", exact=True).click()
        page.locator("[data-rail-clip]").first.wait_for()
        page.locator("[data-rail-clip]").last.click()
        assert page.locator("[data-rail-clip]").last.get_attribute("aria-pressed") == "true"
        page.locator("[data-cut-open-segment]").last.click()
        page.locator("#modal [data-seg-save]").wait_for()
        page.keyboard.press("Escape")
        page.locator("#modal").wait_for(state="hidden")
        assert page.evaluate("document.documentElement.scrollWidth === document.documentElement.clientWidth")
        page.get_by_role("link", name="Film", exact=True).click()
        page.wait_for_function("location.hash.endsWith('/film/beats')")
        page.get_by_role("link", name="Cast & sets", exact=True).click()
        page.locator("[data-film-open]").first.click()
        editor.get_by_role("button", name="Generate set picture").wait_for()
        assert page.evaluate("document.documentElement.scrollWidth === document.documentElement.clientWidth")
        assert not errors, errors
        browser.close()


def test_beat_popup_shows_manual_generation_and_uses_selected_models(episode_server):
    from studio import store

    base, sid, eid = episode_server
    bid = "S01_SH01"
    with playwright.sync_playwright() as p:
        browser = launch_browser(p, "chromium")
        page = browser.new_page(viewport={"width": 390, "height": 844}, service_workers="block")
        assert page.request.post(f"{base}/api/s/{sid}/e/{eid}/convert_film").ok

        def approve_fixture_picture(episode):
            first_beat = episode["film"]["scenes"][0]["beats"][0]
            first_beat["keyframe"].update(selected="fixture.png", status="passed", approved=True)
        store.update_episode(sid, eid, approve_fixture_picture)

        page.route("**/api/models", lambda route: route.fulfill(json=[
            {"id": "example", "engine": "openart", "name": "Example Video", "available": True}
        ]))
        submitted_images = []
        submitted_videos = []

        def queue(route, submitted):
            submitted.append(route.request.post_data_json)
            route.fulfill(json={"id": "test", "title": "Test generation"})

        page.route("**/film/keyframes", lambda route: queue(route, submitted_images))
        page.route("**/film/manual-video", lambda route: queue(route, submitted_videos))
        page.route("**/film/manual-video/quote", lambda route: route.fulfill(json={
            "required": True, "total_credits": 17, "quote_id": "test-approval", "lines": [{"model": "example"}]
        }))
        page.goto(f"{base}/#/s/{sid}/e/{eid}/film/beats")
        page.locator(f"[data-film-open='{bid}']").click()
        editor = page.get_by_role("dialog", name="Beat 1", exact=False)
        controls = editor.get_by_role("region", name="Manual generation")
        draw = controls.get_by_role("button", name="Generate image")
        video = controls.get_by_role("button", name="Generate video")
        assert draw.bounding_box()["y"] < 500
        assert video.bounding_box()["y"] < 660
        controls.get_by_label("Image model").select_option("qwen_2511")
        with page.expect_response("**/film/keyframes"):
            draw.click()
        assert submitted_images == [{"beat_ids": [bid], "force": True, "source": "qwen_2511"}]

        controls.get_by_label("Video model").select_option("openart:example")
        video.click()
        approve = page.get_by_role("button", name="Approve 17 credits")
        approve.wait_for()
        assert not submitted_videos
        with page.expect_response("**/film/manual-video"):
            approve.click()
        assert submitted_videos == [{"beat": bid, "model": "openart:example", "quote_id": "test-approval"}]
        browser.close()


@pytest.mark.parametrize("width", [390, 1280])
def test_activity_remains_accessible_through_film_and_confirmation_popups(episode_server, width):
    base, sid, eid = episode_server
    with playwright.sync_playwright() as p:
        browser = launch_browser(p, "chromium")
        page = browser.new_page(viewport={"width": width, "height": 844}, service_workers="block")
        assert page.request.post(f"{base}/api/s/{sid}/e/{eid}/convert_film").ok
        page.goto(f"{base}/#/s/{sid}/e/{eid}/film/beats")
        page.locator("#mobile-jobs" if width == 390 else "#jobs-btn").click()
        activity = page.get_by_role("complementary", name="Activity")
        activity.wait_for()
        page.locator("[data-film-open]").first.click()
        editor = page.get_by_role("dialog", name="Beat 1", exact=False)
        assert editor.get_attribute("aria-modal") == "false"

        editor.locator("[data-f='text']").fill("Unsaved fixture change")
        editor.get_by_role("button", name="Close", exact=True).click()
        confirmation = page.get_by_role("dialog", name="Reelwright dialog")
        confirmation.get_by_role("button", name="Cancel").wait_for()
        assert activity.is_visible()
        assert page.evaluate("""() => {
          const dock = document.querySelector('#jobs').getBoundingClientRect();
          const popup = document.querySelector('#modal-body').getBoundingClientRect();
          return popup.left >= dock.right || popup.right <= dock.left ||
                 popup.top >= dock.bottom || popup.bottom <= dock.top;
        }""")
        confirmation.get_by_role("button", name="Discard changes").click()
        editor.wait_for(state="hidden")
        assert activity.is_visible()
        activity.get_by_role("button", name="Close activity").click()
        page.locator("[data-film-open]").first.click()
        editor.get_by_role("button", name="Activity", exact=True).click()
        assert activity.is_visible()
        editor.get_by_role("button", name="Close", exact=True).click()
        assert activity.is_visible()
        browser.close()
