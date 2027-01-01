export interface Company {
  id: number;
  name: string;
  gstin: string | null;
  phone: string | null;
  address: string | null;
  timezone: string;
  currency: string;
  data_class: "actual" | "synthetic";
  order_cost: string | null;
}
export interface Role {
  id: number;
  name: string;
}
export interface User {
  id: number;
  email: string;
  full_name: string;
  role: Role;
  supplier: Named | null; // only for the role Supplier
  is_active: boolean;
  last_login_at: string | null;
}
export interface Me extends User {
  company: Company;
  permissions: string[];
}
export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  size: number;
}
export interface AuditEntry {
  id: number;
  created_at: string;
  user_name: string | null;
  action: string;
  entity_type: string;
  entity_id: number | null;
  changes: Record<string, [unknown, unknown]> | null;
}
export interface Token {
  access_token: string;
}

export interface Named {
  id: number;
  name: string;
}
export interface Warehouse extends Named {
  code: string;
  is_active: boolean;
}
export interface Product extends Named {
  sku: string;
  unit: string;
  selling_price: string;
  gst_rate: string;
  shelf_life_days: number | null;
}
export interface Retailer extends Named {
  code: string;
  warehouse_id: number | null;
}
export interface StockRow {
  warehouse_id: number;
  warehouse_name: string;
  product_id: number;
  sku: string;
  product_name: string;
  unit: string;
  on_hand: string;
  reserved: string;
  expired: string;
  available: string;
  damaged: string;
  next_expiry: string | null;
  min_stock: string | null;
}
export interface BatchRow {
  batch_id: number | null;
  batch_code: string | null;
  expiry_date: string | null;
  on_hand: string;
  reserved: string;
  damaged: string;
  is_expired: boolean;
}
export interface Movement {
  id: number;
  created_at: string;
  txn_type: string;
  warehouse_name: string;
  sku: string;
  product_name: string;
  batch_code: string | null;
  quantity: string;
  damaged_quantity: string;
  reference_type: string | null;
  reference_id: number | null;
  note: string | null;
  user_name: string | null;
}
export type OrderStatus = "draft" | "confirmed" | "dispatched" | "delivered" | "cancelled";
export interface OrderRow {
  id: number;
  number: string;
  external_ref: string | null;
  order_date: string;
  status: OrderStatus;
  source: "app" | "import";
  retailer_id: number;
  retailer_name: string;
  warehouse_id: number;
  warehouse_name: string;
  lines: number;
  net: string;
  gst: string;
  total: string;
}
export interface OrderItem {
  id: number;
  product_id: number;
  sku: string;
  product_name: string;
  unit: string;
  qty_ordered: string;
  qty_fulfilled: string;
  qty_returned: string;
  unit_price: string;
  discount_rate: string;
  gst_rate: string;
  net: string;
  gst: string;
  batches: string[];
}
export interface Order extends OrderRow {
  priority: number;
  items: OrderItem[];
  deliveries: { route_id: number; route_number: string; status: string; planned_arrival: string | null; delivered_at: string | null }[];
  returns: { id: number; return_date: string; product_name: string; quantity: string; reason: string; disposition: string }[];
}
export interface SalesFigures {
  key: string;
  label: string;
  orders: number;
  units_ordered: string;
  units_supplied: string;
  units_short: string;
  units_returned: string;
  revenue: string;
  returned_value: string;
  net_revenue: string;
}
export interface SalesReport {
  date_from: string;
  date_to: string;
  totals: SalesFigures;
  rows: SalesFigures[];
  more: boolean;
}
export interface ImportKind {
  kind: string;
  label: string;
  about: string;
  columns: { name: string; required: boolean; help: string }[];
}
export interface ImportResult {
  saved: boolean;
  rows: number;
  created: number;
  updated: number;
  skipped: number;
  error_count: number;
  errors: { row: number; column: string | null; message: string }[];
  notes: string[];
}
export type Grain = "day" | "week" | "month";
interface MethodScores<S> {
  method: string;
  choice: S;
  check: S;
}
export interface ForecastRun {
  id: number;
  grain: Grain;
  status: "running" | "done" | "failed";
  message: string | null;
  trained_until: string;
  horizon: number;
  created_at: string;
  finished_at: string | null;
  metrics: {
    events: { id: number; name: string; starts: string; ends: string; change: number }[]; // planned festivals and promotions in it
    mean: MethodScores<{ rmse: number; wape: number; bias: number }>[]; // best first
    band: MethodScores<{ pinball: number; below_p10: number; within_p90: number }>[];
    history_from: string;
    periods: number;
    tests: { date_from: string; date_to: string }[];
    series: number;
    too_new: number;
    seconds: number;
  };
}
export interface ForecastSummary {
  latest: ForecastRun | null;
  newest: (Omit<ForecastRun, "metrics"> & { metrics: ForecastRun["metrics"] | null }) | null;
  plans_changed: boolean; // events were added, changed or removed since
  periods: number;
  periods_needed: number;
}
export interface ForecastRow {
  warehouse_id: number;
  warehouse_name: string;
  product_id: number;
  sku: string;
  product_name: string;
  unit: string;
  expected: number;
  before: number;
  pattern: "smooth" | "intermittent" | "erratic" | "lumpy" | null;
  trend: "rising" | "falling" | "steady" | null;
  trend_per_week: number | null;
}
export interface DemandEvent {
  id: number;
  kind: "festival" | "promotion";
  name: string;
  starts: string;
  ends: string;
  category_id: number | null;
  product_id: number | null;
  scope: string;
  expected_change: number | null;
  effect: { units: number; usual_units: number; change: number; sales_change: number; days_compared: number; shared: string[] } | null;
}
export interface Festival {
  name: string;
  day: string;
  starts: string;
  ends: string;
}
export interface Seasons {
  date_from: string | null;
  date_to: string | null;
  weekdays: { key: number; index: number }[];
  months: { start: string; index: number }[];
}
export interface ForecastSeries {
  history: { start: string; ordered: number; short: number }[];
  forecast: { start: string; mean: number; p10: number | null; p50: number | null; p90: number | null }[]; // percentiles for one product only
}
export interface Recommendation {
  id: number;
  warehouse_id: number;
  warehouse_name: string;
  product_id: number;
  sku: string;
  product_name: string;
  unit: string;
  source: "supplier" | "transfer";
  source_name: string;
  quantity: string;
  expected_date: string | null;
  expected_cost: string | null;
  explanation: {
    available: number;
    incoming: number;
    leaving: number;
    per_day: number;
    days: number;
    expected_demand: number;
    safety_stock: number;
    order_level: number;
    order_up_to: number;
    days_left: number | null;
    lead_time_days: number;
    review_days: number;
    service_level: number;
    notes: string[];
    urgent: boolean;
    postponed?: "space" | "budget" | null;
    moved?: number;
    supplier?: (SupplierRecord & { cheaper: SupplierRecord | null }) | null;
  };
}
/** Null: fewer than 5 orders to judge by. */
export interface SupplierRecord {
  name: string;
  orders: number | null;
  late: number | null;
  damaged: number | null;
}
export interface ReplenishmentStatus {
  forecast_until: string | null;
  calculated_at: string | null;
  review_days: number;
  service_level: number;
  late_weight: number;
  budget: string | null;
  cost: string | null;
  postponed: number;
  postponed_cost: string | null;
  open: number;
  urgent: number;
  no_supplier: number;
}
export interface PurchaseRow {
  id: number;
  number: string;
  status: "draft" | "placed" | "partially_received" | "received" | "cancelled";
  order_date: string;
  expected_date: string | null;
  promised_date: string | null;
  confirmed_at: string | null;
  received_date: string | null;
  is_late: boolean;
  supplier_id: number;
  supplier_name: string;
  warehouse_id: number;
  warehouse_name: string;
  lines: number;
  net: string | null;
  gst: string | null;
  total: string | null;
}
export interface PurchaseItem {
  id: number;
  product_id: number;
  sku: string;
  product_name: string;
  unit: string;
  shelf_life_days: number | null;
  qty_ordered: string;
  qty_received: string;
  qty_damaged: string;
  unit_cost: string | null;
  gst_rate: string;
}
export interface Purchase extends PurchaseRow {
  items: PurchaseItem[];
}
export interface SupplierOrderRow {
  id: number;
  number: string;
  status: "placed" | "partially_received" | "received" | "cancelled";
  order_date: string;
  expected_date: string | null;
  promised_date: string | null;
  confirmed_at: string | null;
  received_date: string | null;
  warehouse_name: string;
  lines: number;
  net: string;
  gst: string;
  total: string;
}
export interface SupplierOrder extends SupplierOrderRow {
  items: { id: number; sku: string; product_name: string; unit: string; qty_ordered: string; qty_received: string; qty_damaged: string; unit_cost: string; gst_rate: string }[];
}
export interface TransferRow {
  id: number;
  number: string;
  status: "draft" | "in_transit" | "received" | "cancelled";
  from_warehouse_id: number;
  from_name: string;
  to_warehouse_id: number;
  to_name: string;
  created_at: string;
  shipped_at: string | null;
  received_at: string | null;
  lines: number;
}
export interface Transfer extends TransferRow {
  items: { id: number; product_id: number; sku: string; product_name: string; unit: string; batch_code: string | null; quantity: string }[];
}
export interface Planning {
  settings: { depart: string; back_by: string; speed_kmh: string; service_min: number; trips: number; fuel_prices: Record<string, string> };
  fuels: string[];
  vehicles: number;
  drivers: number;
  total: number;
  orders: { id: number; number: string; retailer_name: string; city: string | null; priority: number; order_date: string; window_open: string | null; window_close: string | null; weight_kg: number | null; problem: string | null }[];
}
export interface RouteRow {
  id: number;
  number: string;
  status: "planned" | "dispatched" | "completed" | "cancelled";
  route_date: string;
  start_at: string;
  return_at: string;
  warehouse_id: number;
  warehouse_name: string;
  vehicle_code: string;
  vehicle_type: string;
  driver_id: number | null;
  driver_name: string | null;
  stops: number;
  delivered: number;
  failed: number;
  distance_km: string;
  load_kg: string;
  load_m3: string;
  capacity_kg: string;
  capacity_m3: string;
  fuel_cost: string | null;
  total_cost: string | null;
}
export interface DeliveryStop {
  id: number;
  order_id: number;
  order_number: string;
  retailer_name: string;
  city: string | null;
  phone: string | null;
  window_open: string | null;
  window_close: string | null;
  status: "planned" | "dispatched" | "delivered" | "failed" | "cancelled";
  planned_arrival: string | null;
  delivered_at: string | null;
  is_part: boolean;
  latitude: number | null;
  longitude: number | null;
  items: { sku: string; product_name: string; unit: string; quantity: string }[];
}
export interface DeliveryRoute extends RouteRow {
  driver_phone: string | null;
  on_roads: boolean; // else the distance is an estimate
  latitude: number | null; // of the warehouse
  longitude: number | null;
  speed_kmh: string;
  deliveries: DeliveryStop[];
}
export interface PlanResult {
  routes: RouteRow[];
  left: { order_id: number; number: string; retailer_name: string; reason: string }[];
}
export interface ProfitFigures {
  key: string;
  label: string;
  orders: number;
  all_revenue: string;
  revenue: string;
  estimated_revenue: string;
  goods_cost: string;
  gross_profit: string;
  delivery_cost: string;
  losses: string | null;
  profit: string;
  margin: number | null;
}
export interface ProfitReport {
  totals: ProfitFigures;
  rows: ProfitFigures[];
  more: boolean;
  purchased: string;
  orders_placed: number | null; // not known per category, product or retailer
  ordering_cost: string | null;
  missed_units: string;
  missed_sales: string;
  missed_profit: string;
  delivered_without_route: number;
}
export interface StockValue {
  warehouse_id: number;
  warehouse_name: string;
  value: string;
  damaged_value: string;
  holding_rate_annual: string | null;
  holding_month: string | null;
}
export interface CostCheck {
  product_id: number;
  sku: string;
  product_name: string;
  recorded: string;
  last_paid: string;
  last_date: string;
}
export interface AlertRow {
  id: number;
  alert_type: string;
  severity: "info" | "warning" | "critical";
  status: "open" | "acknowledged" | "resolved";
  title: string;
  recommended_action: string;
  details: Record<string, unknown> | null;
  created_at: string;
  resolved_at: string | null;
}
export interface AlertStatus {
  checked_at: string | null;
  every_minutes: number;
  open: Record<AlertRow["severity"], number>;
}
export interface AlertCheck {
  new: number;
  resolved: number;
  skipped: Record<string, string>;
}
export interface StockReport {
  rows: {
    warehouse_id: number; warehouse_name: string; product_id: number; sku: string; product_name: string; category_name: string; unit: string;
    on_hand: number; expired: number; per_day: number; days_left: number | null; last_sale: string | null; oldest: number | null; dead: boolean;
    excess: number; eoq: number | null; value: number | null; excess_value: number | null; turns: number | null;
  }[];
  total: number;
  value: number | null;
  excess_value: number | null;
  dead: number;
  ageing: { label: string; units: number; value: number | null }[];
  eoq_missing: string[];
}
export interface SupplierPerformance {
  supplier_id: number; supplier_name: string; orders: number; completed: number; on_time: number; overdue: number; delay_rate: number | null;
  days_taken: number | null; worst_delay: number | null; fill_rate: number | null; damage_rate: number | null; bought: number | null;
}
export interface PolicyResult {
  name: "yours" | "supplysense"; demand: number; supplied: number; stock_value: number; purchase_orders: number;
  ordering: number | null; holding: number | null; missed_profit: number; total: number | null;
}
export interface PolicyReport {
  date_from: string; date_to: string; products: number; left_out: number; runs: number; cheaper_runs: number | null; results: PolicyResult[];
  service_level: number; review_days: number;
}
export interface WarehousePerformance {
  warehouse_id: number; warehouse_name: string; capacity_m3: number; used_m3: number; used: number; unmeasured: number; orders: number;
  fill_rate: number | null; turns: number | null; value: number | null;
}
/** A section is null for roles that may not see it. */
export interface Dashboard {
  sales: { revenue: string; orders: number; fill_rate: number | null; last_day: string | null; days: { key: string; label: string; value: string }[] } | null;
  stock: { products: number; dead: number; value: number | null; excess_value: number | null; turns: number | null } | null;
  alerts: { checked_at: string | null; critical: number; warning: number; stockout: number } | null;
  purchasing: { pending: number; late: number; drafts: number; on_time_rate: number | null } | null;
  deliveries: { routes: number; km: number; cost: number | null; utilisation: number | null; delivered: number; failed: number; success_rate: number | null } | null;
  forecast: { method: string; wape: number; bias: number; trained_until: string } | null;
}
export interface AssistantAnswer {
  status: "answered" | "not_understood" | "not_allowed" | "not_possible";
  text: string;
  topic: string | null;
  how: string | null;
  path: string | null;
  scope: string | null;
  ignored: string[];
  columns: { label: string; kind: "text" | "qty" | "money" | "percent" | "date" }[];
  rows: (string | number | null)[][];
  total: number;
}
