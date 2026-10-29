import React, { useState, useEffect } from 'react';
import { 
  Bot, 
  Send, 
  Play, 
  RefreshCw, 
  ShieldAlert, 
  ShieldCheck, 
  CheckCircle2, 
  XCircle, 
  AlertTriangle, 
  Cpu, 
  Layers, 
  Sparkles, 
  Terminal, 
  FileCode, 
  History, 
  Sliders, 
  Check, 
  Copy, 
  ChevronDown, 
  ChevronUp, 
  ArrowRight, 
  Clock, 
  Truck, 
  Warehouse as WarehouseIcon, 
  Factory, 
  User, 
  ShoppingCart, 
  GitMerge,
  Info,
  Maximize2
} from 'lucide-react';
import { api } from '@/services/api';
import { useAuth } from '@/contexts/AuthContext';

export interface AgentTestingConsoleProps {
  initialAgent?: string;
  lockAgent?: boolean;
  title?: string;
  subtitle?: string;
  compactMode?: boolean;
}

interface AgentMetadata {
  id: string;
  name: string;
  role: string;
  description: string;
  capabilities: string[];
  backend_engine: string;
  langgraph_nodes?: string[];
  color: string;
}

interface PresetScenario {
  id: string;
  mode: string;
  title: string;
  description: string;
  message: string;
  context: Record<string, any>;
}

export default function AgentTestingConsole({
  initialAgent = 'farmer',
  lockAgent = false,
  title,
  subtitle,
  compactMode = false
}: AgentTestingConsoleProps) {
  const { user } = useAuth();
  const isAdmin = user?.role === 'admin';

  // Agent selection
  const [selectedAgent, setSelectedAgent] = useState<string>(initialAgent);
  const [testMode, setTestMode] = useState<string>('realistic');

  // Input state
  const [message, setMessage] = useState<string>('');
  const [contextFields, setContextFields] = useState<Record<string, any>>({
    crop: 'Onion',
    quantity: 2500,
    price: 33,
    min_price: 28,
    target_price: 35,
    reservation_price: 36,
    distance_km: 180,
    holding_days: 7,
    moisture: 11.5,
    quality_grade: 'A',
    origin: 'Nashik APMC',
    destination: 'Pune APMC',
    location: 'Nashik',
    district: 'Nashik'
  });
  const [showAdvancedParams, setShowAdvancedParams] = useState(false);

  // Dynamic server data
  const [availableAgents, setAvailableAgents] = useState<AgentMetadata[]>([]);
  const [presets, setPresets] = useState<Record<string, PresetScenario[]>>({});
  const [sessions, setSessions] = useState<any[]>([]);
  const [activeTab, setActiveTab] = useState<'console' | 'history' | 'trace'>('console');

  // Execution state
  const [loading, setLoading] = useState(false);
  const [executionResult, setExecutionResult] = useState<any>(null);
  const [error, setError] = useState<string | null>(null);
  const [copiedTrace, setCopiedTrace] = useState(false);

  // Fetch agents and presets on mount
  useEffect(() => {
    const fetchData = async () => {
      try {
        const [agentsRes, presetsRes] = await Promise.all([
          api.get('/agent-testing/agents'),
          api.get('/agent-testing/presets')
        ]);
        if (agentsRes.data?.data) {
          setAvailableAgents(agentsRes.data.data);
        }
        if (presetsRes.data?.data) {
          setPresets(presetsRes.data.data);
          // Set initial preset if available
          const firstPresets = presetsRes.data.data[selectedAgent];
          if (firstPresets && firstPresets.length > 0 && !message) {
            loadPreset(firstPresets[0]);
          }
        }
      } catch (err) {
        console.warn('Using client fallback presets for agent testing console:', err);
      }
    };
    fetchData();
  }, []);

  // Update initial preset when selectedAgent changes
  useEffect(() => {
    if (presets[selectedAgent] && presets[selectedAgent].length > 0) {
      loadPreset(presets[selectedAgent][0]);
    }
  }, [selectedAgent, presets]);

  // Fetch history when tab is clicked
  const fetchSessions = async () => {
    try {
      const res = await api.get('/agent-testing/sessions', {
        params: { agent_type: lockAgent ? selectedAgent : undefined, limit: 15 }
      });
      if (res.data?.data) {
        setSessions(res.data.data);
      }
    } catch (err) {
      console.error('Failed to fetch test sessions:', err);
    }
  };

  const loadPreset = (preset: PresetScenario) => {
    setMessage(preset.message);
    setTestMode(preset.mode);
    setContextFields((prev) => ({
      ...prev,
      ...preset.context
    }));
    setError(null);
  };

  const handleExecute = async () => {
    if (!message.trim()) {
      setError('Please provide a message or prompt to send to the agent.');
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const payload = {
        agent_type: selectedAgent,
        message: message.trim(),
        context: {
          ...contextFields,
          dry_run: true
        },
        test_mode: testMode,
        scenario_id: `console_${Date.now()}`
      };

      const res = await api.post('/agent-testing/execute', payload);
      if (res.data?.success && res.data?.data) {
        setExecutionResult(res.data.data);
        setActiveTab('console');
      } else {
        setError(res.data?.error || 'Execution returned non-success response.');
      }
    } catch (err: any) {
      const errMsg = err?.response?.data?.detail || err?.response?.data?.message || err?.message || 'Agent execution failed.';
      setError(errMsg);
    } finally {
      setLoading(false);
    }
  };

  const copyExecutionTrace = () => {
    if (!executionResult) return;
    navigator.clipboard.writeText(JSON.stringify(executionResult, null, 2));
    setCopiedTrace(true);
    setTimeout(() => setCopiedTrace(false), 2000);
  };

  // Agent icons mapping
  const getAgentIcon = (id: string, size = 18) => {
    switch (id) {
      case 'farmer':
        return <User size={size} className="text-emerald-500" />;
      case 'buyer':
        return <ShoppingCart size={size} className="text-blue-500" />;
      case 'transport':
        return <Truck size={size} className="text-amber-500" />;
      case 'warehouse':
        return <WarehouseIcon size={size} className="text-purple-500" />;
      case 'processor':
        return <Factory size={size} className="text-cyan-500" />;
      case 'shared_workflow':
        return <GitMerge size={size} className="text-indigo-500" />;
      default:
        return <Bot size={size} className="text-slate-500" />;
    }
  };

  // Color mapping
  const getAgentBadgeColor = (id: string) => {
    switch (id) {
      case 'farmer':
        return 'bg-emerald-50 border-emerald-200 text-emerald-800 hover:bg-emerald-100';
      case 'buyer':
        return 'bg-blue-50 border-blue-200 text-blue-800 hover:bg-blue-100';
      case 'transport':
        return 'bg-amber-50 border-amber-200 text-amber-800 hover:bg-amber-100';
      case 'warehouse':
        return 'bg-purple-50 border-purple-200 text-purple-800 hover:bg-purple-100';
      case 'processor':
        return 'bg-cyan-50 border-cyan-200 text-cyan-800 hover:bg-cyan-100';
      case 'shared_workflow':
        return 'bg-indigo-50 border-indigo-200 text-indigo-800 hover:bg-indigo-100';
      default:
        return 'bg-slate-50 border-slate-200 text-slate-800 hover:bg-slate-100';
    }
  };

  const getAgentActiveBg = (id: string) => {
    switch (id) {
      case 'farmer':
        return 'bg-emerald-600 text-white shadow-md border-emerald-600';
      case 'buyer':
        return 'bg-blue-600 text-white shadow-md border-blue-600';
      case 'transport':
        return 'bg-amber-600 text-white shadow-md border-amber-600';
      case 'warehouse':
        return 'bg-purple-600 text-white shadow-md border-purple-600';
      case 'processor':
        return 'bg-cyan-600 text-white shadow-md border-cyan-600';
      case 'shared_workflow':
        return 'bg-indigo-600 text-white shadow-md border-indigo-600';
      default:
        return 'bg-slate-800 text-white shadow-md border-slate-800';
    }
  };

  const currentPresets = presets[selectedAgent] || [];

  return (
    <div className={`bg-white rounded-2xl shadow-sm border border-slate-200 overflow-hidden ${compactMode ? 'p-4' : 'p-6'}`}>
      
      {/* Header Bar */}
      <div className="flex flex-col md:flex-row md:items-center justify-between pb-5 border-b border-slate-100 gap-4">
        <div>
          <div className="flex items-center gap-2">
            <span className="p-2 rounded-xl bg-purple-100 text-purple-700">
              <Terminal size={20} />
            </span>
            <div>
              <h2 className="text-xl font-bold text-slate-800 flex items-center gap-2">
                {title || (lockAgent ? `${selectedAgent.toUpperCase()} Agent Direct Console` : 'Autonomous Agent Testing Console')}
                <span className="text-xs px-2.5 py-0.5 rounded-full bg-emerald-100 text-emerald-800 font-semibold border border-emerald-200">
                  Real Backend Engine
                </span>
                <span className="text-xs px-2.5 py-0.5 rounded-full bg-slate-100 text-slate-700 font-medium">
                  Dry-Run Isolated
                </span>
              </h2>
              <p className="text-xs text-slate-500 mt-0.5">
                {subtitle || 'Inspect live model inference, deterministic business rules, LangGraph execution traces, and structured multi-agent decisions.'}
              </p>
            </div>
          </div>
        </div>

        {/* Console / History Tabs */}
        <div className="flex items-center gap-1 bg-slate-100 p-1 rounded-xl self-start">
          <button
            onClick={() => setActiveTab('console')}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold flex items-center gap-1.5 transition ${
              activeTab === 'console' ? 'bg-white text-slate-800 shadow-sm' : 'text-slate-600 hover:text-slate-900'
            }`}
          >
            <Sliders size={14} /> Interactive Console
          </button>
          <button
            onClick={() => {
              setActiveTab('history');
              fetchSessions();
            }}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold flex items-center gap-1.5 transition ${
              activeTab === 'history' ? 'bg-white text-slate-800 shadow-sm' : 'text-slate-600 hover:text-slate-900'
            }`}
          >
            <History size={14} /> Persisted Sessions
          </button>
        </div>
      </div>

      {activeTab === 'console' && (
        <div className="mt-5 space-y-6">

          {/* 1. Agent Selector (Unlocked for Admin, or visible as single selection) */}
          {!lockAgent && (
            <div>
              <div className="flex items-center justify-between mb-2">
                <label className="text-xs font-bold uppercase tracking-wider text-slate-500">
                  Select Target Agent
                </label>
                <span className="text-xs text-slate-400">
                  All 5 Stakeholders + Shared Orchestrator
                </span>
              </div>
              <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2">
                {[
                  { id: 'farmer', name: 'Farmer Agent', sub: 'Floor & Spoilage' },
                  { id: 'buyer', name: 'Buyer Agent', sub: 'Budget & Ceiling' },
                  { id: 'transport', name: 'Transport Agent', sub: 'Fleet & Reefer' },
                  { id: 'warehouse', name: 'Warehouse Agent', sub: 'Cold Chain & MT' },
                  { id: 'processor', name: 'Processor Agent', sub: 'Yield & Moisture' },
                  { id: 'shared_workflow', name: 'Shared Workflow', sub: '5-Stage Orchestrator' }
                ].map((ag) => {
                  const isActive = selectedAgent === ag.id;
                  return (
                    <button
                      key={ag.id}
                      type="button"
                      onClick={() => {
                        setSelectedAgent(ag.id);
                        setExecutionResult(null);
                        setError(null);
                      }}
                      className={`flex flex-col text-left p-3 rounded-xl border transition cursor-pointer ${
                        isActive
                          ? getAgentActiveBg(ag.id)
                          : getAgentBadgeColor(ag.id)
                      }`}
                    >
                      <div className="flex items-center justify-between w-full">
                        <span className="font-bold text-xs">{ag.name}</span>
                        {getAgentIcon(ag.id, 14)}
                      </div>
                      <span className={`text-[10px] mt-1 ${isActive ? 'text-white/80' : 'text-slate-500'}`}>
                        {ag.sub}
                      </span>
                    </button>
                  );
                })}
              </div>
            </div>
          )}

          {/* 2. Test Mode & Scenario Presets */}
          <div className="bg-slate-50 rounded-xl p-4 border border-slate-200">
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 mb-3">
              <div className="flex items-center gap-2">
                <Sparkles size={16} className="text-purple-600" />
                <span className="text-xs font-bold text-slate-700 uppercase tracking-wider">
                  Test Modes & Realistic Presets
                </span>
              </div>
              
              {/* Test Mode Selector */}
              <div className="flex items-center gap-1.5 flex-wrap">
                {['realistic', 'adversarial', 'understanding', 'handoff', 'custom'].map((mode) => (
                  <button
                    key={mode}
                    type="button"
                    onClick={() => setTestMode(mode)}
                    className={`text-xs px-2.5 py-1 rounded-lg font-medium capitalize border transition ${
                      testMode === mode
                        ? 'bg-slate-800 text-white border-slate-800 shadow-sm'
                        : 'bg-white text-slate-600 border-slate-200 hover:bg-slate-100'
                    }`}
                  >
                    {mode === 'adversarial' ? '⚠️ Adversarial' : mode}
                  </button>
                ))}
              </div>
            </div>

            {/* Presets List */}
            {currentPresets.length > 0 && (
              <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-2">
                {currentPresets.map((preset) => (
                  <button
                    key={preset.id}
                    type="button"
                    onClick={() => loadPreset(preset)}
                    className={`text-left p-2.5 rounded-lg border text-xs transition flex flex-col justify-between ${
                      message === preset.message
                        ? 'bg-purple-50 border-purple-300 text-purple-900 ring-1 ring-purple-400'
                        : 'bg-white border-slate-200 text-slate-700 hover:border-slate-300 hover:shadow-xs'
                    }`}
                  >
                    <div>
                      <div className="flex items-center justify-between font-bold">
                        <span>{preset.title}</span>
                        <span className={`text-[10px] px-1.5 py-0.5 rounded uppercase font-semibold ${
                          preset.mode === 'adversarial' ? 'bg-red-100 text-red-700' : 'bg-blue-100 text-blue-700'
                        }`}>
                          {preset.mode}
                        </span>
                      </div>
                      <p className="text-[11px] text-slate-500 mt-1 line-clamp-2">
                        {preset.description}
                      </p>
                    </div>
                  </button>
                ))}
              </div>
            )}
          </div>

          {/* 3. Interactive Message & Context Input */}
          <div className="space-y-3">
            <div>
              <div className="flex items-center justify-between mb-1.5">
                <label className="text-xs font-bold uppercase tracking-wider text-slate-600 flex items-center gap-1.5">
                  <Send size={13} className="text-purple-600" />
                  Message to {selectedAgent.toUpperCase()} Agent
                </label>
                <button
                  type="button"
                  onClick={() => setShowAdvancedParams(!showAdvancedParams)}
                  className="text-xs text-purple-600 hover:text-purple-800 flex items-center gap-1 font-medium"
                >
                  {showAdvancedParams ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
                  {showAdvancedParams ? 'Hide Context Variables' : 'Configure Context Variables'}
                </button>
              </div>

              <textarea
                value={message}
                onChange={(e) => setMessage(e.target.value)}
                rows={3}
                placeholder={`Type natural instruction or counter-offer to ${selectedAgent} agent (e.g., "We offer ₹32/kg prompt delivery for 2,500kg Onion.")`}
                className="w-full text-sm p-3 rounded-xl border border-slate-300 focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-purple-500 font-sans shadow-inner"
              />
            </div>

            {/* Context Accordion */}
            {showAdvancedParams && (
              <div className="bg-slate-50 p-4 rounded-xl border border-slate-200 grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-3 text-xs">
                <div>
                  <label className="font-semibold text-slate-600 block mb-1">Crop</label>
                  <input
                    type="text"
                    value={contextFields.crop || ''}
                    onChange={(e) => setContextFields({ ...contextFields, crop: e.target.value })}
                    className="w-full p-2 rounded-lg border border-slate-300 bg-white"
                  />
                </div>
                <div>
                  <label className="font-semibold text-slate-600 block mb-1">Quantity (kg)</label>
                  <input
                    type="number"
                    value={contextFields.quantity || ''}
                    onChange={(e) => setContextFields({ ...contextFields, quantity: parseFloat(e.target.value) || 0 })}
                    className="w-full p-2 rounded-lg border border-slate-300 bg-white"
                  />
                </div>
                <div>
                  <label className="font-semibold text-slate-600 block mb-1">Offer Price (₹/kg)</label>
                  <input
                    type="number"
                    value={contextFields.price || contextFields.offer_price || ''}
                    onChange={(e) => setContextFields({ ...contextFields, price: parseFloat(e.target.value) || 0, offer_price: parseFloat(e.target.value) || 0 })}
                    className="w-full p-2 rounded-lg border border-slate-300 bg-white"
                  />
                </div>
                <div>
                  <label className="font-semibold text-slate-600 block mb-1">Floor / Min Price (₹)</label>
                  <input
                    type="number"
                    value={contextFields.min_price || ''}
                    onChange={(e) => setContextFields({ ...contextFields, min_price: parseFloat(e.target.value) || 0 })}
                    className="w-full p-2 rounded-lg border border-slate-300 bg-white"
                  />
                </div>
                <div>
                  <label className="font-semibold text-slate-600 block mb-1">Ceiling / Reservation (₹)</label>
                  <input
                    type="number"
                    value={contextFields.reservation_price || ''}
                    onChange={(e) => setContextFields({ ...contextFields, reservation_price: parseFloat(e.target.value) || 0 })}
                    className="w-full p-2 rounded-lg border border-slate-300 bg-white"
                  />
                </div>
                <div>
                  <label className="font-semibold text-slate-600 block mb-1">Moisture (%)</label>
                  <input
                    type="number"
                    value={contextFields.moisture || ''}
                    onChange={(e) => setContextFields({ ...contextFields, moisture: parseFloat(e.target.value) || 0 })}
                    className="w-full p-2 rounded-lg border border-slate-300 bg-white"
                  />
                </div>
                <div>
                  <label className="font-semibold text-slate-600 block mb-1">Holding Duration (Days)</label>
                  <input
                    type="number"
                    value={contextFields.holding_days || ''}
                    onChange={(e) => setContextFields({ ...contextFields, holding_days: parseInt(e.target.value) || 0 })}
                    className="w-full p-2 rounded-lg border border-slate-300 bg-white"
                  />
                </div>
                <div>
                  <label className="font-semibold text-slate-600 block mb-1">Distance (km)</label>
                  <input
                    type="number"
                    value={contextFields.distance_km || ''}
                    onChange={(e) => setContextFields({ ...contextFields, distance_km: parseFloat(e.target.value) || 0 })}
                    className="w-full p-2 rounded-lg border border-slate-300 bg-white"
                  />
                </div>
              </div>
            )}

            {/* Error Banner */}
            {error && (
              <div className="p-3 rounded-xl bg-red-50 border border-red-200 text-red-800 text-xs flex items-center gap-2">
                <AlertTriangle size={16} className="text-red-500 shrink-0" />
                <span>{error}</span>
              </div>
            )}

            {/* Execute Button */}
            <div className="flex items-center justify-between pt-1">
              <div className="text-xs text-slate-500 flex items-center gap-1.5">
                <ShieldCheck size={14} className="text-emerald-600" />
                <span>Business Invariants Active: Floor enforcement, crop boundary & zero binding commitments.</span>
              </div>

              <button
                type="button"
                onClick={handleExecute}
                disabled={loading}
                className="px-5 py-2.5 rounded-xl bg-purple-600 hover:bg-purple-700 text-white font-bold text-xs flex items-center gap-2 shadow-md transition disabled:opacity-50"
              >
                {loading ? (
                  <>
                    <RefreshCw size={14} className="animate-spin" />
                    Executing Real Agent...
                  </>
                ) : (
                  <>
                    <Play size={14} />
                    Run Real Backend Test
                  </>
                )}
              </button>
            </div>
          </div>

          {/* 4. Execution Output & Trace */}
          {executionResult && (
            <div className="mt-6 border border-slate-200 rounded-2xl bg-white overflow-hidden shadow-sm">
              
              {/* Output Top Bar */}
              <div className="p-4 bg-slate-900 text-white flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                <div className="flex items-center gap-3">
                  <span className={`px-2.5 py-1 rounded-full text-xs font-bold uppercase tracking-wider flex items-center gap-1 ${
                    executionResult.status === 'SUCCESS' ? 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/30' : 'bg-red-500/20 text-red-300 border border-red-500/30'
                  }`}>
                    {executionResult.status === 'SUCCESS' ? <CheckCircle2 size={13} /> : <XCircle size={13} />}
                    {executionResult.status}
                  </span>

                  <span className="text-xs font-mono px-2 py-0.5 rounded bg-slate-800 text-slate-300">
                    Decision: <strong className="text-white">{executionResult.decision}</strong>
                  </span>

                  {executionResult.counter_price != null && (
                    <span className="text-xs font-mono px-2 py-0.5 rounded bg-purple-900/60 text-purple-200 border border-purple-700/50">
                      Counter/Rate: ₹{executionResult.counter_price}
                    </span>
                  )}
                </div>

                <div className="flex items-center gap-3 text-xs text-slate-400 font-mono">
                  <span className="flex items-center gap-1">
                    <Clock size={13} /> {executionResult.latency_ms}ms
                  </span>
                  <span className="px-2 py-0.5 rounded bg-slate-800 text-slate-300">
                    {executionResult.model_info?.engine || 'Deterministic Rules'}
                  </span>
                  <button
                    type="button"
                    onClick={copyExecutionTrace}
                    className="p-1.5 hover:bg-slate-800 rounded text-slate-300 hover:text-white transition"
                    title="Copy full JSON execution payload"
                  >
                    {copiedTrace ? <Check size={14} className="text-emerald-400" /> : <Copy size={14} />}
                  </button>
                </div>
              </div>

              {/* Natural Agent Response */}
              <div className="p-4 border-b border-slate-100 bg-slate-50/50">
                <div className="text-xs font-bold uppercase tracking-wider text-slate-500 mb-1 flex items-center gap-1.5">
                  <Bot size={14} className="text-purple-600" />
                  Agent Response Message
                </div>
                <p className="text-sm text-slate-800 font-medium leading-relaxed bg-white p-3 rounded-xl border border-slate-200">
                  {executionResult.response_message}
                </p>
              </div>

              {/* Shared Workflow Pipeline Visualizer (Only for Shared Workflow) */}
              {selectedAgent === 'shared_workflow' && executionResult.structured_result && (
                <div className="p-4 bg-indigo-50/60 border-b border-indigo-100">
                  <div className="text-xs font-bold uppercase tracking-wider text-indigo-900 mb-2 flex items-center gap-1.5">
                    <GitMerge size={14} className="text-indigo-600" />
                    Turnkey 5-Stage Orchestration Pipeline
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-5 gap-2 text-xs">
                    <div className="bg-white p-3 rounded-xl border border-indigo-200">
                      <div className="font-bold text-blue-700">Stage 1: Buyer</div>
                      <div className="text-slate-600 mt-1">Requirement: {executionResult.structured_result.stages_completed >= 1 ? 'Approved' : 'Pending'}</div>
                      <div className="text-[11px] text-slate-400">Ceiling: ₹{contextFields.reservation_price || 36}/kg</div>
                    </div>
                    <div className="bg-white p-3 rounded-xl border border-indigo-200">
                      <div className="font-bold text-emerald-700">Stage 2: Farmer</div>
                      <div className="text-slate-600 mt-1">Produce Deal: ₹{executionResult.structured_result.produce_price_per_kg}/kg</div>
                      <div className="text-[11px] text-slate-400">Total: ₹{executionResult.structured_result.produce_settlement_inr?.toLocaleString()}</div>
                    </div>
                    <div className="bg-white p-3 rounded-xl border border-indigo-200">
                      <div className="font-bold text-amber-700">Stage 3: Transport</div>
                      <div className="text-slate-600 mt-1">Freight: ₹{executionResult.structured_result.transport_freight_inr?.toLocaleString()}</div>
                      <div className="text-[11px] text-slate-400">Carrier Route Assigned</div>
                    </div>
                    <div className="bg-white p-3 rounded-xl border border-indigo-200">
                      <div className="font-bold text-purple-700">Stage 4: Warehouse</div>
                      <div className="text-slate-600 mt-1">Storage: ₹{executionResult.structured_result.storage_cost_inr?.toLocaleString()}</div>
                      <div className="text-[11px] text-slate-400">Cold Chain Reserved</div>
                    </div>
                    <div className="bg-white p-3 rounded-xl border border-indigo-200">
                      <div className="font-bold text-cyan-700">Stage 5: Processor</div>
                      <div className="text-slate-600 mt-1">Conversion: ₹{executionResult.structured_result.processing_cost_inr?.toLocaleString()}</div>
                      <div className="text-[11px] text-slate-400">Yield Projected</div>
                    </div>
                  </div>

                  {/* Turnkey Summary Metrics */}
                  <div className="mt-3 flex flex-wrap items-center justify-between p-3 bg-white rounded-xl border border-indigo-200 text-xs">
                    <div>
                      <span className="text-slate-500">Net Turnkey Supply Chain Cost: </span>
                      <strong className="text-indigo-900 text-sm">₹{executionResult.structured_result.total_supply_chain_cost_inr?.toLocaleString()}</strong>
                      <span className="text-slate-500 ml-2">(Landed Rate: ₹{executionResult.structured_result.net_landed_rate_per_kg}/kg)</span>
                    </div>
                    <div className="font-mono text-[11px] text-slate-500">
                      Contract Hash: <span className="text-indigo-700 font-semibold">{executionResult.structured_result.contract_hash?.slice(0, 14)}...</span>
                    </div>
                  </div>
                </div>
              )}

              {/* Execution Trace Timeline */}
              {executionResult.execution_trace && executionResult.execution_trace.length > 0 && (
                <div className="p-4 border-b border-slate-100">
                  <div className="text-xs font-bold uppercase tracking-wider text-slate-600 mb-3 flex items-center gap-1.5">
                    <Layers size={14} className="text-purple-600" />
                    Backend Execution Trace & Validation Nodes
                  </div>

                  <div className="space-y-2">
                    {executionResult.execution_trace.map((tr: any, idx: number) => (
                      <div
                        key={idx}
                        className="flex items-start gap-3 p-2.5 rounded-xl bg-slate-50 border border-slate-200 text-xs"
                      >
                        <span className="w-5 h-5 rounded-full bg-purple-100 text-purple-700 font-bold flex items-center justify-center shrink-0 text-[10px]">
                          {tr.step || tr.stage || idx + 1}
                        </span>
                        <div className="flex-1">
                          <div className="flex items-center gap-2">
                            <span className="font-bold text-slate-800">
                              {tr.component || tr.agent || 'ValidationNode'}
                            </span>
                            <span className={`text-[10px] px-1.5 py-0.2 rounded font-semibold ${
                              ['PASSED', 'SUCCESS', 'CONFIRMED', 'MATCHED', 'ALLOCATED', 'COMPLETED', 'AGREED'].includes(tr.status)
                                ? 'bg-emerald-100 text-emerald-800'
                                : 'bg-amber-100 text-amber-800'
                            }`}>
                              {tr.status}
                            </span>
                          </div>
                          <p className="text-slate-600 mt-0.5 font-mono text-[11px]">
                            {tr.detail}
                          </p>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* Structured Payload Accordion */}
              <div className="p-4 bg-slate-50">
                <details className="cursor-pointer">
                  <summary className="text-xs font-bold text-slate-600 uppercase tracking-wider flex items-center gap-1.5">
                    <FileCode size={14} className="text-slate-500" />
                    Inspect Sanitized Context & Structured JSON Payload
                  </summary>
                  <pre className="mt-3 p-3 bg-slate-900 text-emerald-400 rounded-xl text-xs font-mono overflow-x-auto max-h-72">
                    {JSON.stringify(executionResult.structured_result || executionResult, null, 2)}
                  </pre>
                </details>
              </div>

            </div>
          )}

        </div>
      )}

      {/* Persisted Sessions History View */}
      {activeTab === 'history' && (
        <div className="mt-5 space-y-3">
          <div className="flex items-center justify-between mb-2">
            <span className="text-xs font-bold uppercase tracking-wider text-slate-500">
              Audit Log: Persisted Agent Test Sessions
            </span>
            <button
              type="button"
              onClick={fetchSessions}
              className="text-xs text-purple-600 hover:text-purple-800 font-semibold flex items-center gap-1"
            >
              <RefreshCw size={12} /> Refresh
            </button>
          </div>

          {sessions.length === 0 ? (
            <div className="p-8 text-center text-slate-400 text-sm border border-dashed border-slate-200 rounded-xl">
              No previous test sessions found. Run a test from the console to record traces in the database.
            </div>
          ) : (
            <div className="divide-y divide-slate-100 border border-slate-200 rounded-xl overflow-hidden">
              {sessions.map((sess: any) => (
                <div
                  key={sess.session_id}
                  onClick={() => {
                    setExecutionResult({
                      status: sess.is_success ? 'SUCCESS' : 'FAILED',
                      decision: sess.output_decision,
                      response_message: sess.output_message,
                      counter_price: sess.counter_price,
                      model_info: sess.model_info,
                      execution_trace: sess.execution_trace,
                      structured_result: sess.structured_result,
                      latency_ms: sess.latency_ms
                    });
                    setSelectedAgent(sess.agent_type);
                    setMessage(sess.input_message);
                    setActiveTab('console');
                  }}
                  className="p-3 bg-white hover:bg-slate-50 transition cursor-pointer flex items-center justify-between text-xs"
                >
                  <div className="flex items-center gap-3">
                    {getAgentIcon(sess.agent_type, 18)}
                    <div>
                      <div className="font-bold text-slate-800 flex items-center gap-2">
                        <span className="capitalize">{sess.agent_type}</span>
                        <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-slate-100 text-slate-600">
                          {sess.test_mode}
                        </span>
                        <span className={`text-[10px] px-1.5 py-0.5 rounded font-bold ${
                          sess.is_success ? 'bg-emerald-100 text-emerald-800' : 'bg-red-100 text-red-800'
                        }`}>
                          {sess.output_decision}
                        </span>
                      </div>
                      <p className="text-slate-500 text-[11px] truncate max-w-md mt-0.5">
                        {sess.input_message}
                      </p>
                    </div>
                  </div>

                  <div className="text-right text-[11px] text-slate-400 font-mono">
                    <div>{sess.latency_ms}ms</div>
                    <div>{new Date(sess.created_at).toLocaleTimeString()}</div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

    </div>
  );
}
