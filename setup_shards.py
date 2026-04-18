#!/usr/bin/env python3
# =============================================================================
# setup_shards_sqlite.py – Create shard tables in SQLite and migrate data
# Assignment 4: Database Sharding – Campus Trading Application
#
# SIMPLIFIED for SQLite (no MySQL, no Docker)
# Creates shard_0_*, shard_1_*, shard_2_* tables in same SQLite database
#
# Usage:
#   python setup_shards_sqlite.py              # create + migrate
#   python setup_shards_sqlite.py --verify     # verify migration
# =============================================================================

import argparse
import sys
from sqlalchemy import create_engine, text

NUM_SHARDS = 3
DB_PATH = "instance/campus_trading.db"
DB_URI = f"sqlite:///{DB_PATH}"


def print_section(title: str):
    print("\n" + "=" * 60)
    print(f"  {title}")
    print("=" * 60)


def print_ok(msg: str):
    print(f"  [OK]  {msg}")


def print_err(msg: str):
    print(f"  [ERR] {msg}", file=sys.stderr)


# ── DDL for shard tables ──────────────────────────────────────────────────────

SHARD_TABLE_DDLS = {
    "Members": """
        CREATE TABLE IF NOT EXISTS `{tbl}` (
            member_id   INTEGER PRIMARY KEY,
            name        TEXT NOT NULL,
            email       TEXT NOT NULL,
            phone       TEXT,
            created_at  DATETIME DEFAULT CURRENT_TIMESTAMP,
            role        TEXT DEFAULT 'user'
        )
    """,
    "Products": """
        CREATE TABLE IF NOT EXISTS `{tbl}` (
            product_id   INTEGER PRIMARY KEY,
            seller_id    INTEGER NOT NULL,
            title        TEXT NOT NULL,
            description  TEXT,
            price        REAL NOT NULL,
            category     TEXT,
            `condition`  TEXT,
            is_available INTEGER DEFAULT 1,
            image_url    TEXT,
            created_at   DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """,
    "TransactionHistory": """
        CREATE TABLE IF NOT EXISTS `{tbl}` (
            txn_id     INTEGER PRIMARY KEY,
            product_id INTEGER,
            buyer_id   INTEGER NOT NULL,
            seller_id  INTEGER NOT NULL,
            amount     REAL NOT NULL,
            status     TEXT DEFAULT 'pending',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """,
    "Demands": """
        CREATE TABLE IF NOT EXISTS `{tbl}` (
            demand_id   INTEGER PRIMARY KEY,
            member_id   INTEGER NOT NULL,
            title       TEXT NOT NULL,
            description TEXT,
            category    TEXT,
            budget      REAL,
            status      TEXT DEFAULT 'open',
            created_at  DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """,
    "Bargaining_Proposals": """
        CREATE TABLE IF NOT EXISTS `{tbl}` (
            proposal_id    INTEGER PRIMARY KEY,
            product_id     INTEGER NOT NULL,
            buyer_id       INTEGER NOT NULL,
            proposed_price REAL NOT NULL,
            message        TEXT,
            status         TEXT DEFAULT 'pending',
            created_at     DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """,
}


def create_shard_tables():
    print_section("Step 1: Creating shard tables in SQLite")
    engine = create_engine(DB_URI)
    
    for shard_id in range(NUM_SHARDS):
        with engine.begin() as conn:
            for base_table, ddl_template in SHARD_TABLE_DDLS.items():
                tbl = f"shard_{shard_id}_{base_table}"
                ddl = ddl_template.replace("{tbl}", tbl)
                conn.execute(text(ddl))
                print_ok(f"shard_{shard_id}: table '{tbl}' created")


# ── Migration functions ───────────────────────────────────────────────────────

def migrate_members(engine):
    """Migrate Members – shard key = member_id."""
    with engine.begin() as conn:
        # Check if source table exists
        try:
            rows = conn.execute(text(
                "SELECT member_id, name, email, phone, created_at, role FROM Members"
            )).fetchall()
        except:
            print_ok("Members table empty or missing – skipping")
            return {i: 0 for i in range(NUM_SHARDS)}
        
        counts = {i: 0 for i in range(NUM_SHARDS)}
        for row in rows:
            shard_id = int(row[0]) % NUM_SHARDS  # member_id % 3
            tbl = f"shard_{shard_id}_Members"
            try:
                conn.execute(text(f"""
                    INSERT OR IGNORE INTO `{tbl}`
                        (member_id, name, email, phone, created_at, role)
                    VALUES (:mid, :name, :email, :phone, :created, :role)
                """), {
                    "mid": row[0],
                    "name": row[1],
                    "email": row[2],
                    "phone": row[3],
                    "created": row[4],
                    "role": row[5],
                })
                counts[shard_id] += 1
            except Exception as e:
                print_err(f"Error migrating member {row[0]}: {e}")
        
        return counts


def migrate_products(engine):
    """Migrate Products – shard key = seller_id."""
    with engine.begin() as conn:
        try:
            rows = conn.execute(text("""
                SELECT product_id, seller_id, title, description, price,
                       category, `condition`, is_available, image_url, created_at
                FROM Products
            """)).fetchall()
        except:
            print_ok("Products table empty or missing – skipping")
            return {i: 0 for i in range(NUM_SHARDS)}
        
        counts = {i: 0 for i in range(NUM_SHARDS)}
        for row in rows:
            shard_id = int(row[1]) % NUM_SHARDS  # seller_id % 3
            tbl = f"shard_{shard_id}_Products"
            try:
                conn.execute(text(f"""
                    INSERT OR IGNORE INTO `{tbl}`
                        (product_id, seller_id, title, description, price,
                         category, `condition`, is_available, image_url, created_at)
                    VALUES (:pid, :sid, :title, :desc, :price, :cat, :cond, :avail, :img, :created)
                """), {
                    "pid": row[0],
                    "sid": row[1],
                    "title": row[2],
                    "desc": row[3],
                    "price": float(row[4]),
                    "cat": row[5],
                    "cond": row[6],
                    "avail": int(row[7]),
                    "img": row[8],
                    "created": row[9],
                })
                counts[shard_id] += 1
            except Exception as e:
                print_err(f"Error migrating product {row[0]}: {e}")
        
        return counts


def migrate_transactions(engine):
    """Migrate TransactionHistory – shard key = buyer_id."""
    with engine.begin() as conn:
        try:
            rows = conn.execute(text("""
                SELECT txn_id, product_id, buyer_id, seller_id, amount, status, created_at
                FROM TransactionHistory
            """)).fetchall()
        except:
            print_ok("TransactionHistory table empty or missing – skipping")
            return {i: 0 for i in range(NUM_SHARDS)}
        
        counts = {i: 0 for i in range(NUM_SHARDS)}
        for row in rows:
            shard_id = int(row[2]) % NUM_SHARDS  # buyer_id % 3
            tbl = f"shard_{shard_id}_TransactionHistory"
            try:
                conn.execute(text(f"""
                    INSERT OR IGNORE INTO `{tbl}`
                        (txn_id, product_id, buyer_id, seller_id, amount, status, created_at)
                    VALUES (:txn_id, :pid, :buyer_id, :seller_id, :amount, :status, :created)
                """), {
                    "txn_id": row[0],
                    "pid": row[1],
                    "buyer_id": row[2],
                    "seller_id": row[3],
                    "amount": float(row[4]),
                    "status": row[5],
                    "created": row[6],
                })
                counts[shard_id] += 1
            except Exception as e:
                print_err(f"Error migrating txn {row[0]}: {e}")
        
        return counts


def migrate_demands(engine):
    """Migrate Demands – shard key = member_id."""
    with engine.begin() as conn:
        try:
            rows = conn.execute(text("""
                SELECT demand_id, member_id, title, description, category, budget, status, created_at
                FROM Demands
            """)).fetchall()
        except:
            print_ok("Demands table empty or missing – skipping")
            return {i: 0 for i in range(NUM_SHARDS)}
        
        counts = {i: 0 for i in range(NUM_SHARDS)}
        for row in rows:
            shard_id = int(row[1]) % NUM_SHARDS  # member_id % 3
            tbl = f"shard_{shard_id}_Demands"
            try:
                conn.execute(text(f"""
                    INSERT OR IGNORE INTO `{tbl}`
                        (demand_id, member_id, title, description, category, budget, status, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """), list(row))
                counts[shard_id] += 1
            except Exception as e:
                print_err(f"Error migrating demand {row[0]}: {e}")
        
        return counts


def migrate_proposals(engine):
    """Migrate Bargaining_Proposals – shard key = buyer_id."""
    with engine.begin() as conn:
        try:
            rows = conn.execute(text("""
                SELECT proposal_id, product_id, buyer_id, proposed_price, message, status, created_at
                FROM Bargaining_Proposals
            """)).fetchall()
        except:
            print_ok("Bargaining_Proposals table empty or missing – skipping")
            return {i: 0 for i in range(NUM_SHARDS)}
        
        counts = {i: 0 for i in range(NUM_SHARDS)}
        for row in rows:
            shard_id = int(row[2]) % NUM_SHARDS  # buyer_id % 3
            tbl = f"shard_{shard_id}_Bargaining_Proposals"
            try:
                conn.execute(text(f"""
                    INSERT OR IGNORE INTO `{tbl}`
                        (proposal_id, product_id, buyer_id, proposed_price, message, status, created_at)
                    VALUES (:prop_id, :pid, :buyer_id, :price, :msg, :status, :created)
                """), {
                    "prop_id": row[0],
                    "pid": row[1],
                    "buyer_id": row[2],
                    "price": float(row[3]),
                    "msg": row[4],
                    "status": row[5],
                    "created": row[6],
                })
                counts[shard_id] += 1
            except Exception as e:
                print_err(f"Error migrating proposal {row[0]}: {e}")
        
        return counts


def run_migration():
    print_section("Step 2: Migrating data into shards")
    engine = create_engine(DB_URI)
    
    tasks = [
        ("Members",               migrate_members),
        ("Products",              migrate_products),
        ("TransactionHistory",    migrate_transactions),
        ("Demands",               migrate_demands),
        ("Bargaining_Proposals",  migrate_proposals),
    ]
    
    total_migrated = 0
    for table_name, fn in tasks:
        counts = fn(engine)
        total = sum(counts.values())
        total_migrated += total
        dist = "  ".join(f"shard_{i}={counts[i]}" for i in range(NUM_SHARDS))
        print_ok(f"{table_name}: {total} rows → {dist}")
    
    print(f"\n  Total rows migrated: {total_migrated}")


# ── Verify migration ──────────────────────────────────────────────────────────

def verify_migration():
    print_section("Step 3: Verifying data integrity")
    engine = create_engine(DB_URI)
    
    tables_to_check = {
        "Members":              "member_id",
        "Products":             "product_id",
        "TransactionHistory":   "txn_id",
        "Demands":              "demand_id",
        "Bargaining_Proposals": "proposal_id",
    }
    
    all_ok = True
    with engine.connect() as conn:
        for table, pk in tables_to_check.items():
            try:
                main_count = conn.execute(text(f"SELECT COUNT(*) FROM `{table}`")).scalar()
            except:
                print_ok(f"{table}: source table missing (OK if empty)")
                continue
            
            shard_total = 0
            shard_counts = []
            for shard_id in range(NUM_SHARDS):
                tbl = f"shard_{shard_id}_{table}"
                try:
                    cnt = conn.execute(text(f"SELECT COUNT(*) FROM `{tbl}`")).scalar()
                    shard_total += cnt
                    shard_counts.append(cnt)
                except Exception as e:
                    print_err(f"Error querying {tbl}: {e}")
            
            ok = (main_count == shard_total)
            status = "✓ OK" if ok else "✗ MISMATCH"
            print(f"  {status}  {table}: main={main_count} shards={shard_counts} total={shard_total}")
            if not ok:
                all_ok = False
    
    if all_ok:
        print("\n  [PASS] Migration verified: no data loss")
    else:
        print("\n  [WARN] Check results above")
    return all_ok


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="SQLite Shard Setup")
    parser.add_argument("--verify", action="store_true", help="Verify migration only")
    args = parser.parse_args()
    
    if not args.verify:
        create_shard_tables()
        run_migration()
    
    verify_migration()
    print("\n[DONE] Shard setup complete.\n")


if __name__ == "__main__":
    main()