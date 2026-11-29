"""Every test gets its own empty data folder.

Without this, a test that calls settings.load() reads (and may write) the real studio_data of whoever runs the
suite: on a configured machine its AI connections, secrets and projects change the results, and in CI the folder
does not exist at all. Tests that point DATA_ROOT somewhere themselves still win, because their monkeypatch runs
after this one.
"""
import pytest

from studio import settings


@pytest.fixture(autouse=True)
def _isolated_data_root(tmp_path_factory, monkeypatch):
    root = tmp_path_factory.mktemp("studio_data")
    monkeypatch.setattr(settings, "DATA_ROOT", str(root))
    monkeypatch.setattr(settings, "SETTINGS_PATH", str(root / "settings.json"))
