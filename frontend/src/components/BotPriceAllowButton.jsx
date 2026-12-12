/** Shown beside رد به دلیل تغییر مظنه while the expert bot is on. */
export default function BotPriceAllowButton({ order, priceMove, botOn, busy, onAllow, className }) {
  if (!botOn || order?.status !== "pending" || !priceMove) return null;
  if (order.bot_include) {
    return <span className="order-bot-allowed">در محاسبه ربات</span>;
  }
  return (
    <button
      type="button"
      className={className}
      disabled={busy}
      onClick={() => onAllow(order.id)}
    >
      تایید برای بات
    </button>
  );
}
