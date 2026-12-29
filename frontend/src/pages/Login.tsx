import { FormEvent, useState } from 'react';
import { Navigate, useLocation, useNavigate } from 'react-router-dom';
import { Loader2, Shield } from 'lucide-react';
import { useAuth } from '../auth/useAuth';

export default function Login() {
  const { user, isLoading, demoMode, login } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  if (demoMode) return <Navigate to="/dashboard" replace />;
  if (!isLoading && user) return <Navigate to="/dashboard" replace />;

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      await login(username.trim(), password);
      const requestedPath = (location.state as { from?: string } | null)?.from;
      const destination = requestedPath?.startsWith('/') && !requestedPath.startsWith('//')
        ? requestedPath
        : '/dashboard';
      navigate(destination, { replace: true });
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Sign-in failed.');
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <main className="min-h-screen bg-slate-950 px-4 py-16 text-slate-100">
      <section className="mx-auto max-w-md rounded-3xl border border-white/10 bg-white/5 p-8 shadow-2xl">
        <div className="mb-8 flex items-center gap-3">
          <div className="rounded-xl bg-orange-600 p-3"><Shield aria-hidden="true" /></div>
          <div>
            <p className="text-xs font-bold uppercase tracking-[0.25em] text-emerald-300">NIRIKSHAK</p>
            <h1 className="text-2xl font-black">Analyst sign in</h1>
          </div>
        </div>
        <p className="mb-6 text-sm text-slate-300">
          Sign in with an account created by your local administrator. Session tokens
          stay in memory and are cleared when this page reloads.
        </p>
        <form className="space-y-5" onSubmit={handleSubmit}>
          <label className="block text-sm font-semibold" htmlFor="username">Username
            <input id="username" name="username" autoComplete="username" required
              value={username} onChange={(event) => setUsername(event.target.value)}
              className="mt-2 w-full rounded-xl border border-slate-600 bg-slate-900 px-4 py-3 text-white outline-none focus:border-orange-500" />
          </label>
          <label className="block text-sm font-semibold" htmlFor="password">Password
            <input id="password" name="password" type="password" autoComplete="current-password" required
              value={password} onChange={(event) => setPassword(event.target.value)}
              className="mt-2 w-full rounded-xl border border-slate-600 bg-slate-900 px-4 py-3 text-white outline-none focus:border-orange-500" />
          </label>
          {error && <p role="alert" className="rounded-xl border border-rose-400/40 bg-rose-400/10 p-3 text-sm text-rose-200">{error}</p>}
          <button type="submit" disabled={submitting || isLoading}
            className="flex w-full items-center justify-center gap-2 rounded-xl bg-orange-600 px-4 py-3 font-bold text-white transition hover:bg-orange-500 disabled:cursor-not-allowed disabled:opacity-60">
            {submitting && <Loader2 className="h-4 w-4 animate-spin" />}
            {submitting ? 'Signing in…' : 'Sign in'}
          </button>
        </form>
        <p className="mt-6 text-xs text-slate-400">
          This local investigative tool presents leads for review, not conclusions
          about identity or intent.
        </p>
      </section>
    </main>
  );
}
