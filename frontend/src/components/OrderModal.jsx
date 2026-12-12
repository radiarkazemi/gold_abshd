import { useEffect, useRef, useState } from "react";
import { fetchOrderLimits, fetchMyOrderDetail, retryMyOrder, retryMyOrderAtNewPrice } from "../api";
import {
  localDeadlineMsFromOrder,
  remainingFromOrder,
  DEFAULT_PENDING_SECONDS,
} from "../utils/orderCountdown";
import { CircularCountdown } from "./PendingCountdown";
import FormattedNumberInput from "./FormattedNumberInput";

const SIDE_META = {
  buy: { title: "درخواست خرید", cta: "ثبت و ادامه", accent: "buy" },
  sell: { title: "درخواست فروش", cta: "ثبت و ادامه", accent: "sell" },
};

const STATUS_META = {
  pending: { label: "در انتظار تایید", className: "modal-result__status--pending" },
  accepted: { label: "تایید شد ✓", className: "modal-result__status--accepted" },
  rejected: { label: "رد شد", className: "modal-result__status--rejected" },
  cancelled: { label: "لغو شد", className: "modal-result__status--rejected" },
};

const FALLBACK_MAX_RETRIES = 5;

function toFarsiNumber(n) {
  return Number(n).toLocaleString("en-US", { maximumFractionDigits: 2 });
}

function formatWeight(n) {
  return Number(n).toLocaleString("en-US", { maximumFractionDigits: 3 });
}

/**
 * مبلغ (تومان) min/max tracks وزن × live گرم۱۸ for this card/side so the
 * money floor moves with realtime price (default 1g).
 */
function limitsWithLiveAmounts(limits, card, side) {
  if (!limits || !card) return limits;
  const follow =
    limits.amount_limits_follow_weight ||
    (limits.min_weight != null && Number(limits.min_weight) > 0) ||
    (limits.max_weight != null && Number(limits.max_weight) > 0);
  if (!follow) return limits;
  const rawUnit = side === "sell" ? card.gram18_sell_price : card.gram18_buy_price;
  const unit = Math.round(Number(rawUnit));
  if (!Number.isFinite(unit) || unit <= 0) return limits;
  const next = { ...limits, amount_limits_follow_weight: true };
  if (limits.min_weight != null && Number(limits.min_weight) > 0) {
    next.min_amount = Math.round(Number(limits.min_weight) * unit);
  }
  if (limits.max_weight != null && Number(limits.max_weight) > 0) {
    next.max_amount = Math.round(Number(limits.max_weight) * unit);
  }
  return next;
}

/** iPhone / EU keyboards often insert "," as the decimal separator. */
function normalizeDecimalInput(value) {
  return String(value ?? "")
    .replace(/[۰-۹]/g, (d) => "۰۱۲۳۴۵۶۷۸۹".indexOf(d))
    .replace(/[٠-٩]/g, (d) => "٠١٢٣٤٥٦٧٨٩".indexOf(d))
    .replace(/٫/g, ".")
    .replace(/,/g, ".");
}

export default function OrderModal({ card, side, onClose, onSubmit, submitting, result, error }) {
  const isCoin = card?.unit === "count";
  const modalRef = useRef(null);
  const [amountType, setAmountType] = useState(isCoin ? "count" : "weight");
  const [value, setValue] = useState("");
  const [description, setDescription] = useState("");
  const [limits, setLimits] = useState(null);
  const [localError, setLocalError] = useState("");
  const [liveOrder, setLiveOrder] = useState(null);
  const [confirming, setConfirming] = useState(false);
  const [secondsLeft, setSecondsLeft] = useState(0);
  const [retrying, setRetrying] = useState(false);
  const pollRef = useRef(null);
  const tickRef = useRef(null);
  const localDeadlineRef = useRef(0);
  // Snapshot prices when the modal opens so form/confirm can show a
  // "قیمت تغییر کرد" tag if the live feed moves before submit.
  const baselinePriceRef = useRef(null);
  const meta = SIDE_META[side];
  const effectiveLimits = limitsWithLiveAmounts(limits, card, side);

  if (baselinePriceRef.current == null && card) {
    baselinePriceRef.current = {
      gram18: side === "buy" ? card.gram18_buy_price : card.gram18_sell_price,
      mesghal: side === "buy" ? card.buy_price : card.sell_price,
    };
  }

  function syncCountdownFromOrder(order) {
    if (!order || order.status !== "pending") {
      localDeadlineRef.current = 0;
      setSecondsLeft(0);
      return;
    }
    localDeadlineRef.current = localDeadlineMsFromOrder(order);
    setSecondsLeft(Math.max(0, Math.ceil((localDeadlineRef.current - Date.now()) / 1000)));
  }

  useEffect(() => {
    let cancelled = false;
    function loadLimits() {
      fetchOrderLimits()
        .then((data) => {
          if (!cancelled) setLimits(data);
        })
        .catch(() => {});
    }
    loadLimits();
    // Keep تومان caps in sync when the role derives them from weight × live gold.
    const poll = setInterval(loadLimits, 8000);
    return () => {
      cancelled = true;
      clearInterval(poll);
    };
  }, []);

  useEffect(() => {
    const sheet = modalRef.current;
    const backdrop = sheet?.parentElement;
    if (!sheet || !backdrop) return;

    function syncViewport() {
      const vv = window.visualViewport;
      const height = vv?.height ?? window.innerHeight;
      const offsetTop = vv?.offsetTop ?? 0;
      // Pin the overlay to the *visible* viewport so the Android/iOS
      // keyboard doesn't cover the sheet (layout viewport stays full-
      // screen while visualViewport shrinks).
      backdrop.style.setProperty("--vv-top", `${offsetTop}px`);
      backdrop.style.setProperty("--vv-height", `${height}px`);
      sheet.style.setProperty("--modal-viewport-height", `${height}px`);
      backdrop.classList.toggle("is-keyboard-open", height < window.innerHeight - 80);
    }

    function keepFocusedFieldVisible(event) {
      const target = event.target;
      if (!(target instanceof HTMLElement)) return;
      if (target.tagName !== "INPUT" && target.tagName !== "TEXTAREA") return;
      // Wait for keyboard + visualViewport resize, then scroll.
      window.setTimeout(() => {
        syncViewport();
        target.scrollIntoView({ block: "center", inline: "nearest", behavior: "smooth" });
      }, 120);
    }

    syncViewport();
    window.visualViewport?.addEventListener("resize", syncViewport);
    window.visualViewport?.addEventListener("scroll", syncViewport);
    window.addEventListener("resize", syncViewport);
    sheet.addEventListener("focusin", keepFocusedFieldVisible);
    return () => {
      window.visualViewport?.removeEventListener("resize", syncViewport);
      window.visualViewport?.removeEventListener("scroll", syncViewport);
      window.removeEventListener("resize", syncViewport);
      sheet.removeEventListener("focusin", keepFocusedFieldVisible);
    };
  }, []);

  useEffect(() => {
    if (!result) return;
    setLiveOrder(result);
    syncCountdownFromOrder(result);

    function poll() {
      fetchMyOrderDetail(result.id)
        .then((updated) => {
          setLiveOrder(updated);
          if (updated.status === "pending") {
            syncCountdownFromOrder(updated);
          } else {
            clearInterval(pollRef.current);
            setSecondsLeft(0);
          }
        })
        .catch(() => {});
    }

    pollRef.current = setInterval(poll, 3000);
    return () => clearInterval(pollRef.current);
  }, [result]);

  useEffect(() => {
    if (!result || liveOrder?.status !== "pending") {
      clearInterval(tickRef.current);
      return;
    }
    // Keep secondsLeft in sync for retry UI; circular countdown has its own tick.
    tickRef.current = setInterval(() => {
      const left = Math.max(0, Math.ceil((localDeadlineRef.current - Date.now()) / 1000));
      setSecondsLeft(left);
    }, 250);
    return () => clearInterval(tickRef.current);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [result, liveOrder?.status, liveOrder?.pending_deadline_at, liveOrder?.retry_count]);

  async function handleRetry() {
    if (!result || retrying) return;
    setRetrying(true);
    setLocalError("");
    try {
      const updated = await retryMyOrder(result.id);
      setLiveOrder(updated);
      syncCountdownFromOrder(updated);
    } catch (e) {
      setLocalError(e.message || "تلاش دوباره با خطا مواجه شد");
      fetchMyOrderDetail(result.id).then((updated) => {
        setLiveOrder(updated);
        syncCountdownFromOrder(updated);
      }).catch(() => {});
    } finally {
      setRetrying(false);
    }
  }

  async function handleRetryNewPrice() {
    if (!result || retrying) return;
    setRetrying(true);
    setLocalError("");
    try {
      const updated = await retryMyOrderAtNewPrice(result.id);
      setLiveOrder(updated);
      syncCountdownFromOrder(updated);
      clearInterval(pollRef.current);
      pollRef.current = setInterval(() => {
        fetchMyOrderDetail(result.id)
          .then((next) => {
            setLiveOrder(next);
            if (next.status === "pending") syncCountdownFromOrder(next);
            else {
              clearInterval(pollRef.current);
              setSecondsLeft(0);
            }
          })
          .catch(() => {});
      }, 3000);
    } catch (e) {
      setLocalError(e.message || "ارسال با مظنه جدید با خطا مواجه شد");
    } finally {
      setRetrying(false);
    }
  }

  function unitPrice() {
    return side === "buy" ? card?.gram18_buy_price : card?.gram18_sell_price;
  }

  // Card prices already include this user's commission (see usePriceFeed).
  function finalSidePrice() {
    return side === "buy" ? card?.buy_price : card?.sell_price;
  }

  function submitFinalPrice() {
    if (!liveOrder) return null;
    if (!isCoin && gram18OnlyDisplay) return liveOrder.price_at_submit;
    return liveOrder.mesghal17_price_at_submit;
  }

  function currentFinalPrice() {
    if (!isCoin && gram18OnlyDisplay) return unitPrice();
    return finalSidePrice();
  }

  function computedTotal() {
    const numeric = parseFloat(value);
    if (!numeric || numeric <= 0) return null;

    if (isCoin) {
      const p = finalSidePrice();
      if (!p) return null;
      return { label: "مبلغ کل", value: `${toFarsiNumber(Math.round(numeric * p))} تومان` };
    }

    const up = unitPrice();
    if (!up) return null;
    if (amountType === "weight") {
      return { label: "مبلغ کل", value: `${toFarsiNumber(Math.round(numeric * up))} تومان` };
    }
    return { label: "وزن کل", value: `${formatWeight(numeric / up)} گرم ۱۸` };
  }

  function validate() {
    setLocalError("");
    const numeric = parseFloat(value);
    if (!numeric || numeric <= 0) {
      setLocalError("مقدار وارد شده معتبر نیست");
      return null;
    }

    if (isCoin) {
      if (!Number.isInteger(numeric)) {
        setLocalError("تعداد باید عددی صحیح باشد");
        return null;
      }
      if (numeric > 50) {
        setLocalError("حداکثر تعداد سفارش سکه ۵۰ عدد است");
        return null;
      }
      return numeric;
    }

    if (effectiveLimits) {
      if (amountType === "weight") {
        if (numeric < effectiveLimits.min_weight) {
          setLocalError(`حداقل مقدار سفارش ${toFarsiNumber(effectiveLimits.min_weight)} گرم ۱۸ است`);
          return null;
        }
        if (numeric > effectiveLimits.max_weight) {
          setLocalError(`حداکثر مقدار سفارش ${toFarsiNumber(effectiveLimits.max_weight)} گرم ۱۸ است`);
          return null;
        }
      } else {
        if (effectiveLimits.min_amount && numeric < effectiveLimits.min_amount) {
          setLocalError(`حداقل مبلغ سفارش ${toFarsiNumber(effectiveLimits.min_amount)} تومان است`);
          return null;
        }
        if (effectiveLimits.max_amount && numeric > effectiveLimits.max_amount) {
          setLocalError(`حداکثر مبلغ سفارش ${toFarsiNumber(effectiveLimits.max_amount)} تومان است`);
          return null;
        }
      }
    }
    return numeric;
  }

  function handleFormSubmit(e) {
    e.preventDefault();
    const numeric = validate();
    if (numeric == null) return;
    setConfirming(true);
  }

  function handleConfirm() {
    onSubmit({ side, amountType, value: parseFloat(value), description });
  }

  const shownError = localError || error;
  const total = computedTotal();
  const effectiveLabelMode = card?.price_label_mode || limits?.price_label_mode || "mesghal_and_gram18";
  const gram18OnlyDisplay = !isCoin && effectiveLabelMode === "gram18_only";
  const retryCount = liveOrder?.retry_count ?? 0;
  const maxRetries = liveOrder?.max_retries ?? FALLBACK_MAX_RETRIES;
  const rejectedForPriceChange =
    liveOrder?.status === "rejected" && liveOrder?.reject_reason === "price_change";
  const showRejectedPriceChange =
    rejectedForPriceChange &&
    submitFinalPrice() != null &&
    currentFinalPrice() != null;
  const statusMeta = rejectedForPriceChange
    ? { label: "رد شد", className: "modal-result__status--rejected" }
    : liveOrder
      ? STATUS_META[liveOrder.status]
      : STATUS_META.pending;

  // Lock from the moment submit succeeds (or while the request is in
  // flight) until the pending deadline actually passes. Do NOT key the
  // lock off `secondsLeft` state — it starts at 0 and only updates after
  // an effect, which let users dismiss before the timer UI appeared
  // while the order was already pending for admin.
  const activeOrder = liveOrder || result;
  const pendingRemaining = remainingFromOrder(activeOrder);
  const heldForBot = Boolean(activeOrder?.status === "pending" && activeOrder?.bot_include);
  const pendingWindowOpen = Boolean(activeOrder?.status === "pending" && pendingRemaining > 0);
  const waitingLocked = Boolean(submitting || pendingWindowOpen);

  function requestClose() {
    if (waitingLocked) return;
    onClose();
  }

  // Form + confirm only: compare live feed to the price when the modal opened.
  // Timer/waiting card intentionally does NOT show this tag.
  const liveDisplayPrice = !isCoin && gram18OnlyDisplay ? unitPrice() : finalSidePrice();
  const baselineDisplayPrice =
    !isCoin && gram18OnlyDisplay
      ? baselinePriceRef.current?.gram18
      : baselinePriceRef.current?.mesghal;
  const formPriceChanged =
    !result &&
    baselineDisplayPrice != null &&
    liveDisplayPrice != null &&
    Math.round(Number(baselineDisplayPrice)) !== Math.round(Number(liveDisplayPrice));

  // Pending timer expired unanswered: offer retry-at-new-price when market moved.
  // Require a known deadline so we don't flash the expired UI before countdown seeds.
  const pendingExpiredUnanswered =
    Boolean(result) &&
    activeOrder?.status === "pending" &&
    activeOrder?.pending_deadline_at &&
    pendingRemaining <= 0 &&
    !heldForBot;
  const pendingExpiredPriceChanged =
    pendingExpiredUnanswered &&
    submitFinalPrice() != null &&
    currentFinalPrice() != null &&
    Math.round(Number(submitFinalPrice())) !== Math.round(Number(currentFinalPrice()));

  const priceChangeTag = formPriceChanged ? (
    <p className="modal-result__price-change">
      {!isCoin && gram18OnlyDisplay ? (
        <>
          مظنه از {toFarsiNumber(Math.round(baselineDisplayPrice))} به{" "}
          {toFarsiNumber(Math.round(liveDisplayPrice))} تومان (گرم ۱۸) تغییر کرده
        </>
      ) : (
        <>
          مظنه از {toFarsiNumber(Math.round(baselineDisplayPrice))} به{" "}
          {toFarsiNumber(Math.round(liveDisplayPrice))} تومان تغییر کرده
        </>
      )}
    </p>
  ) : null;

  return (
    <div
      className={`modal-backdrop${waitingLocked ? " modal-backdrop--locked" : ""}`}
      onClick={requestClose}
    >
      <div
        ref={modalRef}
        className={`modal-sheet modal-sheet--${meta.accent}`}
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-modal="true"
      >
        <div className="modal-sheet__handle" />
        <h2 className="modal-sheet__title">{meta.title}{card?.name ? ` — ${card.name}` : ""}</h2>

        {result ? (
          <div className="modal-result">
            <p className="modal-result__text">
              درخواست شما ثبت شد و برای بررسی ارسال گردید.
            </p>
            <p className={`modal-result__status ${statusMeta.className}`}>
              {statusMeta.label}
            </p>

            {activeOrder?.status === "pending" && (
              <div className="modal-result__timer">
                {pendingWindowOpen ? (
                  <CircularCountdown
                    order={activeOrder}
                    totalSeconds={limits?.pending_seconds || DEFAULT_PENDING_SECONDS}
                  />
                ) : pendingExpiredUnanswered ? (
                  pendingExpiredPriceChanged ? (
                  <div className="modal-result__price-reject">
                    <p className="modal-result__reject-reason">پاسخی دریافت نشد — مظنه تغییر کرده</p>
                    <p className="modal-result__price-change">
                      {gram18OnlyDisplay && !isCoin ? (
                        <>
                          مظنه از {toFarsiNumber(Math.round(submitFinalPrice()))} به{" "}
                          {toFarsiNumber(Math.round(currentFinalPrice()))} تومان (گرم ۱۸) تغییر کرده
                        </>
                      ) : (
                        <>
                          مظنه از {toFarsiNumber(Math.round(submitFinalPrice()))} به{" "}
                          {toFarsiNumber(Math.round(currentFinalPrice()))} تومان تغییر کرده
                        </>
                      )}
                    </p>
                    {retryCount < maxRetries ? (
                      <button
                        type="button"
                        className="modal-btn modal-btn--primary"
                        onClick={handleRetryNewPrice}
                        disabled={retrying}
                      >
                        {retrying ? "در حال ارسال…" : "تلاش با مظنه جدید"}
                      </button>
                    ) : (
                      <p className="modal-result__hint">
                        بررسی این درخواست بیش از حد معمول طول کشیده. لطفا با پشتیبانی تماس بگیرید.
                      </p>
                    )}
                  </div>
                  ) : retryCount < maxRetries ? (
                  <button
                    type="button"
                    className="modal-btn modal-btn--ghost"
                    onClick={handleRetry}
                    disabled={retrying}
                  >
                    {retrying ? "در حال ارسال…" : `تلاش دوباره (${retryCount}/${maxRetries})`}
                  </button>
                  ) : (
                  <p className="modal-result__hint">
                    بررسی این درخواست بیش از حد معمول طول کشیده. لطفا با پشتیبانی تماس بگیرید.
                  </p>
                  )
                ) : null}
              </div>
            )}

            {rejectedForPriceChange && (
              <div className="modal-result__price-reject">
                <p className="modal-result__reject-reason">رد به دلیل تغییر مظنه</p>
                {showRejectedPriceChange && (
                  <p className="modal-result__price-change">
                    {gram18OnlyDisplay && !isCoin ? (
                      <>
                        مظنه از {toFarsiNumber(Math.round(submitFinalPrice()))} به{" "}
                        {toFarsiNumber(Math.round(currentFinalPrice()))} تومان (گرم ۱۸) تغییر کرده
                      </>
                    ) : (
                      <>
                        مظنه از {toFarsiNumber(Math.round(submitFinalPrice()))} به{" "}
                        {toFarsiNumber(Math.round(currentFinalPrice()))} تومان تغییر کرده
                      </>
                    )}
                  </p>
                )}
                <button
                  type="button"
                  className="modal-btn modal-btn--primary"
                  onClick={handleRetryNewPrice}
                  disabled={retrying}
                >
                  {retrying ? "در حال ارسال…" : "تلاش با مظنه جدید"}
                </button>
              </div>
            )}

            <p className="modal-result__hint">
              در صورت پرداخت با حواله بانکی، می‌توانید فیش واریز را از صفحه
              «سفارش‌های من» ضمیمه کنید.
            </p>
            {shownError && <p className="field__error">{shownError}</p>}
            {!waitingLocked && (
              <button type="button" className="modal-btn modal-btn--ghost" onClick={requestClose}>
                بستن
              </button>
            )}
          </div>
        ) : confirming ? (
          <div className="modal-confirm">
            <p className="modal-confirm__text">لطفا اطلاعات سفارش را بررسی و تایید کنید:</p>
            {priceChangeTag}
            <div className="modal-confirm__row">
              <span>{isCoin ? "قیمت (هر عدد)" : gram18OnlyDisplay ? "قیمت (گرم ۱۸)" : "قیمت (مثقال ۱۷)"}</span>
              <span>
                {finalSidePrice()
                  ? toFarsiNumber(
                      Math.round(
                        !isCoin && gram18OnlyDisplay ? unitPrice() : finalSidePrice()
                      )
                    )
                  : "—"}{" "}
                تومان
              </span>
            </div>
            <div className="modal-confirm__row">
              <span>{isCoin ? "تعداد" : amountType === "weight" ? "وزن" : "مبلغ"}</span>
              <span>
                {isCoin
                  ? `${toFarsiNumber(value)} عدد`
                  : `${amountType === "weight" ? formatWeight(value) : toFarsiNumber(value)} ${amountType === "weight" ? "گرم ۱۸" : "تومان"}`}
              </span>
            </div>
            {total && (
              <div className="modal-confirm__row modal-confirm__row--total">
                <span>{total.label}</span>
                <span>{total.value}</span>
              </div>
            )}
            {shownError && <p className="field__error">{shownError}</p>}
            <div className="modal-actions">
              <button type="button" className="modal-btn modal-btn--ghost" onClick={() => setConfirming(false)} disabled={submitting}>
                بازگشت
              </button>
              <button
                type="button"
                className={`modal-btn modal-btn--${meta.accent}`}
                onClick={handleConfirm}
                disabled={submitting}
              >
                {submitting ? "در حال ارسال…" : "تایید و ارسال"}
              </button>
            </div>
          </div>
        ) : (
          <form onSubmit={handleFormSubmit}>
            {priceChangeTag}
            {!isCoin && (
              <div className="segmented">
                <button
                  type="button"
                  className={amountType === "weight" ? "segmented__opt is-active" : "segmented__opt"}
                  onClick={() => setAmountType("weight")}
                >
                  وزن
                </button>
                <button
                  type="button"
                  className={amountType === "amount" ? "segmented__opt is-active" : "segmented__opt"}
                  onClick={() => setAmountType("amount")}
                >
                  مبلغ
                </button>
              </div>
            )}

            <label className="field">
              <span className="field__label">
                <span className="field__icon">{isCoin ? "🔢" : amountType === "weight" ? "⚖️" : "💰"}</span>
                {isCoin ? "تعداد" : amountType === "weight" ? "وزن (گرم ۱۸)" : "مبلغ (تومان)"}
              </span>
              {isCoin ? (
                <input
                  type="text"
                  inputMode="numeric"
                  autoFocus
                  required
                  value={value}
                  onChange={(e) => setValue(normalizeDecimalInput(e.target.value).replace(/[^\d.]/g, "").replace(/\./g, ""))}
                  placeholder="مثلاً ۱"
                  className="field__input"
                  dir="ltr"
                />
              ) : amountType === "amount" ? (
                <FormattedNumberInput
                  value={value}
                  onChange={setValue}
                  className="field__input"
                  placeholder="مثلاً ۵,۰۰۰,۰۰۰"
                  autoFocus
                  required
                />
              ) : (
                <input
                  type="text"
                  inputMode="decimal"
                  autoFocus
                  required
                  value={value}
                  onChange={(e) => {
                    // iPhone often inserts "," as decimal — normalize to "."
                    let next = normalizeDecimalInput(e.target.value);
                    next = next.replace(/[^\d.]/g, "");
                    const parts = next.split(".");
                    if (parts.length > 2) next = `${parts[0]}.${parts.slice(1).join("")}`;
                    setValue(next);
                  }}
                  placeholder="مثلاً ۲.۵"
                  className="field__input"
                  dir="ltr"
                />
              )}
              {!isCoin && effectiveLimits && amountType === "weight" && (
                <span className="field__hint">
                  حداقل: {toFarsiNumber(effectiveLimits.min_weight)} گرم ۱۸ &nbsp;·&nbsp; حداکثر:{" "}
                  {toFarsiNumber(effectiveLimits.max_weight)} گرم ۱۸
                </span>
              )}
              {!isCoin && effectiveLimits && amountType === "amount" && (effectiveLimits.min_amount > 0 || effectiveLimits.max_amount > 0) && (
                <span className="field__hint">
                  {effectiveLimits.min_amount > 0 && <>حداقل: {toFarsiNumber(effectiveLimits.min_amount)} تومان</>}
                  {effectiveLimits.min_amount > 0 && effectiveLimits.max_amount > 0 && <>&nbsp;·&nbsp;</>}
                  {effectiveLimits.max_amount > 0 && <>حداکثر: {toFarsiNumber(effectiveLimits.max_amount)} تومان</>}
                </span>
              )}
              {isCoin && <span className="field__hint">حداکثر ۵۰ عدد در هر سفارش</span>}
            </label>

            {total && (
              <div className="field__computed">
                <span>{total.label}</span>
                <span>{total.value}</span>
              </div>
            )}

            {shownError && <p className="field__error">{shownError}</p>}

            <div className="modal-actions">
              <button type="button" className="modal-btn modal-btn--ghost" onClick={requestClose}>
                انصراف
              </button>
              <button
                type="submit"
                className={`modal-btn modal-btn--${meta.accent}`}
              >
                {meta.cta}
              </button>
            </div>

            <label className="field field--notes">
              <span className="field__label"><span className="field__icon">📝</span>توضیحات</span>
              <textarea
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="توضیح اختیاری برای این درخواست"
                className="field__textarea"
                rows={2}
              />
            </label>
          </form>
        )}
      </div>
    </div>
  );
}
