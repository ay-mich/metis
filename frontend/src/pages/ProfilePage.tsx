import { useReportRefresh } from "../lib/useAnalyticsData";
import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Check, CheckCircle2, LogOut, Monitor, Moon, Save, Sun } from "lucide-react";
import { useTranslation } from "react-i18next";
import { AnalyticsError } from "../components/AnalyticsError";
import {
  AlertBanner,
  Button,
  PageHeading,
  SettingsRow,
  SettingsSection,
  settingsControlClass,
} from "../components/ui";
import {
  api,
  formatRelativeTime,
  type AuthUser,
  type UserProfileResponse,
} from "../lib/api";
import { formatDate, formatDateTime, useAppSettings } from "../lib/localization";
import { applyColorScheme, getStoredColorScheme, subscribeColorScheme } from "../lib/theme";

interface Props {
  onLogout: () => void;
  onProfileUpdated?: (user: AuthUser) => void;
  demoPreference?: ReactNode;
}

function getInitials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  if (parts.length === 0) return "U";
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return `${parts[0][0]}${parts[parts.length - 1][0]}`.toUpperCase();
}

export function ProfilePage({ onLogout, onProfileUpdated, demoPreference }: Props) {
  const appSettings = useAppSettings();
  const [profile, setProfile] = useState<UserProfileResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);

  const [displayName, setDisplayName] = useState("");
  const [saving, setSaving] = useState(false);
  const [savedNotice, setSavedNotice] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [signingOutAll, setSigningOutAll] = useState(false);

  const reportRefresh = useReportRefresh();
  const loadRequest = useRef(0);
  const loadedDisplayName = useRef("");
  const load = useCallback(() => {
    const request = ++loadRequest.current;
    setLoading(true);
    setFailed(false);
    api
      .myProfile()
      .then((res) => {
        if (request !== loadRequest.current) return;
        const previousName = loadedDisplayName.current;
        const nextName = res.user?.display_name ?? "";
        loadedDisplayName.current = nextName;
        setProfile(res);
        setDisplayName((value) => value === previousName ? nextName : value);
      })
      .catch(() => { if (request === loadRequest.current) setFailed(true); })
      .finally(() => { if (request === loadRequest.current) setLoading(false); });
  }, []);

  useEffect(() => {
    load();
  }, [load, reportRefresh]);

  const handleSaveName = async (e: FormEvent) => {
    e.preventDefault();
    const cleaned = displayName.trim();
    if (!cleaned) {
      setError("Display name cannot be blank.");
      return;
    }
    setSaving(true);
    setSavedNotice(false);
    setError(null);
    try {
      const updated = await api.updateMyProfile(cleaned);
      ++loadRequest.current;
      const savedName = updated.user?.display_name ?? cleaned;
      loadedDisplayName.current = savedName;
      setLoading(false);
      setFailed(false);
      setProfile(updated);
      setDisplayName(savedName);
      if (updated.user) {
        onProfileUpdated?.({
          id: updated.user.id,
          email: updated.user.email,
          display_name: updated.user.display_name,
        });
      }
      setSavedNotice(true);
      window.setTimeout(() => setSavedNotice(false), 2500);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not update display name.");
    } finally {
      setSaving(false);
    }
  };

  const handleSignOutAll = async () => {
    setSigningOutAll(true);
    setError(null);
    try {
      await api.logoutAll();
      onLogout();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not sign out of all sessions.");
      setSigningOutAll(false);
    }
  };

  if (failed) {
    return <AnalyticsError retry={load}>Could not load your profile.</AnalyticsError>;
  }

  if (!profile) {
    return <div className="p-8 text-sm text-slate-500" role="status">{loading ? "Loading profile…" : "Profile unavailable."}</div>;
  }

  const user = profile.user;
  const headingName =
    user?.display_name || (profile.role === "admin" ? "Administrator" : "Viewer");
  const canSignOut = profile.auth_mode !== "none";

  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <PageHeading
        title="Profile"
        description="Manage your account details, appearance preferences, workspace memberships, and active sessions."
      />

      {error && (
        <AlertBanner variant="rose">
          <span role="alert">{error}</span>
        </AlertBanner>
      )}

      {/* Identity Summary Card */}
      <section className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
        <div className="flex min-w-0 items-center gap-4">
          <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-full bg-indigo-600 text-sm font-semibold text-white">
            {getInitials(headingName)}
          </div>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="truncate text-base font-semibold text-slate-900">{headingName}</h2>
              <span className="inline-flex items-center rounded-full border border-indigo-200 bg-indigo-50 px-2 py-0.5 text-[11px] font-medium capitalize text-indigo-700">
                {profile.role}
              </span>
              <span className="inline-flex items-center rounded-full border border-slate-200 bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-700">
                {profile.auth_provider_name}
              </span>
            </div>
            {user?.email && (
              <div className="mt-0.5 flex items-center gap-1.5 text-xs text-slate-500">
                <span className="truncate">{user.email}</span>
                {user.email_verified && (
                  <span className="inline-flex items-center gap-0.5 text-emerald-700">
                    <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                    Verified
                  </span>
                )}
              </div>
            )}
          </div>
        </div>

        {canSignOut && (
          <Button onClick={onLogout}>
            <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
            Sign out
          </Button>
        )}
      </section>

      {/* Account Details */}
      <SettingsSection title="Account Details" tooltipKey="profile_account">
        {user ? (
          <form onSubmit={handleSaveName} className="divide-y divide-slate-200">
            <SettingsRow label="Display Name" htmlFor="profile-display-name">
              <div className="flex flex-wrap items-center gap-2">
                <input
                  id="profile-display-name"
                  type="text"
                  value={displayName}
                  maxLength={120}
                  required
                  onChange={(e) => {
                    setDisplayName(e.target.value);
                    setSavedNotice(false);
                  }}
                  className={`${settingsControlClass} max-w-sm`}
                />
                <Button variant="primary" type="submit" disabled={saving}>
                  {savedNotice ? (
                    <Check className="h-3.5 w-3.5" aria-hidden="true" />
                  ) : (
                    <Save className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                  {saving ? "Saving…" : savedNotice ? "Saved" : "Save"}
                </Button>
              </div>
            </SettingsRow>
            <div className="grid gap-1 py-3 text-xs sm:grid-cols-[minmax(10rem,1fr)_minmax(0,1.5fr)] sm:gap-5">
              <div className="font-medium text-slate-700">Email</div>
              <div className="text-slate-900">{user.email}</div>
            </div>
            <div className="grid gap-1 py-3 text-xs sm:grid-cols-[minmax(10rem,1fr)_minmax(0,1.5fr)] sm:gap-5">
              <div className="font-medium text-slate-700">Sign-In Method</div>
              <div className="text-slate-900">{profile.auth_provider_name}</div>
            </div>
            <div className="grid gap-1 py-3 text-xs sm:grid-cols-[minmax(10rem,1fr)_minmax(0,1.5fr)] sm:gap-5">
              <div className="font-medium text-slate-700">Account Created</div>
              <div className="tabular-nums text-slate-900">
                {user.created_at
                  ? `${formatDateTime(user.created_at, appSettings)} (${formatRelativeTime(user.created_at)})`
                  : "—"}
              </div>
            </div>
            <div className="grid gap-1 pt-3 text-xs sm:grid-cols-[minmax(10rem,1fr)_minmax(0,1.5fr)] sm:gap-5">
              <div className="font-medium text-slate-700">Last Sign-In</div>
              <div className="tabular-nums text-slate-900">
                {user.last_login_at
                  ? `${formatDateTime(user.last_login_at, appSettings)} (${formatRelativeTime(user.last_login_at)})`
                  : "—"}
              </div>
            </div>
          </form>
        ) : (
          <dl className="divide-y divide-slate-200 text-xs">
            <div className="grid gap-1 pb-3 sm:grid-cols-[minmax(10rem,1fr)_minmax(0,1.5fr)] sm:gap-5">
              <dt className="font-medium text-slate-700">Role</dt>
              <dd className="capitalize text-slate-900">{profile.role}</dd>
            </div>
            <div className="grid gap-1 py-3 sm:grid-cols-[minmax(10rem,1fr)_minmax(0,1.5fr)] sm:gap-5">
              <dt className="font-medium text-slate-700">Sign-In Method</dt>
              <dd className="text-slate-900">{profile.auth_provider_name}</dd>
            </div>
            <div className="grid gap-1 pt-3 sm:grid-cols-[minmax(10rem,1fr)_minmax(0,1.5fr)] sm:gap-5">
              <dt className="font-medium text-slate-700">Authentication Mode</dt>
              <dd className="font-mono text-slate-900">{profile.auth_mode}</dd>
            </div>
          </dl>
        )}
      </SettingsSection>

      <AppearanceSettings />

      {/* Workspace Memberships */}
      {profile.workspaces.length > 0 && (
        <SettingsSection title="Workspace Memberships" tooltipKey="profile_workspaces">
          <div className="divide-y divide-slate-200 text-xs">
            {profile.workspaces.map((ws) => (
              <div
                key={ws.id}
                className="flex flex-wrap items-center justify-between gap-2 py-2.5 first:pt-0 last:pb-0"
              >
                <div>
                  <div className="font-medium text-slate-900">{ws.name}</div>
                  <div className="font-mono text-[11px] text-slate-500">{ws.slug}</div>
                </div>
                <div className="flex items-center gap-3">
                  <span className="inline-flex rounded-full border border-slate-200 bg-slate-100 px-2 py-0.5 text-[11px] font-medium capitalize text-slate-700">
                    {ws.role}
                  </span>
                  {ws.joined_at && (
                    <span className="tabular-nums text-[11px] text-slate-500">
                      Joined {formatDate(ws.joined_at, appSettings)}
                    </span>
                  )}
                </div>
              </div>
            ))}
          </div>
        </SettingsSection>
      )}

      {demoPreference}

      {/* Sessions & Security */}
      <SettingsSection title="Sessions & Security" tooltipKey="profile_sessions">
        <dl className="divide-y divide-slate-200 text-xs">
          <div className="grid gap-1 pb-3 sm:grid-cols-[minmax(10rem,1fr)_minmax(0,1.5fr)] sm:gap-5">
            <dt className="font-medium text-slate-700">Active Sessions</dt>
            <dd className="tabular-nums text-slate-900">
              {profile.session.active_sessions > 0
                ? `${profile.session.active_sessions} active ${profile.session.active_sessions === 1 ? "session" : "sessions"}`
                : "Current browser"}
            </dd>
          </div>
          {profile.session.expires_at && (
            <div className="grid gap-1 py-3 sm:grid-cols-[minmax(10rem,1fr)_minmax(0,1.5fr)] sm:gap-5">
              <dt className="font-medium text-slate-700">Current Session Expires</dt>
              <dd className="tabular-nums text-slate-900">
                {formatDateTime(profile.session.expires_at, appSettings)}
              </dd>
            </div>
          )}
          {canSignOut && (
            <div className="flex flex-wrap items-center justify-between gap-3 pt-3">
              <p className="text-xs text-slate-500">
                Sign out of this browser or revoke all active sessions across devices.
              </p>
              <div className="flex flex-wrap items-center gap-2">
                <Button onClick={onLogout}>
                  <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
                  Sign out
                </Button>
                <Button onClick={handleSignOutAll} disabled={signingOutAll}>
                  {signingOutAll ? "Signing out…" : "Sign out all sessions"}
                </Button>
              </div>
            </div>
          )}
        </dl>
      </SettingsSection>
    </div>
  );
}

function AppearanceSettings() {
  const { t } = useTranslation();
  const [theme, setTheme] = useState(getStoredColorScheme);
  useEffect(() => subscribeColorScheme(() => setTheme(getStoredColorScheme())), []);
  return (
    <SettingsSection
      title={t("settings.appearance")}
      tooltipKey="theme_toggle"
      description={t("settings.appearanceDescription")}
    >
      <div className="flex flex-wrap gap-2" role="group" aria-label={t("settings.colorTheme")}>
        {([
          { value: null, label: "System", icon: Monitor },
          { value: "light", label: "Light", icon: Sun },
          { value: "dark", label: "Dark", icon: Moon },
        ] as const).map(({ value, label, icon: Icon }) => (
          <Button
            key={label}
            aria-pressed={theme === value}
            variant={theme === value ? "primary" : "secondary"}
            onClick={() => applyColorScheme(value)}
          >
            <Icon className="h-3.5 w-3.5" aria-hidden="true" /> {label}
          </Button>
        ))}
      </div>
    </SettingsSection>
  );
}
