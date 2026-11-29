import i18n from "i18next";
import { initReactI18next } from "react-i18next";
import type { LocaleOption } from "../lib/api";
import { getAppSettings, subscribeAppSettings } from "../lib/localization";
import enUS from "./en-US.json";
import enAU from "./en-AU.json";
import enGB from "./en-GB.json";

export type ResolvedLocale = "en-US" | "en-AU" | "en-GB";

export function resolveLocale(
  locale: LocaleOption | undefined,
  timezone: string | undefined
): ResolvedLocale {
  if (locale === "en-AU" || locale === "en-GB" || locale === "en-US") {
    return locale;
  }
  const tz = (timezone || "").trim();
  if (
    tz.startsWith("Australia/") ||
    tz === "Pacific/Auckland" ||
    tz === "Pacific/Chatham" ||
    tz === "Antarctica/Macquarie"
  ) {
    return "en-AU";
  }
  if (tz === "Europe/London" || tz === "Europe/Belfast" || tz === "Europe/Dublin") {
    return "en-GB";
  }
  return "en-US";
}

const initialSettings = getAppSettings();
const initialLng = resolveLocale(initialSettings.locale, initialSettings.timezone);

void i18n.use(initReactI18next).init({
  resources: {
    "en-US": { translation: enUS },
    "en-AU": { translation: enAU },
    "en-GB": { translation: enGB },
  },
  lng: initialLng,
  fallbackLng: "en-US",
  interpolation: {
    escapeValue: false,
  },
});

if (typeof document !== "undefined") {
  document.documentElement.lang = initialLng;
}

subscribeAppSettings((next) => {
  const target = resolveLocale(next.locale, next.timezone);
  if (i18n.language !== target) {
    void i18n.changeLanguage(target);
  }
  if (typeof document !== "undefined") {
    document.documentElement.lang = target;
  }
});

const COMMONWEALTH_SPELLING_RULES: ReadonlyArray<[RegExp, string]> = [
  [/\b([Uu])tiliz(ation|e|ed|es|ing)\b/g, "$1tilis$2"],
  [/\b([Oo])rganiz(ation|ations|ational|e|ed|es|ing)\b/g, "$1rganis$2"],
  [/\b([Ll])ocaliz(ation|e|ed|es|ing)\b/g, "$1ocalis$2"],
  [/\b([Oo])ptimiz(ation|ations|e|ed|es|ing)\b/g, "$1ptimis$2"],
  [/\b([Nn])ormaliz(ation|e|ed|es|ing)\b/g, "$1ormalis$2"],
  [/\b([Aa])mortiz(ation|e|ed|es|ing)\b/g, "$1mortis$2"],
  [/\b([Aa])nonymiz(ation|e|ed|es|ing)\b/g, "$1nonymis$2"],
  [/\b([Cc])ategoriz(ation|e|ed|es|ing)\b/g, "$1ategoris$2"],
  [/\b([Ss])ummariz(ation|e|ed|es|ing)\b/g, "$1ummaris$2"],
  [/\b([Pp])rioritiz(ation|e|ed|es|ing)\b/g, "$1rioritis$2"],
  [/\b([Cc])ustomiz(ation|ations|e|ed|es|ing)\b/g, "$1ustomis$2"],
  [/\b([Aa])nalyz(e|ed|es|ing)\b/g, "$1nalys$2"],
  [/\b([Cc])olor(s|ed|ing)?\b/g, "$1olour$2"],
  [/\b([Bb])ehavior(s|al)?\b/g, "$1ehaviour$2"],
];

/**
 * Localize dynamic English copy (tooltips, server-generated insight prose) for
 * en-AU / en-GB while leaving en-US untouched.
 */
export function localizeCopy(text: string, lng?: string): string {
  const activeLng = lng ?? i18n.language;
  if (activeLng !== "en-AU" && activeLng !== "en-GB") {
    return text;
  }
  let out = text;
  for (const [pattern, replacement] of COMMONWEALTH_SPELLING_RULES) {
    out = out.replace(pattern, replacement);
  }
  return out;
}

export default i18n;
