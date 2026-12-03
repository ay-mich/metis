from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

import asyncpg
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    model_validator,
)

from metis.ingest.providers import PROVIDER_SPECS

ImportDataset = Literal["billing", "adoption", "delivery"]
MAX_IMPORT_BYTES = 1_048_576

SOURCE_AGENTS = {
    "openai_api": "codex", "codex_workspace": "codex", "copilot_billing": "github_copilot",
    "openrouter": "opencode", "google_cloud": "gemini_cli", "copilot_usage": "github_copilot",
    "gemini_code_assist": "gemini_cli",
}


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


def parse_report_import(dataset: ImportDataset, payload: bytes, org_id: UUID) -> list[dict]:
    records = []
    unique = set()
    today = datetime.now(UTC).date()
    for row in VALIDATORS[dataset].validate_json(payload):
        record = row.model_dump(mode="json")
        record["team_name"] = row.team_name.strip()
        if isinstance(row, DeliveryRow):
            reference = hashlib.sha256(org_id.bytes + row.reference.encode()).hexdigest()
            record.pop("reference")
            record["reference_hash"] = reference
            key = (row.kind, reference)
            dates = [row.occurred_at, row.reviewed_at, row.merged_at, row.closed_at, row.recovered_at]
            future = any(item and item.astimezone(UTC).date() > today for item in dates)
        else:
            record["agent_type"] = SOURCE_AGENTS[row.source]
            record["unit"] = row.unit if isinstance(row, BillingRow) else "count"
            key = (row.day, row.source, record["team_name"], row.measure, record["unit"])
            future = row.day > today
        if key in unique or future:
            raise ValueError("Duplicate keys or future dates in report")
        unique.add(key)
        records.append(record)
    return records


async def store_report_import(conn: asyncpg.Connection, org_id: UUID, dataset: ImportDataset, rows: list[dict]) -> int:
    teams = {r["team_name"] for r in rows if r["team_name"]}
    if teams:
        known = await conn.fetchval(
            "SELECT COUNT(DISTINCT team_name) FROM seats WHERE org_id=$1 AND team_name = ANY($2::text[])",
            org_id, sorted(teams),
        )
        if known != len(teams):
            raise ValueError("Use an existing team name or leave the team empty")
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
