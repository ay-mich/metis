"""Optional collection names, documentation, and request examples for known routes."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Example:
    method: str
    path: str
    name: str
    description: str
    body: dict | None = None
    accept: str = "application/json"


DEVELOPER = "api-collection@example.com"
ROSTER = "fixtures/roster.csv"


def attributes(**values: str | int) -> list[dict]:
    return [
        {
            "key": key,
            "value": {"stringValue": value} if isinstance(value, str) else {"intValue": str(value)},
        }
        for key, value in values.items()
    ]


CLAUDE_CODE_RESOURCE = {
    "attributes": attributes(**{"service.name": "claude-code", "user.email": DEVELOPER}),
}
LOGS = {
    "resourceLogs": [
        {
            "resource": CLAUDE_CODE_RESOURCE,
            "scopeLogs": [
                {
                    "logRecords": [
                        {
                            "attributes": attributes(
                                **{
                                    "event.name": "claude_code.api_request",
                                    "model": "claude-sonnet-4-20250514",
                                    "input_tokens": 120,
                                    "output_tokens": 35,
                                    "duration_ms": 220,
                                }
                            )
                        }
                    ]
                }
            ],
        }
    ]
}
METRICS = {
    "resourceMetrics": [
        {
            "resource": CLAUDE_CODE_RESOURCE,
            "scopeMetrics": [
                {
                    "metrics": [
                        {
                            "name": "claude_code.session.count",
                            "sum": {
                                "aggregationTemporality": "AGGREGATION_TEMPORALITY_DELTA",
                                "isMonotonic": True,
                                "dataPoints": [{"asInt": "1"}],
                            },
                        }
                    ]
                }
            ],
        }
    ]
}
TRACES = {
    "resourceSpans": [
        {
            "resource": {
                "attributes": attributes(
                    **{
                        "service.name": "openrouter",
                        "user.email": DEVELOPER,
                    }
                )
            },
            "scopeSpans": [
                {
                    "spans": [
                        {
                            "traceId": "EjRWeJCrze8BI0VniavN7w==",
                            "spanId": "EjRWeJCrze8=",
                            "name": "openrouter.generation",
                            "status": {"code": "STATUS_CODE_OK"},
                            "attributes": attributes(
                                **{
                                    "gen_ai.response.model": "anthropic/claude-sonnet-4",
                                    "gen_ai.usage.input_tokens": 120,
                                    "gen_ai.usage.output_tokens": 35,
                                    "duration_ms": 220,
                                }
                            ),
                        }
                    ]
                }
            ],
        }
    ]
}


HEALTH = "Health"
AUTH = "Dashboard Session"
ANALYTICS = "Dashboard Reads"
WRITES = "Workspace Changes"
INGEST = "OTLP Ingest"

GROUPS = {
    HEALTH: [
        Example(
            "GET",
            "/livez",
            "Process Liveness",
            "Check that the API process is responding.",
        ),
        Example(
            "GET",
            "/readyz/ingest",
            "Ingest Readiness",
            "Check whether the ingest path is ready.",
        ),
        Example(
            "GET",
            "/readyz/dashboard",
            "Dashboard Readiness",
            "Check dashboard database connectivity.",
        ),
        Example(
            "GET",
            "/healthz",
            "Combined Health",
            "Check the combined Docker and load balancer health probe.",
        ),
        Example(
            "GET",
            "/api/v1/health",
            "API Health",
            "Read the API version and ingest queue status.",
        ),
        Example(
            "GET",
            "/setup/install.sh",
            "Get Installer Script",
            "Inspect the installer as a text response.",
            accept="text/x-shellscript",
        ),
    ],
    AUTH: [
        Example(
            "GET",
            "/api/v1/auth/status",
            "Auth Status",
            "Check whether dashboard login is required and whether this client has a session.",
        ),
        Example(
            "POST",
            "/api/v1/auth/login",
            "Log In",
            "Set admin_password locally. The client cookie jar retains the metis_session cookie.",
            {"password": "{{admin_password}}"},
        ),
        Example(
            "POST",
            "/api/v1/auth/logout",
            "Log Out",
            "Clear the client dashboard session cookie.",
        ),
    ],
    ANALYTICS: [
        Example(
            "GET",
            "/api/v1/teams",
            "List Teams",
            "List team labels available in the workspace.",
        ),
        Example(
            "GET",
            "/api/v1/seats",
            "Seat Utilization",
            "Inspect seat utilization for the selected period.",
        ),
        Example(
            "GET",
            "/api/v1/spend",
            "Spend and Tokens",
            "Inspect provider spend and token usage.",
        ),
        Example(
            "GET",
            "/api/v1/cache",
            "Cache Efficiency",
            "Inspect cache efficiency across the selected period.",
        ),
        Example(
            "GET",
            "/api/v1/adoption",
            "Adoption",
            "Read adoption grouped by day, week, or month.",
        ),
        Example(
            "GET",
            "/api/v1/deep-insights",
            "Deep Insights",
            "Enable section to fetch a single insights panel.",
        ),
        Example(
            "GET",
            "/api/v1/users/{user_identifier}",
            "Developer Profile",
            "Set user_identifier to a developer from Seat Utilization or import the example roster.",
        ),
        Example(
            "GET",
            "/api/v1/users/{user_identifier}/events",
            "Developer Events",
            "Inspect a developer's API and tool events with search, sorting, and pagination.",
        ),
        Example(
            "GET",
            "/api/v1/setup",
            "Setup Status",
            "Read workspace onboarding and provider setup status.",
        ),
        Example(
            "GET",
            "/api/v1/settings",
            "Workspace Settings",
            "Read the workspace settings.",
        ),
        Example(
            "GET",
            "/api/v1/providers/{agent_id}",
            "Provider Details",
            "Set agent_id to a supported provider ID to see setup instructions and observed signals.",
        ),
        Example(
            "POST",
            "/api/v1/providers/{agent_id}/test",
            "Test Provider Parser",
            "Run the provider's synthetic parser check in memory.",
        ),
        Example(
            "GET",
            "/api/v1/keys",
            "List Ingest Keys",
            "Read key IDs, prefixes, and ingest statistics.",
        ),
        Example(
            "GET",
            "/api/v1/keys/{key_id}",
            "Ingest Key Details",
            "Set key_id to the UUID returned by List Ingest Keys or Create Ingest Key.",
        ),
        Example(
            "GET",
            "/api/v1/changes",
            "Audit Changes",
            "List recorded workspace changes.",
        ),
        Example(
            "POST",
            "/api/v1/exports",
            "Export Report ZIP",
            "Download the report archive. The developer section requires developer_id.",
            {
                "sections": [
                    "seats",
                    "spend",
                    "cache",
                    "adoption",
                    "productivity",
                    "mcp",
                    "reliability",
                    "changes",
                ],
                "days": 30,
                "start_date": None,
                "end_date": None,
                "team": None,
                "agent": None,
                "adoption_interval": "week",
                "developer_id": None,
            },
            "application/zip",
        ),
    ],
    WRITES: [
        Example(
            "POST",
            "/api/v1/seats/import",
            "Import Roster CSV",
            "Upload the synthetic roster as the multipart file field. This imports a test developer.",
        ),
        Example(
            "PATCH",
            "/api/v1/seats/bulk",
            "Bulk Update Seats",
            "Import the test roster first. Supply at least one of team_name or monthly_seat_cost.",
            {
                "identifiers": ["{{user_identifier}}"],
                "team_name": "API Collection",
                "monthly_seat_cost": 25,
            },
        ),
        Example(
            "PATCH",
            "/api/v1/users/{user_identifier}",
            "Update Developer Profile",
            "Import the test roster first or use an existing developer in a disposable workspace.",
            {
                "display_name": "API Collection Developer",
                "team_name": "API Collection",
                "monthly_seat_cost": 25,
                "is_licensed": True,
            },
        ),
        Example(
            "PUT",
            "/api/v1/setup/preferences",
            "Update Setup Preferences",
            "Replace the list of enabled providers in the workspace. Supply at least one provider ID.",
            {"enabled_agents": ["claude_code", "codex"], "onboarding_completed": True},
        ),
        Example(
            "PUT",
            "/api/v1/settings",
            "Update Workspace Settings",
            "Update the provided settings. Use an IANA time zone name.",
            {
                "org_name": None,
                "timezone": "UTC",
                "date_format": "iso",
                "time_format": "24h",
                "display_currency": "USD",
                "week_starts_on": "monday",
                "default_date_range_days": 30,
                "default_dormant_days": 14,
                "cache_hit_target_pct": 75,
                "default_seat_cost_usd": 25,
            },
        ),
        Example(
            "POST",
            "/api/v1/keys",
            "Create Ingest Key",
            "Copy the returned id to key_id and the one-time key to your local ingest_key secret.",
            {"name": "API Collection Test Key", "default_team": "API Collection"},
        ),
        Example(
            "PATCH",
            "/api/v1/keys/{key_id}",
            "Update Ingest Key",
            "Set key_id to the UUID of a test key. Use null for default_team to clear it.",
            {
                "name": "API Collection Test Key Renamed",
                "default_team": "API Collection",
            },
        ),
        Example(
            "DELETE",
            "/api/v1/keys/{key_id}",
            "Revoke Ingest Key",
            "Revoke the test key identified by key_id after you finish ingest testing.",
        ),
    ],
    INGEST: [
        Example(
            "POST",
            "/v1/logs",
            "Send OTLP Logs",
            "Send a synthetic Claude Code request event using ingest_key.",
            LOGS,
        ),
        Example(
            "POST",
            "/v1/metrics",
            "Send OTLP Metrics",
            "Send a synthetic Claude Code delta session counter using ingest_key.",
            METRICS,
        ),
        Example(
            "POST",
            "/v1/traces",
            "Send OTLP Traces",
            "Send a synthetic OpenRouter generation span using ingest_key. Replays can deduplicate.",
            TRACES,
        ),
    ],
}

OPTIONAL_QUERY_EXAMPLES = {
    "team": "API Collection",
    "agent": "claude_code",
    "start_date": "2026-01-01",
    "end_date": "2026-01-31",
    "days": 30,
    "section": "productivity",
    "search": "collection",
    "category": "account",
    "actor": "admin",
}
