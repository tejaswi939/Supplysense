import { lazy, type ReactNode, Suspense } from "react";
import { Link, Navigate, Route, Routes, useLocation } from "react-router";
import { Shell } from "./components/Shell";
import { ErrorNote, Loading, PageHeader, ToastProvider } from "./components/ui";
import { AuthProvider, useAuth } from "./lib/auth";
import { Categories, Products, Retailers, Supplier, Suppliers, Warehouses } from "./pages/Catalog";
import { Import } from "./pages/Import";
import { Inventory } from "./pages/Inventory";
import { OrderForm, OrderPage, Orders } from "./pages/Orders";
import { Overview } from "./pages/Overview";
import { Settings } from "./pages/Settings";
import { SignIn } from "./pages/SignIn";

const Analysis = lazy(() => import("./pages/Analysis")); // the chart library loads only when needed
const Forecast = lazy(() => import("./pages/Forecast"));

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

export function App() {
  return (
    <AuthProvider>
      <ToastProvider>
        <Routes>
          <Route path="/sign-in" element={<Gate open><SignIn /></Gate>} />
          <Route path="/register" element={<Gate open><SignIn key="register" register /></Gate>} />
          <Route element={<Gate><Shell /></Gate>}>
            <Route index element={<Overview />} />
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
            <Route path="analysis" element={<Suspense fallback={<Loading />}><Analysis /></Suspense>} />
            <Route path="forecast" element={<Suspense fallback={<Loading />}><Forecast /></Suspense>} />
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
