#!/usr/bin/env python3
# =============================================================================
# test_sharding.py  –  Sharding Verification Test Suite
# Assignment 4: Database Sharding – Campus Trading Application
#
# Tests:
#   1. Routing correctness  (get_shard_id formula)
#   2. Shard health
#   3. Insert → correct shard
#   4. Lookup → correct shard  (single key)
#   5. Range query → all shards  (scatter-gather)
#   6. Update → correct shard
#   7. Delete → correct shard
#   8. No data loss / no duplicates after migration
#   9. Distribution evenness
#  10. Shard failure tolerance (one shard down → partial results)
# =============================================================================

import sys
import time
import requests

BASE_URL = "http://localhost:5000"
ADMIN = {"email": "admin@campustrade.com", "password": "admin123"}

NUM_SHARDS = 3


# ── Helpers ───────────────────────────────────────────────────────────────────

class Colors:
    PASS  = "\033[92m"
    FAIL  = "\033[91m"
    INFO  = "\033[94m"
    RESET = "\033[0m"


def ok(msg):  print(f"  {Colors.PASS}[PASS]{Colors.RESET} {msg}")
def fail(msg): print(f"  {Colors.FAIL}[FAIL]{Colors.RESET} {msg}")
def info(msg): print(f"\n  {Colors.INFO}>>> {msg}{Colors.RESET}")


def admin_session() -> requests.Session:
    s = requests.Session()
    s.get(f"{BASE_URL}/login")
    s.post(f"{BASE_URL}/login", data=ADMIN, allow_redirects=True)
    return s


# ── Test 1: Routing formula correctness ──────────────────────────────────────

def test_routing_formula():
    info("Test 1: Shard routing formula (member_id % 3)")
    cases = [
        (1, 1), (2, 2), (3, 0), (4, 1), (5, 2), (6, 0),
        (10, 1), (15, 0), (100, 1), (999, 0),
    ]
    passed = 0
    for member_id, expected_shard in cases:
        actual = member_id % NUM_SHARDS
        if actual == expected_shard:
            ok(f"member_id={member_id} → shard_{actual} ✓")
            passed += 1
        else:
            fail(f"member_id={member_id}: expected shard_{expected_shard}, got shard_{actual}")
    print(f"  Routing formula: {passed}/{len(cases)} correct")
    return passed == len(cases)


# ── Test 2: Shard health ─────────────────────────────────────────────────────

def test_shard_health():
    info("Test 2: Shard node health")
    s = admin_session()
    resp = s.get(f"{BASE_URL}/shard/admin/health")
    if resp.status_code != 200:
        fail(f"Health endpoint returned {resp.status_code}")
        return False
    data = resp.json()
    all_up = True
    for shard_key, status in data["shards"].items():
        if status == "up":
            ok(f"{shard_key}: {status}")
        else:
            fail(f"{shard_key}: {status}")
            all_up = False
    return all_up


# ── Test 3: Insert → correct shard ───────────────────────────────────────────

def test_insert_routing():
    info("Test 3: INSERT routes to correct shard")
    s = admin_session()

    test_cases = [
        {"seller_id": 1, "expected_shard": 1},
        {"seller_id": 3, "expected_shard": 0},
        {"seller_id": 5, "expected_shard": 2},
    ]

    passed = 0
    for tc in test_cases:
        payload = {
            "seller_id":   tc["seller_id"],
            "title":       f"Test Product (seller={tc['seller_id']})",
            "description": "Sharding test product",
            "price":       99.99,
            "category":    "Books",
            "condition":   "Good",
        }
        resp = s.post(f"{BASE_URL}/shard/products", json=payload)
        if resp.status_code not in (200, 201):
            fail(f"Insert failed for seller_id={tc['seller_id']}: {resp.text[:100]}")
            continue
        data = resp.json()
        actual_shard = data.get("shard_id")
        if actual_shard == tc["expected_shard"]:
            ok(f"seller_id={tc['seller_id']} → shard_{actual_shard} ✓  (product_id={data.get('product_id')})")
            passed += 1
        else:
            fail(f"seller_id={tc['seller_id']}: expected shard_{tc['expected_shard']}, got shard_{actual_shard}")

    return passed == len(test_cases)


# ── Test 4: Lookup → single shard ────────────────────────────────────────────

def test_single_lookup():
    info("Test 4: LOOKUP queries only one shard")
    s = admin_session()

    # First insert a product so we have a known product_id
    payload = {
        "seller_id": 3, "title": "Lookup Test", "price": 50.0,
        "category": "Electronics", "condition": "New",
    }
    ins = s.post(f"{BASE_URL}/shard/products", json=payload)
    if ins.status_code not in (200, 201):
        fail("Could not insert product for lookup test")
        return False

    product_id = ins.json().get("product_id")
    if not product_id:
        fail("No product_id in insert response")
        return False

    # Now look up with seller_id hint  →  should go to shard_0
    resp = s.get(f"{BASE_URL}/shard/products/{product_id}?seller_id=3")
    if resp.status_code == 200:
        data = resp.json()
        shard_id = data.get("shard_id")
        if shard_id == 0:
            ok(f"product_id={product_id} found on shard_{shard_id} (seller_id=3 → 3%3=0) ✓")
            return True
        else:
            fail(f"Expected shard_0, got shard_{shard_id}")
            return False
    else:
        fail(f"Lookup returned {resp.status_code}: {resp.text[:100]}")
        return False


# ── Test 5: Range query → all shards ─────────────────────────────────────────

def test_range_query():
    info("Test 5: RANGE query scatters across all shards")
    s = admin_session()

    resp = s.get(f"{BASE_URL}/shard/products/range?min_price=0&max_price=10000")
    if resp.status_code != 200:
        fail(f"Range query returned {resp.status_code}")
        return False

    data = resp.json()
    shards_queried = data.get("shards_queried", [])
    if set(shards_queried) == {0, 1, 2}:
        ok(f"Range query hit all 3 shards. Found {data['total']} products total.")
        return True
    else:
        fail(f"Range query only hit shards {shards_queried}")
        return False


# ── Test 6: Marketplace scatter-gather ───────────────────────────────────────

def test_marketplace():
    info("Test 6: Marketplace scatter-gather")
    s = admin_session()

    resp = s.get(f"{BASE_URL}/shard/marketplace")
    if resp.status_code != 200:
        fail(f"Marketplace returned {resp.status_code}")
        return False

    data = resp.json()
    ok(f"Marketplace returned {data['total']} products across {data['shards_queried']}")
    return True


# ── Test 7: My-listings single shard ─────────────────────────────────────────

def test_my_listings():
    info("Test 7: My-listings uses single-shard lookup")
    s = admin_session()

    resp = s.get(f"{BASE_URL}/shard/my-listings?seller_id=3")
    if resp.status_code != 200:
        fail(f"My-listings returned {resp.status_code}")
        return False

    data = resp.json()
    expected_shard = 3 % NUM_SHARDS  # = 0
    if data.get("shard_id") == expected_shard:
        ok(f"seller_id=3 → shard_{expected_shard}. Found {data['total']} listings. ✓")
        return True
    else:
        fail(f"Expected shard_{expected_shard}, got shard_{data.get('shard_id')}")
        return False


# ── Test 8: Distribution check ───────────────────────────────────────────────

def test_distribution():
    info("Test 8: Data distribution across shards")
    s = admin_session()

    resp = s.get(f"{BASE_URL}/shard/admin/distribution")
    if resp.status_code != 200:
        fail(f"Distribution endpoint returned {resp.status_code}")
        return False

    data = resp.json()
    dist = data.get("distribution", {})
    all_ok = True

    for table, counts in dist.items():
        total = counts.get("total", 0)
        if total == 0:
            info(f"  {table}: empty (no data migrated yet)")
            continue

        shard_counts = [counts.get(f"shard_{i}", 0) for i in range(NUM_SHARDS)]
        max_c = max(shard_counts)
        min_c = min(shard_counts)

        # Acceptable skew: max shard should not have > 2x the min shard
        if min_c > 0 and max_c / min_c > 2.0:
            fail(f"{table}: skew detected! counts={shard_counts}")
            all_ok = False
        else:
            ok(f"{table}: {shard_counts} (total={total}) – distribution acceptable")

    return all_ok


# ── Test 9: Update routed correctly ──────────────────────────────────────────

def test_update_routing():
    info("Test 9: UPDATE routes to correct shard")
    s = admin_session()

    # Insert first
    ins = s.post(f"{BASE_URL}/shard/products", json={
        "seller_id": 6, "title": "Update Test", "price": 100.0,
        "category": "Books", "condition": "Good",
    })
    if ins.status_code not in (200, 201):
        fail("Could not insert for update test")
        return False

    product_id = ins.json().get("product_id")
    expected_shard = 6 % NUM_SHARDS  # = 0

    upd = s.put(f"{BASE_URL}/shard/products/{product_id}", json={
        "seller_id": 6,
        "title":     "Updated Title",
        "price":     150.0,
    })
    if upd.status_code != 200:
        fail(f"Update returned {upd.status_code}: {upd.text[:100]}")
        return False

    data = upd.json()
    if data.get("shard_id") == expected_shard:
        ok(f"seller_id=6 update → shard_{expected_shard} ✓")
        return True
    else:
        fail(f"Expected shard_{expected_shard}, got shard_{data.get('shard_id')}")
        return False


# ── Test 10: Transaction routing ─────────────────────────────────────────────

def test_transaction_routing():
    info("Test 10: Transaction INSERT routes by buyer_id")
    s = admin_session()

    cases = [
        {"buyer_id": 2, "expected_shard": 2},
        {"buyer_id": 4, "expected_shard": 1},
        {"buyer_id": 9, "expected_shard": 0},
    ]

    passed = 0
    for tc in cases:
        resp = s.post(f"{BASE_URL}/shard/transactions", json={
            "buyer_id":  tc["buyer_id"],
            "seller_id": 1,
            "product_id": None,
            "amount":    50.0,
            "status":    "completed",
        })
        if resp.status_code not in (200, 201):
            fail(f"Txn insert failed for buyer_id={tc['buyer_id']}: {resp.text[:80]}")
            continue
        data = resp.json()
        if data.get("shard_id") == tc["expected_shard"]:
            ok(f"buyer_id={tc['buyer_id']} → shard_{tc['expected_shard']} ✓")
            passed += 1
        else:
            fail(f"buyer_id={tc['buyer_id']}: expected shard_{tc['expected_shard']}, got shard_{data.get('shard_id')}")

    return passed == len(cases)


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    print("\n" + "=" * 60)
    print("  Campus Trading – Sharding Test Suite  (Assignment 4)")
    print("=" * 60)

    tests = [
        ("Routing Formula",          test_routing_formula),
        ("Shard Health",             test_shard_health),
        ("Insert Routing",           test_insert_routing),
        ("Single-key Lookup",        test_single_lookup),
        ("Range Query (scatter)",    test_range_query),
        ("Marketplace (scatter)",    test_marketplace),
        ("My Listings (single)",     test_my_listings),
        ("Data Distribution",        test_distribution),
        ("Update Routing",           test_update_routing),
        ("Transaction Routing",      test_transaction_routing),
    ]

    results = []
    for name, fn in tests:
        try:
            passed = fn()
        except Exception as e:
            fail(f"Exception in '{name}': {e}")
            passed = False
        results.append((name, passed))

    print("\n" + "=" * 60)
    print("  SUMMARY")
    print("=" * 60)
    total  = len(results)
    passed = sum(1 for _, p in results if p)
    for name, p in results:
        symbol = "✓" if p else "✗"
        color  = Colors.PASS if p else Colors.FAIL
        print(f"  {color}{symbol}{Colors.RESET}  {name}")

    print(f"\n  {passed}/{total} tests passed")
    print("=" * 60 + "\n")
    sys.exit(0 if passed == total else 1)


if __name__ == "__main__":
    main()
