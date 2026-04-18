# Assignment 4: Database Sharding

## Campus Trading Application — Horizontal Scaling via Sharding

> **CS 432 Databases — Assignment 4**  
> Indian Institute of Technology Gandhinagar  
> Semester II (2025–2026)

---

## Project Overview

In this assignment, we extend the Campus Trading Application by implementing **database sharding**, a technique used to distribute data across multiple partitions to improve scalability.

Instead of storing all data in a single database, we partition the data across multiple shards using a deterministic shard key. This enables the system to handle growth in users and transactions more effectively while maintaining manageable query performance.

The work includes:

- Selecting an appropriate shard key
- Partitioning existing data into shard tables
- Implementing query routing logic
- Verifying correctness through testing

---

## What is Sharding?

Sharding is a form of **horizontal partitioning** where:

- Data is divided into smaller, independent units (shards)
- Each shard stores only a portion of the total dataset
- Queries are routed to relevant shards using a shard key
- System scalability improves by distributing load

Unlike vertical scaling, which upgrades a single machine, sharding enables scaling by adding more partitions.

---

## Shard Key Selection: `member_id`

We selected **`member_id`** as the shard key based on the following considerations:

### 1. High Cardinality

Each member has a unique identifier, which allows data to be distributed across shards as the number of users increases.

### 2. Query Alignment

Many core operations in the application depend on member-related attributes:

```sql
SELECT * FROM Products WHERE seller_id = ?;
SELECT * FROM TransactionHistory WHERE buyer_id = ?;
SELECT * FROM Demands WHERE member_id = ?;
```
