import type { AppSettings, DisplayExchangeRate, SupportedCurrency } from "./api";

type Currency = SupportedCurrency;
type CurrencyPreferences = Pick<AppSettings, "timezone" | "display_currency">;

const SUPPORTED_CURRENCIES: ReadonlySet<Currency> = new Set([
  "USD",
  "AUD",
  "EUR",
  "GBP",
  "CAD",
  "NZD",
  "SGD",
  "JPY",
]);

let requestedCurrency: Currency = "USD";
let exchangeRate: DisplayExchangeRate | null = null;

function resolveCurrency(settings: CurrencyPreferences): Currency {
  if (settings.display_currency !== "auto" && SUPPORTED_CURRENCIES.has(settings.display_currency)) {
    return settings.display_currency;
  }
  return settings.timezone.startsWith("Australia/") ? "AUD" : "USD";
}

export function setDisplayCurrency(settings: CurrencyPreferences, quote: DisplayExchangeRate | null): void {
  requestedCurrency = resolveCurrency(settings);
  exchangeRate =
    quote &&
    quote.currency === requestedCurrency &&
    Number.isFinite(quote.rate_per_usd) &&
    quote.rate_per_usd > 0
      ? quote
      : null;
}

export function getMoneyDisplay(): {
  currency: Currency;
  requestedCurrency: Currency;
  quote: DisplayExchangeRate | null;
  usingFallback: boolean;
} {
  const quote =
    requestedCurrency !== "USD" && exchangeRate?.currency === requestedCurrency
      ? exchangeRate
      : null;
  return {
    currency: quote ? requestedCurrency : "USD",
    requestedCurrency,
    quote,
    usingFallback: requestedCurrency !== "USD" && !quote,
  };
}

interface CurrencyFormatters {
  regular: Intl.NumberFormat;
  small: Intl.NumberFormat;
  axis: Intl.NumberFormat;
  smallThreshold: number;
}

function makeFormatters(locale: string, fractionDigits: number, smallMaxDigits = 6): CurrencyFormatters {
  return {
    regular: new Intl.NumberFormat(locale, {
      minimumFractionDigits: fractionDigits,
      maximumFractionDigits: fractionDigits,
    }),
    small: new Intl.NumberFormat(locale, {
      minimumFractionDigits: Math.min(2, smallMaxDigits),
      maximumFractionDigits: smallMaxDigits,
    }),
    axis: new Intl.NumberFormat(locale, {
      notation: "compact",
      maximumFractionDigits: 3,
    }),
    smallThreshold: fractionDigits === 0 ? 1 : 0.01,
  };
}

const formatters: Record<Currency, CurrencyFormatters> = {
  USD: makeFormatters("en-US", 2),
  AUD: makeFormatters("en-AU", 2),
  EUR: makeFormatters("en-IE", 2),
  GBP: makeFormatters("en-GB", 2),
  CAD: makeFormatters("en-CA", 2),
  NZD: makeFormatters("en-NZ", 2),
  SGD: makeFormatters("en-SG", 2),
  JPY: makeFormatters("en-US", 0, 4),
};

export function formatMoney(usd: number, compact = false): string {
  if (!Number.isFinite(usd)) return "—";
  const { currency, quote } = getMoneyDisplay();
  const rawAmount = usd * (quote?.rate_per_usd ?? 1);
  if (!Number.isFinite(rawAmount)) return "—";
  const amount = rawAmount === 0 ? 0 : rawAmount;
  const currencyFormatters = formatters[currency];
  const bucket = compact
    ? "axis"
    : amount !== 0 && Math.abs(amount) < currencyFormatters.smallThreshold
      ? "small"
      : "regular";
  return `${currency} ${currencyFormatters[bucket].format(amount)}`;
}

export function formatMoneyAxis(usd: number): string {
  return formatMoney(usd, true);
}

export function formatInsightMoney(value: string): string {
  return value.replace(/\bUSD (-?\d[\d,]*(?:\.\d+)?)/g, (_, amount: string) =>
    formatMoney(Number(amount.replaceAll(",", "")))
  );
}
