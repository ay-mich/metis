from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

import asyncpg
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    ValidationError,
    model_validator,
)

from metis.ingest.providers import PROVIDER_SPECS

ImportDataset = Literal["billing", "adoption", "delivery"]
MAX_IMPORT_BYTES = 1_048_576
_MAX_VALIDATION_ERRORS = 20

SOURCE_AGENTS = {
    "openai_api": "codex",
    "codex_workspace": "codex",
    "copilot_billing": "github_copilot",
    "openrouter": "openrouter",
    "google_cloud": "gemini_cli",
    "copilot_usage": "github_copilot",
    "gemini_code_assist": "gemini_cli",
}

_DELIVERY_NULLABLE_FIELDS = frozenset({
    "reviewed_at",
    "merged_at",
    "closed_at",
    "first_ci_passed",
    "commit_at",
    "failed",
    "recovered_at",
    "rework",
})


@dataclass(frozen=True)
class ImportFieldError:
    row: int | None
    field: str | None
    message: str

    def to_dict(self) -> dict[str, int | str | None]:
        return {"row": self.row, "field": self.field, "message": self.message}


def _format_validation_summary(errors: list[ImportFieldError]) -> str:
    if not errors:
        return "Invalid report rows for this dataset"
    parts: list[str] = []
    for err in errors[:3]:
        if err.row is not None and err.field:
            parts.append(f"Row {err.row + 1} (index {err.row}), field '{err.field}': {err.message}")
        elif err.row is not None:
            parts.append(f"Row {err.row + 1} (index {err.row}): {err.message}")
        elif err.field:
            parts.append(f"Field '{err.field}': {err.message}")
        else:
            parts.append(err.message)
    suffix = f" (+{len(errors) - 3} more)" if len(errors) > 3 else ""
    return "; ".join(parts) + suffix


class ReportImportValidationError(ValueError):
    def __init__(self, errors: list[ImportFieldError], *, detail: str | None = None) -> None:
        self.errors = errors
        self.detail = detail or _format_validation_summary(errors)
        super().__init__(self.detail)


class ReportRow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    team_name: str = Field(default="", max_length=120)


class BillingRow(ReportRow):
    day: date
    source: Literal["openai_api", "codex_workspace", "copilot_billing", "openrouter", "google_cloud"]
    measure: Literal["billed", "estimated", "consumed"] = "billed"
    unit: str = Field(pattern=r"^(?:[A-Z]{3}|credits|aiu)$")
    amount: Decimal = Field(max_digits=18, decimal_places=6, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_unit(self):
        if (self.unit in {"credits", "aiu"}) != (self.measure == "consumed"):
            raise ValueError("Credit and AI-unit amounts require the consumed measure")
        return self


class AdoptionRow(ReportRow):
    day: date
    source: Literal["copilot_usage", "gemini_code_assist", "codex_workspace"]
    measure: Literal["active_users", "assigned_seats", "suggestions", "accepted_suggestions", "accepted_lines", "requests"]
    amount: int = Field(ge=0, le=2_147_483_647)


class DeliveryRow(ReportRow):
    kind: Literal["pull_request", "deployment"]
    reference: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.:/@#-]{0,199}$")
    occurred_at: AwareDatetime
    agent_type: str = Field(default="", max_length=40)
    reviewed_at: AwareDatetime | None = None
    merged_at: AwareDatetime | None = None
    closed_at: AwareDatetime | None = None
    first_ci_passed: bool | None = None
    commit_at: AwareDatetime | None = None
    failed: bool | None = None
    recovered_at: AwareDatetime | None = None
    rework: bool | None = None

    @model_validator(mode="after")
    def validate_outcome(self):
        if self.agent_type and self.agent_type not in PROVIDER_SPECS:
            raise ValueError("Unknown agent")
        if self.kind == "pull_request":
            if any(v is not None for v in (self.commit_at, self.failed, self.recovered_at, self.rework)):
                raise ValueError("Deployment fields require a deployment")
            if any(v is not None and v < self.occurred_at for v in (self.reviewed_at, self.merged_at, self.closed_at)):
                raise ValueError("Pull request timestamps must follow opening")
            if self.closed_at and self.merged_at and self.closed_at < self.merged_at:
                raise ValueError("Closing cannot precede merging")
        elif any(v is not None for v in (self.reviewed_at, self.merged_at, self.closed_at, self.first_ci_passed)):
            raise ValueError("Pull request fields require a pull request")
        elif (self.commit_at and self.commit_at > self.occurred_at) or (
            self.recovered_at and (self.recovered_at < self.occurred_at or self.failed is not True)
        ):
            raise ValueError("Deployment timestamps are inconsistent")
        return self


VALIDATORS = {
    "billing": TypeAdapter(Annotated[list[BillingRow], Field(min_length=1, max_length=2000)]),
    "adoption": TypeAdapter(Annotated[list[AdoptionRow], Field(min_length=1, max_length=2000)]),
    "delivery": TypeAdapter(Annotated[list[DeliveryRow], Field(min_length=1, max_length=2000)]),
}


def _sanitize_field_name(raw: object) -> str | None:
    cleaned = re.sub(r"[^a-zA-Z0-9_.-]", "", str(raw))[:64]
    return cleaned or None


def _sanitize_pydantic_errors(exc: ValidationError) -> list[ImportFieldError]:
    errors: list[ImportFieldError] = []
    for err in exc.errors(include_url=False, include_context=False, include_input=False)[:_MAX_VALIDATION_ERRORS]:
        err_type = err.get("type", "")
        loc = err.get("loc", ())
        if err_type == "json_invalid":
            errors.append(ImportFieldError(row=None, field=None, message="Malformed JSON payload"))
            continue
        if not loc and err_type == "list_type":
            errors.append(ImportFieldError(row=None, field=None, message="Expected a JSON array of records"))
            continue
        if not loc and err_type == "too_short":
            errors.append(ImportFieldError(row=None, field=None, message="Report must contain at least 1 row"))
            continue
        if not loc and err_type == "too_long":
            errors.append(ImportFieldError(row=None, field=None, message="Report cannot exceed 2,000 rows"))
            continue
        if loc and isinstance(loc[0], int):
            row = loc[0]
            field = _sanitize_field_name(loc[1]) if len(loc) > 1 else None
        else:
            row = None
            field = _sanitize_field_name(loc[0]) if loc else None
        msg = str(err.get("msg", "Invalid value")).removeprefix("Value error, ").strip()[:200]
        errors.append(ImportFieldError(row=row, field=field, message=msg))
    return errors


def _parse_csv_rows(dataset: ImportDataset, payload: bytes) -> list[dict[str, Any]]:
    try:
        text = payload.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ReportImportValidationError(
            [ImportFieldError(row=None, field=None, message="CSV file must be UTF-8 encoded")]
        ) from exc
    reader = csv.DictReader(io.StringIO(text, newline=""), strict=True)
    if not reader.fieldnames or any(name is None or not name.strip() for name in reader.fieldnames):
        raise ReportImportValidationError(
            [ImportFieldError(row=None, field=None, message="CSV header row is missing or contains blank column names")]
        )
    raw_rows: list[dict[str, Any]] = []
    try:
        for idx, row in enumerate(reader):
            if idx >= 2000:
                raise ReportImportValidationError(
                    [ImportFieldError(row=None, field=None, message="Report cannot exceed 2,000 rows")]
                )
            if None in row:
                raise ReportImportValidationError(
                    [ImportFieldError(row=idx, field=None, message="CSV row has extra columns")]
                )
            normalized: dict[str, Any] = {}
            for key, value in row.items():
                k = key.strip()
                v = value.strip() if value is not None else ""
                if v == "":
                    if dataset == "delivery" and k in _DELIVERY_NULLABLE_FIELDS:
                        normalized[k] = None
                    elif dataset == "billing" and k == "measure":
                        continue
                    elif k in ("team_name", "agent_type"):
                        normalized[k] = ""
                    else:
                        normalized[k] = ""
                else:
                    normalized[k] = v
            raw_rows.append(normalized)
    except csv.Error as exc:
        raise ReportImportValidationError(
            [ImportFieldError(row=None, field=None, message="Malformed CSV payload")]
        ) from exc
    return raw_rows


def parse_report_import(
    dataset: ImportDataset,
    payload: bytes,
    org_id: UUID,
    *,
    content_format: Literal["json", "csv"] = "json",
) -> list[dict]:
    try:
        if content_format == "csv":
            csv_rows = _parse_csv_rows(dataset, payload)
            validated_rows = VALIDATORS[dataset].validate_python(csv_rows)
        else:
            validated_rows = VALIDATORS[dataset].validate_json(payload)
    except ValidationError as exc:
        raise ReportImportValidationError(_sanitize_pydantic_errors(exc)) from exc

    records = []
    unique = set()
    today = datetime.now(UTC).date()
    row_errors: list[ImportFieldError] = []
    for idx, row in enumerate(validated_rows):
        record = row.model_dump(mode="json")
        record["team_name"] = row.team_name.strip()
        if isinstance(row, DeliveryRow):
            reference = hashlib.sha256(org_id.bytes + row.reference.encode()).hexdigest()
            record.pop("reference")
            record["reference_hash"] = reference
            key = (row.kind, reference)
            dates = [row.occurred_at, row.reviewed_at, row.merged_at, row.closed_at, row.recovered_at]
            future = any(item and item.astimezone(UTC).date() > today for item in dates)
            dup_field, date_field = "reference", "occurred_at"
        else:
            record["agent_type"] = SOURCE_AGENTS[row.source]
            record["unit"] = row.unit if isinstance(row, BillingRow) else "count"
            key = (row.day, row.source, record["team_name"], row.measure, record["unit"])
            future = row.day > today
            dup_field, date_field = "day", "day"
        if key in unique:
            row_errors.append(ImportFieldError(row=idx, field=dup_field, message="Duplicate record key in report"))
        if future:
            row_errors.append(ImportFieldError(row=idx, field=date_field, message="Future dates are not allowed"))
        if key not in unique and not future:
            unique.add(key)
            records.append(record)
        if len(row_errors) >= _MAX_VALIDATION_ERRORS:
            break
    if row_errors:
        raise ReportImportValidationError(row_errors)
    return records


async def store_report_import(conn: asyncpg.Connection, org_id: UUID, dataset: ImportDataset, rows: list[dict]) -> int:
    teams = {r["team_name"] for r in rows if r["team_name"]}
    if teams:
        known_rows = await conn.fetch(
            "SELECT DISTINCT team_name FROM seats WHERE org_id=$1 AND team_name = ANY($2::text[])",
            org_id, sorted(teams),
        )
        known_teams = {str(r["team_name"]) for r in known_rows}
        unknown_teams = teams - known_teams
        if unknown_teams:
            errors = [
                ImportFieldError(
                    row=idx,
                    field="team_name",
                    message="Use an existing team name or leave the team empty",
                )
                for idx, r in enumerate(rows)
                if r["team_name"] in unknown_teams
            ][:_MAX_VALIDATION_ERRORS]
            raise ReportImportValidationError(errors, detail="Use an existing team name or leave the team empty")
    payload = json.dumps(rows)
    if dataset != "delivery":
        return await conn.fetchval("""
            WITH changed AS (
                INSERT INTO provider_report_values AS old
                    (org_id,dataset,day,source,agent_type,team_name,measure,unit,amount)
                SELECT $1,$2,day,source,agent_type,team_name,measure,unit,amount
                FROM jsonb_to_recordset($3::jsonb) AS r(day date,source text,agent_type text,team_name text,
                    measure text,unit text,amount numeric)
                ORDER BY day,source,agent_type,team_name,measure,unit
                ON CONFLICT (org_id,dataset,day,source,agent_type,team_name,measure,unit)
                DO UPDATE SET amount=EXCLUDED.amount WHERE old.amount IS DISTINCT FROM EXCLUDED.amount
                RETURNING 1
            ) SELECT COUNT(*) FROM changed
        """, org_id, dataset, payload)
    return await conn.fetchval("""
        WITH changed AS (
            INSERT INTO delivery_report_events AS old
                (org_id,kind,reference_hash,occurred_at,team_name,agent_type,reviewed_at,merged_at,closed_at,
                 first_ci_passed,commit_at,failed,recovered_at,rework)
            SELECT $1,kind,decode(reference_hash,'hex'),occurred_at,team_name,agent_type,reviewed_at,merged_at,
                 closed_at,first_ci_passed,commit_at,failed,recovered_at,rework
            FROM jsonb_to_recordset($2::jsonb) AS r(kind text,reference_hash text,occurred_at timestamptz,
                team_name text,agent_type text,reviewed_at timestamptz,merged_at timestamptz,closed_at timestamptz,
                first_ci_passed boolean,commit_at timestamptz,failed boolean,recovered_at timestamptz,rework boolean)
            ORDER BY kind,reference_hash
            ON CONFLICT (org_id,kind,reference_hash) DO UPDATE SET
                occurred_at=EXCLUDED.occurred_at,team_name=EXCLUDED.team_name,agent_type=EXCLUDED.agent_type,
                reviewed_at=EXCLUDED.reviewed_at,merged_at=EXCLUDED.merged_at,closed_at=EXCLUDED.closed_at,
                first_ci_passed=EXCLUDED.first_ci_passed,commit_at=EXCLUDED.commit_at,failed=EXCLUDED.failed,
                recovered_at=EXCLUDED.recovered_at,rework=EXCLUDED.rework
            WHERE (old.occurred_at,old.team_name,old.agent_type,old.reviewed_at,old.merged_at,old.closed_at,
                   old.first_ci_passed,old.commit_at,old.failed,old.recovered_at,old.rework) IS DISTINCT FROM
                  (EXCLUDED.occurred_at,EXCLUDED.team_name,EXCLUDED.agent_type,EXCLUDED.reviewed_at,EXCLUDED.merged_at,
                   EXCLUDED.closed_at,EXCLUDED.first_ci_passed,EXCLUDED.commit_at,EXCLUDED.failed,EXCLUDED.recovered_at,EXCLUDED.rework)
            RETURNING 1
        ) SELECT COUNT(*) FROM changed
    """, org_id, payload)


async def get_report_import_summary(
    conn: asyncpg.Connection,
    org_id: UUID,
    dataset: ImportDataset,
) -> dict[str, Any]:
    """Return imported report batch summaries grouped by day, source/kind, provider, and team."""
    if dataset != "delivery":
        rows = await conn.fetch(
            """
            WITH grouped AS (
                SELECT day,
                       source,
                       agent_type,
                       team_name,
                       COUNT(*)::int AS row_count,
                       ARRAY_AGG(DISTINCT measure ORDER BY measure) AS measures,
                       ARRAY_AGG(DISTINCT unit ORDER BY unit) AS units
                FROM provider_report_values
                WHERE org_id = $1 AND dataset = $2
                GROUP BY day, source, agent_type, team_name
            )
            SELECT day, source, agent_type, team_name, row_count, measures, units,
                   SUM(row_count) OVER ()::int AS total_rows
            FROM grouped
            ORDER BY day DESC, source, agent_type, team_name
            LIMIT 500
            """,
            org_id,
            dataset,
        )
        total_rows = int(rows[0]["total_rows"]) if rows else 0
        batches = [
            {
                "day": row["day"].isoformat(),
                "source": row["source"],
                "kind": None,
                "agent_type": row["agent_type"],
                "team_name": row["team_name"],
                "row_count": int(row["row_count"]),
                "measures": list(row["measures"] or []),
                "units": list(row["units"] or []),
            }
            for row in rows
        ]
        return {"dataset": dataset, "total_rows": total_rows, "batches": batches}

    rows = await conn.fetch(
        """
        WITH grouped AS (
            SELECT (occurred_at AT TIME ZONE 'UTC')::date AS day,
                   kind AS source,
                   kind,
                   agent_type,
                   team_name,
                   COUNT(*)::int AS row_count
            FROM delivery_report_events
            WHERE org_id = $1
            GROUP BY (occurred_at AT TIME ZONE 'UTC')::date, kind, agent_type, team_name
        )
        SELECT day, source, kind, agent_type, team_name, row_count,
               SUM(row_count) OVER ()::int AS total_rows
        FROM grouped
        ORDER BY day DESC, kind, agent_type, team_name
        LIMIT 500
        """,
        org_id,
    )
    total_rows = int(rows[0]["total_rows"]) if rows else 0
    batches = [
        {
            "day": row["day"].isoformat(),
            "source": row["source"],
            "kind": row["kind"],
            "agent_type": row["agent_type"],
            "team_name": row["team_name"],
            "row_count": int(row["row_count"]),
            "measures": [row["kind"]],
            "units": [],
        }
        for row in rows
    ]
    return {"dataset": dataset, "total_rows": total_rows, "batches": batches}


async def delete_report_import(
    conn: asyncpg.Connection,
    org_id: UUID,
    dataset: ImportDataset,
    *,
    day: date | None = None,
    source: str | None = None,
    kind: Literal["pull_request", "deployment"] | None = None,
    agent_type: str | None = None,
    team_name: str | None = None,
) -> int:
    """Delete imported report rows for an org, optionally scoped to day/source/kind/provider/team."""
    if dataset != "delivery":
        clauses = ["org_id = $1", "dataset = $2"]
        params: list[Any] = [org_id, dataset]
        if day is not None:
            params.append(day)
            clauses.append(f"day = ${len(params)}")
        if source is not None:
            params.append(source)
            clauses.append(f"source = ${len(params)}")
        if agent_type is not None:
            params.append(agent_type)
            clauses.append(f"agent_type = ${len(params)}")
        if team_name is not None:
            params.append(team_name)
            clauses.append(f"team_name = ${len(params)}")
        where = " AND ".join(clauses)
        deleted = await conn.fetchval(
            f"WITH del AS (DELETE FROM provider_report_values WHERE {where} RETURNING 1) SELECT COUNT(*)::int FROM del",
            *params,
        )
        return int(deleted or 0)

    clauses = ["org_id = $1"]
    params = [org_id]
    effective_kind = kind or (source if source in ("pull_request", "deployment") else None)
    if source is not None and effective_kind is None:
        return 0
    if day is not None:
        params.append(day)
        clauses.append(f"(occurred_at AT TIME ZONE 'UTC')::date = ${len(params)}")
    if effective_kind is not None:
        params.append(effective_kind)
        clauses.append(f"kind = ${len(params)}")
    if agent_type is not None:
        params.append(agent_type)
        clauses.append(f"agent_type = ${len(params)}")
    if team_name is not None:
        params.append(team_name)
        clauses.append(f"team_name = ${len(params)}")
    where = " AND ".join(clauses)
    deleted = await conn.fetchval(
        f"WITH del AS (DELETE FROM delivery_report_events WHERE {where} RETURNING 1) SELECT COUNT(*)::int FROM del",
        *params,
    )
    return int(deleted or 0)
