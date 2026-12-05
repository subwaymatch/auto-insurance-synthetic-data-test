"use client";

import { useSyncExternalStore } from "react";

// Whether a playground has any saved ("starred") queries, for the History
// button: the history tab lists saved queries alongside the history, and they
// outlive "Clear history", so the button stays enabled while either list has
// something in it.
//
// The saved list itself is owned by `useSavedQueries` inside the history pane,
// which only mounts while that tab is open, so the toolbar cannot read it
// from there. The two writers of the list (the pane's hook, and a cloud
// restore merging a bundle's starred queries into this device's) publish
// its length here instead; anything else reads storage once, on first ask.

const counts = new Map<string, number>();
const listeners = new Set<() => void>();

function countPersisted(storageKey: string): number {
  if (typeof window === "undefined") return 0;
  try {
    const parsed: unknown = JSON.parse(localStorage.getItem(storageKey) ?? "[]");
    return Array.isArray(parsed) ? parsed.length : 0;
  } catch {
    return 0;
  }
}

/** Record how many saved queries `storageKey` now holds. */
export function publishSavedQueryCount(storageKey: string, count: number): void {
  if (counts.get(storageKey) === count) return;
  counts.set(storageKey, count);
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** True while `storageKey` holds at least one saved query. */
export function useHasSavedQueries(storageKey: string): boolean {
  return useSyncExternalStore(
    subscribe,
    () => {
      if (!counts.has(storageKey)) {
        counts.set(storageKey, countPersisted(storageKey));
      }
      return (counts.get(storageKey) ?? 0) > 0;
    },
    () => false,
  );
}
