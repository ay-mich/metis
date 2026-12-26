export interface HttpErrorStatusMeta {
  code: string;
  label: string;
  category: string;
  tone: "amber" | "rose" | "slate";
}

export function describeHttpErrorStatus(statusCode: number | null): HttpErrorStatusMeta {
  if (statusCode === null || statusCode === undefined) {
    return {
      code: "Unreported",
      label: "Unreported",
      category: "No status code",
      tone: "slate",
    };
  }
  if (statusCode === 429) {
    return { code: "429", label: "429 · Rate Limit", category: "Rate Limit", tone: "amber" };
  }
  if (statusCode === 529) {
    return { code: "529", label: "529 · Overloaded", category: "Overloaded", tone: "amber" };
  }
  if (statusCode === 401) {
    return { code: "401", label: "401 · Unauthorized", category: "Auth (401/403)", tone: "rose" };
  }
  if (statusCode === 403) {
    return { code: "403", label: "403 · Forbidden", category: "Auth (401/403)", tone: "rose" };
  }
  if (statusCode === 400) {
    return { code: "400", label: "400 · Bad Request", category: "Bad Request", tone: "rose" };
  }
  if (statusCode === 404) {
    return { code: "404", label: "404 · Not Found", category: "Client Error (4xx)", tone: "slate" };
  }
  if (statusCode === 408) {
    return { code: "408", label: "408 · Timeout", category: "Timeout", tone: "amber" };
  }
  if (statusCode === 413) {
    return { code: "413", label: "413 · Payload Too Large", category: "Client Error (4xx)", tone: "rose" };
  }
  if (statusCode >= 500) {
    return { code: String(statusCode), label: `${statusCode} · Server Error`, category: "Server Error (5xx)", tone: "rose" };
  }
  if (statusCode >= 400) {
    return { code: String(statusCode), label: `${statusCode} · Client Error`, category: "Client Error (4xx)", tone: "amber" };
  }
  return { code: String(statusCode), label: String(statusCode), category: "HTTP Status", tone: "slate" };
}
