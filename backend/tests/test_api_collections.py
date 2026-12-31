import importlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml


def test_generator_uses_its_checkout_even_with_a_stale_install(tmp_path):
    source = Path(__file__).resolve().parents[2] / "api" / "collections"
    (tmp_path / "metis.py").write_text("raise RuntimeError('stale checkout')")
    subprocess.run(
        [sys.executable, str(source / "generate.py"), "--check"],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(tmp_path)},
        check=True,
    )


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


def test_collection_hook_stages_manual_refresh_and_preserves_local_edits(monkeypatch, tmp_path):
    source = Path(__file__).resolve().parents[2] / "api" / "collections"
    monkeypatch.syspath_prepend(str(source))
    generator = importlib.import_module("generate")
    monkeypatch.setattr(generator, "ROOT", tmp_path)
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(key, raising=False)

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True)

    git("init", "-q")
    folder = tmp_path / "bruno"
    folder.mkdir()
    request = folder / "report.yml"
    old = folder / "old.yml"
    for path in (request, old):
        path.write_text(generator.GENERATED + "old")
    git("add", "bruno")
    git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "initial")
    expected = generator.GENERATED + "new"
    monkeypatch.setattr(generator, "render", lambda: {request: expected})
    monkeypatch.setattr(sys, "argv", ["generate.py"])
    generator.main()
    (folder / "personal.yml").write_text("private")
    monkeypatch.setattr(sys, "argv", ["generate.py", "--check-index"])
    git("add", "-u")
    added = folder / "new.yml"
    added.write_text(expected)
    monkeypatch.setattr(generator, "render", lambda: {request: expected, added: expected})
    with pytest.raises(SystemExit):
        generator.main()
    added.unlink()
    monkeypatch.setattr(generator, "render", lambda: {request: expected})
    generator.main()
    git("reset", "--quiet")
    monkeypatch.setattr(sys, "argv", ["generate.py", "--stage"])
    generator.main()
    assert git("ls-files").splitlines() == ["bruno/report.yml"]
    assert git("show", ":bruno/report.yml") == expected
    request.write_text("manual")
    with pytest.raises(SystemExit):
        generator.main()
    assert request.read_text() == "manual"
    assert git("show", ":bruno/report.yml") == expected

    git("add", "bruno/report.yml")
    request.write_text(expected)
    with pytest.raises(SystemExit):
        generator.main()
    assert git("show", ":bruno/report.yml") == "manual"


@pytest.mark.parametrize("work_tree", [None, "."])
def test_stage_collections_with_hook_work_tree(monkeypatch, tmp_path, work_tree):
    source = Path(__file__).resolve().parents[2] / "api" / "collections"
    monkeypatch.syspath_prepend(str(source))
    generator = importlib.import_module("generate")
    monkeypatch.chdir(tmp_path)
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(key, raising=False)
    subprocess.run(["git", "init", "-q"], check=True)
    monkeypatch.setenv("GIT_DIR", str(tmp_path / ".git"))
    if work_tree:
        monkeypatch.setenv("GIT_WORK_TREE", work_tree)
    root = tmp_path / "api" / "collections"
    root.mkdir(parents=True)
    request = root / "bruno" / "report.yml"
    monkeypatch.setattr(generator, "ROOT", root)
    monkeypatch.setattr(generator, "render", lambda: {request: generator.GENERATED + "new"})
    monkeypatch.setattr(sys, "argv", ["generate.py", "--stage"])
    generator.main()
    assert subprocess.check_output(["git", "ls-files"], text=True).splitlines() == [
        "api/collections/bruno/report.yml"
    ]
