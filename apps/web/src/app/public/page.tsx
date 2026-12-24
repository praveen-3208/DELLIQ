import Link from "next/link";

const shipments = [
  { awb: "DEMO10001", brand: "Plum", reason: "Customer refused", status: "Rescued", action: "Delivery reattempt" },
  { awb: "DEMO10002", brand: "boAt", reason: "Customer unavailable", status: "Resolved", action: "Prepaid requested" },
  { awb: "DEMO10003", brand: "Wakefit", reason: "Address issue", status: "Human review", action: "Operator escalation" },
  { awb: "DEMO10004", brand: "Lenskart", reason: "Future delivery", status: "Resolved", action: "RTO confirmed" },
];

const metrics = [
  ["Sample shipments", "120"],
  ["Customers contacted", "96"],
  ["Rescue success", "68.7%"],
  ["Human escalations", "12"],
];

export default function EvaluatorDemoPage() {
  return (
    <main className="min-h-screen bg-[#080f20] px-4 py-8 text-slate-100 sm:px-8">
      <div className="mx-auto max-w-6xl space-y-8">
        <header className="flex flex-wrap items-center justify-between gap-4 border-b border-slate-700 pb-6">
          <div>
            <p className="text-sm font-bold tracking-widest text-emerald-400">DELLIQ</p>
            <h1 className="mt-2 text-3xl font-bold">DELLIQ Rescue Control Tower</h1>
            <p className="mt-2 text-sm text-slate-400">
              Intelligent Delivery Rescue · Public demonstration
            </p>
          </div>
          <span className="rounded-full border border-amber-500/40 bg-amber-500/10 px-4 py-2 text-xs font-semibold text-amber-300">
            SYNTHETIC DEMO DATA
          </span>
        </header>

        <section className="rounded-xl border border-blue-500/30 bg-blue-500/10 p-4">
          <h2 className="font-semibold text-blue-200">Public Demonstration Information</h2>
          <p className="mt-1 text-sm leading-6 text-slate-300">
            This is a read-only demonstration. All shipment IDs, brands, metrics and
            conversation examples below are illustrative synthetic data. No real
            customer records or live TMS operations are exposed here.
          </p>
        </section>

        <section>
          <h2 className="mb-4 text-xl font-semibold">Operations overview</h2>
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {metrics.map(([label, value]) => (
              <div key={label} className="rounded-xl border border-slate-700 bg-[#111c31] p-5">
                <p className="text-sm text-slate-400">{label}</p>
                <p className="mt-3 text-3xl font-bold text-white">{value}</p>
                <p className="mt-2 text-xs text-slate-500">Illustrative demo figure</p>
              </div>
            ))}
          </div>
        </section>

        <section>
          <h2 className="mb-4 text-xl font-semibold">Sample shipment inbox</h2>
          <div className="overflow-x-auto rounded-xl border border-slate-700">
            <table className="w-full min-w-[720px] text-left text-sm">
              <thead className="bg-[#111c31] text-slate-400">
                <tr>
                  <th className="p-4">Demo AWB</th>
                  <th className="p-4">Brand</th>
                  <th className="p-4">Failure reason</th>
                  <th className="p-4">Outcome</th>
                  <th className="p-4">Action</th>
                </tr>
              </thead>
              <tbody>
                {shipments.map((item) => (
                  <tr key={item.awb} className="border-t border-slate-700">
                    <td className="p-4 font-mono text-blue-300">{item.awb}</td>
                    <td className="p-4">{item.brand}</td>
                    <td className="p-4 text-slate-300">{item.reason}</td>
                    <td className="p-4 text-emerald-300">{item.status}</td>
                    <td className="p-4 text-slate-300">{item.action}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        <section>
          <h2 className="mb-4 text-xl font-semibold">Example customer conversation</h2>
          <div className="max-w-2xl space-y-3 rounded-xl border border-slate-700 bg-[#111c31] p-5">
            <div className="max-w-[85%] rounded-xl bg-slate-700/60 p-3">
              <p className="text-xs text-slate-400">Customer · Sample</p>
              <p className="mt-1 text-sm">I was not available today. Can you deliver tomorrow evening?</p>
            </div>
            <div className="ml-auto max-w-[85%] rounded-xl bg-blue-600/20 p-3">
              <p className="text-xs text-blue-300">DELLIQ Agent · Sample</p>
              <p className="mt-1 text-sm">Please confirm: should we request another delivery attempt tomorrow evening?</p>
            </div>
            <div className="max-w-[85%] rounded-xl bg-slate-700/60 p-3">
              <p className="text-xs text-slate-400">Customer · Sample</p>
              <p className="mt-1 text-sm">Yes, please.</p>
            </div>
            <div className="ml-auto max-w-[85%] rounded-xl bg-emerald-600/15 p-3">
              <p className="text-xs text-emerald-300">DELLIQ Agent · Sample</p>
              <p className="mt-1 text-sm">Your re-delivery request has been confirmed in this demonstration.</p>
            </div>
          </div>
        </section>

        <section className="rounded-xl border border-slate-700 bg-[#111c31] p-5">
          <h2 className="text-lg font-semibold">Demonstrated capabilities</h2>
          <ul className="mt-3 grid gap-2 text-sm text-slate-300 sm:grid-cols-2">
            <li>✓ Multilingual customer conversations</li>
            <li>✓ Delivery reattempt confirmation</li>
            <li>✓ Address and PIN validation workflow</li>
            <li>✓ COD-to-prepaid request workflow</li>
            <li>✓ RTO confirmation workflow</li>
            <li>✓ Human takeover and escalation</li>
            <li>✓ STOP-based customer opt-out</li>
            <li>✓ TMS outbox write-back integration</li>
          </ul>
          <p className="mt-4 text-xs text-slate-500">
            These are project capabilities; this public page does not execute live actions.
          </p>
        </section>

        <footer className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-700 pt-5 text-xs text-slate-500">
          <span>DELLIQ · Intelligent Delivery Rescue</span>
          <Link href="https://github.com/praveen-3208/DELLIQ" className="text-blue-300 hover:underline">
            View GitHub Repository
          </Link>
        </footer>
      </div>
    </main>
  );
}
