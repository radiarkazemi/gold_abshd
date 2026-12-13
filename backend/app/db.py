"""
Database setup.

On startup, this module:
1. Connects to Postgres' default 'postgres' database and creates our
   app database (e.g. "goldapp") if it doesn't already exist.
2. Connects to the app database and creates all tables if they don't
   already exist.

This means nobody ever has to run `psql` or write SQL by hand - just
set the DB_* values in .env (matching whatever Postgres install already
exists on the machine) and start the server.
"""
import psycopg2
from psycopg2 import sql
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base

from app.config import settings

Base = declarative_base()


def ensure_database_exists():
    """Connects to the default 'postgres' db and creates our app db if missing."""
    conn = psycopg2.connect(
        host=settings.DB_HOST,
        port=settings.DB_PORT,
        user=settings.DB_USER,
        password=settings.DB_PASSWORD,
        dbname="postgres",
    )
    conn.autocommit = True  # CREATE DATABASE can't run inside a transaction
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM pg_database WHERE datname = %s", (settings.DB_NAME,)
            )
            exists = cur.fetchone() is not None
            if not exists:
                cur.execute(
                    sql.SQL("CREATE DATABASE {}").format(
                        sql.Identifier(settings.DB_NAME)
                    )
                )
                print(f"[db] Created database '{settings.DB_NAME}'")
            else:
                print(f"[db] Database '{settings.DB_NAME}' already exists")
    finally:
        conn.close()


engine = create_engine(settings.DATABASE_URL, pool_pre_ping=True)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def _patch_admin_users_table():
    """
    admin_users may already exist from before phone/OTP fields (or the
    is_super column) were added to the AdminUser model - create_all()
    only creates missing TABLES, it never alters existing ones. This
    adds any missing columns in place, safe to run every startup (IF
    NOT EXISTS), and drops the old NOT NULL "display_name" column
    (renamed to full_name) if a pre-rename install still has it -
    otherwise every insert fails with a NotNullViolation on a column
    nothing writes to anymore.
    """
    from sqlalchemy import text
    statements = [
        "ALTER TABLE admin_users ADD COLUMN IF NOT EXISTS phone_number VARCHAR",
        "ALTER TABLE admin_users ADD COLUMN IF NOT EXISTS national_id VARCHAR",
        "ALTER TABLE admin_users ADD COLUMN IF NOT EXISTS full_name VARCHAR",
        "ALTER TABLE admin_users ADD COLUMN IF NOT EXISTS registration_key VARCHAR",
        "ALTER TABLE admin_users ADD COLUMN IF NOT EXISTS registration_key_expires_at TIMESTAMP",
        "ALTER TABLE admin_users ADD COLUMN IF NOT EXISTS activated_at TIMESTAMP",
        "ALTER TABLE admin_users ADD COLUMN IF NOT EXISTS is_super BOOLEAN NOT NULL DEFAULT false",
        "ALTER TABLE admin_users ADD COLUMN IF NOT EXISTS max_devices INTEGER NOT NULL DEFAULT 1",
        "ALTER TABLE admin_users DROP COLUMN IF EXISTS display_name",
    ]
    with engine.connect() as conn:
        for stmt in statements:
            conn.execute(text(stmt))
        conn.commit()


def _patch_users_table():
    """users already exists - add the KYC columns in place if missing."""
    from sqlalchemy import text
    statements = [
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS kyc_status VARCHAR NOT NULL DEFAULT 'none'",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS kyc_document_path VARCHAR",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS kyc_id_front_path VARCHAR",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS kyc_id_back_path VARCHAR",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS kyc_birth_cert_path VARCHAR",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS kyc_submitted_at TIMESTAMP",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS kyc_reviewed_at TIMESTAMP",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS kyc_reject_reason VARCHAR",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS is_trading_banned BOOLEAN NOT NULL DEFAULT false",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS referrer VARCHAR",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS max_devices INTEGER NOT NULL DEFAULT 1",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS tahesab_moshtari_id INTEGER",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS tahesab_gold_balance FLOAT",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS tahesab_cash_balance FLOAT",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS tahesab_balance_at TIMESTAMP",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS tahesab_asnad_json TEXT",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS tahesab_asnad_at TIMESTAMP",
    ]
    with engine.connect() as conn:
        for stmt in statements:
            conn.execute(text(stmt))
        duplicate = conn.execute(text(
            "SELECT tahesab_moshtari_id FROM users "
            "WHERE tahesab_moshtari_id IS NOT NULL "
            "GROUP BY tahesab_moshtari_id HAVING COUNT(*) > 1 LIMIT 1"
        )).first()
        if duplicate is None:
            conn.execute(text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_users_tahesab_moshtari_id "
                "ON users (tahesab_moshtari_id) "
                "WHERE tahesab_moshtari_id IS NOT NULL"
            ))
        else:
            print(
                "[db] skipped unique tahesab code index; code "
                f"{duplicate[0]} is already on more than one user"
            )
        conn.commit()


def _backfill_user_devices():
    """
    Promote legacy users.device_id into user_devices once, so upgraded
    installs keep working under the multi-device rules.
    """
    from app.models_db import User, UserDevice, gen_uuid

    db = SessionLocal()
    try:
        users = db.query(User).filter(User.device_id.isnot(None), User.device_id != "").all()
        added = 0
        for user in users:
            exists = (
                db.query(UserDevice)
                .filter(UserDevice.user_id == user.id, UserDevice.device_id == user.device_id)
                .first()
            )
            if exists:
                continue
            db.add(UserDevice(
                id=gen_uuid(),
                user_id=user.id,
                device_id=user.device_id,
                device_info=user.device_info,
                created_at=user.created_at,
                last_seen_at=user.last_seen_at,
            ))
            added += 1
        if added:
            db.commit()
            print(f"[db] Backfilled {added} legacy device row(s)")
    finally:
        db.close()


def _patch_orders_table():
    """orders already exists - add the newer columns in place if missing."""
    from sqlalchemy import text
    with engine.connect() as conn:
        conn.execute(text(
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS mesghal17_raw_price_at_submit FLOAT"
        ))
        conn.execute(text(
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS goldbridge_item_id INTEGER"
        ))
        conn.execute(text(
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS pending_deadline_at TIMESTAMP"
        ))
        conn.execute(text(
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS retry_count INTEGER NOT NULL DEFAULT 0"
        ))
        conn.execute(text(
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS reject_reason VARCHAR"
        ))
        conn.execute(text(
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS tahesab_factor_code VARCHAR"
        ))
        conn.execute(text(
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS tahesab_sync_needed BOOLEAN NOT NULL DEFAULT false"
        ))
        conn.execute(text(
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS bot_include BOOLEAN NOT NULL DEFAULT false"
        ))
        conn.execute(text(
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS tahesab_removed_at TIMESTAMP"
        ))
        conn.execute(text(
            "ALTER TABLE orders ADD COLUMN IF NOT EXISTS bot_covered_weight "
            "DOUBLE PRECISION NOT NULL DEFAULT 0"
        ))
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_orders_tahesab_sync_needed ON orders (tahesab_sync_needed)"
        ))
        # Existing pending rows with no deadline would be invisible to
        # the admin queue (filter requires deadline > now). Give them a
        # fresh window so a deploy mid-shift doesn't drop live orders.
        # Cast via ::text so this works whether the column is a native
        # enum or a plain varchar (both exist across install ages).
        conn.execute(text("""
            UPDATE orders
            SET pending_deadline_at = NOW() + INTERVAL '120 seconds'
            WHERE status::text = 'pending'
              AND pending_deadline_at IS NULL
        """))
        conn.commit()


def _patch_roles_table():
    """roles already exists - add per-role limit/display columns in place if missing."""
    from sqlalchemy import text
    statements = [
        "ALTER TABLE roles ADD COLUMN IF NOT EXISTS min_weight FLOAT",
        "ALTER TABLE roles ADD COLUMN IF NOT EXISTS max_weight FLOAT",
        "ALTER TABLE roles ADD COLUMN IF NOT EXISTS min_amount FLOAT",
        "ALTER TABLE roles ADD COLUMN IF NOT EXISTS max_amount FLOAT",
        "ALTER TABLE roles ADD COLUMN IF NOT EXISTS price_label_mode VARCHAR NOT NULL DEFAULT 'mesghal_and_gram18'",
    ]
    with engine.connect() as conn:
        for stmt in statements:
            conn.execute(text(stmt))
        conn.commit()


def _patch_balance_transactions_table():
    """balance_transactions already exists - add goldbridge_item_id in place if missing."""
    from sqlalchemy import text
    with engine.connect() as conn:
        conn.execute(text(
            "ALTER TABLE balance_transactions ADD COLUMN IF NOT EXISTS goldbridge_item_id INTEGER"
        ))
        conn.commit()


def _patch_price_cards_table():
    """
    price_cards already exists from an earlier version that had a single
    is_orderable column - replace it with the two independent
    orderable_buy/orderable_sell columns (any number of cards can now be
    orderable, not just one, and buy/sell toggle independently).
    """
    from sqlalchemy import text
    with engine.connect() as conn:
        conn.execute(text(
            "ALTER TABLE price_cards ADD COLUMN IF NOT EXISTS orderable_buy BOOLEAN NOT NULL DEFAULT false"
        ))
        conn.execute(text(
            "ALTER TABLE price_cards ADD COLUMN IF NOT EXISTS orderable_sell BOOLEAN NOT NULL DEFAULT false"
        ))
        conn.execute(text(
            "ALTER TABLE price_cards ADD COLUMN IF NOT EXISTS override_source_restriction BOOLEAN NOT NULL DEFAULT false"
        ))
        conn.execute(text(
            "ALTER TABLE price_cards ADD COLUMN IF NOT EXISTS use_manual_price BOOLEAN NOT NULL DEFAULT false"
        ))
        conn.execute(text(
            "ALTER TABLE price_cards ADD COLUMN IF NOT EXISTS manual_buy DOUBLE PRECISION"
        ))
        conn.execute(text(
            "ALTER TABLE price_cards ADD COLUMN IF NOT EXISTS manual_sell DOUBLE PRECISION"
        ))
        conn.execute(text(
            "ALTER TABLE price_cards ADD COLUMN IF NOT EXISTS price_source_item_id INTEGER"
        ))
        conn.execute(text(
            "ALTER TABLE price_cards ADD COLUMN IF NOT EXISTS price_label_mode VARCHAR"
        ))
        conn.execute(text(
            "ALTER TABLE price_cards ADD COLUMN IF NOT EXISTS manual_updated_at TIMESTAMP"
        ))
        conn.execute(text(
            "ALTER TABLE price_card_commissions ADD COLUMN IF NOT EXISTS can_order BOOLEAN NOT NULL DEFAULT true"
        ))
        conn.execute(text(
            "ALTER TABLE price_card_commissions ADD COLUMN IF NOT EXISTS is_visible BOOLEAN NOT NULL DEFAULT true"
        ))
        conn.execute(text(
            "ALTER TABLE price_card_commissions ADD COLUMN IF NOT EXISTS commission_buy_value FLOAT"
        ))
        conn.execute(text(
            "ALTER TABLE price_card_commissions ADD COLUMN IF NOT EXISTS commission_sell_value FLOAT"
        ))
        conn.execute(text("""
            UPDATE price_card_commissions
            SET commission_buy_value = commission_value
            WHERE commission_buy_value IS NULL
        """))
        conn.execute(text("""
            UPDATE price_card_commissions
            SET commission_sell_value = commission_value
            WHERE commission_sell_value IS NULL
        """))
        # Carry over whatever the old single-flag value was, if that
        # column still exists, before dropping it.
        conn.execute(text("""
            DO $$
            BEGIN
                IF EXISTS (SELECT 1 FROM information_schema.columns
                           WHERE table_name='price_cards' AND column_name='is_orderable') THEN
                    UPDATE price_cards SET orderable_buy = is_orderable, orderable_sell = is_orderable
                    WHERE is_orderable = true;
                    ALTER TABLE price_cards DROP COLUMN is_orderable;
                END IF;
            END $$;
        """))
        conn.commit()


def _patch_amount_type_enum():
    """
    AmountTypeEnum gained a 'count' value (coin orders). Postgres native
    enum types are NOT altered by create_all() when a Python enum gains
    a new member - the type must be extended explicitly, exactly once
    (ADD VALUE ... IF NOT EXISTS makes this safe to run every startup).
    Without this, any coin order attempt fails with an
    "invalid input value for enum" database error.
    """
    from sqlalchemy import text
    with engine.connect() as conn:
        conn.execute(text("ALTER TYPE amounttypeenum ADD VALUE IF NOT EXISTS 'count'"))
        conn.commit()


def _patch_expert_hedges_table():
    """Add Tehran deal-price / Tahesab sync columns to expert_hedges."""
    from sqlalchemy import text
    with engine.connect() as conn:
        conn.execute(
            text("ALTER TABLE expert_hedges ADD COLUMN IF NOT EXISTS price_mesghal17 DOUBLE PRECISION")
        )
        conn.execute(
            text("ALTER TABLE expert_hedges ADD COLUMN IF NOT EXISTS tahesab_factor_code VARCHAR")
        )
        conn.execute(
            text(
                "ALTER TABLE expert_hedges ADD COLUMN IF NOT EXISTS "
                "tahesab_sync_needed BOOLEAN NOT NULL DEFAULT false"
            )
        )
        conn.execute(
            text("ALTER TABLE expert_hedges ADD COLUMN IF NOT EXISTS book VARCHAR")
        )
        conn.commit()


def _patch_tehran_dealers_table():
    """Link آبشده‌فروش rows to Tahesab moshtari codes."""
    from sqlalchemy import text
    with engine.connect() as conn:
        conn.execute(
            text("ALTER TABLE tehran_dealers ADD COLUMN IF NOT EXISTS tahesab_moshtari_id INTEGER")
        )
        conn.execute(
            text("ALTER TABLE tehran_dealers ADD COLUMN IF NOT EXISTS tahesab_synced_at TIMESTAMP")
        )
        conn.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS ix_tehran_dealers_tahesab_moshtari_id "
                "ON tehran_dealers (tahesab_moshtari_id) "
                "WHERE tahesab_moshtari_id IS NOT NULL"
            )
        )
        conn.commit()


def _patch_tahesab_outbox_table():
    """Create tahesab_outbox if missing (create_all also covers new installs)."""
    from sqlalchemy import text
    with engine.connect() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS tahesab_outbox (
                id VARCHAR NOT NULL PRIMARY KEY,
                method VARCHAR NOT NULL,
                params_json TEXT NOT NULL DEFAULT '[]',
                ref_type VARCHAR,
                ref_id VARCHAR,
                status VARCHAR NOT NULL DEFAULT 'pending',
                attempts INTEGER NOT NULL DEFAULT 0,
                last_error TEXT,
                result_json TEXT,
                created_at TIMESTAMP WITHOUT TIME ZONE,
                updated_at TIMESTAMP WITHOUT TIME ZONE
            )
        """))
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_tahesab_outbox_status ON tahesab_outbox (status)"
        ))
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_tahesab_outbox_ref_id ON tahesab_outbox (ref_id)"
        ))
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_tahesab_outbox_created_at ON tahesab_outbox (created_at)"
        ))
        conn.commit()


def _patch_shop_book_intakes_table():
    """Create shop_book_intakes if missing (create_all also covers new installs)."""
    from sqlalchemy import text
    with engine.connect() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS shop_book_intakes (
                id VARCHAR NOT NULL PRIMARY KEY,
                book VARCHAR NOT NULL,
                weight_gram18 DOUBLE PRECISION NOT NULL,
                consumed_weight DOUBLE PRECISION NOT NULL DEFAULT 0,
                quote DOUBLE PRECISION,
                created_by VARCHAR,
                created_at TIMESTAMP WITHOUT TIME ZONE
            )
        """))
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_shop_book_intakes_book ON shop_book_intakes (book)"
        ))
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_shop_book_intakes_created_at ON shop_book_intakes (created_at)"
        ))
        conn.commit()


def init_db():
    """Call once at app startup: creates the database, then the tables."""
    ensure_database_exists()

    # Import models here so they're registered on Base before create_all runs
    from app import models_db  # noqa: F401

    Base.metadata.create_all(bind=engine)
    _patch_admin_users_table()
    _patch_users_table()
    _patch_orders_table()
    _patch_roles_table()
    _patch_balance_transactions_table()
    _patch_price_cards_table()
    _patch_expert_hedges_table()
    _patch_tehran_dealers_table()
    _patch_amount_type_enum()
    _patch_tahesab_outbox_table()
    _patch_shop_book_intakes_table()
    _backfill_user_devices()
    print("[db] Tables ready")


def get_db():
    """FastAPI dependency - yields a session, closes it after the request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()