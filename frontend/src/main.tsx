import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes, useLocation } from "react-router-dom";
import "./index.css";
import ErrorBoundary from "./components/ErrorBoundary";
import GstLayout from "./gst/GstLayout";
import { GST_ON, GST_ONLY, GST_SECTION, IS_SERVER } from "./gst/SectionSwitch";
import Layout from "./Layout";
import Dashboard from "./pages/Dashboard";
import Annual from "./pages/gst/Annual";
import Cases from "./pages/gst/Cases";
import Claims from "./pages/gst/Claims";
import Close from "./pages/gst/Close";
import Compare from "./pages/gst/Compare";
import Flow from "./pages/gst/Flow";
import Home from "./pages/gst/Home";
import Returns from "./pages/gst/Returns";
import GroupChain from "./pages/gst/GroupChain";
import GroupAreas from "./pages/gst/GroupAreas";
import GroupGrid from "./pages/gst/GroupGrid";
import Gstr1 from "./pages/gst/Gstr1";
import Gstr3b from "./pages/gst/Gstr3b";
import Ims from "./pages/gst/Ims";
import Issues from "./pages/gst/Issues";
import Ledger from "./pages/gst/Ledger";
import Overview from "./pages/gst/Overview";
import Portal from "./pages/gst/Portal";
import Rcm from "./pages/gst/Rcm";
import Reconciliations from "./pages/gst/Reconciliations";
import Reversals from "./pages/gst/Reversals";
import Isd from "./pages/gst/Isd";
import Jobwork from "./pages/gst/Jobwork";
import Suppliers from "./pages/gst/Suppliers";
import Tdstcs from "./pages/gst/Tdstcs";
import Sales from "./pages/gst/Sales";
import InternalTransfers from "./pages/InternalTransfers";
import OpenItems from "./pages/OpenItems";
import Pair from "./pages/Pair";
import RelatedParties from "./pages/RelatedParties";
import SyncHealth from "./pages/SyncHealth";

/** An old address: the same query string on the page that replaced it. */
function Moved({ to }: { to: string }) {
  const { search } = useLocation();
  return <Navigate to={`${to}${search}`} replace />;
}

// Two sections: Inter-company (the group server's reconciliation) and GST. A company site with GST control on is
// the GST section only: it cannot answer the inter-company endpoints, so those pages are not routed there.
ReactDOM.createRoot(document.getElementById("root") as HTMLElement).render(
  <React.StrictMode>
    <BrowserRouter basename="/intelligence">
      <ErrorBoundary>
      <Routes>
        {!GST_ONLY && (
          <Route element={<Layout />}>
            <Route index element={<Dashboard />} />
            <Route path="pair/:a/:b" element={<Pair />} />
            <Route path="related-parties" element={<RelatedParties />} />
            <Route path="open-items" element={<OpenItems />} />
            <Route path="sync-health" element={<SyncHealth />} />
            <Route path="internal-transfers" element={<InternalTransfers />} />
            <Route path="*" element={<Dashboard />} />
          </Route>
        )}
        {GST_SECTION && (
          <Route path="gst" element={<GstLayout />}>
            <Route index element={IS_SERVER ? <Navigate to="group" replace /> : GST_ON ? <Home /> : <Overview />} />
            {/* The three screens of the menu; every other page stays reachable from their links. */}
            {GST_ON && <Route path="home" element={<Home />} />}
            {GST_ON && <Route path="compare" element={<Compare />} />}
            {GST_ON && <Route path="returns" element={<Returns />} />}
            {GST_ON && <Route path="overview" element={<Overview />} />}
            {GST_ON && <Route path="close" element={<Close />} />}
            {GST_ON && <Route path="issues" element={<Issues />} />}
            {GST_ON && <Route path="red" element={<Moved to="/gst/issues" />} />}
            {GST_ON && <Route path="ims" element={<Ims />} />}
            {GST_ON && <Route path="claims" element={<Claims />} />}
            {GST_ON && <Route path="reversals" element={<Reversals />} />}
            {GST_ON && <Route path="suppliers" element={<Suppliers />} />}
            {GST_ON && <Route path="jobwork" element={<Jobwork />} />}
            {GST_ON && <Route path="isd" element={<Isd />} />}
            {GST_ON && <Route path="tdstcs" element={<Tdstcs />} />}
            {GST_ON && <Route path="gstr1" element={<Gstr1 />} />}
            {GST_ON && <Route path="sales" element={<Sales />} />}
            {GST_ON && <Route path="gstr3b" element={<Gstr3b />} />}
            {GST_ON && <Route path="periods" element={<Moved to="/gst/gstr3b" />} />}
            {GST_ON && <Route path="ledger" element={<Ledger />} />}
            {GST_ON && <Route path="annual" element={<Annual />} />}
            {GST_ON && <Route path="cases" element={<Cases />} />}
            {GST_ON && <Route path="reconciliations" element={<Reconciliations />} />}
            {GST_ON && <Route path="rcm" element={<Rcm />} />}
            {GST_ON && <Route path="flow" element={<Flow />} />}
            {GST_ON && <Route path="portal" element={<Portal />} />}
            {IS_SERVER && <Route path="group" element={<GroupGrid />} />}
            {IS_SERVER && <Route path="group/chain" element={<GroupChain />} />}
            {IS_SERVER && <Route path="group/areas" element={<GroupAreas />} />}
            <Route path="*" element={<Navigate to="/gst" replace />} />
          </Route>
        )}
        {GST_ONLY && <Route path="*" element={<Navigate to="/gst" replace />} />}
      </Routes>
      </ErrorBoundary>
    </BrowserRouter>
  </React.StrictMode>,
);
