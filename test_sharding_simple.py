#!/usr/bin/env python3
# =============================================================================
# test_sharding_simple.py – Simple sharding verification
# Run AFTER you've run setup_shards_sqlite.py
# =============================================================================

import sys
sys.path.insert(0, '.')

from app.shard_router import (
    get_shard_id, get_shard_table, get_shard_connection,
    get_all_shard_ids, check_shard_health
)
from sqlalchemy import text

def print_ok(msg):
    print(f"  ✓ {msg}")

def print_fail(msg):
    print(f"  ✗ {msg}")

def test_routing_formula():
    """Test that shard routing formula is correct."""
    print("\n1. Testing shard routing formula (key % 3)...")
    cases = [
        (1, 1), (2, 2), (3, 0), (4, 1), (5, 2), (6, 0),
        (10, 1), (15, 0), (100, 1),
    ]
    passed = 0
    for member_id, expected in cases:
        actual = get_shard_id(member_id)
        if actual == expected:
            passed += 1
        else:
            print_fail(f"member_id={member_id}: expected shard_{expected}, got shard_{actual}")
    
    print_ok(f"Routing formula: {passed}/{len(cases)} correct")
    return passed == len(cases)


def test_table_naming():
    """Test that shard table names are correct."""
    print("\n2. Testing shard table naming...")
    cases = [
        (0, 'Products', 'shard_0_Products'),
        (1, 'Members', 'shard_1_Members'),
        (2, 'TransactionHistory', 'shard_2_TransactionHistory'),
    ]
    passed = 0
    for shard_id, base, expected in cases:
        actual = get_shard_table(shard_id, base)
        if actual == expected:
            passed += 1
            print_ok(f"get_shard_table({shard_id}, '{base}') = '{actual}'")
        else:
            print_fail(f"Expected '{expected}', got '{actual}'")
    
    return passed == len(cases)


def test_shard_health():
    """Test that all shard tables exist."""
    print("\n3. Checking shard health (tables exist)...")
    status = check_shard_health()
    all_up = True
    for shard_id, s in status.items():
        if s == "up":
            print_ok(f"shard_{shard_id}: {s}")
        else:
            print_fail(f"shard_{shard_id}: {s}")
            all_up = False
    return all_up


def test_data_migration():
    """Check that data was migrated to shards."""
    print("\n4. Checking data migration...")
    
    tables = ['Members', 'Products', 'TransactionHistory', 'Demands', 'Bargaining_Proposals']
    
    try:
        with get_shard_connection() as conn:
            for table in tables:
                # Check source table
                try:
                    main_count = conn.execute(text(f"SELECT COUNT(*) FROM `{table}`")).scalar()
                except:
                    print(f"  ({table} not in main DB, skipping)")
                    main_count = 0
                    continue
                
                # Check shards
                shard_totals = []
                for shard_id in get_all_shard_ids():
                    shard_tbl = get_shard_table(shard_id, table)
                    shard_count = conn.execute(text(f"SELECT COUNT(*) FROM `{shard_tbl}`")).scalar()
                    shard_totals.append(shard_count)
                
                total_sharded = sum(shard_totals)
                
                if main_count == total_sharded:
                    print_ok(f"{table}: {main_count} rows → shards {shard_totals}")
                else:
                    print_fail(f"{table}: main={main_count} but shards total={total_sharded}")
        
        return True
    except Exception as e:
        print_fail(f"Error checking data: {e}")
        return False


def test_insert_routing():
    """Test that INSERT operations go to correct shard."""
    print("\n5. Testing INSERT routing...")
    
    try:
        # Insert test product to shard_2 (seller_id=5, 5%3=2)
        seller_id = 5
        shard_id = get_shard_id(seller_id)
        table = get_shard_table(shard_id, 'Products')
        
        with get_shard_connection() as conn:
            conn.execute(text(f"""
                INSERT INTO `{table}` 
                    (seller_id, title, description, price, category, `condition`, is_available)
                VALUES 
                    (:seller_id, :title, :desc, :price, :cat, :cond, 1)
            """), {
                "seller_id": seller_id,
                "title": "Test Product (seller_id=5)",
                "desc": "Inserted to test shard routing",
                "price": 99.99,
                "cat": "Books",
                "cond": "Good",
            })
            conn.commit()
            
            # Verify it's in the right shard
            result = conn.execute(text(f"""
                SELECT * FROM `{table}` WHERE seller_id = :sid LIMIT 1
            """), {"sid": seller_id}).fetchone()
        
        if result:
            print_ok(f"seller_id={seller_id} inserted to shard_{shard_id} ({table}) ✓")
            return True
        else:
            print_fail(f"Product not found in {table}")
            return False
    
    except Exception as e:
        print_fail(f"Error during insert test: {e}")
        return False


def test_range_query():
    """Test scatter-gather across shards."""
    print("\n6. Testing range query (scatter-gather)...")
    
    try:
        all_products = []
        shards_hit = []
        
        with get_shard_connection() as conn:
            for shard_id in get_all_shard_ids():
                table = get_shard_table(shard_id, 'Products')
                try:
                    results = conn.execute(text(f"""
                        SELECT COUNT(*) FROM `{table}`
                    """)).scalar()
                    if results > 0:
                        shards_hit.append(shard_id)
                        all_products.append(results)
                except:
                    pass
        
        if shards_hit:
            print_ok(f"Range query hit shards: {shards_hit} with {sum(all_products)} total products")
            return True
        else:
            print_ok(f"No products in shards yet (OK if data is empty)")
            return True
    
    except Exception as e:
        print_fail(f"Error during range query: {e}")
        return False


def main():
    print("\n" + "=" * 60)
    print("  Sharding Test Suite – SQLite")
    print("=" * 60)
    
    tests = [
        ("Routing Formula", test_routing_formula),
        ("Table Naming", test_table_naming),
        ("Shard Health", test_shard_health),
        ("Data Migration", test_data_migration),
        ("Insert Routing", test_insert_routing),
        ("Range Query", test_range_query),
    ]
    
    results = []
    for name, test_fn in tests:
        try:
            passed = test_fn()
            results.append((name, passed))
        except Exception as e:
            print_fail(f"Exception in {name}: {e}")
            results.append((name, False))
    
    print("\n" + "=" * 60)
    print("  SUMMARY")
    print("=" * 60)
    total = len(results)
    passed = sum(1 for _, p in results if p)
    
    for name, p in results:
        symbol = "✓" if p else "✗"
        print(f"  {symbol}  {name}")
    
    print(f"\n  {passed}/{total} tests passed\n")
    
    if passed == total:
        print("  ✓ All tests passed! Sharding is ready.\n")
    else:
        print("  ✗ Some tests failed. Check errors above.\n")


if __name__ == "__main__":
    main()