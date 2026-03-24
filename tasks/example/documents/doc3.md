# ADR-003: Rendering Strategy for Customer Portal

**Status:** Accepted
**Date:** 2024-03-10
**Author:** Lisa Chen, Frontend Architect

## Problem Statement

We're building a new customer portal that serves as the primary interface for our B2B clients to manage subscriptions, view invoices, and access reports. The portal needs to support approximately 2,000 concurrent users. SEO is a hard requirement because the public-facing help center and pricing pages are part of the same application.

Performance budgets are strict: First Contentful Paint (FCP) under 1.5 seconds, Time to Interactive (TTI) under 3 seconds. Our B2B clients include companies in regions with slower internet connections (Southeast Asia, parts of Africa), so minimizing JavaScript payload size matters.

The frontend team consists of 4 developers, all experienced with React. The backend exposes a GraphQL API.

## The Decision

We will use **Next.js with Server-Side Rendering (SSR)** as the rendering strategy.

Pages that don't change per-request (help center, pricing, documentation) will use Static Site Generation (SSG) with Incremental Static Regeneration (ISR) for near-instant load times. Dynamic pages (dashboard, invoice viewer, subscription management) will use SSR to ensure fresh data on every request.

The team initially leaned toward a pure Single-Page Application (SPA) with React and client-side rendering, as this matches their existing workflow. However, SPAs fundamentally cannot meet our SEO requirements without additional complexity. Pre-rendering or a headless browser approach (e.g., Rendertron) would add infrastructure we'd need to maintain. SPAs also send a large JavaScript bundle upfront, which conflicts with our performance budgets for low-bandwidth regions. The FCP for a typical React SPA is 2.5-3.5 seconds — above our 1.5-second target.

We also evaluated Astro as an alternative for its "islands architecture" and minimal JavaScript approach. While Astro excels at content-heavy sites, our portal has significant interactive components (real-time dashboard updates, complex form wizards for subscription changes). Astro's partial hydration model would require splitting the application into static and interactive islands, adding architectural complexity without clear benefits for our use case. The ecosystem is also younger, with fewer production references for B2B portals.

Remix was considered briefly but rejected because the team has no experience with its loader/action patterns, and the migration cost from our existing React component library was estimated at 3 weeks — longer than the Next.js migration at approximately 1 week.

## Trade-offs

Server-Side Rendering gives us SEO out of the box and fast initial page loads. SSG pages will load near-instantly from a CDN. The React ecosystem knowledge transfers directly since Next.js is React-based.

The downsides: SSR requires a Node.js server, adding infrastructure complexity compared to serving static files from a CDN. Server load scales with traffic — each request renders on the server. We will need to implement caching strategies (Redis-based page caching) to keep response times stable under load.

Page transitions will feel slightly slower than a SPA because full SSR pages reload from the server. We will mitigate this with Next.js's built-in prefetching and client-side navigation after initial load.

The team needs to learn Next.js-specific patterns: getServerSideProps, API routes, middleware. This is estimated at 1-2 weeks of ramp-up time. We accept this investment given the long-term benefits.
