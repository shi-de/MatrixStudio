from copy import deepcopy

from PIL import Image

from test_ui import app, empty_window, settle, window
from fontstudio.core.engine import file_hash
from fontstudio.core.model import Resource
from fontstudio.project.storage import load_project


def test_mixed_resource_layout_copy_delete_undo_redo_is_independent(window, app, tmp_path):
    source = tmp_path / 'mixed.png'
    Image.new('L', (8, 8), 0).save(source)
    image = Resource(id='mixed-image', name='混排图', kind='image', image_path=str(source),
                     image_hash=file_hash(source), width=8, height=8)
    window.project.resources.append(image)
    window.generate()
    settle(app, window)
    window.resources.setCurrentRow(0)
    font_key = window.active_glyph().key
    assert window.insert_layout_glyph(window.active_resource().id, font_key, (0, 0))
    window.resources.setCurrentRow(1)
    image_key = window.active_glyph().key
    assert window.insert_layout_glyph(image.id, image_key, (12, 0))
    assert [item['resource_id'] for item in window.project.screen_items] == [
        window.project.resources[0].id, image.id]

    before_image = deepcopy(window.active_glyph().pixels)
    window.duplicate_layout_node()
    assert len(window.project.screen_items) == 3
    window.delete_layout_node()
    assert len(window.project.screen_items) == 2
    window.undo_layout()
    assert len(window.project.screen_items) == 3
    window.redo_layout()
    assert len(window.project.screen_items) == 2
    assert window.active_glyph().pixels == before_image
    window.transform('invert')
    assert window.active_glyph().pixels != before_image
    window.resources.setCurrentRow(0)
    assert window.active_glyph().pixels != window.result.resources[1].glyphs[0].pixels


def test_deleted_resource_cascades_layout_instances_and_reopens_cleanly(window, app, tmp_path):
    source = tmp_path / 'delete-me.png'
    Image.new('L', (8, 8), 0).save(source)
    image = Resource(id='delete-image', name='待删除图', kind='image', image_path=str(source),
                     image_hash=file_hash(source), width=8, height=8)
    window.project.resources.append(image)
    window.generate()
    settle(app, window)
    window.resources.setCurrentRow(1)
    assert window.insert_layout_glyph(image.id, image.id, (0, 0))
    instance_id = window.project.screen_items[0].id
    window.delete_resource()
    assert image.id not in {resource.id for resource in window.project.resources}
    assert instance_id not in {item.id for item in window.project.screen_items}

    path = tmp_path / 'cascade.fontproj'
    window.project_path = path
    assert window.save()
    loaded = load_project(path)
    assert not loaded.screen_items
    window.open_project(str(path))
    settle(app, window)
    assert not window.project.screen_items
    assert not window.result.errors
