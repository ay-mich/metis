import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { localizeCopy } from "../i18n";
import { INSIGHT_PAGES, type InsightTab } from "../lib/insightPages";
import { PageHeading } from "./ui";

export function InsightHeading({ page, actions }: { page: InsightTab; actions?: ReactNode }) {
  const { t, i18n } = useTranslation();
  const { label, description } = INSIGHT_PAGES.find((item) => item.id === page)!;
  return (
    <PageHeading
      title={t(`nav.${page}`, { defaultValue: label })}
      description={localizeCopy(description, i18n.language)}
      actions={actions}
    />
  );
}
