"""Stage 08 domain persistence: real rasters, identity, order and failure recovery."""
from copy import deepcopy
from dataclasses import asdict, replace
import base64
import io
import json
from pathlib import Path
import shutil

from PIL import Image
import pytest

from fontstudio.core.engine import default_font, file_hash
from fontstudio.v3.model import (Element, FontSource, ImageParameters, ImageSource, Instance,
                                PixelOverride, Presentation, ProjectDocument, Rect, Screen,
                                check_source, digest, override_signature)
from fontstudio.v3.session import DocumentSession
from fontstudio.v3.image import generate_image, RENDERER_VERSION as IMAGE_VERSION
from fontstudio.v3.text import generate_text, RENDERER_VERSION as TEXT_VERSION
from fontstudio.v3 import storage


def basic_document():
    document = ProjectDocument()
    element = Element.text_element("AB", "text")
    document.elements[element.id] = element
    screen = document.screens[document.active_screen_id]
    screen.instances["placement"] = Instance("placement", element.id, Rect(-2, 3, 32, 16), Presentation())
    return document


@pytest.fixture
def rich_document(tmp_path):
    directory = tmp_path / "original"
    directory.mkdir()
    font = default_font()
    assert font, "Stage 08 real FreeType persistence checks need an installed font"
    font_path = directory / Path(font).name
    shutil.copyfile(font, font_path)
    source = FontSource(str(font_path), file_hash(font_path))
    text = Element.text_element("ABA\nB ", "文字", source)
    text.id = "z-text"
    text.text_parameters = replace(text.text_parameters, threshold=117, offset_x=-1, smoothing=.25)
    text.glyph_settings = {"A": {"offset_y": -2, "weight": 9}, "B": {"spacing": 2, "threshold": 143}}
    raster = generate_text(text).glyphs["A"]
    pixels = [list(row) for row in raster.pixels]
    pixels[0][0] = 1 - pixels[0][0]
    text.glyph_overrides["A"] = PixelOverride(tuple(tuple(row) for row in pixels), raster.width, raster.height,
                                             override_signature(text, TEXT_VERSION, "A"))
    image = Image.new("RGBA", (3, 2))
    image.putdata([(0, 0, 0, 255), (255, 255, 255, 255), (0, 0, 0, 0),
                   (255, 255, 255, 255), (0, 0, 0, 255), (0, 0, 0, 255)])
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    original_path = directory / "source.png"
    original_path.write_bytes(buffer.getvalue())
    picture = Element.image_element("图片", ImageSource.from_bytes(buffer.getvalue(), str(original_path)),
                                    ImageParameters(base_width=2, base_height=2, crop=(0, 0, 2, 2)))
    picture.id = "a-image"
    picture.image_override = PixelOverride(((0, 1), (1, 0)), 2, 2, override_signature(picture, IMAGE_VERSION))
    unused = Element.text_element("B", "仅入库", source)
    unused.id = "m-unused"
    screen = Screen(id="z-screen")
    screen.instances = {
        "z-first": Instance("z-first", text.id, Rect(-2, 3, 32, 32), Presentation(), group_id="group"),
        "a-second": Instance("a-second", picture.id, Rect(33, 3, 8, 8), Presentation(fit="stretch"),
                             visible=False, locked=True, group_id="group"),
        "m-shared": Instance("m-shared", text.id, Rect(0, 40, 48, 16), Presentation(wrap="none")),
    }
    screen.groups = {"group": ("z-first", "a-second")}
    other = Screen(id="a-screen", width=64, height=32)
    document = ProjectDocument(name="往返", elements={text.id: text, picture.id: picture, unused.id: unused},
                               screens={screen.id: screen, other.id: other}, active_screen_id=screen.id)
    document.export_settings = {"creation_font": asdict(source),
                                "bytes": {"mode": "column", "active_low": True},
                                "output": {"encoding": "gbk", "symbol": "roundtrip"}}
    document.retained_legacy = {"uninterpreted": {"note": "preserved"}}
    return document, directory


def test_real_text_image_shared_groups_and_order_roundtrip(rich_document):
    document, directory = rich_document
    before = deepcopy(document)
    text_pixels = generate_text(document.elements["z-text"]).glyphs
    image_pixels = generate_image(document.elements["a-image"]).pixels
    path = directory / "project.json"
    storage.save_project(document, path)
    restored = storage.load_project(path)
    assert restored == before == document
    assert generate_text(restored.elements["z-text"]).glyphs == text_pixels
    assert generate_image(restored.elements["a-image"]).pixels == image_pixels == ((0, 1), (1, 0))
    assert list(restored.elements) == ["z-text", "a-image", "m-unused"]
    assert list(restored.screens) == ["z-screen", "a-screen"]
    assert list(restored.screens["z-screen"].instances) == ["z-first", "a-second", "m-shared"]
    assert restored.screens["z-screen"].groups == {"group": ("z-first", "a-second")}
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert not Path(raw["elements"][0]["source"]["path"]).is_absolute()
    assert not Path(raw["export_settings"]["creation_font"]["path"]).is_absolute()
    # Returned JSON data and loaded documents cannot alias the snapshot.
    data = storage.document_to_data(document)
    data["elements"][0]["glyph_settings"]["A"]["weight"] = 77
    data["export_settings"]["bytes"]["mode"] = "row"
    assert document == before
    parsed = storage.document_from_data(storage.document_to_data(document))
    parsed.retained_legacy["uninterpreted"]["note"] = "changed"
    assert document == before


def test_moved_project_relative_font_and_deleted_external_image(rich_document, tmp_path, monkeypatch):
    document, directory = rich_document
    storage.save_project(document, directory / "project.json")
    original_trace = document.elements["a-image"].source.original_path
    Path(original_trace).unlink()
    moved = tmp_path / "moved"
    shutil.move(str(directory), moved)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    restored = storage.load_project(moved / "project.json")
    assert Path(restored.elements["z-text"].source.path).parent == moved
    assert Path(restored.export_settings["creation_font"]["path"]).parent == moved
    assert check_source(restored.elements["z-text"].source).state == "valid"
    assert generate_text(restored.elements["z-text"]).glyphs["A"].pixels == document.elements["z-text"].glyph_overrides["A"].pixels
    assert restored.elements["a-image"].source.original_path == original_trace
    assert generate_image(restored.elements["a-image"]).pixels == ((0, 1), (1, 0))
    # Save As rebases the already-resolved font dependency against its new target.
    second = tmp_path / "save-as" / "again.json"
    storage.save_project(restored, second)
    assert storage.load_project(second) == restored


def test_missing_or_changed_font_loads_but_generation_diagnoses(rich_document):
    document, directory = rich_document
    path = directory / "project.json"
    storage.save_project(document, path)
    font = Path(document.elements["z-text"].source.path)
    font.write_bytes(b"changed external dependency")
    changed = storage.load_project(path)
    assert check_source(changed.elements["z-text"].source).state == "changed"
    with pytest.raises(ValueError, match="changed"):
        generate_text(changed.elements["z-text"])
    font.unlink()
    missing = storage.load_project(path)
    assert missing.elements["z-text"].source == document.elements["z-text"].source
    assert missing.elements["z-text"].glyph_overrides == document.elements["z-text"].glyph_overrides
    with pytest.raises(ValueError, match="missing"):
        generate_text(missing.elements["z-text"])


@pytest.mark.parametrize("collection", ["elements", "screens", "instances"])
def test_duplicate_ids_in_arrays_are_rejected_before_indexing(collection):
    data = storage.document_to_data(basic_document())
    values = data["screens"][0]["instances"] if collection == "instances" else data[collection]
    values.append(deepcopy(values[0]))
    with pytest.raises(ValueError, match="duplicate"):
        storage.document_from_data(data)


def test_cross_collection_duplicate_and_bad_references_are_rejected():
    data = storage.document_to_data(basic_document())
    data["screens"][0]["instances"][0]["id"] = data["elements"][0]["id"]
    with pytest.raises(ValueError, match="unique"):
        storage.document_from_data(data)
    data = storage.document_to_data(basic_document())
    data["screens"][0]["instances"][0]["element_id"] = "absent"
    with pytest.raises(ValueError):
        storage.document_from_data(data)


@pytest.mark.parametrize("location,key,value", [
    ((), "format_version", 3.0), ((), "schema_version", True), ((), "id", 3),
    ((), "elements", {}), ((), "screens", []), ((), "active_screen_id", []),
    (("elements", 0), "id", 1), (("elements", 0), "glyph_settings", []),
    (("elements", 0, "text_parameters"), "width", True),
    (("elements", 0, "text_parameters"), "smoothing", "0"),
    (("elements", 0, "source"), "font_index", False),
    (("screens", 0), "width", 128.0), (("screens", 0), "groups", []),
    (("screens", 0, "instances", 0), "visible", 1),
    (("screens", 0, "instances", 0), "id", ""),
    (("screens", 0, "instances", 0, "rect"), "x", False),
    (("screens", 0, "instances", 0, "presentation"), "line_spacing", "0"),
    (("export_settings",), "creation_font", {"path": "x", "accepted_sha256": "bad", "font_index": 0}),
])
def test_strict_types(location, key, value):
    data = storage.document_to_data(basic_document())
    node = data
    for part in location:
        node = node[part]
    node[key] = value
    with pytest.raises(ValueError):
        storage.document_from_data(data)


@pytest.mark.parametrize("location", [(), ("elements", 0), ("elements", 0, "source"),
    ("elements", 0, "text_parameters"), ("screens", 0), ("screens", 0, "instances", 0),
    ("screens", 0, "instances", 0, "rect"), ("creation_defaults",), ("export_settings",)])
def test_unknown_fields_rejected(location):
    data = storage.document_to_data(basic_document())
    node = data
    for part in location:
        node = node[part]
    node["unknown"] = 0
    with pytest.raises(ValueError):
        storage.document_from_data(data)


@pytest.mark.parametrize("case", ["base64", "checksum", "decode", "empty", "truncated", "pixel"])
def test_embedded_corruption_rejected(rich_document, case):
    document, _ = rich_document
    data = storage.document_to_data(document)
    image = data["elements"][1]
    source = image["source"]
    if case == "base64":
        source["original_bytes"] = "not base64!"
    elif case == "checksum":
        source["accepted_sha256"] = "0" * 64
    elif case in ("decode", "empty", "truncated"):
        raw = b"not an image" if case == "decode" else b"" if case == "empty" else base64.b64decode(source["original_bytes"])[:40]
        source["original_bytes"] = base64.b64encode(raw).decode("ascii")
        source["accepted_sha256"] = digest(raw)
    else:
        image["image_override"]["pixels"][0][0] = True
    with pytest.raises(ValueError):
        storage.document_from_data(data)


@pytest.mark.parametrize("raw", ['{', '{"format":"x","format":"y"}', 'NaN', 'Infinity',
                                  '[1]', 'null', '{"version":2,"resources":[]}',
                                  '{"format":"fontstudio-project","format_version":1e999}'])
def test_invalid_json_and_legacy_rejected_without_replacing_session(tmp_path, raw):
    session = DocumentSession(basic_document())
    before = session.document
    path = tmp_path / "invalid.json"
    path.write_text(raw, encoding="utf-8")
    with pytest.raises(ValueError):
        session.replace_document(storage.load_project(path))
    assert session.document == before
    assert not session.dirty


def test_legacy_error_explicitly_requires_migration():
    with pytest.raises(ValueError, match="migration.*stage 10"):
        storage.document_from_data({"version": 2, "objects": []})


@pytest.mark.parametrize("failure", ["fsync", "replace", "parse", "altered"])
def test_atomic_failures_preserve_old_file_and_snapshot(tmp_path, monkeypatch, failure):
    document = basic_document()
    before = deepcopy(document)
    path = tmp_path / "existing.json"
    storage.save_project(document, path)
    old = path.read_bytes()
    document.name = "new name"
    def fail(*args):
        raise OSError("injected write failure")
    if failure in ("fsync", "replace"):
        monkeypatch.setattr(storage.os, failure, fail)
    else:
        read = storage._read_json
        def corrupt(temporary):
            if Path(temporary).suffix == ".tmp":
                if failure == "parse":
                    Path(temporary).write_text("{", encoding="utf-8")
                else:
                    payload = read(temporary)
                    payload["name"] = "altered valid JSON"
                    Path(temporary).write_text(json.dumps(payload), encoding="utf-8")
            return read(temporary)
        monkeypatch.setattr(storage, "_read_json", corrupt)
    with pytest.raises((OSError, ValueError)):
        storage.save_project(document, path)
    assert path.read_bytes() == old
    assert not list(tmp_path.glob(".*.tmp"))
    assert document.name == "new name"
    assert storage.document_from_data(json.loads(old)) == before


def test_save_marks_exact_snapshot_while_continuing_edit_and_undo(tmp_path, monkeypatch):
    session = DocumentSession(basic_document())
    session.commit(lambda doc: setattr(doc, "name", "snapshot"))
    snapshot = session.document
    replace_file = storage.os.replace
    def edit_during_save(source, target):
        session.commit(lambda doc: setattr(doc, "name", "continued edit"))
        replace_file(source, target)
    monkeypatch.setattr(storage.os, "replace", edit_during_save)
    path = tmp_path / "saved.json"
    storage.save_project(snapshot, path)
    session.mark_saved(snapshot)
    assert storage.load_project(path) == snapshot
    assert snapshot.name == "snapshot" and session.document.name == "continued edit"
    assert session.dirty
    assert session.undo() and not session.dirty
    assert session.undo() and session.dirty
    assert session.redo() and not session.dirty


def test_empty_and_zero_instance_library_projects(tmp_path):
    empty = ProjectDocument()
    path = tmp_path / "empty.json"
    storage.save_project(empty, path)
    assert storage.load_project(path) == empty
    empty.elements["library"] = Element("library", "unbound", "text", text="A", source=FontSource(),
                                        text_parameters=empty.creation_defaults["text"])
    storage.save_project(empty, path)
    restored = storage.load_project(path)
    assert restored == empty
    assert not restored.screens[restored.active_screen_id].instances
    with pytest.raises(ValueError, match="missing"):
        generate_text(restored.elements["library"])


@pytest.mark.parametrize("category", ["text", "image"])
def test_huge_smoothing_rejected_in_model_and_project_json(tmp_path, category):
    from fontstudio.v3.model import validate_document
    document = ProjectDocument()
    document.creation_defaults[category] = replace(document.creation_defaults[category], smoothing=10 ** 400)
    with pytest.raises(ValueError):
        validate_document(document)
    with pytest.raises(ValueError):
        storage.save_project(document, tmp_path / "invalid.fontproj")
    data = storage.document_to_data(ProjectDocument())
    data["creation_defaults"][category]["smoothing"] = 10 ** 400
    path = tmp_path / "huge.fontproj"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError):
        storage.load_project(path)

def test_named_font_source_roundtrip_and_legacy_schema_compatibility():
    named = FontSource("missing-font.ttf", "a" * 64, 2, "我的像素字体")
    saved = storage._font_to_data(named)
    assert saved["display_name"] == "我的像素字体"
    assert storage._font_from_data(saved) == named

    legacy = {"path": "old-font.ttf", "accepted_sha256": "b" * 64, "font_index": 0}
    loaded = storage._font_from_data(legacy)
    assert loaded == FontSource("old-font.ttf", "b" * 64, 0)
    saved_legacy = storage._font_to_data(loaded)
    assert saved_legacy["display_name"] == "" and {key: saved_legacy[key] for key in legacy} == legacy
