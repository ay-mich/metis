import { useId } from "react";
import { Button, SettingsSection } from "./ui";

interface Props {
  visible: boolean;
  onChange: (visible: boolean) => void;
}

export function DemoWorkspacePreference({ visible, onChange }: Props) {
  const descriptionId = useId();

  return (
    <SettingsSection title="Demo Workspace" tooltipKey="demo_workspace_visibility">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="max-w-xl text-xs">
          <p className="font-medium text-slate-800">{visible ? "Acme Corp (Demo)" : "Demo removed"}</p>
          <p id={descriptionId} className="mt-1 text-slate-500">
            {visible
              ? "Explore sample telemetry in a shared, read-only workspace. Removing Demo here hides it from your workspace list in this browser. You can restore it from Profile."
              : "Restore Demo to see Acme Corp in your workspace list again."}
          </p>
        </div>
        <Button variant="secondary" aria-describedby={descriptionId} onClick={() => onChange(!visible)}>
          {visible ? "Remove Demo" : "Restore Demo"}
        </Button>
      </div>
    </SettingsSection>
  );
}
