# Metis — Non-OTLP Enterprise Integrations & Governance Roadmap

This document captures high-value **non-OTLP** integrations and governance capabilities planned for Metis beyond native OpenTelemetry ingestion. All non-OTLP integrations follow Metis's **privacy-first metadata default**: **no prompts, assistant responses, source code, or raw secrets are stored** (with any future content features strictly gated behind workspace opt-in).

---

## 1. Vendor Admin & Billing APIs (True Spend & License Reconciliation)

OTLP telemetry estimates API-equivalent spend and discovers active users, but enterprise buyers also need **exact invoiced spend** and **authoritative license counts** without manual CSV uploads.

- **Anthropic Admin API** (`api.anthropic.com/v1/organizations/*`)
  - Auto-sync organization members, Team/Enterprise seat assignments, and workspace groupings.
  - Reconcile actual billed usage/invoices against OTLP-estimated spend (handles Enterprise volume discounts and pooled credits).
- **OpenAI Organization Usage & Costs API** (`/v1/organization/costs`, `/v1/organization/usage/*`)
  - Pull authoritative daily USD line items by project, model, and API key for Codex & API usage.
- **GitHub Copilot Organization Metrics & Seat Management API** (`/orgs/{org}/copilot/billing/seats`, `/copilot/metrics`)
  - Sync licensed Copilot seats, last-activity dates, IDE editor versions, and inline completion acceptance rates (which OTLP chat traces alone don't capture).
- **Cursor Admin API**
  - Pull licensed seat roster, daily active users, and tab-autocomplete vs. Composer/Agent usage splits.
- **OpenRouter Management / Activity API**
  - Pull workspace credit balance, per-key spend limits, and exact BYOK vs. pooled credit billing.

---

## 2. Identity & Directory Sync (SCIM / HRIS)

Eliminates manual CSV roster maintenance and ensures dormant-seat reclamation stays accurate as people join, move teams, or leave.

- **Okta / Microsoft Entra ID / Google Workspace (SCIM 2.0 & Directory APIs)**
  - Auto-sync employee email, display name, department/team, manager hierarchy, and active/terminated status.
  - **Offboarding License Alerts**: Automatically flag licensed AI coding seats still assigned to deactivated/departed employees on Day 1.
  - **Role & Seniority Cohorts** *(optional, anonymized)*: Compare adoption across IC levels, frontend/backend/infra orgs, or regions without exposing PII.

---

## 3. Code Host Metadata (GitHub / GitLab / Bitbucket — Zero Source Code)

Answers the #1 executive question: *"Are AI coding agents actually speeding up delivery?"* — using **metadata only** (never reading diffs or source files).

- **PR Throughput & Cycle Time Correlation**
  - Pull PR created/merged timestamps, review turnaround time, PR size (additions/deletions count only), and revert rates per team.
  - Correlate team AI adoption maturity (Power vs. Casual cohorts) with PR cycle time and merge velocity.
- **CI / Build Failure & Rework Signals**
  - Track first-pass CI pass rates and post-merge hotfix rates alongside AI usage intensity.

---

## 4. Automated Governance, Alerts & Executive Digests

Turns Metis from a dashboard you remember to open into an automated FinOps & adoption assistant.

- **Weekly Executive Digest (Slack / Microsoft Teams / Email)**
  - Automated Monday summary: WAU trend, 7-day spend vs. prior week, prompt cache savings, top dormant seats to reclaim, and biggest spend movers.
- **Budget Caps & Spend-Spike Anomaly Alerts**
  - Per-team and per-org monthly spend thresholds (e.g., 75%, 90%, 100%) with Slack/webhook notifications.
  - Real-time anomaly alerts when a developer or team burns >3× their 14-day rolling daily average (catches runaway agent loops fast!).
- **Dormant Seat Reclamation Workflows**
  - One-click or scheduled Slack nudge to dormant users (*"Still using your Claude Code license?"*) before IT revokes and reassigns the seat.

---

## 5. Fleet Telemetry Health & MDM Verification

Essential for 120–2,000+ engineer rollouts where IT needs to know telemetry is actually working across laptops.

- **Expected vs. Reporting Coverage**: Compare licensed roster size against machines actively emitting OTLP heartbeats to spot broken MDM profiles or outdated agent versions.
- **Client Version Drift**: Flag developers running outdated CLI/IDE versions missing prompt caching or security fixes.

---

## 6. FinOps, BI & Data Warehouse Exports

- **Scheduled Parquet / CSV / BigQuery / Snowflake / S3 Exports** of daily rollups for enterprise finance and data teams.
- **FOCUS (FinOps Open Cost and Usage Specification)** export format so AI coding spend slots directly into existing cloud FinOps dashboards.
- **Custom Outbound Webhooks** for audit log events (`audit_logs`) and budget alerts (SIEM integration: Splunk, Datadog, Panther).
