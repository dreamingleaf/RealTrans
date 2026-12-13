import json
from realtrans.core.settings import SettingsManager, Settings

def test_missing_file_gives_defaults(tmp_path):        # FR-6.4
    m = SettingsManager(tmp_path / "c.json")
    s = m.load()
    assert s == Settings() and m.load_problems == []

def test_corrupt_file_gives_defaults(tmp_path):        # FR-6.4
    p = tmp_path / "c.json"; p.write_text("{not json", encoding="utf-8")
    m = SettingsManager(p)
    assert m.load() == Settings() and m.load_problems

def test_non_object_json(tmp_path):
    p = tmp_path / "c.json"; p.write_text("[1,2]", encoding="utf-8")
    m = SettingsManager(p); assert m.load() == Settings() and m.load_problems

def test_save_and_reload(tmp_path):                    # FR-6.2
    p = tmp_path / "sub" / "c.json"
    m = SettingsManager(p); m.load()
    assert m.update(stt_model="large-v3", opacity=0.5, save_history=False, deepl_api_key="k") == {}
    m.save()
    m2 = SettingsManager(p); s = m2.load()
    assert (s.stt_model, s.opacity, s.save_history, s.deepl_api_key) == ("large-v3", 0.5, False, "k")

def test_bad_value_falls_back_only_that_field(tmp_path):
    p = tmp_path / "c.json"
    p.write_text(json.dumps({"stt_model": "huge", "opacity": 0.4, "always_on_top": "yes"}), encoding="utf-8")
    m = SettingsManager(p); s = m.load()
    assert s.stt_model == "small" and s.opacity == 0.4 and s.always_on_top is True
    assert len(m.load_problems) == 2

def test_update_rejects_invalid():
    m = SettingsManager("x.json")
    r = m.update(opacity=5, stt_model="tiny", nope=1, always_on_top=1)
    assert set(r) == {"opacity", "stt_model", "nope", "always_on_top"}
    assert m.settings == Settings()

def test_api_key_masked_in_repr():                     # FR-6.3
    s = Settings(deepl_api_key="SECRET-123")
    assert "SECRET-123" not in repr(s) and "SECRET-123" not in str(s)

def test_unknown_keys_ignored(tmp_path):
    p = tmp_path / "c.json"; p.write_text(json.dumps({"future": 1, "save_history": False}), encoding="utf-8")
    assert SettingsManager(p).load().save_history is False
