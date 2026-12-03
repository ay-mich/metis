import { useEffect, useState } from "react";
import { reportToday } from "./reportDates";

export function useReportToday(timeZone: string) {
  const [snapshot, setSnapshot] = useState(() => ({ timeZone, day: reportToday(timeZone) }));
  useEffect(() => {
    const update = () => {
      const day = reportToday(timeZone);
      setSnapshot((current) => current.timeZone === timeZone && current.day === day ? current : { timeZone, day });
    };
    update();
    const timer = window.setInterval(update, 30_000);
    window.addEventListener("focus", update);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("focus", update);
    };
  }, [timeZone]);
  return snapshot.timeZone === timeZone ? snapshot.day : reportToday(timeZone);
}
