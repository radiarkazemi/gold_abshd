import { remainingFromOrder } from "./orderCountdown";
import { parseServerDate } from "./tehranTime";

/** Rows that belong on the admin سفارش‌ها table for the active filter. */
export function shouldShowInOrdersTable(order, currentFilter) {
  if (currentFilter && order.status !== currentFilter) return false;
  if (order.status === "pending" && remainingFromOrder(order) <= 0) return false;
  return true;
}

/**
 * Keep a request off the queue after accept or deny.
 * A refresh that still says pending, with an older updated_at, does not
 * bring it back. A later retry (newer updated_at) does.
 */
export function withoutStuckRequests(data, droppedAt) {
  return data.filter((order) => {
    const at = droppedAt.get(order.id);
    if (!at) return true;
    if (order.status !== "pending") {
      droppedAt.delete(order.id);
      return true;
    }
    const updated = parseServerDate(order.updated_at);
    if (updated && updated.getTime() > at) {
      droppedAt.delete(order.id);
      return true;
    }
    return false;
  });
}
