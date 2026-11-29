import React, { useState, useEffect, useCallback, useRef } from 'react';
import {
  AlertTriangle, ShieldAlert, TrendingUp, TrendingDown, Database,
  CheckCircle2, XCircle, Clock, Search, Filter, RefreshCw, ChevronDown,
  ChevronRight, Eye, AlertOctagon, MapPin, Leaf, Bug, BarChart3,
  Info, Loader2, FileSearch, Activity, Zap, Shield
} from 'lucide-react';
import {
  BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer,
  PieChart, Pie, Cell, Legend
} from 'recharts';
import { api } from '../services/api';

// ─── Constants ────────────────────────────────────────────────────────────
const PRIORITY_CONFIG = {
  Critical: { color: '#dc2626', bg: 'bg-red-50', border: 'border-red-200', text: 'text-red-700', badge: 'bg-red-100 text-red-700 border-red-200', icon: AlertOctagon },
  High:     { color: '#ea580c', bg: 'bg-orange-50', border: 'border-orange-200', text: 'text-orange-700', badge: 'bg-orange-100 text-orange-700 border-orange-200', icon: AlertTriangle },
  Medium:   { color: '#d97706', bg: 'bg-amber-50', border: 'border-amber-200', text: 'text-amber-700', badge: 'bg-amber-100 text-amber-700 border-amber-200', icon: Activity },
  Low:      { color: '#16a34a', bg: 'bg-green-50', border: 'border-green-200', text: 'text-green-700', badge: 'bg-green-100 text-green-700 border-green-200', icon: Info },
  Info:     { color: '#0284c7', bg: 'bg-sky-50', border: 'border-sky-200', text: 'text-sky-700', badge: 'bg-sky-100 text-sky-700 border-sky-200', icon: Info },
};

const TYPE_CONFIG = {
  disease_spike:        { label: 'Disease Spike',        icon: Bug,          color: '#dc2626' },
  geographic_hotspot:   { label: 'Geographic Hotspot',   icon: MapPin,       color: '#ea580c' },
  crop_health_deviation:{ label: 'Crop Health Deviation',icon: Leaf,         color: '#d97706' },
  data_quality:         { label: 'Data Quality',         icon: Database,     color: '#7c3aed' },
  duplicate_pattern:    { label: 'Duplicate Records',    icon: FileSearch,   color: '#0284c7' },
  verification_anomaly: { label: 'Verification Anomaly', icon: Shield,       color: '#059669' },
  statistical_outlier:  { label: 'Statistical Outlier',  icon: Zap,          color: '#6366f1' },
};

const STATUS_OPTIONS = ['New', 'Under Investigation', 'Confirmed', 'False Positive', 'Resolved'];
const STATUS_CONFIG = {
  'New':                { color: 'text-sky-700', bg: 'bg-sky-50 border-sky-200' },
  'Under Investigation':{ color: 'text-amber-700', bg: 'bg-amber-50 border-amber-200' },
  'Confirmed':          { color: 'text-red-700', bg: 'bg-red-50 border-red-200' },
  'False Positive':     { color: 'text-slate-600', bg: 'bg-slate-100 border-slate-200' },
  'Resolved':           { color: 'text-emerald-700', bg: 'bg-emerald-50 border-emerald-200' },
};

const PIE_COLORS = ['#dc2626', '#ea580c', '#d97706', '#16a34a', '#0284c7'];

// ─── Sub-components ────────────────────────────────────────────────────────
function KpiCard({ label, value, sub, icon: Icon, color = '#16a34a', onClick, active }) {
  return (
    <button
      onClick={onClick}
      className={`text-left p-4 rounded-2xl border transition-all cursor-pointer w-full
        ${active ? 'ring-2 ring-offset-1 shadow-md' : 'hover:shadow-md hover:-translate-y-0.5'}
        bg-white border-slate-200`}
      style={active ? { ringColor: color } : {}}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="text-xs font-semibold text-slate-500 uppercase tracking-wider truncate">{label}</p>
          <p className="text-2xl font-black mt-1 tabular-nums" style={{ color }}>{value ?? '—'}</p>
          {sub && <p className="text-xs text-slate-400 mt-0.5">{sub}</p>}
        </div>
        <div className="p-2 rounded-xl shrink-0" style={{ background: color + '18' }}>
          <Icon className="w-5 h-5" style={{ color }} />
        </div>
      </div>
    </button>
  );
}

function PriorityBadge({ priority }) {
  const cfg = PRIORITY_CONFIG[priority] || PRIORITY_CONFIG.Info;
  const Icon = cfg.icon;
  return (
    <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-bold border ${cfg.badge}`}>
      <Icon className="w-3 h-3" />
      {priority}
    </span>
  );
}

function TypeBadge({ type }) {
  const cfg = TYPE_CONFIG[type] || { label: type, color: '#64748b' };
  const Icon = cfg.icon || Info;
  return (
    <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-semibold border bg-slate-50 border-slate-200 text-slate-600">
      <Icon className="w-3 h-3" style={{ color: cfg.color }} />
      {cfg.label || type}
    </span>
  );
}

function StatusBadge({ status }) {
  const cfg = STATUS_CONFIG[status] || STATUS_CONFIG['New'];
  return (
    <span className={`inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold border ${cfg.bg} ${cfg.color}`}>
      {status}
    </span>
  );
}

function AnomalyRow({ anomaly, onClick, isSelected }) {
  const cfg = PRIORITY_CONFIG[anomaly.priority] || PRIORITY_CONFIG.Info;
  return (
    <button
      onClick={() => onClick(anomaly)}
      className={`w-full text-left px-4 py-3.5 border-b border-slate-100 transition-colors cursor-pointer
        ${isSelected ? 'bg-emerald-50/60' : 'hover:bg-slate-50'}`}
    >
      <div className="flex items-start gap-3">
        <div className="w-1 self-stretch rounded-full shrink-0 mt-0.5" style={{ background: cfg.color }} />
        <div className="flex-1 min-w-0">
          <div className="flex flex-wrap items-center gap-2 mb-1">
            <span className="text-sm font-bold text-slate-800 truncate">{anomaly.type_label}</span>
            <PriorityBadge priority={anomaly.priority} />
            <StatusBadge status={anomaly.status || 'New'} />
          </div>
          <p className="text-xs text-slate-500 line-clamp-2">{anomaly.explanation}</p>
          <div className="flex flex-wrap gap-3 mt-1.5 text-[11px] text-slate-400">
            {anomaly.village && anomaly.village !== 'Dataset-wide' && (
              <span className="flex items-center gap-1"><MapPin className="w-3 h-3" />{anomaly.village}</span>
            )}
            {anomaly.crop && anomaly.crop !== 'All Crops' && (
              <span className="flex items-center gap-1"><Leaf className="w-3 h-3" />{anomaly.crop}</span>
            )}
            <span className="flex items-center gap-1 ml-auto font-semibold text-slate-500">
              Score: {anomaly.score}
            </span>
          </div>
        </div>
        <ChevronRight className="w-4 h-4 text-slate-300 shrink-0 mt-1" />
      </div>
    </button>
  );
}

function InvestigationPanel({ anomaly, onStatusUpdate, onClose }) {
  const [status, setStatus] = useState(anomaly.status || 'New');
  const [notes, setNotes] = useState(anomaly.investigation_notes || '');
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const cfg = PRIORITY_CONFIG[anomaly.priority] || PRIORITY_CONFIG.Info;

  const handleSave = async () => {
    setSaving(true);
    try {
      await api.updateAnomalyStatus(anomaly.id, status, notes);
      setSaved(true);
      onStatusUpdate(anomaly.id, status, notes);
      setTimeout(() => setSaved(false), 2000);
    } catch (e) {
      console.error('Status update failed:', e);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="bg-white rounded-2xl border border-slate-200 shadow-sm h-full flex flex-col overflow-hidden">
      {/* Header */}
      <div className="p-4 border-b border-slate-100" style={{ borderLeftColor: cfg.color, borderLeftWidth: 4 }}>
        <div className="flex items-start justify-between gap-2">
          <div>
            <div className="flex flex-wrap gap-2 mb-1">
              <PriorityBadge priority={anomaly.priority} />
              <TypeBadge type={anomaly.type} />
              <StatusBadge status={status} />
            </div>
            <h3 className="text-base font-black text-slate-900 leading-tight">{anomaly.type_label}</h3>
          </div>
          <button onClick={onClose} className="p-1.5 rounded-lg hover:bg-slate-100 text-slate-400 cursor-pointer shrink-0">
            <XCircle className="w-4 h-4" />
          </button>
        </div>
      </div>

      <div className="flex-1 overflow-y-auto p-4 space-y-5">
        {/* Metrics Grid */}
        <div className="grid grid-cols-2 gap-3">
          {[
            { label: 'Observed', value: anomaly.observed_count ?? anomaly.observed_value, unit: anomaly.type === 'disease_spike' ? ' records' : '' },
            { label: 'Expected / Baseline', value: anomaly.expected_value !== undefined ? `${anomaly.expected_value}%` : '—' },
            { label: 'Deviation', value: anomaly.deviation_pct !== undefined ? `${anomaly.deviation_pct > 0 ? '+' : ''}${anomaly.deviation_pct}%` : '—' },
            { label: 'Score', value: `${anomaly.score} / 100` },
          ].map(m => (
            <div key={m.label} className="p-3 rounded-xl bg-slate-50 border border-slate-100">
              <p className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">{m.label}</p>
              <p className="text-lg font-black text-slate-800 mt-0.5">{m.value}{m.unit}</p>
            </div>
          ))}
        </div>

        {/* Location */}
        <div className="space-y-1.5">
          <p className="text-xs font-bold uppercase tracking-wider text-slate-400">Geographic Scope</p>
          <div className="grid grid-cols-3 gap-2">
            {[
              ['District', anomaly.district],
              ['Taluk', anomaly.taluk],
              ['Village', anomaly.village],
            ].map(([k, v]) => (
              <div key={k} className="p-2 rounded-lg bg-slate-50 border border-slate-100">
                <p className="text-[10px] text-slate-400 font-semibold uppercase">{k}</p>
                <p className="text-xs font-bold text-slate-700 mt-0.5 truncate">{v || '—'}</p>
              </div>
            ))}
          </div>
          {anomaly.crop && anomaly.crop !== 'All Crops' && (
            <div className="p-2 rounded-lg bg-emerald-50 border border-emerald-100 inline-flex items-center gap-1.5">
              <Leaf className="w-3.5 h-3.5 text-emerald-600" />
              <span className="text-xs font-bold text-emerald-700">{anomaly.crop}</span>
            </div>
          )}
        </div>

        {/* Detection Method */}
        <div className="p-3 rounded-xl bg-slate-50 border border-slate-100 space-y-2">
          <p className="text-xs font-bold uppercase tracking-wider text-slate-400">Detection Method</p>
          <p className="text-xs text-slate-700 font-semibold">{anomaly.detection_method}</p>
          <div className="flex items-center gap-2">
            <span className="text-[10px] text-slate-400 uppercase font-semibold">Confidence:</span>
            <span className={`text-[11px] font-bold px-1.5 py-0.5 rounded ${
              anomaly.confidence === 'High' ? 'bg-emerald-100 text-emerald-700' :
              anomaly.confidence === 'Medium' ? 'bg-amber-100 text-amber-700' :
              'bg-slate-100 text-slate-600'
            }`}>{anomaly.confidence}</span>
          </div>
        </div>

        {/* Explanation */}
        <div className="space-y-2">
          <p className="text-xs font-bold uppercase tracking-wider text-slate-400">Explanation</p>
          <p className="text-sm text-slate-700 leading-relaxed bg-slate-50 p-3 rounded-xl border border-slate-100">
            {anomaly.explanation}
          </p>
        </div>

        {/* Investigation Steps */}
        {anomaly.recommended_steps?.length > 0 && (
          <div className="space-y-2">
            <p className="text-xs font-bold uppercase tracking-wider text-slate-400">Recommended Investigation Steps</p>
            <ol className="space-y-1.5">
              {anomaly.recommended_steps.map((step, i) => (
                <li key={i} className="flex gap-2 text-xs text-slate-600">
                  <span className="w-5 h-5 rounded-full bg-emerald-100 text-emerald-700 font-bold text-[11px] flex items-center justify-center shrink-0 mt-0.5">{i + 1}</span>
                  <span>{step}</span>
                </li>
              ))}
            </ol>
          </div>
        )}

        {/* Investigation Status */}
        <div className="space-y-2">
          <p className="text-xs font-bold uppercase tracking-wider text-slate-400">Investigation Status</p>
          <select
            value={status}
            onChange={e => setStatus(e.target.value)}
            className="w-full px-3 py-2 rounded-xl border border-slate-200 text-sm font-semibold text-slate-700 bg-white focus:outline-none focus:ring-2 focus:ring-emerald-400 cursor-pointer"
          >
            {STATUS_OPTIONS.map(s => <option key={s} value={s}>{s}</option>)}
          </select>
        </div>

        {/* Notes */}
        <div className="space-y-2">
          <p className="text-xs font-bold uppercase tracking-wider text-slate-400">Investigation Notes</p>
          <textarea
            value={notes}
            onChange={e => setNotes(e.target.value)}
            rows={3}
            placeholder="Add notes about this anomaly investigation..."
            className="w-full px-3 py-2 rounded-xl border border-slate-200 text-sm text-slate-700 bg-white focus:outline-none focus:ring-2 focus:ring-emerald-400 resize-none"
          />
        </div>
      </div>

      {/* Footer */}
      <div className="p-4 border-t border-slate-100">
        <button
          onClick={handleSave}
          disabled={saving}
          className="w-full py-2.5 rounded-xl bg-emerald-600 hover:bg-emerald-500 disabled:opacity-60 text-white font-bold text-sm flex items-center justify-center gap-2 transition-colors cursor-pointer"
        >
          {saving ? <Loader2 className="w-4 h-4 animate-spin" /> : saved ? <CheckCircle2 className="w-4 h-4" /> : <Shield className="w-4 h-4" />}
          {saving ? 'Saving…' : saved ? 'Saved!' : 'Update Status'}
        </button>
      </div>
    </div>
  );
}

// ─── Main Component ─────────────────────────────────────────────────────────
export default function AdminAnomalyDetector() {
  const [summary, setSummary] = useState(null);
  const [anomalies, setAnomalies] = useState([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);
  const [summaryLoading, setSummaryLoading] = useState(true);
  const [selected, setSelected] = useState(null);
  const [filterOpen, setFilterOpen] = useState(false);

  // Filters
  const [district, setDistrict] = useState('');
  const [village, setVillage] = useState('');
  const [crop, setCrop] = useState('');
  const [priority, setPriority] = useState('');
  const [anomalyType, setAnomalyType] = useState('');
  const [priorityFilter, setPriorityFilter] = useState(''); // for KPI click
  const [search, setSearch] = useState('');

  const pageSize = 20;
  const debounceRef = useRef(null);

  const fetchSummary = useCallback(async () => {
    setSummaryLoading(true);
    try {
      const data = await api.getAnomalySummary({ district, village, crop });
      setSummary(data);
    } catch (e) {
      console.error(e);
    } finally {
      setSummaryLoading(false);
    }
  }, [district, village, crop]);

  const fetchAnomalies = useCallback(async (p = 1) => {
    setLoading(true);
    try {
      const data = await api.getAnomalyList({
        district, village, crop,
        priority: priorityFilter || priority,
        anomaly_type: anomalyType,
        page: p, page_size: pageSize
      });
      setAnomalies(data.anomalies || []);
      setTotal(data.total || 0);
    } catch (e) {
      console.error(e);
    } finally {
      setLoading(false);
    }
  }, [district, village, crop, priority, priorityFilter, anomalyType, pageSize]);

  useEffect(() => {
    fetchSummary();
  }, [fetchSummary]);

  useEffect(() => {
    clearTimeout(debounceRef.current);
    debounceRef.current = setTimeout(() => {
      setPage(1);
      fetchAnomalies(1);
    }, 300);
    return () => clearTimeout(debounceRef.current);
  }, [fetchAnomalies]);

  const handleKpiClick = (p) => {
    setPriorityFilter(prev => prev === p ? '' : p);
    setPage(1);
  };

  const handleStatusUpdate = (id, status, notes) => {
    setAnomalies(prev => prev.map(a => a.id === id ? { ...a, status, investigation_notes: notes } : a));
    if (selected?.id === id) setSelected(prev => ({ ...prev, status, investigation_notes: notes }));
    fetchSummary();
  };

  const refresh = () => { fetchSummary(); fetchAnomalies(page); };

  // Chart data
  const priorityChartData = summary ? [
    { name: 'Critical', value: summary.critical, color: '#dc2626' },
    { name: 'High', value: summary.high, color: '#ea580c' },
    { name: 'Medium', value: summary.medium, color: '#d97706' },
    { name: 'Low', value: summary.low, color: '#16a34a' },
  ].filter(d => d.value > 0) : [];

  const typeChartData = summary?.by_type
    ? Object.entries(summary.by_type).map(([type, count]) => ({
        name: TYPE_CONFIG[type]?.label || type,
        count,
        color: TYPE_CONFIG[type]?.color || '#64748b'
      })).sort((a, b) => b.count - a.count)
    : [];

  const filteredLocal = search
    ? anomalies.filter(a =>
        a.type_label?.toLowerCase().includes(search.toLowerCase()) ||
        a.village?.toLowerCase().includes(search.toLowerCase()) ||
        a.crop?.toLowerCase().includes(search.toLowerCase()) ||
        a.explanation?.toLowerCase().includes(search.toLowerCase())
      )
    : anomalies;

  return (
    <div className="min-h-screen bg-slate-50/70 pb-16">
      {/* Header */}
      <div className="bg-white border-b border-slate-200 shadow-xs sticky top-0 z-10">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-3.5 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <div className="p-2 rounded-xl bg-red-50 border border-red-100">
              <ShieldAlert className="w-5 h-5 text-red-600" />
            </div>
            <div>
              <h2 className="text-base font-black text-slate-900 tracking-tight">Agricultural Anomaly Detector</h2>
              <p className="text-xs text-slate-500">Evidence-based statistical anomaly detection</p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <button onClick={refresh} className="p-2 rounded-xl bg-slate-100 hover:bg-slate-200 text-slate-600 transition-colors cursor-pointer" title="Refresh">
              <RefreshCw className={`w-4 h-4 ${loading || summaryLoading ? 'animate-spin' : ''}`} />
            </button>
            <button
              onClick={() => setFilterOpen(f => !f)}
              className={`px-3 py-2 rounded-xl text-xs font-bold flex items-center gap-1.5 transition-colors cursor-pointer border
                ${filterOpen ? 'bg-emerald-600 text-white border-emerald-700' : 'bg-white text-slate-700 border-slate-200 hover:bg-slate-50'}`}
            >
              <Filter className="w-3.5 h-3.5" />Filters
            </button>
          </div>
        </div>

        {/* Filter Bar */}
        {filterOpen && (
          <div className="border-t border-slate-100 bg-slate-50">
            <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-3 flex flex-wrap gap-3">
              {[
                { label: 'District', value: district, setter: setDistrict, placeholder: 'All Districts' },
                { label: 'Village', value: village, setter: setVillage, placeholder: 'All Villages' },
                { label: 'Crop', value: crop, setter: setCrop, placeholder: 'All Crops' },
              ].map(f => (
                <div key={f.label} className="flex flex-col gap-1">
                  <label className="text-[10px] font-bold uppercase tracking-wider text-slate-400">{f.label}</label>
                  <input
                    value={f.value}
                    onChange={e => f.setter(e.target.value)}
                    placeholder={f.placeholder}
                    className="px-3 py-1.5 rounded-xl border border-slate-200 text-xs font-medium text-slate-700 bg-white focus:outline-none focus:ring-2 focus:ring-emerald-400 w-36"
                  />
                </div>
              ))}
              <div className="flex flex-col gap-1">
                <label className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Anomaly Type</label>
                <select
                  value={anomalyType}
                  onChange={e => setAnomalyType(e.target.value)}
                  className="px-3 py-1.5 rounded-xl border border-slate-200 text-xs font-medium text-slate-700 bg-white focus:outline-none focus:ring-2 focus:ring-emerald-400 cursor-pointer"
                >
                  <option value="">All Types</option>
                  {Object.entries(TYPE_CONFIG).map(([k, v]) => (
                    <option key={k} value={k}>{v.label}</option>
                  ))}
                </select>
              </div>
              <div className="flex flex-col gap-1">
                <label className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Priority</label>
                <select
                  value={priority}
                  onChange={e => setPriority(e.target.value)}
                  className="px-3 py-1.5 rounded-xl border border-slate-200 text-xs font-medium text-slate-700 bg-white focus:outline-none focus:ring-2 focus:ring-emerald-400 cursor-pointer"
                >
                  <option value="">All Priorities</option>
                  {Object.keys(PRIORITY_CONFIG).map(p => <option key={p} value={p}>{p}</option>)}
                </select>
              </div>
              <button
                onClick={() => { setDistrict(''); setVillage(''); setCrop(''); setAnomalyType(''); setPriority(''); setPriorityFilter(''); }}
                className="self-end px-3 py-1.5 rounded-xl border border-slate-200 text-xs font-bold text-slate-600 hover:bg-slate-100 transition-colors cursor-pointer"
              >
                Clear
              </button>
            </div>
          </div>
        )}
      </div>

      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-6 space-y-6">

        {/* KPI Cards */}
        <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-8 gap-3">
          {summaryLoading ? (
            Array.from({ length: 8 }).map((_, i) => (
              <div key={i} className="h-24 rounded-2xl bg-white border border-slate-200 animate-pulse" />
            ))
          ) : summary && [
            { label: 'Total Anomalies', value: summary.total, icon: AlertTriangle, color: '#64748b' },
            { label: 'Critical', value: summary.critical, icon: AlertOctagon, color: '#dc2626', key: 'Critical' },
            { label: 'High', value: summary.high, icon: TrendingUp, color: '#ea580c', key: 'High' },
            { label: 'Medium', value: summary.medium, icon: Activity, color: '#d97706', key: 'Medium' },
            { label: 'Data Quality', value: summary.data_quality_issues, icon: Database, color: '#7c3aed' },
            { label: 'New', value: summary.new, icon: Zap, color: '#0284c7' },
            { label: 'Investigating', value: summary.under_investigation, icon: Eye, color: '#f59e0b' },
            { label: 'Resolved', value: summary.resolved, icon: CheckCircle2, color: '#16a34a' },
          ].map(card => (
            <KpiCard
              key={card.label}
              label={card.label}
              value={card.value}
              icon={card.icon}
              color={card.color}
              onClick={card.key ? () => handleKpiClick(card.key) : undefined}
              active={priorityFilter === card.key}
            />
          ))}
        </div>

        {/* Priority filter indicator */}
        {priorityFilter && (
          <div className="flex items-center gap-2 text-xs font-semibold">
            <span className="text-slate-500">Filtered by:</span>
            <PriorityBadge priority={priorityFilter} />
            <button onClick={() => setPriorityFilter('')} className="text-slate-400 hover:text-slate-600 cursor-pointer">✕ Clear</button>
          </div>
        )}

        {/* Charts Row */}
        {summary && (priorityChartData.length > 0 || typeChartData.length > 0) && (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {/* Priority Pie */}
            {priorityChartData.length > 0 && (
              <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-xs">
                <h3 className="text-xs font-bold uppercase tracking-wider text-slate-500 mb-3 flex items-center gap-1.5">
                  <BarChart3 className="w-4 h-4 text-emerald-600" />Priority Distribution
                </h3>
                <ResponsiveContainer width="100%" height={180}>
                  <PieChart>
                    <Pie data={priorityChartData} dataKey="value" nameKey="name" cx="50%" cy="50%" outerRadius={70} paddingAngle={3}>
                      {priorityChartData.map((entry, i) => (
                        <Cell key={i} fill={entry.color} />
                      ))}
                    </Pie>
                    <Tooltip formatter={(v, n) => [v, n]} />
                    <Legend iconType="circle" iconSize={8} wrapperStyle={{ fontSize: 11 }} />
                  </PieChart>
                </ResponsiveContainer>
              </div>
            )}

            {/* Type Bar Chart */}
            {typeChartData.length > 0 && (
              <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-xs">
                <h3 className="text-xs font-bold uppercase tracking-wider text-slate-500 mb-3 flex items-center gap-1.5">
                  <Activity className="w-4 h-4 text-emerald-600" />Anomaly Types
                </h3>
                <ResponsiveContainer width="100%" height={180}>
                  <BarChart data={typeChartData} layout="vertical" margin={{ left: 10, right: 10 }}>
                    <CartesianGrid strokeDasharray="3 3" horizontal={false} />
                    <XAxis type="number" tick={{ fontSize: 11 }} />
                    <YAxis type="category" dataKey="name" tick={{ fontSize: 10 }} width={110} />
                    <Tooltip />
                    <Bar dataKey="count" radius={[0, 4, 4, 0]}>
                      {typeChartData.map((entry, i) => (
                        <Cell key={i} fill={entry.color} />
                      ))}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              </div>
            )}
          </div>
        )}

        {/* Main List + Detail Panel */}
        <div className={`grid gap-4 ${selected ? 'grid-cols-1 lg:grid-cols-2' : 'grid-cols-1'}`}>
          {/* Anomaly List */}
          <div className="bg-white rounded-2xl border border-slate-200 shadow-xs overflow-hidden">
            <div className="p-4 border-b border-slate-100 flex items-center gap-3">
              <div className="relative flex-1">
                <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
                <input
                  value={search}
                  onChange={e => setSearch(e.target.value)}
                  placeholder="Search anomalies..."
                  className="w-full pl-9 pr-4 py-2 rounded-xl border border-slate-200 text-sm text-slate-700 focus:outline-none focus:ring-2 focus:ring-emerald-400"
                />
              </div>
              <span className="text-xs text-slate-400 font-semibold whitespace-nowrap">{total} detected</span>
            </div>

            {loading ? (
              <div className="p-8 flex items-center justify-center">
                <Loader2 className="w-6 h-6 animate-spin text-emerald-500" />
              </div>
            ) : filteredLocal.length === 0 ? (
              <div className="p-10 flex flex-col items-center gap-3 text-slate-400">
                <ShieldAlert className="w-10 h-10 text-slate-200" />
                <p className="text-sm font-semibold">No anomalies detected</p>
                <p className="text-xs text-center">Adjust filters or run a fresh analysis.</p>
              </div>
            ) : (
              <div className="divide-y divide-slate-100">
                {filteredLocal.map(a => (
                  <AnomalyRow
                    key={a.id}
                    anomaly={a}
                    onClick={a => setSelected(prev => prev?.id === a.id ? null : a)}
                    isSelected={selected?.id === a.id}
                  />
                ))}
              </div>
            )}

            {/* Pagination */}
            {total > pageSize && (
              <div className="p-3 border-t border-slate-100 flex items-center justify-between">
                <button
                  disabled={page <= 1}
                  onClick={() => { setPage(p => p - 1); fetchAnomalies(page - 1); }}
                  className="px-3 py-1.5 rounded-xl text-xs font-bold border border-slate-200 disabled:opacity-40 hover:bg-slate-50 cursor-pointer"
                >
                  Previous
                </button>
                <span className="text-xs text-slate-500">
                  Page {page} of {Math.ceil(total / pageSize)}
                </span>
                <button
                  disabled={page >= Math.ceil(total / pageSize)}
                  onClick={() => { setPage(p => p + 1); fetchAnomalies(page + 1); }}
                  className="px-3 py-1.5 rounded-xl text-xs font-bold border border-slate-200 disabled:opacity-40 hover:bg-slate-50 cursor-pointer"
                >
                  Next
                </button>
              </div>
            )}
          </div>

          {/* Investigation Panel */}
          {selected && (
            <div className="lg:sticky lg:top-20 self-start">
              <InvestigationPanel
                anomaly={selected}
                onStatusUpdate={handleStatusUpdate}
                onClose={() => setSelected(null)}
              />
            </div>
          )}
        </div>

        {/* Detection methodology note */}
        <div className="p-4 rounded-2xl border border-slate-200 bg-white">
          <p className="text-[11px] text-slate-400 font-medium">
            <span className="font-bold text-slate-500">Detection methodology:</span> Modified Z-score (MAD-based) for village/crop rates; 
            IQR upper fence for geographic hotspots; ratio comparison for health deviations; 
            rule-based checks for data quality; exact-match for duplicates. 
            Anomaly scores range 0–100 and determine priority (Critical ≥80, High ≥60, Medium ≥40, Low ≥20). 
            An anomaly represents an unusual statistical pattern — not a confirmed agricultural emergency.
          </p>
        </div>
      </div>
    </div>
  );
}
