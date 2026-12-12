import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { formatTehranDateTime } from "../utils/tehranTime";
import {
  fetchAdminUsers,
  fetchAdminUserDetail,
  adjustUserBalance,
  updateUserTransaction,
  deleteUserTransaction,
  setUserBlocked,
  setUserTradingBanned,
  setUserRegistrationExpiry,
  deleteUserAdmin,
  revokeUserDeviceAdmin,
} from "../api";
import { formatCashStatus, formatGoldStatus } from "../utils/balanceFormat";
import FormattedNumberInput from "../components/FormattedNumberInput";
import TermsSignaturesReportModal from "../components/TermsSignaturesReportModal";
import "../components/TermsSignaturesReportModal.css";

function fa(n, opts) {
  return Number(n).toLocaleString("fa-IR", opts);
}

function formatDate(iso) {
  return formatTehranDateTime(iso);
}

function formatDateOnly(iso) {
  return new Date(iso).toLocaleDateString("fa-IR");
}

const REASON_LABEL = {
  order_accepted: "سفارش تایید شده",
  admin_adjustment: "تنظیم دستی ادمین",
  transfer_request: "حواله تایید شده",
};

const KEY_STATUS_LABEL = {
  pending: "در انتظار فعال‌سازی",
  active: "فعال",
  banned: "مسدود",
};

function TxnAmounts({ txn }) {
  return (
    <div className="txn-row__amounts">
      {txn.gold_change !== 0 && (
        <span className={txn.gold_change > 0 ? "txn-row__pos" : "txn-row__neg"}>
          {txn.gold_change > 0 ? "+" : ""}
          {fa(txn.gold_change, { maximumFractionDigits: 3 })} گرم ۱۸
        </span>
      )}
      {txn.cash_change !== 0 && (
        <span className={txn.cash_change < 0 ? "txn-row__pos" : "txn-row__neg"}>
          {txn.cash_change > 0 ? "+" : ""}
          {fa(Math.round(txn.cash_change))} تومان
        </span>
      )}
    </div>
  );
}

function EditableTxnRow({ userId, txn, busy, onChanged }) {
  const [editing, setEditing] = useState(false);
  const [gold, setGold] = useState(String(txn.gold_change ?? 0));
  const [cash, setCash] = useState(String(txn.cash_change ?? 0));
  const [note, setNote] = useState(txn.note || "");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  const canManage = txn.reason === "admin_adjustment";

  function startEdit() {
    setGold(String(txn.gold_change ?? 0));
    setCash(String(txn.cash_change ?? 0));
    setNote(txn.note || "");
    setError("");
    setEditing(true);
  }

  async function handleSave(e) {
    e.preventDefault();
    setError("");
    const g = parseFloat(gold) || 0;
    const c = parseFloat(cash) || 0;
    if (!g && !c) {
      setError("حداقل یکی از مقادیر طلا یا نقدی را وارد کنید");
      return;
    }
    setSaving(true);
    try {
      await updateUserTransaction(userId, txn.id, {
        goldChange: g,
        cashChange: c,
        note,
      });
      setEditing(false);
      onChanged?.();
    } catch (err) {
      setError(err.message || "خطا در ویرایش تراکنش");
    } finally {
      setSaving(false);
    }
  }

  async function handleDelete() {
    if (!window.confirm("این تنظیم دستی حذف شود؟ موجودی کاربر بر اساس حذف این رکورد به‌روز می‌شود.")) {
      return;
    }
    setSaving(true);
    setError("");
    try {
      await deleteUserTransaction(userId, txn.id);
      onChanged?.();
    } catch (err) {
      setError(err.message || "خطا در حذف تراکنش");
      setSaving(false);
    }
  }

  if (editing) {
    return (
      <form className="txn-row txn-row--editing" onSubmit={handleSave}>
        <div className="txn-row__edit-grid">
          <label className="field">
            <span className="field__label">طلا (گرم ۱۸)</span>
            <FormattedNumberInput
              value={gold}
              onChange={setGold}
              className="field__input"
              disabled={saving || busy}
              allowNegative
            />
          </label>
          <label className="field">
            <span className="field__label">نقدی (تومان)</span>
            <FormattedNumberInput
              value={cash}
              onChange={setCash}
              className="field__input"
              disabled={saving || busy}
              allowNegative
            />
          </label>
          <label className="field txn-row__edit-note">
            <span className="field__label">یادداشت</span>
            <input
              type="text"
              className="field__input"
              value={note}
              onChange={(e) => setNote(e.target.value)}
              disabled={saving || busy}
            />
          </label>
        </div>
        {error && <p className="field__error">{error}</p>}
        <div className="txn-row__edit-actions">
          <button type="submit" className="txn-row__action txn-row__action--save" disabled={saving || busy}>
            {saving ? "در حال ذخیره…" : "ذخیره"}
          </button>
          <button
            type="button"
            className="txn-row__action"
            onClick={() => setEditing(false)}
            disabled={saving}
          >
            انصراف
          </button>
        </div>
      </form>
    );
  }

  return (
    <div className={`txn-row${canManage ? " txn-row--manageable" : ""}`}>
      <div className="txn-row__main">
        <div>
          <span className="txn-row__reason">{REASON_LABEL[txn.reason] || txn.reason}</span>
          {txn.note && <span className="txn-row__note"> — {txn.note}</span>}
          {txn.created_at && (
            <div className="txn-row__date">{formatDate(txn.created_at)}</div>
          )}
        </div>
        <TxnAmounts txn={txn} />
      </div>
      {canManage && (
        <div className="txn-row__actions">
          <button
            type="button"
            className="txn-row__action"
            onClick={startEdit}
            disabled={busy || saving}
          >
            ویرایش
          </button>
          <button
            type="button"
            className="txn-row__action txn-row__action--danger"
            onClick={handleDelete}
            disabled={busy || saving}
          >
            حذف
          </button>
        </div>
      )}
      {error && <p className="field__error">{error}</p>}
    </div>
  );
}

function tehranDay(iso) {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Tehran",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(date);
}

function creditDaysLeft(iso) {
  const exp = tehranDay(iso);
  const today = tehranDay(new Date().toISOString());
  if (!exp || !today) return 0;
  const days = Math.round(
    (Date.parse(`${exp}T00:00:00Z`) - Date.parse(`${today}T00:00:00Z`)) / 86400000,
  );
  return Math.max(0, days);
}

function EditUserExpiry({ detail, onSaved, onCancel }) {
  const hasKey = !!detail.registration_key;
  const [creditDays, setCreditDays] = useState(
    hasKey ? String(creditDaysLeft(detail.registration_key.expires_at)) : "",
  );
  const [maxDevices, setMaxDevices] = useState(String(detail.max_devices || 1));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const preview = creditDaysLeftPreview(creditDays);

  async function handleSave(e) {
    e.preventDefault();
    const devices = Number(maxDevices);
    if (!Number.isInteger(devices) || devices < 1 || devices > 20) {
      setError("تعداد دستگاه باید بین ۱ و ۲۰ باشد");
      return;
    }
    if (hasKey) {
      const days = Number(creditDays);
      if (!Number.isInteger(days) || days < 1) {
        setError("اعتبار را به روز وارد کنید، مثلاً ۳۶۵");
        return;
      }
    }
    setSaving(true);
    setError("");
    try {
      await setUserRegistrationExpiry(detail.id, {
        creditDays: hasKey ? creditDays : null,
        maxDevices: devices,
      });
      onSaved();
    } catch (err) {
      setError(err.message || "خطا در ذخیره اعتبار");
    } finally {
      setSaving(false);
    }
  }

  return (
    <form className="adjust-form user-expiry" onSubmit={handleSave}>
      <h3 className="adjust-form__title">اعتبار و دستگاه</h3>
      <p className="user-expiry__who">
        {detail.full_name || "بدون نام"}
        <span> #{detail.user_code}</span>
      </p>
      <p className="user-expiry__note">
        اعتبار به تعداد روز است، مثلاً ۳۶۵. از امروز حساب می‌شود. تعداد دستگاه مجاز هم از همین‌جا عوض می‌شود.
      </p>
      {hasKey ? (
        <label className="field">
          <span className="field__label">اعتبار (روز)</span>
          <input
            type="number"
            className="field__input"
            inputMode="numeric"
            min={1}
            max={3650}
            value={creditDays}
            onChange={(e) => setCreditDays(e.target.value)}
            placeholder="مثلاً ۳۶۵"
          />
          {preview && <span className="user-expiry__until">تا {preview}</span>}
        </label>
      ) : (
        <p className="myorders__empty">کد ثبت‌نامی برای این کاربر نیست. فقط تعداد دستگاه ذخیره می‌شود.</p>
      )}
      <label className="field">
        <span className="field__label">تعداد دستگاه مجاز</span>
        <input
          type="number"
          className="field__input"
          inputMode="numeric"
          min={1}
          max={20}
          value={maxDevices}
          onChange={(e) => setMaxDevices(e.target.value)}
        />
      </label>
      {error && <p className="field__error">{error}</p>}
      <div className="modal-actions">
        <button type="button" className="modal-btn modal-btn--ghost" onClick={onCancel}>انصراف</button>
        <button type="submit" className="modal-btn modal-btn--buy" disabled={saving}>
          {saving ? "در حال ذخیره…" : "ذخیره"}
        </button>
      </div>
    </form>
  );
}

function creditDaysLeftPreview(creditDays) {
  const days = Number(creditDays);
  if (!Number.isInteger(days) || days < 1) return "";
  const today = tehranDay(new Date().toISOString());
  if (!today) return "";
  const end = new Date(`${today}T12:00:00Z`);
  end.setUTCDate(end.getUTCDate() + days);
  return end.toLocaleDateString("fa-IR", { timeZone: "UTC" });
}

function UserDetail({ userId, onClose, onChanged }) {
  const sheetRef = useRef(null);
  const dragRef = useRef(null);
  const draggedRef = useRef(false);
  const [detail, setDetail] = useState(null);
  const [loading, setLoading] = useState(true);
  const [editing, setEditing] = useState(false);
  const [goldChange, setGoldChange] = useState("");
  const [cashChange, setCashChange] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [signaturesOpen, setSignaturesOpen] = useState(false);

  function reload() {
    setLoading(true);
    fetchAdminUserDetail(userId)
      .then(setDetail)
      .catch(console.error)
      .finally(() => setLoading(false));
  }

  useEffect(() => {
    reload();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [userId]);

  useEffect(() => {
    const content = document.querySelector(".admin-shell__content");
    const prevContent = content?.style.overflow ?? "";
    const prevBody = document.body.style.overflow;
    if (content) content.style.overflow = "hidden";
    document.body.style.overflow = "hidden";
    return () => {
      if (content) content.style.overflow = prevContent;
      document.body.style.overflow = prevBody;
    };
  }, []);

  function clearDrag() {
    dragRef.current = null;
    if (sheetRef.current) sheetRef.current.style.transform = "";
  }

  function onHandlePointerDown(e) {
    dragRef.current = { y: e.clientY, pointerId: e.pointerId };
    e.currentTarget.setPointerCapture?.(e.pointerId);
  }

  function onHandlePointerMove(e) {
    const drag = dragRef.current;
    if (!drag || drag.pointerId !== e.pointerId || !sheetRef.current) return;
    const dy = Math.max(0, e.clientY - drag.y);
    sheetRef.current.style.transform = dy ? `translateY(${dy}px)` : "";
  }

  function onHandlePointerUp(e) {
    const drag = dragRef.current;
    if (!drag || drag.pointerId !== e.pointerId) return;
    const dy = Math.max(0, e.clientY - drag.y);
    draggedRef.current = dy > 8;
    clearDrag();
    if (dy > 72) onClose();
  }

  function onHandleClick() {
    if (draggedRef.current) {
      draggedRef.current = false;
      return;
    }
    onClose();
  }

  async function handleAdjust(e) {
    e.preventDefault();
    setError("");
    const g = parseFloat(goldChange) || 0;
    const c = parseFloat(cashChange) || 0;
    if (!g && !c) {
      setError("حداقل یکی از مقادیر طلا یا نقدی را وارد کنید");
      return;
    }
    setBusy(true);
    try {
      await adjustUserBalance(userId, { goldChange: g, cashChange: c, note });
      setGoldChange("");
      setCashChange("");
      setNote("");
      reload();
      onChanged?.();
    } catch (err) {
      setError(err.message || "خطا در ثبت تغییر موجودی");
    } finally {
      setBusy(false);
    }
  }

  async function handleToggleBlock() {
    setBusy(true);
    try {
      await setUserBlocked(userId, !detail.is_blocked);
      reload();
      onChanged?.();
    } catch (err) {
      console.error(err);
    } finally {
      setBusy(false);
    }
  }

  async function handleToggleTradingBan() {
    setBusy(true);
    try {
      await setUserTradingBanned(userId, !detail.is_trading_banned);
      reload();
      onChanged?.();
    } catch (err) {
      console.error(err);
    } finally {
      setBusy(false);
    }
  }

  async function handleRevokeDevice(deviceRowId) {
    if (!window.confirm("این دستگاه از لیست مجاز حذف شود؟")) return;
    setBusy(true);
    setError("");
    try {
      await revokeUserDeviceAdmin(userId, deviceRowId);
      reload();
      onChanged?.();
    } catch (err) {
      setError(err.message || "خطا در حذف دستگاه");
    } finally {
      setBusy(false);
    }
  }

  async function handleDeleteUser() {
    const ok = window.confirm(
      `کاربر «${detail.full_name || detail.phone_number}» و تمام سفارش‌ها/تراکنش‌هایش حذف شوند؟ این عمل برگشت‌ناپذیر است.`
    );
    if (!ok) return;
    setBusy(true);
    setError("");
    try {
      await deleteUserAdmin(userId);
      onChanged?.();
      onClose();
    } catch (err) {
      setError(err.message || "خطا در حذف کاربر");
      setBusy(false);
    }
  }

  return createPortal(
    <>
      <div className="user-detail-dim" onClick={onClose} />
      <div className="user-detail-slot" ref={sheetRef}>
      <div className="user-detail" role="dialog" aria-modal="true">
        <div className="user-detail__top">
          <button
            type="button"
            className="user-detail__handle"
            aria-label="بستن"
            onPointerDown={onHandlePointerDown}
            onPointerMove={onHandlePointerMove}
            onPointerUp={onHandlePointerUp}
            onPointerCancel={clearDrag}
            onClick={onHandleClick}
          />
          <button type="button" className="user-detail__close" onClick={onClose}>بستن</button>
        </div>
        {loading || !detail ? (
          <p className="myorders__empty">در حال بارگذاری…</p>
        ) : editing ? (
          <EditUserExpiry
            detail={detail}
            onSaved={() => { setEditing(false); reload(); onChanged?.(); }}
            onCancel={() => setEditing(false)}
          />
        ) : (
          <>
            <div className="user-detail__header">
              <div>
                <h2 className="user-detail__phone">
                  {detail.full_name || "بدون نام"}
                  <span className="user-detail__code"> #{detail.user_code}</span>
                </h2>
                <span className="user-detail__joined" dir="ltr">{detail.phone_number}</span>
                <br />
                <span className="user-detail__joined">
                  عضویت از {formatDate(detail.created_at)}
                  {detail.is_online && <span className="user-detail__online-dot" title="آنلاین" />}
                </span>
                {detail.referrer && <div className="user-detail__joined">معرف: {detail.referrer}</div>}
              </div>
              <div className="user-detail__actions">
                <button className="user-detail__edit-btn" onClick={() => setEditing(true)}>اعتبار و دستگاه</button>
                <button
                  className={detail.is_trading_banned ? "user-detail__block-btn is-blocked" : "user-detail__block-btn"}
                  onClick={handleToggleTradingBan}
                  disabled={busy}
                >
                  {detail.is_trading_banned ? "رفع ممنوعیت معامله" : "ممنوعیت معامله"}
                </button>
                <button
                  className={detail.is_blocked ? "user-detail__block-btn is-blocked" : "user-detail__block-btn"}
                  onClick={handleToggleBlock}
                  disabled={busy}
                >
                  {detail.is_blocked ? "رفع مسدودیت" : "مسدود کردن"}
                </button>
                <button
                  className="user-detail__delete-btn"
                  onClick={handleDeleteUser}
                  disabled={busy}
                >
                  حذف کاربر
                </button>
              </div>
            </div>

            {detail.role && (
              <div className="user-detail__role-tag">{detail.role.name}</div>
            )}

            <div className="balance-card">
              <div className="balance-card__item">
                <span className="balance-card__label">موجودی طلا</span>
                {(() => {
                  const goldStatus = formatGoldStatus(detail.gold_balance);
                  return (
                    <span className="balance-card__value cash-status">
                      {goldStatus.amount}
                      <span className="balance-card__unit"> گرم ۱۸</span>
                      {goldStatus.label && (
                        <span className={`cash-status__label ${goldStatus.className}`}>{goldStatus.label}</span>
                      )}
                    </span>
                  );
                })()}
              </div>
              <div className="balance-card__divider" />
              <div className="balance-card__item">
                <span className="balance-card__label">وضعیت نقدی</span>
                {(() => {
                  const status = formatCashStatus(detail.cash_balance);
                  return (
                    <span className="balance-card__value cash-status">
                      {status.amount}
                      <span className="balance-card__unit"> تومان</span>
                      <span className={`cash-status__label ${status.className}`}>{status.label}</span>
                    </span>
                  );
                })()}
              </div>
            </div>

            <div className="reg-key-box">
              <h3 className="adjust-form__title">کد ثبت‌نام</h3>
              {detail.registration_key ? (
                <>
                  <div className="reg-key-box__row">
                    <span className="reg-key-box__key">{detail.registration_key.key}</span>
                    <span className={`reg-key-box__status reg-key-box__status--${detail.registration_key.status}`}>
                      {KEY_STATUS_LABEL[detail.registration_key.status]}
                    </span>
                  </div>
                  <span className="reg-key-box__meta">
                    اعتبار: {fa(creditDaysLeft(detail.registration_key.expires_at))} روز — تا {formatDateOnly(detail.registration_key.expires_at)}
                    {detail.registration_key.activated_at &&
                      ` — فعال‌شده: ${formatDateOnly(detail.registration_key.activated_at)}`}
                  </span>
                </>
              ) : (
                <p className="myorders__empty">کدی صادر نشده</p>
              )}
            </div>

            <div className="reg-key-box">
              <h3 className="adjust-form__title">
                دستگاه‌ها ({(detail.devices || []).length} از {detail.max_devices || 1})
              </h3>
              {(detail.devices || []).length === 0 ? (
                <p className="myorders__empty">هنوز دستگاهی فعال نشده</p>
              ) : (
                <div className="device-list">
                  {(detail.devices || []).map((d) => (
                    <div key={d.id} className="device-row">
                      <div className="device-row__info">
                        <span className="device-row__ua">{d.device_info || "دستگاه ناشناس"}</span>
                        <span className="reg-key-box__meta">
                          ثبت: {formatDate(d.created_at)}
                          {d.last_seen_at ? ` — آخرین ورود: ${formatDate(d.last_seen_at)}` : ""}
                        </span>
                      </div>
                      <button
                        type="button"
                        className="user-detail__delete-btn"
                        onClick={() => handleRevokeDevice(d.id)}
                        disabled={busy}
                      >
                        حذف دستگاه
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="reg-key-box">
              <button
                type="button"
                className="sig-report-open-btn"
                onClick={() => setSignaturesOpen(true)}
              >
                <span>امضای دیجیتال ورود کاربر</span>
                <span className="sig-report-open-btn__count">
                  {fa(detail.terms_acceptance_count || 0)} رکورد
                </span>
              </button>
            </div>

            <form className="adjust-form" onSubmit={handleAdjust}>
              <h3 className="adjust-form__title">تنظیم دستی موجودی</h3>
              <div className="adjust-form__row">
                <label className="field">
                  <span className="field__label">تغییر طلا (گرم ۱۸)</span>
                  <FormattedNumberInput
                    value={goldChange}
                    onChange={setGoldChange}
                    className="field__input"
                    placeholder="مثبت یا منفی، مثلاً 1.5 یا -1.5"
                    allowNegative
                  />
                </label>
                <label className="field">
                  <span className="field__label">تغییر نقدی (تومان)</span>
                  <FormattedNumberInput
                    value={cashChange}
                    onChange={setCashChange}
                    className="field__input"
                    placeholder="مثبت یا منفی"
                    allowNegative
                  />
                </label>
              </div>
              <label className="field">
                <span className="field__label">یادداشت</span>
                <input
                  type="text"
                  className="field__input"
                  placeholder="مثلاً: واریز نقدی حضوری"
                  value={note}
                  onChange={(e) => setNote(e.target.value)}
                />
              </label>
              {error && <p className="field__error">{error}</p>}
              <button type="submit" className="modal-btn modal-btn--buy" disabled={busy}>
                {busy ? "در حال ثبت…" : "ثبت تغییر"}
              </button>
            </form>

            <h3 className="adjust-form__title">تاریخچه تراکنش‌ها</h3>
            <p className="txn-list__hint">
              تنظیمات دستی ادمین قابل ویرایش و حذف هستند. تراکنش‌های سفارش و حواله فقط نمایش داده می‌شوند.
            </p>
            {detail.transactions.length === 0 ? (
              <p className="myorders__empty">تراکنشی ثبت نشده</p>
            ) : (
              <div className="txn-list">
                {detail.transactions.map((t) => (
                  <EditableTxnRow
                    key={t.id}
                    userId={userId}
                    txn={t}
                    busy={busy}
                    onChanged={() => {
                      reload();
                      onChanged?.();
                    }}
                  />
                ))}
              </div>
            )}
          </>
        )}
      </div>
      </div>
      {signaturesOpen && detail && (
        <TermsSignaturesReportModal
          userId={userId}
          userLabel={`${detail.full_name || "بدون نام"} — ${detail.phone_number}`}
          onClose={() => setSignaturesOpen(false)}
        />
      )}
    </>,
    document.body,
  );
}

export default function AdminUsersTab() {
  const [users, setUsers] = useState([]);
  const [search, setSearch] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [selectedId, setSelectedId] = useState(null);

  function reload() {
    setLoading(true);
    setError("");
    fetchAdminUsers(search || undefined)
      .then(setUsers)
      .catch((e) => {
        console.error(e);
        setUsers([]);
        setError(e.message || "بارگذاری کاربران با خطا مواجه شد");
      })
      .finally(() => setLoading(false));
  }

  useEffect(() => {
    const t = setTimeout(reload, 300); // debounce search
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [search]);

  return (
    <div>
      <input
        type="text"
        className="field__input admin__search"
        placeholder="جستجو با نام، شماره یا کد کاربر…"
        value={search}
        onChange={(e) => setSearch(e.target.value)}
      />

      {loading ? (
        <p className="myorders__empty">در حال بارگذاری…</p>
      ) : error ? (
        <p className="myorders__empty">{error}</p>
      ) : users.length === 0 ? (
        <p className="myorders__empty">کاربری پیدا نشد.</p>
      ) : (
        <div className="user-grid">
          {users.map((u) => (
            <button
              key={u.id}
              className="user-card"
              onClick={() => setSelectedId(u.id)}
            >
              <div className="user-card__top">
                <span className="user-card__name">
                  {u.is_online && <span className="user-card__online-dot" title="آنلاین" />}
                  {u.full_name || "بدون نام"}
                </span>
                <span className="user-card__code">#{u.user_code}</span>
              </div>
              {u.role && <span className="user-card__role">{u.role.name}</span>}
              <span className="user-card__phone" dir="ltr">{u.phone_number}</span>
              {u.is_blocked && <span className="user-row__blocked-tag">مسدود</span>}
              {u.is_trading_banned && <span className="user-row__blocked-tag">ممنوع‌المعامله</span>}
              {u.referrer && <span className="user-card__role">معرف: {u.referrer}</span>}
              <span className="user-card__role">
                دستگاه: {fa(u.device_count || 0)}/{fa(u.max_devices || 1)}
              </span>
              <div className="user-row__balances">
                <span className={`cash-status ${formatGoldStatus(u.gold_balance).className}`}>
                  {fa(u.gold_balance, { maximumFractionDigits: 3 })} گرم ۱۸
                </span>
                <span className={`cash-status ${formatCashStatus(u.cash_balance).className}`}>
                  {formatCashStatus(u.cash_balance).amount} تومان
                </span>
              </div>
            </button>
          ))}
        </div>
      )}

      {selectedId && (
        <UserDetail
          userId={selectedId}
          onClose={() => setSelectedId(null)}
          onChanged={reload}
        />
      )}
    </div>
  );
}