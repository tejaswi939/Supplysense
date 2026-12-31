export const formatCount = (n: number) => n.toLocaleString("en-IN");

export const formatTime = (iso: string, timeZone: string) =>
  new Date(iso).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short", timeZone });

type Num = string | number | null;
/** Quantities: up to three decimals, without trailing zeros. */
export const formatQty = (v: Num) => (v === null ? "Not set" : Number(v).toLocaleString("en-IN", { maximumFractionDigits: 3 }));
export const formatMoney = (v: Num, currency = "INR") =>
  v === null ? "Not set" : Number(v).toLocaleString("en-IN", { style: "currency", currency });
export const formatPercent = (v: Num) => (v === null ? "Not set" : `${+(Number(v) * 100).toFixed(2)}%`);
export const formatDate = (iso: string | null) =>
  iso ? new Date(`${iso}T00:00:00Z`).toLocaleDateString("en-IN", { dateStyle: "medium", timeZone: "UTC" }) : "None";
/** Today in the company's time zone, as YYYY-MM-DD. */
export const todayIn = (timeZone: string) => new Date().toLocaleDateString("en-CA", { timeZone });
export const addDays = (iso: string, days: number) =>
  new Date(Date.parse(`${iso}T00:00:00Z`) + days * 86_400_000).toISOString().slice(0, 10);
