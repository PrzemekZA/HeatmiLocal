"""Regression tests for password selectors without Home Assistant dependencies."""

import ast
from pathlib import Path

import pytest

SOURCE = Path(__file__).resolve().parents[1] / "custom_components" / "heatmi_local" / "config_flow.py"


def _local_key_field(function_name):
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == function_name)
    fields = [
        (key, value)
        for node in ast.walk(function)
        if isinstance(node, ast.Dict)
        for key, value in zip(node.keys, node.values, strict=True)
        if isinstance(key, ast.Call) and key.args
        and isinstance(key.args[0], ast.Name) and key.args[0].id == "CONF_LOCAL_KEY"
    ]
    assert len(fields) == 1
    return fields[0]


@pytest.mark.parametrize("function_name", ["configuration_schema", "reconfiguration_schema"])
def test_local_key_uses_password_selector(function_name):
    _, selector = _local_key_field(function_name)
    expected = ast.parse("TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))", mode="eval").body
    assert ast.dump(selector) == ast.dump(expected)


def test_initial_local_key_is_required():
    field, _ = _local_key_field("configuration_schema")
    assert ast.unparse(field.func) == "vol.Required"


def test_reconfigure_local_key_is_optional():
    field, _ = _local_key_field("reconfiguration_schema")
    assert ast.unparse(field.func) == "vol.Optional"


def test_reconfigure_local_key_is_not_prefilled():
    field, _ = _local_key_field("reconfiguration_schema")
    default = next(keyword.value for keyword in field.keywords if keyword.arg == "default")
    assert isinstance(default, ast.Constant)
    assert default.value == ""
