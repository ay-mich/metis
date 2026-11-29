"""Generate the tracked Bruno and Postman collections from the Metis API."""

import argparse
import json
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode

import yaml
from examples import (
    ANALYTICS,
    DEVELOPER,
    GROUPS,
    INGEST,
    OPTIONAL_QUERY_EXAMPLES,
    ROSTER,
    WRITES,
    Example,
)
from metis.main import app

ROOT = Path(__file__).resolve().parent
COLLECTION_NAME = "Metis API"
COLLECTION_DESCRIPTION = (
    "Metis API examples for a disposable local instance. See api/collections/README.md."
)
VARIABLES = {
    "base_url": "http://localhost:8000",
    "workspace": "live",
    "user_identifier": DEVELOPER,
    "agent_id": "claude_code",
    "key_id": "00000000-0000-0000-0000-000000000000",
}
SECRETS = ("admin_password", "ingest_key")
LOGIN = "/api/v1/auth/login"
HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}


@dataclass(frozen=True)
class Query:
    name: str
    value: str
    enabled: bool
    description: str


@dataclass(frozen=True)
class Request:
    example: Example
    path: str
    url: str
    description: str
    query: list[Query]
    path_params: dict[str, str]
    headers: dict[str, str]
    raw: str | None
    multipart: bool

    @property
    def login(self) -> bool:
        return self.example.path == LOGIN


def query_example(parameter: dict) -> Query:
    name = parameter["name"]
    schema = parameter["schema"]
    value = schema.get("default", OPTIONAL_QUERY_EXAMPLES.get(name))
    if value is None:
        raise ValueError(f"Provide an example for query parameter {name}")
    enabled = parameter["required"] or "default" in schema
    scalar = next((part for part in schema.get("anyOf", []) if part.get("type") != "null"), schema)
    notes = []
    if enum := scalar.get("enum"):
        notes.append("Allowed values are " + ", ".join(map(str, enum)) + ".")
    if pattern := scalar.get("pattern"):
        notes.append(f"Matches `{pattern}`.")
    if "minimum" in scalar and "maximum" in scalar:
        notes.append(f"Range {scalar['minimum']} through {scalar['maximum']}.")
    if scalar.get("format") == "date":
        notes.append("Use YYYY-MM-DD.")
    text = value if isinstance(value, str) else json.dumps(value)
    return Query(name, text, enabled, " ".join(notes))


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def json_file(value: object) -> str:
    return json.dumps(value, indent=2) + "\n"


class CollectionDumper(yaml.SafeDumper):
    def increase_indent(self, flow=False, indentless=False):
        return super().increase_indent(flow, indentless=False)

    def represent_str(self, value: str):
        style = "|" if "\n" in value else None
        return self.represent_scalar("tag:yaml.org,2002:str", value, style=style)


CollectionDumper.add_representer(str, CollectionDumper.represent_str)


def yaml_file(value: dict) -> str:
    return yaml.dump(value, Dumper=CollectionDumper, sort_keys=False, width=100)


def operations() -> tuple[dict, dict]:
    schema = app.openapi()
    routes = {
        (method.upper(), path): operation
        for path, methods in schema["paths"].items()
        if path != "/{full_path}"
        for method, operation in methods.items()
        if method in HTTP_METHODS
    }
    examples = [(example.method, example.path) for group in GROUPS.values() for example in group]
    if len(examples) != len(set(examples)) or routes.keys() != set(examples):
        raise ValueError(
            f"Collection coverage differs from OpenAPI. Missing: {sorted(routes.keys() - set(examples))}. "
            f"Extra: {sorted(set(examples) - routes.keys())}. Check for duplicate requests as well."
        )
    return routes, schema["components"]["schemas"]


def make_request(example: Example, operation: dict, schemas: dict, group: str) -> Request:
    content = operation.get("requestBody", {}).get("content", {})
    if "application/json" in content:
        ref = content["application/json"]["schema"]["$ref"].rsplit("/", 1)[-1]
        schema = schemas[ref]
        keys = (example.body or {}).keys()
        if set(schema.get("required", [])) - keys or keys - schema["properties"].keys():
            raise ValueError(f"The JSON fields for {example.name} differ from {ref}")
    if "multipart/form-data" in content:
        ref = content["multipart/form-data"]["schema"]["$ref"].rsplit("/", 1)[-1]
        if set(schemas[ref]["properties"]) != {"file"}:
            raise ValueError(f"Update the multipart fields for {example.name}")

    params = operation.get("parameters", [])
    query = [query_example(param) for param in params if param["in"] == "query"]
    path_params = {
        param["name"]: "{{" + param["name"] + "}}" for param in params if param["in"] == "path"
    }
    if not path_params.keys() <= VARIABLES.keys():
        raise ValueError(f"Provide collection variables for the path parameters of {example.name}")

    path = re.sub(r"\{(\w+)\}", r":\1", example.path)
    url = "{{base_url}}" + path
    enabled_query = urlencode([(param.name, param.value) for param in query if param.enabled])
    if enabled_query:
        url += "?" + enabled_query

    headers = {"Accept": example.accept}
    if group in (ANALYTICS, WRITES) and not example.path.endswith("/test"):
        headers["X-Metis-Workspace"] = "{{workspace}}"
    if group == INGEST:
        headers["Authorization"] = "Bearer {{ingest_key}}"

    raw = None
    if example.body is not None:
        headers["Content-Type"] = "application/json"
        raw = json.dumps(example.body, indent=2)
        if example.path == LOGIN:
            raw = raw.replace('"{{admin_password}}"', "{{admin_password_json}}")

    description = example.description
    if notes := [f"- {param.name}: {param.description}" for param in query if param.description]:
        description += "\n\n" + "\n".join(notes)
    return Request(
        example,
        path,
        url,
        description,
        query,
        path_params,
        headers,
        raw,
        multipart="multipart/form-data" in content,
    )


def bruno_request(request: Request, seq: int) -> str:
    params = [
        {"name": param.name, "value": param.value, "type": "query", "disabled": not param.enabled}
        for param in request.query
    ]
    params.extend(
        {"name": name, "value": value, "type": "path"}
        for name, value in request.path_params.items()
    )
    http = {
        "method": request.example.method,
        "url": request.url,
        "headers": [{"name": name, "value": value} for name, value in request.headers.items()],
    }
    if params:
        http["params"] = params
    if request.raw:
        http["body"] = {"type": "json", "data": request.raw}
    if request.multipart:
        http["body"] = {
            "type": "multipart-form",
            "data": [{"name": "file", "type": "file", "value": [ROSTER]}],
        }

    runtime = {"assertions": [{"expression": "res.status", "operator": "eq", "value": "200"}]}
    if request.login:
        runtime["scripts"] = [
            {
                "type": "before-request",
                "code": 'bru.setVar("admin_password_json", JSON.stringify(bru.getEnvVar("admin_password") ?? ""));',
            }
        ]
    return yaml_file(
        {
            "info": {"name": request.example.name, "type": "http", "seq": seq},
            "http": http,
            "runtime": runtime,
            "settings": {"encodeUrl": True},
            "docs": request.description,
        }
    )


def postman_event(listen: str, code: str) -> dict:
    return {"listen": listen, "script": {"type": "text/javascript", "exec": [code]}}


def postman_item(request: Request) -> dict:
    url = {
        "raw": request.url,
        "host": ["{{base_url}}"],
        "path": request.path.lstrip("/").split("/"),
    }
    if request.query:
        url["query"] = [
            {
                "key": param.name,
                "value": param.value,
                "disabled": not param.enabled,
                "description": param.description,
            }
            for param in request.query
        ]
    if request.path_params:
        url["variable"] = [
            {"key": key, "value": value} for key, value in request.path_params.items()
        ]

    data = {
        "method": request.example.method,
        "description": request.description,
        "header": [{"key": key, "value": value} for key, value in request.headers.items()],
        "url": url,
    }
    if request.raw:
        data["body"] = {
            "mode": "raw",
            "raw": request.raw,
            "options": {"raw": {"language": "json"}},
        }
    if request.multipart:
        data["body"] = {
            "mode": "formdata",
            "formdata": [{"key": "file", "type": "file", "src": f"bruno/{ROSTER}"}],
        }

    events = []
    if request.login:
        events.append(
            postman_event(
                "prerequest",
                'pm.variables.set("admin_password_json", JSON.stringify(pm.variables.get("admin_password") ?? ""));',
            )
        )
    events.append(
        postman_event("test", 'pm.test("HTTP 200", () => pm.response.to.have.status(200));')
    )
    return {"name": request.example.name, "request": data, "event": events}


def render() -> dict[Path, str]:
    routes, schemas = operations()
    bruno = ROOT / "bruno"
    files = {
        bruno / "opencollection.yml": yaml_file(
            {
                "opencollection": "1.0.0",
                "info": {"name": COLLECTION_NAME, "version": "1"},
                "bundled": False,
                "extensions": {"bruno": {"ignore": [".git", "fixtures", "node_modules"]}},
            }
        ),
        bruno / "environments" / "Local.yml": yaml_file(
            {
                "name": "Local",
                "variables": [{"name": name, "value": value} for name, value in VARIABLES.items()]
                + [{"name": name, "secret": True} for name in SECRETS],
            }
        ),
    }
    postman_groups = []
    for group_seq, (group, examples) in enumerate(GROUPS.items(), 1):
        folder = bruno / slug(group)
        files[folder / "folder.yml"] = yaml_file(
            {
                "info": {"name": group, "type": "folder", "seq": group_seq},
            }
        )
        items = []
        for seq, example in enumerate(examples, 1):
            request = make_request(example, routes[example.method, example.path], schemas, group)
            files[folder / f"{slug(example.name)}.yml"] = bruno_request(request, seq)
            items.append(postman_item(request))
        postman_groups.append({"name": group, "item": items})

    files[ROOT / "metis.postman_collection.json"] = json_file(
        {
            "info": {
                "name": COLLECTION_NAME,
                "description": COLLECTION_DESCRIPTION,
                "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json",
            },
            "variable": [
                {"key": key, "value": value, "type": "string"} for key, value in VARIABLES.items()
            ],
            "item": postman_groups,
        }
    )
    return files


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Check that the tracked files match the generator",
    )
    args = parser.parse_args()
    files = render()
    if args.check:
        stale = [
            path for path, data in files.items() if not path.is_file() or path.read_text() != data
        ]
        bruno = ROOT / "bruno"
        legacy_files = [bruno / "bruno.json", bruno / "environments" / "Local.bru"]
        stale.extend(path for path in legacy_files if path.is_file())
        generated_folders = [bruno / slug(group) for group in GROUPS]
        stale.extend(
            path
            for folder in generated_folders
            for path in folder.glob("*")
            if path.suffix in {".bru", ".yml"} and path not in files
        )
        if stale:
            paths = "\n".join(str(path.relative_to(ROOT)) for path in stale)
            parser.exit(
                1,
                f"Regenerate changed files and remove obsolete generated requests.\n{paths}\n",
            )
    else:
        for path, data in files.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(data, encoding="utf-8")


if __name__ == "__main__":
    main()
