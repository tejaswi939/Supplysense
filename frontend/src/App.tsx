import { lazy, type ReactNode, Suspense } from "react";
import { Link, Navigate, Route, Routes, useLocation } from "react-router";
import { Shell } from "./components/Shell";
import { ErrorNote, Loading, PageHeader, ToastProvider } from "./components/ui";
import { AuthProvider, useAuth, useMe } from "./lib/auth";
import { Alerts } from "./pages/Alerts";
import { Assistant } from "./pages/Assistant";
import { Categories, Products, Retailers, Supplier, Suppliers, Warehouses } from "./pages/Catalog";
import { Import } from "./pages/Import";
import { Inventory } from "./pages/Inventory";
import { OrderForm, OrderPage, Orders } from "./pages/Orders";
import { Overview } from "./pages/Overview";
import { PurchaseForm, PurchasePage, Purchases } from "./pages/Purchases";
import { Reports } from "./pages/Reports";
import { Replenishment } from "./pages/Replenishment";
import { Drivers, PlanRoutes, RoutePage, Routes as Routes_, Vehicles } from "./pages/Deliveries";
import { Settings } from "./pages/Settings";
import { SignIn } from "./pages/SignIn";
import { SupplierOrderPage, SupplierOrders } from "./pages/SupplierOrders";
import { TransferForm, TransferPage, Transfers } from "./pages/Transfers";

const Analysis = lazy(() => import("./pages/Analysis")); // the chart library loads only when needed
const Forecast = lazy(() => import("./pages/Forecast"));
const Events = lazy(() => import("./pages/Events"));
const Profit = lazy(() => import("./pages/Profit"));

function Gate({ children, open = false }: { children: ReactNode; open?: boolean }) {
  const { state, retry } = useAuth();
  const { pathname } = useLocation();
  if (state.status === "loading") return <Loading label="Starting SupplySense" />;
  if (state.status === "offline")
    return (
      <main className="mx-auto mt-24 max-w-md p-6">
        <ErrorNote error={state} onRetry={retry} />
      </main>
    );
  if (state.status === "out" && !open) return <Navigate to="/sign-in" replace state={{ from: pathname }} />;
  return children;
}

const Home = () => (useMe().can("supplier:portal") ? <Navigate to="/my-orders" replace /> : <Overview />);

export function App() {
  return (
    <AuthProvider>
      <ToastProvider>
        <Routes>
          <Route path="/sign-in" element={<Gate open><SignIn /></Gate>} />
          <Route path="/register" element={<Gate open><SignIn key="register" register /></Gate>} />
          <Route element={<Gate><Shell /></Gate>}>
            <Route index element={<Home />} />
            <Route path="my-orders" element={<SupplierOrders />} />
            <Route path="my-orders/:id" element={<SupplierOrderPage />} />
            <Route path="products" element={<Products />} />
            <Route path="products/categories" element={<Categories />} />
            <Route path="warehouses" element={<Warehouses />} />
            <Route path="retailers" element={<Retailers />} />
            <Route path="suppliers" element={<Suppliers />} />
            <Route path="suppliers/:id" element={<Supplier />} />
            <Route path="inventory/*" element={<Inventory />} />
            <Route path="orders" element={<Orders />} />
            <Route path="orders/new" element={<OrderForm />} />
            <Route path="orders/:id" element={<OrderPage />} />
            <Route path="orders/:id/edit" element={<OrderForm />} />
            <Route path="profit" element={<Suspense fallback={<Loading />}><Profit /></Suspense>} />
            <Route path="analysis" element={<Suspense fallback={<Loading />}><Analysis /></Suspense>} />
            <Route path="forecast" element={<Suspense fallback={<Loading />}><Forecast /></Suspense>} />
            <Route path="forecast/events" element={<Suspense fallback={<Loading />}><Events /></Suspense>} />
            <Route path="replenishment" element={<Replenishment />} />
            <Route path="purchase-orders" element={<Purchases />} />
            <Route path="purchase-orders/new" element={<PurchaseForm />} />
            <Route path="purchase-orders/:id" element={<PurchasePage />} />
            <Route path="purchase-orders/:id/edit" element={<PurchaseForm />} />
            <Route path="transfers" element={<Transfers />} />
            <Route path="transfers/new" element={<TransferForm />} />
            <Route path="transfers/:id" element={<TransferPage />} />
            <Route path="transfers/:id/edit" element={<TransferForm />} />
            <Route path="routes" element={<Routes_ />} />
            <Route path="routes/plan" element={<PlanRoutes />} />
            <Route path="routes/:id" element={<RoutePage />} />
            <Route path="vehicles" element={<Vehicles />} />
            <Route path="vehicles/drivers" element={<Drivers />} />
            <Route path="assistant" element={<Assistant />} />
            <Route path="alerts" element={<Alerts />} />
            <Route path="reports/*" element={<Reports />} />
            <Route path="import" element={<Import />} />
            <Route path="settings/*" element={<Settings />} />
            <Route
              path="*"
              element={
                <>
                  <PageHeader title="Page not found" />
                  <Link className="text-brand underline underline-offset-4" to="/">Go to the overview</Link>
                </>
              }
            />
          </Route>
        </Routes>
      </ToastProvider>
    </AuthProvider>
  );
}
