"""Parameter whitelists, category isolation, blank startup and local preferences."""
from copy import deepcopy
from dataclasses import asdict, replace
import base64
import io
import json

from PIL import Image
import pytest

from fontstudio.core.model import Layout, Project
from fontstudio.v3.model import (Element, FontSource, ImageParameters, ImageSource, PixelOverride,
                                ProjectDocument, Rect, TextParameters)
from fontstudio.v3.session import DocumentSession
from fontstudio.v3.presets import OUTPUT_DEFAULTS, apply_preset, capture_preset, startup_document
from fontstudio.v3 import storage


def preset(category, values):
    return {"format": storage.PRESET_FORMAT, "version": storage.PRESET_VERSION,
            "category": category, "name": "test", "values": values}


def content_document():
    document = ProjectDocument()
    text = Element.text_element("private words", "text", FontSource("explicit.ttf", "a" * 64, 2))
    text.text_parameters = replace(text.text_parameters, threshold=97)
    text.glyph_settings = {"p": {"weight": 7}}
    text.glyph_overrides["p"] = PixelOverride(((1,),), 1, 1, "b" * 64)
    stream = io.BytesIO()
    Image.new("RGB", (2, 2), "black").save(stream, "PNG")
    image = Element.image_element("private image", ImageSource.from_bytes(stream.getvalue(), "private.png"),
                                  ImageParameters(base_width=2, base_height=2, crop=(0, 0, 2, 2), threshold=123))
    image.image_override = PixelOverride(((0, 1), (1, 0)), 2, 2, "c" * 64)
    session = DocumentSession(document)
    session.create(text, Rect(0, 0, 16, 16))
    session.place(text.id, Rect(20, 0, 32, 16))
    session.create(image, Rect(60, 0, 8, 8))
    return session, text.id, image.id


def test_whitelist_matches_real_layout_and_image_excludes_crop():
    assert storage.PRESET_FIELDS["bytes"] == set(asdict(Layout()))
    assert "mode" in storage.PRESET_FIELDS["bytes"]
    assert "scan" not in storage.PRESET_FIELDS["bytes"]
    assert "crop" not in storage.PRESET_FIELDS["image"]
    document = ProjectDocument()
    assert capture_preset(document, "bytes") == asdict(Layout())
    assert capture_preset(document, "output") == OUTPUT_DEFAULTS
    assert capture_preset(document, "font") == {**asdict(TextParameters()), **asdict(FontSource())}
    assert OUTPUT_DEFAULTS == {name: getattr(Project(), name) for name in OUTPUT_DEFAULTS}


@pytest.mark.parametrize("category", list(storage.PRESET_FIELDS))
def test_minimal_in_memory_payload_supports_every_category(category):
    document = ProjectDocument()
    values = capture_preset(document, category)
    assert set(values) == storage.PRESET_FIELDS[category]
    apply_preset(document, {"category": category, "values": values})
    assert capture_preset(document, category) == values
    assert not document.elements


@pytest.mark.parametrize("category", list(storage.PRESET_FIELDS))
def test_category_capture_never_contains_work_and_save_does_not_mark_saved(tmp_path, category):
    session, text_id, image_id = content_document()
    before = session.document
    chosen = before.elements[text_id] if category == "font" else before.elements[image_id] if category == "image" else None
    values = capture_preset(before, category, chosen)
    assert set(values) <= storage.PRESET_FIELDS[category]
    assert not ({"text", "original_bytes", "original_path", "glyph_settings", "glyph_overrides", "instances", "image_override", "crop"} & set(values))
    path = storage.save_preset(category, "测试", values, tmp_path)
    assert storage.load_preset(path) == preset(category, values) | {"name": "测试"}
    assert session.document == before and session.dirty
    if category == "font":
        assert values["path"] == "explicit.ttf" and values["font_index"] == 2
        assert values["threshold"] == 97
    elif category == "image":
        assert values["threshold"] == 123
    values[next(iter(values))] = "changed after save"
    assert session.document == before


@pytest.mark.parametrize("category,values", [
    ("font", {"pixel_size": 22, "path": "missing-exact.ttf", "accepted_sha256": "d" * 64, "font_index": 3}),
    ("image", {"threshold": 48, "mirror_x": True}),
    ("bytes", {"mode": "row", "bit_order": "msb"}),
    ("output", {"encoding": "gb2312", "symbol": "my_assets"}),
])
def test_apply_changes_only_selected_project_defaults_and_undo(category, values):
    session, _, _ = content_document()
    before = session.document
    session.mark_saved(before)
    patch = preset(category, values)
    assert session.commit(lambda doc: apply_preset(doc, patch))
    after = session.document
    assert after.elements == before.elements
    assert after.screens == before.screens
    assert set(after.creation_defaults) == {"text", "image"}
    if category == "font":
        assert after.creation_defaults["text"].pixel_size == 22
        assert after.creation_defaults["image"] == before.creation_defaults["image"]
        assert after.export_settings["creation_font"] == {"path": "missing-exact.ttf", "accepted_sha256": "d" * 64, "font_index": 3}
        assert capture_preset(after, "font")["path"] == "missing-exact.ttf"
    elif category == "image":
        assert after.creation_defaults["image"].threshold == 48
        assert after.creation_defaults["text"] == before.creation_defaults["text"]
        assert after.export_settings == before.export_settings
    else:
        assert after.creation_defaults == before.creation_defaults
        assert all(after.export_settings[category][key] == value for key, value in values.items())
    assert session.dirty and session.undo() and not session.dirty
    assert session.document == before


def test_screen_preset_requires_resize_decision_for_populated_screen():
    session, _, _ = content_document()
    before = session.document
    with pytest.raises(ValueError, match="CanvasService.*decision"):
        apply_preset(before, preset("screen", {"width": 64, "height": 32}))
    assert before == session.document
    empty = ProjectDocument()
    apply_preset(empty, preset("screen", {"width": 64, "height": 32}))
    assert capture_preset(empty, "screen") == {"width": 64, "height": 32}
    assert not empty.elements


@pytest.mark.parametrize("category,values", [
    ("font", {"text": "forbidden"}), ("font", {"glyph_settings": {}}),
    ("image", {"crop": [0, 0, 2, 2]}), ("image", {"original_bytes": "forbidden"}),
    ("font", {"width": True}), ("font", {"pixel_size": 0}),
    ("font", {"path": 1}), ("font", {"accepted_sha256": "wrong"}),
    ("font", {"font_index": True}), ("font", {"smoothing": float("nan")}),
    ("font", {"smoothing": float("inf")}), ("font", {"proportional": 1}),
    ("image", {"mirror_x": 1}), ("image", {"base_width": 2}),
    ("image", {"base_width": 0, "base_height": 2}), ("image", {"rotation": "90"}),
    ("image", {"threshold": 256}), ("image", {"background": -1}),
    ("screen", {"width": 0}), ("screen", {"height": False}),
    ("bytes", {"scan": "page"}), ("bytes", {"mode": "wrong"}),
    ("bytes", {"align": 1}), ("bytes", {"pad_bit": True}),
    ("bytes", {"bit_order": "wrong"}), ("output", {"encoding": "utf8"}),
    ("output", {"template": "wrong"}), ("output", {"symbol": "int"}),
    ("output", {"symbol": "has spaces"}), ("output", {"symbol": "a" * 97}),
    ("output", {"custom_template": "{private}"}), ("output", {"symbol": 1}),
    ("screen", {}), ("unknown", {"width": 1}), ([], {"width": 1}),
])
def test_invalid_preset_values_rejected_on_save_load_and_apply(tmp_path, category, values):
    document = ProjectDocument()
    before = deepcopy(document)
    with pytest.raises(ValueError):
        storage.save_preset(category, "bad", values, tmp_path)
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(preset(category, values)), encoding="utf-8")
    with pytest.raises(ValueError):
        storage.load_preset(path)
    with pytest.raises(ValueError):
        apply_preset(document, preset(category, values))
    assert document == before


def test_failed_merged_defaults_are_atomic():
    document = ProjectDocument()
    # Individually valid dimensions; their merged matrix exceeds the area limit.
    document.creation_defaults["text"] = replace(TextParameters(), width=4096, height=1)
    before = deepcopy(document)
    with pytest.raises(ValueError, match="area"):
        apply_preset(document, preset("font", {"height": 4096}))
    assert document == before


@pytest.mark.parametrize("name", ["../escape", "a/b", "..\\escape", "CON", "中文 : name", "/absolute"])
def test_display_names_cannot_traverse_preset_directory(tmp_path, name):
    directory = tmp_path / "presets"
    path = storage.save_preset("screen", name, {"width": 32}, directory)
    assert path.parent == directory
    assert storage.load_preset(path)["name"] == name
    assert len(list(directory.iterdir())) == 1


def test_explicit_preset_target_is_exact_and_values_validated(tmp_path):
    target = tmp_path / "chosen" / "exact-name.custom"
    returned = storage.save_preset("screen", "display name", {"width": 64}, tmp_path / "unused", path=target)
    assert returned == target
    assert storage.load_preset(target)["values"] == {"width": 64}
    old = target.read_bytes()
    with pytest.raises(ValueError):
        storage.save_preset("screen", "display name", {"width": False}, tmp_path, path=target)
    assert target.read_bytes() == old
    assert not (tmp_path / "unused").exists()


@pytest.mark.parametrize("mutation", ["version", "name", "unknown", "category"])
def test_preset_envelope_strictness(tmp_path, mutation):
    data = preset("screen", {"width": 32})
    if mutation == "version":
        data["version"] = True
    elif mutation == "name":
        data["name"] = " "
    elif mutation == "unknown":
        data["instances"] = []
    else:
        data["category"] = None
    path = tmp_path / "invalid.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError):
        storage.load_preset(path)


def test_startup_baseline_is_empty_and_does_not_inherit_temporary_changes():
    first, diagnostics = startup_document({})
    assert not diagnostics and not first.elements
    assert not first.screens[first.active_screen_id].instances
    first.creation_defaults["text"] = replace(TextParameters(), pixel_size=41)
    second, diagnostics = startup_document({})
    assert not diagnostics and second.creation_defaults["text"] == TextParameters()
    assert first.id != second.id
    assert set(second.creation_defaults) == {"text", "image"}
    assert not DocumentSession(second).dirty


def test_startup_multiple_defaults_missing_font_identity_and_project_open(tmp_path):
    font_values = {"path": str(tmp_path / "does-not-exist.ttf"), "accepted_sha256": "a" * 64,
                   "font_index": 7, "pixel_size": 21}
    refs = {}
    for category, values in [("font", font_values), ("image", {"threshold": 90}),
                              ("screen", {"width": 96, "height": 48}), ("bytes", {"mode": "row"}),
                              ("output", {"symbol": "default_assets"})]:
        refs[category] = str(storage.save_preset(category, category, values, tmp_path))
    preferences = {"default_presets": refs}
    before = deepcopy(preferences)
    document, diagnostics = startup_document(preferences)
    assert preferences == before
    assert not document.elements and not document.screens[document.active_screen_id].instances
    assert document.creation_defaults["text"].pixel_size == 21
    assert document.export_settings["creation_font"] == {k: v for k, v in font_values.items() if k != "pixel_size"}
    assert document.creation_defaults["image"].threshold == 90
    assert capture_preset(document, "screen") == {"width": 96, "height": 48}
    assert document.export_settings["bytes"]["mode"] == "row"
    assert document.export_settings["output"]["symbol"] == "default_assets"
    assert len(diagnostics) == 1 and "missing" in diagnostics[0] and font_values["path"] in diagnostics[0]
    assert not DocumentSession(document).dirty
    explicit = ProjectDocument()
    explicit.creation_defaults["text"] = replace(TextParameters(), pixel_size=11)
    path = tmp_path / "explicit.json"
    storage.save_project(explicit, path)
    assert storage.load_project(path) == explicit
    assert storage.load_project(path).creation_defaults["text"].pixel_size == 11


@pytest.mark.parametrize("failure", ["missing", "version", "category", "corrupt"])
def test_bad_default_falls_back_per_category_and_keeps_reference(tmp_path, failure):
    bad = tmp_path / "bad.json"
    if failure != "missing":
        data = preset("font", {"pixel_size": 50})
        if failure == "version":
            data["version"] = 999
        elif failure == "category":
            data = preset("image", {"threshold": 30})
        bad.write_text("{" if failure == "corrupt" else json.dumps(data), encoding="utf-8")
    valid = storage.save_preset("screen", "valid", {"width": 40}, tmp_path)
    preferences = {"default_presets": {"font": str(bad), "screen": str(valid)}}
    before = deepcopy(preferences)
    document, diagnostics = startup_document(preferences)
    assert document.creation_defaults["text"] == TextParameters()
    assert "creation_font" not in document.export_settings
    assert capture_preset(document, "screen")["width"] == 40
    assert len(diagnostics) == 1 and str(bad) in diagnostics[0]
    assert preferences == before


def test_preferences_roundtrip_whitelist_and_network_off_default(tmp_path):
    preferences = {"default_presets": {"font": str(tmp_path / "missing.json")},
                   "window_geometry": base64.b64encode(b"Qt geometry").decode("ascii"),
                   "horizontal_splitter": [0, 600, 200], "vertical_splitter": [600, 0],
                   "update_source": "https://example.invalid/updates"}
    before = deepcopy(preferences)
    path = tmp_path / "preferences.json"
    storage.save_preferences(path, preferences)
    restored = storage.load_preferences(path)
    assert restored == {**preferences, "auto_update": False}
    assert preferences == before
    assert storage.load_preferences(tmp_path / "absent.json") == {"auto_update": False}
    document, diagnostics = startup_document(restored)
    assert not document.elements and len(diagnostics) == 1


@pytest.mark.parametrize("values", [
    {"elements": []}, {"default_preset": "legacy"}, {"auto_update": 1},
    {"default_presets": []}, {"default_presets": {"unknown": "x"}},
    {"default_presets": {"font": 1}}, {"default_presets": {"font": ""}},
    {"window_geometry": "bad!"}, {"window_geometry": 1},
    {"horizontal_splitter": [1, 2]}, {"horizontal_splitter": [1, 2, -1]},
    {"horizontal_splitter": [1, True, 2]}, {"vertical_splitter": [1, 2, 3]},
    {"vertical_splitter": [1.0, 2]}, {"update_source": False},
])
def test_preferences_strict_on_save_and_load(tmp_path, values):
    path = tmp_path / "preferences.json"
    with pytest.raises(ValueError):
        storage.save_preferences(path, values)
    path.write_text(json.dumps({"format": storage.PREFERENCE_FORMAT, "version": 1,
                                "preferences": values}), encoding="utf-8")
    with pytest.raises(ValueError):
        storage.load_preferences(path)


def test_failed_preset_and_preference_replacements_preserve_previous_files(tmp_path, monkeypatch):
    path = storage.save_preset("screen", "screen", {"width": 80}, tmp_path)
    preferences = tmp_path / "preferences.json"
    storage.save_preferences(preferences, {"auto_update": False})
    old_preset, old_preferences = path.read_bytes(), preferences.read_bytes()
    def fail(*args):
        raise OSError("replacement denied")
    monkeypatch.setattr(storage.os, "replace", fail)
    with pytest.raises(OSError):
        storage.save_preset("screen", "screen", {"width": 96}, tmp_path)
    with pytest.raises(OSError):
        storage.save_preferences(preferences, {"auto_update": True})
    assert path.read_bytes() == old_preset and preferences.read_bytes() == old_preferences
    assert not list(tmp_path.glob(".*.tmp"))


@pytest.mark.parametrize("category,default_key", [("font", "text"), ("image", "image")])
def test_huge_smoothing_rejected_and_default_falls_back(tmp_path, category, default_key):
    values = {"smoothing": 10 ** 400}
    document = ProjectDocument()
    before = deepcopy(document)
    with pytest.raises(ValueError):
        storage.save_preset(category, "huge", values, tmp_path)
    bad = tmp_path / "huge.json"
    bad.write_text(json.dumps(preset(category, values)), encoding="utf-8")
    with pytest.raises(ValueError):
        storage.load_preset(bad)
    with pytest.raises(ValueError):
        apply_preset(document, preset(category, values))
    assert document == before
    valid = storage.save_preset("screen", "valid", {"width": 40}, tmp_path)
    preferences = {"default_presets": {category: str(bad), "screen": str(valid)}}
    saved_preferences = deepcopy(preferences)
    started, diagnostics = startup_document(preferences)
    assert started.creation_defaults[default_key] == before.creation_defaults[default_key]
    assert capture_preset(started, "screen")["width"] == 40
    assert len(diagnostics) == 1 and str(bad) in diagnostics[0]
    assert preferences == saved_preferences and not DocumentSession(started).dirty
