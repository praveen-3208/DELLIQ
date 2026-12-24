import {
  PackageSearch,
  Search,
  MapPin,
  Clock,
  CheckCircle2,
  AlertTriangle,
} from "lucide-react";

const shipments = [
  {
    awb: "DEMO10001",
    brand: "Plum",
    city: "Jaipur",
    reason: "Customer refused",
    status: "Rescued",
    action: "Delivery reattempt",
    color: "text-emerald-400",
  },
  {
    awb: "DEMO10002",
    brand: "boAt",
    city: "Mumbai",
    reason: "Customer unavailable",
    status: "Resolved",
    action: "Prepaid requested",
    color: "text-blue-400",
  },
  {
    awb: "DEMO10003",
    brand: "Wakefit",
    city: "Bengaluru",
    reason: "Address issue",
    status: "Human review",
    action: "Operator escalation",
    color: "text-amber-400",
  },
  {
    awb: "DEMO10004",
    brand: "Lenskart",
    city: "Chennai",
    reason: "Future delivery",
    status: "Resolved",
    action: "RTO confirmed",
    color: "text-blue-400",
  },
  {
    awb: "DEMO10005",
    brand: "Mamaearth",
    city: "Delhi",
    reason: "Customer unavailable",
    status: "Rescued",
    action: "Delivery reattempt",
    color: "text-emerald-400",
  },
  {
    awb: "DEMO10006",
    brand: "Bewakoof",
    city: "Hyderabad",
    reason: "Address incomplete",
    status: "Human review",
    action: "PIN verification",
    color: "text-amber-400",
  },
];

const summary = [
  { label: "Total Shipments", value: "120", icon: PackageSearch },
  { label: "Rescued", value: "68", icon: CheckCircle2 },
  { label: "Pending Review", value: "12", icon: AlertTriangle },
  { label: "Awaiting Response", value: "18", icon: Clock },
];

export default function EvaluatorShipmentsPage() {
  return (
    <div className="space-y-6">
      <div>
        <div className="flex items-center gap-2 text-emerald-400 text-xs font-semibold uppercase tracking-wider">
          <PackageSearch className="h-4 w-4" />
          Public Read-Only Mode Â· Synthetic Data
        </div>
        <h1 className="mt-2 text-2xl font-bold text-white">
          NDR Shipment Management
        </h1>
        <p className="mt-1 text-sm text-slate-400">
          Explore illustrative non-delivery reports and delivery rescue outcomes.
        </p>
      </div>

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {summary.map((item) => {
          const Icon = item.icon;
          return (
            <div key={item.label} className="rounded-xl border border-border bg-navy-900 p-5">
              <div className="flex items-center justify-between">
                <p className="text-sm text-slate-400">{item.label}</p>
                <Icon className="h-5 w-5 text-brand-glow" />
              </div>
              <p className="mt-3 text-3xl font-bold text-white">{item.value}</p>
              <p className="mt-1 text-xs text-slate-500">Illustrative demo figure</p>
            </div>
          );
        })}
      </div>

      <div className="rounded-xl border border-border bg-navy-900 p-5">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h2 className="font-semibold text-white">Sample Shipment Inbox</h2>
            <p className="mt-1 text-xs text-slate-400">
              Synthetic shipment records for evaluator exploration.
            </p>
          </div>
          <div className="flex items-center gap-2 rounded-lg border border-border bg-navy-950 px-3 py-2">
            <Search className="h-4 w-4 text-slate-500" />
            <span className="text-xs text-slate-500">Sample records only</span>
          </div>
        </div>

        <div className="mt-5 overflow-x-auto">
          <table className="w-full min-w-[750px] text-left text-sm">
            <thead className="border-b border-border text-xs uppercase text-slate-500">
              <tr>
                <th className="px-3 py-3">Demo AWB</th>
                <th className="px-3 py-3">Brand</th>
                <th className="px-3 py-3">Location</th>
                <th className="px-3 py-3">Failure Reason</th>
                <th className="px-3 py-3">Status</th>
                <th className="px-3 py-3">Rescue Action</th>
              </tr>
            </thead>
            <tbody>
              {shipments.map((shipment) => (
                <tr key={shipment.awb} className="border-b border-border/60 hover:bg-navy-800/50">
                  <td className="px-3 py-4 font-mono text-xs text-brand-glow">
                    {shipment.awb}
                  </td>
                  <td className="px-3 py-4 font-medium text-white">{shipment.brand}</td>
                  <td className="px-3 py-4 text-slate-400">
                    <span className="inline-flex items-center gap-1">
                      <MapPin className="h-3 w-3" />
                      {shipment.city}
                    </span>
                  </td>
                  <td className="px-3 py-4 text-slate-300">{shipment.reason}</td>
                  <td className={`px-3 py-4 font-medium ${shipment.color}`}>
                    {shipment.status}
                  </td>
                  <td className="px-3 py-4 text-slate-400">{shipment.action}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="rounded-lg border border-emerald-500/20 bg-emerald-500/5 p-4">
        <p className="text-sm font-medium text-emerald-300">
          Safe evaluator environment
        </p>
        <p className="mt-1 text-xs leading-relaxed text-slate-400">
          All records on this page are synthetic. No real customer information,
          live shipment lookup, or TMS write-back is performed.
        </p>
      </div>
    </div>
  );
}
