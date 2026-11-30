import React from 'react';
import { useAuth } from '../../context/AuthContext';
import { Sparkles, Sun, Smile } from 'lucide-react';

export default function DigitalWellbeingModal() {
  const { sessionBreakPrompt, setSessionBreakPrompt } = useAuth();

  if (!sessionBreakPrompt) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 backdrop-blur-xs p-4">
      <div className="bg-white rounded-3xl max-w-md w-full p-8 text-center shadow-2xl border-4 border-amber-200 animate-in fade-in zoom-in duration-300">
        <div className="w-20 h-20 bg-amber-100 rounded-full flex items-center justify-center mx-auto mb-5 text-amber-600">
          <Sun className="w-12 h-12 animate-spin-slow" />
        </div>
        <h2 className="text-2xl font-black text-slate-900 mb-2">
          Time for a Healthy Rest! 🌸
        </h2>
        <p className="text-slate-600 mb-6 readable-text">
          You have practiced for 15 minutes! To keep your eyes relaxed and mind fresh, let's take a 2-minute break to stretch, drink water, or look out the window.
        </p>
        <div className="flex flex-col sm:flex-row gap-3 justify-center">
          <button
            type="button"
            onClick={() => setSessionBreakPrompt(false)}
            className="w-full sm:w-auto px-6 py-3.5 bg-blue-600 hover:bg-blue-700 text-white font-bold rounded-2xl shadow-md transition-all touch-target-child"
          >
            I Feel Rested, Let's Continue
          </button>
        </div>
      </div>
    </div>
  );
}
