import { readFileSync } from 'node:fs';
import { fileURLToPath, pathToFileURL } from 'node:url';
import path from 'node:path';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const esbuild = require('esbuild');

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const FRONTEND_SRC_DIR = path.resolve(__dirname, '../src');

export async function resolve(specifier, context, nextResolve) {
  if (specifier === './firebase' || specifier === './firebase.js' || specifier.endsWith('/services/firebase.js')) {
    return {
      shortCircuit: true,
      url: 'nirmaan-mock://firebase',
    };
  }
  if (specifier === 'canvas-confetti') {
    return {
      shortCircuit: true,
      url: 'nirmaan-mock://canvas-confetti',
    };
  }
  if (specifier.endsWith('/context/AuthContext') || specifier.endsWith('/context/AuthContext.jsx')) {
    return {
      shortCircuit: true,
      url: 'nirmaan-mock://auth-context',
    };
  }
  if (
    specifier.startsWith('.') &&
    context.parentURL &&
    context.parentURL.startsWith('file:') &&
    !path.extname(specifier)
  ) {
    const parentPath = fileURLToPath(context.parentURL);
    const parentDir = path.dirname(parentPath);
    for (const suffix of ['.js', '.jsx', '/index.js', '/index.jsx']) {
      const candidate = path.resolve(parentDir, `${specifier}${suffix}`);
      try {
        readFileSync(candidate);
        return {
          shortCircuit: true,
          url: pathToFileURL(candidate).href,
        };
      } catch {
        // try next extension
      }
    }
  }
  return nextResolve(specifier, context);
}

export async function load(url, context, nextLoad) {
  if (url === 'nirmaan-mock://firebase') {
    return {
      shortCircuit: true,
      format: 'module',
      source: `
        export const firebaseConfigured = false;
        export const auth = null;
        export const db = null;
        export async function getFirebaseIdToken() {
          return globalThis.__MOCK_FIREBASE_TOKEN__ ?? null;
        }
        export async function firebaseSignIn() { return {}; }
        export async function firebaseSignOut() {}
        export function onFirebaseAuthStateChanged() { return () => {}; }
        export async function fetchFirestoreUserProfile() { return null; }
        export async function upsertFirestoreUserProfile() {}
        export function subscribeToUserProfile() { return () => {}; }
        export async function fetchFirestoreChildProfile() { return null; }
        export function subscribeToChildAssignments() { return () => {}; }
        export async function storeAttemptInFirestore() {}
        export async function updateProgressInFirestore() {}
        export function subscribeToChildProgress() { return () => {}; }
        export async function storeAssignmentInFirestore() {}
      `,
    };
  }

  if (url === 'nirmaan-mock://canvas-confetti') {
    return {
      shortCircuit: true,
      format: 'module',
      source: `
        export default function confetti(opts) {
          if (!Array.isArray(globalThis.__CONFETTI_CALLS__)) {
            globalThis.__CONFETTI_CALLS__ = [];
          }
          globalThis.__CONFETTI_CALLS__.push(opts || {});
        }
      `,
    };
  }

  if (url === 'nirmaan-mock://auth-context') {
    return {
      shortCircuit: true,
      format: 'module',
      source: `
        export function useAuth() {
          const mock = globalThis.__MOCK_AUTH__ || {};
          return {
            currentUser: mock.currentUser || mock.user || { user_id: 'child_1', name: 'Test Child', role: 'child' },
            user: mock.user || { user_id: 'child_1', id: 'child_1', name: 'Test Child', role: 'child' },
            profile: mock.profile || null,
            speakText: mock.speakText || (() => {}),
            ttsEnabled: false,
            setTtsEnabled: () => {},
            ...mock,
          };
        }
      `,
    };
  }

  if (url.startsWith('file:') && url.endsWith('.jsx')) {
    const filePath = fileURLToPath(url);
    const source = readFileSync(filePath, 'utf8');
    const transformed = esbuild.transformSync(source, {
      loader: 'jsx',
      format: 'esm',
      jsx: 'automatic',
      sourcefile: filePath,
    });
    return {
      shortCircuit: true,
      format: 'module',
      source: transformed.code,
    };
  }

  if (url.startsWith('file:') && url.startsWith(pathToFileURL(FRONTEND_SRC_DIR).href) && url.endsWith('.js')) {
    const filePath = fileURLToPath(url);
    const source = readFileSync(filePath, 'utf8');
    return {
      shortCircuit: true,
      format: 'module',
      source,
    };
  }

  return nextLoad(url, context);
}
