import { lazy, Suspense } from 'react';
import { Loader2 } from 'lucide-react';

const DEMO_MODE = import.meta.env.VITE_DEMO_MODE === 'true';
const DemoDashboard = lazy(() => import('./DemoDashboard'));
const LiveDashboard = lazy(() => import('./LiveDashboard'));

export default function Dashboard() {
  const View = DEMO_MODE ? DemoDashboard : LiveDashboard;
  return (
    <Suspense fallback={<div className="flex min-h-screen items-center justify-center"><Loader2 className="h-6 w-6 animate-spin text-orange-600" /></div>}>
      {DEMO_MODE && (
        <div role="status" className="fixed inset-x-0 top-0 z-[200] bg-amber-300 px-4 py-2 text-center text-xs font-black uppercase tracking-widest text-amber-950">
          Demo mode — all sample content is simulated
        </div>
      )}
      <View />
    </Suspense>
  );
}
