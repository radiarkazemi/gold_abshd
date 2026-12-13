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

export function shopBalanceTitle(order) {
  const gold = Number(order?.customer_gold_balance);
  const cash = Number(order?.customer_cash_balance);
  const goldText = Number.isFinite(gold) ? gold.toLocaleString("fa-IR", { maximumFractionDigits: 3 }) : "۰";
  const cashText = Number.isFinite(cash) ? Math.round(cash).toLocaleString("fa-IR") : "۰";
  return `طلا ${goldText} گرم · پول ${cashText} تومان`;
}
