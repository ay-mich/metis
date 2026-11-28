export type AgentId =
  | "claude_code"
  | "codex"
  | "gemini_cli"
  | "openrouter"
  | "github_copilot"
  | "opencode"
  | "cursor"
  | "cline";

export interface DashboardSetupInfo {
  badge: string;
  heading: string;
  instructions: string;
  fields: Array<{ label: string; value: string }>;
  footerNote?: string;
}

export interface AgentSnippet {
  id: string;
  title: string;
  filename?: string;
  code: string;
  note?: string;
}

export interface ManagedConfigDownload {
  filename: string;
  mimeType: string;
  macPath: string;
  linuxPath: string;
  windowsPath: string;
  content: string;
}

export interface AgentDefinition {
  id: AgentId;
  name: string;
  provider: string;
  tagline: string;
  surfaces: string;
  protocol: string;
  supportsInstallerScript: boolean;
  getQuickInstallCmd?: (publicUrl: string, token: string) => string;
  getMdmInstallCmd?: (publicUrl: string, token: string) => string;
  getManagedConfig?: (publicUrl: string, token: string) => ManagedConfigDownload;
  getDashboardSetup?: (publicUrl: string, token: string) => DashboardSetupInfo;
  getSnippets: (publicUrl: string, token: string) => AgentSnippet[];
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
    getQuickInstallCmd: (publicUrl, token) =>
      `curl -fsSL ${publicUrl}/setup/install.sh | METIS_KEY="${token}" bash -s -- --agent claude_code`,
    getMdmInstallCmd: (publicUrl, token) =>
      `curl -fsSL ${publicUrl}/setup/install.sh | sudo METIS_KEY="${token}" bash -s -- --agent claude_code --mdm`,
    getManagedConfig: (publicUrl, token) => ({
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
            OTEL_EXPORTER_OTLP_HEADERS: `Authorization=Bearer ${token}`,
            OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE: "delta",
          },
        },
        null,
        2
      ),
    }),
    getSnippets: (publicUrl, token) => [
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
              OTEL_EXPORTER_OTLP_HEADERS: `Authorization=Bearer ${token}`,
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
    protocol: "OTLP Logs + Metrics",
    supportsInstallerScript: true,
    getQuickInstallCmd: (publicUrl, token) =>
      `curl -fsSL ${publicUrl}/setup/install.sh | METIS_KEY="${token}" bash -s -- --agent codex`,
    getMdmInstallCmd: (publicUrl, token) =>
      `curl -fsSL ${publicUrl}/setup/install.sh | sudo METIS_KEY="${token}" bash -s -- --agent codex --mdm`,
    getManagedConfig: (publicUrl, token) => ({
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
headers = { Authorization = "Bearer ${token}" }

[otel.metrics_exporter.otlp-http]
endpoint = "${publicUrl}/v1/metrics"
protocol = "json"
headers = { Authorization = "Bearer ${token}" }
`,
    }),
    getSnippets: (publicUrl, token) => [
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
headers = { Authorization = "Bearer ${token}" }

[otel.metrics_exporter.otlp-http]
endpoint = "${publicUrl}/v1/metrics"
protocol = "json"
headers = { Authorization = "Bearer ${token}" }`,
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
    getQuickInstallCmd: (publicUrl, token) =>
      `curl -fsSL ${publicUrl}/setup/install.sh | METIS_KEY="${token}" bash -s -- --agent gemini`,
    getMdmInstallCmd: (publicUrl, token) =>
      `curl -fsSL ${publicUrl}/setup/install.sh | sudo METIS_KEY="${token}" bash -s -- --agent gemini --mdm`,
    getManagedConfig: (publicUrl, token) => ({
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
              Authorization: `Bearer ${token}`,
            },
            logPrompts: false,
          },
        },
        null,
        2
      ),
    }),
    getSnippets: (publicUrl, token) => [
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
                Authorization: `Bearer ${token}`,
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
    getDashboardSetup: (publicUrl, token) => ({
      badge: "Zero developer setup · OpenRouter Observability",
      heading: "Enable OpenRouter OpenTelemetry Collector",
      instructions:
        "Open openrouter.ai/workspaces/default/observability, click Set up on OpenTelemetry Collector (not Webhook), and enter:",
      fields: [
        { label: "OTLP Endpoint URL (must be publicly reachable HTTPS)", value: `${publicUrl}/v1/traces` },
        {
          label: "Authorization Header",
          value: `Bearer ${token}`,
        },
        {
          label: "Recommended Toggles",
          value: "Enable Cost + Identity + Request context + Privacy Mode",
        },
      ],
      footerNote:
        "OpenRouter pushes traces from its cloud servers, so localhost won't work—use your deployed Metis HTTPS URL (or a tunnel like ngrok / cloudflared for local testing). Click Test Connection before saving.",
    }),
    getSnippets: (publicUrl, token) => [
      {
        id: "openrouter-broadcast",
        title: "OpenRouter Observability → OpenTelemetry Collector",
        code: `Page:             https://openrouter.ai/workspaces/default/observability
Destination:      OpenTelemetry Collector (NOT Webhook)
Endpoint URL:     ${publicUrl}/v1/traces
Header:           Authorization: Bearer ${token}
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
    getQuickInstallCmd: (publicUrl, token) =>
      `curl -fsSL ${publicUrl}/setup/install.sh | METIS_KEY="${token}" bash -s -- --agent github_copilot`,
    getMdmInstallCmd: (publicUrl, token) =>
      `curl -fsSL ${publicUrl}/setup/install.sh | sudo METIS_KEY="${token}" bash -s -- --agent github_copilot --mdm`,
    getManagedConfig: (publicUrl, token) => ({
      filename: "managed-settings.json",
      mimeType: "application/json",
      macPath: "/Library/Application Support/GitHubCopilot/managed-settings.json",
      linuxPath: "/etc/github-copilot/managed-settings.json",
      windowsPath: "C:\\ProgramData\\GitHubCopilot\\managed-settings.json",
      content: JSON.stringify(
        {
          telemetry: {
            otlpEndpoint: publicUrl,
            otlpProtocol: "otlp-http",
            otlpHeaders: { Authorization: `Bearer ${token}` },
            captureContent: false,
            capture: { identity: true },
          },
        },
        null,
        2
      ),
    }),
    getSnippets: (publicUrl, token) => [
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
              authorization: `Bearer ${token}`,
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
    getQuickInstallCmd: (publicUrl, token) =>
      `curl -fsSL ${publicUrl}/setup/install.sh | METIS_KEY="${token}" bash -s -- --agent opencode`,
    getMdmInstallCmd: (publicUrl, token) =>
      `curl -fsSL ${publicUrl}/setup/install.sh | METIS_KEY="${token}" bash -s -- --agent opencode`,
    getManagedConfig: (publicUrl, token) => ({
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
                otlpHeaders: `Authorization=Bearer ${token}`,
                resourceAttributes: "service.name=opencode",
                metricsTemporality: "delta",
                combineReasoningTokens: true,
                disabledTraces: ["all"],
              },
            },
          ],
        },
        null,
        2
      ),
    }),
    getSnippets: (publicUrl, token) => [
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
                  otlpHeaders: `Authorization=Bearer ${token}`,
                  resourceAttributes: "service.name=opencode",
                  metricsTemporality: "delta",
                  combineReasoningTokens: true,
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
    getDashboardSetup: (publicUrl, token) => ({
      badge: "Zero developer setup · Cursor Enterprise Team Settings",
      heading: "Enable Cursor OpenTelemetry Export",
      instructions:
        "In Cursor Admin Dashboard → Team Settings → OpenTelemetry Export, set Protocol to OTLP/HTTP (Protobuf) and paste:",
      fields: [
        { label: "OTLP Logs Endpoint", value: `${publicUrl}/v1/logs` },
        { label: "OTLP Metrics Endpoint", value: `${publicUrl}/v1/metrics` },
        { label: "Authorization Header", value: `Bearer ${token}` },
      ],
      footerNote:
        "Streams cursor.api_request, cursor.tool_call, and cursor.session.count org-wide with zero laptop setup.",
    }),
    getSnippets: (publicUrl, token) => [
      {
        id: "cursor-enterprise",
        title: "Cursor Team Settings → OpenTelemetry Export",
        code: `Logs Endpoint:    ${publicUrl}/v1/logs
Metrics Endpoint: ${publicUrl}/v1/metrics
Protocol:         OTLP / HTTP (Protobuf)
Header:           Authorization: Bearer ${token}`,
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
    getQuickInstallCmd: (publicUrl, token) =>
      `curl -fsSL ${publicUrl}/setup/install.sh | METIS_KEY="${token}" bash -s -- --agent cline`,
    getMdmInstallCmd: (publicUrl, token) =>
      `curl -fsSL ${publicUrl}/setup/install.sh | METIS_KEY="${token}" bash -s -- --agent cline`,
    getManagedConfig: (publicUrl, token) => ({
      filename: "cline-otel.env",
      mimeType: "text/plain",
      macPath: "~/.zshrc (or MDM launchd env)",
      linuxPath: "/etc/profile.d/metis-cline.sh",
      windowsPath: "System Environment Variables",
      content: `export CLINE_OTEL_TELEMETRY_ENABLED=true
export CLINE_OTEL_METRICS_EXPORTER=otlp
export CLINE_OTEL_LOGS_EXPORTER=otlp
export CLINE_OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
export OTEL_EXPORTER_OTLP_ENDPOINT=${publicUrl}
export OTEL_EXPORTER_OTLP_HEADERS="Authorization=Bearer ${token}"
`,
    }),
    getSnippets: (publicUrl, token) => [
      {
        id: "cline-env",
        title: "Cline OTLP Environment Variables",
        code: `export CLINE_OTEL_TELEMETRY_ENABLED=true
export CLINE_OTEL_METRICS_EXPORTER=otlp
export CLINE_OTEL_LOGS_EXPORTER=otlp
export CLINE_OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
export OTEL_EXPORTER_OTLP_ENDPOINT=${publicUrl}
export OTEL_EXPORTER_OTLP_HEADERS="Authorization=Bearer ${token}"`,
        note: "Restart VS Code / JetBrains from the updated shell environment so Cline picks up the OTLP settings.",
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
