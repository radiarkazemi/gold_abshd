import { useEffect, useState, useCallback } from "react";
import { formatTehranTime } from "../utils/tehranTime";
import { fetchOrders, fetchOrderCount, decideOrder, fetchAdminUsers, fetchTradingStatus, updateTradingStatus, fetchOrderLimits, updateOrderLimits, fetchPrice } from "../api";
import { orderGoldWeight, orderTotalMoney } from "../utils/orderCalc";
import PendingCountdown from "../components/PendingCountdown";
import { orderPriceChangeLabel } from "../utils/orderPriceChange";
import { lacksShopBalance, shopBalanceParts } from "../utils/accountBalance";

const SIDE_LABEL = { buy: "خرید مشتری از ما", sell: "فروش مشتری به ما" };

function fa(n, opts) {
  return Number(n).toLocaleString("fa-IR", opts);
}

function formatValue(order) {
  const unit = order.amount_type === "weight" ? "گرم ۱۸" : "تومان";
  return `${fa(order.value)} ${unit}`;
}

function formatTime(iso) {
  return formatTehranTime(iso);
}


export default function AdminDashboardTab({ onGoToOrders, refreshSignal }) {
  const [pending, setPending] = useState([]);
  const [tradingOnline, setTradingOnline] = useState(true);
  const [statusBusy, setStatusBusy] = useState(false);
  const [liveCards, setLiveCards] = useState([]);

  async function handleStatusToggle(online) {
    setStatusBusy(true);
    try {
      const res = await updateTradingStatus(online);
      setTradingOnline(res.is_online);
    } catch (e) {
      alert("خطا در تغییر وضعیت");
    } finally {
      setStatusBusy(false);
    }
  }
  const [acceptedCount, setAcceptedCount] = useState(0);
  const [users, setUsers] = useState([]);
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState(null);
  const [limits, setLimits] = useState(null);
  const [limitsDraft, setLimitsDraft] = useState(null);
  const [limitsBusy, setLimitsBusy] = useState(false);

  function loadLimits() {
    fetchOrderLimits().then((l) => { setLimits(l); setLimitsDraft(l); }).catch(() => {});
  }

  async function handleSaveLimits() {
    setLimitsBusy(true);
    try {
      const pendingSeconds = Math.round(Number(limitsDraft.pending_seconds));
      if (!Number.isFinite(pendingSeconds) || pendingSeconds < 15 || pendingSeconds > 1800) {
        alert("مدت شمارش باید بین ۱۵ و ۱۸۰۰ ثانیه باشد");
        setLimitsBusy(false);
        return;
      }
      const updated = await updateOrderLimits({
        min_weight: parseFloat(limitsDraft.min_weight) || 0,
        max_weight: parseFloat(limitsDraft.max_weight) || 0,
        min_amount: parseFloat(limitsDraft.min_amount) || 0,
        max_amount: parseFloat(limitsDraft.max_amount) || 0,
        pending_seconds: pendingSeconds,
      });
      setLimits(updated);
      setLimitsDraft(updated);
    } catch (e) {
      alert("ذخیره محدودیت‌ها با خطا مواجه شد");
    } finally {
      setLimitsBusy(false);
    }
  }

  function reload() {
    Promise.all([
      fetchOrders("pending"),
      fetchOrderCount("accepted"),
      fetchAdminUsers(),
    ])
      .then(([p, acceptedTotal, u]) => {
        setPending(p);
        setAcceptedCount(acceptedTotal);
        setUsers(u);
      })
      .catch(console.error)
      .finally(() => setLoading(false));
    fetchTradingStatus().then((s) => setTradingOnline(s.is_online)).catch(() => {});
  }

  const handlePendingExpire = useCallback((orderId) => {
    setPending((list) => list.filter((o) => o.id !== orderId));
  }, []);

  useEffect(() => {
    reload();
    loadLimits();
    // fallback in case the websocket ever disconnects without reconnecting
    const interval = setInterval(reload, 8000);
    return () => clearInterval(interval);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    function loadPrices() {
      fetchPrice()
        .then((payload) => setLiveCards(payload.cards || []))
        .catch(() => {});
    }
    loadPrices();
    const interval = setInterval(loadPrices, 2000);
    return () => clearInterval(interval);
  }, []);

  // Also refresh the instant the parent's admin websocket sees any
  // new_order/order_updated event - this is what makes it feel instant
  // instead of waiting for the next poll tick.
  useEffect(() => {
    if (refreshSignal !== undefined) reload();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [refreshSignal]);

  async function handleDecision(orderId, status) {
    setBusyId(orderId);
    try {
      await decideOrder(orderId, status);
      reload();
    } catch (e) {
      alert("عملیات با خطا مواجه شد.");
    } finally {
      setBusyId(null);
    }
  }

  const blockedCount = users.filter((u) => u.is_blocked).length;

  const kpis = [
    { label: "سفارش‌های در انتظار", value: pending.length, color: "var(--gold-bright)" },
    { label: "سفارش‌های تایید شده", value: acceptedCount, color: "var(--buy-bright)" },
    { label: "تعداد کاربران", value: users.length, color: "var(--text)" },
    { label: "کاربران مسدود", value: blockedCount, color: "var(--sell-bright)" },
  ];

  const pendingBuy = pending.filter((o) => o.side === "buy");
  const pendingSell = pending.filter((o) => o.side === "sell");

  function renderPendingCard(order) {
    const priceMove = orderPriceChangeLabel(order, liveCards);
    const remain = shopBalanceParts(order);
    return (
      <div key={order.id} className={`order-card order-card--${order.side}`}>
        <div className="order-card__top">
          <span className={`order-card__badge order-card__badge--${order.side}`}>
            {SIDE_LABEL[order.side]}
          </span>
          {order.is_manual && <span className="manual-order-tag">دستی</span>}
          {lacksShopBalance(order) && (
            <span className="order-balance-tag">تراز منفی</span>
          )}
          {priceMove && <span className="order-price-changed-tag">قیمت تغییر کرد</span>}
          <div className="order-card__top-meta">
            <PendingCountdown order={order} onExpire={handlePendingExpire} />
            <span className="order-card__time">{formatTime(order.created_at)}</span>
          </div>
        </div>
        <div className="order-card__body">
          <div className="order-card__row">
            <span className="order-card__label">مشتری</span>
            <span className="order-card__value">
              {order.customer_name || "بدون نام"} #{order.customer_code}
            </span>
          </div>
          {remain && (
            <div className="order-card__row">
              <span className="order-card__label">مانده</span>
              <span className="order-card__value order-balance-figures">
                <span className={remain.gold < 0 ? "is-neg" : ""}>
                  {fa(remain.gold, { maximumFractionDigits: 3 })} گرم۱۸
                </span>
                <span className={remain.cash < 0 ? "is-neg" : ""}>
                  {fa(Math.round(remain.cash))} ت
                </span>
              </span>
            </div>
          )}
          <div className="order-card__row">
            <span className="order-card__label">وزن طلا</span>
            <span className="order-card__value">{fa(orderGoldWeight(order), { maximumFractionDigits: 3 })} گرم۱۸</span>
          </div>
          <div className="order-card__row">
            <span className="order-card__label">مبلغ کل</span>
            <span className="order-card__value">{fa(Math.round(orderTotalMoney(order)))} تومان</span>
          </div>
          <div className="order-card__row">
            <span className="order-card__label">قیمت (مثقال ۱۷)</span>
            <span className="order-card__value">
              {order.mesghal17_price_at_submit ? fa(Math.round(order.mesghal17_price_at_submit)) : "—"} تومان
            </span>
          </div>
          {priceMove && (
            <div className="order-card__row order-card__row--price-change">
              <span className="order-card__label">مظنه فعلی</span>
              <span className="order-card__value">
                از {fa(priceMove.from)} به {fa(priceMove.to)} تومان
              </span>
            </div>
          )}
          {(order.retry_count || 0) > 0 && (
            <div className="order-card__row">
              <span className="order-card__label">تلاش مجدد</span>
              <span className="order-card__value">{fa(order.retry_count)}</span>
            </div>
          )}
        </div>
        <div className="order-card__actions">
          <button
            className="order-btn order-btn--accept"
            disabled={busyId === order.id}
            onClick={() => handleDecision(order.id, "accepted")}
          >
            تایید
          </button>
          <button
            className="order-btn order-btn--reject"
            disabled={busyId === order.id}
            onClick={() => handleDecision(order.id, "rejected")}
          >
            رد
          </button>
          <div className="order-price-actions">
            <button
              className="order-btn order-btn--reject-price"
              disabled={busyId === order.id}
              onClick={() => handleDecision(order.id, "rejected_price_change")}
            >
              رد به دلیل تغییر مظنه
            </button>
          </div>
        </div>
      </div>
    );
  }

  if (loading) return <p className="myorders__empty">در حال بارگذاری…</p>;

  return (
    <div className="dashboard">
      <div className={`trading-status-box ${tradingOnline ? "is-online" : "is-offline"}`}>
        <div>
          <span className="trading-status-box__label">وضعیت معاملات</span>
          <span className="trading-status-box__value">
            {tradingOnline ? "مدیر آنلاین — سفارش‌ها فعال است" : "مدیر آفلاین — ثبت سفارش غیرفعال است"}
          </span>
        </div>
        <div className="trading-status-box__radios">
          <label className="trading-status-box__radio">
            <input
              type="radio"
              name="trading-status"
              checked={tradingOnline}
              disabled={statusBusy}
              onChange={() => handleStatusToggle(true)}
            />
            مدیر آنلاین
          </label>
          <label className="trading-status-box__radio">
            <input
              type="radio"
              name="trading-status"
              checked={!tradingOnline}
              disabled={statusBusy}
              onChange={() => handleStatusToggle(false)}
            />
            مدیر آفلاین
          </label>
        </div>
      </div>

      <div className="dashboard__kpi-grid">
        {kpis.map((k) => (
          <div className="dashboard__kpi-card" key={k.label}>
            <span className="dashboard__kpi-label">{k.label}</span>
            <span className="dashboard__kpi-value" style={{ color: k.color }}>{fa(k.value)}</span>
          </div>
        ))}
      </div>

      {limitsDraft && (
        <div className="order-limits-box">
          <h3 className="dashboard__section-title">محدودیت سفارش و مدت شمارش</h3>
          <div className="order-limits-box__grid">
            <label className="order-limits-box__field">
              <span>حداقل وزن (گرم ۱۸)</span>
              <input type="number" value={limitsDraft.min_weight}
                onChange={(e) => setLimitsDraft({ ...limitsDraft, min_weight: e.target.value })} />
            </label>
            <label className="order-limits-box__field">
              <span>حداکثر وزن (گرم ۱۸)</span>
              <input type="number" value={limitsDraft.max_weight}
                onChange={(e) => setLimitsDraft({ ...limitsDraft, max_weight: e.target.value })} />
            </label>
            <label className="order-limits-box__field">
              <span>حداقل مبلغ (تومان — اگر وزن حداقل دارید، مبلغ با قیمت لحظه‌ای × وزن به‌روز می‌شود)</span>
              <input type="number" value={limitsDraft.min_amount}
                onChange={(e) => setLimitsDraft({ ...limitsDraft, min_amount: e.target.value })} />
            </label>
            <label className="order-limits-box__field">
              <span>حداکثر مبلغ (تومان، ۰ = بدون سقف)</span>
              <input type="number" value={limitsDraft.max_amount}
                onChange={(e) => setLimitsDraft({ ...limitsDraft, max_amount: e.target.value })} />
            </label>
            <label className="order-limits-box__field">
              <span>مدت شمارش سفارش (ثانیه، پیش‌فرض ۱۲۰)</span>
              <input type="number" min="15" max="1800" value={limitsDraft.pending_seconds ?? 120}
                onChange={(e) => setLimitsDraft({ ...limitsDraft, pending_seconds: e.target.value })} />
            </label>
          </div>
          <p className="order-limits-box__note">
            با تمام شدن این زمان، سفارش از میز کارشناس و از ربات خارج می‌شود.
          </p>
          <button className="order-limits-box__save" disabled={limitsBusy} onClick={handleSaveLimits}>
            {limitsBusy ? "در حال ذخیره…" : "ذخیره محدودیت‌ها"}
          </button>
        </div>
      )}

      <div>
        <div className="dashboard__section-head">
          <h3 className="dashboard__section-title">سفارش‌های در انتظار بررسی</h3>
          <button className="dashboard__see-all" onClick={onGoToOrders}>مشاهده همه سفارش‌ها ‹</button>
        </div>

        {pending.length === 0 ? (
          <p className="myorders__empty" style={{ background: "var(--surface)", border: "1px solid var(--hairline)", borderRadius: 12 }}>
            سفارش در انتظاری وجود ندارد.
          </p>
        ) : (
          <div className="dashboard__pending-columns">
            <div className="dashboard__pending-column">
              <h4 className="dashboard__pending-column-title dashboard__pending-column-title--buy">
                خرید مشتری از ما ({fa(pendingBuy.length)})
              </h4>
              {pendingBuy.length === 0 ? (
                <p className="myorders__empty myorders__empty--compact">موردی نیست</p>
              ) : (
                <div className="dashboard__pending-list">
                  {pendingBuy.slice(0, 3).map(renderPendingCard)}
                </div>
              )}
            </div>
            <div className="dashboard__pending-column">
              <h4 className="dashboard__pending-column-title dashboard__pending-column-title--sell">
                فروش مشتری به ما ({fa(pendingSell.length)})
              </h4>
              {pendingSell.length === 0 ? (
                <p className="myorders__empty myorders__empty--compact">موردی نیست</p>
              ) : (
                <div className="dashboard__pending-list">
                  {pendingSell.slice(0, 3).map(renderPendingCard)}
                </div>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}