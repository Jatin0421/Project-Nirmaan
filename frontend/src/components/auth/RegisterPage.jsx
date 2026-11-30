/**
 * RegisterPage — Project Nirmaan
 *
 * Phase 1: Self-registration for Teacher, Therapist, and Parent roles.
 * - Creates a real Firebase Authentication account (email + password).
 * - Sends a Firebase email verification request.
 * - Calls the backend /api/auth/register to create a Firestore profile
 *   with accountStatus: "pending". The backend verifies the ID token
 *   server-side before writing any data.
 * - Does NOT assign approved roles or custom claims.
 * - Admin and Child accounts are NOT available for self-registration.
 */

import React, { useState } from 'react';
import { firebaseConfigured, auth } from '../../services/firebase';
import {
  createUserWithEmailAndPassword,
  signInWithEmailAndPassword,
  sendEmailVerification,
  getIdToken,
} from 'firebase/auth';
import {
  UserPlus,
  Mail,
  Key,
  User,
  Briefcase,
  AlertCircle,
  CheckCircle2,
  Info,
  ChevronLeft,
  Eye,
  EyeOff,
} from 'lucide-react';

/** Map Firebase error codes to safe, user-facing messages. */
function mapFirebaseRegisterError(code) {
  switch (code) {
    case 'auth/email-already-in-use':
      return 'An account with this email address already exists. Please sign in or use a different email.';
    case 'auth/invalid-email':
      return 'Please enter a valid email address.';
    case 'auth/weak-password':
      return 'Password is too weak. Please choose a stronger password (at least 6 characters).';
    case 'auth/operation-not-allowed':
      return 'Email/password accounts are not enabled. Please contact your administrator.';
    case 'auth/too-many-requests':
      return 'Too many registration attempts. Please wait a moment and try again.';
    default:
      return 'Registration failed. Please check your details and try again.';
  }
}

const REGISTERABLE_ROLES = [
  { value: 'teacher', label: 'Teacher' },
  { value: 'therapist', label: 'Therapist' },
  { value: 'parent', label: 'Parent / Guardian' },
];

export default function RegisterPage({ onBackToLogin }) {
  const [fullName, setFullName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [requestedRole, setRequestedRole] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [showConfirmPassword, setShowConfirmPassword] = useState(false);

  const [errorMsg, setErrorMsg] = useState('');
  const [isLoading, setIsLoading] = useState(false);
  const [registrationSuccess, setRegistrationSuccess] = useState(false);

  // -- Client-side Validation
  function validate() {
    if (!fullName.trim() || fullName.trim().length < 2) {
      return 'Please enter your full name (at least 2 characters).';
    }
    if (!email.trim()) {
      return 'Please enter your email address.';
    }
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim())) {
      return 'Please enter a valid email address.';
    }
    if (!password) {
      return 'Please enter a password.';
    }
    if (password.length < 6) {
      return 'Password must be at least 6 characters.';
    }
    if (password !== confirmPassword) {
      return 'Passwords do not match. Please re-enter your password.';
    }
    if (!requestedRole) {
      return 'Please select your role.';
    }
    return null;
  }

  // -- Registration Handler
  const handleRegister = async (e) => {
    if (e) e.preventDefault();

    setErrorMsg('');

    const validationError = validate();
    if (validationError) {
      setErrorMsg(validationError);
      return;
    }

    if (!firebaseConfigured || !auth) {
      setErrorMsg('Firebase is not configured. Please contact your administrator.');
      return;
    }

    setIsLoading(true);
    let firebaseUser = null;

    try {
      // Step 1: Create Firebase Authentication account, or sign in for recovery if already created
      try {
        const credential = await createUserWithEmailAndPassword(auth, email.trim(), password);
        firebaseUser = credential.user;

        // Step 2: Send email verification (non-blocking)
        try {
          await sendEmailVerification(firebaseUser);
        } catch (verifyErr) {
          console.warn('[Nirmaan Register] Email verification send failed:', verifyErr);
        }
      } catch (authErr) {
        if (authErr && authErr.code === 'auth/email-already-in-use') {
          // Recovery Flow:
          // Account already exists in Firebase Auth (e.g. previous backend registration failed).
          // Authenticate with the user's password to securely verify identity and retry profile creation.
          try {
            const signInCred = await signInWithEmailAndPassword(auth, email.trim(), password);
            firebaseUser = signInCred.user;
          } catch (signInErr) {
            setErrorMsg('An account with this email address already exists. If this is your account, please sign in or check your password.');
            setIsLoading(false);
            return;
          }
        } else {
          throw authErr;
        }
      }

      // Step 3: Get Firebase ID token for backend auth
      const idToken = await getIdToken(firebaseUser, false);

      // Step 4: Call backend to create or recover Firestore pending profile
      const backendRes = await fetch('/api/auth/register', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${idToken}`,
        },
        body: JSON.stringify({
          full_name: fullName.trim(),
          email: email.trim().toLowerCase(),
          requested_role: requestedRole,
        }),
      });

      if (!backendRes.ok) {
        let detail = 'Registration could not be completed at this time.';
        try {
          const errBody = await backendRes.json();
          if (errBody && errBody.detail) detail = errBody.detail;
        } catch (_) { /* ignore */ }

        // Safe recovery design: Do NOT delete the Firebase account.
        // Provide clear instructions so the user can retry safely.
        if (backendRes.status === 409) {
          setErrorMsg(detail || 'An account with this identity already exists and has been processed. Please return to login.');
        } else {
          setErrorMsg(`${detail} Your login credentials are saved. Click "Register" again to retry profile completion.`);
        }
        setIsLoading(false);
        return;
      }

      // Registration complete
      setRegistrationSuccess(true);

    } catch (firebaseErr) {
      const code = firebaseErr && firebaseErr.code ? firebaseErr.code : '';
      setErrorMsg(mapFirebaseRegisterError(code));
    } finally {
      setIsLoading(false);
    }
  };

  // -- Success Screen
  if (registrationSuccess) {
    return (
      <div className="min-h-screen bg-slate-50 flex flex-col justify-center py-12 sm:px-6 lg:px-8 nirmaan-login-bg">
        <div className="sm:mx-auto sm:w-full sm:max-w-md text-center nirmaan-fade-slide-in">
          <div className="inline-flex items-center justify-center w-16 h-16 rounded-3xl bg-blue-600 text-white font-black text-3xl shadow-md mb-3 nirmaan-logo-bounce">
            N
          </div>
          <h1 className="text-3xl font-extrabold text-slate-900 tracking-tight">NIRMAAN</h1>
          <p className="mt-1 text-sm font-semibold text-blue-800 uppercase tracking-wide">
            Adaptive Educational &amp; Rehabilitation Platform
          </p>
        </div>

        <div className="mt-8 sm:mx-auto sm:w-full sm:max-w-md px-4 sm:px-0 nirmaan-card-entrance">
          <div className="bg-white py-8 px-6 shadow-sm border border-slate-200 rounded-3xl sm:px-10 text-center">
            <div className="flex justify-center mb-4">
              <CheckCircle2 className="w-14 h-14 text-emerald-500 nirmaan-success-bounce" />
            </div>
            <h2 className="text-xl font-extrabold text-slate-800 mb-2">Registration Submitted</h2>
            <p className="text-sm text-slate-600 mb-4 leading-relaxed">
              Your account has been created and is{' '}
              <span className="font-bold text-amber-700">pending administrator approval</span>.
              You will not be able to access the platform until an administrator approves your account.
            </p>
            <div className="bg-blue-50 border border-blue-200 rounded-2xl p-3 mb-6 text-left">
              <p className="text-xs text-blue-800 font-medium">
                A verification email has been sent to{' '}
                <span className="font-bold">{email.trim()}</span>. Please verify your email address.
              </p>
            </div>
            <button
              type="button"
              onClick={onBackToLogin}
              className="w-full flex justify-center items-center space-x-2 py-3 px-4 border border-slate-300 rounded-2xl text-sm font-bold text-slate-700 bg-white hover:bg-slate-50 transition-all nirmaan-btn-press"
            >
              <ChevronLeft className="w-4 h-4" />
              <span>Back to Sign In</span>
            </button>
          </div>
        </div>
      </div>
    );
  }

  // -- Registration Form
  return (
    <div className="min-h-screen bg-slate-50 flex flex-col justify-center py-12 sm:px-6 lg:px-8 nirmaan-login-bg">

      <div className="sm:mx-auto sm:w-full sm:max-w-md text-center nirmaan-fade-slide-in">
        <div className="inline-flex items-center justify-center w-16 h-16 rounded-3xl bg-blue-600 text-white font-black text-3xl shadow-md mb-3 nirmaan-logo-bounce">
          N
        </div>
        <h1 className="text-3xl font-extrabold text-slate-900 tracking-tight">NIRMAAN</h1>
        <p className="mt-1 text-sm font-semibold text-blue-800 uppercase tracking-wide">
          Adaptive Educational &amp; Rehabilitation Platform
        </p>
        <p className="mt-2 text-xs text-slate-500 max-w-sm mx-auto">
          Create your account. All new accounts require administrator approval before access is granted.
        </p>
      </div>

      <div className="mt-8 sm:mx-auto sm:w-full sm:max-w-md px-4 sm:px-0 nirmaan-card-entrance">
        <div className="bg-white py-8 px-6 shadow-sm border border-slate-200 rounded-3xl sm:px-10">

          <div className="flex items-center justify-between mb-6 pb-4 border-b border-slate-100">
            <div className="flex items-center space-x-2 text-xs font-semibold text-slate-600">
              <UserPlus className="w-4 h-4 text-blue-600" />
              <span>Create New Account</span>
            </div>
            <button
              type="button"
              onClick={onBackToLogin}
              className="flex items-center space-x-1 text-xs text-blue-600 font-bold hover:text-blue-700 p-1.5 rounded-lg hover:bg-blue-50 transition-colors nirmaan-btn-hover"
              aria-label="Back to sign in"
            >
              <ChevronLeft className="w-3.5 h-3.5" />
              <span>Sign In</span>
            </button>
          </div>

          {!firebaseConfigured && (
            <div role="alert" className="mb-5 bg-amber-50 border border-amber-200 text-amber-800 px-4 py-3 rounded-2xl text-sm font-medium nirmaan-fade-in">
              <div className="flex items-start space-x-3">
                <Info className="w-5 h-5 text-amber-600 shrink-0 mt-0.5" />
                <div>
                  <p className="font-bold">Firebase Not Configured</p>
                  <p className="mt-1 text-xs text-amber-700">Registration requires Firebase credentials. Please contact your administrator.</p>
                </div>
              </div>
            </div>
          )}

          <div className="mb-5 bg-blue-50 border border-blue-200 text-blue-800 px-4 py-3 rounded-2xl text-sm nirmaan-fade-in">
            <div className="flex items-start space-x-2">
              <Info className="w-4 h-4 text-blue-600 shrink-0 mt-0.5" />
              <p className="text-xs font-medium">New accounts are reviewed and approved by an administrator before platform access is granted.</p>
            </div>
          </div>

          {errorMsg && (
            <div role="alert" className="mb-5 bg-rose-50 border border-rose-200 text-rose-800 px-4 py-3 rounded-2xl flex items-start space-x-3 text-sm font-medium nirmaan-fade-in nirmaan-error-shake">
              <AlertCircle className="w-5 h-5 text-rose-600 shrink-0 mt-0.5" />
              <span>{errorMsg}</span>
            </div>
          )}

          <form className="space-y-4" onSubmit={handleRegister} noValidate>

            {/* Full Name */}
            <div className="nirmaan-field-entrance" style={{ animationDelay: '0.05s' }}>
              <label htmlFor="nirmaan-reg-fullname" className="block text-sm font-bold text-slate-700 mb-1">
                Full Name
              </label>
              <div className="relative">
                <div className="absolute inset-y-0 left-0 pl-3.5 flex items-center pointer-events-none text-slate-400">
                  <User className="w-5 h-5" />
                </div>
                <input
                  id="nirmaan-reg-fullname"
                  name="fullName"
                  type="text"
                  autoComplete="name"
                  required
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  placeholder="Your full name"
                  className="block w-full pl-11 pr-4 py-3 text-slate-900 border border-slate-300 rounded-2xl focus:ring-2 focus:ring-blue-600 focus:border-blue-600 text-sm font-medium transition-shadow nirmaan-input-focus"
                  disabled={isLoading}
                />
              </div>
            </div>

            {/* Email */}
            <div className="nirmaan-field-entrance" style={{ animationDelay: '0.1s' }}>
              <label htmlFor="nirmaan-reg-email" className="block text-sm font-bold text-slate-700 mb-1">
                Email Address
              </label>
              <div className="relative">
                <div className="absolute inset-y-0 left-0 pl-3.5 flex items-center pointer-events-none text-slate-400">
                  <Mail className="w-5 h-5" />
                </div>
                <input
                  id="nirmaan-reg-email"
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
            <div className="nirmaan-field-entrance" style={{ animationDelay: '0.15s' }}>
              <label htmlFor="nirmaan-reg-password" className="block text-sm font-bold text-slate-700 mb-1">
                Password
              </label>
              <div className="relative">
                <div className="absolute inset-y-0 left-0 pl-3.5 flex items-center pointer-events-none text-slate-400">
                  <Key className="w-5 h-5" />
                </div>
                <input
                  id="nirmaan-reg-password"
                  name="password"
                  type={showPassword ? 'text' : 'password'}
                  autoComplete="new-password"
                  required
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="At least 6 characters"
                  className="block w-full pl-11 pr-10 py-3 text-slate-900 border border-slate-300 rounded-2xl focus:ring-2 focus:ring-blue-600 focus:border-blue-600 text-sm font-medium transition-shadow nirmaan-input-focus"
                  disabled={isLoading}
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((v) => !v)}
                  className="absolute inset-y-0 right-0 pr-3.5 flex items-center text-slate-400 hover:text-slate-600"
                  aria-label={showPassword ? 'Hide password' : 'Show password'}
                  tabIndex={-1}
                >
                  {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                </button>
              </div>
            </div>

            {/* Confirm Password */}
            <div className="nirmaan-field-entrance" style={{ animationDelay: '0.2s' }}>
              <label htmlFor="nirmaan-reg-confirm-password" className="block text-sm font-bold text-slate-700 mb-1">
                Confirm Password
              </label>
              <div className="relative">
                <div className="absolute inset-y-0 left-0 pl-3.5 flex items-center pointer-events-none text-slate-400">
                  <Key className="w-5 h-5" />
                </div>
                <input
                  id="nirmaan-reg-confirm-password"
                  name="confirmPassword"
                  type={showConfirmPassword ? 'text' : 'password'}
                  autoComplete="new-password"
                  required
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  placeholder="Re-enter your password"
                  className="block w-full pl-11 pr-10 py-3 text-slate-900 border border-slate-300 rounded-2xl focus:ring-2 focus:ring-blue-600 focus:border-blue-600 text-sm font-medium transition-shadow nirmaan-input-focus"
                  disabled={isLoading}
                />
                <button
                  type="button"
                  onClick={() => setShowConfirmPassword((v) => !v)}
                  className="absolute inset-y-0 right-0 pr-3.5 flex items-center text-slate-400 hover:text-slate-600"
                  aria-label={showConfirmPassword ? 'Hide password' : 'Show password'}
                  tabIndex={-1}
                >
                  {showConfirmPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                </button>
              </div>
              {confirmPassword && password && (
                <p className={`mt-1 text-xs font-medium ${password === confirmPassword ? 'text-emerald-600' : 'text-rose-600'}`}>
                  {password === confirmPassword ? 'Passwords match' : 'Passwords do not match'}
                </p>
              )}
            </div>

            {/* Requested Role */}
            <div className="nirmaan-field-entrance" style={{ animationDelay: '0.25s' }}>
              <label htmlFor="nirmaan-reg-role" className="block text-sm font-bold text-slate-700 mb-1">
                Requested Role
              </label>
              <div className="relative">
                <div className="absolute inset-y-0 left-0 pl-3.5 flex items-center pointer-events-none text-slate-400">
                  <Briefcase className="w-5 h-5" />
                </div>
                <select
                  id="nirmaan-reg-role"
                  name="requestedRole"
                  required
                  value={requestedRole}
                  onChange={(e) => setRequestedRole(e.target.value)}
                  className="block w-full pl-11 pr-4 py-3 text-slate-900 border border-slate-300 rounded-2xl focus:ring-2 focus:ring-blue-600 focus:border-blue-600 text-sm font-medium transition-shadow nirmaan-input-focus bg-white appearance-none"
                  disabled={isLoading}
                >
                  <option value="">Select your role...</option>
                  {REGISTERABLE_ROLES.map((r) => (
                    <option key={r.value} value={r.value}>{r.label}</option>
                  ))}
                </select>
              </div>
              <p className="mt-1 text-xs text-slate-500">
                Admin and Child accounts are not available for self-registration.
              </p>
            </div>

            {/* Submit Button */}
            <button
              id="nirmaan-reg-submit"
              type="submit"
              disabled={isLoading || !firebaseConfigured}
              className="w-full flex justify-center items-center space-x-2 py-3.5 px-4 border border-transparent rounded-2xl shadow-sm text-sm font-bold text-white bg-blue-600 hover:bg-blue-700 focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-blue-500 disabled:opacity-60 transition-all touch-target-child nirmaan-btn-press nirmaan-field-entrance"
              style={{ animationDelay: '0.3s' }}
            >
              {isLoading ? (
                <>
                  <div className="w-5 h-5 border-2 border-white border-t-transparent rounded-full animate-spin" />
                  <span>Creating Account...</span>
                </>
              ) : (
                <>
                  <UserPlus className="w-5 h-5" />
                  <span>Create Account</span>
                </>
              )}
            </button>
          </form>

          <div className="mt-5 text-center">
            <p className="text-sm text-slate-500">
              Already have an account?{' '}
              <button
                type="button"
                onClick={onBackToLogin}
                className="font-bold text-blue-600 hover:text-blue-700 hover:underline"
              >
                Sign in here
              </button>
            </p>
          </div>

        </div>

        <p className="mt-6 text-center text-xs text-slate-400 max-w-md mx-auto">
          Patient/child data protected under strict role authorization. Account access granted only after administrator approval.
        </p>
      </div>

    </div>
  );
}
