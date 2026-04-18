# Assignment 4: Sharding of the Campus Trading Application
## CS 432 – Databases | Semester II (2025–2026) | IIT Gandhinagar

---

## Part 1: Design Decisions

### 1.1 Shard Key Selection

**Selected Shard Key: `member_id`**

The `member_id` field was chosen as the universal shard key across all sharded tables.
For tables that do not directly carry `member_id`, the semantically equivalent owner field
is used (e.g., `seller_id` for Products, `buyer_id` for TransactionHistory).

**Justification against the three required criteria:**

| Criterion | Analysis |
|---|---|
| **High Cardinality** | `member_id` is an `INT AUTO_INCREMENT` primary key. With N registered users the cardinality is exactly N, guaranteeing one distinct routing value per user. Even with a modest dataset of 100 users and 3 shards, each shard receives ~33 members deterministically. |
| **Query-Aligned** | Every hot query path in the application uses `member_id` or a direct alias: marketplace filter uses `seller_id`, transaction history uses `buyer_id`, demands use `member_id`. The shard key matches 100% of the existing WHERE clauses in the API layer. |
| **Stable** | `member_id` is assigned at registration and never changes. Products, transactions, and demands always reference the same member. Resharding is the only scenario that would require re-routing, which can be planned as a maintenance window. |

### 1.2 Partitioning Strategy

**Chosen: Hash-Based Partitioning**

**Formula:** `shard_id = member_id % NUM_SHARDS`  (NUM_SHARDS = 3)

| member_id | shard_id | Shard Node |
|---|---|---|
| 1 | 1 | shard_1 (port 8082) |
| 2 | 2 | shard_2 (port 8083) |
| 3 | 0 | shard_0 (port 8081) |
| 4 | 1 | shard_1 |
| 5 | 2 | shard_2 |
| 6 | 0 | shard_0 |
| ... | ... | ... |

**Why hash-based over alternatives:**

- **Range-based** would create temporal hotspots: new users all join shard_2 while old
  users sit idle on shard_0. Product listings follow user activity — so range sharding
  would produce severe write skew.
- **Directory-based** requires maintaining a lookup table that itself becomes a bottleneck.
  For a campus trading app with a few thousand users this adds unnecessary complexity.
- **Hash-based** distributes uniformly by modular arithmetic, requires zero additional
  infrastructure (no lookup table, no range boundaries to tune), and is O(1) to compute
  at runtime.

**Expected Distribution:**
With auto-increment IDs, member_id values are uniformly spread across residues mod 3.
Each shard receives ≈33% of all members, products, transactions, demands, and proposals.
Maximum theoretical skew: ±1 row per 3 rows (deterministic round-robin effect).

**Risk of Skew:**
The only skew risk is if NUM_SHARDS is changed without rehashing (i.e., adding a 4th shard
forces a full data migration). This is a known limitation of hash-based sharding and is
acceptable for an academic project. For production, consistent hashing would mitigate it.

---

## Part 2: Sharded Table Design

### 2.1 Tables Selected for Sharding

Five of the nine application tables are sharded. The remaining tables (Authentication,
Students, Reviews, Logs, Notifications, Feedbacks, Chat, PurchaseRequests) remain in the
main database because they are either tightly coupled to sessions (Auth) or accessed
globally without a natural shard key (Logs).

| Table | Shard Key | Reasoning |
|---|---|---|
| `Members` | `member_id` | Core user record; all other shards derive from this |
| `Products` | `seller_id` | Products belong to their seller; seller queries dominate |
| `TransactionHistory` | `buyer_id` | Buyers initiate; purchase-history queries use buyer_id |
| `Demands` | `member_id` | Demand belongs entirely to the posting member |
| `Bargaining_Proposals` | `buyer_id` | Proposals are initiated and tracked by buyers |

### 2.2 Naming Convention

Following the assignment specification:

```
shard_0_Members              shard_1_Members              shard_2_Members
shard_0_Products             shard_1_Products             shard_2_Products
shard_0_TransactionHistory   shard_1_TransactionHistory   shard_2_TransactionHistory
shard_0_Demands              shard_1_Demands              shard_2_Demands
shard_0_Bargaining_Proposals shard_1_Bargaining_Proposals shard_2_Bargaining_Proposals
```

Total shard tables created: **15** (5 tables × 3 shards).

### 2.3 Shard Infrastructure

| Shard | Port | Database Name | member_id residue |
|---|---|---|---|
| shard_0 | 8081 | campus_trading_shard_0 | member_id % 3 == 0 |
| shard_1 | 8082 | campus_trading_shard_1 | member_id % 3 == 1 |
| shard_2 | 8083 | campus_trading_shard_2 | member_id % 3 == 2 |

Each shard is a separate MySQL 8.0 Docker container (or separate MySQL instance)
providing full database isolation.

---

## Part 3: Query Routing Implementation

### 3.1 Shard Router Module (`app/shard_router.py`)

The shard router is a standalone, stateless module that provides:

```python
get_shard_id(member_id)          # returns 0, 1, or 2
get_shard_connection(shard_id)   # returns SQLAlchemy Connection
get_all_shard_ids()              # returns [0, 1, 2]
scatter_gather(query_fn)         # runs query across all shards, merges
check_shard_health()             # pings all shards, returns status dict
```

The router lazily creates one SQLAlchemy engine per shard on first use and caches them
for connection pooling (pool_size=5, max_overflow=10).

### 3.2 INSERT Routing

```python
# Example: inserting a product
shard_id = get_shard_id(seller_id)          # e.g. seller_id=5 → shard_id=2
tbl = f"shard_{shard_id}_Products"          # → "shard_2_Products"
conn.execute(INSERT INTO `shard_2_Products` ...)
```

The INSERT is sent to exactly **one** shard — the one whose residue matches the seller's
member_id. This is O(1) and requires no fan-out.

### 3.3 Single-Key LOOKUP

```python
# Lookup a product when seller_id is known
shard_id = get_shard_id(seller_id)          # computed, no extra DB call
tbl = f"shard_{shard_id}_Products"
row = conn.execute(SELECT * FROM `{tbl}` WHERE product_id = ?)
```

When the shard key value is available in the request (passed as a query parameter or from
the session), the lookup is directed to **one shard only**. This avoids unnecessary network
round-trips to the other two shards.

If the shard key is absent (e.g., a direct `/product/42` URL with no seller context), the
router falls back to a scatter-gather across all shards.

### 3.4 Range Queries and Marketplace (Scatter-Gather)

```python
def query_shard(shard_id, conn):
    tbl = f"shard_{shard_id}_Products"
    return conn.execute(SELECT * FROM `{tbl}` WHERE is_available=1 AND price BETWEEN ? AND ?)

products = scatter_gather(query_shard)
products.sort(key=lambda p: p["created_at"], reverse=True)   # merge-sort
```

Because price and category are not the shard key, a price-range filter must hit all three
shards. The `scatter_gather` utility fans out to every shard in parallel sequence, collects
results, and the caller applies a Python-level merge sort. This ensures correctness at the
cost of 3× the I/O of a single-shard query.

### 3.5 UPDATE and DELETE Routing

Both are single-shard: the shard key (seller_id or buyer_id) is supplied with the request.

```python
# Update a product
shard_id = get_shard_id(seller_id)
conn.execute(UPDATE `shard_{shard_id}_Products` SET ... WHERE product_id = ?)

# Delete a product
shard_id = get_shard_id(seller_id)
conn.execute(DELETE FROM `shard_{shard_id}_Products` WHERE product_id = ?)
```

### 3.6 New API Endpoints Added

All shard-routed endpoints live under the `/shard/` prefix:

| Method | Endpoint | Routing Type | Description |
|---|---|---|---|
| POST | `/shard/products` | Single shard | Insert product to seller's shard |
| GET | `/shard/products/<id>?seller_id=N` | Single shard | Lookup product by seller hint |
| GET | `/shard/marketplace` | Scatter-gather | All available products |
| GET | `/shard/my-listings?seller_id=N` | Single shard | Seller's own products |
| PUT | `/shard/products/<id>` | Single shard | Update product on seller's shard |
| DELETE | `/shard/products/<id>?seller_id=N` | Single shard | Delete from seller's shard |
| GET | `/shard/products/range?min_price=&max_price=` | Scatter-gather | Price range filter |
| POST | `/shard/transactions` | Single shard | Insert txn to buyer's shard |
| GET | `/shard/transactions/<id>?buyer_id=N` | Single shard | Lookup single txn |
| GET | `/shard/my-transactions?member_id=N&role=buyer` | Single / Scatter | Member's txn history |
| PUT | `/shard/transactions/<id>` | Single shard | Update txn status |
| GET | `/shard/admin/health` | All shards | Node health check |
| GET | `/shard/admin/distribution` | All shards | Row counts per shard |
| GET | `/shard/admin/dashboard` | All shards | HTML monitoring page |

---

## Part 4: Data Migration

### 4.1 Migration Procedure (`setup_shards.py`)

The migration script executes in four steps:

1. **Create shard databases** — connects to each MySQL instance and issues
   `CREATE DATABASE IF NOT EXISTS campus_trading_shard_N`
2. **Create shard tables** — creates all 15 shard tables with correct indexes
3. **Migrate data** — reads every row from the main DB and INSERTs into the
   correct shard using `INSERT IGNORE` (idempotent; safe to re-run)
4. **Verify** — counts rows in main DB vs sum across shards; checks for duplicate PKs

**Run commands:**
```bash
# Full setup + migration
python setup_shards.py

# Verify no data loss
python setup_shards.py --verify

# Schema only (first time, before migration)
python setup_shards.py --schema-only
```

### 4.2 Data Integrity Guarantees

- `INSERT IGNORE` prevents duplicate rows if migration is re-run.
- Verification step counts main DB rows vs. sum of shard rows — must match exactly.
- Verification also checks for duplicate primary keys across shards (none expected
  since each PK lands on exactly one shard via the hash function).
- Foreign key constraints are **not** enforced on shard tables (they reference IDs
  in other shards or the main DB). Application-level integrity is maintained by the
  Flask routing layer.

---

## Part 5: Scalability and Trade-offs Analysis

### 5.1 Horizontal vs. Vertical Scaling

**Vertical scaling** (scaling up) means upgrading a single database server with more
CPU, RAM, and faster disks. It hits a physical ceiling — you cannot keep adding RAM
indefinitely — and creates a single point of failure.

**Horizontal scaling via sharding** distributes data across multiple commodity servers.
Adding a fourth shard (with rehashing) increases total capacity and throughput linearly.
Each shard handles only ~1/N of the total load, so reads and writes scale proportionally
with the number of shards.

In our implementation, the three MySQL nodes on ports 8081–8083 simulate independent
physical machines. Were this deployed on real infrastructure, each shard node could run on
a separate VM or container with its own CPU and disk resources.

### 5.2 Consistency

Our sharding design does **not** implement distributed transactions. When a purchase
request is approved (products.py `respond_purchase_request`), the following writes occur:

1. `PurchaseRequest.status = 'approved'` — main DB
2. `Product.is_available = False` — main DB
3. `TransactionHistory INSERT` — shard determined by buyer_id

These are on different storage layers. If step 3 fails after step 2 commits, the product
is marked sold but no transaction record exists on the shard — a consistency anomaly.

**Mitigation in our implementation:** The main DB write (steps 1–2) still occurs atomically
via Flask-SQLAlchemy. The shard write is a best-effort sync. For full consistency, a
two-phase commit (2PC) or a saga pattern with compensating transactions would be needed.

**CAP Theorem:** Our system prioritises Availability and Partition Tolerance over strong
Consistency (AP system). Each shard can answer queries independently; there is no quorum
requirement.

### 5.3 Availability

If one shard goes down:
- **Reads** from that shard fail or return empty results. Scatter-gather queries return
  partial results from the two healthy shards (degraded mode — not a total failure).
- **Writes** to that shard fail with an exception caught by the Flask error handler.
- **Data on the other two shards is unaffected** — a shard_1 failure does not touch
  shard_0 or shard_2.

The `scatter_gather` utility in `shard_router.py` catches per-shard exceptions and logs
them without crashing, so a marketplace query still returns 2/3 of products when one shard
is down. This is a best-effort availability approach.

For production-grade availability, each shard should have a replica (MySQL replication)
so reads can be redirected to the replica when the primary fails.

### 5.4 Partition Tolerance

The shard router is designed to be partition-tolerant for read queries:
- If the network partition prevents reaching shard_1, queries to shard_0 and shard_2
  continue to work.
- Write failures on a partitioned shard are surfaced to the user as HTTP 500 errors with
  no silent data loss.

A directory-based approach could improve this: a shard directory stored in Redis/ZooKeeper
would allow dynamic rerouting of shard_1 traffic to a standby, but this is beyond the
scope of this assignment.

### 5.5 Limitations of This Implementation

1. **No cross-shard joins**: A seller's transactions appear on the buyer's shard, not the
   seller's. Retrieving a seller's full sales history requires scatter-gather.
2. **No resharding logic**: Adding a 4th shard requires a full data migration and formula
   change from `% 3` to `% 4`. A consistent hashing ring would avoid this.
3. **No distributed transactions**: Writes spanning the main DB and a shard are not atomic.
4. **Dual write during transition**: The application still writes to the main DB (for the
   Flask ORM layer) and the shard tables (for demonstration). In production only one
   would be the source of truth.
5. **Shard_key for Products is seller_id**: A buyer querying product details must either
   know the seller_id (for single-shard lookup) or fall back to scatter-gather.

---

## Part 6: File Change Summary

### New Files Added

| File | Purpose |
|---|---|
| `app/shard_router.py` | Core shard routing logic (get_shard_id, scatter_gather, health) |
| `app/routes/sharded_products.py` | Shard-aware product API endpoints |
| `app/routes/sharded_transactions.py` | Shard-aware transaction API endpoints |
| `app/routes/sharded_admin.py` | Health check and distribution monitoring |
| `app/templates/shard_dashboard.html` | Admin HTML dashboard for shard status |
| `setup_shards.py` | DB creation, table creation, data migration, verification |
| `shard_schema.sql` | DDL reference for all 15 shard tables |
| `docker-compose.shards.yml` | Docker Compose for 3 MySQL shard containers |
| `test_sharding.py` | 10-test verification suite |

### Modified Files

| File | Change |
|---|---|
| `app/__init__.py` | +3 blueprint imports and registrations |
| `app/config.py` | +SHARD_N_HOST/PORT/USER/PASSWORD/DB variables |

### Unchanged Files

All existing routes, models, templates, and test files from Assignments 1–3 are
completely unchanged. The sharding layer is an additive extension.
