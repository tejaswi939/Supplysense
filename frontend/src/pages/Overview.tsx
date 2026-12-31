import { lazy, Suspense } from "react";
import { ErrorNote, Loading, PageHeader } from "../components/ui";
import { useMe } from "../lib/auth";
import { formatCount } from "../lib/format";
import { useApi } from "../lib/useApi";

const LABELS = {
  warehouses: "Warehouses",
  products: "Products",
  categories: "Categories",
  suppliers: "Suppliers",
  retailers: "Retailers",
  vehicles: "Vehicles",
  drivers: "Drivers",
  sales_orders: "Sales orders",
};

const Dashboard = lazy(() => import("./Dashboard")); // brings the chart library
const SECTIONS = ["sales:read", "inventory:read", "alerts:read", "purchasing:read", "logistics:read", "forecasts:read"];

export function Overview() {
  const me = useMe();
  const { data, error, loading, reload } = useApi<{ counts: Record<keyof typeof LABELS, number> }>("/overview");
  return (
    <>
      <PageHeader title="Overview" />
      {SECTIONS.some(me.can) && <Suspense fallback={<Loading />}><Dashboard /></Suspense>}
      {error && <ErrorNote error={error} onRetry={reload} />}
      {loading && <Loading />}
      {data && !error && (
        <dl className="card mt-6 grid grid-cols-2 md:grid-cols-4">
          {Object.entries(LABELS).map(([key, label]) => (
            <div key={key} className="px-5 py-4">
              <dt className="text-sm text-muted">{label}</dt>
              <dd className="mt-1 text-2xl font-semibold tabular-nums">{formatCount(data.counts[key as keyof typeof LABELS])}</dd>
            </div>
          ))}
        </dl>
      )}
    </>
  );
}
