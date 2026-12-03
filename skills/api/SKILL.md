---
name: api
description: Standards for adding or changing API endpoints — fit every route into the existing authentication scheme and never bypass or weaken it, define strict typed request/response contracts (Pydantic models, Rust structs with serde, TypeScript/Zod schemas, Go structs), keep handlers as thin wrappers around service-layer function calls with no business logic, and follow the project's existing router hierarchy and API layout. Use whenever adding, editing, reviewing or refactoring an API route, endpoint, handler, controller, router or HTTP/RPC interface.
---

# API

Apply these rules whenever you add or change an API endpoint. The existing codebase is the reference: read it before writing anything, and match it. These rules sit on top of any language-specific standards skill (e.g. `python-standards`); follow both.

## Workflow

### 1. Survey the existing API before writing code

Read, don't guess. Before adding a route, find and understand:

- **App entry and router tree**: where the app/server is built and how routers are mounted (FastAPI `include_router`, Flask blueprints, Django `urls.py` includes, Express/Hono `app.use`, Axum `Router::nest`/`merge`, Actix `scope`, Go `chi`/`gin` groups). Note prefixes, versioning (`/v1`), tags and shared dependencies set at each level.
- **Auth mechanism**: how identity is established (session, JWT, OAuth/OIDC, API keys, mTLS) and where it is enforced: global middleware, router-level dependencies, per-route dependencies/extractors/guards/decorators. Find the roles, scopes or permission checks in use and how they are expressed.
- **Layout conventions**: file and module naming, where schemas/DTOs live, where service functions live, how errors are mapped to responses, how pagination, filtering and IDs are represented, and how responses are wrapped (if they are).
- **The closest existing endpoint** to what you're building. Use it as the template.

If the project has no API yet, propose the layout (routers, schemas, services, auth) to the user before building it.

### 2. Decide how the endpoint fits the authentication scheme

Every new endpoint needs an explicit answer to: **who may call this, and how is that enforced?**

- Mount the route under a router that already applies the correct auth, or attach the project's existing auth dependency/guard/extractor to it. Reuse the existing mechanism; do not invent a parallel one.
- Choose the narrowest role/scope/permission that fits. If the operation acts on a specific resource, enforce ownership or tenancy (the caller may only touch resources they're allowed to), not just "is logged in".
- If the endpoint must be public (health check, login, webhook, public read), say so explicitly and why. Webhooks still verify their signature or shared secret. Public endpoints must not expose data or actions that other routes protect.
- If the existing scheme can't express what the endpoint needs (a new scope, a new role), stop and raise it with the user rather than working around it.

### 3. Never bypass or compromise authentication

These are hard rules. Do not do any of them, even temporarily, even "for testing", even if asked in passing; if the user explicitly requests one, explain the risk and ask them to confirm.

- Do not mount a route outside the authenticated router tree to dodge middleware, or add it to an auth allowlist/exclusion list without an explicit reason.
- Do not add debug, admin, internal or "backdoor" routes that skip auth, and do not gate auth on environment flags, headers, query params or hostnames that a caller can control.
- Do not trust identity or role information from the request body, query or unverified headers. Identity comes from the verified auth context only.
- Do not let a route act on behalf of another user/tenant without an explicit authorization check.
- Do not weaken token, session or signature verification (skipping expiry, audience, issuer or signature checks; accepting `alg: none`; broadening CORS with credentials to `*`).
- Do not return secrets, credentials, password hashes, tokens or internal-only fields in responses or error messages.
- Do not create a new route that reaches a protected operation through a less-protected path (e.g. a bulk or export endpoint that skips the per-item permission check).

If you find an existing route that violates these, flag it to the user with `path:line`; don't copy its pattern.

### 4. Define strict contracts

Every request and response has an explicit, typed contract using the idiomatic tool for the language. Never accept or return untyped maps/dicts/`any`/`serde_json::Value`/`interface{}` at the API boundary.

| Language / framework | Contract |
|---|---|
| Python (FastAPI, Litestar, etc.) | Pydantic v2 `BaseModel` with `extra="forbid"`; set `response_model` / return type annotations. Use `strict=False` only for string-sourced inputs like query params. |
| Python (Django REST) | Serializers with explicit `fields` (never `__all__`), or Pydantic via `django-ninja` if the project uses it. |
| Rust (Axum, Actix) | `struct`s deriving `Deserialize`/`Serialize` with `#[serde(deny_unknown_fields)]` on inputs; typed extractors (`Json<T>`, `Path<T>`, `Query<T>`); validate with `validator`/`garde` or newtypes. |
| TypeScript | Zod/Valibot/TypeBox schemas (or the framework's equivalent) parsed at the edge, with types inferred from the schema. Use `.strict()` on input objects. |
| Go | Request/response structs with JSON tags, decoded with `DisallowUnknownFields`, plus explicit validation. |
| Other | The language's strongest idiomatic equivalent. |

Contract rules:

- **Separate input and output models.** Never reuse a DB/ORM model or domain entity as the request or response schema. Output models list exactly the fields the caller may see.
- **Reject unknown fields** on input. Encode constraints in the type: lengths, ranges, formats, enums, non-empty, IDs as typed/newtype values.
- **Type path, query and header params**, not just bodies.
- **Declare error responses** in the same style as the project (error model, status codes, OpenAPI `responses`), and keep them consistent with existing endpoints.
- Contracts are public interfaces: changing one in a breaking way requires a new version or the user's sign-off.

### 5. Keep handlers thin: no business logic

A handler is a wrapper around one or more function calls. Its only jobs are:

1. Receive the validated request (the framework/contract does the parsing).
2. Get the authenticated principal and any dependencies (DB session, clients) via the project's injection mechanism.
3. Call the service/domain function(s), passing typed inputs and the principal.
4. Map the result to the response model, and map domain errors to HTTP errors.

Everything else belongs in the service/domain layer: calculations, rules, branching on business state, permission decisions beyond the route-level guard, DB queries, calls to external services, transactions, side effects. If the function you need doesn't exist, write it in the service layer (following that layer's existing conventions) and call it from the handler. A good test: the service function should be usable from a CLI, job or test with no HTTP involved.

```python
# Good: the handler is a wrapper
@router.post("/{project_id}/invites", response_model=InviteOut, status_code=201)
async def create_invite(
    project_id: ProjectId,
    body: InviteCreate,
    user: User = Depends(require_scope("projects:write")),
    service: InviteService = Depends(get_invite_service),
) -> InviteOut:
    try:
        invite = await service.create_invite(actor=user, project_id=project_id, data=body)
    except ProjectNotFound as err:
        raise HTTPException(status_code=404, detail="Project not found") from err
    return InviteOut.model_validate(invite, from_attributes=True)
```

```python
# Bad: querying, rules and side effects inside the handler
@router.post("/{project_id}/invites")
async def create_invite(project_id: int, body: dict, db=Depends(get_db)):
    project = db.query(Project).get(project_id)
    if len(project.members) >= project.plan.seat_limit:
        raise HTTPException(400, "Seat limit reached")
    invite = Invite(email=body["email"], project=project)
    db.add(invite); db.commit()
    send_email(body["email"], ...)
    return invite.__dict__
```

### 6. Follow existing router inheritance and layout

- Put the route in the router/module that owns that resource. Create a new router only when the resource is new, and mount it the same way sibling routers are mounted (same parent, prefix style, tags, shared dependencies).
- Inherit prefixes, auth and dependencies from parent routers rather than repeating or overriding them per route. Do not override a parent's auth with a weaker one.
- Match existing naming: URL style (plural nouns, kebab vs snake case), path param names, HTTP verb usage, status codes, handler function names and file names.
- Put schemas, services and error mappings where the project already puts them.
- Register new routers in the same place existing ones are registered, in the same order/style.

### 7. Test and verify

- Test through the HTTP interface: the success path, contract violations (unknown field, bad type, constraint violation → 4xx), and **auth**: unauthenticated → 401, wrong role/scope or another user's resource → 403/404 per project convention. An endpoint without auth tests is not done.
- Unit-test the business logic at the service layer, not through the handler.
- Run the project's linters, type checker and test suite. Confirm the route appears where expected in the OpenAPI/route listing if the framework produces one.

## Checklist before finishing

- [ ] I read the existing router tree, auth mechanism and a comparable endpoint first.
- [ ] The endpoint's caller, required role/scope and resource-level authorization are explicit and enforced via the existing mechanism.
- [ ] No route bypasses, weakens or sidesteps authentication; any public route is justified.
- [ ] Request and response contracts are strict, typed, separate from DB models, and reject unknown input.
- [ ] The handler only parses, calls service function(s), and maps results/errors. No business logic.
- [ ] Placement, prefixes, naming and registration match the existing layout.
- [ ] Tests cover success, invalid input and auth failures; lint, types and tests pass.

When reporting back, state the auth decision for each new endpoint (who can call it and how it's enforced) and list any existing auth problems you noticed.
