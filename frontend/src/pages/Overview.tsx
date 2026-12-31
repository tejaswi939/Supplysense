import { ErrorNote, Loading, PageHeader } from "../components/ui";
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

export function Overview() {
  const { data, error, loading, reload } = useApi<{ counts: Record<keyof typeof LABELS, number> }>("/overview");
  return (
    <>
      <PageHeader title="Overview" />
      {error && <ErrorNote error={error} onRetry={reload} />}
      {loading && <Loading />}
      {data && !error && (
        <dl className="card grid grid-cols-2 md:grid-cols-4">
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
