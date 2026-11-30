import React from 'react';

export default function LoadingSkeleton({ cards = 4, rows = 3 }) {
  return (
    <div className="space-y-4 animate-pulse" role="status" aria-label="Loading progress report">
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
        {Array.from({ length: cards }).map((_, idx) => (
          <div
            key={idx}
            className="bg-white rounded-2xl border border-slate-200 p-4 space-y-2.5"
          >
            <div className="h-3 w-24 bg-slate-200 rounded" />
            <div className="h-7 w-16 bg-slate-300 rounded" />
            <div className="h-2.5 w-32 bg-slate-100 rounded" />
          </div>
        ))}
      </div>
      {rows > 0 && (
        <div className="bg-white rounded-2xl border border-slate-200 p-4 space-y-3">
          {Array.from({ length: rows }).map((_, idx) => (
            <div key={idx} className="h-9 bg-slate-100 rounded-xl" />
          ))}
        </div>
      )}
    </div>
  );
}

