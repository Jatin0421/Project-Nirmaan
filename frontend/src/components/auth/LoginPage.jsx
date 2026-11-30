/**
 * LoginPage — Project Nirmaan
 *
 * Genuine secure login page using Firebase Authentication.
 * - No quick-login buttons
 * - No demo passwords
 * - No hardcoded credentials
 * - No DEFAULT_USERS
 * - No authentication bypass
 *
 * The user must provide a valid email and password registered
 * in the Firebase Authentication console. Firebase performs the
 * actual credential verification.
 */

import React, { useState } from 'react';
import { useAuth } from '../../context/AuthContext';
import { firebaseConfigured } from '../../services/firebase';
import { LogIn, Mail, Key, Shield, AlertCircle, Volume2, Info, Lock } from 'lucide-react';

export default function LoginPage({ onRegister }) {
  const { login, speakText, soundEnabled } = useAuth();

  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [errorMsg, setErrorMsg] = useState('');
  const [isLoading, setIsLoading] = useState(false);

  const handleLogin = async (e) => {
    if (e) e.preventDefault();

    if (!email.trim() || !password.trim()) {
      setErrorMsg('Please enter your email address and password.');
      return;
    }

    setErrorMsg('');
    setIsLoading(true);
    try {
      await login(email.trim(), password);
      // On success, AuthContext sets currentUser → App renders the correct dashboard
    } catch (err) {
      // Only display safe user-facing message — never reveal internals
      setErrorMsg(
        err.message || 'Unable to sign in. Please check your credentials and try again.'
      );
      if (soundEnabled) {
        speakText('Sign in failed. Please check your credentials and try again.');
      }
    } finally {
      setIsLoading(false);
    }
  };

  return (
    <div className="min-h-screen bg-slate-50 flex flex-col justify-center py-12 sm:px-6 lg:px-8 nirmaan-login-bg">

      {/* Brand Header with entrance animation */}
      <div className="sm:mx-auto sm:w-full sm:max-w-md text-center nirmaan-fade-slide-in">
        <div className="inline-flex items-center justify-center w-16 h-16 rounded-3xl bg-blue-600 text-white font-black text-3xl shadow-md mb-3 nirmaan-logo-bounce">
          N
        </div>
        <h1 className="text-3xl font-extrabold text-slate-900 tracking-tight">
          NIRMAAN
        </h1>
        <p className="mt-1 text-sm font-semibold text-blue-800 uppercase tracking-wide">
          Adaptive Educational &amp; Rehabilitation Platform
        </p>
        <p className="mt-2 text-xs text-slate-500 max-w-sm mx-auto">
          Secure role-based access for children, special educators, therapists, and parents.
        </p>
      </div>

      <div className="mt-8 sm:mx-auto sm:w-full sm:max-w-md px-4 sm:px-0 nirmaan-card-entrance">
        <div className="bg-white py-8 px-6 shadow-sm border border-slate-200 rounded-3xl sm:px-10">

          {/* Header row: Role-Based Secure Login + Hear Instructions */}
          <div className="flex items-center justify-between mb-6 pb-4 border-b border-slate-100">
            <div className="flex items-center space-x-2 text-xs font-semibold text-slate-600">
              <Shield className="w-4 h-4 text-blue-600" />
              <span>Role-Based Secure Login</span>
            </div>
            {soundEnabled && (
              <button
                type="button"
                onClick={() =>
                  speakText(
                    'Welcome to Nirmaan. Please enter your registered email address and password to sign in.'
                  )
                }
                className="flex items-center space-x-1 text-xs text-blue-600 font-bold hover:text-blue-700 p-1.5 rounded-lg hover:bg-blue-50 transition-colors nirmaan-btn-hover"
                title="Hear Instructions"
                aria-label="Hear sign-in instructions"
              >
                <Volume2 className="w-4 h-4" />
                <span>Hear Instructions</span>
              </button>
            )}
          </div>

          {/* Firebase not configured warning */}
          {!firebaseConfigured && (
            <div
              role="alert"
              className="mb-5 bg-amber-50 border border-amber-200 text-amber-800 px-4 py-3 rounded-2xl text-sm font-medium nirmaan-fade-in"
            >
              <div className="flex items-start space-x-3">
                <Info className="w-5 h-5 text-amber-600 shrink-0 mt-0.5" />
                <div>
                  <p className="font-bold">Firebase Not Configured</p>
                  <p className="mt-1 text-xs text-amber-700">
                    Authentication requires Firebase credentials. Please copy{' '}
                    <code className="bg-amber-100 px-1 rounded">.env.example</code> to{' '}
                    <code className="bg-amber-100 px-1 rounded">.env</code> in the frontend/
                    directory and fill in your Firebase project credentials.
                  </p>
                </div>
              </div>
            </div>
          )}

          {/* Error Message */}
          {errorMsg && (
            <div
              role="alert"
              className="mb-5 bg-rose-50 border border-rose-200 text-rose-800 px-4 py-3 rounded-2xl flex items-center space-x-3 text-sm font-medium nirmaan-fade-in nirmaan-error-shake"
            >
              <AlertCircle className="w-5 h-5 text-rose-600 shrink-0" />
              <span>{errorMsg}</span>
            </div>
          )}

          {/* Login Form */}
          <form className="space-y-5" onSubmit={handleLogin} noValidate>

            {/* Email */}
            <div className="nirmaan-field-entrance" style={{ animationDelay: '0.1s' }}>
              <label
                htmlFor="nirmaan-email"
                className="block text-sm font-bold text-slate-700 mb-1"
              >
                Email / Registered User ID
              </label>
              <div className="relative">
                <div className="absolute inset-y-0 left-0 pl-3.5 flex items-center pointer-events-none text-slate-400">
                  <Mail className="w-5 h-5" />
                </div>
                <input
                  id="nirmaan-email"
                  name="email"
                  type="email"
                  autoComplete="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="your@email.com"
                  className="block w-full pl-11 pr-4 py-3 text-slate-900 border border-slate-300 rounded-2xl focus:ring-2 focus:ring-blue-600 focus:border-blue-600 text-sm font-medium transition-shadow nirmaan-input-focus"
                  disabled={isLoading}
                />
              </div>
            </div>

            {/* Password */}
            <div className="nirmaan-field-entrance" style={{ animationDelay: '0.2s' }}>
              <label
                htmlFor="nirmaan-password"
                className="block text-sm font-bold text-slate-700 mb-1"
              >
                Password
              </label>
              <div className="relative">
                <div className="absolute inset-y-0 left-0 pl-3.5 flex items-center pointer-events-none text-slate-400">
                  <Key className="w-5 h-5" />
                </div>
                <input
                  id="nirmaan-password"
                  name="password"
                  type="password"
                  autoComplete="current-password"
                  required
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="Enter your password"
                  className="block w-full pl-11 pr-4 py-3 text-slate-900 border border-slate-300 rounded-2xl focus:ring-2 focus:ring-blue-600 focus:border-blue-600 text-sm font-medium transition-shadow nirmaan-input-focus"
                  disabled={isLoading}
                />
              </div>
            </div>

            {/* Sign In Button */}
            <button
              type="submit"
              disabled={isLoading || !firebaseConfigured}
              className="w-full flex justify-center items-center space-x-2 py-3.5 px-4 border border-transparent rounded-2xl shadow-sm text-sm font-bold text-white bg-blue-600 hover:bg-blue-700 focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-blue-500 disabled:opacity-60 transition-all touch-target-child nirmaan-btn-press nirmaan-field-entrance"
              style={{ animationDelay: '0.3s' }}
            >
              {isLoading ? (
                <>
                  <div className="w-5 h-5 border-2 border-white border-t-transparent rounded-full animate-spin" />
                  <span>Signing In…</span>
                </>
              ) : (
                <>
                  <LogIn className="w-5 h-5" />
                  <span>Sign In</span>
                </>
              )}
            </button>
          </form>

          {/* Security Notice */}
          <div className="mt-6 pt-5 border-t border-slate-100">
            <div className="flex items-start space-x-2 text-xs text-slate-500">
              <Lock className="w-4 h-4 text-slate-400 shrink-0 mt-0.5" />
              <p>
                Authentication is powered by Firebase. Your credentials are verified securely and
                never stored in plaintext. Each session uses a time-limited cryptographic token.
              </p>
            </div>
          </div>

          {/* Registration Link */}
          {onRegister && (
            <div className="mt-4 text-center">
              <p className="text-sm text-slate-500">
                Don&apos;t have an account?{' '}
                <button
                  id="nirmaan-go-to-register"
                  type="button"
                  onClick={onRegister}
                  className="font-bold text-blue-600 hover:text-blue-700 hover:underline"
                >
                  Register here
                </button>
              </p>
            </div>
          )}

        </div>

        {/* Disclaimer */}
        <p className="mt-6 text-center text-xs text-slate-400 max-w-md mx-auto">
          Supportive educational &amp; rehabilitation practice. Patient/child data protected under strict role authorization.
        </p>
      </div>

    </div>
  );
}
