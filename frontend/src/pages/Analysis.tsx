import { GROUPS, isTime, labelOf, ReportChart, useReport } from "../components/report";
import { ErrorNote, Loading, PageHeader, Table } from "../components/ui";
import { formatCount, formatMoney, formatQty } from "../lib/format";
import type { SalesReport } from "../lib/types";
import { useApi } from "../lib/useApi";

export default function Analysis() {
  const { group, query, bar } = useReport("day");
  const { data, error, loading, reload } = useApi<SalesReport>(query && `/sales/analysis?${query}`);
  const time = isTime(group);
  return (
    <>
      <PageHeader title="Sales analysis" />
      <div className="mb-6 flex flex-wrap gap-3">{bar}</div>
      {error && <ErrorNote error={error} onRetry={reload} />}
      {loading && !data && <Loading />}
      {data && !error && (
        <div aria-busy={loading} className={loading ? "opacity-60" : ""}>
          <dl className="card mb-6 grid grid-cols-2 md:grid-cols-4">
            {[["Net revenue before GST", formatMoney(data.totals.net_revenue)], ["Orders", formatCount(data.totals.orders)], ["Units supplied", formatQty(data.totals.units_supplied)], ["Units short", formatQty(data.totals.units_short)]].map(([k, v]) => (
              <div key={k} className="px-5 py-4">
                <dt className="text-sm text-muted">{k}</dt>
                <dd className="mt-1 text-xl font-semibold">{v}</dd>
              </div>
            ))}
          </dl>
          {data.totals.orders > 0 && (
            <figure className="card mb-6 p-5">
              <figcaption className="mb-4 text-sm font-medium">Net revenue by {GROUPS[group].toLowerCase()}{!time && data.rows.length > 10 ? ", top 10" : ""}</figcaption>
              <ReportChart name="Net revenue" group={group} rows={data.rows.map((r) => ({ label: labelOf(group, r), value: Number(r.net_revenue) }))} />
            </figure>
          )}
          <div className="card">
            <Table
              rows={(group === "day" ? [...data.rows].reverse() : data.rows).map((r) => ({ ...r, id: r.key }))}
              empty="No sales in this period."
              columns={[
                { head: GROUPS[group], cell: (r) => <span className={time ? "whitespace-nowrap" : ""}>{labelOf(group, r)}</span> },
                { head: "Orders", number: true, cell: (r) => formatCount(r.orders) },
                { head: "Units ordered", number: true, cell: (r) => formatQty(r.units_ordered) },
                { head: "Supplied", number: true, cell: (r) => formatQty(r.units_supplied) },
                { head: "Short", number: true, cell: (r) => formatQty(r.units_short) },
                { head: "Revenue", number: true, cell: (r) => formatMoney(r.revenue) },
                { head: "Returns", number: true, cell: (r) => formatMoney(r.returned_value) },
                { head: "Net revenue", number: true, cell: (r) => formatMoney(r.net_revenue) },
              ]}
            />
            {data.more && <p className="border-t border-line px-4 py-3 text-sm text-muted">Only the 200 largest are listed. The totals include all.</p>}
          </div>
          <p className="mt-3 text-sm text-muted">Dispatched and delivered orders by order date. Returns count against the date of the original order.</p>
        </div>
      )}
    </>
  );
}
