from pathlib import Path

from streamlit.testing.v1 import AppTest


def test_app_renders_database_only_evidence_and_import_guidance(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    app_path = Path(__file__).parents[1] / "app.py"

    app = AppTest.from_file(app_path).run(timeout=20)

    assert not app.exception
    assert app.title[0].value == "Recovery Navigator"
    warning_text = " ".join(item.value for item in app.warning)
    assert "not live admission confirmation" in warning_text
    captions = " ".join(item.value for item in app.caption)
    assert "no scraper or outreach adapter runs during a rerun" in captions
    source = app_path.read_text()
    assert "capacity is not a guarantee" in source.lower()
    assert "medi-cal panel status is directory-scoped evidence" in source.lower()
    assert "src.ingest --source all" in source
    assert "run_cycle" not in source
