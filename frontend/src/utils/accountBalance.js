/** True when the account has no positive money and no positive gold weight. */
export function lacksShopBalance(order) {
  if (!order) return false;
  if (order.customer_gold_balance == null && order.customer_cash_balance == null) return false;
  return !isPositive(order.customer_gold_balance) && !isPositive(order.customer_cash_balance);
}

function isPositive(value) {
  const n = Number(value);
  return Number.isFinite(n) && n > 1e-6;
}

/** Gold weight and cash مانده. Null when the order has no balance fields. */
export function shopBalanceParts(order) {
  if (!order) return null;
  if (order.customer_gold_balance == null && order.customer_cash_balance == null) return null;
  const gold = Number(order.customer_gold_balance);
  const cash = Number(order.customer_cash_balance);
  return {
    gold: Number.isFinite(gold) ? gold : 0,
    cash: Number.isFinite(cash) ? cash : 0,
  };
}
