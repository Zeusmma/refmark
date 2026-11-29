import pytest


@pytest.fixture(autouse=True)
def _no_personal_settings(tmp_path, monkeypatch):
    """Tests never read the real user's keys: settings come from an empty, temporary folder."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config-home"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "config-home"))
    for name in ("OPENALEX_API_KEY", "SEMANTIC_SCHOLAR_API_KEY", "REFMARK_MAILTO"):
        monkeypatch.delenv(name, raising=False)
