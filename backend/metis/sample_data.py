"""Synthetic fixture vocabulary shared by demo seeding and the load simulator."""

import hashlib

TEAMS = ["Platform", "Core Product", "Data & ML", "Mobile", "Infrastructure", "Security"]
MODELS = [
    ("claude-sonnet-4-20250514", 0.65, 3.0, 15.0, 3.75, 0.30),
    ("claude-opus-4-20250514", 0.20, 15.0, 75.0, 18.75, 1.50),
    ("claude-haiku-4-5-20251001", 0.15, 0.8, 4.0, 1.00, 0.08),
]
TOOLS = ["Read", "Edit", "Bash", "Grep", "Glob", "Write", "MCP:github", "MCP:linear"]


def email_bucket(email: str) -> int:
    return hashlib.sha256(email.encode()).digest()[0]
