"""Portable project persistence with explicit v1 -> v2 migration."""
from __future__ import annotations

from dataclasses import asdict
import json
import os
from pathlib import Path
import tempfile
import hashlib

from fontstudio.core.model import (LayoutInstance, ObjectDefinition, Project,
                                    is_text_kind, screen_profile_for)
from fontstudio.validation.schema import project_from_dict, validate_project


def _object_payload(resource) -> dict:
    value = asdict(resource)
    if isinstance(resource, ObjectDefinition):
        value["kind"] = "text" if value.get("kind") == "font" else value.get("kind", "text")
        value.setdefault("generated_pixels", {})
        value.setdefault("source_status", "unknown")
    return value


def _project_payload(project: Project) -> dict:
    objects = [_object_payload(resource) for resource in project.resources]
    instances = []
    for item in project.screen_items:
        instance = item.as_mapping() if isinstance(item, LayoutInstance) else dict(item)
        for name in ("resource_id", "key", "animation"):
            instance.pop(name, None)
        instances.append(instance)
    return {
        "version": 2,
        "name": project.name,
        "objects": objects,
        "resources": objects,
        "layout_instances": instances,
        "screen_items": [item.as_mapping() for item in project.screen_items],
        "screen_profile": asdict(project.screen_profile),
        "layout": asdict(project.layout),
        "encoding": project.encoding,
        "template": project.template,
        "symbol": project.symbol,
        "custom_template": project.custom_template,
        "screen_width": project.screen_width,
        "screen_height": project.screen_height,
        "preview_text": project.preview_text,
        "screen_layout_enabled": project.screen_layout_enabled,
        "oled_refresh": project.oled_refresh,
    }


def save_project(project: Project, path) -> None:
    validate_project(project)
    target = Path(path).resolve()
    data = _project_payload(project)
    for resource in data["objects"]:
        for field in ("font_path", "image_path"):
            if resource[field]:
                source = Path(resource[field]).resolve()
                try:
                    resource[field] = Path(os.path.relpath(source, target.parent)).as_posix()
                except ValueError:
                    resource[field] = source.as_posix()
    payload = (json.dumps(data, ensure_ascii=True, sort_keys=True, indent=2, allow_nan=False) + "\n").encode("utf-8")
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", prefix=f".{target.name}.", suffix=".tmp",
                                         dir=target.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _unique_object(pairs):
    data = {}
    for key, value in pairs:
        if key in data:
            raise ValueError(f"duplicate JSON field: {key}")
        data[key] = value
    return data


def _invalid_constant(value):
    raise ValueError(f"invalid JSON constant: {value}")


def _file_hash(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()

def load_project(path) -> Project:
    target = Path(path).resolve()
    data = json.loads(target.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique_object,
                      parse_constant=_invalid_constant)
    source_version = data.get("version")
    project = project_from_dict(data)
    for resource in project.resources:
        for field in ("font_path", "image_path"):
            source = getattr(resource, field)
            if source:
                setattr(resource, field, str((target.parent / source).resolve()))
        field = "font_path" if is_text_kind(resource.kind) else "image_path"
        hash_field = "font_hash" if field == "font_path" else "image_hash"
        path_value = getattr(resource, field)
        expected = getattr(resource, hash_field)
        if hasattr(resource, "source_status"):
            if path_value and not Path(path_value).is_file():
                resource.source_status = "missing"
            elif path_value and expected and _file_hash(path_value).lower() != expected.lower():
                resource.source_status = "changed"
            else:
                resource.source_status = "valid"
    # v1 is intentionally reported as migrated-but-legacy so callers can show a
    # migration notice; the next save writes an explicit v2 file.
    if source_version == 1:
        project.version = 1
    return project


def migration_report(project: Project) -> dict:
    """Return a visible, deterministic migration summary for the UI/tests."""
    missing = [item.object_id for item in project.screen_items
               if item.object_id not in {resource.id for resource in project.resources}]
    return {"version": project.version, "objects": len(project.objects),
            "layout_instances": len(project.layout_instances),
            "missing_object_ids": missing}
