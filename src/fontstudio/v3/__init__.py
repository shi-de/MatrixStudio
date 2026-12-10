"""FontStudio v3 in-memory domain; intentionally independent of Qt and v2 objects."""
from .model import (Element, FontSource, ImageSource, Instance, PixelOverride,
                    ProjectDocument, Rect, Screen, TextParameters, ImageParameters,
                    Presentation, check_source, effective_parameters, override_is_current,
                    override_signature, validate_document)
from .session import DocumentSession, RequestToken, TextDraft

__all__ = ["Element", "FontSource", "ImageSource", "Instance", "PixelOverride",
           "ProjectDocument", "Rect", "Screen", "TextParameters", "ImageParameters",
           "Presentation", "check_source", "effective_parameters", "override_is_current",
           "override_signature", "validate_document", "DocumentSession", "RequestToken", "TextDraft"]
