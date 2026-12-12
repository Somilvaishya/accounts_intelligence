// The OTP login of a GSTIN to the GST portal: request an OTP, then type it (India Compliance's own calls). Opened from
// Portal data and from Home's autopilot line when a GSTIN's session has expired. Each click reaches the portal.
import { useState } from "react";
import { authenticateOtp, requestOtp, type GstinRef } from "./api";
import type { GstShell } from "./GstLayout";
import { Dialog, ErrorText } from "./ui";

/** Request an OTP, then type it to log the GSTIN in to the portal (India Compliance's own calls). */
export default function OtpDialog({ shell, data, onClose }: { shell: GstShell; data: GstinRef; onClose: () => void }) {
  const [sent, setSent] = useState(false);
  const [otp, setOtp] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const errorType = (result: unknown) =>
    result && typeof result === "object" && "error_type" in result ? String((result as { error_type: unknown }).error_type) : null;

  const request = async () => {
    setBusy(true);
    setError("");
    try {
      const kind = errorType(await requestOtp(data.gstin));
      if (kind === "otp_requested") setSent(true);
      else setError(kind ? `The portal answered: ${kind}.` : "The portal did not send an OTP. Check the GSTIN's credentials in GST Settings.");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const authenticate = async () => {
    setBusy(true);
    setError("");
    try {
      const kind = errorType(await authenticateOtp(data.gstin, otp.trim()));
      if (kind === "invalid_otp") setError("The OTP is wrong or has expired. Try again, or request a new one.");
      else if (kind) setError(`The portal answered: ${kind}.`);
      else {
        shell.notify({ tone: "good", text: `${data.gstin} is logged in to the GST portal.` });
        shell.refresh();
        onClose();
        return;
      }
    } catch (e) {
      setError((e as Error).message);
    }
    setBusy(false);
  };

  return (
    <Dialog title={`Log in to the GST portal · ${data.gstin}`} onClose={onClose} busy={busy} footer={
      <>
        <button className="btn" onClick={onClose} disabled={busy}>Cancel</button>
        {!sent
          ? <button className="btn-primary" onClick={request} disabled={busy}>{busy ? "Requesting…" : "Request OTP"}</button>
          : <button className="btn-primary" onClick={authenticate} disabled={busy || otp.trim().length < 4}>{busy ? "Checking…" : "Authenticate"}</button>}
      </>
    }>
      {!sent ? (
        <p className="text-ink-2">
          The portal sends a one-time password to the mobile number registered for <b>{data.state}</b> <span className="tabular-nums">{data.gstin}</span>.
        </p>
      ) : (
        <label className="block space-y-1">
          <span className="caps">OTP</span>
          <input className="field w-full text-center text-lg tracking-[0.4em] tabular-nums" inputMode="numeric" autoComplete="one-time-code"
            maxLength={8} value={otp} onChange={(e) => setOtp(e.target.value.replace(/\D/g, ""))} autoFocus aria-label="OTP" />
          <span className="block text-xs text-ink-3">
            Sent. <button className="text-accent hover:underline" onClick={request} disabled={busy}>Send again</button>
          </span>
        </label>
      )}
      <ErrorText>{error}</ErrorText>
    </Dialog>
  );
}
