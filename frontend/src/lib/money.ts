import type { AppSettings, DisplayExchangeRate } from "./api";

type Currency = "USD" | "AUD";
type CurrencyPreferences = Pick<AppSettings, "timezone" | "display_currency">;

let requestedCurrency: Currency = "USD";
let exchangeRate: DisplayExchangeRate | null = null;

export function resolveCurrency(settings: CurrencyPreferences): Currency {
  if (settings.display_currency === "USD" || settings.display_currency === "AUD") {
    return settings.display_currency;
  }
  return settings.timezone.startsWith("Australia/") ? "AUD" : "USD";
}

export function setDisplayCurrency(settings: CurrencyPreferences, quote: DisplayExchangeRate | null): void {
  requestedCurrency = resolveCurrency(settings);
  exchangeRate = quote && Number.isFinite(quote.aud_per_usd) && quote.aud_per_usd > 0 ? quote : null;
}

export function getMoneyDisplay(): { currency: Currency; quote: DisplayExchangeRate | null; usingFallback: boolean } {
  const quote = requestedCurrency === "AUD" ? exchangeRate : null;
  return { currency: quote ? "AUD" : "USD", quote, usingFallback: requestedCurrency === "AUD" && !quote };
}

const formatters = {
  USD: {
    regular: new Intl.NumberFormat("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }),
    small: new Intl.NumberFormat("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 6 }),
    axis: new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 3 }),
  },
  AUD: {
    regular: new Intl.NumberFormat("en-AU", { minimumFractionDigits: 2, maximumFractionDigits: 2 }),
    small: new Intl.NumberFormat("en-AU", { minimumFractionDigits: 2, maximumFractionDigits: 6 }),
    axis: new Intl.NumberFormat("en-AU", { notation: "compact", maximumFractionDigits: 3 }),
  },
};

export function formatMoney(usd: number, compact = false): string {
  if (!Number.isFinite(usd)) return "—";
  const { currency, quote } = getMoneyDisplay();
  const rawAmount = usd * (quote?.aud_per_usd ?? 1);
  if (!Number.isFinite(rawAmount)) return "—";
  const amount = rawAmount === 0 ? 0 : rawAmount;
  const formatter = formatters[currency][compact ? "axis" : amount !== 0 && Math.abs(amount) < 0.01 ? "small" : "regular"];
  return `${currency} ${formatter.format(amount)}`;
}

export function formatMoneyAxis(usd: number): string {
  return formatMoney(usd, true);
}

export function formatInsightMoney(value: string): string {
  return value.replace(/\bUSD (-?\d[\d,]*(?:\.\d+)?)/g, (_, amount: string) =>
    formatMoney(Number(amount.replaceAll(",", "")))
  );
}
