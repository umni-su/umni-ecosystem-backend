import uuid
from enum import Enum
from typing import Any, ClassVar, Dict, List, Optional, get_args, get_origin

from pydantic import BaseModel

from .l10n import _


class UIEnhancedModel(BaseModel):
    model_uuid: ClassVar[str] = None
    model_description: ClassVar[str] = None

    @classmethod
    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        if not hasattr(cls, "model_uuid") or cls.model_uuid is None:
            cls.model_uuid = str(uuid.uuid4())

    def get_ui_schema(self) -> Dict[str, Any]:
        schema = self.model_json_schema()
        ui_schema = {
            "model_name": self.__class__.__name__,
            "model_uuid": self.__class__.model_uuid,
            "model_description": _(
                self.__class__.model_description
            ) if self.__class__.model_description else "",
            "fields": {},
        }
        for field_name, field_info in self.model_fields.items():
            field_schema = schema["properties"][field_name]
            field_type = self._get_type_from_json_schema_only(field_schema)
            extra = field_info.json_schema_extra or {}
            is_sensitive = extra.get("sensitive", False)
            sensitive_type = extra.get("sensitive_type", "encrypted")
            description = field_info.description or ""
            if description:
                description = _(description)
            label = field_info.title or field_name
            label = _(label)
            ui_schema["fields"][field_name] = {
                "type": field_type,
                "required": field_name in schema.get("required", []),
                "ui_type": self.__class__._get_ui_type_with_enum(
                    field_schema, field_info, is_sensitive
                ),
                "label": label,
                "description": description,
                "constraints": self.__class__._get_field_constraints_with_enum(
                    field_schema, field_info
                ),
                "is_sensitive": is_sensitive,
                "sensitive_type": sensitive_type if is_sensitive else None,
                "value": getattr(self, field_name),
            }
        return ui_schema

    @classmethod
    def _get_type_from_json_schema_only(cls, field_schema: Dict) -> str:
        if "anyOf" in field_schema:
            for item in field_schema["anyOf"]:
                if "type" in item and item["type"] != "null":
                    return item["type"]
                if "$ref" in item:
                    return "string"
        if "type" in field_schema:
            return field_schema["type"]
        return "string"

    @classmethod
    def _get_field_type(cls, field_info) -> str:
        annotation = field_info.annotation
        if get_origin(annotation) is Optional:
            args = get_args(annotation)
            if args:
                return cls._type_to_string(args[0])
        return cls._type_to_string(annotation)

    @classmethod
    def _type_to_string(cls, type_obj) -> str:
        if isinstance(type_obj, type) and issubclass(type_obj, Enum):
            return "string"
        mapping = {str: "string", int: "integer", float: "number", bool: "boolean"}
        return mapping.get(type_obj, getattr(type_obj, "__name__", "unknown"))

    @classmethod
    def _is_enum_field(cls, field_info) -> bool:
        annotation = field_info.annotation
        if get_origin(annotation) is Optional:
            args = get_args(annotation)
            if args:
                annotation = args[0]
        return isinstance(annotation, type) and issubclass(annotation, Enum)

    @classmethod
    def _get_ui_type_with_enum(cls, field_schema: Dict, field_info, is_sensitive: bool) -> str:
        if is_sensitive:
            return "password"
        if cls._is_enum_field(field_info):
            return "select"
        if "anyOf" in field_schema:
            for item in field_schema["anyOf"]:
                if "$ref" in item:
                    return "select"
        if "$ref" in field_schema and "Enum" in field_schema["$ref"]:
            return "select"
        field_type = cls._get_field_type(field_info)
        mapping = {
            "string": "text",
            "integer": "number",
            "number": "number",
            "boolean": "checkbox",
        }
        return mapping.get(field_type, "text")

    @classmethod
    def _get_field_constraints_with_enum(cls, field_schema: Dict, field_info) -> Dict[str, Any]:
        constraints: Dict[str, Any] = {}
        field_type = cls._get_type_from_json_schema_only(field_schema)
        constraints["type"] = field_type
        for key in ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"):
            if key in field_schema:
                constraints[key] = field_schema[key]
        for meta in field_info.metadata:
            for attr in ("ge", "le", "gt", "lt", "min_length", "max_length"):
                value = getattr(meta, attr, None)
                if value is not None:
                    constraints[attr] = value
        if cls._is_enum_field(field_info):
            annotation = field_info.annotation
            if get_origin(annotation) is Optional:
                args = get_args(annotation)
                if args:
                    annotation = args[0]
            constraints["options"] = [
                {"value": item.value, "label": item.name} for item in annotation
            ]
        return constraints
