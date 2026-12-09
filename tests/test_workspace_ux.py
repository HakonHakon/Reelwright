"""Shared workspace behaviors, using isolated data rather than the user's running jobs."""
import pytest
from conftest import launch_browser
from test_studio_mobile import mobile_server

pw = pytest.importorskip('playwright.sync_api')


def test_search_scopes_bulk_selection_and_keeps_creation_accessible(mobile_server):
    from studio import store
    base, sid, _ = mobile_server
    store.create_series('Other story')
    with pw.sync_playwright() as p:
        browser = launch_browser(p, 'chromium')
        page = browser.new_page(viewport={'width':390,'height':844})
        page.goto(base+'/#/')
        search = page.get_by_role('searchbox',name='Search projects',exact=True)
        search.fill('Mobile Test')
        assert page.locator('.project-card:not([hidden])').count()==1
        page.get_by_role('button',name='Select projects…',exact=True).click()
        page.get_by_role('checkbox',name='Select all projects',exact=True).check()
        assert page.locator('.bulk-check:checked').count()==1
        assert page.locator('.project-card[hidden] .bulk-check:checked').count()==0
        page.get_by_role('button',name='Done',exact=True).click()
        search.fill('no-such-project')
        pw.expect(page.locator('.collection-no-match')).to_be_visible()
        page.get_by_role('button',name='Clear',exact=True).click()
        assert page.locator('.project-card:not([hidden])').count()==2
        page.locator('[data-new-project]').click()
        pw.expect(page.locator('#new-series')).to_be_focused()
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        browser.close()


def test_settings_navigation_and_invalid_field_focus(mobile_server):
    base, _, _ = mobile_server
    with pw.sync_playwright() as p:
        browser = launch_browser(p, 'chromium')
        page = browser.new_page(viewport={'width':390,'height':844})
        page.goto(base+'/#/settings')
        page.get_by_role('navigation',name='Page sections').get_by_role('button',name='Rendering',exact=True).click()
        pw.expect(page.get_by_role('heading',name='Rendering',exact=True)).to_be_focused()
        field=page.get_by_label('Image width (px)',exact=True)
        field.fill('0')
        page.get_by_role('button',name='Save settings',exact=True).click()
        pw.expect(field).to_have_attribute('aria-invalid','true')
        pw.expect(field).to_be_focused()
        assert page.locator('#palette').get_attribute('inert') is not None
        assert page.locator('#lightbox').get_attribute('inert') is not None
        browser.close()
