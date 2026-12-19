# Shared Route Support

This node owns browser-side helpers shared across frontend routes.

## Responsibilities

- keep business requests on same-origin `/api/*` and `/api/v1/*`, and account
  requests on same-origin `/user-api/v1/*`;
- centralize authentication expiry and API error handling;
- expose typed clients for Workspace, Document preparation, Source,
  Objective/Finding, and Assistant resources;
- keep formatting, translations, and preparation state presentation out
  of route components.

## Important Files

- `api.ts`
  Base request helpers and same-origin downloads. User-service JSON is parsed
  directly with HTTP error statuses and a top-level string `code`. Lens identity
  rejection and outages use HTTP 401/503 with the business envelope. Other Lens
  JSON uses HTTP 200 with
  `{code,message,data,meta}`; `requestJson` unwraps `data`, and business failures
  raise `ApiError(code, message, data)`. `isApiErrorCode` compares numeric business
  codes and `getApiErrorReason` reads stable `data.code` strings. Authentication
  expiry clears local auth and chat storage before redirecting, only for
  `200301` plus `authentication_required`. Network
  errors remain ordinary errors. `requestBlob` rejects JSON failures before
  saving, unwraps ordinary JSON exports, and preserves file bytes identified
  by Content-Disposition. `buildApiUrl` owns URLs for requests and streams.
- `workspaceDocuments.ts`, `researchWorkItems.ts`
  Workspace upload, current Document preparation state, and Research Work Item
  request contracts. Preparation progress is read from the document-owned
  preparation row. Objective discovery returns a Work Item scope and is polled
  through that Work Item. Objective stage actions use the linked Work Item
  projection and open its same-origin event stream for active Tasks. They name
  the exact current attempt in `retry_task_id` for replacement or
  `revalidate_task_id` for a saved Selection check. Clients reject invalid response
  identities and required containers at the request boundary.
- `researchView.ts`
  Shared read clients for Objective summaries/details, their optional linked
  Work Item projections, Objective scope previews, and fixed-version
  historical experiment results and `objective-evidence.v2` reviews. It checks
  coverage, observation sources, gaps and publication state. It does not write Findings, load
  Evidence maps, or expose review/curation endpoints. Stage execution remains
  in `researchWorkItems.ts`.

- `workspaceGraph.ts`
  Workspace graph root, one-hop neighbor pages and typed node details. Source
  links identify the parsed version; only citations include excerpts.
- `experimentPlans.ts`
  Objective-scoped, human-authored experiment-plan drafts. Historical plans
  may retain source provenance returned by the API.
- `i18n.ts`
  Shared labels for active routes and states. The selected language also updates
  the document language for assistive technology.
- `permissions.ts`, `PermissionGate.svelte`
  Account-scoped effective permissions from `/user-api/v1/me/permissions` and
  the administration content gate. The application layout owns subscription
  setup/teardown; subject changes invalidate pending responses and clear codes.
  Permission outages offer retry, missing grants show access denied, and expired
  sessions clear authentication. Codes stay in memory and are refreshed on
  administration navigation, window focus and completed management writes.
  The gate controls SPA presentation. User-service authorizes its account APIs;
  Lens independently checks model administration through the existing gRPC
  permission service.
- `Button.svelte`, `IconButton.svelte`
  Shared controls own visual variants, accessible names, disabled and busy
  states. They do not fetch data, decide permissions, or contain research
  domain logic. Use `Button` for labeled actions and `IconButton` for compact
  icon actions that need a tooltip or explicit `aria-label`.

There is one browser contract. Do not add alternate API origins, compatibility
normalizers, or parallel Objective result types.

`authState.ts` owns browser authentication state, cross-tab invalidation, and
user-scoped storage cleanup without making network requests. `auth.ts` owns
login, logout, current-session, email challenge, registration, recovery and
self-service password requests. It updates session state only after the
appropriate server result, and serializes login after pending requests that
clear the Cookie. `api.ts`
imports invalidation directly from `authState.ts`, so the base request helper
does not depend on the network auth module.
