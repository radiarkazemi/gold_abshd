"""
Converts a per-مثقال۱۷ price into a per-گرم۱۸ price.

Market formula used by this business (default cards):
    گرم۱۸ = مثقال۱۷ / 4.3318

متفرقه (mirrored sell card) adds the commission to the main card's
buy, then applies its formula:
    گرم۱۸ = (مثقال۱۷ + commission) / 4.39

متفرقه physical gold is عیار 740. Remaining gold in the shop books
is tracked as عیار 750 (گرم ۱۸), so a 740 weight is scaled by 740/750
before it is added to مانده طلا.

Tahesab خرید متفرقه(بدون تسویه) takes the physical weight in grams
and مظنه as مثقال ۱۷ (MazanehIsMesghalOrGeram=0). مبلغ کل stays
گرم × قیمت گرم; مظنه is the same unit price × 4.39:
    مظنه مثقال۱۷ = قیمت گرم × 4.39
"""

# Keep in sync with frontend/src/utils/priceCommission.js
MESGHAL17_TO_GRAM18 = 4.3318
# متفرقه بفروشید: (قیمت خرید کارت اصلی + کارمزد) / 4.39
MOTAFEREGHE_TO_GRAM18 = 4.39
MOTAFEREGHE_AYAR = 740.0
ABSHODE_AYAR = 750.0


def mesghal17_to_gram18(mesghal17_price: float) -> float:
    return mesghal17_price / MESGHAL17_TO_GRAM18


def motaferaghe_to_gram18(mesghal17_price: float) -> float:
    return mesghal17_price / MOTAFEREGHE_TO_GRAM18


def motaferaghe_customer_gram(
    main_buy: float,
    commission_type: str,
    commission_value: float,
) -> tuple[float, float]:
    """Add the commission to the main-card buy, then divide by 4.39.

    Returns (gram of the main card alone, gram the customer sees).
    A fixed fee is added to the مثقال. A percent is taken from that مثقال.
    """
    base = float(main_buy)
    if commission_type == "percentage":
        fee = base * (float(commission_value or 0) / 100.0)
    else:
        fee = float(commission_value or 0)
    return base / MOTAFEREGHE_TO_GRAM18, (base + fee) / MOTAFEREGHE_TO_GRAM18


def gram18_to_motaferaghe_mesghal17(gram_weight: float) -> float:
    """Inverse of motaferaghe_to_gram18 for quantities: مثقال۱۷ = گرم / 4.39."""
    return float(gram_weight) / MOTAFEREGHE_TO_GRAM18


def motaferaghe_weight_to_ayar750(weight_740: float) -> float:
    """Convert a 740-ayar weight into the equivalent 750-ayar (گرم ۱۸) weight."""
    return float(weight_740) * MOTAFEREGHE_AYAR / ABSHODE_AYAR


def motaferaghe_vazn_mesghal17(gram_weight_740: float) -> float:
    """Legacy: 740 گرم → مثقال۱۷ after 740→750. Not used for Tahesab vazn."""
    return gram18_to_motaferaghe_mesghal17(motaferaghe_weight_to_ayar750(gram_weight_740))


def mesghal17_weight_to_gram18(mesghal_weight: float) -> float:
    """مثقال۱۷ quantity → گرم ۱۸. Price-card math only; not for Tahesab مانده."""
    return float(mesghal_weight) * MESGHAL17_TO_GRAM18
