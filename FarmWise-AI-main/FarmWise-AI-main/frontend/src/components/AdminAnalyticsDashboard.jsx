import React, { useState, useEffect } from 'react';
import {
  BarChart3, TrendingUp, AlertTriangle, ShieldCheck, Leaf,
  MapPin, Activity, Users, Loader2, RefreshCw
} from 'lucide-react';
import { api } from '../services/api';

function MetricCard({ label, value, sub, color = 'emerald', icon: Icon }) {
  const colors = {
    emerald: 'bg-emerald-50 border-emerald-200 text-emerald-700',
    rose: 'bg-rose-50 border-rose-200 text-rose-700',
    amber: 'bg-amber-50 border-amber-200 text-amber-700',
    blue: 'bg-blue-50 border-blue-200 text-blue-700',
    slate: 'bg-slate-50 border-slate-200 text-slate-700',
  };
  return (
    <div className={`rounded-2xl border p-4 ${colors[color]}`}>
      <div className="flex items-start justify-between gap-2">
        <div>
          <p className="text-xs font-semibold uppercase tracking-wider opacity-70">{label}</p>
          <p className="text-2xl font-black mt-1 tabular-nums">{value?.toLocaleString() ?? '—'}</p>
          {sub && <p className="text-xs mt-0.5 opacity-60">{sub}</p>}
        </div>
        {Icon && (
          <div className="w-9 h-9 rounded-xl bg-white/60 flex items-center justify-center shrink-0">
            <Icon className="w-5 h-5" />
          </div>
        )}
      </div>
    </div>
  );
}

function HealthBar({ distribution }) {
  if (!distribution) return null;
  const order = ['Healthy', 'Moderate', 'Critical', 'Health Data Unavailable', 'Unknown'];
  const colorMap = {
    Healthy: '#10b981',
    Moderate: '#f59e0b',
    Critical: '#ef4444',
    'Health Data Unavailable': '#94a3b8',
    Unknown: '#94a3b8',
  };
  const total = Object.values(distribution).reduce((a, b) => a + b, 0) || 1;
  return (
    <div className="space-y-1.5">
      {order.filter(k => distribution[k] > 0).map(k => (
        <div key={k} className="flex items-center gap-2 text-xs">
          <div className="w-24 shrink-0 text-slate-600 truncate">{k}</div>
          <div className="flex-1 bg-slate-100 rounded-full h-2 overflow-hidden">
            <div
              className="h-full rounded-full transition-all"
              style={{ width: `${(distribution[k] / total) * 100}%`, backgroundColor: colorMap[k] || '#94a3b8' }}
            />
          </div>
          <div className="w-12 text-right font-mono font-semibold text-slate-700">{distribution[k].toLocaleString()}</div>
        </div>
      ))}
    </div>
  );
}

function CropBarChart({ data }) {
  if (!data || !data.length) return <p className="text-xs text-slate-400">No data.</p>;
  const max = Math.max(...data.map(d => d.count));
  return (
    <div className="space-y-1">
      {data.slice(0, 10).map(d => (
        <div key={d.crop} className="flex items-center gap-2 text-xs">
          <div className="w-32 shrink-0 truncate text-slate-600">{d.crop}</div>
          <div className="flex-1 bg-slate-100 rounded-full h-2 overflow-hidden">
            <div
              className="h-full bg-emerald-500 rounded-full transition-all"
              style={{ width: `${(d.count / max) * 100}%` }}
            />
          </div>
          <div className="w-12 text-right font-mono font-semibold text-slate-700">{d.count.toLocaleString()}</div>
        </div>
      ))}
    </div>
  );
}

function VerificationPills({ distribution }) {
  if (!distribution) return null;
  const colorMap = {
    Verified: 'bg-emerald-100 text-emerald-800',
    'Not Verified': 'bg-orange-100 text-orange-800',
    Rejected: 'bg-slate-200 text-slate-700',
  };
  return (
    <div className="flex flex-wrap gap-2">
      {Object.entries(distribution).map(([k, v]) => (
        <span key={k} className={`px-3 py-1.5 rounded-xl text-xs font-semibold ${colorMap[k] || 'bg-slate-100 text-slate-700'}`}>
          {k}: {v.toLocaleString()}
        </span>
      ))}
    </div>
  );
}

function CriticalVillageTable({ villages }) {
  if (!villages || !villages.length) return <p className="text-xs text-slate-400">No data.</p>;
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-xs">
        <thead>
          <tr className="text-slate-400 uppercase text-[10px] font-bold border-b border-slate-100">
            <th className="text-left pb-2 pr-3">Village</th>
            <th className="text-right pb-2 pr-3">Total</th>
            <th className="text-right pb-2">Critical</th>
          </tr>
        </thead>
        <tbody>
          {villages.map((v, i) => (
            <tr key={i} className="border-b border-slate-50 hover:bg-slate-50">
              <td className="py-1.5 pr-3 font-medium text-slate-800">{v.village}</td>
              <td className="py-1.5 pr-3 text-right tabular-nums text-slate-600">{v.total.toLocaleString()}</td>
              <td className="py-1.5 text-right tabular-nums font-bold text-rose-600">{v.critical.toLocaleString()}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function AdminAnalyticsDashboard() {
  const [analytics, setAnalytics] = useState(null);
  const [fraudData, setFraudData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const fetchData = async () => {
    setLoading(true);
    setError(null);
    try {
      const [analyticsRes, fraudRes] = await Promise.allSettled([
        api.getAdminAnalyticsSummary(),
        api.getAdminFraudAnalytics(),
      ]);
      if (analyticsRes.status === 'fulfilled') setAnalytics(analyticsRes.value);
      if (fraudRes.status === 'fulfilled') setFraudData(fraudRes.value);
    } catch (e) {
      setError('Failed to load analytics. Backend may be initializing.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { fetchData(); }, []);

  if (loading) return (
    <div className="flex items-center gap-3 py-8 justify-center text-slate-500">
      <Loader2 className="w-5 h-5 animate-spin" />
      <span className="text-sm">Loading admin analytics...</span>
    </div>
  );

  if (error) return (
    <div className="p-4 bg-rose-50 border border-rose-200 rounded-2xl text-sm text-rose-700">{error}</div>
  );

  const farms = analytics?.farm_statistics || {};
  const crops = analytics?.crop_distribution || [];
  const health = analytics?.health_distribution || {};
  const verification = analytics?.verification_distribution || {};
  const priority = analytics?.priority_distribution || {};
  const criticalVillages = analytics?.top_critical_villages || [];
  const diseases = analytics?.disease_distribution || [];

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-base font-black text-slate-900 flex items-center gap-2">
            <BarChart3 className="w-5 h-5 text-emerald-600" />
            Admin Intelligence Dashboard
          </h2>
          <p className="text-xs text-slate-500 mt-0.5">
            Real-time agricultural analytics — {analytics?.generated_at ? new Date(analytics.generated_at).toLocaleString() : ''}
          </p>
        </div>
        <button
          onClick={fetchData}
          className="flex items-center gap-1.5 text-xs font-semibold text-slate-600 hover:text-emerald-700 bg-slate-100 hover:bg-emerald-50 px-3 py-1.5 rounded-xl transition-colors"
        >
          <RefreshCw className="w-3.5 h-3.5" />
          Refresh
        </button>
      </div>

      {/* Farm KPI Row */}
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3">
        <MetricCard icon={Users} label="Total Farms" value={farms.total_farms} color="emerald" />
        <MetricCard icon={ShieldCheck} label="Verified" value={farms.verified_farms} color="blue" />
        <MetricCard icon={AlertTriangle} label="Unverified" value={farms.unverified_farms} color="amber" />
        <MetricCard icon={Activity} label="High Priority" value={priority['HIGH'] ?? 0} color="rose" />
        <MetricCard icon={Leaf} label="Crop Types" value={crops.length} color="slate" />
      </div>

      {/* Health + Verification Row */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-xs">
          <h3 className="text-xs font-bold uppercase tracking-wider text-slate-500 mb-3 flex items-center gap-1.5">
            <Activity className="w-4 h-4 text-emerald-600" /> Farm Health Distribution
          </h3>
          <HealthBar distribution={health} />
        </div>
        <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-xs">
          <h3 className="text-xs font-bold uppercase tracking-wider text-slate-500 mb-3 flex items-center gap-1.5">
            <ShieldCheck className="w-4 h-4 text-blue-600" /> Verification Status
          </h3>
          <VerificationPills distribution={verification} />
          <div className="mt-3 grid grid-cols-2 gap-2">
            {fraudData && (
              <>
                <div className="bg-orange-50 rounded-xl p-3 text-xs text-center border border-orange-100">
                  <p className="font-black text-orange-700 text-lg">{fraudData.gps_mismatch_count}</p>
                  <p className="text-orange-600">GPS Mismatches</p>
                </div>
                <div className="bg-rose-50 rounded-xl p-3 text-xs text-center border border-rose-100">
                  <p className="font-black text-rose-700 text-lg">{fraudData.duplicate_image_count}</p>
                  <p className="text-rose-600">Duplicate Images</p>
                </div>
              </>
            )}
          </div>
        </div>
      </div>

      {/* Crop Distribution */}
      <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-xs">
        <h3 className="text-xs font-bold uppercase tracking-wider text-slate-500 mb-3 flex items-center gap-1.5">
          <Leaf className="w-4 h-4 text-emerald-600" /> Crop Distribution
        </h3>
        <CropBarChart data={crops} />
      </div>

      {/* Critical Villages + Disease */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-xs">
          <h3 className="text-xs font-bold uppercase tracking-wider text-slate-500 mb-3 flex items-center gap-1.5">
            <MapPin className="w-4 h-4 text-rose-600" /> Top Critical Villages
          </h3>
          <CriticalVillageTable villages={criticalVillages} />
        </div>
        <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-xs">
          <h3 className="text-xs font-bold uppercase tracking-wider text-slate-500 mb-3 flex items-center gap-1.5">
            <AlertTriangle className="w-4 h-4 text-amber-600" /> Disease & Pest Distribution
          </h3>
          {diseases.length === 0 ? (
            <p className="text-xs text-slate-400">No disease data available.</p>
          ) : (
            <div className="space-y-1.5">
              {diseases.map(d => (
                <div key={d.disease} className="flex items-center justify-between text-xs">
                  <span className="text-slate-700 truncate max-w-[70%]">{d.disease}</span>
                  <span className="font-mono font-bold text-amber-700 ml-2">{d.count}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
