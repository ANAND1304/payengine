const BASE_URL = process.env.REACT_APP_API_URL || "http://localhost:8000";
const API = `${BASE_URL}/api/v1`;

async function request(path, options = {}) {
  const res = await fetch(`${API}${path}`, {
    headers: { "Content-Type": "application/json", ...options.headers },
    ...options,
  });
  const data = await res.json();
  if (!res.ok) throw { status: res.status, data };
  return data;
}

export const api = {
  getBalance: (merchantId) => request(`/merchants/${merchantId}/balance`),
  getPayouts: (merchantId) => request(`/merchants/${merchantId}/payouts/list`),
  getBankAccounts: (merchantId) => request(`/merchants/${merchantId}/bank-accounts`),
  getLedger: (merchantId) => request(`/merchants/${merchantId}/ledger`),

  createPayout: (merchantId, body, idempotencyKey) =>
    request(`/merchants/${merchantId}/payouts`, {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
      body: JSON.stringify(body),
    }),

  creditMerchant: (merchantId, amount_paise) =>
    request(`/merchants/${merchantId}/credit`, {
      method: "POST",
      body: JSON.stringify({ amount_paise }),
    }),
};
