from copy import deepcopy
import io

from PIL import Image
import pytest

from fontstudio.v3 import DocumentSession, Element, ImageParameters, ImageSource, Rect
from fontstudio.v3.image import (ImageEdit, ImagePixelDraft, RENDERER_VERSION, fit_image,
                                 generate_image, import_image)
from fontstudio.v3.model import override_signature


def png(mode="RGBA", size=(3, 2), pixels=None):
    image = Image.new(mode, size)
    if pixels is not None:
        image.putdata(pixels)
    stream = io.BytesIO()
    image.save(stream, "PNG")
    return stream.getvalue()


def element(data, params=None):
    source = ImageSource.from_bytes(data, "old/path.png")
    return Element.image_element("fixture", source, params or ImageParameters(base_width=3, base_height=2))


def test_import_holds_original_bytes_and_natural_dimensions(tmp_path):
    path = tmp_path / "a.png"
    data = png(size=(4, 3), pixels=[(0, 0, 0, 255)] * 12)
    path.write_bytes(data)
    source, params = import_image(path)
    path.write_bytes(b"external replacement")
    assert source.original_bytes == data
    assert params.base_width == 4 and params.base_height == 3
    assert source.accepted_sha256


def test_transparency_inversion_and_noninteger_fit_are_stable():
    data = png(size=(2, 1), pixels=[(0, 0, 0, 0), (0, 0, 0, 255)])
    image = element(data, ImageParameters(base_width=2, base_height=1, threshold=128, invert=True))
    raster = generate_image(image)
    assert raster.pixels == ((0, 0),)  # transparent stays transparent; opaque black inverts off
    bright = element(png(size=(2, 1), pixels=[(0, 0, 0, 255), (255, 255, 255, 255)]),
                     ImageParameters(base_width=2, base_height=1, threshold=128))
    raster = generate_image(bright)
    assert raster.pixels == ((1, 0),)
    contain = fit_image(raster, Rect(5, 7, 5, 4), "contain")
    assert contain.origin == (5, 7)
    assert contain.pixels[-1] == (0, 0, 0, 0, 0)
    stretch = fit_image(raster, Rect(0, 0, 3, 2), "stretch")
    assert (len(stretch.pixels), len(stretch.pixels[0])) == (2, 3)
    assert raster.pixels == ((1, 0),)


def test_override_shared_grid_and_pixel_draft_atomic_undo():
    image = element(png(size=(2, 1), pixels=[(0, 0, 0, 255), (255, 255, 255, 255)]),
                    ImageParameters(base_width=2, base_height=1, threshold=128))
    session = DocumentSession()
    session.create(image, Rect(0, 0, 4, 3))
    session.place(image.id, Rect(5, 0, 3, 2))
    draft = ImagePixelDraft(session, image.id)
    assert draft.set_pixels(((0, 1),))
    assert draft.undo()
    assert draft.redo()
    assert draft.apply()
    current = session.document.elements[image.id]
    assert generate_image(current).pixels == ((0, 1),)
    assert generate_image(current).pixels == current.image_override.pixels
    assert session.undo()
    assert session.document.elements[image.id].image_override is None
    assert session.redo()
    assert session.document.elements[image.id].image_override.pixels == ((0, 1),)


def test_corrupt_image_and_stale_draft_fail_without_mutation():
    broken = element(b"not image", ImageParameters(base_width=2, base_height=2))
    with pytest.raises(ValueError, match="invalid image"):
        generate_image(broken)
    image = element(png(size=(2, 1), pixels=[(0, 0, 0, 255), (255, 255, 255, 255)]),
                    ImageParameters(base_width=2, base_height=1))
    session = DocumentSession()
    session.create(image)
    draft = ImagePixelDraft(session, image.id)
    draft.set_pixels(((0, 1),))
    session.commit(lambda doc: setattr(doc.elements[image.id], "name", "renamed"))
    before = session.document
    with pytest.raises(ValueError, match="stale_image_draft"):
        draft.apply()
    assert session.document == before


def test_image_pixel_override_signature_is_settings_sensitive():
    image = element(png(size=(1, 1), pixels=[(0, 0, 0, 255)]), ImageParameters(base_width=1, base_height=1))
    signature = override_signature(image, RENDERER_VERSION)
    changed = deepcopy(image)
    changed.image_parameters = ImageParameters(base_width=1, base_height=1, threshold=200)
    assert signature != override_signature(changed, RENDERER_VERSION)
def test_reimport_conflict_cancel_keep_and_failure_protection():
    original = element(png(size=(2, 1), pixels=[(0, 0, 0, 255), (255, 255, 255, 255)]),
                       ImageParameters(base_width=2, base_height=1))
    session = DocumentSession()
    session.create(original)
    draft = ImagePixelDraft(session, original.id)
    draft.set_pixels(((0, 1),))
    draft.apply()
    edit = ImageEdit(session, original.id)
    replacement = ImageSource.from_bytes(b"broken replacement", "bad.png")
    edit.set_source(replacement, ImageParameters(base_width=3, base_height=1))
    with pytest.raises(ValueError, match="invalid image"):
        edit.apply("regenerate")
    assert session.document.elements[original.id].source == original.source
    edit.cancel()


def test_same_size_reimport_requires_explicit_keep_or_regenerate():
    original = element(png(size=(1, 1), pixels=[(0, 0, 0, 255)]), ImageParameters(base_width=1, base_height=1))
    session = DocumentSession()
    session.create(original)
    draft = ImagePixelDraft(session, original.id)
    draft.set_pixels(((0,),))
    if not draft.changed:
        draft.set_pixels(((1,),))
    draft.apply()
    edit = ImageEdit(session, original.id)
    replacement = ImageSource.from_bytes(png(size=(1, 1), pixels=[(255, 255, 255, 255)]), "new.png")
    edit.set_source(replacement, ImageParameters(base_width=1, base_height=1))
    with pytest.raises(ValueError, match="image_override_conflict"):
        edit.apply()
    conflict = edit.conflict()
    assert conflict.old_size == conflict.new_size
    edit.apply("keep")
    assert session.document.elements[original.id].image_override is not None
