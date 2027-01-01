type Value = string | number | null;

/** Text that a spreadsheet would run as a formula gets an apostrophe in front. */
const cell = (v: Value) => {
  if (v === null) return "";
  const text = typeof v === "string" && /^[=+\-@\t\r]/.test(v) ? `'${v}` : String(v);
  return /[",\r\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
};
export const toCsv = (head: string[], rows: Value[][]) => [head, ...rows].map((r) => r.map(cell).join(",")).join("\r\n") + "\r\n";

export function downloadCsv(name: string, head: string[], rows: Value[][]) {
  // The mark at the start makes Excel read it as UTF-8
  const url = URL.createObjectURL(new Blob(["\ufeff", toCsv(head, rows)], { type: "text/csv;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}
