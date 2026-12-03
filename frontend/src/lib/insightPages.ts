import { Activity, Blocks, DollarSign, Gauge, HeartPulse, Sparkles, Users } from "lucide-react";

export const INSIGHT_PAGES = [
  {
    id: "adoption", label: "Adoption", icon: Activity,
    description: "Compare daily, weekly, and monthly agent activity and see when usage peaks.",
  },
  {
    id: "seats", label: "Seat Utilization", icon: Users,
    description: "Review licensed seats, team engagement, and individual developer activity.",
  },
  {
    id: "spend", label: "Spend", icon: DollarSign,
    description: "Trace API costs and token usage by model, team, and developer.",
  },
  {
    id: "cache", label: "Cache Efficiency", icon: Gauge,
    description: "See how much prompt caching saves and where cache reuse falls short.",
  },
  {
    id: "productivity", label: "Productivity", icon: Sparkles,
    description: "Explore reported code changes, commits, pull requests, and session depth.",
  },
  {
    id: "reliability", label: "Reliability", icon: HeartPulse,
    description: "Investigate model latency, API errors, rate limits, and client versions.",
  },
  {
    id: "mcp", label: "MCP", icon: Blocks,
    description: "See which MCP servers are used and where agent tools are slow or fail.",
  },
] as const;

export type InsightTab = (typeof INSIGHT_PAGES)[number]["id"];
