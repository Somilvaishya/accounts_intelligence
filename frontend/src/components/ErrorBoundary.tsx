// A page that throws while drawing shows this, never a white screen: what broke, and a way back.
import { Component, type ErrorInfo, type ReactNode } from "react";

type State = { error: Error | null };

export default class ErrorBoundary extends Component<{ children: ReactNode }, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    // Kept in the browser's console with the component that threw, for whoever looks into it.
    console.error(error, info.componentStack);
  }

  render() {
    const { error } = this.state;
    if (!error) return this.props.children;
    return (
      <div className="min-h-screen bg-canvas px-4 py-16">
        <div className="card mx-auto max-w-lg space-y-3 p-6 text-sm">
          <h1 className="text-base font-semibold tracking-tight">This page could not be shown</h1>
          <p className="text-ink-2">
            Something on it broke while drawing. Reload the page; if it happens again, send the line below to whoever
            looks after Accounts Intelligence.
          </p>
          <p className="break-words rounded-lg bg-sunken px-3 py-2 font-mono text-xs text-ink-2">{error.message || String(error)}</p>
          <div className="flex gap-2">
            <button type="button" className="btn-primary" onClick={() => window.location.reload()}>Reload</button>
            <a className="btn" href="/intelligence/gst">Open the Dashboard</a>
          </div>
        </div>
      </div>
    );
  }
}
