import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { Pencil } from "lucide-react";
import { ApiError, api } from "../lib/api";
import { AlertBanner, Button, InfoTooltip, SettingsRow, settingsControlClass } from "./ui";

interface Props {
  identifiers: ReadonlySet<string>;
  onClear: () => void;
  teams: string[];
  onSaved: (updated: number) => void;
}

export function DeveloperBulkEdit({ identifiers, onClear, teams, onSaved }: Props) {
  const [open, setOpen] = useState(false);
  const count = identifiers.size;

  return (
    <>
      <div className="flex items-center gap-2">
        <Button onClick={() => setOpen(true)} disabled={!count || count > 1000}>
          <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
          {count ? `Edit selected (${count})` : "Edit selected"}
        </Button>
        {count > 0 && (
          <button type="button" onClick={onClear}
            className="rounded px-1 py-1 text-xs text-slate-600 hover:text-indigo-700">
            Clear selection
          </button>
        )}
        <InfoTooltip tooltipKey="bulk_developer_selection" />
      </div>
      {count > 1000 && <p className="text-xs text-amber-700">Select up to 1,000 developers per edit.</p>}
      {open && (
        <EditDialog
          identifiers={[...identifiers]}
          teams={teams}
          onClose={() => setOpen(false)}
          onSaved={(updated) => {
            setOpen(false);
            onSaved(updated);
          }}
        />
      )}
    </>
  );
}

function EditDialog({ identifiers, teams, onClose, onSaved }: {
  identifiers: string[];
  teams: string[];
  onClose: () => void;
  onSaved: (updated: number) => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  const [changeTeam, setChangeTeam] = useState(false);
  const [changeCost, setChangeCost] = useState(false);
  const [costMode, setCostMode] = useState<"auto" | "custom">("auto");
  const [licenseMode, setLicenseMode] = useState<"keep" | "reclaim" | "license">("keep");
  const [team, setTeam] = useState("");
  const [cost, setCost] = useState("");
  const [saving, setSaving] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  useEffect(() => {
    ref.current?.showModal();
  }, []);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSaving(true);
    setErrorMessage(null);
    try {
      const result = await api.bulkUpdateDevelopers({
        identifiers,
        team_name: changeTeam ? team.trim() : undefined,
        monthly_seat_cost: changeCost && costMode === "custom" ? Number(cost) : undefined,
        use_provider_pricing: changeCost && costMode === "auto" ? true : undefined,
        is_licensed: licenseMode === "keep" ? undefined : licenseMode === "license",
      });
      ref.current?.close();
      onSaved(result.updated);
    } catch (err) {
      setErrorMessage(
        err instanceof ApiError
          ? err.message
          : "Could not update the selected seats. Check that they are still in this workspace and try again."
      );
    } finally {
      setSaving(false);
    }
  }

  return (
    <dialog ref={ref} aria-labelledby={`${id}-title`}
      onCancel={(event) => {
        event.preventDefault();
        if (!saving) { ref.current?.close(); onClose(); }
      }}
      className="fixed inset-0 m-auto max-h-[90dvh] w-[calc(100%-2rem)] max-w-lg overflow-y-auto rounded-xl border border-slate-200 bg-white p-5 text-slate-900 shadow-xl backdrop:bg-slate-950/50"
    >
      <form onSubmit={save} className="space-y-4">
        <header>
          <h2 id={`${id}-title`} className="text-base font-semibold">Edit {identifiers.length} selected developers</h2>
          <p className="mt-1 text-xs text-slate-500">Choose the fields to apply to every selected developer.</p>
        </header>
        <div className="divide-y divide-slate-200">
          <SettingsRow label="Update team" htmlFor={`${id}-change-team`} tooltipKey="bulk_developer_team">
            <div className="space-y-2">
              <input type="checkbox" id={`${id}-change-team`} checked={changeTeam}
                onChange={(event) => setChangeTeam(event.target.checked)} className="h-4 w-4 accent-indigo-600" />
              {changeTeam && (
                <input type="text" list={`${id}-teams`} aria-label="Team name" placeholder="Unassigned"
                  maxLength={120} value={team} onChange={(event) => setTeam(event.target.value)}
                  className={settingsControlClass} />
              )}
              <datalist id={`${id}-teams`}>{teams.map((name) => <option key={name} value={name} />)}</datalist>
            </div>
          </SettingsRow>
          <SettingsRow label="Update monthly seat fee (USD)" htmlFor={`${id}-change-cost`} tooltipKey="monthly_seat_fee">
            <div className="space-y-2">
              <input type="checkbox" id={`${id}-change-cost`} checked={changeCost}
                onChange={(event) => setChangeCost(event.target.checked)} className="h-4 w-4 accent-indigo-600" />
              {changeCost && (
                <div className="space-y-2">
                  <select
                    aria-label="Seat fee pricing mode"
                    value={costMode}
                    onChange={(event) => setCostMode(event.target.value === "custom" ? "custom" : "auto")}
                    className={settingsControlClass}
                  >
                    <option value="auto">Use automatic provider pricing</option>
                    <option value="custom">Set custom monthly override (USD)</option>
                  </select>
                  {costMode === "custom" && (
                    <input type="number" aria-label="Monthly seat fee in USD" placeholder="USD" required
                      min={0} max={99999999.99} step={0.01} value={cost}
                      onChange={(event) => setCost(event.target.value)} className={settingsControlClass} />
                  )}
                </div>
              )}
            </div>
          </SettingsRow>
          <SettingsRow label="License status" htmlFor={`${id}-license-mode`} tooltipKey="bulk_developer_license">
            <div className="space-y-1.5">
              <select
                id={`${id}-license-mode`}
                aria-label="License status"
                value={licenseMode}
                onChange={(event) => {
                  const value = event.target.value;
                  setLicenseMode(value === "reclaim" || value === "license" ? value : "keep");
                }}
                className={settingsControlClass}
              >
                <option value="keep">Keep current</option>
                <option value="reclaim">Reclaim licenses</option>
                <option value="license">Mark licensed</option>
              </select>
              {licenseMode === "reclaim" && (
                <p className="text-[11px] text-slate-500">
                  Marks selected seats unlicensed and excludes them from seat utilization and reclaimable spend.
                </p>
              )}
              {licenseMode === "license" && (
                <p className="text-[11px] text-slate-500">
                  Marks selected seats licensed and includes them in seat utilization and monthly seat spend.
                </p>
              )}
            </div>
          </SettingsRow>
        </div>
        {errorMessage && <AlertBanner variant="rose"><span role="alert">{errorMessage}</span></AlertBanner>}
        <footer className="flex justify-end gap-2">
          <Button disabled={saving} onClick={() => { ref.current?.close(); onClose(); }}>Cancel</Button>
          <Button type="submit" variant="primary" disabled={saving || (!changeTeam && !changeCost && licenseMode === "keep")}>
            {saving ? "Saving…" : "Apply changes"}
          </Button>
        </footer>
      </form>
    </dialog>
  );
}
