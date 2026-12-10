import { useEffect, useState } from "react";
import { fetchRoles, refreshRolesFromTahesab, updateRoleCommission, fetchPrice, openPriceSocket } from "../api";
import { personalizePrice } from "../utils/priceCommission";

function emptyLimits(role) {
  return {
    minWeight: role?.min_weight ?? "",
    maxWeight: role?.max_weight ?? "",
    priceLabelMode: role?.price_label_mode || "mesghal_and_gram18",
  };
}

function pickPrimaryGoldCard(payload) {
  const cards = payload?.cards || [];
  return cards.find((c) => c.type === 1 && c.is_primary) || cards.find((c) => c.type === 1) || null;
}

/** Amount helpers use raw card price (fees are set per-card on قیمت‌ها). */
function autoAmountFromWeight(weight, rawGoldCard) {
  if (weight === "" || weight == null || !rawGoldCard) return "";
  const numericWeight = Number(weight);
  if (!Number.isFinite(numericWeight) || numericWeight === 0) return "";
  const personalized = personalizePrice(rawGoldCard, "fixed", 0);
  const gram18 = personalized?.gram18_buy_price;
  if (!gram18) return "";
  const displayedUnit = Math.round(gram18);
  return String(Math.round(numericWeight * displayedUnit));
}

function limitsPayload(limits, rawGoldCard) {
  const minAmount = autoAmountFromWeight(limits.minWeight, rawGoldCard);
  const maxAmount = autoAmountFromWeight(limits.maxWeight, rawGoldCard);
  return {
    minWeight: limits.minWeight === "" ? null : Number(limits.minWeight),
    maxWeight: limits.maxWeight === "" ? null : Number(limits.maxWeight),
    minAmount: minAmount === "" ? null : Number(minAmount),
    maxAmount: maxAmount === "" ? null : Number(maxAmount),
    priceLabelMode: limits.priceLabelMode,
  };
}

function RoleRow({ role, onUpdated, rawGoldCard }) {
  const [limits, setLimits] = useState(emptyLimits(role));
  const [expanded, setExpanded] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);

  // Keep fields in sync if role row reloads from server.
  useEffect(() => {
    setLimits(emptyLimits(role));
  }, [role.id, role.min_weight, role.max_weight, role.price_label_mode]);

  // Derived live from current weight + live قیمت — no extra click needed.
  const minAmount = autoAmountFromWeight(limits.minWeight, rawGoldCard);
  const maxAmount = autoAmountFromWeight(limits.maxWeight, rawGoldCard);

  async function handleSave() {
    setSaving(true);
    try {
      await updateRoleCommission(role.id, null, null, limitsPayload(limits, rawGoldCard));
      setSaved(true);
      onUpdated();
      setTimeout(() => setSaved(false), 2000);
    } catch (e) {
      alert(e.message || "خطا در ذخیره");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="role-row">
      <div className="role-row__top">
        <span className="role-row__name">{role.name}</span>
        <button className="role-row__save-btn" onClick={handleSave} disabled={saving}>
          {saved ? "✓" : saving ? "…" : "ذخیره"}
        </button>
      </div>

      <button type="button" className="role-row__toggle" onClick={() => setExpanded((s) => !s)}>
        {expanded ? "بستن تنظیمات پیشرفته ‹" : "تنظیمات پیشرفته (محدودیت‌ها و نمایش قیمت) ›"}
      </button>

      {expanded && (
        <div className="role-row__advanced">
          <div className="role-row__advanced-grid">
            <label className="order-limits-box__field">
              <span>حداقل وزن (گرم ۱۸) — خالی = پیش‌فرض عمومی</span>
              <input
                type="number"
                value={limits.minWeight}
                onChange={(e) => setLimits({ ...limits, minWeight: e.target.value })}
              />
            </label>
            <label className="order-limits-box__field">
              <span>حداکثر وزن (گرم ۱۸)</span>
              <input
                type="number"
                value={limits.maxWeight}
                onChange={(e) => setLimits({ ...limits, maxWeight: e.target.value })}
              />
            </label>
            <label className="order-limits-box__field">
              <span>حداقل مبلغ (تومان) — خودکار از قیمت گرم ۱۸</span>
              <input type="number" value={minAmount} readOnly />
            </label>
            <label className="order-limits-box__field">
              <span>حداکثر مبلغ (تومان) — خودکار از قیمت گرم ۱۸</span>
              <input type="number" value={maxAmount} readOnly />
            </label>
          </div>
          <label className="order-limits-box__field">
            <span>نحوه نمایش قیمت به کاربران این دسته</span>
            <select
              className="field__input"
              value={limits.priceLabelMode}
              onChange={(e) => setLimits({ ...limits, priceLabelMode: e.target.value })}
            >
              <option value="mesghal_and_gram18">مثقال ۱۷ + گرم ۱۸</option>
              <option value="gram18_only">فقط گرم ۱۸</option>
            </select>
          </label>
          <button className="order-limits-box__save" onClick={handleSave} disabled={saving}>
            {saved ? "ذخیره شد ✓" : saving ? "در حال ذخیره…" : "ذخیره تنظیمات پیشرفته"}
          </button>
        </div>
      )}
    </div>
  );
}

export default function AdminRolesTab() {
  const [roles, setRoles] = useState([]);
  const [rawGoldCard, setRawGoldCard] = useState(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");

  function reload() {
    fetchRoles()
      .then(setRoles)
      .catch(console.error)
      .finally(() => setLoading(false));
  }

  useEffect(() => {
    reload();
    function applyPrice(payload) {
      // Always replace so live tick re-renders derived amounts.
      setRawGoldCard(pickPrimaryGoldCard(payload));
    }
    fetchPrice().then(applyPrice).catch(() => {});
    const ws = openPriceSocket(applyPrice);
    return () => {
      try {
        ws.close();
      } catch {
        /* ignore */
      }
    };
  }, []);

  async function handleRefresh() {
    setError("");
    setNotice("");
    setRefreshing(true);
    try {
      const result = await refreshRolesFromTahesab();
      setRoles(result.roles || []);
      const made = (result.created || []).length;
      const gone = (result.removed || []).length;
      const parts = ["گروه‌ها از ته‌حساب خوانده شد."];
      if (made) parts.push(`${made} گروه تازه ساخته شد.`);
      if (gone) parts.push(`${gone} گروهی که در ته‌حساب نبود حذف شد.`);
      if (!made && !gone) parts.push("گروه تازه‌ای نبود.");
      setNotice(parts.join(" "));
    } catch (e) {
      setError(e.message || "بازخوانی گروه‌ها ناموفق بود");
    } finally {
      setRefreshing(false);
    }
  }

  return (
    <div>
      <p className="notice-editor__hint" style={{ marginBottom: 12 }}>
        گروه‌ها فقط از ته‌حساب می‌آیند. بازخوانی، کارمزد گروه‌های باقی‌مانده را عوض نمی‌کند و گروهی که در ته‌حساب نیست را برمی‌دارد.
        کارمزد هر کارت در صفحه «قیمت‌ها» است.
      </p>
      <button type="button" className="modal-btn modal-btn--buy" onClick={handleRefresh} disabled={refreshing}>
        {refreshing ? "در حال خواندن از ته‌حساب…" : "بازخوانی گروه‌ها از ته‌حساب"}
      </button>
      {notice && <p className="notice-editor__hint">{notice}</p>}
      {error && <p className="field__error">{error}</p>}

      <h3 className="notice-editor__hint">دسته‌بندی‌های موجود</h3>
      {loading ? (
        <p className="myorders__empty">در حال بارگذاری…</p>
      ) : roles.length === 0 ? (
        <p className="myorders__empty">هنوز گروهی از ته‌حساب خوانده نشده.</p>
      ) : (
        <div className="role-list">
          {roles.map((r) => (
            <RoleRow key={r.id} role={r} onUpdated={reload} rawGoldCard={rawGoldCard} />
          ))}
        </div>
      )}
    </div>
  );
}
