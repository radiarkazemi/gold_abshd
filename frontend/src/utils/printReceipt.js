import { formatTehranDateTime, formatTehranMonthDayTime } from "./tehranTime";
import {
  buildCustomerLedgerDocs,
  formatBedBes,
  normalizeTahesabLedgerDocs,
  orderExplanationFull,
  orderLedgerGoldWeight,
  orderSideShort,
  orderTahesabDocType,
  paymentExplanationFull,
} from "./orderLabels";
import { orderTotalMoney } from "./orderCalc";

function fa(n, opts) {
  return Number(n).toLocaleString("fa-IR", opts);
}

function orderMoney(order) {
  return orderTotalMoney(order);
}

function formatDate(iso) {
  return formatTehranDateTime(iso, { second: "2-digit", hour12: false });
}

/** Signed گرم: positive is بستانکار (ورود), negative is بدهکار (خروج). */
function signedGoldGrams(doc) {
  const tabdil = Number(doc.tabdilVazn750);
  if (Number.isFinite(tabdil) && Math.abs(tabdil) > 1e-9) return tabdil;
  const weight = Number(doc.weight) || 0;
  if (!weight) return 0;
  const kind = String(doc.docType || "");
  if (/خروج|خريد|خرید/.test(kind)) return -Math.abs(weight);
  if (/ورود|فروش/.test(kind)) return Math.abs(weight);
  return weight;
}

function formatStamp(iso) {
  return formatTehranMonthDayTime(iso);
}

/** Absolute logo URL so print iframes / srcDoc previews resolve the asset. */
function brandLogoUrl() {
  try {
    if (typeof window !== "undefined" && window.location?.origin) {
      return `${window.location.origin}/logo.png`;
    }
  } catch {
    /* ignore */
  }
  return "/logo.png";
}

/** Shared print watermark: large centered brand mark scaled to the page. */
function watermarkCss() {
  return `
  .wm {
    position: fixed;
    inset: 0;
    z-index: 0;
    display: flex;
    align-items: center;
    justify-content: center;
    pointer-events: none;
    -webkit-print-color-adjust: exact;
    print-color-adjust: exact;
  }
  .wm img {
    width: min(82vw, 82vh);
    max-width: 190mm;
    max-height: 190mm;
    height: auto;
    opacity: 0.08;
    object-fit: contain;
  }
  .report-body {
    position: relative;
    z-index: 1;
  }
  @media print {
    .wm {
      position: fixed;
      top: 0;
      left: 0;
      width: 100%;
      height: 100%;
    }
    .wm img {
      width: 78%;
      max-width: none;
      max-height: 78%;
      opacity: 0.07;
    }
  }`;
}

function watermarkHtml() {
  const src = brandLogoUrl();
  return `<div class="wm" aria-hidden="true"><img src="${src}" alt="" /></div>`;
}

export { watermarkCss, watermarkHtml, brandLogoUrl };

const STATUS_LABEL = { pending: "در انتظار", accepted: "تایید شده", rejected: "رد شده", cancelled: "لغو شده" };

function unitPriceForPrint(order, priceLabelMode = "mesghal_and_gram18") {
  const gram18Only = priceLabelMode === "gram18_only";
  if (gram18Only) {
    return {
      label: "مظنه (گرم ۱۸)",
      value: order.price_at_submit,
    };
  }
  return {
    label: "مظنه (مثقال ۱۷)",
    value: order.mesghal17_price_at_submit ?? order.price_at_submit,
  };
}

function printToolbarHtml() {
  return `<div class="print-toolbar">
    <button type="button" onclick="window.print()">ذخیره PDF</button>
    <button type="button" class="ghost" onclick="(function(){try{var f=parent.document.getElementById('ledger-print-frame');if(f)f.remove();else window.close();}catch(e){window.close();}})()">بستن</button>
  </div>`;
}

function printToolbarCss() {
  return `
  .print-toolbar {
    position: sticky;
    top: 0;
    z-index: 5;
    display: flex;
    gap: 8px;
    justify-content: center;
    padding: 10px;
    background: #1b2740;
  }
  .print-toolbar button {
    font-family: inherit;
    font-weight: 700;
    font-size: 14px;
    border: 0;
    border-radius: 8px;
    padding: 10px 18px;
    background: #e6c36a;
    color: #1a1508;
    cursor: pointer;
  }
  .print-toolbar button.ghost {
    background: transparent;
    color: #fff;
    border: 1px solid rgba(255,255,255,0.45);
  }
  @media print {
    .print-toolbar { display: none !important; }
  }
  `;
}

function printHtml(html) {
  document.getElementById("ledger-print-frame")?.remove();
  const iframe = document.createElement("iframe");
  iframe.id = "ledger-print-frame";
  iframe.setAttribute("title", "گزارش ته حساب");
  iframe.style.cssText = "position:fixed;inset:0;width:100%;height:100%;z-index:4000;border:0;background:#fff;";
  document.body.appendChild(iframe);
  const doc = iframe.contentDocument || iframe.contentWindow.document;
  doc.open();
  doc.write(html);
  doc.close();
  const win = iframe.contentWindow;
  const desktop = window.matchMedia("(min-width: 900px)").matches;
  if (!desktop) return;
  const runPrint = () => {
    try {
      win.focus();
      win.print();
    } catch {
      /* the in-page ذخیره PDF button remains */
    }
  };
  const start = () => {
    const fonts = win.document.fonts;
    if (fonts?.ready) {
      Promise.race([fonts.ready, new Promise((resolve) => setTimeout(resolve, 1200))]).then(() => setTimeout(runPrint, 40));
    } else {
      setTimeout(runPrint, 400);
    }
  };
  if (doc.readyState === "complete") start();
  else win.addEventListener("load", start, { once: true });
}

export function buildOrderReceiptHtml(order, { priceLabelMode = "mesghal_and_gram18", includeToolbar = true } = {}) {
  const { docs } = buildCustomerLedgerDocs([order], { priceLabelMode });
  const trade = docs.find((d) => d.kind === "trade") || docs[0];
  const payment = docs.find((d) => d.kind === "payment");
  const weight = orderLedgerGoldWeight(order);
  const money = Math.round(orderMoney(order));
  const unit = unitPriceForPrint(order, priceLabelMode);
  const sideLabel = orderSideShort(order);

  const rows = [
    ["نوع سفارش", sideLabel],
    ["نوع سند ته‌حساب", orderTahesabDocType(order)],
    ["شرح سند ته‌حساب", orderExplanationFull(order)],
    ["وضعیت", STATUS_LABEL[order.status] || order.status],
    ["وزن (عیار ۷۵۰)", `${fa(weight, { maximumFractionDigits: 3 })} گرم`],
    ...(unit.value != null
      ? [[unit.label, `${fa(Math.round(unit.value))} تومان`]]
      : []),
    ["مبلغ سند", `${fa(money)} تومان`],
    [
      "ته حساب طلا بعد از سند",
      trade ? formatBedBes(trade.goldBalance, { digits: 3 }) : "—",
    ],
    [
      "ته حساب نقد بعد از سند",
      trade ? formatBedBes(trade.cashBalance, { digits: 0 }) : "—",
    ],
  ];

  if (payment) {
    rows.push(
      ["سند تسویه", "پرداخت پول به طرف حساب"],
      ["شرح پرداخت", paymentExplanationFull(order)],
      ["مبلغ پرداخت", `${fa(payment.money)} تومان`],
      ["ته حساب طلا بعد از پرداخت", formatBedBes(payment.goldBalance, { digits: 3 })],
      ["ته حساب نقد بعد از پرداخت", formatBedBes(payment.cashBalance, { digits: 0 })]
    );
  }

  rows.push(
    ...(order.customer_name ? [["مشتری", `${order.customer_name} #${order.customer_code}`]] : []),
    ["شماره سفارش", order.id],
    ["تاریخ و ساعت", formatDate(order.created_at)],
    ...(order.is_manual ? [["نوع ثبت", "دستی (حواله تلفنی)"]] : []),
    ...(order.description ? [["توضیحات کاربر", order.description]] : [])
  );

  const rowsHtml = rows
    .map(([label, value]) => `<tr><td class="label">${label}</td><td class="value">${value}</td></tr>`)
    .join("");

  return `
<!DOCTYPE html>
<html lang="fa" dir="rtl">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover" />
<title>رسید سفارش</title>
<link href="https://fonts.googleapis.com/css2?family=Vazirmatn:wght@400;600;700&display=swap" rel="stylesheet" />
<style>
  * { box-sizing: border-box; }
  html { -webkit-text-size-adjust: 100%; }
  body {
    font-family: 'Vazirmatn', sans-serif;
    direction: rtl;
    margin: 0;
    padding: clamp(12px, 4vw, 40px);
    color: #1a1508;
    background: #fff;
    max-width: 100%;
    overflow-x: hidden;
  }
  h1 { font-size: clamp(16px, 4.2vw, 20px); text-align: center; margin: 0 0 4px; }
  .sub { text-align: center; color: #666; font-size: clamp(11px, 3vw, 12px); margin-bottom: clamp(16px, 4vw, 28px); }
  table { width: 100%; border-collapse: collapse; table-layout: fixed; }
  td {
    padding: clamp(8px, 2.2vw, 12px) clamp(4px, 1.5vw, 8px);
    border-bottom: 1px solid #ddd;
    font-size: clamp(11px, 3.1vw, 13px);
    word-break: break-word;
    overflow-wrap: anywhere;
    vertical-align: top;
  }
  td.label { color: #666; width: 40%; }
  td.value { font-weight: 600; width: 60%; }
  .footer { margin-top: clamp(18px, 4vw, 30px); text-align: center; font-size: clamp(10px, 2.8vw, 11px); color: #999; }
  ${printToolbarCss()}
  ${watermarkCss()}
  @media print {
    body { padding: 8mm; }
    @page { margin: 10mm; size: auto; }
  }
</style>
</head>
<body>
  ${includeToolbar ? printToolbarHtml() : ""}
  ${watermarkHtml()}
  <div class="report-body">
  <h1>آبشده قصر طلا</h1>
  <p class="sub">رسید سفارش — ${sideLabel}</p>
  <table>${rowsHtml}</table>
  <p class="footer">این رسید در تاریخ ${formatDate(new Date().toISOString())} صادر شده است.</p>
  </div>
</body>
</html>`;
}

/** Unit sits on the visual left of the digits inside an RTL report. */
function unitAmount(text, unit) {
  if (!text) return "";
  if (!unit) return text;
  return `<span class="amt"><span class="amt__u">${unit}</span><span class="amt__n">${text}</span></span>`;
}

function amountCell(value, digits, unit) {
  const n = Number(value) || 0;
  const eps = digits > 0 ? 1e-6 : 0.5;
  if (Math.abs(n) < eps) return "";
  const text = digits > 0
    ? fa(Math.abs(n), { maximumFractionDigits: digits })
    : fa(Math.round(Math.abs(n)));
  return unitAmount(text, unit);
}

function balanceCell(value, digits, unit) {
  const n = Number(value) || 0;
  const eps = digits > 0 ? 1e-6 : 0.5;
  const text = Math.abs(n) < eps
    ? fa(0)
    : (digits > 0
      ? fa(Math.abs(n), { maximumFractionDigits: digits })
      : fa(Math.round(Math.abs(n))));
  const signed = n < 0 ? `−${text}` : text;
  return unitAmount(signed, unit);
}

function summaryBalance(label, value, digits, unit) {
  const n = Number(value) || 0;
  const text = Math.abs(n) < 1e-9
    ? fa(0)
    : (digits > 0
      ? fa(Math.abs(n), { maximumFractionDigits: digits })
      : fa(Math.round(Math.abs(n))));
  const status = Math.abs(n) < 1e-9 ? "— تسویه" : (n > 0 ? "بس" : "بد");
  return `${label}: ${unitAmount(text, unit)} ${status}`;
}

function docWhen(doc) {
  const raw = String(doc.zaman_sabt || doc.tarikh || "").trim();
  if (raw) {
    const [date, time] = raw.split(/\s+/);
    return { date: date || "", time: time || "" };
  }
  if (doc.created_at) return { date: formatStamp(doc.created_at), time: "" };
  return { date: "", time: "" };
}

function abshodeDetail(doc) {
  const kind = String(doc.docType || "");
  const isMove = /ورود آبشده|خروج آبشده/.test(kind) || doc.isAbshode;
  if (!isMove) return "";
  const bits = [];
  const weight = Number(doc.weight);
  if (weight) bits.push(`وزن ${fa(weight, { maximumFractionDigits: 3 })} گرم`);
  if (doc.ayar != null && Number(doc.ayar) !== 0) {
    bits.push(`عیار ${fa(Number(doc.ayar), { maximumFractionDigits: 2 })}`);
  }
  if (doc.ang) bits.push(`انگ ${doc.ang}`);
  if (doc.labName) bits.push(`آزمایشگاه ${doc.labName}`);
  return bits.join(" · ");
}

function sharhText(doc) {
  if (doc.isOpening) return "مانده از قبل";
  const type = doc.docType && doc.docType !== "—" ? String(doc.docType) : "";
  const text = String(doc.explanation || "").trim();
  let base = "—";
  if (!text) base = type || "—";
  else if (!type || text.includes(type)) base = text;
  else base = `${type} — ${text}`;
  const detail = abshodeDetail(doc);
  if (!detail) return base;
  if (base === "—") return detail;
  if (base === type) return `${type} — ${detail}`;
  if (base.includes(detail)) return base;
  return `${base} — ${detail}`;
}

function withOpeningBalance(docs) {
  if (!docs.length) return docs;
  const first = docs[0];
  const openGold = (Number(first.goldBalance) || 0) - signedGoldGrams(first);
  const openCash = (Number(first.cashBalance) || 0) - (Number(first.money) || 0);
  if (Math.abs(openGold) < 1e-6 && Math.abs(openCash) < 0.5) return docs;
  return [
    {
      id: "opening",
      isOpening: true,
      docType: "مانده از قبل",
      explanation: "مانده از قبل",
      goldBalance: openGold,
      cashBalance: openCash,
      money: 0,
      tabdilVazn750: 0,
      weight: 0,
    },
    ...docs,
  ];
}

export function buildOrdersReceiptHtml(
  orders,
  {
    dateFrom,
    dateTo,
    priceLabelMode = "mesghal_and_gram18",
    ledgerDocs,
    preferLedger = false,
    customerName = "",
    includeToolbar = true,
  } = {}
) {
  // Explicit ledgerDocs (even empty) means: use Tahesab only, never invent from app orders.
  const useLedger = preferLedger || ledgerDocs !== undefined;
  const { docs: sourceDocs, goldBalance, cashBalance } = useLedger
    ? normalizeTahesabLedgerDocs(Array.isArray(ledgerDocs) ? ledgerDocs : [])
    : buildCustomerLedgerDocs(orders, { priceLabelMode });
  const docs = withOpeningBalance(sourceDocs);

  const rowsHtml = docs
    .map((doc) => {
      const signed = doc.isOpening ? 0 : signedGoldGrams(doc);
      const money = doc.isOpening ? 0 : Number(doc.money) || 0;
      const when = docWhen(doc);
      const fee = doc.fi != null && Number.isFinite(Number(doc.fi)) && Number(doc.fi) !== 0
        ? doc.fi
        : doc.mazaneh;
      return `<tr>
        <td class="date">${when.date}${when.time ? `<br><span class="time">${when.time}</span>` : ""}</td>
        <td class="num">${doc.shFactor || ""}</td>
        <td class="explain">${sharhText(doc)}</td>
        <td>${doc.noKar || ""}</td>
        <td class="num">${fee != null && Number(fee) !== 0 ? fa(Math.round(Number(fee))) : ""}</td>
        <td class="num">${amountCell(signed < 0 ? signed : 0, 3, "گرم")}</td>
        <td class="num">${amountCell(signed > 0 ? signed : 0, 3, "گرم")}</td>
        <td class="num bal">${balanceCell(doc.goldBalance, 3, "گرم")}</td>
        <td class="num">${amountCell(money < 0 ? money : 0, 0, "تومان")}</td>
        <td class="num">${amountCell(money > 0 ? money : 0, 0, "تومان")}</td>
        <td class="num bal">${balanceCell(doc.cashBalance, 0, "تومان")}</td>
      </tr>`;
    })
    .join("");

  const who = customerName ? `<p class="who">${customerName}</p>` : "";

  return `
<!DOCTYPE html>
<html lang="fa" dir="rtl">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover" />
<title>گزارش ته حساب</title>
<link href="https://fonts.googleapis.com/css2?family=Vazirmatn:wght@400;600;700&display=swap" rel="stylesheet" />
<style>
  * { box-sizing: border-box; }
  html { -webkit-text-size-adjust: 100%; }
  body {
    font-family: 'Vazirmatn', sans-serif;
    direction: rtl;
    margin: 0;
    padding: 8px 8px 24px;
    color: #1a1508;
    background: #fff;
  }
  h1 { font-size: 16px; text-align: center; margin: 8px 0 2px; }
  .who { text-align: center; margin: 0 0 10px; font-size: 13px; font-weight: 700; }
  .table-wrap { width: 100%; overflow-x: auto; -webkit-overflow-scrolling: touch; }
  table { width: 100%; min-width: 980px; border-collapse: collapse; }
  th, td {
    border: 1px solid #d5d0c6;
    padding: 4px 3px;
    font-size: 9px;
    text-align: center;
    vertical-align: middle;
    word-break: break-word;
  }
  thead th {
    background: #1b2740;
    color: #fff;
    font-weight: 700;
    font-size: 9px;
    line-height: 1.35;
  }
  td.explain { text-align: right; min-width: 140px; }
  td.num, td.date { font-variant-numeric: tabular-nums; white-space: nowrap; }
  .amt { display: inline-flex; direction: ltr; align-items: baseline; gap: 0.35em; white-space: nowrap; }
  td.date .time { color: #666; font-size: 8px; }
  td.bal { font-weight: 700; }
  tr:nth-child(even) td { background: #faf8f3; }
  .summary {
    margin-top: 14px;
    text-align: right;
    font-size: 12px;
    font-weight: 700;
    line-height: 1.8;
  }
  .footer { margin-top: 16px; text-align: center; font-size: 10px; color: #999; }
  ${printToolbarCss()}
  ${watermarkCss()}
  @media print {
    body { padding: 0; }
    .table-wrap { overflow: visible; }
    table { min-width: 0; width: 100%; }
    th, td { font-size: 7px; padding: 2px; }
    thead th { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
    @page { size: A4 landscape; margin: 6mm; }
  }
</style>
</head>
<body>
  ${includeToolbar ? printToolbarHtml() : ""}
  ${watermarkHtml()}
  <div class="report-body">
  <h1>آبشده قصر طلا</h1>
  ${who}
  <div class="table-wrap">
    <table>
      <thead>
        <tr>
          <th>تاریخ سند</th>
          <th>شماره سند</th>
          <th>شرح سند</th>
          <th>نام کار</th>
          <th>فی</th>
          <th>بدهکار طلا</th>
          <th>بستانکار طلا</th>
          <th>مانده طلا</th>
          <th>بدهکار پول</th>
          <th>بستانکار پول</th>
          <th>مانده پول</th>
        </tr>
      </thead>
      <tbody>${rowsHtml}</tbody>
    </table>
  </div>
  <p class="summary">
    ${summaryBalance("مانده نهایی طلا", goldBalance, 3, "گرم")}<br />
    ${summaryBalance("مانده نهایی نقد", cashBalance, 0, "تومان")}<br />
    تعداد اسناد: ${fa(sourceDocs.length)}
  </p>
  <p class="footer">این گزارش در تاریخ ${formatDate(new Date().toISOString())} صادر شده است.</p>
  </div>
</body>
</html>`;
}

export function downloadOrderReceipt(order, { priceLabelMode = "mesghal_and_gram18" } = {}) {
  printHtml(buildOrderReceiptHtml(order, { priceLabelMode }));
}

export function downloadOrdersReceipt(
  orders,
  {
    dateFrom,
    dateTo,
    priceLabelMode = "mesghal_and_gram18",
    ledgerDocs,
    preferLedger = false,
    customerName = "",
  } = {}
) {
  printHtml(
    buildOrdersReceiptHtml(orders, {
      dateFrom,
      dateTo,
      priceLabelMode,
      ledgerDocs,
      preferLedger,
      customerName,
    })
  );
}
