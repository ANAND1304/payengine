import React, { useState, useEffect, useCallback, useRef } from "react";
import { api } from "./api/client";

const MERCHANT_ID = 1;

// ── Utility ─────────────────────────────────────────────────────────────────

function paise_to_inr(paise) {
  return (paise / 100).toLocaleString("en-IN", {
    style: "currency",
    currency: "INR",
    minimumFractionDigits: 2,
  });
}

function gen_uuid() {
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    return (c === "x" ? r : (r & 0x3) | 0x8).toString(16);
  });
}

function timeAgo(dateStr) {
  const diff = Math.floor((Date.now() - new Date(dateStr)) / 1000);
  if (diff < 60) return `${diff}s ago`;
  if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
  return new Date(dateStr).toLocaleDateString("en-IN");
}

// ── Status Badge ─────────────────────────────────────────────────────────────

const STATUS_STYLES = {
  pending:    { bg: "#1a1a00", text: "#fbbf24", dot: "#f59e0b", label: "Pending" },
  processing: { bg: "#001a2e", text: "#60a5fa", dot: "#3b82f6", label: "Processing" },
  completed:  { bg: "#001a0e", text: "#34d399", dot: "#10b981", label: "Completed" },
  failed:     { bg: "#1a0000", text: "#f87171", dot: "#ef4444", label: "Failed" },
};

function StatusBadge({ status }) {
  const s = STATUS_STYLES[status] || STATUS_STYLES.pending;
  return (
    <span style={{
      display: "inline-flex", alignItems: "center", gap: 5,
      padding: "3px 10px", borderRadius: 20,
      background: s.bg, color: s.text,
      fontSize: 11, fontWeight: 600, letterSpacing: "0.06em",
      fontFamily: "'JetBrains Mono', monospace",
      textTransform: "uppercase",
    }}>
      <span style={{
        width: 6, height: 6, borderRadius: "50%", background: s.dot,
        animation: status === "processing" ? "pulse-dot 1.4s ease-in-out infinite" : "none",
      }} />
      {s.label}
    </span>
  );
}

// ── Balance Card ─────────────────────────────────────────────────────────────

function BalanceCard({ label, amount_paise, accent, icon, loading }) {
  return (
    <div style={{
      background: "#111111",
      border: `1px solid ${accent}22`,
      borderRadius: 16,
      padding: "24px 28px",
      position: "relative",
      overflow: "hidden",
      flex: 1,
      minWidth: 0,
    }}>
      <div style={{
        position: "absolute", top: -20, right: -20,
        width: 100, height: 100, borderRadius: "50%",
        background: `${accent}08`,
      }} />
      <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 12 }}>
        <span style={{ fontSize: 18 }}>{icon}</span>
        <span style={{ color: "#666", fontSize: 12, letterSpacing: "0.08em", textTransform: "uppercase", fontFamily: "'JetBrains Mono', monospace" }}>
          {label}
        </span>
      </div>
      {loading ? (
        <div style={{ height: 36, width: "60%", background: "#1e1e1e", borderRadius: 8, animation: "shimmer 1.5s ease infinite" }} />
      ) : (
        <div style={{ fontSize: 32, fontWeight: 700, color: accent, letterSpacing: "-0.02em", fontFamily: "'DM Sans', sans-serif" }}>
          {paise_to_inr(amount_paise)}
        </div>
      )}
      <div style={{ marginTop: 8, fontSize: 11, color: "#444", fontFamily: "'JetBrains Mono', monospace" }}>
        {loading ? "—" : `${amount_paise.toLocaleString()} paise`}
      </div>
    </div>
  );
}

// ── Payout Row ───────────────────────────────────────────────────────────────

function PayoutRow({ payout }) {
  const shortId = String(payout.id).slice(0, 8).toUpperCase();
  return (
    <div style={{
      display: "grid",
      gridTemplateColumns: "1fr 120px 130px 90px",
      alignItems: "center",
      padding: "14px 20px",
      borderBottom: "1px solid #1a1a1a",
      transition: "background 0.15s",
    }}
    onMouseEnter={e => e.currentTarget.style.background = "#161616"}
    onMouseLeave={e => e.currentTarget.style.background = "transparent"}
    >
      <div>
        <div style={{ fontFamily: "'JetBrains Mono', monospace", fontSize: 13, color: "#888", marginBottom: 2 }}>
          #{shortId}
        </div>
        <div style={{ fontSize: 11, color: "#444" }}>
          Bank ···{payout.bank_account?.account_number?.slice(-4) || "xxxx"}
        </div>
      </div>
      <div style={{ fontWeight: 600, fontSize: 15, color: "#e8e8e8" }}>
        {paise_to_inr(payout.amount_paise)}
      </div>
      <div>
        <StatusBadge status={payout.status} />
      </div>
      <div style={{ fontSize: 11, color: "#555", textAlign: "right" }}>
        {timeAgo(payout.created_at)}
      </div>
    </div>
  );
}

// ── Payout Form ──────────────────────────────────────────────────────────────

function PayoutForm({ bankAccounts, onSuccess, merchantId }) {
  const [amount, setAmount] = useState("");
  const [bankId, setBankId] = useState("");
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState(null);
  const [error, setError] = useState(null);

  async function handleSubmit(e) {
    e.preventDefault();
    if (!amount || !bankId) return;
    setLoading(true);
    setResult(null);
    setError(null);
    const idempotencyKey = gen_uuid();
    try {
      const res = await api.createPayout(
        merchantId,
        { amount_paise: Math.round(parseFloat(amount) * 100), bank_account_id: parseInt(bankId) },
        idempotencyKey
      );
      setResult(res);
      setAmount("");
      onSuccess?.();
    } catch (err) {
      setError(err?.data?.error || "Request failed");
    } finally {
      setLoading(false);
    }
  }

  const inputStyle = {
    width: "100%", background: "#0d0d0d", border: "1px solid #2a2a2a",
    borderRadius: 10, padding: "11px 14px", color: "#e8e8e8",
    fontSize: 14, outline: "none", boxSizing: "border-box",
    fontFamily: "'DM Sans', sans-serif", transition: "border-color 0.2s",
  };

  return (
    <form onSubmit={handleSubmit} style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      <div>
        <label style={{ display: "block", fontSize: 11, color: "#555", letterSpacing: "0.08em", textTransform: "uppercase", marginBottom: 6, fontFamily: "'JetBrains Mono', monospace" }}>
          Amount (₹)
        </label>
        <input
          type="number"
          min="1"
          step="0.01"
          placeholder="0.00"
          value={amount}
          onChange={e => setAmount(e.target.value)}
          style={inputStyle}
          onFocus={e => e.target.style.borderColor = "#d4f547"}
          onBlur={e => e.target.style.borderColor = "#2a2a2a"}
          required
        />
      </div>

      <div>
        <label style={{ display: "block", fontSize: 11, color: "#555", letterSpacing: "0.08em", textTransform: "uppercase", marginBottom: 6, fontFamily: "'JetBrains Mono', monospace" }}>
          Bank Account
        </label>
        <select
          value={bankId}
          onChange={e => setBankId(e.target.value)}
          style={{ ...inputStyle, cursor: "pointer" }}
          onFocus={e => e.target.style.borderColor = "#d4f547"}
          onBlur={e => e.target.style.borderColor = "#2a2a2a"}
          required
        >
          <option value="">Select account</option>
          {bankAccounts.map(acc => (
            <option key={acc.id} value={acc.id}>
              {acc.account_holder_name} — ···{acc.account_number.slice(-4)} ({acc.ifsc_code})
            </option>
          ))}
        </select>
      </div>

      {amount && (
        <div style={{ background: "#0d1a00", border: "1px solid #d4f54722", borderRadius: 8, padding: "10px 14px", fontSize: 12, color: "#9ab830" }}>
          You will transfer <strong style={{ color: "#d4f547" }}>₹{parseFloat(amount || 0).toFixed(2)}</strong> = <strong style={{ color: "#d4f547" }}>{Math.round(parseFloat(amount || 0) * 100).toLocaleString()} paise</strong>
        </div>
      )}

      <button
        type="submit"
        disabled={loading || !amount || !bankId}
        style={{
          background: loading ? "#1a1a1a" : "#d4f547",
          color: loading ? "#555" : "#000",
          border: "none", borderRadius: 10, padding: "12px 20px",
          fontSize: 14, fontWeight: 700, cursor: loading ? "not-allowed" : "pointer",
          fontFamily: "'DM Sans', sans-serif", letterSpacing: "0.02em",
          transition: "all 0.2s",
        }}
      >
        {loading ? "Processing..." : "Initiate Payout →"}
      </button>

      {result && (
        <div style={{ background: "#001a0e", border: "1px solid #10b98133", borderRadius: 10, padding: "12px 14px" }}>
          <div style={{ color: "#34d399", fontSize: 12, fontWeight: 600, marginBottom: 4 }}>✓ Payout Created</div>
          <div style={{ fontFamily: "'JetBrains Mono', monospace", fontSize: 11, color: "#555" }}>
            ID: {result.id?.slice(0, 16)}...
          </div>
        </div>
      )}

      {error && (
        <div style={{ background: "#1a0000", border: "1px solid #ef444433", borderRadius: 10, padding: "12px 14px" }}>
          <div style={{ color: "#f87171", fontSize: 12, fontWeight: 600, marginBottom: 2 }}>✕ Error</div>
          <div style={{ fontSize: 12, color: "#cc5555" }}>{error}</div>
        </div>
      )}
    </form>
  );
}

// ── Credit Modal ─────────────────────────────────────────────────────────────

function CreditModal({ merchantId, onClose, onSuccess }) {
  const [amount, setAmount] = useState("1000");
  const [loading, setLoading] = useState(false);
  const presets = [500, 1000, 5000, 10000];

  async function handleCredit() {
    setLoading(true);
    try {
      await api.creditMerchant(merchantId, Math.round(parseFloat(amount) * 100));
      onSuccess?.();
      onClose();
    } catch (e) {
      alert("Credit failed: " + (e?.data?.error || "Unknown error"));
    } finally {
      setLoading(false);
    }
  }

  return (
    <div style={{
      position: "fixed", inset: 0, background: "rgba(0,0,0,0.85)", zIndex: 1000,
      display: "flex", alignItems: "center", justifyContent: "center",
    }} onClick={e => e.target === e.currentTarget && onClose()}>
      <div style={{ background: "#111", border: "1px solid #2a2a2a", borderRadius: 20, padding: 32, width: 380, maxWidth: "90vw" }}>
        <div style={{ fontSize: 18, fontWeight: 700, color: "#e8e8e8", marginBottom: 6 }}>Add Funds</div>
        <div style={{ fontSize: 12, color: "#555", marginBottom: 24 }}>Simulate settlement credit to merchant ledger</div>

        <div style={{ display: "flex", gap: 8, marginBottom: 16, flexWrap: "wrap" }}>
          {presets.map(p => (
            <button key={p} onClick={() => setAmount(String(p))}
              style={{
                background: amount === String(p) ? "#d4f547" : "#1a1a1a",
                color: amount === String(p) ? "#000" : "#888",
                border: "none", borderRadius: 8, padding: "6px 12px",
                fontSize: 12, fontWeight: 600, cursor: "pointer",
              }}>
              ₹{p.toLocaleString()}
            </button>
          ))}
        </div>

        <input
          type="number" value={amount} onChange={e => setAmount(e.target.value)}
          style={{
            width: "100%", boxSizing: "border-box", background: "#0d0d0d",
            border: "1px solid #2a2a2a", borderRadius: 10, padding: "11px 14px",
            color: "#e8e8e8", fontSize: 16, fontWeight: 700, outline: "none",
            fontFamily: "'DM Sans', sans-serif", marginBottom: 16,
          }}
        />

        <div style={{ display: "flex", gap: 10 }}>
          <button onClick={onClose} style={{ flex: 1, background: "#1a1a1a", border: "none", borderRadius: 10, padding: "12px", color: "#666", fontSize: 14, cursor: "pointer" }}>
            Cancel
          </button>
          <button onClick={handleCredit} disabled={loading}
            style={{ flex: 2, background: "#d4f547", border: "none", borderRadius: 10, padding: "12px", color: "#000", fontSize: 14, fontWeight: 700, cursor: "pointer" }}>
            {loading ? "Adding..." : `Credit ₹${parseFloat(amount || 0).toFixed(2)}`}
          </button>
        </div>
      </div>
    </div>
  );
}

// ── Main App ─────────────────────────────────────────────────────────────────

export default function App() {
  const [balance, setBalance] = useState(null);
  const [payouts, setPayouts] = useState([]);
  const [bankAccounts, setBankAccounts] = useState([]);
  const [loading, setLoading] = useState(true);
  const [showCreditModal, setShowCreditModal] = useState(false);
  const [lastRefresh, setLastRefresh] = useState(null);
  const timerRef = useRef(null);

  const refresh = useCallback(async () => {
    try {
      const [bal, payList, banks] = await Promise.all([
        api.getBalance(MERCHANT_ID),
        api.getPayouts(MERCHANT_ID),
        api.getBankAccounts(MERCHANT_ID),
      ]);
      setBalance(bal);
      setPayouts(payList.payouts || []);
      setBankAccounts(banks.bank_accounts || []);
      setLastRefresh(new Date());
    } catch (e) {
      console.error("Refresh failed", e);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    refresh();
    timerRef.current = setInterval(refresh, 5000);
    return () => clearInterval(timerRef.current);
  }, [refresh]);

  const pendingCount = payouts.filter(p => p.status === "pending").length;
  const processingCount = payouts.filter(p => p.status === "processing").length;
  const completedCount = payouts.filter(p => p.status === "completed").length;
  const failedCount = payouts.filter(p => p.status === "failed").length;

  return (
    <div style={{
      minHeight: "100vh",
      background: "#0a0a0a",
      color: "#e8e8e8",
      fontFamily: "'DM Sans', sans-serif",
    }}>
      <style>{`
        @import url('https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600;700&family=JetBrains+Mono:wght@400;600&display=swap');
        * { box-sizing: border-box; margin: 0; padding: 0; }
        body { background: #0a0a0a; }
        select option { background: #111; color: #e8e8e8; }
        @keyframes pulse-dot {
          0%, 100% { opacity: 1; transform: scale(1); }
          50% { opacity: 0.4; transform: scale(0.85); }
        }
        @keyframes shimmer {
          0%, 100% { opacity: 0.4; }
          50% { opacity: 0.7; }
        }
        ::-webkit-scrollbar { width: 4px; }
        ::-webkit-scrollbar-track { background: #111; }
        ::-webkit-scrollbar-thumb { background: #2a2a2a; border-radius: 4px; }
      `}</style>

      {showCreditModal && (
        <CreditModal
          merchantId={MERCHANT_ID}
          onClose={() => setShowCreditModal(false)}
          onSuccess={refresh}
        />
      )}

      {/* Header */}
      <div style={{ borderBottom: "1px solid #1a1a1a", padding: "16px 32px", display: "flex", alignItems: "center", justifyContent: "space-between" }}>
        <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
          <div style={{ width: 32, height: 32, background: "#d4f547", borderRadius: 8, display: "flex", alignItems: "center", justifyContent: "center" }}>
            <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
              <path d="M2 4h12v8a1 1 0 01-1 1H3a1 1 0 01-1-1V4z" stroke="#000" strokeWidth="1.5"/>
              <path d="M5 7h6M5 9.5h4" stroke="#000" strokeWidth="1.2" strokeLinecap="round"/>
            </svg>
          </div>
          <div>
            <div style={{ fontSize: 15, fontWeight: 700, letterSpacing: "-0.01em" }}>PayoutOS</div>
            <div style={{ fontSize: 10, color: "#444", fontFamily: "'JetBrains Mono', monospace", letterSpacing: "0.06em" }}>MERCHANT #{MERCHANT_ID}</div>
          </div>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 16 }}>
          <div style={{ fontSize: 11, color: "#444", fontFamily: "'JetBrains Mono', monospace" }}>
            {lastRefresh ? `updated ${timeAgo(lastRefresh.toISOString())}` : "loading..."}
          </div>
          <button
            onClick={() => setShowCreditModal(true)}
            style={{
              background: "transparent", border: "1px solid #2a2a2a",
              borderRadius: 8, padding: "7px 14px", color: "#888", fontSize: 12,
              cursor: "pointer", fontFamily: "'DM Sans', sans-serif",
              transition: "all 0.15s",
            }}
            onMouseEnter={e => { e.target.style.borderColor = "#d4f547"; e.target.style.color = "#d4f547"; }}
            onMouseLeave={e => { e.target.style.borderColor = "#2a2a2a"; e.target.style.color = "#888"; }}
          >
            + Add Funds
          </button>
        </div>
      </div>

      <div style={{ maxWidth: 1200, margin: "0 auto", padding: "32px 32px" }}>
        {/* Balance Cards */}
        <div style={{ display: "flex", gap: 16, marginBottom: 32 }}>
          <BalanceCard
            label="Available Balance"
            amount_paise={balance?.available_paise ?? 0}
            accent="#d4f547"
            icon="◈"
            loading={loading}
          />
          <BalanceCard
            label="Held Balance"
            amount_paise={balance?.held_paise ?? 0}
            accent="#60a5fa"
            icon="◉"
            loading={loading}
          />
          <BalanceCard
            label="Total Ledger"
            amount_paise={balance?.total_paise ?? 0}
            accent="#888"
            icon="◎"
            loading={loading}
          />
        </div>

        {/* Stats row */}
        <div style={{ display: "flex", gap: 12, marginBottom: 32 }}>
          {[
            { label: "Pending", value: pendingCount, color: "#f59e0b" },
            { label: "Processing", value: processingCount, color: "#3b82f6" },
            { label: "Completed", value: completedCount, color: "#10b981" },
            { label: "Failed", value: failedCount, color: "#ef4444" },
          ].map(s => (
            <div key={s.label} style={{
              background: "#111", border: "1px solid #1a1a1a", borderRadius: 12,
              padding: "14px 20px", flex: 1,
            }}>
              <div style={{ fontSize: 11, color: "#444", letterSpacing: "0.06em", textTransform: "uppercase", fontFamily: "'JetBrains Mono', monospace", marginBottom: 6 }}>
                {s.label}
              </div>
              <div style={{ fontSize: 28, fontWeight: 700, color: s.color }}>{s.value}</div>
            </div>
          ))}
        </div>

        {/* Main content grid */}
        <div style={{ display: "grid", gridTemplateColumns: "1fr 360px", gap: 24, alignItems: "start" }}>

          {/* Payouts table */}
          <div style={{ background: "#111", border: "1px solid #1a1a1a", borderRadius: 16, overflow: "hidden" }}>
            <div style={{ padding: "18px 20px", borderBottom: "1px solid #1a1a1a", display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <div style={{ fontSize: 14, fontWeight: 600 }}>Payout History</div>
              <div style={{ fontSize: 11, color: "#444", fontFamily: "'JetBrains Mono', monospace" }}>
                {payouts.length} records
              </div>
            </div>

            {/* Table header */}
            <div style={{
              display: "grid", gridTemplateColumns: "1fr 120px 130px 90px",
              padding: "10px 20px",
              borderBottom: "1px solid #1a1a1a",
            }}>
              {["Payout ID", "Amount", "Status", "Time"].map(h => (
                <div key={h} style={{ fontSize: 10, color: "#444", letterSpacing: "0.08em", textTransform: "uppercase", fontFamily: "'JetBrains Mono', monospace", textAlign: h === "Time" ? "right" : "left" }}>
                  {h}
                </div>
              ))}
            </div>

            {loading ? (
              <div style={{ padding: "40px 20px", textAlign: "center", color: "#444", fontSize: 13 }}>
                Loading payouts...
              </div>
            ) : payouts.length === 0 ? (
              <div style={{ padding: "40px 20px", textAlign: "center" }}>
                <div style={{ fontSize: 32, marginBottom: 8 }}>◌</div>
                <div style={{ color: "#444", fontSize: 13 }}>No payouts yet</div>
                <div style={{ color: "#333", fontSize: 11, marginTop: 4 }}>Create your first payout using the form →</div>
              </div>
            ) : (
              <div style={{ maxHeight: 520, overflowY: "auto" }}>
                {payouts.map(p => <PayoutRow key={p.id} payout={p} />)}
              </div>
            )}
          </div>

          {/* Payout form */}
          <div style={{ background: "#111", border: "1px solid #1a1a1a", borderRadius: 16, overflow: "hidden" }}>
            <div style={{ padding: "18px 20px 16px", borderBottom: "1px solid #1a1a1a" }}>
              <div style={{ fontSize: 14, fontWeight: 600 }}>New Payout</div>
              <div style={{ fontSize: 11, color: "#444", marginTop: 3 }}>Funds transfer to registered bank account</div>
            </div>
            <div style={{ padding: 20 }}>
              {bankAccounts.length === 0 && !loading ? (
                <div style={{ textAlign: "center", padding: "24px 0", color: "#444", fontSize: 13 }}>
                  No active bank accounts found.<br />
                  <span style={{ fontSize: 11, color: "#333" }}>Seed data first: <code style={{ color: "#555" }}>python manage.py seed_data</code></span>
                </div>
              ) : (
                <PayoutForm
                  bankAccounts={bankAccounts}
                  onSuccess={refresh}
                  merchantId={MERCHANT_ID}
                />
              )}
            </div>

            {/* Integrity note */}
            <div style={{ margin: "0 20px 20px", background: "#0d0d0d", borderRadius: 10, padding: "12px 14px" }}>
              <div style={{ fontSize: 10, color: "#333", letterSpacing: "0.06em", textTransform: "uppercase", fontFamily: "'JetBrains Mono', monospace", marginBottom: 6 }}>
                System Guarantees
              </div>
              {[
                "Atomic SELECT FOR UPDATE locking",
                "Immutable ledger entries (paise)",
                "Idempotent via UUID keys",
                "State machine enforced",
              ].map(g => (
                <div key={g} style={{ display: "flex", alignItems: "center", gap: 6, marginBottom: 4 }}>
                  <div style={{ width: 4, height: 4, borderRadius: "50%", background: "#d4f547", flexShrink: 0 }} />
                  <span style={{ fontSize: 11, color: "#555" }}>{g}</span>
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
