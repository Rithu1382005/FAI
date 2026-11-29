import React, { useState, useRef, useEffect } from 'react';
import {
  Mic, MicOff, Send, Volume2, VolumeX, Sparkles,
  Loader2, RotateCcw, MapPin, MessageSquare, Square
} from 'lucide-react';
import { api } from '../services/api';

const EXAMPLE_COMMANDS = {
  en: [
    "Show banana crops",
    "Show unhealthy banana crops",
    "Find the village with the highest disease count",
    "Compare banana and cotton crop health",
    "Reset filters"
  ],
  ta: [
    "வாழை பயிர் உள்ள பண்ணைகளை காட்டு",
    "நோய் பாதிக்கப்பட்ட வாழை பண்ணைகளை காட்டு",
    "அதிக பாதிப்பு உள்ள கிராமங்கள் எவை?",
    "அனைத்தையும் நீக்கு"
  ]
};

const STATE_LABELS = {
  IDLE: null,
  LISTENING: 'Listening to your command...',
  TRANSCRIBING: 'Converting speech to text (Whisper)...',
  UNDERSTANDING: 'Understanding your request...',
  FETCHING_DATA: 'Retrieving farm records...',
  APPLYING_MAP_FILTERS: 'Updating map filters...',
  SPEAKING: 'Speaking response...',
  COMPLETED: null,
  ERROR: 'Error processing command'
};

export default function AdminVoiceAssistant({
  currentFilters,
  onApplyFilters,
  onResetFilters,
  onZoomTo
}) {
  const [agentState, setAgentState] = useState('IDLE');
  const [voiceLang, setVoiceLang] = useState('en'); // 'en' | 'ta'
  const [transcriptionProvider, setTranscriptionProvider] = useState(null);
  const [isMuted, setIsMuted] = useState(false);
  const [inputText, setInputText] = useState('');
  const [messages, setMessages] = useState([
    {
      role: 'assistant',
      text: 'Admin Voice GIS Assistant ready. Speak or type a command to filter crops, analyze disease hotspots, or zoom the map.'
    }
  ]);

  const recognitionRef = useRef(null);
  const mediaRecorderRef = useRef(null);
  const abortControllerRef = useRef(null);

  useEffect(() => {
    return () => {
      if (recognitionRef.current) {
        try { recognitionRef.current.stop(); } catch (_) {}
      }
      if (mediaRecorderRef.current && mediaRecorderRef.current.state !== 'inactive') {
        try { mediaRecorderRef.current.stop(); } catch (_) {}
      }
      if (abortControllerRef.current) {
        abortControllerRef.current.abort();
      }
      if ('speechSynthesis' in window) {
        window.speechSynthesis.cancel();
      }
    };
  }, []);

  const stopSpeaking = () => {
    if ('speechSynthesis' in window) {
      window.speechSynthesis.cancel();
    }
    if (agentState === 'SPEAKING') {
      setAgentState('COMPLETED');
    }
  };

  const speakResponse = (text) => {
    if (isMuted || !('speechSynthesis' in window) || !text) {
      setAgentState('COMPLETED');
      return;
    }
    try {
      window.speechSynthesis.cancel();
      const utterance = new SpeechSynthesisUtterance(text);
      utterance.lang = voiceLang === 'ta' ? 'ta-IN' : 'en-IN';
      const voices = window.speechSynthesis.getVoices() || [];
      const preferred = voices.find((v) => v.lang?.toLowerCase().startsWith(voiceLang === 'ta' ? 'ta' : 'en'));
      if (preferred) utterance.voice = preferred;
      utterance.rate = 1.02;
      utterance.onstart = () => setAgentState('SPEAKING');
      utterance.onend = () => setAgentState('COMPLETED');
      utterance.onerror = () => setAgentState('COMPLETED');
      window.speechSynthesis.speak(utterance);
    } catch (err) {
      console.warn('TTS playback failed:', err);
      setAgentState('COMPLETED');
    }
  };

  const handleVoiceQuery = async (queryText, providerLabel = null) => {
    const trimmed = (queryText || '').trim();
    if (!trimmed) {
      setAgentState('ERROR');
      return;
    }

    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
    }
    const controller = new AbortController();
    abortControllerRef.current = controller;

    if (providerLabel) setTranscriptionProvider(providerLabel);
    setInputText('');
    const updatedMessages = [...messages, { role: 'user', text: trimmed }];
    setMessages(updatedMessages);
    setAgentState('UNDERSTANDING');

    try {
      const historyPayload = updatedMessages.slice(-6).map((m) => ({
        role: m.role,
        content: m.text
      }));

      setAgentState('FETCHING_DATA');
      const res = await api.adminVoiceGisQuery(trimmed, currentFilters, historyPayload, controller.signal, voiceLang);

      setAgentState('APPLYING_MAP_FILTERS');
      if (res.intent === 'reset') {
        onResetFilters();
      } else if (res.filters) {
        onApplyFilters(res.filters);
      }

      if (res.zoom_target && onZoomTo) {
        onZoomTo(res.zoom_target);
      }

      const replyText = res.spoken_response || `Updated map with ${res.total_matches ?? 0} matching farms.`;
      setMessages((prev) => [
        ...prev,
        {
          role: 'assistant',
          text: replyText,
          analytics: res.analytics_summary || null
        }
      ]);
      speakResponse(replyText);
    } catch (err) {
      if (err?.name === 'CanceledError' || err?.code === 'ERR_CANCELED') return;
      const errMsg =
        err?.response?.status === 403
          ? 'Access denied: Administrator privileges are required.'
          : 'Could not process voice GIS query. Please try again.';
      setAgentState('ERROR');
      setMessages((prev) => [...prev, { role: 'assistant', text: errMsg }]);
    }
  };

  const startWhisperFallback = async () => {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const recorder = new MediaRecorder(stream);
      const chunks = [];
      mediaRecorderRef.current = recorder;

      recorder.ondataavailable = (e) => {
        if (e.data.size > 0) chunks.push(e.data);
      };

      recorder.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        const blob = new Blob(chunks, { type: 'audio/webm' });
        if (blob.size === 0) {
          setAgentState('ERROR');
          setMessages((prev) => [...prev, { role: 'assistant', text: 'No audio captured. Please try again.' }]);
          return;
        }
        setAgentState('TRANSCRIBING');
        try {
          const res = await api.adminVoiceGisTranscribe(blob, voiceLang);
          if (res?.transcript) {
            await handleVoiceQuery(res.transcript, res.provider || 'Whisper Transcription');
          } else {
            setAgentState('ERROR');
          }
        } catch (err) {
          setAgentState('ERROR');
          setMessages((prev) => [
            ...prev,
            { role: 'assistant', text: 'Whisper transcription failed. Please type your query below.' }
          ]);
        }
      };

      setAgentState('LISTENING');
      recorder.start();
      setTimeout(() => {
        if (recorder.state === 'recording') recorder.stop();
      }, 6000);
    } catch (err) {
      setAgentState('ERROR');
      setMessages((prev) => [
        ...prev,
        { role: 'assistant', text: 'Microphone permission denied or unavailable. Please type your query.' }
      ]);
    }
  };

  const toggleListening = () => {
    if (agentState === 'LISTENING') {
      if (recognitionRef.current) {
        try { recognitionRef.current.stop(); } catch (_) {}
      }
      if (mediaRecorderRef.current && mediaRecorderRef.current.state === 'recording') {
        mediaRecorderRef.current.stop();
      }
      setAgentState('IDLE');
      return;
    }

    stopSpeaking();
    const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRecognition) {
      startWhisperFallback();
      return;
    }

    const recognition = new SpeechRecognition();
    recognition.lang = voiceLang === 'ta' ? 'ta-IN' : 'en-IN';
    recognition.interimResults = false;
    recognition.maxAlternatives = 1;

    let gotResult = false;
    recognition.onstart = () => setAgentState('LISTENING');
    recognition.onresult = (event) => {
      const transcript = event.results?.[0]?.[0]?.transcript;
      if (transcript && transcript.trim()) {
        gotResult = true;
        handleVoiceQuery(transcript, 'Browser Speech Recognition');
      }
    };
    recognition.onerror = () => {
      if (!gotResult) startWhisperFallback();
    };
    recognition.onend = () => {
      if (!gotResult && agentState === 'LISTENING') {
        setAgentState('IDLE');
      }
    };

    recognitionRef.current = recognition;
    try {
      recognition.start();
    } catch (_) {
      startWhisperFallback();
    }
  };

  const isListening = agentState === 'LISTENING';
  const isBusy = ['TRANSCRIBING', 'UNDERSTANDING', 'FETCHING_DATA', 'APPLYING_MAP_FILTERS'].includes(agentState);
  const lastAssistantMsg = [...messages].reverse().find((m) => m.role === 'assistant');

  return (
    <div className="bg-gradient-to-r from-emerald-950 via-slate-900 to-emerald-950 text-white rounded-2xl p-4 shadow-lg border border-emerald-800/60 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <div className="w-9 h-9 rounded-xl bg-emerald-500/20 border border-emerald-400/40 flex items-center justify-center">
            <Sparkles className="w-5 h-5 text-emerald-300" />
          </div>
          <div>
            <h3 className="text-sm font-bold tracking-tight flex items-center gap-2 flex-wrap">
              <span>Admin Voice AI GIS Assistant</span>
              <span className="text-[10px] font-semibold uppercase tracking-wider px-2 py-0.5 rounded-full bg-emerald-500/20 text-emerald-300 border border-emerald-400/30">
                Admin Only
              </span>
              {transcriptionProvider && (
                <span className="text-[10px] font-medium px-2 py-0.5 rounded-full bg-white/10 text-slate-300">
                  {transcriptionProvider}
                </span>
              )}
            </h3>
            <p className="text-xs text-slate-300">
              {STATE_LABELS[agentState] || 'Speak naturally to filter crops, analyze disease hotspots, or zoom the GIS map.'}
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <select
            value={voiceLang}
            onChange={(e) => setVoiceLang(e.target.value)}
            className="px-2.5 py-1.5 rounded-xl bg-white/10 border border-white/15 text-xs font-semibold text-white focus:outline-none cursor-pointer"
            title="Voice Language"
          >
            <option value="en" className="text-slate-900">English</option>
            <option value="ta" className="text-slate-900">தமிழ் (Tamil)</option>
          </select>

          {agentState === 'SPEAKING' && (
            <button
              onClick={stopSpeaking}
              className="px-2.5 py-2 rounded-xl bg-amber-500/20 hover:bg-amber-500/30 text-amber-200 text-xs font-semibold flex items-center gap-1.5 transition-colors cursor-pointer"
              title="Stop Speaking"
            >
              <Square className="w-3.5 h-3.5 fill-current" />
              <span>Stop</span>
            </button>
          )}

          <button
            onClick={() => {
              if (!isMuted) stopSpeaking();
              setIsMuted((prev) => !prev);
            }}
            className="p-2 rounded-xl bg-white/10 hover:bg-white/20 text-slate-200 transition-colors cursor-pointer"
            title={isMuted ? 'Unmute Voice Responses' : 'Mute Voice Responses'}
          >
            {isMuted ? <VolumeX className="w-4 h-4" /> : <Volume2 className="w-4 h-4" />}
          </button>

          <button
            onClick={() => handleVoiceQuery('Reset filters')}
            className="px-2.5 py-2 rounded-xl bg-white/10 hover:bg-white/20 text-xs font-semibold flex items-center gap-1.5 transition-colors cursor-pointer"
            title="Reset Map Filters"
          >
            <RotateCcw className="w-3.5 h-3.5" />
            <span>Reset</span>
          </button>

          <button
            onClick={toggleListening}
            disabled={isBusy}
            className={`px-3.5 py-2 rounded-xl text-xs font-bold flex items-center gap-2 transition-all cursor-pointer ${
              isListening
                ? 'bg-rose-500 hover:bg-rose-600 text-white animate-pulse shadow-lg shadow-rose-500/30'
                : 'bg-emerald-500 hover:bg-emerald-400 text-slate-950 shadow-lg shadow-emerald-500/20'
            }`}
          >
            {isListening ? <MicOff className="w-4 h-4" /> : <Mic className="w-4 h-4" />}
            <span>{isListening ? 'Listening...' : 'Speak'}</span>
          </button>
        </div>
      </div>

      {/* Input Bar */}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          handleVoiceQuery(inputText, 'Text Input');
        }}
        className="flex items-center gap-2"
      >
        <div className="relative flex-1">
          <MessageSquare className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            type="text"
            value={inputText}
            onChange={(e) => setInputText(e.target.value)}
            placeholder='Try: "Show unhealthy banana crops" or "Find the village with the highest disease count"'
            className="w-full pl-9 pr-4 py-2 rounded-xl bg-white/10 border border-white/15 text-sm text-white placeholder-slate-400 focus:outline-none focus:ring-2 focus:ring-emerald-400"
          />
        </div>
        <button
          type="submit"
          disabled={isBusy || !inputText.trim()}
          className="px-4 py-2 rounded-xl bg-emerald-500 hover:bg-emerald-400 disabled:opacity-50 text-slate-950 font-bold text-xs flex items-center gap-1.5 transition-colors cursor-pointer"
        >
          {isBusy ? <Loader2 className="w-4 h-4 animate-spin" /> : <Send className="w-4 h-4" />}
          <span>Ask</span>
        </button>
      </form>

      {/* Quick Example Pills */}
      <div className="flex flex-wrap items-center gap-1.5">
        {(EXAMPLE_COMMANDS[voiceLang] || EXAMPLE_COMMANDS.en).map((cmd) => (
          <button
            key={cmd}
            type="button"
            onClick={() => handleVoiceQuery(cmd, 'Quick Command')}
            className="text-[11px] px-2.5 py-1 rounded-full bg-white/10 hover:bg-emerald-500/25 border border-white/10 text-slate-200 transition-colors cursor-pointer"
          >
            {cmd}
          </button>
        ))}
      </div>

      {/* Latest Assistant Response */}
      {lastAssistantMsg && (
        <div className="bg-black/25 border border-white/10 rounded-xl px-3.5 py-2.5 text-xs text-emerald-100 flex items-start gap-2">
          <MapPin className="w-4 h-4 text-emerald-400 shrink-0 mt-0.5" />
          <span>{lastAssistantMsg.text}</span>
        </div>
      )}
    </div>
  );
}
