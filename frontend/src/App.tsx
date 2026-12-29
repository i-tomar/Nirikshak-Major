import { BrowserRouter as Router, Routes, Route, Navigate, useLocation } from 'react-router-dom';
import NavigationBar from './components/NavigationBar.tsx';
import Home from './pages/Home.tsx';
import AboutUs from './pages/AboutUs.tsx';
import Dashboard from './pages/Dashboard.tsx';
import Footer from './components/Footer.tsx';
import Preloader from './components/Preloader.tsx';
import SmoothScroll from './components/SmoothScroll.tsx';
import { motion, AnimatePresence } from 'framer-motion';
import { useMemo, useState, useEffect } from 'react';
import { AuthProvider } from './auth/AuthContext';
import { useAuth } from './auth/useAuth';
import Login from './pages/Login';

function ProtectedDashboard() {
  const { user, isLoading, demoMode } = useAuth();
  const location = useLocation();
  const loginState = useMemo(
    () => ({ from: `${location.pathname}${location.search}` }),
    [location.pathname, location.search],
  );
  if (isLoading) {
    return <div className="flex min-h-screen items-center justify-center text-sm font-bold text-slate-500">Checking local session…</div>;
  }
  if (!demoMode && !user) return <Navigate to="/login" state={loginState} replace />;
  return <Dashboard />;
}

const AnimatedRoutes = () => {
  const location = useLocation();
  return (
    <AnimatePresence mode="wait">
      <motion.div
        key={location.pathname}
        initial={{ opacity: 0, y: 15 }}
        animate={{ opacity: 1, y: 0 }}
        exit={{ opacity: 0, y: -15 }}
        transition={{ duration: 0.8, ease: 'easeOut' }}
        className="min-h-screen"
      >
        <Routes location={location} key={location.pathname}>
          <Route path="/" element={<Home />} />
          <Route path="/about" element={<AboutUs />} />
          <Route path="/dashboard" element={<ProtectedDashboard />} />
          <Route path="/login" element={<Login />} />
          <Route path="/register" element={<Navigate to="/login" replace />} />

          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </motion.div>
    </AnimatePresence>
  );
};

const AppContent = () => {
  const location = useLocation();
  const isDashboard = location.pathname.startsWith('/dashboard');

  useEffect(() => {
  }, []);

  return (
    <div id="app">
      {!isDashboard && <NavigationBar />}
      <main className={!isDashboard ? "pt-24 min-h-screen px-4 md:px-8 relative" : "relative"}>
        <AnimatedRoutes />
      </main>
      {!isDashboard && <Footer />}
    </div>
  );
};

function App() {
  const [isLoading, setIsLoading] = useState(true);

  useEffect(() => {
    const timer = setTimeout(() => {
      setIsLoading(false);
    }, 2500);
    return () => clearTimeout(timer);
  }, []);

  return (
    <>
      <AnimatePresence mode="wait">
        {isLoading && <Preloader key="preloader" />}
      </AnimatePresence>
      <AuthProvider>
        <Router>
          <SmoothScroll>
            <AppContent />
          </SmoothScroll>
        </Router>
      </AuthProvider>
    </>
  );
}

export default App;

