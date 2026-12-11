"""Parameter-only category capture/application and explicit-default blank startup.

Creation font identity lives in export_settings['creation_font']; creation_defaults
remains exactly the typed text/image pair. Existing elements are never rewritten.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, replace

from fontstudio.core.model import Layout, Project
from fontstudio.core.packing import validate_layout
from fontstudio.validation.schema import validate_project, validate_template
from .model import (FontSource, ImageParameters, ProjectDocument, TextParameters,
                    check_source, integer, validate_document, validate_image_parameters,
                    validate_text_parameters)
from .storage import PRESET_FIELDS, _font_from_data, _font_to_data, _preset_payload, load_preset, validate_preferences

OUTPUT_DEFAULTS = {name: getattr(Project(), name)
                   for name in ("encoding", "template", "symbol", "custom_template")}


def validate_preset_values(category, values):
    """Validate a nonempty partial category patch against baseline values."""
    if type(category) is not str or category not in PRESET_FIELDS:
        raise ValueError("unknown preset category")
    if type(values) is not dict or not values or set(values) - PRESET_FIELDS[category]:
        raise ValueError("preset contains fields outside the category whitelist")
    if category == "font":
        source_values = {**asdict(FontSource()), **{k: v for k, v in values.items() if k in asdict(FontSource())}}
        _font_from_data(source_values)
        params = TextParameters(**{k: v for k, v in values.items() if k in asdict(TextParameters())})
        validate_text_parameters(params)
    elif category == "image":
        validate_image_parameters(ImageParameters(**values))
    elif category == "screen":
        for name, value in values.items():
            integer(value, f"screen {name}", 1, 16384)
    elif category == "bytes":
        validate_layout(Layout(**values))
    else:
        merged = {**OUTPUT_DEFAULTS, **values}
        if any(type(value) is not str for value in merged.values()):
            raise ValueError("output parameters must be strings")
        # Reuse the actual encoding/template/C identifier contract.
        validate_project(Project(**merged))
        validate_template(merged["custom_template"])
    return deepcopy(values)


def capture_preset(document, category, element=None):
    """Return detached values, optionally sourcing font/image from one element."""
    validate_document(document)
    if type(category) is not str or category not in PRESET_FIELDS:
        raise ValueError("unknown preset category")
    if category == "font":
        if element is not None:
            if element.kind != "text" or not isinstance(element.source, FontSource):
                raise ValueError("font preset capture requires a text element")
            params, source = element.text_parameters, element.source
        else:
            params = document.creation_defaults["text"]
            source = _font_from_data(document.export_settings.get("creation_font", asdict(FontSource())))
        source_data = _font_to_data(source)
        values = {**asdict(params), **source_data}
    elif category == "image":
        if element is not None and element.kind != "image":
            raise ValueError("image preset capture requires an image element")
        values = asdict(element.image_parameters if element is not None else document.creation_defaults["image"])
        values.pop("crop")
    elif category == "screen":
        screen = document.screens[document.active_screen_id]
        values = {"width": screen.width, "height": screen.height}
    elif category == "bytes":
        values = {**asdict(Layout()), **deepcopy(document.export_settings.get("bytes", {}))}
    else:
        values = {**OUTPUT_DEFAULTS, **deepcopy(document.export_settings.get("output", {}))}
    return validate_preset_values(category, values)


def apply_preset(document, preset):
    """Apply a versioned preset to project defaults, with atomic validation.

    Populated screens require the UI's CanvasService resize decision instead.
    Call through DocumentSession.commit to record this as one document command.
    """
    if type(preset) is dict and set(preset) == {"category", "values"}:
        payload = {"category": preset["category"],
                   "values": validate_preset_values(preset["category"], preset["values"])}
    else:
        payload = _preset_payload(preset)
    category, values = payload["category"], payload["values"]
    validate_document(document)
    candidate = deepcopy(document)
    if category == "font":
        fields = asdict(TextParameters())
        candidate.creation_defaults["text"] = replace(candidate.creation_defaults["text"],
                                                       **{k: v for k, v in values.items() if k in fields})
        source = {**asdict(FontSource()), **candidate.export_settings.get("creation_font", {}),
                  **{k: v for k, v in values.items() if k in asdict(FontSource())}}
        font_source = _font_from_data(source)
        candidate.export_settings["creation_font"] = _font_to_data(font_source)
        if not font_source.display_name:
            candidate.export_settings["creation_font"].pop("display_name")
        validate_text_parameters(candidate.creation_defaults["text"])
    elif category == "image":
        candidate.creation_defaults["image"] = replace(candidate.creation_defaults["image"], **values)
        validate_image_parameters(candidate.creation_defaults["image"])
    elif category == "screen":
        screen = candidate.screens[candidate.active_screen_id]
        if screen.instances:
            raise ValueError("screen preset requires an empty screen; use CanvasService resize decision for existing instances")
        for key, value in values.items():
            setattr(screen, key, value)
    else:
        defaults = asdict(Layout()) if category == "bytes" else OUTPUT_DEFAULTS
        merged = {**defaults, **candidate.export_settings.get(category, {}), **values}
        validate_preset_values(category, merged)
        candidate.export_settings[category] = deepcopy(merged)
    validate_document(candidate)
    # Publish only this category, preserving all existing definition identities.
    if category == "font":
        document.creation_defaults["text"] = candidate.creation_defaults["text"]
        document.export_settings["creation_font"] = candidate.export_settings["creation_font"]
    elif category == "image":
        document.creation_defaults["image"] = candidate.creation_defaults["image"]
    elif category == "screen":
        screen = document.screens[document.active_screen_id]
        updated = candidate.screens[candidate.active_screen_id]
        screen.width, screen.height = updated.width, updated.height
    else:
        document.export_settings[category] = candidate.export_settings[category]


def startup_document(preferences):
    """Build a fresh empty project, retaining invalid default references in preferences.

    Failures are per category: missing, malformed or incompatible presets leave
    that category at baseline. Missing/changed fonts retain their exact identity.
    No network access or automatic font substitution is performed.
    """
    document = ProjectDocument()
    diagnostics = []
    try:
        values = validate_preferences(preferences)
    except ValueError as exc:
        return document, [f"local preferences: {exc}; using baseline parameters"]
    for category, path in values.get("default_presets", {}).items():
        try:
            preset = load_preset(path)
            if preset["category"] != category:
                raise ValueError(f"expected {category} category, found {preset['category']}")
            apply_preset(document, preset)
        except (OSError, ValueError) as exc:
            diagnostics.append(f"default {category} preset {path}: {exc}; using baseline parameters")
    source_data = document.export_settings.get("creation_font")
    if source_data is not None:
        source = _font_from_data(source_data)
        status = check_source(source)
        if status.state != "valid":
            diagnostics.append(f"default font {source.path}: {status.state}: {status.detail}")
    return document, diagnostics
