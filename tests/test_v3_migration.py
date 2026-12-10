"""Stage 10: real legacy serializer inputs, isolation, loss and pixel contracts."""
import json

import pytest
from PIL import Image

from fontstudio.core.engine import build_project, default_font, file_hash
from fontstudio.core.model import LayoutInstance, ObjectDefinition, Project
from fontstudio.project.storage import save_project as save_legacy
from fontstudio.v3.migration import preview_migration
from fontstudio.v3.session import DocumentSession
from fontstudio.v3.storage import load_project, save_project

from fontstudio.v3.storage import load_project, save_project

def sample(tmp_path, *, version=2, text="AB", placed=True, override=False):
    font = default_font()
    resource = ObjectDefinition(id="text", kind="text", text=text, extra_text="C", font_path=font,
                                font_hash=file_hash(font), width=16, height=16, pixel_size=14, baseline=14)
    if override:
        glyph = build_project(Project(objects=[resource])).resources[0].glyphs[0]
        resource.overrides["A"] = {"signature": resource.signature("A"), "pixels": glyph.pixels}
    items = ([LayoutInstance("one", "text", 3, 4, glyph_key="A"),
              LayoutInstance("two", "text", 26, 4, glyph_key="B")] if placed else [])
    project = Project(objects=[resource], layout_instances=items, screen_width=128, screen_height=64,
                      screen_layout_enabled=True, preview_text="preview only",
                      oled_refresh={"buffer_mode": "full"})
    path = tmp_path / "old.fontproj"
    save_legacy(project, path)
    if version == 1:
        data = json.loads(path.read_text(encoding="utf-8"))
        data["version"] = 1
        data.pop("objects")
        data.pop("layout_instances")
        data.pop("screen_profile")
        path.write_text(json.dumps(data), encoding="utf-8")
    return path


@pytest.mark.parametrize("version", [1, 2])
def test_placed_glyph_pixels_bytes_legacy_metadata_and_save_as(tmp_path, version):
    path = sample(tmp_path, version=version, override=True)
    original = path.read_bytes()
    candidate = preview_migration(path)
    doc = candidate.document
    screen = doc.screens[doc.active_screen_id]
    assert doc.elements["text"].text == "AB"
    assert doc.elements["text"].glyph_overrides["A"].pixels
    assert doc.elements["text:glyph:41"].glyph_overrides["A"].pixels
    assert [item.presentation.wrap for item in screen.instances.values()] == ["none", "none"]
    assert [(item.rect.x, item.rect.y) for item in screen.instances.values()] == [(3, 4), (26, 4)]
    assert "C" not in {element.text for element in doc.elements.values()}
    assert doc.retained_legacy["raw"]["preview_text"] == "preview only"
    assert doc.retained_legacy["raw"]["oled_refresh"]["buffer_mode"] == "full"
    assert any("整屏逐像素一致" in item for item in candidate.verified)
    assert any("字节一致" in item for item in candidate.verified)
    destination = tmp_path / "new.fontproj"
    save_project(doc, destination)
    assert load_project(destination) == doc
    assert path.read_bytes() == original
    candidate.verify_source()


def test_full_text_layout_keeps_hard_breaks_and_never_enables_wrap(tmp_path):
    path = sample(tmp_path, text="AB\nA", placed=False)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["layout_instances"] = [{"id": "full", "object_id": "text", "x": 3, "y": 2}]
    data["screen_items"] = [{"id": "full", "resource_id": "text", "key": "text", "x": 3, "y": 2}]
    path.write_text(json.dumps(data), encoding="utf-8")
    candidate = preview_migration(path)
    screen = candidate.document.screens[candidate.document.active_screen_id]
    instance = screen.instances["full"]
    assert instance.presentation.wrap == "none" and instance.rect.x == 3
    assert candidate.document.elements["text"].text == "AB\nA"
    assert any("整屏逐像素一致" in value for value in candidate.verified)


def test_unplaced_extra_glyph_does_not_become_canvas_item(tmp_path):
    path = sample(tmp_path, placed=False)
    candidate = preview_migration(path)
    assert len(candidate.document.elements) == 1
    assert not candidate.document.screens[candidate.document.active_screen_id].instances
    assert any("extra_text" in warning for warning in candidate.warnings)


def test_disabled_old_screen_layout_reports_output_semantics(tmp_path):
    path = sample(tmp_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["screen_layout_enabled"] = False
    path.write_text(json.dumps(data), encoding="utf-8")
    candidate = preview_migration(path)
    assert any("布局未启用" in warning for warning in candidate.warnings)
    assert any("未宣称无损" in warning for warning in candidate.warnings)
    assert not any("整屏逐像素一致" in value for value in candidate.verified)


def test_missing_image_preserves_identity_without_forged_bytes(tmp_path):
    image = Image.new("RGBA", (2, 2), (0, 0, 0, 255))
    source = tmp_path / "icon.png"
    image.save(source)
    resource = ObjectDefinition(id="icon", kind="image", image_path=str(source),
                                image_hash=file_hash(source), width=2, height=2, fit="stretch")
    project = Project(objects=[resource], layout_instances=[LayoutInstance("icon-item", "icon")],
                      screen_layout_enabled=True)
    path = tmp_path / "old.fontproj"
    save_legacy(project, path)
    source.unlink()
    candidate = preview_migration(path)
    element = candidate.document.elements["icon"]
    assert element.source.original_bytes == b""
    assert element.source.accepted_sha256 == resource.image_hash
    assert any("无法验证" in warning for warning in candidate.warnings)
    destination = tmp_path / "new.fontproj"
    save_project(candidate.document, destination)
    assert load_project(destination).elements["icon"].source == element.source
    assert path.exists() and not source.exists()

def test_missing_image_independent_copy_roundtrip_and_identity_guard(tmp_path):
    source = tmp_path / "icon.png"
    Image.new("RGBA", (2, 2), (0, 0, 0, 255)).save(source)
    resource = ObjectDefinition(id="icon", kind="image", image_path=str(source),
                                image_hash=file_hash(source), width=2, height=2)
    old = tmp_path / "old.fontproj"
    save_legacy(Project(objects=[resource]), old)
    source.unlink()
    session = DocumentSession(preview_migration(old).document)
    copy_id, _ = session.independent_copy("icon")
    destination = tmp_path / "new.fontproj"
    save_project(session.document, destination)
    loaded = load_project(destination)
    assert loaded.elements[copy_id].source == loaded.elements["icon"].source
    assert loaded.elements[copy_id].source.original_bytes == b""
    tampered = json.loads(destination.read_text(encoding="utf-8"))
    copied = next(item for item in tampered["elements"] if item["id"] == copy_id)
    copied["source"]["original_path"] = "another-image.png"
    destination.write_text(json.dumps(tampered), encoding="utf-8")
    with pytest.raises(ValueError, match="legacy source identity"):
        load_project(destination)

def test_available_image_bytes_and_mismatch_rejected(tmp_path):
    image = Image.new("RGBA", (2, 2), (255, 255, 255, 0))
    path = tmp_path / "source.png"
    image.save(path)
    resource = ObjectDefinition(id="icon", kind="image", image_path=str(path),
                                image_hash=file_hash(path), width=2, height=2, fit="stretch")
    old = tmp_path / "old.fontproj"
    save_legacy(Project(objects=[resource]), old)
    candidate = preview_migration(old)
    assert candidate.document.elements["icon"].source.original_bytes == path.read_bytes()
    assert any("基础图片逐像素一致" in item for item in candidate.verified)
    resource.invert = True
    save_legacy(Project(objects=[resource]), old)
    with pytest.raises(ValueError, match="旧图片处理像素"):
        preview_migration(old)


@pytest.mark.parametrize("corruption", ["mirror", "reference", "json", "override"])
def test_rejects_broken_project_or_reports_override_conflict(tmp_path, corruption):
    path = sample(tmp_path, version=2, override=True)
    data = json.loads(path.read_text(encoding="utf-8"))
    if corruption == "mirror":
        data["resources"][0]["name"] = "other"
    elif corruption == "reference":
        data["layout_instances"][0]["object_id"] = "missing"
        data["screen_items"][0]["object_id"] = "missing"
        data["screen_items"][0]["resource_id"] = "missing"
    elif corruption == "json":
        path.write_text('{"version":1,"version":1}', encoding="utf-8")
    else:
        data["objects"][0]["overrides"]["A"]["signature"] = "broken"
        data["resources"][0]["overrides"]["A"]["signature"] = "broken"
    if corruption != "json":
        path.write_text(json.dumps(data), encoding="utf-8")
    if corruption == "override":
        candidate = preview_migration(path)
        assert any("签名冲突" in item for item in candidate.warnings)
        assert candidate.document.elements["text"].glyph_overrides["A"].signature_version != 1
        save_project(candidate.document, tmp_path / "conflict.fontproj")
    else:
        with pytest.raises(ValueError):
            preview_migration(path)


def test_candidate_detects_changed_old_file(tmp_path):
    path = sample(tmp_path, placed=False)
    candidate = preview_migration(path)
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ValueError, match="变化"):
        candidate.verify_source()


def test_v1_missing_reference_and_override_size_conflict(tmp_path):
    old = sample(tmp_path, version=1, override=True)
    data = json.loads(old.read_text(encoding="utf-8"))
    data["screen_items"][0]["resource_id"] = "absent"
    old.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="缺少对象引用"):
        preview_migration(old)
    data["screen_items"][0]["resource_id"] = "text"
    data["resources"][0]["overrides"]["A"]["pixels"] = [[1]]
    old.write_text(json.dumps(data), encoding="utf-8")
    candidate = preview_migration(old)
    assert any("尺寸" in warning for warning in candidate.warnings)
    assert candidate.document.elements["text"].glyph_overrides["A"].pixels == ((1,),)
    from fontstudio.v3.output import render_snapshot
    with pytest.raises(ValueError, match="stale_override"):
        render_snapshot(candidate.document, "independent", ["text"])
