import importlib
import json
import sys
from pathlib import Path

import pytest
import yaml


def test_collection_refresh_follows_openapi_without_example_overrides(monkeypatch, tmp_path):
    source = Path(__file__).resolve().parents[2] / "api" / "collections"
    monkeypatch.syspath_prepend(str(source))
    generator = importlib.import_module("generate")
    monkeypatch.setattr(generator, "ROOT", tmp_path)
    operation = {
        "summary": "Create Widget",
        "parameters": [
            {"name": "widget_id", "in": "path", "required": True, "schema": {"type": "integer"}},
            {"name": "preview", "in": "query", "schema": {"type": "boolean", "default": False}},
        ],
        "requestBody": {
            "content": {
                "application/json": {
                    "schema": {
                        "type": "object",
                        "properties": {"mode": {"type": "string", "enum": ["active", "paused"]}},
                        "required": ["mode"],
                    }
                }
            }
        },
        "responses": {"201": {"description": "Created"}},
    }
    paths = {"/api/v1/system/widgets/{widget_id}": {"post": operation}}
    monkeypatch.setattr(generator.app, "openapi", lambda: {"paths": paths})

    monkeypatch.setattr(sys, "argv", ["generate.py"])
    generator.main()
    folder = tmp_path / "bruno" / "platform-observability"
    request_path = folder / "create-widget.yml"
    request = yaml.safe_load(request_path.read_text())
    assert request["http"]["params"] == [
        {"name": "preview", "value": "false", "type": "query", "disabled": False},
        {"name": "widget_id", "value": "0", "type": "path"},
    ]
    assert json.loads(request["http"]["body"]["data"]) == {"mode": "active"}
    assert request["runtime"]["assertions"][0]["value"] == "201"
    postman = json.loads((tmp_path / "metis.postman_collection.json").read_text())
    assert postman["item"][0]["item"][0]["request"]["method"] == "POST"

    custom = folder / "personal.yml"
    custom.write_text("info:\n  name: Personal request\n")
    paths.clear()
    monkeypatch.setattr(sys, "argv", ["generate.py", "--check"])
    with pytest.raises(SystemExit) as result:
        generator.main()
    assert result.value.code == 1

    monkeypatch.setattr(sys, "argv", ["generate.py"])
    generator.main()
    assert not request_path.exists()
    assert not (folder / "folder.yml").exists()
    assert custom.is_file()
    monkeypatch.setattr(sys, "argv", ["generate.py", "--check"])
    generator.main()
