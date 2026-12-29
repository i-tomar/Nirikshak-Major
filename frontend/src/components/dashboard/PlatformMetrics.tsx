import React, { useEffect, useState } from "react";
import { motion } from "framer-motion";
import { 
  BarChart3, 
  ShieldAlert, 
  ShieldCheck,
  Activity
} from "lucide-react";
import { AnimatedGradient } from "../ui/animated-gradient-with-svg";
import { api, ActiveDatasetStatus, DatasetStatsResponse } from "../../lib/api";
import { useAuth } from "../../auth/useAuth";

interface BentoCardProps {
  title: string;
  value: string | number;
  subtitle?: string;
  colors: string[];
  delay: number;
  icon: React.ReactNode;
  className?: string;
}

const BentoCard: React.FC<BentoCardProps> = ({
  title,
  value,
  subtitle,
  colors,
  delay,
  icon,
  className
}) => {
  const container = {
    hidden: { opacity: 0 },
    show: {
      opacity: 1,
      transition: {
        staggerChildren: 0.1,
        delayChildren: delay + 0.3,
      },
    },
  };

  const item = {
    hidden: { opacity: 0, y: 10 },
    show: { opacity: 1, y: 0, transition: { duration: 0.5 } },
  };

  return (
    <motion.div
      className={`relative overflow-hidden h-full bg-white/40 backdrop-blur-xl rounded-[2.5rem] border border-[#FF4F00]/10 group shadow-[0_8px_30px_rgb(255,79,0,0.08)] hover:shadow-[0_8px_40px_rgb(255,79,0,0.2)] transition-all duration-700 ${className}`}
      initial={{ opacity: 0, y: 20 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.5, delay }}
    >
      <AnimatedGradient colors={colors} speed={0.03} blur="light" />
      <motion.div
        className="relative z-10 p-8 text-slate-900 h-full flex flex-col justify-end"
        variants={container}
        initial="hidden"
        animate="show"
      >
        <motion.div 
            className="mb-8 flex h-12 w-12 items-center justify-center rounded-2xl bg-[#FF4F00]/5 border border-[#FF4F00]/10 backdrop-blur-md group-hover:scale-110 transition-transform duration-500 shadow-sm shadow-[#FF4F00]/20"
            variants={item}
        >
          {icon}
        </motion.div>
        
        <div>
            <motion.h3 
                className="text-xs font-black uppercase tracking-[0.2em] text-black mb-2" 
                variants={item}
            >
                {title}
            </motion.h3>
            <motion.p
                className="text-4xl md:text-5xl font-black mb-4 leading-none tracking-tighter text-[#002A24]"
                variants={item}
            >
                {value}
            </motion.p>
            {subtitle && (
                <motion.p 
                    className="text-sm font-medium text-[#FF4F00]/80 leading-relaxed max-w-[280px]" 
                    variants={item}
                >
                    {subtitle}
                </motion.p>
            )}
        </div>
      </motion.div>
    </motion.div>
  );
};

const ImpactDashboard: React.FC = () => {
  const { user } = useAuth();
  const [stats, setStats] = useState<DatasetStatsResponse | null>(null);
  const [active, setActive] = useState<ActiveDatasetStatus | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!user) return;
    let activeRequest = true;
    Promise.allSettled([api.getDatasetStats(), api.getActiveDataset()]).then((results) => {
      if (!activeRequest) return;
      const [statsResult, activeResult] = results;
      if (statsResult.status === "fulfilled") setStats(statsResult.value);
      if (activeResult.status === "fulfilled") setActive(activeResult.value);
      if (statsResult.status === "rejected" && activeResult.status === "rejected") {
        setError("Live metrics are unavailable until the local API can be reached.");
      }
    });
    return () => { activeRequest = false; };
  }, [user]);

  const source = stats?.data_source ?? active?.data_source ?? "unavailable";
  const shown = (value: number | undefined) => value === undefined ? "Not evaluated" : value.toLocaleString();
  const metrics = [
    { title: "Transactions", value: stats ? shown(stats.transactions) : "Unavailable", subtitle: `Data source: ${source}`, colors: ["#2C33FF", "#1A1453", "#936FAD"], icon: <BarChart3 className="w-6 h-6 text-[#2C33FF]" /> },
    { title: "Wallets", value: stats ? shown(stats.wallets) : "Unavailable", subtitle: `Data source: ${source}`, colors: ["#00D68F", "#002A24", "#05040B"], icon: <ShieldCheck className="w-6 h-6 text-[#00D68F]" /> },
    { title: "Network observations", value: stats ? shown(stats.network_observations) : "Unavailable", subtitle: `Data source: ${source}`, colors: ["#2C33FF", "#002A24", "#05040B"], icon: <Activity className="w-6 h-6 text-[#2C33FF]" /> },
    { title: "High-priority leads", value: active ? shown(active.high_risk_leads) : "Not evaluated", subtitle: `Data source: ${source}`, colors: ["#ea580c", "#FF4F00", "#7B3FE0"], icon: <ShieldAlert className="w-6 h-6 text-[#ea580c]" /> },
  ];

  return (
    <div className="w-full bg-transparent py-24 px-6 md:px-12 max-w-7xl mx-auto">
      <div className="flex flex-col md:flex-row justify-between items-end mb-16 gap-6">
        <div className="max-w-2xl">
          <div className="inline-flex items-center space-x-2 px-3 py-1 rounded-full bg-emerald-500/10 border border-emerald-500/20 mb-6 backdrop-blur-md">
            <span className="w-2 h-2 rounded-full bg-emerald-500"></span>
            <span className="text-[10px] font-black text-emerald-600 uppercase tracking-widest">Local dataset telemetry</span>
          </div>
          <h2 className="text-5xl md:text-6xl font-black text-emerald-600 leading-[0.9] tracking-tight mb-4">
            Analysis Metrics <br />
            <span className="text-slate-600 uppercase text-3xl md:text-4xl">Network Intelligence Suite</span>
          </h2>
          <p className="text-[#FF4F00]/60 font-medium text-lg leading-relaxed">
          Measured counts from the active local dataset. Missing analysis is shown as unavailable rather than estimated.
          </p>
        </div>
      </div>

      {error && <p role="status" className="mb-4 text-sm text-slate-600">{error}</p>}
      <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
        {metrics.map((metric, index) => (
          <BentoCard
          key={metric.title}
          title={metric.title}
          value={metric.value}
          subtitle={metric.subtitle}
          colors={metric.colors}
          delay={index * 0.1}
          icon={metric.icon}
          />
        ))}
      </div>
    </div>
  );
};

export default ImpactDashboard;

