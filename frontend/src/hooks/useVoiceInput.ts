import { useCallback, useEffect, useRef, useState } from 'react';

interface SpeechRecognitionAlternativeLike {
  transcript: string;
  confidence: number;
}

interface SpeechRecognitionResultLike {
  isFinal: boolean;
  length: number;
  [index: number]: SpeechRecognitionAlternativeLike;
}

interface SpeechRecognitionResultListLike {
  length: number;
  [index: number]: SpeechRecognitionResultLike;
}

interface SpeechRecognitionEventLike {
  resultIndex: number;
  results: SpeechRecognitionResultListLike;
}

interface SpeechRecognitionErrorEventLike {
  error: string;
  message?: string;
}

interface SpeechRecognitionLike {
  continuous: boolean;
  interimResults: boolean;
  lang: string;
  onresult: ((ev: SpeechRecognitionEventLike) => void) | null;
  onerror: ((ev: SpeechRecognitionErrorEventLike) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
  abort: () => void;
}

type SpeechRecognitionCtor = new () => SpeechRecognitionLike;

declare global {
  interface Window {
    SpeechRecognition?: SpeechRecognitionCtor;
    webkitSpeechRecognition?: SpeechRecognitionCtor;
  }
}

function getSpeechCtor(): SpeechRecognitionCtor | null {
  if (typeof window === 'undefined') return null;
  return window.SpeechRecognition || window.webkitSpeechRecognition || null;
}

function friendlyError(code: string): string {
  switch (code) {
    case 'not-allowed':
    case 'service-not-allowed':
      return 'Microphone permission denied. Allow mic access in your browser settings.';
    case 'no-speech':
      return 'No speech detected. Try speaking closer to the mic.';
    case 'audio-capture':
      return 'No microphone found on this device.';
    case 'network':
      return 'Voice recognition network error. Check connectivity and retry.';
    default:
      return code ? `Voice error: ${code}` : 'Voice input failed.';
  }
}

export function useVoiceInput({ onFinalTranscript }: { onFinalTranscript: (text: string) => void }) {
  const [supported] = useState<boolean>(() => Boolean(getSpeechCtor()));
  const [listening, setListening] = useState(false);
  const [interim, setInterim] = useState('');
  const [error, setError] = useState('');
  const recRef = useRef<SpeechRecognitionLike | null>(null);
  const callbackRef = useRef(onFinalTranscript);

  useEffect(() => {
    callbackRef.current = onFinalTranscript;
  }, [onFinalTranscript]);

  const stop = useCallback(() => {
    try {
      recRef.current?.stop();
    } catch {
      /* ignore */
    }
    recRef.current = null;
    setListening(false);
    setInterim('');
  }, []);

  const start = useCallback(() => {
    const Ctor = getSpeechCtor();
    if (!Ctor) {
      setError('This browser does not support voice-to-text (try Chrome, Edge, or Safari).');
      return;
    }
    setError('');
    setInterim('');
    try {
      const rec = new Ctor();
      rec.continuous = true;
      rec.interimResults = true;
      rec.lang = typeof navigator !== 'undefined' && navigator.language ? navigator.language : 'en-US';

      rec.onresult = (ev: SpeechRecognitionEventLike) => {
        let finalText = '';
        let interimText = '';
        for (let i = ev.resultIndex; i < ev.results.length; i++) {
          const res = ev.results[i];
          const chunk = res?.[0]?.transcript || '';
          if (res.isFinal) {
            finalText += chunk;
          } else {
            interimText += chunk;
          }
        }
        if (finalText.trim()) {
          callbackRef.current(finalText.trim());
        }
        setInterim(interimText.trim());
      };

      rec.onerror = (ev: SpeechRecognitionErrorEventLike) => {
        if (ev.error === 'aborted') return;
        setError(friendlyError(ev.error));
        if (ev.error === 'not-allowed' || ev.error === 'audio-capture') {
          setListening(false);
          setInterim('');
          recRef.current = null;
        }
      };

      rec.onend = () => {
        setListening(false);
        setInterim('');
        recRef.current = null;
      };

      recRef.current = rec;
      rec.start();
      setListening(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to start voice recognition.');
      setListening(false);
      recRef.current = null;
    }
  }, []);

  const toggle = useCallback(() => {
    if (listening) {
      stop();
    } else {
      start();
    }
  }, [listening, start, stop]);

  const clearError = useCallback(() => setError(''), []);

  useEffect(() => {
    return () => {
      try {
        recRef.current?.abort();
      } catch {
        /* ignore */
      }
      recRef.current = null;
    };
  }, []);

  return { supported, listening, interim, error, clearError, toggle, stop };
}
