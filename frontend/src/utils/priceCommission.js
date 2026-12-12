// Mirrors backend/app/gold_conversion.py exactly - keep both in sync
// if the formula ever changes there.
// Market formula: گرم۱۸ = مثقال۱۷ / 4.3318
const MESGHAL17_TO_GRAM18 = 4.3318;
// متفرقه بفروشید: (خرید مشتری کارت اصلی + کارمزد متفرقه) / 4.39
const MOTAFEREGHE_TO_GRAM18 = 4.39;
export const MOTAFEREGHE_ITEM_ID = 900001;
export const NAGHD_KARTKHAN_ITEM_ID = 900002;
// Applied AFTER commission on نقد کارتخوان (see personalizePrice).
export const NAGHD_KARTKHAN_MARKUP_TOMAN = 100_000;

export function mesghal17ToGram18(mesghal17Price) {
  return mesghal17Price / MESGHAL17_TO_GRAM18;
}

export function motaferagheToGram18(mesghal17Price) {
  return mesghal17Price / MOTAFEREGHE_TO_GRAM18;
}

// Applies a user's own commission to a raw مثقال۱۷ price - mirrors
// backend/app/services/orders.py apply_pricing_formula exactly:
//   final_buy  = raw_buy  + commission
//   final_sell = raw_sell - commission
// Used ONLY for display (usePriceFeed) - the actual order is always
// priced authoritatively by the backend at submit time using the same
// formula server-side, this never affects what a user is charged.
export function applyCommission(rawPrice, side, commissionType, commissionValue) {
  if (rawPrice == null) return rawPrice;
  const commission =
    commissionType === "percentage" ? rawPrice * (commissionValue / 100) : commissionValue;
  return side === "buy" ? rawPrice + commission : rawPrice - commission;
}

function commissionAmount(rawPrice, commissionType, commissionValue) {
  if (commissionType === "percentage") return rawPrice * (commissionValue / 100);
  return Number(commissionValue) || 0;
}

export function personalizePrice(
  rawPrice,
  commissionType,
  commissionBuyValue,
  commissionSellValue,
  sourceCommission,
) {
  if (!rawPrice) return rawPrice;
  const buyValue = Number(commissionBuyValue) || 0;
  const sellValue =
    commissionSellValue == null || commissionSellValue === ""
      ? buyValue
      : Number(commissionSellValue) || 0;
  const isCoin = rawPrice.unit === "count";
  const isMotaferaghe =
    rawPrice.pricing_mode === "motaferaghe_sell" ||
    rawPrice.goldbridge_item_id === MOTAFEREGHE_ITEM_ID;
  const isNaghd =
    rawPrice.pricing_mode === "naghd_kartkhan_buy" ||
    rawPrice.goldbridge_item_id === NAGHD_KARTKHAN_ITEM_ID;

  if (isMotaferaghe && !isCoin) {
    // Customer buy of the main card already includes that card's fee.
    // The متفرقه fee is added on top, then the total is divided by 4.39.
    const raw = rawPrice.buy_price ?? rawPrice.sell_price;
    const sourceFee = commissionAmount(
      raw,
      sourceCommission?.type || "fixed",
      sourceCommission?.value || 0,
    );
    const customerBuy = raw + sourceFee;
    const fee = commissionAmount(customerBuy, commissionType, buyValue);
    const mesghal = customerBuy + fee;
    const gram18 = motaferagheToGram18(mesghal);
    return {
      ...rawPrice,
      buy_price: mesghal,
      sell_price: mesghal,
      gram18_buy_price: gram18,
      gram18_sell_price: gram18,
    };
  }

  if (isNaghd && !isCoin) {
    // نقد کارتخوان: (id:1 بخرید + کارمزد) + ۱۰۰٬۰۰۰
    const raw = rawPrice.buy_price ?? rawPrice.sell_price;
    const withCommission = applyCommission(raw, "buy", commissionType, buyValue);
    const mesghal = withCommission + NAGHD_KARTKHAN_MARKUP_TOMAN;
    const gram18 = mesghal17ToGram18(mesghal);
    return {
      ...rawPrice,
      buy_price: mesghal,
      sell_price: mesghal,
      gram18_buy_price: gram18,
      gram18_sell_price: gram18,
    };
  }

  const buy = applyCommission(rawPrice.buy_price, "buy", commissionType, buyValue);
  const sell = applyCommission(rawPrice.sell_price, "sell", commissionType, sellValue);
  return {
    ...rawPrice,
    buy_price: buy,
    sell_price: sell,
    gram18_buy_price: isCoin ? null : mesghal17ToGram18(buy),
    gram18_sell_price: isCoin ? null : mesghal17ToGram18(sell),
  };
}
