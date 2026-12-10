import { useEffect, useState } from "react";
import { fetchRoles, createUserAdmin, provisionTahesabCustomer } from "../api";
import { copyText } from "../utils/clipboard";

export default function AdminAddUserTab() {
  const [roles, setRoles] = useState([]);
  const [phoneNumber, setPhoneNumber] = useState("");
  const [fullName, setFullName] = useState("");
  const [roleId, setRoleId] = useState("");
  const [nationalId, setNationalId] = useState("");
  const [notes, setNotes] = useState("");
  const [referrer, setReferrer] = useState("");
  const [keyTtlDays, setKeyTtlDays] = useState(14);
  const [maxDevices, setMaxDevices] = useState(1);
  const [tahesabCode, setTahesabCode] = useState("");
  const [tahesabNote, setTahesabNote] = useState("");
  const [provisioning, setProvisioning] = useState(false);
  const [openingGoldGrams, setOpeningGoldGrams] = useState("");
  const [openingGoldSide, setOpeningGoldSide] = useState("creditor");
  const [openingCashToman, setOpeningCashToman] = useState("");
  const [openingCashSide, setOpeningCashSide] = useState("creditor");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState(null);
  const [copied, setCopied] = useState(false);
  const [copyError, setCopyError] = useState("");

  useEffect(() => {
    fetchRoles()
      .then((data) => {
        setRoles(data);
        if (data.length > 0) setRoleId(data[0].id);
      })
      .catch(console.error);
  }, []);

  async function handleSubmit(e) {
    e.preventDefault();
    setError("");
    if (!phoneNumber || !fullName || !roleId || !nationalId || !tahesabCode) {
      setError("شماره موبایل، نام، دسته‌بندی، کد ملی و کد مشتری ته‌حساب الزامی هستند");
      return;
    }
    setSubmitting(true);
    try {
      const res = await createUserAdmin({
        phoneNumber,
        fullName,
        roleId,
        nationalId,
        notes,
        referrer,
        keyTtlDays: Number(keyTtlDays),
        maxDevices: Number(maxDevices) || 1,
        tahesabCode,
        createInTahesab: false,
        openingGoldGrams: 0,
        openingGoldSide,
        openingCashToman,
        openingCashSide,
      });
      setResult(res);
    } catch (err) {
      setError(err.message || "خطا در ایجاد کاربر");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleCopy() {
    setCopyError("");
    try {
      await copyText(result.registration_key);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      setCopyError("کپی نشد — کد را دستی انتخاب و کپی کنید");
    }
  }

  function handleReset() {
    setResult(null);
    setPhoneNumber("");
    setFullName("");
    setNationalId("");
    setNotes("");
    setReferrer("");
    setMaxDevices(1);
    setTahesabCode("");
    setTahesabNote("");
    setOpeningGoldGrams("");
    setOpeningGoldSide("creditor");
    setOpeningCashToman("");
    setOpeningCashSide("creditor");
    setCopied(false);
    setCopyError("");
  }

  if (result) {
    return (
      <div className="add-user-result">
        <h3 className="add-user-result__title">کاربر با موفقیت ایجاد شد ✓</h3>
        <p className="add-user-result__phone">{result.phone_number}</p>
        <p className="add-user-result__phone">کد ته‌حساب: {result.tahesab_code || result.user_code}</p>

        <div className="add-user-result__key-box">
          <span className="add-user-result__key-label">کد ثبت‌نام</span>
          <span className="add-user-result__key" dir="ltr">{result.registration_key}</span>
          <button type="button" className="add-user-result__copy-btn" onClick={handleCopy}>
            {copied ? "کپی شد ✓" : "کپی"}
          </button>
          {copyError && <p className="field__error">{copyError}</p>}
        </div>

        <p className="add-user-result__warning">
          ⚠️ این کد فقط همین یک بار نمایش داده می‌شود. آن را همراه با شماره موبایل
          به کاربر بدهید تا بتواند برای اولین بار وارد شود. این کد تا{" "}
          {new Date(result.expires_at).toLocaleDateString("fa-IR")} معتبر است.
        </p>

        <button className="modal-btn modal-btn--buy" onClick={handleReset}>
          افزودن کاربر دیگر
        </button>
      </div>
    );
  }

  async function handleProvision() {
    setError("");
    setTahesabNote("");
    if (!tahesabCode || !fullName) {
      setError("برای ساخت در ته‌حساب، کد مشتری و نام لازم است");
      return;
    }
    setProvisioning(true);
    try {
      const res = await provisionTahesabCustomer({
        tahesabCode,
        fullName,
        phoneNumber,
        nationalId,
        referrer,
        openingGoldGrams,
        openingGoldSide,
        openingCashToman,
        openingCashSide,
      });
      setTahesabNote(res.message || "در صف ته‌حساب قرار گرفت");
    } catch (err) {
      setError(err.message || "ثبت در ته‌حساب ناموفق بود");
    } finally {
      setProvisioning(false);
    }
  }

  return (
    <form className="add-user-form" onSubmit={handleSubmit}>
      <p className="add-user-form__note">
        هر کد فقط برای یک نفر است. اگر کد در ته‌حساب برای شخص دیگری باشد، ثبت نمی‌شود.
        مشتری جدید را با کد آزاد بسازید. ثبت کاربر اپ فقط وقتی نام با همان کد در ته‌حساب یکی باشد.
        گروه مشتری، مثل آبشده فروشان و بقیه گروه‌ها، از ته‌حساب روی دسته‌بندی به‌روز می‌شود.
      </p>

      <label className="field">
        <span className="field__label">کد مشتری ته‌حساب</span>
        <input
          type="text"
          className="field__input"
          value={tahesabCode}
          onChange={(e) => setTahesabCode(e.target.value.replace(/[^\d]/g, ""))}
          placeholder="مثلاً 1500"
          dir="ltr"
          inputMode="numeric"
          required
        />
      </label>

      <label className="field">
        <span className="field__label">نام و نام خانوادگی</span>
        <input
          type="text"
          className="field__input"
          value={fullName}
          onChange={(e) => setFullName(e.target.value)}
        />
      </label>

      <label className="field">
        <span className="field__label">شماره موبایل</span>
        <input
          type="tel"
          className="field__input"
          value={phoneNumber}
          onChange={(e) => setPhoneNumber(e.target.value.replace(/[^\d]/g, ""))}
          placeholder="09121234567"
          dir="ltr"
        />
      </label>

      <div className="add-user-form__balance">
        <label className="field">
          <span className="field__label">مانده طلا از قبل (گرم)</span>
          <input
            type="text"
            className="field__input"
            value={openingGoldGrams}
            onChange={(e) => setOpeningGoldGrams(e.target.value.replace(/[^\d.]/g, ""))}
            placeholder="0"
            dir="ltr"
            inputMode="decimal"
          />
        </label>
        <label className="field">
          <span className="field__label">سمت طلا</span>
          <select
            className="field__input"
            value={openingGoldSide}
            onChange={(e) => setOpeningGoldSide(e.target.value)}
          >
            <option value="creditor">بستانکار</option>
            <option value="debtor">بدهکار</option>
          </select>
        </label>
      </div>

      <div className="add-user-form__balance">
        <label className="field">
          <span className="field__label">مانده تومان از قبل</span>
          <input
            type="text"
            className="field__input"
            value={openingCashToman}
            onChange={(e) => setOpeningCashToman(e.target.value.replace(/[^\d.]/g, ""))}
            placeholder="0"
            dir="ltr"
            inputMode="decimal"
          />
        </label>
        <label className="field">
          <span className="field__label">سمت تومان</span>
          <select
            className="field__input"
            value={openingCashSide}
            onChange={(e) => setOpeningCashSide(e.target.value)}
          >
            <option value="creditor">بستانکار</option>
            <option value="debtor">بدهکار</option>
          </select>
        </label>
      </div>

      <button
        type="button"
        className="modal-btn"
        disabled={provisioning}
        onClick={handleProvision}
      >
        {provisioning ? "در حال فرستادن به ته‌حساب…" : "ساخت این کد در ته‌حساب"}
      </button>
      {tahesabNote && <p className="add-user-form__note">{tahesabNote}</p>}

      <label className="field">
        <span className="field__label">دسته‌بندی (نقش)</span>
        <select
          className="field__input"
          value={roleId}
          onChange={(e) => setRoleId(e.target.value)}
        >
          {roles.length === 0 && <option value="">ابتدا یک دسته‌بندی بسازید</option>}
          {roles.map((r) => (
            <option key={r.id} value={r.id}>
              {r.name}
            </option>
          ))}
        </select>
      </label>

      <label className="field">
        <span className="field__label">کد ملی</span>
        <input
          type="text"
          className="field__input"
          value={nationalId}
          onChange={(e) => setNationalId(e.target.value)}
          dir="ltr"
          required
        />
      </label>

      <label className="field">
        <span className="field__label">معرف</span>
        <input
          type="text"
          className="field__input"
          value={referrer}
          onChange={(e) => setReferrer(e.target.value)}
          placeholder="مثلاً: معرفی توسط آقای احمدی"
        />
      </label>

      <label className="field">
        <span className="field__label">یادداشت (اختیاری)</span>
        <textarea
          className="field__textarea"
          rows={2}
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
        />
      </label>

      <label className="field">
        <span className="field__label">تعداد دستگاه مجاز</span>
        <input
          type="number"
          className="field__input"
          value={maxDevices}
          onChange={(e) => setMaxDevices(e.target.value)}
          min={1}
          max={20}
        />
      </label>

      <label className="field">
        <span className="field__label">اعتبار کد ثبت‌نام (روز)</span>
        <input
          type="number"
          className="field__input"
          value={keyTtlDays}
          onChange={(e) => setKeyTtlDays(e.target.value)}
          min={1}
        />
      </label>

      {error && <p className="field__error">{error}</p>}

      <button type="submit" className="modal-btn modal-btn--buy" disabled={submitting || roles.length === 0}>
        {submitting ? "در حال بررسی کد ته‌حساب…" : "ثبت کاربر اپ"}
      </button>
    </form>
  );
}