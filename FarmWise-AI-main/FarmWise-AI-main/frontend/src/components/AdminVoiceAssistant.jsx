import React, { useState, useRef, useEffect } from 'react';
import {
  Mic, MicOff, Send, Volume2, VolumeX, Sparkles,
  Loader2, RotateCcw, MapPin, MessageSquare, Square, RefreshCw
} from 'lucide-react';
import { api } from '../services/api';

const EXAMPLE_COMMANDS = {
  auto: [
    "Show banana crops",
    "à®µà®¾à®´à¯ˆ à®ªà®¯à®¿à®°à¯ à®‰à®³à¯à®³ à®ªà®£à¯à®£à¯ˆà®•à®³à¯ˆ à®•à®¾à®Ÿà¯à®Ÿà¯",
    "Endha village la banana disease adhigama irukku?",
    "à®¨à¯‹à®¯à¯ à®ªà®¾à®¤à®¿à®•à¯à®•à®ªà¯à®ªà®Ÿà¯à®Ÿ à®µà®¾à®´à¯ˆ à®ªà®£à¯à®£à¯ˆà®•à®³à¯ˆ à®•à®¾à®Ÿà¯à®Ÿà¯",
    "Reset filters"
  ],
  en: [
    "Show banana crops",
    "Show unhealthy banana crops",
    "Find the village with the highest disease count",
    "Compare banana and cotton crop health",
    "Reset filters"
  ],
  ta: [
    "à®µà®¾à®´à¯ˆ à®ªà®¯à®¿à®°à¯ à®‰à®³à¯à®³ à®ªà®£à¯à®£à¯ˆà®•à®³à¯ˆ à®•à®¾à®Ÿà¯à®Ÿà¯",
    "à®¨à¯‹à®¯à¯ à®ªà®¾à®¤à®¿à®•à¯à®•à®ªà¯à®ªà®Ÿà¯à®Ÿ à®µà®¾à®´à¯ˆ à®ªà®£à¯à®£à¯ˆà®•à®³à¯ˆ à®•à®¾à®Ÿà¯à®Ÿà¯",
    "à®…à®¤à®¿à®• à®ªà®¾à®¤à®¿à®ªà¯à®ªà¯ à®‰à®³à¯à®³ à®•à®¿à®°à®¾à®®à®™à¯à®•à®³à¯ à®Žà®µà¯ˆ?",
    "à®…à®©à¯ˆà®¤à¯à®¤à¯ˆà®¯à¯à®®à¯ à®¨à¯€à®•à¯à®•à¯"
  ]
};

const STATE_LABELS = {
  IDLE: null,
  LISTENING: 'Listening to your command... (click Mic again to stop)',
  TRANSCRIBING: 'Converting speech to text (Whisper)...',
  UNDERSTANDING: 'Understanding your request...',
  FETCHING_DATA: 'Retrieving farm records...',
  APPLYING_MAP_FILTERS: 'Updating map filters...',
  SPEAKING: 'Speaking full response...',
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
  const [voiceLang, setVoiceLang] = useState('auto'); // 'auto' | 'en' | 'ta'
  const [transcriptionProvider, setTranscriptionProvider] = useState(null);
  const [ttsProvider, setTtsProvider] = useState(null);
  const [isMuted, setIsMuted] = useState(false);
  const [inputText, setInputText] = useState('');
  const [messages, setMessages] = useState([
    {
      role: 'assistant',
      text: 'Admin Voice GIS Assistant ready (Auto: English / à®¤à®®à®¿à®´à¯ / Tanglish). Speak or type a command.',
      lang: 'en'
    }
  ]);

  const recognitionRef = useRef(null);
  const mediaRecorderRef = useRef(null);
  const abortControllerRef = useRef(null);
  const audioRef = useRef(null);
  const audioUrlRef = useRef(null);

  const cleanupAudio = () => {
    if (audioRef.current) {
      try {
        audioRef.current.pause();
        audioRef.current.currentTime = 0;
      } catch (_) {}
      audioRef.current = null;
    }
    if (audioUrlRef.current) {
      URL.revokeObjectURL(audioUrlRef.current);
      audioUrlRef.current = null;
    }
    if ('speechSynthesis' in window) {
      window.speechSynthesis.cancel();
    }
  };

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
      cleanupAudio();
    };
  }, []);

  const stopSpeaking = () => {
    cleanupAudio();
    if (agentState === 'SPEAKING') {
      setAgentState('COMPLETED');
    }
  };

  const speakWithBrowserFallback = (text, lang) => {
    if (!('speechSynthesis' in window)) {
      setAgentState('COMPLETED');
      return;
    }
    try {
      window.speechSynthesis.cancel();
      const utterance = new SpeechSynthesisUtterance(text);
      const isTa = lang === 'ta' || /[\u0b80-\u0bff]/.test(text);
      utterance.lang = isTa ? 'ta-IN' : 'en-IN';
      const voices = window.speechSynthesis.getVoices() || [];
      const preferred = voices.find((v) => v.lang?.toLowerCase().startsWith(isTa ? 'ta' : 'en'));
      if (preferred) utterance.voice = preferred;
      utterance.rate = 0.96;
      utterance.onstart = () => setAgentState('SPEAKING');
      utterance.onend = () => setAgentState('COMPLETED');
      utterance.onerror = () => setAgentState('COMPLETED');
      setTtsProvider('Browser TTS');
      window.speechSynthesis.speak(utterance);
    } catch (_) {
      setAgentState('COMPLETED');
    }
  };

  const speakResponse = async (text, lang = 'en', signal = null) => {
    if (isMuted || !text) {
      setAgentState('COMPLETED');
      return;
    }
    cleanupAudio();
    try {
      setAgentState('SPEAKING');
      const blob = await api.adminVoiceGisTTS(text, lang, signal);
      const url = URL.createObjectURL(blob);
      audioUrlRef.current = url;
      const audio = new Audio(url);
      audioRef.current = audio;
      setTtsProvider('Neural TTS');
      audio.onended = () => {
        cleanupAudio();
        setAgentState('COMPLETED');
      };
      audio.onerror = () => {
        cleanupAudio();
        speakWithBrowserFallback(text, lang);
      };
      await audio.play();
    } catch (err) {
      if (err?.name === 'CanceledError' || err?.code === 'ERR_CANCELED') return;
      speakWithBrowserFallback(text, lang);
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

      const displayText = res.display_text || res.spoken_response || `Updated map with ${res.total_matches ?? 0} matching farms.`;
      const speechText = res.speech_text || displayText;
      const responseLang = res.language || (voiceLang === 'ta' ? 'ta' : 'en');

      setMessages((prev) => [
        ...prev,
        {
          role: 'assistant',
          text: displayText,
          speechText,
          lang: responseLang,
          analytics: res.analytics_summary || null
        }
      ]);
      await speakResponse(speechText, responseLang, controller.signal);
    } catch (err) {
      if (err?.name === 'CanceledError' || err?.code === 'ERR_CANCELED') return;
      const errMsg =
        err?.response?.status === 403
          ? 'Access denied: Administrator privileges are required.'
          : 'Could not process voice GIS query. Please try again.';
      setAgentState('ERROR');
      setMessages((prev) => [...prev, { role: 'assistant', text: errMsg, lang: 'en' }]);
    }
  };

  const startWhisperRecording = async () => {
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
          setMessages((prev) => [...prev, { role: 'assistant', text: 'No audio captured. Please try again.', lang: 'en' }]);
          setAgentState('IDLE');
          return;
        }
        setAgentState('TRANSCRIBING');
        let whisperSucceeded = false;
        try {
          const res = await api.adminVoiceGisTranscribe(blob, voiceLang);
          if (res && res.transcript && res.transcript.trim()) {
            whisperSucceeded = true;
            await handleVoiceQuery(res.transcript.trim(), res.provider || 'Whisper (Groq)');
            return;
          }
          // Whisper returned empty / no_api_key — fall through to browser STT
        } catch (_whisperErr) {
          // Network error — fall through to browser STT
        }
        if (!whisperSucceeded) {
          // Browser STT fallback
          const SpeechRecognitionAPI = window.SpeechRecognition || window.webkitSpeechRecognition;
          if (SpeechRecognitionAPI) {
            setAgentState('LISTENING');
            setMessages((prev) => [...prev, { role: 'assistant', text: 'Using browser speech recognition. Speak now.', lang: 'en' }]);
            const recognition = new SpeechRecognitionAPI();
            recognition.lang = voiceLang === 'ta' ? 'ta-IN' : 'en-IN';
            recognition.interimResults = false;
            let gotFallbackResult = false;
            recognition.onresult = (event) => {
              const t = event.results && event.results[0] && event.results[0][0] && event.results[0][0].transcript;
              if (t && t.trim()) { gotFallbackResult = true; handleVoiceQuery(t.trim(), 'Browser STT'); }
            };
            recognition.onerror = () => { if (!gotFallbackResult) setAgentState('IDLE'); };
            recognition.onend = () => { if (!gotFallbackResult) setAgentState('IDLE'); };
            recognition.start();
          } else {
            setMessages((prev) => [...prev, { role: 'assistant', text: 'Voice recognition unavailable. Please type your query.', lang: 'en' }]);
            setAgentState('IDLE');
          }
        }
      };

      setAgentState('LISTENING');
      recorder.start();
      setTimeout(() => {
        if (recorder.state === 'recording') recorder.stop();
      }, 7000);
    } catch (err) {
      setAgentState('ERROR');
      setMessages((prev) => [
        ...prev,
        { role: 'assistant', text: 'Microphone permission denied or unavailable. Please type your query.', lang: 'en' }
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
      } else {
        setAgentState('IDLE');
      }
      return;
    }

    stopSpeaking();

    // For Auto or Tamil mode, prefer Whisper (supports Tamil + English + Tanglish reliably)
    if ((voiceLang === 'auto' || voiceLang === 'ta') && navigator.mediaDevices?.getUserMedia) {
      startWhisperRecording();
      return;
    }

    const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRecognition) {
      startWhisperRecording();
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
      if (!gotResult) startWhisperRecording();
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
      startWhisperRecording();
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
              {ttsProvider && (
                <span className="text-[10px] font-medium px-2 py-0.5 rounded-full bg-emerald-500/15 text-emerald-200">
                  {ttsProvider}
                </span>
              )}
            </h3>
            <p className="text-xs text-slate-300">
              {STATE_LABELS[agentState] || 'Speak naturally in English, à®¤à®®à®¿à®´à¯, or Tanglish to filter crops, analyze hotspots, or zoom the map.'}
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
            <option value="auto" className="text-slate-900">Auto (EN / à®¤à®®à®¿à®´à¯)</option>
            <option value="en" className="text-slate-900">English</option>
            <option value="ta" className="text-slate-900">à®¤à®®à®¿à®´à¯ (Tamil)</option>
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

          {lastAssistantMsg && agentState !== 'SPEAKING' && (
            <button
              onClick={() => speakResponse(lastAssistantMsg.speechText || lastAssistantMsg.text, lastAssistantMsg.lang || 'en')}
              className="p-2 rounded-xl bg-white/10 hover:bg-white/20 text-slate-200 transition-colors cursor-pointer"
              title="Replay Last Response"
            >
              <RefreshCw className="w-4 h-4" />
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
            <span>{isListening ? 'Stop Mic' : 'Speak'}</span>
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
            placeholder='Try: "Show unhealthy banana crops", "à®µà®¾à®´à¯ˆ à®ªà®¯à®¿à®°à¯ à®•à®¾à®Ÿà¯à®Ÿà¯", or "Endha village la disease adhigam?"'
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
        {(EXAMPLE_COMMANDS[voiceLang] || EXAMPLE_COMMANDS.auto).map((cmd) => (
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

