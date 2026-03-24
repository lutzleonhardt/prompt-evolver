# ADR-002: Service Architecture for Order Platform

**Status:** Accepted
**Date:** 2024-02-20
**Author:** Jonas Weber, Principal Engineer

## Context and Problem

We are rebuilding our e-commerce order platform, which has grown from a single Django monolith into an increasingly painful codebase of 180,000 lines. Deployment takes 45 minutes, a single bug in the recommendation engine brought down checkout last month, and teams are stepping on each other's toes with merge conflicts daily.

The platform handles four distinct business domains: product catalog, order processing, payment handling, and shipping logistics. Each domain has a different change velocity — the catalog team ships 3x per week, while the payment team deploys bi-weekly due to compliance requirements. The monolith forces synchronized releases, which means the catalog team is constantly waiting.

We have 6 backend developers organized into two teams. Our infrastructure runs on AWS with EKS (Kubernetes) already available from another project.

## Decision

We will decompose the monolith into **four microservices**, one per business domain: Catalog Service, Order Service, Payment Service, and Shipping Service.

Services communicate via asynchronous events (Amazon EventBridge) for eventually consistent workflows, and synchronous REST calls only where immediate consistency is required (e.g., stock reservation during checkout). Each service owns its own database (database-per-service pattern).

The monolith alternative — refactoring the existing Django app into a modular monolith with clear module boundaries — was seriously considered. It would have been cheaper short-term and avoided distributed system complexity. However, the team concluded that the deployment coupling was the root cause of our velocity problems. A modular monolith still shares a deployment unit, so the catalog team would continue waiting for payment team releases. The independent deployability of microservices is the primary driver of this decision.

We explicitly decided against a more granular decomposition (e.g., 8-10 smaller services) because with 6 developers, we cannot afford the operational overhead. Each additional service adds monitoring, deployment pipelines, and on-call complexity. Four services give us domain isolation without overwhelming the team.

## Impact

Independent deployment per domain will unblock team velocity. The catalog team can ship without waiting for payment compliance cycles. Failure isolation means a bug in shipping won't cascade to checkout.

However, we accept significant complexity costs. Distributed transactions across services (e.g., order creation spanning payment and inventory) will require saga patterns. Debugging cross-service issues will need distributed tracing (we plan to use Jaeger). The team will need to learn event-driven architecture patterns, which represents a knowledge investment.

Testing becomes harder: end-to-end tests across services are slower and more brittle. We will invest in contract testing (Pact) to mitigate this.

Operationally, we go from managing one deployment to four, each with its own CI/CD pipeline, database, and monitoring dashboard. AWS costs will increase by an estimated 30% due to redundant infrastructure.
