export type AgentId =
  | "claude_code"
  | "codex"
  | "gemini_cli"
  | "openrouter"
  | "github_copilot"
  | "opencode"
  | "cursor"
  | "cline";

interface DashboardSetupInfo {
  badge: string;
  heading: string;
  instructions: string;
  fields: Array<{ label: string; value: string }>;
  footerNote?: string;
}

interface AgentSnippet {
  id: string;
  title: string;
  filename?: string;
  code: string;
  note?: string;
}

interface ManagedConfigDownload {
  filename: string;
  mimeType: string;
  macPath: string;
  linuxPath: string;
  windowsPath: string;
  content: string;
}

const INGEST_KEY_PLACEHOLDER = "<YOUR_METIS_INGEST_KEY>";

export interface AgentDefinition {
  id: AgentId;
  name: string;
  provider: string;
  tagline: string;
  surfaces: string;
  protocol: string;
  supportsInstallerScript: boolean;
  getManagedConfig?: (publicUrl: string) => ManagedConfigDownload;
  getDashboardSetup?: (publicUrl: string) => DashboardSetupInfo;
  getSnippets: (publicUrl: string) => AgentSnippet[];
}

export const AGENT_CATALOG: AgentDefinition[] = [
  {
    id: "claude_code",
    name: "Claude Code",
    provider: "Anthropic",
    tagline: "Terminal CLI & Claude Desktop with native OTLP logs and metrics.",
    surfaces: "CLI & Desktop",
    protocol: "OTLP Logs + Metrics",
    supportsInstallerScript: true,
    getManagedConfig: (publicUrl) => ({
      filename: "managed-settings.json",
      mimeType: "application/json",
      macPath: "/Library/Application Support/ClaudeCode/managed-settings.json",
      linuxPath: "/etc/claude-code/managed-settings.json",
      windowsPath: "C:\\ProgramData\\ClaudeCode\\managed-settings.json",
      content: JSON.stringify(
        {
          env: {
            CLAUDE_CODE_ENABLE_TELEMETRY: "1",
            OTEL_METRICS_EXPORTER: "otlp",
            OTEL_LOGS_EXPORTER: "otlp",
            OTEL_EXPORTER_OTLP_PROTOCOL: "http/protobuf",
            OTEL_EXPORTER_OTLP_ENDPOINT: publicUrl,
            OTEL_EXPORTER_OTLP_HEADERS: `Authorization=Bearer ${INGEST_KEY_PLACEHOLDER}`,
            OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE: "delta",
          },
        },
        null,
        2
      ),
    }),
    getSnippets: (publicUrl) => [
      {
        id: "claude-mdm",
        title: "CLI + Desktop (~/.claude/settings.json)",
        filename: "~/.claude/settings.json",
        code: JSON.stringify(
          {
            env: {
              CLAUDE_CODE_ENABLE_TELEMETRY: "1",
              OTEL_METRICS_EXPORTER: "otlp",
              OTEL_LOGS_EXPORTER: "otlp",
              OTEL_EXPORTER_OTLP_PROTOCOL: "http/protobuf",
              OTEL_EXPORTER_OTLP_ENDPOINT: publicUrl,
              OTEL_EXPORTER_OTLP_HEADERS: `Authorization=Bearer ${INGEST_KEY_PLACEHOLDER}`,
              OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE: "delta",
            },
          },
          null,
          2
        ),
        note: "Applies to both Claude Code CLI and Claude Desktop. For home testing via OpenRouter, also set ANTHROPIC_BASE_URL=https://openrouter.ai/api and ANTHROPIC_AUTH_TOKEN=<openrouter_key>.",
      },
    ],
  },
  {
    id: "codex",
    name: "OpenAI Codex",
    provider: "OpenAI",
    tagline: "Codex CLI & ChatGPT Desktop local Codex runs via ~/.codex/config.toml.",
    surfaces: "CLI & Desktop Codex",
    protocol: "OTLP Logs + Metrics + Trace Timing",
    supportsInstallerScript: true,
    getManagedConfig: (publicUrl) => ({
      filename: "config.toml",
      mimeType: "text/plain",
      macPath: "/etc/codex/config.toml",
      linuxPath: "/etc/codex/config.toml",
      windowsPath: "C:\\ProgramData\\Codex\\config.toml",
      content: `[otel]
environment = "production"
log_user_prompt = false

[otel.exporter.otlp-http]
endpoint = "${publicUrl}/v1/logs"
protocol = "json"
headers = { Authorization = "Bearer ${INGEST_KEY_PLACEHOLDER}" }

[otel.metrics_exporter.otlp-http]
endpoint = "${publicUrl}/v1/metrics"
protocol = "json"
headers = { Authorization = "Bearer ${INGEST_KEY_PLACEHOLDER}" }

[otel.trace_exporter.otlp-http]
endpoint = "${publicUrl}/v1/traces"
protocol = "json"
headers = { Authorization = "Bearer ${INGEST_KEY_PLACEHOLDER}", "X-Metis-Codex-Timing" = "1" }
`,
    }),
    getSnippets: (publicUrl) => [
      {
        id: "codex-toml",
        title: "Codex Config (~/.codex/config.toml)",
        filename: "~/.codex/config.toml",
        code: `[otel]
environment = "production"
log_user_prompt = false

[otel.exporter.otlp-http]
endpoint = "${publicUrl}/v1/logs"
protocol = "json"
headers = { Authorization = "Bearer ${INGEST_KEY_PLACEHOLDER}" }

[otel.metrics_exporter.otlp-http]
endpoint = "${publicUrl}/v1/metrics"
protocol = "json"
headers = { Authorization = "Bearer ${INGEST_KEY_PLACEHOLDER}" }

[otel.trace_exporter.otlp-http]
endpoint = "${publicUrl}/v1/traces"
protocol = "json"
headers = { Authorization = "Bearer ${INGEST_KEY_PLACEHOLDER}", "X-Metis-Codex-Timing" = "1" }`,
        note: "Applies to both Codex CLI and local Codex runs in the ChatGPT Desktop app.",
      },
    ],
  },
  {
    id: "gemini_cli",
    name: "Gemini / Antigravity (AGY)",
    provider: "Google",
    tagline:
      "Google Antigravity (AGY CLI, App & IDE) via global hooks, plus legacy Gemini CLI OTLP.",
    surfaces: "AGY CLI, App & IDE",
    protocol: "AGY Hooks + OTLP",
    supportsInstallerScript: true,
    getManagedConfig: (publicUrl) => ({
      filename: "settings.json",
      mimeType: "application/json",
      macPath: "/Library/Application Support/GeminiCli/settings.json",
      linuxPath: "/etc/gemini-cli/settings.json",
      windowsPath: "C:\\ProgramData\\gemini-cli\\settings.json",
      content: JSON.stringify(
        {
          telemetry: {
            enabled: true,
            target: "local",
            otlpEndpoint: publicUrl,
            otlpProtocol: "http",
            otlpHeaders: {
              Authorization: `Bearer ${INGEST_KEY_PLACEHOLDER}`,
            },
            logPrompts: false,
          },
        },
        null,
        2
      ),
    }),
    getSnippets: (publicUrl) => [
      {
        id: "gemini-settings",
        title: "Single-File Config (~/.gemini/settings.json)",
        filename: "~/.gemini/settings.json",
        code: JSON.stringify(
          {
            telemetry: {
              enabled: true,
              target: "local",
              otlpEndpoint: publicUrl,
              otlpProtocol: "http",
              otlpHeaders: {
                Authorization: `Bearer ${INGEST_KEY_PLACEHOLDER}`,
              },
              logPrompts: false,
            },
          },
          null,
          2
        ),
        note: "No separate environment variables required—otlpHeaders lives directly inside settings.json. Google OAuth login automatically attaches user.email.",
      },
    ],
  },
  {
    id: "openrouter",
    name: "OpenRouter Broadcast",
    provider: "OpenRouter",
    tagline: "Server-side OTLP traces pushed directly from OpenRouter—0 developer setup.",
    surfaces: "Any Client / API",
    protocol: "OTLP Traces (/v1/traces)",
    supportsInstallerScript: false,
    getDashboardSetup: (publicUrl) => ({
      badge: "Zero developer setup · OpenRouter Observability",
      heading: "Enable OpenRouter OpenTelemetry Collector",
      instructions:
        "Open openrouter.ai/workspaces/default/observability, click Set up on OpenTelemetry Collector (not Webhook), and enter:",
      fields: [
        { label: "OTLP Endpoint URL (must be publicly reachable HTTPS)", value: `${publicUrl}/v1/traces` },
        {
          label: "Authorization Header",
          value: `Bearer ${INGEST_KEY_PLACEHOLDER}`,
        },
        {
          label: "Recommended Toggles",
          value: "Enable Cost + Identity + Request context + Privacy Mode",
        },
      ],
      footerNote:
        "OpenRouter pushes traces from its cloud servers, so localhost won't work—use your deployed Metis HTTPS URL (or a tunnel like ngrok / cloudflared for local testing). Click Test Connection before saving.",
    }),
    getSnippets: (publicUrl) => [
      {
        id: "openrouter-broadcast",
        title: "OpenRouter Observability → OpenTelemetry Collector",
        code: `Page:             https://openrouter.ai/workspaces/default/observability
Destination:      OpenTelemetry Collector (NOT Webhook)
Endpoint URL:     ${publicUrl}/v1/traces
Header:           Authorization: Bearer ${INGEST_KEY_PLACEHOLDER}
Metadata toggles: Cost = ON, Identity = ON, Request context = ON
Privacy Mode:     ON (Metis also strips prompts & completions server-side)`,
        note: "Requires a publicly reachable HTTPS URL (for local testing, expose port 8000 with cloudflared or ngrok).",
      },
    ],
  },
  {
    id: "github_copilot",
    name: "VS Code (GitHub Copilot)",
    provider: "GitHub / Microsoft",
    tagline: "Native VS Code Copilot Chat & Agent OTLP/HTTP telemetry with enterprise MDM support.",
    surfaces: "VS Code IDE",
    protocol: "OTLP Traces + Metrics",
    supportsInstallerScript: true,
    getManagedConfig: (publicUrl) => ({
      filename: "managed-settings.json",
      mimeType: "application/json",
      macPath: "/Library/Application Support/GitHubCopilot/managed-settings.json",
      linuxPath: "/etc/github-copilot/managed-settings.json",
      windowsPath: "%ProgramFiles%\\GitHubCopilot\\managed-settings.json",
      content: JSON.stringify(
        {
          telemetry: {
            enabled: true,
            endpoint: publicUrl,
            protocol: "http/protobuf",
            headers: { Authorization: `Bearer ${INGEST_KEY_PLACEHOLDER}` },
            captureContent: false,
            capture: { identity: true },
          },
        },
        null,
        2
      ),
    }),
    getSnippets: (publicUrl) => [
      {
        id: "copilot-settings",
        title: "VS Code User settings.json",
        filename: "settings.json",
        code: JSON.stringify(
          {
            "github.copilot.chat.otel.enabled": true,
            "github.copilot.chat.otel.exporterType": "otlp-http",
            "github.copilot.chat.otel.protocol": "http/protobuf",
            "github.copilot.chat.otel.otlpEndpoint": publicUrl,
            "github.copilot.chat.otel.headers": {
              authorization: `Bearer ${INGEST_KEY_PLACEHOLDER}`,
            },
            "github.copilot.chat.otel.serviceName": "copilot-chat",
            "github.copilot.chat.otel.captureContent": false,
          },
          null,
          2
        ),
        note: "Reload your VS Code window (Cmd+Shift+P → Developer: Reload Window) after installing so Copilot Chat initializes the OTLP exporter.",
      },
    ],
  },
  {
    id: "opencode",
    name: "OpenCode",
    provider: "OpenCode",
    tagline: "Open-source terminal coding agent via OpenTelemetry plugin and OTLP/HTTP.",
    surfaces: "Terminal CLI",
    protocol: "OTLP Logs + Metrics",
    supportsInstallerScript: true,
    getManagedConfig: (publicUrl) => ({
      filename: "opencode.json",
      mimeType: "application/json",
      macPath: "~/.config/opencode/opencode.json",
      linuxPath: "~/.config/opencode/opencode.json",
      windowsPath: "%USERPROFILE%\\.config\\opencode\\opencode.json",
      content: JSON.stringify(
        {
          $schema: "https://opencode.ai/config.json",
          plugins: [
            {
              package: "@devtheops/opencode-plugin-otel",
              options: {
                enabled: true,
                endpoint: publicUrl,
                protocol: "http/protobuf",
                otlpHeaders: `Authorization=Bearer ${INGEST_KEY_PLACEHOLDER}`,
                resourceAttributes: "service.name=opencode",
                metricsTemporality: "delta",
                metricsInterval: 15000,
                combineReasoningTokens: false,
                disabledTraces: ["all"],
              },
            },
          ],
        },
        null,
        2
      ),
    }),
    getSnippets: (publicUrl) => [
      {
        id: "opencode-json",
        title: "~/.config/opencode/opencode.json (OpenCode V2 inline options)",
        code: JSON.stringify(
          {
            plugins: [
              {
                package: "@devtheops/opencode-plugin-otel",
                options: {
                  enabled: true,
                  endpoint: publicUrl,
                  protocol: "http/protobuf",
                  otlpHeaders: `Authorization=Bearer ${INGEST_KEY_PLACEHOLDER}`,
                  resourceAttributes: "service.name=opencode",
                  metricsTemporality: "delta",
                  metricsInterval: 15000,
                  combineReasoningTokens: false,
                  disabledTraces: ["all"],
                },
              },
            ],
          },
          null,
          2
        ),
        note: "OpenCode V2 reads inline plugin options directly—no shell env vars needed (works even with OpenCode's background service).",
      },
    ],
  },
  {
    id: "cursor",
    name: "Cursor",
    provider: "Cursor",
    tagline: "Cursor Enterprise native OTLP/HTTP export configured once in Team Settings.",
    surfaces: "Cursor IDE",
    protocol: "OTLP Logs + Metrics",
    supportsInstallerScript: false,
    getDashboardSetup: (publicUrl) => ({
      badge: "Zero developer setup · Cursor Enterprise Team Settings",
      heading: "Enable Cursor OpenTelemetry Export",
      instructions:
        "In Cursor Admin Dashboard → Team Settings → OpenTelemetry Export, set Protocol to OTLP/HTTP (Protobuf) and paste:",
      fields: [
        { label: "OTLP Logs Endpoint", value: `${publicUrl}/v1/logs` },
        { label: "OTLP Metrics Endpoint", value: `${publicUrl}/v1/metrics` },
        { label: "Authorization Header", value: `Bearer ${INGEST_KEY_PLACEHOLDER}` },
      ],
      footerNote:
        "Streams cursor.api_request, cursor.tool_call, and cursor.session.count org-wide with zero laptop setup.",
    }),
    getSnippets: (publicUrl) => [
      {
        id: "cursor-enterprise",
        title: "Cursor Team Settings → OpenTelemetry Export",
        code: `Logs Endpoint:    ${publicUrl}/v1/logs
Metrics Endpoint: ${publicUrl}/v1/metrics
Protocol:         OTLP / HTTP (Protobuf)
Header:           Authorization: Bearer ${INGEST_KEY_PLACEHOLDER}`,
        note: "Requires Cursor Enterprise for native org-wide OTLP export.",
      },
    ],
  },
  {
    id: "cline",
    name: "Cline",
    provider: "Cline",
    tagline: "Native built-in OpenTelemetry OTLP/HTTP export for VS Code, JetBrains & CLI.",
    surfaces: "VS Code / JetBrains / CLI",
    protocol: "OTLP Logs + Metrics",
    supportsInstallerScript: true,
    getManagedConfig: (publicUrl) => ({
      filename: "cline-otel.env",
      mimeType: "text/plain",
      macPath: "Cline launcher environment",
      linuxPath: "Cline launcher environment",
      windowsPath: "Cline launcher environment",
      content: `export CLINE_OTEL_TELEMETRY_ENABLED=true
export CLINE_OTEL_METRICS_EXPORTER=otlp
export CLINE_OTEL_LOGS_EXPORTER=otlp
export CLINE_OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
export CLINE_OTEL_EXPORTER_OTLP_ENDPOINT=${publicUrl}
export CLINE_OTEL_EXPORTER_OTLP_HEADERS="Authorization=Bearer ${INGEST_KEY_PLACEHOLDER}"
`,
    }),
    getSnippets: (publicUrl) => [
      {
        id: "cline-env",
        title: "Cline OTLP Environment Variables",
        code: `export CLINE_OTEL_TELEMETRY_ENABLED=true
export CLINE_OTEL_METRICS_EXPORTER=otlp
export CLINE_OTEL_LOGS_EXPORTER=otlp
export CLINE_OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
export CLINE_OTEL_EXPORTER_OTLP_ENDPOINT=${publicUrl}
export CLINE_OTEL_EXPORTER_OTLP_HEADERS="Authorization=Bearer ${INGEST_KEY_PLACEHOLDER}"`,
        note: "Set these variables in the process that launches Cline or its editor. With the installer, run metis-cline for CLI or metis-cline code after fully quitting VS Code.",
      },
    ],
  },
];

export const AGENT_BY_ID: Record<AgentId, AgentDefinition> = AGENT_CATALOG.reduce(
  (acc, item) => {
    acc[item.id] = item;
    return acc;
  },
  {} as Record<AgentId, AgentDefinition>
);

export function isAgentId(val: string): val is AgentId {
  return val in AGENT_BY_ID;
}

export function getAgentLabel(val: string): string {
  return isAgentId(val) ? AGENT_BY_ID[val].name : val;
}
