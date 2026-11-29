import React, { useState, useEffect, useCallback, useRef } from 'react';
import {
  FlaskConical, Download, RotateCcw, Plus, Trash2, TrendingUp, TrendingDown,
  Minus, Info, Loader2, ChevronDown, BarChart3, ArrowRightLeft, Leaf,
  AlertTriangle, CheckCircle2, Database, Shield, Activity, Zap, Eye
} from 'lucide-react';
import {
  BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer,
  Legend, ReferenceLine
} from 'recharts';
import { api } from '../services/api';

// ─── Constants ─────────────────────────────────────────────────────────────
const SIM_LABEL = '⚠ SIMULATION — NOT REAL AGRICULTURAL DATA';

const SCENARIO_PRESETS = [
  {
    id: 'A', name: 'Disease Increase (+20%)', description: 'Simulate a 20% increase in disease and pest reports.',
    params: { disease_change_pct: 20, health_change_pct: 10, survey_change_pct: 0, verification_change_pct: 0 }
  },
  {
    id: 'B', name: 'Disease Reduction (-30%)', description: 'Simulate a 30% reduction in disease and pest reports through intervention.',
    params: { disease_change_pct: -30, health_change_pct: -15, survey_change_pct: 0, verification_change_pct: 0 }
  },
  {
    id: 'C', name: 'Survey Coverage +25%', description: 'Simulate expanded survey coverage with 25% more records.',
    params: { disease_change_pct: 0, health_change_pct: 0, survey_change_pct: 25, verification_change_pct: 0 }
  },
  {
    id: 'D', name: 'Verification Improvement +40%', description: 'Simulate a 40% increase in verified records.',
    params: { disease_change_pct: 0, health_change_pct: 0, survey_change_pct: 0, verification_change_pct: 40 }
  },
  {
    id: 'E', name: 'High Disease Concentration', description: 'Simulate a severe disease outbreak (+80%) with health deterioration.',
    params: { disease_change_pct: 80, health_change_pct: 50, survey_change_pct: 10, verification_change_pct: -20 }
  },
  {
    id: 'F', name: 'Custom Scenario', description: 'Configure your own simulation parameters.',
    params: { disease_change_pct: 0, health_change_pct: 0, survey_change_pct: 0, verification_change_pct: 0 }
  },
];

// ─── Helpers ────────────────────────────────────────────────────────────────
function deltaColor(delta) {
  if (delta > 0) return 'text-red-600';
  if (delta < 0) return 'text-emerald-600';
  return 'text-slate-500';
}

function deltaIcon(delta) {
  if (delta > 0) return <TrendingUp className="w-3.5 h-3.5 text-red-500" />;
  if (delta < 0) return <TrendingDown className="w-3.5 h-3.5 text-emerald-500" />;
  return <Minus className="w-3.5 h-3.5 text-slate-400" />;
}

function fmtPct(val) {
  if (val === null || val === undefined) return '—';
  return `${val > 0 ? '+' : ''}${Number(val).toFixed(1)}%`;
}

function fmtNum(val) {
  if (val === null || val === undefined) return '—';
  return Number(val).toLocaleString();
}

// ─── Sub-components ─────────────────────────────────────────────────────────
function SimBanner() {
  return (
    <div className="flex items-center gap-2 px-4 py-2 rounded-xl border border-amber-300 bg-amber-50 text-amber-800 text-xs font-bold tracking-wide">
      <AlertTriangle className="w-4 h-4 text-amber-500 shrink-0" />
      {SIM_LABEL}
    </div>
  );
}

function BaselineCard({ label, value, pct, icon: Icon, color = '#16a34a' }) {
  return (
    <div className="p-3 rounded-xl border border-slate-200 bg-white">
      <div className="flex items-center justify-between gap-2 mb-1">
        <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">{label}</span>
        <div className="p-1 rounded-lg" style={{ background: color + '18' }}>
          <Icon className="w-3.5 h-3.5" style={{ color }} />
        </div>
      </div>
      <p className="text-xl font-black text-slate-800 tabular-nums">{fmtNum(value)}</p>
      {pct !== undefined && pct !== null && (
        <p className="text-xs text-slate-400 mt-0.5">{pct.toFixed(1)}% of total</p>
      )}
    </div>
  );
}

function ComparisonCard({ label, baseline, simulated, delta, changePct, highlight = false }) {
  const isPositive = delta > 0;
  const isNegative = delta < 0;
  return (
    <div className={`p-3 rounded-xl border ${highlight ? 'border-amber-300 bg-amber-50/40' : 'border-slate-200 bg-white'}`}>
      <p className="text-[10px] font-bold uppercase tracking-wider text-slate-400 mb-2">{label}</p>
      <div className="grid grid-cols-3 gap-2">
        <div>
          <p className="text-[10px] text-slate-400 font-semibold uppercase">Baseline</p>
          <p className="text-base font-black text-slate-700 tabular-nums">{fmtNum(baseline)}</p>
          <p className="text-[10px] text-slate-400">Real data</p>
        </div>
        <div>
          <p className="text-[10px] text-amber-600 font-semibold uppercase">Simulated</p>
          <p className="text-base font-black text-amber-700 tabular-nums">{fmtNum(simulated)}</p>
          <p className="text-[10px] text-amber-500">Hypothetical</p>
        </div>
        <div>
          <p className="text-[10px] text-slate-400 font-semibold uppercase">Change</p>
          <p className={`text-base font-black tabular-nums ${delta > 0 ? 'text-red-600' : delta < 0 ? 'text-emerald-600' : 'text-slate-500'}`}>
            {delta >= 0 ? '+' : ''}{fmtNum(delta)}
          </p>
          <p className={`text-[10px] font-bold ${delta > 0 ? 'text-red-500' : delta < 0 ? 'text-emerald-500' : 'text-slate-400'}`}>
            {fmtPct(changePct)}
          </p>
        </div>
      </div>
    </div>
  );
}

function SliderParam({ label, value, onChange, min = -100, max = 500, step = 5, unit = '%' }) {
  const isZero = value === 0;
  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between">
        <label className="text-xs font-bold text-slate-600">{label}</label>
        <div className="flex items-center gap-1.5">
          <input
            type="number"
            value={value}
            min={min}
            max={max}
            step={step}
            onChange={e => onChange(Number(e.target.value))}
            className="w-20 px-2 py-1 rounded-lg border border-slate-200 text-xs font-bold text-slate-700 text-right focus:outline-none focus:ring-2 focus:ring-emerald-400"
          />
          <span className="text-xs text-slate-400 font-semibold">{unit}</span>
        </div>
      </div>
      <div className="relative">
        <input
          type="range"
          min={min}
          max={max}
          step={step}
          value={value}
          onChange={e => onChange(Number(e.target.value))}
          className="w-full h-2 rounded-full appearance-none cursor-pointer accent-emerald-500"
          style={{ background: `linear-gradient(to right, ${value < 0 ? '#16a34a' : '#dc2626'} 0%, ${value < 0 ? '#16a34a' : '#dc2626'} ${((value - min) / (max - min)) * 100}%, #e2e8f0 ${((value - min) / (max - min)) * 100}%, #e2e8f0 100%)` }}
        />
        {!isZero && (
          <div className="absolute left-1/2 top-1/2 -translate-y-1/2 w-px h-3 bg-slate-400 opacity-50" style={{ left: `${((0 - min) / (max - min)) * 100}%` }} />
        )}
      </div>
      <div className="flex justify-between text-[10px] text-slate-400">
        <span>{min}{unit}</span>
        <span className={`font-bold ${!isZero ? (value > 0 ? 'text-red-500' : 'text-emerald-600') : 'text-slate-400'}`}>
          {value === 0 ? 'No change' : `${value > 0 ? '+' : ''}${value}${unit}`}
        </span>
        <span>+{max}{unit}</span>
      </div>
    </div>
  );
}

// ─── Main Component ──────────────────────────────────────────────────────────
export default function AdminImpactSimulator() {
  // Scope
  const [district, setDistrict] = useState('');
  const [taluk, setTaluk] = useState('');
  const [village, setVillage] = useState('');
  const [crop, setCrop] = useState('');

  // Baseline
  const [baseline, setBaseline] = useState(null);
  const [baselineLoading, setBaselineLoading] = useState(false);

  // Parameters
  const [diseaseChangePct, setDiseaseChangePct] = useState(0);
  const [healthChangePct, setHealthChangePct] = useState(0);
  const [surveyChangePct, setSurveyChangePct] = useState(0);
  const [verificationChangePct, setVerificationChangePct] = useState(0);
  const [scenarioName, setScenarioName] = useState('Custom Scenario');
  const [scenarioDesc, setScenarioDesc] = useState('');

  // Simulation result
  const [simResult, setSimResult] = useState(null);
  const [simLoading, setSimLoading] = useState(false);

  // Comparison
  const [savedScenarios, setSavedScenarios] = useState([]);
  const [showComparison, setShowComparison] = useState(false);

  const simDebounce = useRef(null);

  // Load baseline
  const loadBaseline = useCallback(async () => {
    setBaselineLoading(true);
    setSimResult(null);
    try {
      const data = await api.getSimulatorBaseline({ district, taluk, village, crop });
      setBaseline(data);
    } catch (e) {
      console.error(e);
    } finally {
      setBaselineLoading(false);
    }
  }, [district, taluk, village, crop]);

  useEffect(() => { loadBaseline(); }, [loadBaseline]);

  // Auto-run simulation when params change
  useEffect(() => {
    if (!baseline || baseline.is_empty) return;
    clearTimeout(simDebounce.current);
    simDebounce.current = setTimeout(async () => {
      setSimLoading(true);
      try {
        const result = await api.runSimulation({
          baseline,
          disease_change_pct: diseaseChangePct,
          health_change_pct: healthChangePct,
          survey_change_pct: surveyChangePct,
          verification_change_pct: verificationChangePct,
          scenario_name: scenarioName,
          scenario_description: scenarioDesc,
        });
        setSimResult(result);
      } catch (e) {
        console.error(e);
      } finally {
        setSimLoading(false);
      }
    }, 500);
    return () => clearTimeout(simDebounce.current);
  }, [baseline, diseaseChangePct, healthChangePct, surveyChangePct, verificationChangePct, scenarioName, scenarioDesc]);

  const applyPreset = (preset) => {
    setScenarioName(preset.name);
    setScenarioDesc(preset.description);
    setDiseaseChangePct(preset.params.disease_change_pct);
    setHealthChangePct(preset.params.health_change_pct);
    setSurveyChangePct(preset.params.survey_change_pct);
    setVerificationChangePct(preset.params.verification_change_pct);
  };

  const resetParams = () => {
    setDiseaseChangePct(0); setHealthChangePct(0);
    setSurveyChangePct(0); setVerificationChangePct(0);
    setScenarioName('Custom Scenario'); setScenarioDesc('');
  };

  const saveScenario = () => {
    if (!simResult) return;
    setSavedScenarios(prev => {
      if (prev.length >= 6) return prev; // max 6 scenarios
      return [...prev, { ...simResult, id: Date.now(), scenario_name: scenarioName || 'Scenario ' + (prev.length + 1) }];
    });
  };

  const removeScenario = (id) => setSavedScenarios(prev => prev.filter(s => s.id !== id));

  // Chart data for Before/After
  const barChartData = simResult ? [
    {
      name: 'Disease Reports',
      baseline: simResult.disease_total?.baseline ?? 0,
      simulated: simResult.disease_total?.simulated ?? 0,
    },
    {
      name: 'Critical Health',
      baseline: simResult.critical_records?.baseline ?? 0,
      simulated: simResult.critical_records?.simulated ?? 0,
    },
    {
      name: 'Healthy Records',
      baseline: simResult.healthy_records?.baseline ?? 0,
      simulated: simResult.healthy_records?.simulated ?? 0,
    },
    {
      name: 'Verified',
      baseline: simResult.verified_records?.baseline ?? 0,
      simulated: simResult.verified_records?.simulated ?? 0,
    },
  ] : [];

  const exportScenario = () => {
    if (!simResult) return;
    const data = {
      scenario_name: scenarioName,
      scenario_description: scenarioDesc,
      simulation_label: SIM_LABEL,
      generated_at: new Date().toISOString(),
      baseline_scope: simResult.baseline_scope,
      baseline_total: simResult.baseline_total,
      parameters: simResult.parameters,
      results: {
        total_records: simResult.total_records,
        disease_total: simResult.disease_total,
        critical_records: simResult.critical_records,
        healthy_records: simResult.healthy_records,
        verified_records: simResult.verified_records,
        disease_pct: simResult.disease_pct,
        critical_pct: simResult.critical_pct,
        healthy_pct: simResult.healthy_pct,
        verified_pct: simResult.verified_pct,
      },
      assumptions: simResult.assumptions,
      formula_notes: simResult.formula_notes,
      interpretation: simResult.interpretation,
      limitations: simResult.limitations,
    };
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${scenarioName.replace(/\s+/g, '_')}_${new Date().toISOString().slice(0, 10)}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="min-h-screen bg-slate-50/70 pb-16">
      {/* Header */}
      <div className="bg-white border-b border-slate-200 shadow-xs sticky top-0 z-10">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-3.5 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <div className="p-2 rounded-xl bg-blue-50 border border-blue-100">
              <FlaskConical className="w-5 h-5 text-blue-600" />
            </div>
            <div>
              <h2 className="text-base font-black text-slate-900 tracking-tight">Agricultural Impact Simulator</h2>
              <p className="text-xs text-slate-500">Safe, deterministic scenario planning — never modifies real data</p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <button onClick={resetParams} className="px-3 py-2 rounded-xl border border-slate-200 text-xs font-bold text-slate-600 hover:bg-slate-50 flex items-center gap-1.5 cursor-pointer transition-colors">
              <RotateCcw className="w-3.5 h-3.5" />Reset
            </button>
            {simResult && (
              <>
                <button onClick={saveScenario} disabled={savedScenarios.length >= 6} className="px-3 py-2 rounded-xl border border-blue-200 bg-blue-50 text-xs font-bold text-blue-700 hover:bg-blue-100 flex items-center gap-1.5 cursor-pointer disabled:opacity-50 transition-colors">
                  <Plus className="w-3.5 h-3.5" />Save Scenario
                </button>
                <button onClick={exportScenario} className="px-3 py-2 rounded-xl border border-emerald-200 bg-emerald-50 text-xs font-bold text-emerald-700 hover:bg-emerald-100 flex items-center gap-1.5 cursor-pointer transition-colors">
                  <Download className="w-3.5 h-3.5" />Export JSON
                </button>
              </>
            )}
            {savedScenarios.length > 0 && (
              <button onClick={() => setShowComparison(c => !c)} className={`px-3 py-2 rounded-xl text-xs font-bold flex items-center gap-1.5 cursor-pointer transition-colors border
                ${showComparison ? 'bg-blue-600 text-white border-blue-700' : 'border-slate-200 text-slate-600 hover:bg-slate-50'}`}>
                <ArrowRightLeft className="w-3.5 h-3.5" />Compare ({savedScenarios.length})
              </button>
            )}
          </div>
        </div>
      </div>

      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-6 space-y-6">
        <SimBanner />

        {/* Scope Selector */}
        <div className="bg-white rounded-2xl border border-slate-200 shadow-xs p-4 space-y-4">
          <h3 className="text-xs font-bold uppercase tracking-wider text-slate-500 flex items-center gap-1.5">
            <Database className="w-4 h-4 text-blue-500" />Baseline Data Scope
          </h3>
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
            {[
              { label: 'District', value: district, setter: setDistrict, placeholder: 'All Districts' },
              { label: 'Taluk', value: taluk, setter: setTaluk, placeholder: 'All Taluks' },
              { label: 'Village', value: village, setter: setVillage, placeholder: 'All Villages' },
              { label: 'Crop', value: crop, setter: setCrop, placeholder: 'All Crops' },
            ].map(f => (
              <div key={f.label} className="flex flex-col gap-1">
                <label className="text-[10px] font-bold uppercase tracking-wider text-slate-400">{f.label}</label>
                <input
                  value={f.value}
                  onChange={e => f.setter(e.target.value)}
                  placeholder={f.placeholder}
                  className="px-3 py-2 rounded-xl border border-slate-200 text-sm text-slate-700 bg-white focus:outline-none focus:ring-2 focus:ring-blue-400"
                />
              </div>
            ))}
          </div>
        </div>

        {/* Baseline Metrics */}
        <div className="bg-white rounded-2xl border border-slate-200 shadow-xs p-4 space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-xs font-bold uppercase tracking-wider text-slate-500 flex items-center gap-1.5">
              <Shield className="w-4 h-4 text-emerald-500" />
              Real Baseline Data
              <span className="px-1.5 py-0.5 rounded bg-emerald-100 text-emerald-700 text-[10px] font-bold ml-1">READ-ONLY</span>
            </h3>
            {baselineLoading && <Loader2 className="w-4 h-4 animate-spin text-blue-400" />}
          </div>

          {baseline?.is_empty ? (
            <div className="p-6 text-center text-slate-400">
              <Database className="w-8 h-8 mx-auto mb-2 text-slate-200" />
              <p className="text-sm font-semibold">No records match the selected scope.</p>
              <p className="text-xs mt-1">Adjust the district, village, or crop filter above.</p>
            </div>
          ) : baseline ? (
            <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-6 gap-3">
              <BaselineCard label="Total Records" value={baseline.total_records} icon={Database} color="#3b82f6" />
              <BaselineCard label="Healthy" value={baseline.healthy_records} pct={baseline.healthy_pct} icon={CheckCircle2} color="#16a34a" />
              <BaselineCard label="Critical" value={baseline.critical_records} pct={baseline.critical_pct} icon={AlertTriangle} color="#dc2626" />
              <BaselineCard label="Disease/Pest" value={baseline.disease_detected + baseline.pest_detected} pct={baseline.disease_pct} icon={Activity} color="#ea580c" />
              <BaselineCard label="Verified" value={baseline.verified_records} pct={baseline.verified_pct} icon={Shield} color="#059669" />
              <BaselineCard label="Villages" value={baseline.affected_villages} icon={Zap} color="#7c3aed" />
            </div>
          ) : (
            <div className="h-20 flex items-center justify-center">
              <Loader2 className="w-5 h-5 animate-spin text-blue-400" />
            </div>
          )}
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          {/* Parameters Panel */}
          <div className="space-y-4">
            {/* Presets */}
            <div className="bg-white rounded-2xl border border-slate-200 shadow-xs p-4 space-y-3">
              <h3 className="text-xs font-bold uppercase tracking-wider text-slate-500 flex items-center gap-1.5">
                <FlaskConical className="w-4 h-4 text-blue-500" />Scenario Presets
              </h3>
              <div className="grid grid-cols-3 gap-2">
                {SCENARIO_PRESETS.map(p => (
                  <button
                    key={p.id}
                    onClick={() => applyPreset(p)}
                    title={p.description}
                    className={`px-2.5 py-2 rounded-xl border text-xs font-bold text-left transition-all cursor-pointer
                      ${scenarioName === p.name
                        ? 'border-blue-400 bg-blue-50 text-blue-700 shadow-sm'
                        : 'border-slate-200 text-slate-600 hover:bg-slate-50'}`}
                  >
                    <span className="font-black text-blue-500 mr-1">{p.id}</span>
                    <span className="line-clamp-2">{p.name.replace(/\(.*?\)/, '').trim()}</span>
                  </button>
                ))}
              </div>
            </div>

            {/* Controls */}
            <div className="bg-white rounded-2xl border border-slate-200 shadow-xs p-4 space-y-5">
              <div className="space-y-2">
                <label className="text-[10px] font-bold uppercase tracking-wider text-slate-400">Scenario Name</label>
                <input
                  value={scenarioName}
                  onChange={e => setScenarioName(e.target.value)}
                  className="w-full px-3 py-2 rounded-xl border border-slate-200 text-sm text-slate-700 focus:outline-none focus:ring-2 focus:ring-blue-400"
                />
              </div>
              <SliderParam
                label="Disease Reporting Change"
                value={diseaseChangePct}
                onChange={setDiseaseChangePct}
                min={-100} max={500} step={5}
              />
              <SliderParam
                label="Crop Health Deterioration (Critical +)"
                value={healthChangePct}
                onChange={setHealthChangePct}
                min={-100} max={300} step={5}
              />
              <SliderParam
                label="Survey Volume Change"
                value={surveyChangePct}
                onChange={setSurveyChangePct}
                min={-80} max={300} step={5}
              />
              <SliderParam
                label="Verification Coverage Change"
                value={verificationChangePct}
                onChange={setVerificationChangePct}
                min={-100} max={200} step={5}
              />
            </div>
          </div>

          {/* Results Panel */}
          <div className="space-y-4">
            {simLoading && (
              <div className="h-12 flex items-center justify-center gap-2 text-blue-500 text-sm font-semibold">
                <Loader2 className="w-5 h-5 animate-spin" />Running simulation…
              </div>
            )}

            {simResult && !simResult.error && (
              <>
                <div className="bg-white rounded-2xl border border-amber-200 shadow-xs p-4 space-y-3">
                  <h3 className="text-xs font-bold uppercase tracking-wider text-amber-600 flex items-center gap-1.5">
                    <FlaskConical className="w-4 h-4" />Simulation Results
                    <span className="ml-auto text-[10px] text-amber-500 font-bold normal-case">Hypothetical only</span>
                  </h3>
                  <div className="space-y-3">
                    {[
                      { label: 'Total Records (Survey Volume)', key: 'total_records', highlight: surveyChangePct !== 0 },
                      { label: 'Disease + Pest Reports', key: 'disease_total', highlight: diseaseChangePct !== 0 },
                      { label: 'Critical Health Records', key: 'critical_records', highlight: healthChangePct !== 0 },
                      { label: 'Healthy Records', key: 'healthy_records', highlight: healthChangePct !== 0 },
                      { label: 'Verified Records', key: 'verified_records', highlight: verificationChangePct !== 0 },
                    ].map(item => {
                      const d = simResult[item.key];
                      if (!d) return null;
                      return (
                        <ComparisonCard
                          key={item.key}
                          label={item.label}
                          baseline={d.baseline}
                          simulated={d.simulated}
                          delta={d.delta}
                          changePct={d.change_pct}
                          highlight={item.highlight}
                        />
                      );
                    })}
                  </div>
                </div>

                {/* Bar Chart */}
                {barChartData.length > 0 && (
                  <div className="bg-white rounded-2xl border border-slate-200 shadow-xs p-4">
                    <h3 className="text-xs font-bold uppercase tracking-wider text-slate-500 mb-3 flex items-center gap-1.5">
                      <BarChart3 className="w-4 h-4 text-blue-500" />Baseline vs Simulated
                    </h3>
                    <ResponsiveContainer width="100%" height={200}>
                      <BarChart data={barChartData} margin={{ top: 0, right: 10, left: 0, bottom: 0 }}>
                        <CartesianGrid strokeDasharray="3 3" vertical={false} />
                        <XAxis dataKey="name" tick={{ fontSize: 10 }} />
                        <YAxis tick={{ fontSize: 10 }} />
                        <Tooltip />
                        <Legend iconType="circle" iconSize={8} wrapperStyle={{ fontSize: 11 }} />
                        <Bar dataKey="baseline" fill="#94a3b8" radius={[3, 3, 0, 0]} name="Baseline (Real)" />
                        <Bar dataKey="simulated" fill="#f59e0b" radius={[3, 3, 0, 0]} name="Simulated" />
                      </BarChart>
                    </ResponsiveContainer>
                    <p className="text-[10px] text-amber-600 font-semibold mt-2 text-center">Orange bars are simulated — not real data</p>
                  </div>
                )}

                {/* Explanation */}
                <div className="bg-white rounded-2xl border border-slate-200 shadow-xs p-4 space-y-3">
                  <h3 className="text-xs font-bold uppercase tracking-wider text-slate-500 flex items-center gap-1.5">
                    <Info className="w-4 h-4 text-blue-500" />Simulation Explanation
                  </h3>
                  <p className="text-xs text-slate-600 leading-relaxed bg-blue-50/50 p-3 rounded-xl border border-blue-100">
                    {simResult.interpretation}
                  </p>
                  {simResult.assumptions?.length > 0 && (
                    <div className="space-y-1">
                      <p className="text-[10px] font-bold uppercase text-slate-400">Assumptions</p>
                      <ul className="space-y-1">
                        {simResult.assumptions.map((a, i) => (
                          <li key={i} className="text-xs text-slate-500 flex gap-2">
                            <span className="text-blue-400 shrink-0">•</span>{a}
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                  {simResult.formula_notes?.length > 0 && (
                    <div className="space-y-1">
                      <p className="text-[10px] font-bold uppercase text-slate-400">Formula</p>
                      <ul className="space-y-0.5">
                        {simResult.formula_notes.map((n, i) => (
                          <li key={i} className="text-[10px] text-slate-400 font-mono">{n}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              </>
            )}

            {simResult?.error && (
              <div className="p-4 rounded-2xl border border-red-200 bg-red-50 text-red-700 text-sm font-semibold">
                {simResult.error}
              </div>
            )}
          </div>
        </div>

        {/* Scenario Comparison Table */}
        {showComparison && savedScenarios.length > 0 && (
          <div className="bg-white rounded-2xl border border-slate-200 shadow-xs overflow-hidden">
            <div className="p-4 border-b border-slate-100 flex items-center justify-between">
              <h3 className="text-xs font-bold uppercase tracking-wider text-slate-500 flex items-center gap-1.5">
                <ArrowRightLeft className="w-4 h-4 text-blue-500" />Scenario Comparison
                <SimBanner />
              </h3>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead className="bg-slate-50 border-b border-slate-200">
                  <tr>
                    {['Scenario', 'Total Records', 'Disease Reports', 'Disease %', 'Critical', 'Critical %', 'Healthy', 'Verified %', ''].map(h => (
                      <th key={h} className="px-3 py-2.5 text-left font-bold text-slate-500 uppercase tracking-wider whitespace-nowrap">{h}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {savedScenarios.map(s => (
                    <tr key={s.id} className="border-b border-slate-100 hover:bg-amber-50/40 transition-colors">
                      <td className="px-3 py-2.5 font-bold text-slate-800 whitespace-nowrap max-w-32 truncate">{s.scenario_name}</td>
                      <td className="px-3 py-2.5 text-slate-600">
                        <span className="text-slate-400">{fmtNum(s.total_records?.baseline)} →</span>{' '}
                        <span className="font-bold text-amber-700">{fmtNum(s.total_records?.simulated)}</span>
                      </td>
                      <td className="px-3 py-2.5">
                        <span className={`font-bold ${deltaColor(s.disease_total?.delta)}`}>
                          {fmtNum(s.disease_total?.simulated)}
                          {' '}{deltaIcon(s.disease_total?.delta)}
                        </span>
                      </td>
                      <td className="px-3 py-2.5 font-bold text-amber-700">{s.disease_pct?.simulated?.toFixed(1)}%</td>
                      <td className="px-3 py-2.5">
                        <span className={`font-bold ${deltaColor(s.critical_records?.delta)}`}>{fmtNum(s.critical_records?.simulated)}</span>
                      </td>
                      <td className="px-3 py-2.5 font-bold text-amber-700">{s.critical_pct?.simulated?.toFixed(1)}%</td>
                      <td className="px-3 py-2.5 font-bold text-emerald-700">{fmtNum(s.healthy_records?.simulated)}</td>
                      <td className="px-3 py-2.5 font-bold text-blue-700">{s.verified_pct?.simulated?.toFixed(1)}%</td>
                      <td className="px-3 py-2.5">
                        <button onClick={() => removeScenario(s.id)} className="p-1 rounded-lg hover:bg-red-50 text-slate-300 hover:text-red-500 cursor-pointer transition-colors">
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="p-3 bg-amber-50/40 border-t border-amber-100">
              <p className="text-[10px] text-amber-700 font-bold">{SIM_LABEL} — All rows above are hypothetical projections only.</p>
            </div>
          </div>
        )}

        {/* Methodology Note */}
        <div className="p-4 rounded-2xl border border-slate-200 bg-white">
          <p className="text-[11px] text-slate-400 font-medium">
            <span className="font-bold text-slate-500">Simulation methodology:</span>{' '}
            S = round(B × (1 + P/100)) where B = baseline count, P = parameter change percentage.
            All counts clamped to valid ranges [0, simulated_total]. Percentages clamped to [0, 100].
            Calculation order: survey volume → disease → health → verification.
            Simulated results are deterministic and reproducible.
            <span className="text-amber-600 font-bold"> This tool never reads from or writes to real agricultural records during simulation.</span>
          </p>
        </div>
      </div>
    </div>
  );
}
