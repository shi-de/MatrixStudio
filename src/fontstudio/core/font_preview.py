"""Fast single-glyph trial rendering from a verified immutable font snapshot.

UI-thread only. Final project builds/exports still validate the source on disk.
"""
from copy import deepcopy
import hashlib
import io
from pathlib import Path
import freetype
from .engine import _font_glyph, _check_encoding
from .model import BuildResult, BuiltResource, effective_resource, Issue, is_text_kind
from fontstudio.validation.schema import validate_resource


class FontPreview:
    def __init__(self, resource):
        validate_resource(resource)
        if not is_text_kind(resource.kind) or not resource.font_path or not resource.font_hash:
            raise ValueError('请先选择并验证源字体。')
        source = Path(resource.font_path).read_bytes()
        if hashlib.sha256(source).hexdigest() != resource.font_hash.lower():
            raise ValueError('源字体已变化，请重新选择字体后生成。')
        self.identity = (resource.font_path, resource.font_hash.lower(), resource.font_index)
        self.face = freetype.Face(io.BytesIO(source), index=resource.font_index)

    def render(self, resource, key, encoding='unicode'):
        result = BuildResult()
        try:
            validate_resource(resource)
            if not is_text_kind(resource.kind) or (resource.font_path, resource.font_hash.lower(), resource.font_index) != self.identity:
                raise ValueError('源字体已变化，请重新生成预览。')
            if not isinstance(key, str) or len(key) != 1:
                raise ValueError('预览需要单个字符。')
            _check_encoding(key, encoding)
            if not self.face.get_char_index(ord(key)):
                raise ValueError('源字体不包含当前字符。')
            built = BuiltResource(deepcopy(resource))
            result.resources.append(built)
            built.glyphs.append(_font_glyph(self.face, key, effective_resource(resource, key), result))
        except (ValueError, OSError, UnicodeError, freetype.FT_Exception) as exc:
            result.issues.append(Issue('error', 'source_error', str(exc), resource.id, key))
        return result
