import { Component, type ReactNode } from "react";
import { AnalyticsError } from "./AnalyticsError";

export class ReportErrorBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    if (this.state.failed) {
      // React.lazy and the browser can cache a failed import for this document.
      return (
        <AnalyticsError retry={() => window.location.reload()}>
          This page could not load. Retry to reload the dashboard.
        </AnalyticsError>
      );
    }
    return this.props.children;
  }
}
