# ADR-001: Database Selection for User Service

**Status:** Accepted
**Date:** 2024-01-15
**Author:** Maria Schmidt, Tech Lead

## Background

Our user management service needs a persistent data store. We currently handle approximately 50,000 active users with plans to scale to 500,000 within 18 months. The data model is well-defined: users have profiles, roles, team memberships, and audit logs. Relationships between entities are important — for example, team hierarchies and role-based access control require JOIN operations.

The backend team evaluated several options during a two-week spike. Key criteria were: query flexibility, ACID compliance, operational maturity, and the team's existing expertise. Our DevOps team already manages three PostgreSQL clusters for other services, so operational knowledge is available in-house.

## Decision

We will use **PostgreSQL 16** as the primary database for the user service.

The relational model maps cleanly to our entity structure. PostgreSQL's JSONB support gives us flexibility for user preferences and metadata without sacrificing schema guarantees for core fields. Row-level security (RLS) aligns well with our multi-tenant requirements.

We evaluated MongoDB as the primary alternative. While its flexible schema would speed up initial development, our data is inherently relational. The team found that modeling team hierarchies and role inheritance in MongoDB required complex aggregation pipelines that were harder to reason about and test. Additionally, MongoDB's eventual consistency model (in replica sets) conflicted with our requirement for immediate consistency on permission changes — a user's role update must be visible instantly across all services.

DynamoDB was also briefly considered but rejected early due to its limited query flexibility. Our access patterns are varied and not easily predicted upfront, making a key-value store impractical without maintaining multiple secondary indexes.

## Consequences

This decision means we benefit from strong ACID guarantees and mature tooling (pgAdmin, pg_dump, well-known migration frameworks like Flyway). The DevOps team can leverage existing monitoring and backup infrastructure.

On the downside, PostgreSQL requires more upfront schema design. Schema migrations in production will need careful planning with zero-downtime migration strategies. Horizontal scaling, if ever needed beyond read replicas, would require PgBouncer or Citus, adding operational complexity.

We also accept a dependency on SQL expertise across the team. Two junior developers will need training on advanced PostgreSQL features like CTEs and window functions.
