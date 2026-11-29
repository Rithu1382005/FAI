import React, { useState, useEffect, useCallback } from 'react';
import {
  ShieldCheck, ShieldAlert, AlertTriangle, CheckCircle2, XCircle,
  Clock, MapPin, Camera, Image as ImageIcon, FileSearch, Filter,
  RefreshCw, Eye, ChevronLeft, ChevronRight, Lock, Copy, Check,
  Activity, Compass, History, MessageSquare
} from 'lucide-react';
import {
  ResponsiveContainer, BarChart, Bar, XAxis, YAxis, Tooltip,
  PieChart, Pie, Cell, CartesianGrid
} from 'recharts';
import { MapContainer, TileLayer, CircleMarker, Popup, Polyline } from 'react-leaflet';
import 'leaflet/dist/leaflet.css';
import axios from 'axios';
import { api } from '../services/api';

const OUTCOME_BADGES = {
  VERIFIED: { bg: 'bg-emerald-50 border-emerald-200 text-emerald-700', label: 'VERIFIED', icon: CheckCircle2 },
  NEEDS_REVIEW: { bg: 'bg-amber-50 border-amber-200 text-amber-800', label: 'NEEDS REVIEW', icon: AlertTriangle },
  UNVERIFIED: { bg: 'bg-slate-100 border-slate-300 text-slate-700', label: 'UNVERIFIED', icon: Clock },
  REJECTED: { bg: 'bg-red-50 border-red-200 text-red-700', label: 'REJECTED', icon: XCircle },
};

const PIE_COLORS = ['#10b981', '#f59e0b', '#64748b', '#ef4444', '#3b82f6'];

function PrivateEvidenceImage({ evidenceId, kind = 'preview', alt = 'Field Evidence' }) {
  const [blobUrl, setBlobUrl] = useState(null);
  const [err, setErr] = useState(false);

  useEffect(() => {
    let active = true;
    let objectUrl = null;
    async function loadImg() {
      try {
        setErr(false);
        const url = api.getTrustImageUrl(evidenceId, kind);
        const res = await axios.get(url, {
          headers: { 'X-User-Role': 'admin' },
          responseType: 'blob',
          timeout: 15000,
        });
        objectUrl = URL.createObjectURL(res.data);
        if (active) setBlobUrl(objectUrl);
      } catch {
        if (active) setErr(true);
      }
    }
    if (evidenceId) loadImg();
    return () => {
      active = false;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [evidenceId, kind]);

  if (err) {
    return (
      <div className="h-52 rounded-xl bg-slate-100 border border-slate-200 flex flex-col items-center justify-center text-slate-400 text-xs">
        <ImageIcon className="w-6 h-6 mb-1" />
        <span>Private image unavailable</span>
      </div>
    );
  }
  if (!blobUrl) {
    return <div className="h-52 rounded-xl bg-slate-100 animate-pulse border border-slate-200" />;
  }
  return <img src={blobUrl} alt={alt} className="w-full max-h-64 object-contain rounded-xl bg-slate-900/5 border border-slate-200" />;
}

export default function AdminFieldEvidenceTrust() {
  const [subView, setSubView] = useState('dashboard'); // 'dashboard' | 'map' | 'workspace'
  const [dashboard, setDashboard] = useState(null);
  const [queue, setQueue] = useState({ items: [], total: 0, page: 1, total_pages: 1 });
  const [mapMarkers, setMapMarkers] = useState([]);
  const [selectedDetail, setSelectedDetail] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  // Filters
  const [filters, setFilters] = useState({
    district: 'ALL',
    capture_mode: 'ALL',
    verification_outcome: 'ALL',
    reviewer_status: 'ALL',
    page: 1,
  });

  // Reviewer action state
  const [reviewNote, setReviewNote] = useState('');
  const [reviewSubmitting, setReviewSubmitting] = useState(false);
  const [reviewFeedback, setReviewFeedback] = useState(null);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [dashRes, listRes, mapRes] = await Promise.all([
        api.getTrustDashboard(),
        api.getTrustEvidenceList(filters),
        api.getTrustMapMarkers({
          district: filters.district,
          verification_outcome: filters.verification_outcome,
          capture_mode: filters.capture_mode,
        }),
      ]);
      setDashboard(dashRes);
      setQueue(listRes);
      setMapMarkers(mapRes.markers || []);
    } catch (e) {
      setError(e?.response?.data?.detail || 'Failed to load Field Evidence Trust Engine data.');
    } finally {
      setLoading(false);
    }
  }, [filters]);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  const openWorkspace = async (evidenceId) => {
    setReviewFeedback(null);
    setReviewNote('');
    try {
      const detail = await api.getTrustEvidenceDetail(evidenceId);
      setSelectedDetail(detail);
      setSubView('workspace');
    } catch {
      setError('Could not load evidence investigation details.');
    }
  };

  const handleReviewAction = async (action) => {
    if (!selectedDetail) return;
    if (action === 'REJECT' && !reviewNote.trim()) {
      setReviewFeedback({ type: 'error', text: 'A documented reason is required when rejecting evidence.' });
      return;
    }
    setReviewSubmitting(true);
    setReviewFeedback(null);
    try {
      const updated = await api.reviewTrustEvidence(selectedDetail.evidence_id, action, reviewNote);
      setSelectedDetail(updated);
      setReviewNote('');
      setReviewFeedback({ type: 'success', text: `Action "${action}" recorded in audit trail.` });
      loadAll();
    } catch (e) {
      setReviewFeedback({ type: 'error', text: e?.response?.data?.detail || 'Failed to apply reviewer action.' });
    } finally {
      setReviewSubmitting(false);
    }
  };

  const kpis = dashboard?.kpis || {};
  const charts = dashboard?.charts || {};

  return (
    <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 space-y-6">
      {/* Header & Sub-view Switcher */}
      <div className="bg-white rounded-2xl border border-slate-200/80 p-4 shadow-xs flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-emerald-50 border border-emerald-200 flex items-center justify-center text-emerald-700">
            <ShieldCheck className="w-5 h-5" />
          </div>
          <div>
            <h2 className="text-base font-black text-slate-900">Field Evidence Trust Engine</h2>
            <p className="text-xs text-slate-500">
              Multi-signal verification for survey photos, GPS consistency, EXIF forensics, and duplicate detection
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2 flex-wrap">
          <button
            onClick={() => setSubView('dashboard')}
            className={`px-3 py-1.5 rounded-xl text-xs font-bold flex items-center gap-1.5 transition-all cursor-pointer ${
              subView === 'dashboard' ? 'bg-emerald-600 text-white' : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
            }`}
          >
            <Activity className="w-3.5 h-3.5" /> Dashboard & Queue
          </button>
          <button
            onClick={() => setSubView('map')}
            className={`px-3 py-1.5 rounded-xl text-xs font-bold flex items-center gap-1.5 transition-all cursor-pointer ${
              subView === 'map' ? 'bg-emerald-600 text-white' : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
            }`}
          >
            <Compass className="w-3.5 h-3.5" /> Integrity Map ({mapMarkers.length})
          </button>
          {selectedDetail && (
            <button
              onClick={() => setSubView('workspace')}
              className={`px-3 py-1.5 rounded-xl text-xs font-bold flex items-center gap-1.5 transition-all cursor-pointer ${
                subView === 'workspace' ? 'bg-blue-600 text-white' : 'bg-blue-50 text-blue-700 hover:bg-blue-100'
              }`}
            >
              <FileSearch className="w-3.5 h-3.5" /> Investigation: {selectedDetail.evidence_id}
            </button>
          )}
          <button
            onClick={loadAll}
            className="p-2 rounded-xl bg-slate-100 hover:bg-slate-200 text-slate-600 cursor-pointer"
            title="Refresh Trust Engine"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
          </button>
        </div>
      </div>

      {error && (
        <div className="bg-red-50 border border-red-200 text-red-700 rounded-2xl p-4 text-xs font-semibold flex items-center justify-between">
          <span>{error}</span>
          <button onClick={loadAll} className="underline cursor-pointer">Retry</button>
        </div>
      )}

      {/* VIEW 1: DASHBOARD & VERIFICATION QUEUE */}
      {subView === 'dashboard' && (
        <div className="space-y-6">
          {/* KPI Grid */}
          <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-7 gap-3">
            {[
              { label: 'Total Submissions', value: kpis.total_submissions ?? 0, color: 'text-slate-900' },
              { label: 'Live Captures', value: kpis.live_captures ?? 0, color: 'text-emerald-700' },
              { label: 'Gallery Uploads', value: kpis.gallery_uploads ?? 0, color: 'text-slate-600' },
              { label: 'Verified', value: kpis.verified_submissions ?? 0, color: 'text-emerald-600' },
              { label: 'Needs Review', value: kpis.needs_review_submissions ?? 0, color: 'text-amber-600' },
              { label: 'High Risk', value: kpis.high_risk_submissions ?? 0, color: 'text-red-600' },
              { label: 'Duplicate Alerts', value: kpis.duplicate_image_alerts ?? 0, color: 'text-red-600' },
              { label: 'GPS Mismatches', value: kpis.gps_mismatch_alerts ?? 0, color: 'text-amber-600' },
              { label: 'Boundary Alerts', value: kpis.invalid_boundary_alerts ?? 0, color: 'text-orange-600' },
              { label: 'Challenge Alerts', value: kpis.challenge_alerts ?? 0, color: 'text-rose-600' },
              { label: 'Unverified', value: kpis.unverified_submissions ?? 0, color: 'text-slate-500' },
              { label: 'Rejected', value: kpis.rejected_submissions ?? 0, color: 'text-red-700' },
              { label: 'Attest. Unavailable', value: kpis.device_integrity_unavailable ?? 0, color: 'text-slate-500' },
              { label: 'Pending Cases', value: kpis.pending_investigations ?? 0, color: 'text-blue-600' },
            ].map((item) => (
              <div key={item.label} className="bg-white rounded-2xl border border-slate-200/80 p-3 shadow-xs">
                <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">{item.label}</div>
                <div className={`text-xl font-black mt-1 ${item.color}`}>{item.value}</div>
              </div>
            ))}
          </div>

          {/* Analytics Charts (only rendered when data exists, otherwise honest empty state) */}
          {kpis.total_submissions > 0 ? (
            <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
              <div className="bg-white rounded-2xl border border-slate-200/80 p-4 shadow-xs">
                <h3 className="text-xs font-bold uppercase tracking-wider text-slate-500 mb-3">Verification Outcomes</h3>
                <div className="h-48">
                  <ResponsiveContainer width="100%" height="100%">
                    <PieChart>
                      <Pie data={charts.outcome_distribution || []} dataKey="value" nameKey="name" outerRadius={70} label>
                        {(charts.outcome_distribution || []).map((_, idx) => (
                          <Cell key={idx} fill={PIE_COLORS[idx % PIE_COLORS.length]} />
                        ))}
                      </Pie>
                      <Tooltip />
                    </PieChart>
                  </ResponsiveContainer>
                </div>
              </div>

              <div className="bg-white rounded-2xl border border-slate-200/80 p-4 shadow-xs">
                <h3 className="text-xs font-bold uppercase tracking-wider text-slate-500 mb-3">Risk Level Distribution</h3>
                <div className="h-48">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={charts.risk_distribution || []}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                      <XAxis dataKey="name" tick={{ fontSize: 11 }} />
                      <YAxis allowDecimals={false} tick={{ fontSize: 11 }} />
                      <Tooltip />
                      <Bar dataKey="value" fill="#f59e0b" radius={[6, 6, 0, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              </div>

              <div className="bg-white rounded-2xl border border-slate-200/80 p-4 shadow-xs">
                <h3 className="text-xs font-bold uppercase tracking-wider text-slate-500 mb-3">Trust Score Distribution</h3>
                <div className="h-48">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={charts.trust_distribution || []}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                      <XAxis dataKey="name" tick={{ fontSize: 11 }} />
                      <YAxis allowDecimals={false} tick={{ fontSize: 11 }} />
                      <Tooltip />
                      <Bar dataKey="value" fill="#10b981" radius={[6, 6, 0, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              </div>
            </div>
          ) : (
            <div className="bg-white rounded-2xl border border-slate-200/80 p-8 text-center text-slate-500 space-y-2">
              <Camera className="w-8 h-8 mx-auto text-slate-400" />
              <p className="text-sm font-bold text-slate-700">No Field Evidence Submissions Recorded Yet</p>
              <p className="text-xs max-w-md mx-auto">
                Submit a photo using Live Camera Capture or Gallery Upload from the Farmer View to populate real verification metrics, EXIF forensics, and duplicate checks.
              </p>
            </div>
          )}

          {/* Filter Toolbar & Verification Queue */}
          <div className="bg-white rounded-2xl border border-slate-200/80 p-4 shadow-xs space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h3 className="text-xs font-bold uppercase tracking-wider text-slate-600 flex items-center gap-1.5">
                <Filter className="w-3.5 h-3.5 text-emerald-600" />
                Survey Evidence Verification Queue ({queue.total})
              </h3>
              <div className="flex flex-wrap gap-2">
                <select
                  value={filters.verification_outcome}
                  onChange={(e) => setFilters((p) => ({ ...p, verification_outcome: e.target.value, page: 1 }))}
                  className="text-xs border border-slate-200 rounded-xl px-2.5 py-1.5 bg-slate-50"
                >
                  <option value="ALL">All Outcomes</option>
                  <option value="VERIFIED">VERIFIED</option>
                  <option value="NEEDS_REVIEW">NEEDS_REVIEW</option>
                  <option value="UNVERIFIED">UNVERIFIED</option>
                  <option value="REJECTED">REJECTED</option>
                </select>
                <select
                  value={filters.capture_mode}
                  onChange={(e) => setFilters((p) => ({ ...p, capture_mode: e.target.value, page: 1 }))}
                  className="text-xs border border-slate-200 rounded-xl px-2.5 py-1.5 bg-slate-50"
                >
                  <option value="ALL">All Capture Modes</option>
                  <option value="LIVE_VERIFIED_CAPTURE">Live Verified Capture</option>
                  <option value="GALLERY_UPLOAD">Gallery Upload</option>
                  <option value="HIGH_ASSURANCE_CAPTURE">High Assurance</option>
                </select>
              </div>
            </div>

            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-slate-200 text-slate-400 uppercase text-[10px]">
                    <th className="py-2 pr-3">Evidence ID</th>
                    <th className="py-2 pr-3">Mode</th>
                    <th className="py-2 pr-3">Location / Crop</th>
                    <th className="py-2 pr-3">Trust / Risk</th>
                    <th className="py-2 pr-3">Outcome</th>
                    <th className="py-2 pr-3">Reviewer</th>
                    <th className="py-2 text-right">Action</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {queue.items.map((item) => {
                    const badge = OUTCOME_BADGES[item.verification_outcome] || OUTCOME_BADGES.UNVERIFIED;
                    const Icon = badge.icon;
                    return (
                      <tr key={item.evidence_id} className="hover:bg-slate-50/80">
                        <td className="py-2.5 pr-3 font-mono font-semibold text-slate-800">
                          {item.evidence_id}
                          {item.duplicate_count > 0 && (
                            <span className="ml-1.5 px-1.5 py-0.5 text-[9px] bg-red-100 text-red-700 rounded font-sans font-bold">
                              DUP ({item.duplicate_count})
                            </span>
                          )}
                        </td>
                        <td className="py-2.5 pr-3 text-slate-600">{item.capture_mode}</td>
                        <td className="py-2.5 pr-3 text-slate-600">
                          {item.village || item.district || 'Unspecified'}
                          {item.crop_name ? ` • ${item.crop_name}` : ''}
                        </td>
                        <td className="py-2.5 pr-3">
                          <span className="font-bold text-emerald-700">Trust {item.trust_score}</span>
                          <span className="text-slate-400 mx-1">/</span>
                          <span className={`font-bold ${item.risk_score >= 55 ? 'text-red-600' : 'text-amber-600'}`}>
                            Risk {item.risk_score}
                          </span>
                        </td>
                        <td className="py-2.5 pr-3">
                          <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full border text-[10px] font-bold ${badge.bg}`}>
                            <Icon className="w-3 h-3" /> {badge.label}
                          </span>
                        </td>
                        <td className="py-2.5 pr-3 text-slate-500">{item.reviewer_status}</td>
                        <td className="py-2.5 text-right">
                          <button
                            onClick={() => openWorkspace(item.evidence_id)}
                            className="px-2.5 py-1 bg-slate-900 hover:bg-slate-800 text-white rounded-lg text-[11px] font-semibold inline-flex items-center gap-1 cursor-pointer"
                          >
                            <Eye className="w-3 h-3" /> Inspect
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                  {queue.items.length === 0 && (
                    <tr>
                      <td colSpan={7} className="py-6 text-center text-slate-400">
                        No evidence records match the selected filters.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>

            {/* Pagination */}
            {queue.total_pages > 1 && (
              <div className="flex items-center justify-between pt-2 border-t border-slate-100 text-xs text-slate-500">
                <span>Page {queue.page} of {queue.total_pages}</span>
                <div className="flex gap-1">
                  <button
                    disabled={queue.page <= 1}
                    onClick={() => setFilters((p) => ({ ...p, page: p.page - 1 }))}
                    className="p-1.5 rounded-lg border border-slate-200 disabled:opacity-40 cursor-pointer"
                  >
                    <ChevronLeft className="w-4 h-4" />
                  </button>
                  <button
                    disabled={queue.page >= queue.total_pages}
                    onClick={() => setFilters((p) => ({ ...p, page: p.page + 1 }))}
                    className="p-1.5 rounded-lg border border-slate-200 disabled:opacity-40 cursor-pointer"
                  >
                    <ChevronRight className="w-4 h-4" />
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* VIEW 2: LEAFLET FIELD EVIDENCE INTEGRITY MAP */}
      {subView === 'map' && (
        <div className="bg-white rounded-2xl border border-slate-200/80 p-4 shadow-xs space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-xs font-bold uppercase tracking-wider text-slate-600 flex items-center gap-1.5">
              <MapPin className="w-4 h-4 text-emerald-600" />
              Field Evidence Integrity Map (Actual Submitted Coordinates)
            </h3>
            <div className="flex flex-wrap gap-3 text-[11px] text-slate-600">
              <span className="flex items-center gap-1"><span className="w-2.5 h-2.5 rounded-full bg-emerald-600 inline-block" /> Verified</span>
              <span className="flex items-center gap-1"><span className="w-2.5 h-2.5 rounded-full bg-yellow-500 inline-block" /> Needs Review</span>
              <span className="flex items-center gap-1"><span className="w-2.5 h-2.5 rounded-full bg-red-600 inline-block" /> High Risk / Rejected</span>
              <span className="flex items-center gap-1"><span className="w-2.5 h-2.5 rounded-full bg-slate-500 inline-block" /> Unverified</span>
              <span className="flex items-center gap-1"><span className="w-2.5 h-2.5 rounded-full bg-blue-600 inline-block" /> Under Investigation</span>
            </div>
          </div>

          <div className="h-[480px] rounded-2xl overflow-hidden border border-slate-200">
            <MapContainer
              center={mapMarkers[0] ? [mapMarkers[0].capture_lat, mapMarkers[0].capture_lng] : [9.15, 77.75]}
              zoom={9}
              style={{ height: '100%', width: '100%' }}
            >
              <TileLayer url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" attribution="&copy; OpenStreetMap contributors" />
              {mapMarkers.map((m) => (
                <React.Fragment key={m.evidence_id}>
                  <CircleMarker
                    center={[m.capture_lat, m.capture_lng]}
                    radius={8}
                    pathOptions={{ color: '#fff', weight: 2, fillColor: m.pin_color, fillOpacity: 0.9 }}
                  >
                    <Popup>
                      <div className="text-xs space-y-1 min-w-[210px]">
                        <div className="font-bold text-slate-900">{m.evidence_id}</div>
                        <div>Mode: <strong>{m.capture_mode}</strong></div>
                        <div>Outcome: <strong>{m.verification_outcome}</strong> ({m.reviewer_status})</div>
                        <div>Trust: <strong>{m.trust_score}</strong> | Risk: <strong>{m.risk_score}</strong></div>
                        <div>GPS Accuracy: {m.capture_accuracy_m ? `${Math.round(m.capture_accuracy_m)}m` : 'Unknown'}</div>
                        <div>Boundary: {m.boundary_status}</div>
                        {m.exif_device_distance_m !== null && (
                          <div>EXIF vs Capture Diff: <strong>{m.exif_device_distance_m}m</strong></div>
                        )}
                        <button
                          onClick={() => openWorkspace(m.evidence_id)}
                          className="mt-1 w-full py-1 bg-slate-900 text-white rounded text-[11px] font-semibold cursor-pointer"
                        >
                          Open Investigation
                        </button>
                      </div>
                    </Popup>
                  </CircleMarker>
                  {m.exif_lat !== null && m.exif_lng !== null && (
                    <>
                      <Polyline
                        positions={[[m.capture_lat, m.capture_lng], [m.exif_lat, m.exif_lng]]}
                        pathOptions={{ color: '#ef4444', dashArray: '4 4', weight: 2 }}
                      />
                      <CircleMarker
                        center={[m.exif_lat, m.exif_lng]}
                        radius={5}
                        pathOptions={{ color: '#ef4444', weight: 1.5, fillColor: '#fff', fillOpacity: 1 }}
                      >
                        <Popup><div className="text-xs">EXIF GPS for {m.evidence_id}</div></Popup>
                      </CircleMarker>
                    </>
                  )}
                </React.Fragment>
              ))}
            </MapContainer>
          </div>
        </div>
      )}

      {/* VIEW 3: INVESTIGATION DETAIL WORKSPACE */}
      {subView === 'workspace' && selectedDetail && (
        <div className="space-y-4">
          <button
            onClick={() => setSubView('dashboard')}
            className="text-xs font-bold text-slate-600 hover:text-slate-900 inline-flex items-center gap-1 cursor-pointer"
          >
            <ChevronLeft className="w-4 h-4" /> Back to Queue
          </button>

          {/* Top Summary & Separated Scores */}
          <div className="bg-white rounded-2xl border border-slate-200/80 p-5 shadow-xs space-y-4">
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div>
                <div className="flex items-center gap-2">
                  <span className="font-mono text-sm font-black text-slate-900">{selectedDetail.evidence_id}</span>
                  <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-slate-100 text-slate-700 border border-slate-200">
                    {selectedDetail.capture_mode}
                  </span>
                  <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-blue-50 text-blue-700 border border-blue-200">
                    Reviewer: {selectedDetail.reviewer_status}
                  </span>
                </div>
                <p className="text-xs text-slate-500 mt-1">
                  User: {selectedDetail.user_id} • Survey: {selectedDetail.survey_record_id || 'N/A'} • Policy: {selectedDetail.policy_version}
                </p>
              </div>

              <div className="grid grid-cols-4 gap-3 text-center">
                <div className="px-3 py-2 rounded-xl bg-emerald-50 border border-emerald-200">
                  <div className="text-[10px] font-bold uppercase text-emerald-700">Trust Score</div>
                  <div className="text-lg font-black text-emerald-800">{selectedDetail.trust_score}/100</div>
                </div>
                <div className="px-3 py-2 rounded-xl bg-amber-50 border border-amber-200">
                  <div className="text-[10px] font-bold uppercase text-amber-700">Risk Score</div>
                  <div className="text-lg font-black text-amber-800">{selectedDetail.risk_score}/100</div>
                </div>
                <div className="px-3 py-2 rounded-xl bg-rose-50 border border-rose-200">
                  <div className="text-[10px] font-bold uppercase text-rose-700">Anomaly</div>
                  <div className="text-lg font-black text-rose-800">{selectedDetail.anomaly_score}/100</div>
                </div>
                <div className="px-3 py-2 rounded-xl bg-slate-50 border border-slate-200">
                  <div className="text-[10px] font-bold uppercase text-slate-600">Confidence</div>
                  <div className="text-lg font-black text-slate-800">{Math.round((selectedDetail.evidence_confidence || 0) * 100)}%</div>
                </div>
              </div>
            </div>

            <div className="bg-slate-50 border border-slate-200 rounded-xl p-3 text-xs text-slate-700">
              <strong className="text-slate-900">Evidence Assessment:</strong> {selectedDetail.trust_explanation}
            </div>
          </div>

          {/* Image, Location & Security Columns */}
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
            {/* Image Evidence */}
            <div className="bg-white rounded-2xl border border-slate-200/80 p-4 shadow-xs space-y-3">
              <h4 className="text-xs font-bold uppercase tracking-wider text-slate-500 flex items-center gap-1.5">
                <Lock className="w-3.5 h-3.5 text-emerald-600" /> Private Image & Forensics
              </h4>
              <PrivateEvidenceImage evidenceId={selectedDetail.evidence_id} kind="preview" />
              <div className="text-[11px] space-y-1 text-slate-600">
                <div><strong>SHA-256:</strong> <span className="font-mono break-all">{selectedDetail.sha256}</span></div>
                <div><strong>dHash (64-bit):</strong> <span className="font-mono">{selectedDetail.dhash_hex}</span></div>
                <div><strong>Dimensions:</strong> {selectedDetail.image_width}×{selectedDetail.image_height} ({selectedDetail.mime_type})</div>
                <div><strong>EXIF Present:</strong> {selectedDetail.exif_metadata?.exif_present ? 'Yes (Untrusted)' : 'No'}</div>
                {selectedDetail.exif_metadata?.camera_make && (
                  <div><strong>Camera:</strong> {selectedDetail.exif_metadata.camera_make} {selectedDetail.exif_metadata.camera_model}</div>
                )}
              </div>
              {selectedDetail.duplicate_matches?.length > 0 && (
                <div className="bg-red-50 border border-red-200 rounded-xl p-2.5 text-[11px] text-red-800 space-y-1">
                  <div className="font-bold">Duplicate / Similar Matches ({selectedDetail.duplicate_matches.length})</div>
                  {selectedDetail.duplicate_matches.slice(0, 3).map((m, i) => (
                    <div key={i} className="border-t border-red-200/60 pt-1">
                      {m.matched_evidence_id} • {m.match_type} ({m.similarity_pct}%)
                      {m.distance_between_locations_m !== null && ` • ${m.distance_between_locations_m}m apart`}
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* Location & Security Evidence */}
            <div className="bg-white rounded-2xl border border-slate-200/80 p-4 shadow-xs space-y-3">
              <h4 className="text-xs font-bold uppercase tracking-wider text-slate-500 flex items-center gap-1.5">
                <MapPin className="w-3.5 h-3.5 text-emerald-600" /> Location & Security Signals
              </h4>
              <div className="text-xs space-y-1.5 text-slate-600">
                <div><strong>Capture GPS:</strong> {selectedDetail.location?.capture_lat ?? 'N/A'}, {selectedDetail.location?.capture_lng ?? 'N/A'}</div>
                <div><strong>GPS Accuracy:</strong> {selectedDetail.location?.capture_accuracy_m ? `${selectedDetail.location.capture_accuracy_m}m (${selectedDetail.location.accuracy_tier})` : 'UNKNOWN'}</div>
                <div><strong>EXIF GPS:</strong> {selectedDetail.location?.exif_lat ?? 'N/A'}, {selectedDetail.location?.exif_lng ?? 'N/A'}</div>
                <div><strong>EXIF–Capture Diff:</strong> {selectedDetail.location?.exif_device_distance_m !== null ? `${selectedDetail.location.exif_device_distance_m}m` : 'N/A'}</div>
                <div><strong>Boundary Status:</strong> <span className="font-semibold">{selectedDetail.location?.boundary_status}</span></div>
                <div><strong>Movement Status:</strong> {selectedDetail.location?.movement_status}</div>
                <div className="pt-2 border-t border-slate-100">
                  <strong>Challenge ID:</strong> <span className="font-mono">{selectedDetail.challenge_id || 'None (Gallery)'}</span>
                </div>
                <div>
                  <strong>Device Integrity:</strong>{' '}
                  <span className="px-1.5 py-0.5 rounded bg-slate-100 font-semibold text-[10px]">
                    {selectedDetail.device_integrity_status} ({selectedDetail.device_integrity_provider})
                  </span>
                </div>
              </div>

              {/* Signal List */}
              <div className="space-y-1.5 pt-2 border-t border-slate-100 max-h-56 overflow-y-auto">
                {selectedDetail.checks?.map((chk) => (
                  <div key={chk.check_id} className="p-2 rounded-lg bg-slate-50 border border-slate-200/70 text-[11px]">
                    <div className="flex items-center justify-between font-bold">
                      <span>{chk.check_id}</span>
                      <span className={chk.status === 'FAIL' ? 'text-red-600' : chk.status === 'WARNING' ? 'text-amber-600' : chk.status === 'PASS' ? 'text-emerald-600' : 'text-slate-500'}>
                        {chk.status} (+{chk.risk_points} risk)
                      </span>
                    </div>
                    <p className="text-slate-600 mt-0.5">{chk.reason}</p>
                  </div>
                ))}
              </div>
            </div>

            {/* Reviewer Actions & Audit Timeline */}
            <div className="bg-white rounded-2xl border border-slate-200/80 p-4 shadow-xs space-y-3">
              <h4 className="text-xs font-bold uppercase tracking-wider text-slate-500 flex items-center gap-1.5">
                <History className="w-3.5 h-3.5 text-emerald-600" /> Reviewer Decision & Audit Trail
              </h4>

              <textarea
                rows={3}
                value={reviewNote}
                onChange={(e) => setReviewNote(e.target.value)}
                placeholder="Add investigation notes or rejection reason..."
                className="w-full text-xs border border-slate-200 rounded-xl p-2.5 focus:outline-none focus:ring-2 focus:ring-emerald-500"
              />

              {reviewFeedback && (
                <div className={`text-xs px-3 py-2 rounded-xl border ${reviewFeedback.type === 'error' ? 'bg-red-50 border-red-200 text-red-700' : 'bg-emerald-50 border-emerald-200 text-emerald-700'}`}>
                  {reviewFeedback.text}
                </div>
              )}

              <div className="grid grid-cols-2 gap-2">
                <button disabled={reviewSubmitting} onClick={() => handleReviewAction('VERIFY')} className="py-1.5 px-2.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-bold cursor-pointer">Verify</button>
                <button disabled={reviewSubmitting} onClick={() => handleReviewAction('INVESTIGATE')} className="py-1.5 px-2.5 rounded-xl bg-blue-600 hover:bg-blue-700 text-white text-xs font-bold cursor-pointer">Investigate</button>
                <button disabled={reviewSubmitting} onClick={() => handleReviewAction('REQUEST_RETAKE')} className="py-1.5 px-2.5 rounded-xl bg-amber-500 hover:bg-amber-600 text-white text-xs font-bold cursor-pointer">Request Retake</button>
                <button disabled={reviewSubmitting} onClick={() => handleReviewAction('REJECT')} className="py-1.5 px-2.5 rounded-xl bg-red-600 hover:bg-red-700 text-white text-xs font-bold cursor-pointer">Reject</button>
                <button disabled={reviewSubmitting} onClick={() => handleReviewAction('RESOLVE')} className="col-span-2 py-1.5 px-2.5 rounded-xl bg-slate-800 hover:bg-slate-900 text-white text-xs font-bold cursor-pointer">Resolve Investigation</button>
              </div>

              <div className="pt-2 border-t border-slate-100 space-y-1.5 max-h-48 overflow-y-auto">
                <div className="text-[10px] font-bold uppercase text-slate-400">Audit Log</div>
                {selectedDetail.audit_trail?.map((a) => (
                  <div key={a.event_id} className="text-[11px] bg-slate-50 rounded-lg p-2 border border-slate-100">
                    <div className="font-bold text-slate-800">{a.event_type}</div>
                    <div className="text-slate-500">{a.actor_id} • {new Date(a.server_timestamp).toLocaleString()}</div>
                    {a.reason && <div className="text-slate-600 mt-0.5">{a.reason}</div>}
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
