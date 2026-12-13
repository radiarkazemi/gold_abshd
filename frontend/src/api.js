// Empty string = same-origin (production behind nginx /api proxy).
// Local `.env` sets VITE_API_BASE=http://localhost:8000 for vite dev.
export const API_BASE =
  import.meta.env.VITE_API_BASE !== undefined && import.meta.env.VITE_API_BASE !== null
    ? String(import.meta.env.VITE_API_BASE).replace(/\/$/, "")
    : import.meta.env.DEV
      ? "http://localhost:8000"
      : "";
export const WS_BASE = API_BASE
  ? API_BASE.replace(/^http/, "ws")
  : `${typeof window !== "undefined" && window.location.protocol === "https:" ? "wss" : "ws"}://${typeof window !== "undefined" ? window.location.host : "localhost"}`;

/** Build an absolute URL even when API_BASE is "" (same-origin production). */
function apiUrl(pathWithQuery) {
  const path = pathWithQuery.startsWith("/") ? pathWithQuery : `/${pathWithQuery}`;
  if (API_BASE) return new URL(`${API_BASE}${path}`);
  const origin =
    typeof window !== "undefined" && window.location?.origin
      ? window.location.origin
      : "http://127.0.0.1";
  return new URL(path, origin);
}

import { getDeviceId, getDeviceInfo, getDeviceFingerprint, getAdminDeviceId } from "./utils/deviceId";

import { decodePayload } from "./utils/payloadCodec";

if (typeof window !== "undefined" && !window.__goldappAdminCredsWrapped) {
  window.__goldappAdminCredsWrapped = true;
  const origFetch = window.fetch.bind(window);
  window.fetch = (input, init = {}) => {
    const url = typeof input === "string" ? input : input?.url || "";
    if (url.includes("/api/admin")) {
      return origFetch(input, { ...init, credentials: "include" });
    }
    return origFetch(input, init);
  };
}

const TOKEN_KEY = "goldapp_token";

export function getToken() {
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token) {
  localStorage.setItem(TOKEN_KEY, token);
}

export function clearToken() {
  localStorage.removeItem(TOKEN_KEY);
}

const ADMIN_TOKEN_KEY = "goldapp_admin_token";
const ADMIN_IDENTITY_KEY = "goldapp_admin_identity";

export function getAdminToken() {
  return localStorage.getItem(ADMIN_TOKEN_KEY);
}

export function setAdminToken(token) {
  localStorage.setItem(ADMIN_TOKEN_KEY, token);
}

export function clearAdminToken() {
  localStorage.removeItem(ADMIN_TOKEN_KEY);
  localStorage.removeItem(ADMIN_IDENTITY_KEY);
  fetch(`${API_BASE}/api/admin/auth/logout`, { method: "POST", credentials: "include" }).catch(() => {});
}

export function setAdminIdentity(identity) {
  localStorage.setItem(ADMIN_IDENTITY_KEY, JSON.stringify(identity));
}

export function getAdminIdentity() {
  try {
    const raw = localStorage.getItem(ADMIN_IDENTITY_KEY);
    return raw ? JSON.parse(raw) : { is_super: true, permissions: [], display_name: "" };
  } catch {
    return { is_super: true, permissions: [], display_name: "" };
  }
}

export function adminAuthHeaders() {
  const token = getAdminToken();
  const headers = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  headers["X-Admin-Device-Id"] = getAdminDeviceId();
  return headers;
}

export async function adminLogin(username, password) {
  const res = await fetch(`${API_BASE}/api/admin/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      username,
      password,
      device_id: getAdminDeviceId(),
      device_info: getDeviceInfo(),
    }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "ورود ناموفق بود");
  }
  const data = await res.json();
  setAdminIdentity({ is_super: data.is_super, permissions: data.permissions, display_name: data.display_name });
  return data;
}

export async function adminVerify(adminUserId, code, registrationKey) {
  const res = await fetch(`${API_BASE}/api/admin/auth/verify`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      admin_user_id: adminUserId,
      code,
      registration_key: registrationKey || null,
      device_id: getAdminDeviceId(),
      device_info: getDeviceInfo(),
    }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "تایید ناموفق بود");
  }
  const data = await res.json();
  setAdminIdentity({ is_super: data.is_super, permissions: data.permissions, display_name: data.display_name });
  return data;
}

/** Refresh admin JWT + identity from DB (picks up is_super / new scopes). */
export async function refreshAdminSession() {
  const res = await fetch(`${API_BASE}/api/admin/auth/me`, {
    headers: { ...adminAuthHeaders() },
  });
  if (res.status === 401) {
    clearAdminToken();
    const err = new Error("ADMIN_SESSION_EXPIRED");
    throw err;
  }
  if (!res.ok) throw new Error("Failed to refresh admin session");
  const data = await res.json();
  if (data.token) setAdminToken(data.token);
  setAdminIdentity({
    is_super: data.is_super,
    permissions: data.permissions || [],
    display_name: data.display_name || "",
  });
  return data;
}

export async function fetchKycStatus() {
  const res = await fetch(`${API_BASE}/api/kyc/status`, { headers: { ...authHeaders() } });
  if (!res.ok) throw new Error("Failed to fetch KYC status");
  return res.json();
}

export async function submitKyc({ idFront, idBack, birthCert }) {
  const formData = new FormData();
  formData.append("id_front", idFront);
  formData.append("id_back", idBack);
  formData.append("birth_cert", birthCert);
  const res = await fetch(`${API_BASE}/api/kyc/submit`, {
    method: "POST",
    headers: { ...authHeaders() },
    body: formData,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    const detail = err.detail;
    const msg = Array.isArray(detail)
      ? detail.map((d) => d.msg || d).join(" · ")
      : detail || "ارسال مدارک با خطا مواجه شد";
    throw new Error(msg);
  }
  return res.json();
}

export async function fetchMyTransfers() {
  const res = await fetch(`${API_BASE}/api/my/transfers`, { headers: { ...authHeaders() } });
  if (!res.ok) throw new Error("Failed to fetch transfers");
  return res.json();
}

export async function submitTransfer({ amount, bank_reference, transfer_date, description, file }) {
  const formData = new FormData();
  formData.append("amount", amount);
  formData.append("bank_reference", bank_reference || "");
  formData.append("transfer_date", transfer_date || "");
  formData.append("description", description || "");
  if (file) formData.append("file", file);
  const res = await fetch(`${API_BASE}/api/transfers`, {
    method: "POST",
    headers: { ...authHeaders() },
    body: formData,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "ثبت حواله با خطا مواجه شد");
  }
  return res.json();
}

export async function fetchAdminKycPending() {
  const res = await fetch(`${API_BASE}/api/admin/kyc/pending`, { headers: { ...adminAuthHeaders() } });
  if (!res.ok) throw new Error("Failed to fetch pending KYC");
  return res.json();
}

export async function reviewKyc(userId, approve, rejectReason) {
  const res = await fetch(`${API_BASE}/api/admin/kyc/${userId}/review`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
    body: JSON.stringify({ approve, reject_reason: rejectReason || null }),
  });
  if (!res.ok) throw new Error("Failed to review KYC");
  return res.json();
}

export async function fetchKycDocumentBlobUrlAsAdmin(userId, kind = "id_front") {
  const path =
    kind && kind !== "id_front"
      ? `${API_BASE}/api/admin/kyc/${userId}/document/${kind}`
      : `${API_BASE}/api/admin/kyc/${userId}/document`;
  const res = await fetch(path, { headers: { ...adminAuthHeaders() } });
  if (!res.ok) throw new Error("Failed to fetch document");
  const blob = await res.blob();
  return { url: URL.createObjectURL(blob), contentType: blob.type };
}

export async function fetchAdminTransfers(status) {
  const url = apiUrl("/api/admin/transfers");
  if (status) url.searchParams.set("status", status);
  const res = await fetch(url, { headers: { ...adminAuthHeaders() } });
  if (!res.ok) throw new Error("Failed to fetch transfers");
  return res.json();
}

export async function decideTransfer(transferId, accept, adminNote) {
  const res = await fetch(`${API_BASE}/api/admin/transfers/${transferId}/decide`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
    body: JSON.stringify({ accept, admin_note: adminNote || "" }),
  });
  if (!res.ok) throw new Error("Failed to decide transfer");
  return res.json();
}

export async function fetchTransferReceiptBlobUrlAsAdmin(transferId) {
  const res = await fetch(`${API_BASE}/api/admin/transfers/${transferId}/receipt`, { headers: { ...adminAuthHeaders() } });
  if (!res.ok) throw new Error("Failed to fetch receipt");
  const blob = await res.blob();
  return { url: URL.createObjectURL(blob), contentType: blob.type };
}

function authHeaders() {
  const token = getToken();
  if (!token) return {};
  return { Authorization: `Bearer ${token}`, "X-Device-Id": getDeviceId() };
}

export async function requestOtp(phoneNumber, registrationKey) {
  const res = await fetch(`${API_BASE}/api/auth/request-otp`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      phone_number: phoneNumber,
      device_id: getDeviceId(),
      registration_key: registrationKey || null,
    }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to request OTP");
  }
  return res.json();
}

export async function verifyOtp(phoneNumber, code, registrationKey, terms = {}) {
  const fingerprint = getDeviceFingerprint({
    terms_version: terms.termsVersion || null,
  });
  const res = await fetch(`${API_BASE}/api/auth/verify-otp`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      phone_number: phoneNumber,
      code,
      device_id: getDeviceId(),
      registration_key: registrationKey || null,
      device_info: getDeviceInfo(),
      terms_accepted: !!terms.termsAccepted,
      terms_version: terms.termsVersion || null,
      device_fingerprint: fingerprint,
    }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to verify OTP");
  }
  return res.json();
}

export async function fetchMe() {
  const res = await fetch(`${API_BASE}/api/auth/me`, {
    headers: { ...authHeaders() },
  });
  // Only a real 401 ends the session. A 502 while the API restarts for a
  // deploy must not look like "logged out".
  if (res.status === 401) {
    const err = new Error("Not authenticated");
    err.status = 401;
    throw err;
  }
  if (!res.ok) {
    const err = new Error("temporarily unavailable");
    err.status = res.status;
    throw err;
  }
  return res.json();
}

export async function fetchPrice() {
  const res = await fetch(`${API_BASE}/api/price`);
  if (!res.ok) throw new Error("Failed to fetch price");
  const { payload } = await res.json();
  return decodePayload(payload);
}

export async function fetchOrderLimits() {
  const res = await fetch(`${API_BASE}/api/order-limits`, { headers: { ...authHeaders() } });
  if (!res.ok) throw new Error("Failed to fetch order limits");
  return res.json();
}

export async function updateOrderLimits(payload) {
  const res = await fetch(`${API_BASE}/api/admin/order-limits`, {
    method: "PUT",
    headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error("Failed to update order limits");
  return res.json();
}

export async function cancelMyOrder(orderId) {
  const res = await fetch(`${API_BASE}/api/my/orders/${orderId}/cancel`, {
    method: "POST",
    headers: { ...authHeaders() },
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to cancel order");
  }
  return res.json();
}

export async function retryMyOrder(orderId) {
  const res = await fetchOrderSubmit(`${API_BASE}/api/my/orders/${orderId}/retry`, {
    method: "POST",
    headers: { ...authHeaders() },
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "تلاش دوباره با خطا مواجه شد");
  }
  return res.json();
}

export async function retryMyOrderAtNewPrice(orderId) {
  const res = await fetchOrderSubmit(`${API_BASE}/api/my/orders/${orderId}/retry-new-price`, {
    method: "POST",
    headers: { ...authHeaders() },
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "ارسال با مظنه جدید با خطا مواجه شد");
  }
  return res.json();
}

export async function fetchMyOrderDetail(orderId) {
  const res = await fetch(`${API_BASE}/api/my/orders/${orderId}`, {
    headers: { ...authHeaders() },
  });
  if (!res.ok) throw new Error("Failed to fetch order");
  return res.json();
}

export async function fetchMyOrders() {
  const res = await fetch(`${API_BASE}/api/my/orders`, {
    headers: { ...authHeaders() },
  });
  if (!res.ok) throw new Error("Failed to fetch my orders");
  return res.json();
}

export async function fetchMyTransactions() {
  const res = await fetch(`${API_BASE}/api/my/transactions`, {
    headers: { ...authHeaders() },
  });
  if (!res.ok) throw new Error("Failed to fetch transactions");
  return res.json();
}

export async function fetchMyBalance({ refresh = false } = {}) {
  const qs = refresh ? "?refresh=1" : "";
  const res = await fetch(`${API_BASE}/api/my/balance${qs}`, {
    headers: { ...authHeaders() },
  });
  if (!res.ok) throw new Error("Failed to fetch balance");
  return res.json();
}

export async function fetchMyLedger({ refresh = false } = {}) {
  const qs = refresh ? "?refresh=1" : "";
  const res = await fetch(`${API_BASE}/api/my/ledger${qs}`, {
    headers: { ...authHeaders() },
  });
  if (!res.ok) throw new Error("Failed to fetch ledger");
  return res.json();
}

const ORDER_SUBMIT_TIMEOUT_MS = 15000;

function orderSubmitSignal() {
  if (typeof AbortSignal !== "undefined" && typeof AbortSignal.timeout === "function") {
    return AbortSignal.timeout(ORDER_SUBMIT_TIMEOUT_MS);
  }
  return undefined;
}

async function fetchOrderSubmit(url, options) {
  try {
    return await fetch(url, { ...options, signal: orderSubmitSignal() });
  } catch (e) {
    if (e && (e.name === "TimeoutError" || e.name === "AbortError")) {
      throw new Error("ارسال سفارش طول کشید. سفارش‌ها را ببینید؛ اگر ثبت نشده دوباره بفرستید.");
    }
    throw e;
  }
}

export async function submitOrder({ goldbridgeItemId, side, amountType, value, description }) {
  const res = await fetchOrderSubmit(`${API_BASE}/api/orders`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: JSON.stringify({
      goldbridge_item_id: goldbridgeItemId,
      side,
      amount_type: amountType,
      value,
      description,
    }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to submit order");
  }
  return res.json();
}

export async function uploadReceipt(orderId, file) {
  const formData = new FormData();
  formData.append("file", file);
  const res = await fetch(`${API_BASE}/api/orders/${orderId}/receipt`, {
    method: "POST",
    headers: { ...authHeaders() }, // NOTE: no Content-Type - browser sets the multipart boundary itself
    body: formData,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to upload receipt");
  }
  return res.json();
}

export async function fetchReceiptBlobUrl(orderId) {
  const res = await fetch(`${API_BASE}/api/orders/${orderId}/receipt`, {
    headers: { ...authHeaders() },
  });
  if (!res.ok) throw new Error("Failed to fetch receipt");
  const blob = await res.blob();
  return { url: URL.createObjectURL(blob), contentType: blob.type };
}

export async function fetchReceiptBlobUrlAsAdmin(orderId) {
  const res = await fetch(`${API_BASE}/api/admin/orders/${orderId}/receipt`, {
    headers: { ...adminAuthHeaders() },
  });
  if (!res.ok) throw new Error("Failed to fetch receipt");
  const blob = await res.blob();
  return { url: URL.createObjectURL(blob), contentType: blob.type };
}

export async function fetchOrder(orderId) {
  const res = await fetch(`${API_BASE}/api/orders/${orderId}`);
  if (!res.ok) throw new Error("Failed to fetch order");
  return res.json();
}

export async function fetchOrderCount(status) {
  const url = apiUrl("/api/admin/orders/count");
  if (status) url.searchParams.set("status", status);
  const res = await fetch(url, { headers: { ...adminAuthHeaders() } });
  if (res.status === 401 || res.status === 403) {
    clearAdminToken();
    throw new Error("ADMIN_SESSION_EXPIRED");
  }
  if (!res.ok) throw new Error("Failed to fetch order count");
  const data = await res.json();
  return Number(data.count) || 0;
}

export async function fetchOrders(status) {
  const url = apiUrl("/api/admin/orders");
  if (status) url.searchParams.set("status", status);
  const res = await fetch(url, { headers: { ...adminAuthHeaders() } });
  if (res.status === 401 || res.status === 403) {
    clearAdminToken();
    throw new Error("ADMIN_SESSION_EXPIRED");
  }
  if (!res.ok) throw new Error("Failed to fetch orders");
  return res.json();
}

export async function decideOrder(orderId, status) {
  const res = await fetch(`${API_BASE}/api/admin/orders/${orderId}/decide`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
    body: JSON.stringify({ status }),
  });
  if (!res.ok) throw new Error("Failed to update order");
  return res.json();
}

export async function fetchExpertBotEnabled() {
  const res = await fetch(`${API_BASE}/api/admin/orders/bot-status`, {
    headers: { ...adminAuthHeaders() },
  });
  if (!res.ok) return false;
  const data = await res.json().catch(() => ({}));
  return Boolean(data.enabled);
}

export async function allowOrderForBot(orderId) {
  const res = await fetch(`${API_BASE}/api/admin/orders/${orderId}/bot-include`, {
    method: "POST",
    headers: { ...adminAuthHeaders() },
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "تایید برای ربات ناموفق بود");
  }
  return res.json();
}

export async function setExpertBotEnabled(enabled) {
  const res = await fetch(`${API_BASE}/api/admin/expert/bot`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
    body: JSON.stringify({ enabled: Boolean(enabled) }),
  });
  if (res.status === 401 || res.status === 403) {
    clearAdminToken();
    throw new Error("ADMIN_SESSION_EXPIRED");
  }
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "تغییر وضعیت ربات ناموفق بود");
  }
  return res.json();
}

export async function setExpertPriceGaps(gaps) {
  const res = await fetch(`${API_BASE}/api/admin/expert/price-gaps`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
    body: JSON.stringify({
      abshode_abshode: Number(gaps.abshode_abshode),
      abshode_motaferaghe: Number(gaps.abshode_motaferaghe),
      abshode_kartkhan: Number(gaps.abshode_kartkhan),
      motaferaghe_kartkhan: Number(gaps.motaferaghe_kartkhan),
    }),
  });
  if (res.status === 401 || res.status === 403) {
    clearAdminToken();
    throw new Error("ADMIN_SESSION_EXPIRED");
  }
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "ذخیره اختلاف قیمت ناموفق بود");
  }
  return res.json();
}

export async function setMotaferagheAyar(ayar) {
  const res = await fetch(`${API_BASE}/api/admin/expert/motaferaghe-ayar`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
    body: JSON.stringify({ ayar: Number(ayar) }),
  });
  if (res.status === 401 || res.status === 403) {
    clearAdminToken();
    throw new Error("ADMIN_SESSION_EXPIRED");
  }
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "ذخیره عیار متفرقه ناموفق بود");
  }
  return res.json();
}

async function shopIntakeResult(res, fallback) {
  if (res.status === 401 || res.status === 403) {
    clearAdminToken();
    throw new Error("ADMIN_SESSION_EXPIRED");
  }
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    const detail = err.detail;
    throw new Error(typeof detail === "string" ? detail : fallback);
  }
  return res.json();
}

export async function addShopBookIntake({ book, weightGram18 }) {
  const res = await fetch(`${API_BASE}/api/admin/expert/shop-intake`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
    body: JSON.stringify({ book, weight_gram18: Number(weightGram18) }),
  });
  return shopIntakeResult(res, "ثبت وزن فروشگاه ناموفق بود");
}

export async function updateShopBookIntake(intakeId, { book, weightGram18 }) {
  const res = await fetch(`${API_BASE}/api/admin/expert/shop-intake/${intakeId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
    body: JSON.stringify({ book, weight_gram18: Number(weightGram18) }),
  });
  return shopIntakeResult(res, "ویرایش وزن فروشگاه ناموفق بود");
}

export async function deleteShopBookIntake(intakeId) {
  const res = await fetch(`${API_BASE}/api/admin/expert/shop-intake/${intakeId}`, {
    method: "DELETE",
    headers: { ...adminAuthHeaders() },
  });
  return shopIntakeResult(res, "حذف وزن فروشگاه ناموفق بود");
}

export async function fetchExpertDesk() {
  const res = await fetch(`${API_BASE}/api/admin/expert/desk`, { headers: { ...adminAuthHeaders() } });
  if (res.status === 401 || res.status === 403) {
    clearAdminToken();
    throw new Error("ADMIN_SESSION_EXPIRED");
  }
  if (!res.ok) throw new Error("Failed to fetch expert desk");
  return res.json();
}

export async function fetchExpertTehranReport(day) {
  const q = new URLSearchParams({ day });
  const res = await fetch(`${API_BASE}/api/admin/expert/tehran-report?${q}`, {
    headers: { ...adminAuthHeaders() },
  });
  if (res.status === 401 || res.status === 403) {
    clearAdminToken();
    throw new Error("ADMIN_SESSION_EXPIRED");
  }
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to fetch Tehran report");
  }
  return res.json();
}

export async function createTehranDealer({ name, phone, notes, sortOrder = 0 }) {
  const res = await fetch(`${API_BASE}/api/admin/expert/dealers`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
    body: JSON.stringify({ name, phone: phone || null, notes: notes || null, sort_order: sortOrder }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to create dealer");
  }
  return res.json();
}

/** Force-pull آبشده فروشان group from Tahesab into the expert desk dealer list. */
export async function syncTehranDealersFromTahesab() {
  const res = await fetch(`${API_BASE}/api/admin/expert/dealers/sync-tahesab`, {
    method: "POST",
    headers: { ...adminAuthHeaders() },
  });
  if (res.status === 401 || res.status === 403) {
    clearAdminToken();
    throw new Error("ADMIN_SESSION_EXPIRED");
  }
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "بروزرسانی از ته‌حساب ناموفق بود");
  }
  return res.json();
}

export async function updateTehranDealer(dealerId, payload) {
  const res = await fetch(`${API_BASE}/api/admin/expert/dealers/${dealerId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
    body: JSON.stringify({
      name: payload.name,
      phone: payload.phone,
      notes: payload.notes,
      is_active: payload.isActive,
      sort_order: payload.sortOrder,
    }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to update dealer");
  }
  return res.json();
}

export async function createExpertHedge({ dealerId, relatedOrderId, side, weightGram18, priceMesghal17, note, book }) {
  const res = await fetch(`${API_BASE}/api/admin/expert/hedges`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
    body: JSON.stringify({
      dealer_id: dealerId,
      related_order_id: relatedOrderId || null,
      side: side || null,
      weight_gram18: weightGram18 == null || weightGram18 === "" ? null : Number(weightGram18),
      price_mesghal17: priceMesghal17 == null || priceMesghal17 === "" ? null : Number(priceMesghal17),
      book: book || null,
      note: note || null,
    }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to create hedge");
  }
  return res.json();
}

export async function deleteExpertHedge(hedgeId) {
  const res = await fetch(`${API_BASE}/api/admin/expert/hedges/${hedgeId}`, {
    method: "DELETE",
    headers: { ...adminAuthHeaders() },
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "حذف تخصیص / سند ته‌حساب ناموفق بود");
  }
  return res.json();
}

export async function fetchAdminUsers(search) {
  const url = apiUrl("/api/admin/users");
  if (search) url.searchParams.set("search", search);
  const res = await fetch(url, { headers: { ...adminAuthHeaders() } });
  if (!res.ok) throw new Error("Failed to fetch users");
  return res.json();
}

export async function fetchAdminPriceCards() {
  const res = await fetch(`${API_BASE}/api/admin/price-cards`, { headers: { ...adminAuthHeaders() } });
  if (!res.ok) throw new Error("Failed to fetch price cards");
  return res.json();
}

export async function setPriceCardEnabled(goldbridgeItemId, isEnabled, extra = {}) {
  const res = await fetch(`${API_BASE}/api/admin/price-cards/${goldbridgeItemId}/enabled`, {
    method: "PUT",
    headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
    body: JSON.stringify({
      is_enabled: isEnabled,
      display_name: extra.displayName ?? null,
      sort_order: extra.sortOrder ?? null,
    }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    const detail = err?.detail;
    const message = Array.isArray(detail)
      ? detail.map((d) => d?.msg || JSON.stringify(d)).join(" · ")
      : (typeof detail === "string" ? detail : null);
    throw new Error(message || "خطا در به‌روزرسانی کارت");
  }
  return res.json();
}

export async function setPriceCardOverride(goldbridgeItemId, override) {
  const res = await fetch(`${API_BASE}/api/admin/price-cards/${goldbridgeItemId}/override`, {
    method: "PUT",
    headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
    body: JSON.stringify({ override_source_restriction: override }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to update override");
  }
  return res.json();
}

export async function setPriceCardOrderable(goldbridgeItemId, orderableBuy, orderableSell) {
  const res = await fetch(`${API_BASE}/api/admin/price-cards/${goldbridgeItemId}/orderable`, {
    method: "PUT",
    headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
    body: JSON.stringify({ orderable_buy: orderableBuy, orderable_sell: orderableSell }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to update orderable state");
  }
  return res.json();
}

export async function fetchMainCardSource() {
  const res = await fetch(`${API_BASE}/api/admin/price-cards/main-card`, {
    headers: { ...adminAuthHeaders() },
  });
  if (!res.ok) throw new Error("Failed to fetch main card");
  return res.json();
}

export async function setMainCardSource({ enabled, itemId }) {
  const res = await fetch(`${API_BASE}/api/admin/price-cards/main-card`, {
    method: "PUT",
    headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
    body: JSON.stringify({
      enabled: !!enabled,
      item_id: itemId == null || itemId === "" ? null : Number(itemId),
    }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "ذخیره کارت اصلی ناموفق بود");
  }
  return res.json();
}

export async function setPriceCardManualPrice(goldbridgeItemId, { useManualPrice, manualBuy, manualSell }) {
  const res = await fetch(`${API_BASE}/api/admin/price-cards/${goldbridgeItemId}/manual-price`, {
    method: "PUT",
    headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
    body: JSON.stringify({
      use_manual_price: !!useManualPrice,
      manual_buy: manualBuy == null || manualBuy === "" ? null : Number(manualBuy),
      manual_sell: manualSell == null || manualSell === "" ? null : Number(manualSell),
    }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to update manual price");
  }
  return res.json();
}

export async function setPriceCardRoleCommission(goldbridgeItemId, {
  roleId, commissionType, commissionValue, commissionBuyValue, commissionSellValue,
  canOrder = true, isVisible = true,
}) {
  const buy = commissionBuyValue ?? commissionValue;
  const sell = commissionSellValue ?? commissionValue;
  const res = await fetch(`${API_BASE}/api/admin/price-cards/${goldbridgeItemId}/role-commission`, {
    method: "PUT",
    headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
    body: JSON.stringify({
      role_id: roleId,
      commission_type: commissionType,
      commission_value: Number(buy),
      commission_buy_value: Number(buy),
      commission_sell_value: Number(sell),
      can_order: !!canOrder,
      is_visible: !!isVisible,
    }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to update card commission");
  }
  return res.json();
}

export async function fetchAllPrices() {
  const res = await fetch(`${API_BASE}/api/admin/all-prices`, {
    headers: { ...adminAuthHeaders() },
  });
  if (res.status === 401 || res.status === 403) {
    clearAdminToken();
    throw new Error("ADMIN_SESSION_EXPIRED");
  }
  if (!res.ok) throw new Error("Failed to fetch prices");
  const { payload } = await res.json();
  return decodePayload(payload);
}

export async function fetchPermissionScopes() {
  const res = await fetch(`${API_BASE}/api/admin/admins/permission-scopes`, {
    headers: { ...adminAuthHeaders() },
  });
  if (!res.ok) throw new Error("Failed to fetch permission scopes");
  return res.json();
}

export async function fetchSubAdmins() {
  const res = await fetch(`${API_BASE}/api/admin/admins`, {
    headers: { ...adminAuthHeaders() },
  });
  if (!res.ok) throw new Error("Failed to fetch admin users");
  return res.json();
}

export async function createSubAdmin(payload) {
  const res = await fetch(`${API_BASE}/api/admin/admins`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to create admin user");
  }
  return res.json();
}

export async function updateSubAdmin(adminUserId, payload) {
  const res = await fetch(`${API_BASE}/api/admin/admins/${adminUserId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to update admin user");
  }
  return res.json();
}

export async function deleteSubAdmin(adminUserId) {
  const res = await fetch(`${API_BASE}/api/admin/admins/${adminUserId}`, {
    method: "DELETE",
    headers: { ...adminAuthHeaders() },
  });
  if (!res.ok) throw new Error("Failed to delete admin user");
  return res.json();
}

export async function fetchAdminActivity(limit = 200) {
  const res = await fetch(`${API_BASE}/api/admin/admins/activity?limit=${limit}`, {
    headers: { ...adminAuthHeaders() },
  });
  if (!res.ok) throw new Error("Failed to fetch admin activity");
  return res.json();
}

export async function fetchAdminUserDetail(userId) {
  const res = await fetch(`${API_BASE}/api/admin/users/${userId}`, {
    headers: { ...adminAuthHeaders() },
  });
  if (!res.ok) throw new Error("Failed to fetch user detail");
  return res.json();
}

export async function fetchUserTermsAcceptances(userId, { dateFrom, dateTo, sort = "desc" } = {}) {
  const url = apiUrl(`/api/admin/users/${userId}/terms-acceptances`);
  if (dateFrom) url.searchParams.set("date_from", dateFrom);
  if (dateTo) url.searchParams.set("date_to", dateTo);
  if (sort) url.searchParams.set("sort", sort);
  const res = await fetch(url.toString(), {
    headers: { ...adminAuthHeaders() },
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to fetch terms signatures");
  }
  return res.json();
}

export async function adjustUserBalance(userId, { goldChange, cashChange, note }) {
  const res = await fetch(`${API_BASE}/api/admin/users/${userId}/adjust-balance`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
    body: JSON.stringify({ gold_change: goldChange, cash_change: cashChange, note }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to adjust balance");
  }
  return res.json();
}

export async function updateUserTransaction(userId, txnId, { goldChange, cashChange, note }) {
  const res = await fetch(`${API_BASE}/api/admin/users/${userId}/transactions/${txnId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
    body: JSON.stringify({
      gold_change: goldChange,
      cash_change: cashChange,
      note: note || "",
    }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to update transaction");
  }
  return res.json();
}

export async function deleteUserTransaction(userId, txnId) {
  const res = await fetch(`${API_BASE}/api/admin/users/${userId}/transactions/${txnId}`, {
    method: "DELETE",
    headers: { ...adminAuthHeaders() },
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to delete transaction");
  }
  return res.json();
}

export async function setUserBlocked(userId, isBlocked) {
  const res = await fetch(`${API_BASE}/api/admin/users/${userId}/block`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
    body: JSON.stringify({ is_blocked: isBlocked }),
  });
  if (!res.ok) throw new Error("Failed to update block status");
  return res.json();
}

export async function setUserTradingBanned(userId, isTradingBanned) {
  const res = await fetch(`${API_BASE}/api/admin/users/${userId}/trading-ban`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
    body: JSON.stringify({ is_trading_banned: isTradingBanned }),
  });
  if (!res.ok) throw new Error("Failed to update trading ban status");
  return res.json();
}

export async function fetchNotice() {
  const res = await fetch(`${API_BASE}/api/notice`);
  if (!res.ok) throw new Error("Failed to fetch notice");
  return res.json();
}

export async function updateNotice(text) {
  const res = await fetch(`${API_BASE}/api/admin/notice`, {
    method: "PUT",
    headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
    body: JSON.stringify({ text }),
  });
  if (!res.ok) throw new Error("Failed to update notice");
  return res.json();
}

export async function fetchTerms() {
  const res = await fetch(`${API_BASE}/api/terms`);
  if (!res.ok) throw new Error("Failed to fetch terms");
  return res.json();
}

export async function lookupReygiri({ ang, series = "", includeArchive = true }) {
  const res = await fetch(`${API_BASE}/api/reygiri/lookup`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: JSON.stringify({
      ang,
      series: series || "",
      include_archive: !!includeArchive,
    }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    const detail = err.detail;
    const msg = Array.isArray(detail)
      ? detail.map((d) => d.msg || d).join(" · ")
      : detail || "جستجوی ریگیری با خطا مواجه شد";
    throw new Error(msg);
  }
  return res.json();
}

export async function updateTerms(text) {
  const res = await fetch(`${API_BASE}/api/admin/terms`, {
    method: "PUT",
    headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
    body: JSON.stringify({ text }),
  });
  if (!res.ok) throw new Error("Failed to update terms");
  return res.json();
}

export async function fetchRoles() {
  const res = await fetch(`${API_BASE}/api/admin/roles`, {
    headers: { ...adminAuthHeaders() },
  });
  if (!res.ok) throw new Error("Failed to fetch roles");
  return res.json();
}

export async function refreshRolesFromTahesab() {
  const res = await fetch(`${API_BASE}/api/admin/roles/from-tahesab`, {
    method: "POST",
    headers: { ...adminAuthHeaders() },
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    const detail = err.detail;
    throw new Error(typeof detail === "string" ? detail : "بازخوانی گروه‌ها از ته‌حساب ناموفق بود");
  }
  return res.json();
}

export async function createRole(name, commissionType, commissionValue, extra = {}) {
  const res = await fetch(`${API_BASE}/api/admin/roles`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
    body: JSON.stringify({
      name, commission_type: commissionType, commission_value: commissionValue,
      min_weight: extra.minWeight ?? null, max_weight: extra.maxWeight ?? null,
      min_amount: extra.minAmount ?? null, max_amount: extra.maxAmount ?? null,
      price_label_mode: extra.priceLabelMode || "mesghal_and_gram18",
    }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to create role");
  }
  return res.json();
}

export async function updateRoleCommission(roleId, commissionType, commissionValue, extra = {}) {
  const body = {
    min_weight: extra.minWeight ?? null,
    max_weight: extra.maxWeight ?? null,
    min_amount: extra.minAmount ?? null,
    max_amount: extra.maxAmount ?? null,
    price_label_mode: extra.priceLabelMode ?? null,
  };
  // Omit fee fields when null so backend keeps existing role commission
  // (fees are managed per-card on قیمت‌ها).
  if (commissionType != null) body.commission_type = commissionType;
  if (commissionValue != null) body.commission_value = commissionValue;

  const res = await fetch(`${API_BASE}/api/admin/roles/${roleId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to update role");
  }
  return res.json();
}

export async function lookupTahesabCustomer(tahesabCode) {
  const res = await fetch(`${API_BASE}/api/admin/users/tahesab/lookup`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
    body: JSON.stringify({ tahesab_code: Number(tahesabCode) }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    const detail = err.detail;
    throw new Error(typeof detail === "string" ? detail : "جستجو در ته‌حساب ناموفق بود");
  }
  return res.json();
}

export async function provisionTahesabCustomer({
  tahesabCode,
  fullName,
  phoneNumber,
  nationalId,
  referrer,
  openingGoldGrams,
  openingGoldSide,
  openingCashToman,
  openingCashSide,
}) {
  const res = await fetch(`${API_BASE}/api/admin/users/tahesab`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
    body: JSON.stringify({
      tahesab_code: Number(tahesabCode),
      full_name: fullName,
      phone_number: phoneNumber || "",
      national_id: nationalId || "",
      referrer: referrer || "",
      opening_gold_grams: Number(openingGoldGrams) || 0,
      opening_gold_side: openingGoldSide || "creditor",
      opening_cash_toman: Number(openingCashToman) || 0,
      opening_cash_side: openingCashSide || "creditor",
    }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    const detail = err.detail;
    throw new Error(typeof detail === "string" ? detail : "ثبت در ته‌حساب ناموفق بود");
  }
  return res.json();
}

export async function createUserAdmin({
  phoneNumber,
  fullName,
  roleId,
  nationalId,
  notes,
  referrer,
  keyTtlDays,
  maxDevices,
  tahesabCode,
  createInTahesab,
  openingGoldGrams,
  openingGoldSide,
  openingCashToman,
  openingCashSide,
}) {
  const res = await fetch(`${API_BASE}/api/admin/users`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
    body: JSON.stringify({
      phone_number: phoneNumber,
      full_name: fullName,
      role_id: roleId,
      national_id: nationalId || null,
      notes: notes || null,
      referrer: referrer || null,
      key_ttl_days: keyTtlDays || 14,
      max_devices: Number(maxDevices) || 1,
      tahesab_code: Number(tahesabCode),
      create_in_tahesab: !!createInTahesab,
      opening_gold_grams: Number(openingGoldGrams) || 0,
      opening_gold_side: openingGoldSide || "creditor",
      opening_cash_toman: Number(openingCashToman) || 0,
      opening_cash_side: openingCashSide || "creditor",
    }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to create user");
  }
  return res.json();
}

export async function setUserRegistrationExpiry(userId, { creditDays, maxDevices }) {
  const res = await fetch(`${API_BASE}/api/admin/users/${userId}/expiry`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
    body: JSON.stringify({
      credit_days: creditDays == null || creditDays === "" ? null : Number(creditDays),
      max_devices: Number(maxDevices),
    }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    const detail = err.detail;
    throw new Error(typeof detail === "string" ? detail : "ذخیره تاریخ انقضا ناموفق بود");
  }
  return res.json();
}

export async function deleteUserAdmin(userId) {
  const res = await fetch(`${API_BASE}/api/admin/users/${userId}`, {
    method: "DELETE",
    headers: { ...adminAuthHeaders() },
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to delete user");
  }
  return res.json();
}

export async function revokeUserDeviceAdmin(userId, deviceRowId) {
  const res = await fetch(`${API_BASE}/api/admin/users/${userId}/devices/${deviceRowId}`, {
    method: "DELETE",
    headers: { ...adminAuthHeaders() },
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to revoke device");
  }
  return res.json();
}

export async function fetchTradingStatus() {
  const res = await fetch(`${API_BASE}/api/trading-status`);
  if (!res.ok) throw new Error("Failed to fetch trading status");
  return res.json();
}

export async function updateTradingStatus(isOnline) {
  const res = await fetch(`${API_BASE}/api/admin/trading-status`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
    body: JSON.stringify({ is_online: isOnline }),
  });
  if (!res.ok) throw new Error("Failed to update trading status");
  return res.json();
}

export async function fetchSettlementLabel() {
  const res = await fetch(`${API_BASE}/api/settlement-label`);
  if (!res.ok) throw new Error("Failed to fetch settlement label");
  return res.json();
}

export async function fetchHolidays() {
  const res = await fetch(`${API_BASE}/api/admin/holidays`, {
    headers: { ...adminAuthHeaders() },
  });
  if (!res.ok) throw new Error("Failed to fetch holidays");
  return res.json();
}

export async function addHoliday(date, description) {
  const res = await fetch(`${API_BASE}/api/admin/holidays`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
    body: JSON.stringify({ date, description }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to add holiday");
  }
  return res.json();
}

export async function deleteHoliday(holidayId) {
  const res = await fetch(`${API_BASE}/api/admin/holidays/${holidayId}`, {
    method: "DELETE",
    headers: { ...adminAuthHeaders() },
  });
  if (!res.ok) throw new Error("Failed to delete holiday");
  return res.json();
}

export async function createPhoneOrder({ userId, side, amountType, value, mesghal17Price, description }) {
  const res = await fetch(`${API_BASE}/api/admin/orders/phone`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
    body: JSON.stringify({
      user_id: userId,
      side,
      amount_type: amountType,
      value,
      mesghal17_price: mesghal17Price,
      description,
    }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to create phone order");
  }
  return res.json();
}

export function openAdminSocket(onMessage) {
  const token = getAdminToken();
  const deviceId = encodeURIComponent(getAdminDeviceId());
  const ws = new WebSocket(
    `${WS_BASE}/ws/admin?token=${encodeURIComponent(token || "")}&device_id=${deviceId}`
  );
  ws.onmessage = (event) => {
    try {
      onMessage(JSON.parse(event.data));
    } catch (e) {
      console.error("Bad admin payload", e);
    }
  };
  return ws;
}

/**
 * Price socket. Price frames are `{ payload: <obfuscated> }`.
 * Site events (e.g. notice_updated) are clear JSON with a `type` field.
 */
export function openPriceSocket(onPrice, onEvent) {
  const ws = new WebSocket(`${WS_BASE}/ws/price`);
  ws.onmessage = (event) => {
    try {
      const data = JSON.parse(event.data);
      if (data && data.type) {
        onEvent?.(data);
        try {
          window.dispatchEvent(new CustomEvent("goldapp:site-event", { detail: data }));
        } catch {
          /* ignore */
        }
        return;
      }
      if (data?.payload != null) {
        onPrice?.(decodePayload(data.payload));
      }
    } catch (e) {
      console.error("Bad price payload", e);
    }
  };
  return ws;
}
