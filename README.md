# SwiftDrop

SwiftDrop is a university courier and delivery management system built as a set of microservices. Customers and merchants book and track deliveries, dispatchers assign them to couriers, and couriers report delivery progress.

SwiftDrop supports email/password and Google sign-in, JWTs and role-based access through the API Gateway. Each signed-in workspace includes an AI assistant for delivery questions and help using the site.

## Technology stack

| Area | Technology |
|---|---|
| Frontend | React 19, Vite, React Router, Vitest and Testing Library, ESLint |
| Backend services | Java 21, Spring Boot 4.1, Spring Web MVC, Spring Data JPA, Flyway, Maven (wrapper per service) |
| AI Assistant | Python 3.12+, FastAPI, Google Gemini |
| API Gateway | Spring Cloud Gateway (WebFlux) |
| Security | Spring Security; JWT (HMAC) issued by the Identity Service and verified by every service; Google OpenID Connect with PKCE |
| Data | PostgreSQL 18, one database per service |
| Messaging | RabbitMQ 4, prepared for events |
| Local infrastructure | Docker Compose |
| Tests | JUnit 5, Mockito, Testcontainers |

## Monorepo architecture

```text
swiftdrop/
├── frontend/                 React application for every role
├── backend/
│   ├── api-gateway/          single entry point for the frontend
│   ├── ai-service/           role-aware delivery assistant
│   ├── identity-service/     authentication, users, roles; issues JWTs
│   ├── parcel-service/
│   ├── merchant-service/
│   ├── courier-service/
│   ├── dispatch-service/
│   ├── pricing-service/
│   └── notification-service/ internal only, no Gateway route
├── infrastructure/
│   ├── docker/
│   │   ├── postgres/init/    creates each service's database and user
│   │   └── rabbitmq/
│   └── scripts/              run-service.sh, test-backend.sh
├── contracts/
│   ├── openapi/              REST API contracts and conventions
│   └── events/               RabbitMQ event contracts and conventions
├── docker-compose.yml        PostgreSQL and RabbitMQ for local development
├── .env.example              every environment variable, with placeholders
└── README.md
```

```text
Browser -> frontend (:3000)
              |
              v
         API Gateway (:8080) --> Identity (:8081)  --> identity_db
                             --> Parcel (:8082)    --> parcel_db
                             --> Merchant (:8083)  --> merchant_db
                             --> Courier (:8084)   --> courier_db
                             --> Dispatch (:8085)  --> dispatch_db
                             --> Pricing (:8086)   --> pricing_db
                             --> AI Assistant (:8088)
                                 Notification (:8087, internal) --> notification_db

         Services publish and consume events through RabbitMQ (:5672).
```

- Each Java service is an independent Maven project with its own wrapper, build and tests.
- Each service that stores domain data owns its database and connects with its own database user.

## Services, ownership and databases

| Service | Owns | Port | Database (DB user) | Gateway prefix |
|---|---|---:|---|---|
| API Gateway | Single entry point for the frontend; routing and CORS | 8080 | none | (entry point) |
| Identity | Authentication, Google OAuth, issuing JWTs, user profiles, roles and permissions | 8081 | `identity_db` (`swiftdrop`) | `/api/auth`, `/api/users`, Google sign-in redirects |
| Parcel | Parcel creation, tracking, status, status history | 8082 | `parcel_db` (`parcel_service`) | `/api/parcels/**` |
| Merchant | Merchant registration, admin approval, merchant API credentials, merchant orders, webhook configuration | 8083 | `merchant_db` (`merchant_service`) | `/api/merchants/**` |
| Courier | Courier profiles, availability, visibility of assigned deliveries, delivery status updates | 8084 | `courier_db` (`courier_service`) | `/api/couriers/**` |
| Dispatch | Courier assignment, dispatch management, delivery zones | 8085 | `dispatch_db` (`dispatch_service`) | `/api/dispatch/**` |
| Pricing | Pricing rules, zone-based pricing, delivery cost calculation | 8086 | `pricing_db` (`pricing_service`) | `/api/pricing/**` |
| Notification | Email notifications, parcel status notifications, merchant webhook delivery and retries | 8087 | `notification_db` (`notification_service`) | none: internal only |
| AI Assistant | Website guidance, parcel tracking, delivery quotes and role-specific dashboard lookups | 8088 | none | `/api/ai/chat` |

If a feature seems to belong to two services, it belongs to the service that owns the data it changes. Agree on it in `contracts/` before building it.

Spring Boot services expose `GET /actuator/health` on their own ports. The AI Assistant exposes `GET /health` on port 8088. A service with a database reports `UP` only when its database is reachable. The Gateway's health covers only the Gateway itself, not the services behind it. No other actuator endpoint is exposed.

### AI Assistant

Open **Ask assistant** in the lower-right corner of any active role's workspace. All five roles can ask how to use their pages, track a parcel by number or estimate a delivery fee. For a quote, the assistant asks for any missing pickup city, delivery city, weight, service type or parcel size.

| Role | Example question |
|---|---|
| Customer | “How do I cancel a delivery I booked?” |
| Merchant | “What are my five most recent orders?” |
| Courier | “Which deliveries are assigned to me today?” |
| Dispatcher | “Which parcels in Kandy are waiting for a courier?” |
| Admin | “How many merchant and courier applications are pending?” |

The frontend sends the message and recent conversation to `POST /api/ai/chat` through the Gateway. The AI service verifies the user's JWT and offers Gemini only the tools permitted for that role. Tracking and quotes come directly from Parcel and Pricing. Dashboard lookups go through the Gateway with the user's token. For actions such as cancelling a delivery or assigning a courier, the assistant guides the user to the relevant screen.

For local development, set `GEMINI_API_KEY` and the same `JWT_SECRET` used by Identity in the repository root's `.env`. Start the AI service in a separate terminal from the repository root using Python 3.12 or later.

```sh
cd backend/ai-service
python3 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/python -m uvicorn app.main:app --env-file ../../.env --port 8088
```

## How services communicate

| From | To | How |
|---|---|---|
| Browser | API Gateway only | HTTPS/HTTP with the user's JWT |
| API Gateway | Identity, Parcel, Merchant, Courier, Dispatch, Pricing, AI Assistant | Forwards each path prefix unchanged |
| AI Assistant | Dashboard APIs | Through the Gateway, forwarding the caller's `Authorization` header |
| Service-to-service calls | Domain APIs | Typically direct to the owning service's port with the caller's `Authorization` header |
| Any service | Other services, asynchronously | Events through RabbitMQ (`contracts/events`) |
| Notification | (receives work) | Only from events and backend calls; never from the browser |

Rules:

- **A service never reads or writes another service's database.** It asks the owning service through its API, or keeps its own copy of the data it needs, updated from that service's events.
- Use a REST call when you need an answer now (for example, a price quote while creating a parcel). Use an event to tell others that something happened (for example, a parcel status change that should trigger a notification).
- Describe every REST API in `contracts/openapi` and every event in `contracts/events` before or together with its implementation.
- Avoid call cycles between services; if two services need each other synchronously, raise it with both teams.

## Authentication and authorization

### Who does what

- **Identity Service issues JWTs** (`POST /api/auth/login`, `POST /api/auth/google/exchange`, `POST /api/auth/refresh`). It is the only service that signs tokens.
- **Every protected service verifies JWTs itself** with the shared `JWT_SECRET`. Spring services configure verification in `config/SecurityConfig.java`. The AI service verifies tokens in [app/security.py](backend/ai-service/app/security.py).
- **Every service enforces its own role rules.** Spring endpoints use `@PreAuthorize`. The AI service checks the signed-in role before executing a tool.
- **The API Gateway checks the token first**, as an extra layer, never as the only one (see [The API Gateway](#the-api-gateway) below). Services still verify every token themselves.

### The token

The access token is a JWT signed with HMAC (`JWT_SECRET`, at least 32 random bytes), valid for `JWT_EXPIRATION_MS` (15 minutes by default). It carries:

| Claim | Meaning |
|---|---|
| `sub` | User id (as a string) |
| `email` | User's email |
| `role` | `CUSTOMER`, `MERCHANT`, `COURIER`, `DISPATCHER` or `ADMIN` (exactly one) |
| `status` | Account status when issued: `ACTIVE`, `PENDING_APPROVAL`, ... A role grants access only while `ACTIVE` |
| `ver` | Token version (bumped on logout, password or role change; checked by the Identity Service) |
| `iat`, `exp` | Issued at and expiry |

Each domain service accepts a token only if the signature is valid, it has not expired, and it has `sub` and `role`. The role becomes the Spring Security authority `ROLE_<role>`. All services must use the same `JWT_SECRET`; `run-service.sh` loads it from `.env`.

### The API Gateway

Every browser and merchant request enters through the gateway (`http://localhost:8080`). Its `JwtAuthenticationGlobalFilter` (`backend/api-gateway/.../security/`) runs before routing:

1. It **removes** any `X-User-Id`, `X-User-Role` or `X-User-Status` header the client sent.
2. On an **open path** the request passes without a token. If a valid token is present anyway, the headers below are still added. Open paths (`GatewayAccessRules`):
   - `POST /api/auth/register`, `/register/merchant`, `/register/courier`, `/login`, `/google/exchange`, `/refresh`, `/password-reset/request`, `/password-reset/confirm`
   - `/oauth2/authorization/google`, `/login/oauth2/code/google` (Google sign-in redirects)
   - `GET /api/parcels/track/{trackingNumber}` (public tracking)
   - `GET /api/notifications/parcels/{trackingNumber}/stream` (public live status)
   - `/api/merchants/integration/**` (merchant order API: authenticated by `X-API-Key` in the Merchant Service instead)
3. On **every other routed path** it needs a valid user access token in `Authorization: Bearer <token>`, otherwise `401`. Only `GET /api/notifications/stream` may send it as `?access_token=` instead, because the browser's `EventSource` cannot set headers.
4. `/api/admin/**` also needs role `ADMIN` on an active account, otherwise `403`. Finer role rules stay in each service.
5. It then forwards the request with the original `Authorization` header plus:

| Header | Value |
|---|---|
| `X-User-Id` | the token's `sub` (numeric user id) |
| `X-User-Role` | the token's `role` |
| `X-User-Status` | the token's `status`, when present |

**How to read the user in a service:** keep using the verified token (`@AuthenticationPrincipal Jwt jwt`, then `jwt.getSubject()` and `jwt.getClaimAsString("role")`). The `X-User-*` headers are only trustworthy on requests that came through the gateway. Services are also reachable directly (service-to-service calls and local development), so they must never authorize on these headers alone. Use them only for logging or tracing.

Service-only tokens (those with an audience or a `purpose` claim, such as the 60-second merchant order integration token) are refused at the gateway. They are only valid on direct service-to-service calls. `/internal/**` endpoints have no gateway route.

Long-lived Server-Sent Events streams pass through: the gateway sets no response timeout.

### Refresh tokens

Login, Google sign-in and password change return a refresh token next to the access token:

```json
{
  "accessToken": "<JWT>",
  "tokenType": "Bearer",
  "expiresIn": 900,
  "refreshToken": "<opaque random string>",
  "refreshExpiresIn": 86400,
  "user": { "id": 1, "name": "...", "email": "...", "role": "CUSTOMER", "status": "ACTIVE", "...": "..." }
}
```

`POST /api/auth/login` takes an optional `"rememberMe": true`, which makes the refresh token last `JWT_REFRESH_REMEMBER_ME_EXPIRATION_MS` (30 days by default) instead of `JWT_REFRESH_EXPIRATION_MS` (24 hours). The lifetime counts from sign-in; refreshing does not extend it.

`POST /api/auth/refresh` (public, no `Authorization` header) with `{"refreshToken": "..."}` returns the same response shape with a new access token and a **new** refresh token. Replace both. Errors: `400` "Invalid request data" for a missing token, `401` "Session has expired. Please sign in again" for an unknown, used, expired or revoked one.

Rules (Identity Service, `RefreshTokenService`):

- A refresh token is opaque (256 random bits), not a JWT; only its SHA-256 hash is stored (`refresh_tokens` table). Domain services never see it.
- **Rotation and reuse detection:** each refresh token works once. Presenting a used token again, at any time, is treated as theft: every token from that sign-in is revoked, so whichever of the thief and the real user refreshed first is cut off too. The user's other sign-ins (other devices) are not affected. Each such event is logged as a warning.
- **No false alarms from the frontend:** requests in one tab share a single refresh, and tabs take turns through a Web Lock (`swiftdrop.refresh`). A tab that waited while another tab renewed the shared session uses the new tokens instead of sending the old one. Two cases still end the sign-in, failing safe: a refresh whose response was lost in the network and is retried with the old token, and a duplicated tab of a session without "Remember me" (the browser copies its storage) refreshing in both tabs.
- **Revocation:** a refresh token is bound to the user's token version. Logout, password change, password reset, and an admin changing the user's role or status all end refresh as well as access tokens. A suspended or disabled account cannot refresh.
- Refreshing does not invalidate access tokens already issued; they expire on their own (`JWT_EXPIRATION_MS`).

Frontend (`frontend/src/services/apiClient.js`): the refresh token is kept next to the access token (sessionStorage, or localStorage with "Remember me"). An authenticated `request()` renews an expired access token before sending, and retries once after a `401`. Concurrent requests share one refresh. If the refresh token is refused, the session ends and the user is sent to the login page with a "session expired" notice; if the server is unreachable, the session is kept and retried. `AuthContext` also renews the token when it expires. Pages never call the refresh endpoint themselves.

### Security rules for developers

1. Every endpoint requires a valid token by default. The only public endpoint in a domain service is `GET /actuator/health`. Making anything else public needs a change to that service's `SecurityConfig` and a review.
2. Put `@PreAuthorize` on every controller method that should not be open to every signed-in role.
3. A role is not enough when data belongs to someone. Check ownership too: a customer may read only their own parcels, so compare the parcel's owner with `jwt.getSubject()`.
4. Take the user id and role only from the verified token, never from the request body, query parameters or custom headers.
5. Never sign tokens outside the Identity Service, even though other services know `JWT_SECRET`.
6. When calling another service on behalf of a user, forward the incoming `Authorization` header unchanged.
7. Error bodies are `{"error": "<message>"}`: `401` "Authentication is required" or "Invalid or expired access token", `403` "Access is denied". Never return stack traces or internal details.
8. A new public endpoint must be added to `permitAll` in the service **and** to `GatewayAccessRules` in the gateway, or the gateway will answer `401`.

Known limitations (decided by the team before production):

- The Identity Service checks the user's current status and role on every request. Other services cannot, so a token stays usable in them until it expires even if the account is suspended or its role changes. Keep `JWT_EXPIRATION_MS` short.
- Because the secret is shared, any service could technically sign tokens. Moving to asymmetric keys (Identity signs with a private key, services verify with the public key) would remove that risk.
- Service-to-service calls that are not on behalf of a user (for example, from a scheduled job) have no credentials yet. Prefer events for those until a service credential scheme is agreed.

### Roles in the Identity Service

- Public registration (`POST /api/auth/register`) always creates an `ACTIVE` `CUSTOMER`. Any `role`, `status`, or similar fields in the request JSON are ignored.
- On every protected request the Identity Service reloads the user from the database and rejects the token with `401` if the account is not `ACTIVE` or if the email or role no longer matches the token. A user whose role changes must sign in again.
- The Spring Security authority is always `ROLE_<role>` taken from the current database record, never from request data.
- Method-level authorization is enabled (`@EnableMethodSecurity`), so endpoints can be restricted with, for example, `@PreAuthorize("hasRole('MERCHANT')")`.
- `GET /api/users/me` returns only `id`, `name`, `email`, `role`, `status`, and `createdAt`; password hashes are never returned.

The first `ADMIN` is created once from `ADMIN_BOOTSTRAP_EMAIL`,
`ADMIN_BOOTSTRAP_PASSWORD` and optional `ADMIN_BOOTSTRAP_NAME`. Set both required
values for the first Identity Service start, verify login, then remove them from
the environment. The password must be 12–72 characters. Bootstrap never resets
an existing administrator and fails startup if that email belongs to a non-admin.

An authenticated administrator creates active `DISPATCHER` or additional
`ADMIN` accounts with `POST /api/admin/users`; there is no public staff
registration endpoint. Merchant and courier accounts use their public application
flows and remain pending until approved. The current admin API can retrieve a
single user by ID but does not provide a list-users endpoint.

## Creating a new API endpoint

Example: a merchant-only endpoint in the Merchant Service. The names are illustrative; design the real API in `contracts/openapi/merchant-service.yaml` first.

1. **Contract.** Add the operation to `contracts/openapi/<service>.yaml`, including the roles that may call it. Paths start with the service's Gateway prefix, so the Gateway already routes them.
2. **Request and response DTOs** as records in `dto/request` and `dto/response`, with Bean Validation on requests. Never return entities directly.
3. **Controller** in `controller/`, protected by a role, taking the user from the token:

   ```java
   @RestController
   @RequestMapping("/api/merchants")
   class WebhookController {

       private final WebhookService webhooks;

       WebhookController(WebhookService webhooks) {
           this.webhooks = webhooks;
       }

       @PutMapping("/me/webhook")
       @PreAuthorize("hasRole('MERCHANT')")
       WebhookResponse configure(@Valid @RequestBody WebhookRequest request,
               @AuthenticationPrincipal Jwt jwt) {
           long userId = Long.parseLong(jwt.getSubject());   // never from the request body
           return webhooks.configure(userId, request);
       }
   }
   ```

   `SecurityConfig` has already rejected requests without a valid token (`401`); `@PreAuthorize` rejects other roles (`403`). Use `hasAnyRole('MERCHANT', 'ADMIN')` for several roles, and check ownership in the service layer.
4. **Business logic** in `service/`, persistence in `entity/` and `repository/`, with a Flyway migration in `src/main/resources/db/migration`.
5. **Errors:** throw your own exceptions from `exception/` and map them to `{"error": "..."}` in a `@RestControllerAdvice` there.
6. **Tests:** follow `config/SecurityConfigTest` in any domain service. It signs tokens exactly as the Identity Service does and shows how to test `401`, `403` and the allowed role with MockMvc, without a database.
7. **Frontend:** call it through a module in `frontend/src/services/` using `apiClient.js`, for example `request('/api/merchants/me/webhook', { method: 'PUT', body, auth: true })`; `auth: true` attaches the stored token.

## Adding RabbitMQ events

No events exist yet. When the first one is needed:

1. **Contract.** Describe the event in `contracts/events/<domain>.<event>.v1.schema.json` (for example `parcel.status-changed.v1.schema.json`), following `contracts/events/README.md`.
2. **Dependency.** Add `spring-boot-starter-amqp` to the publishing and consuming services. Their health checks then also report RabbitMQ.
3. **Configuration** in each of those services' `application.properties`:

   ```properties
   spring.rabbitmq.host=${RABBITMQ_HOST:localhost}
   spring.rabbitmq.port=${RABBITMQ_PORT:5672}
   spring.rabbitmq.username=${RABBITMQ_USER:swiftdrop}
   spring.rabbitmq.password=${RABBITMQ_PASSWORD}
   ```

4. **Publishing.** Publish to the topic exchange `swiftdrop.events` with the event name as routing key, only after the database transaction that caused it has committed (for example from a `@TransactionalEventListener(phase = AFTER_COMMIT)`).
5. **Consuming.** Each consumer declares its own durable queue, `<service>.<event>`, bound to `swiftdrop.events` with the routing keys it needs. Handlers must tolerate receiving the same event twice.
6. **Tests.** Use Testcontainers' RabbitMQ module, like the PostgreSQL tests.

## Frontend structure

One React application serves every role; routes and the user's role decide what is shown.

```text
frontend/src/
├── components/   shared UI and route guards (Button, FormField, ProtectedRoute, ...)
├── context/      AuthContext: session state, login, Google sign-in, logout
├── hooks/        shared React hooks
├── layouts/      AppLayout (signed in), AuthLayout (sign-in and status pages)
├── pages/
│   ├── auth/  customer/  merchant/  courier/  dispatcher/  admin/
├── services/     API client, auth and Google sign-in, token storage, config
├── utils/        framework-independent helpers (for example postLoginPath)
└── assets/       images and other static files imported by components
```

All API calls go through `services/apiClient.js` to the API Gateway, which attaches the stored token when called with `{ auth: true }`. Add a service module per backend domain (for example `services/parcelService.js`) rather than calling `fetch` from pages.

## Prerequisites

- Java 21
- Node.js 20.19+ or 22.12+
- Docker with Docker Compose, for PostgreSQL and RabbitMQ and for the database tests
- Git

## Local development setup

1. **Root environment file.** Copy it and fill in every placeholder:

   ```bash
   cp .env.example .env
   ```

   - `JWT_SECRET`: a Base64 secret of at least 32 random bytes, for example `openssl rand -base64 32`. Every service uses the same value.
   - `POSTGRES_PASSWORD` and `DB_PASSWORD` must be the same; the Identity Service connects as `POSTGRES_USER`.
   - Give each `*_DB_PASSWORD` and `RABBITMQ_PASSWORD` its own value, for example `openssl rand -base64 24`.
   - The API Gateway needs only `GATEWAY_PORT`, `FRONTEND_ORIGIN` and the `*_SERVICE_URL` values; it needs no database credentials or JWT secret.
   - `.env` is ignored by Git. Never commit it, and never put secrets in `.env.example`.

2. **Frontend environment file:**

   ```bash
   cp frontend/.env.example frontend/.env.local
   ```

   | Variable | Default | Purpose |
   |---|---|---|
   | `VITE_API_BASE_URL` | `http://localhost:8080` | API Gateway URL used by the browser |
   | `VITE_GOOGLE_LOGIN_ENABLED` | `false` | Shows "Continue with Google" when exactly `true` |

   `VITE_` variables are embedded in the browser bundle, so they must never hold secrets. The frontend does not read the root `.env`.

3. **PostgreSQL and RabbitMQ:**

   ```bash
   docker compose up -d                # or: docker compose up -d postgres
   docker compose ps                   # wait for "healthy"
   ```

   On first start, `infrastructure/docker/postgres/init` creates every service database and its user from the passwords in `.env`. It runs only while the data volume is empty; after changing a database password, run `docker compose down -v` (this deletes all local data) and start again. RabbitMQ's management UI is at http://localhost:15672 (`RABBITMQ_USER` / `RABBITMQ_PASSWORD`).

### Connecting to PostgreSQL

The container listens on port 5432 inside Docker and is published on the host at `POSTGRES_PORT`, 5433 by default, so it does not clash with a PostgreSQL installed on the machine.

| Where the client runs | Host | Port | Set in |
|---|---|---|---|
| On your machine: `mvnw spring-boot:run`, `run-service.sh`, IDE, `psql` | `localhost` | `5433` (`POSTGRES_PORT`) | root `.env` (the defaults) |
| Inside the Compose network (a future containerised service, or `docker compose exec`) | `postgres` | `5432` | that container's environment: `POSTGRES_HOST=postgres`, `POSTGRES_PORT=5432` |

```bash
psql -h localhost -p 5433 -U parcel_service parcel_db          # from your machine
docker compose exec postgres psql -U swiftdrop identity_db     # inside the container
```

Every service builds its JDBC URL from `POSTGRES_HOST` and `POSTGRES_PORT`, so changing them in `.env` moves all services at once. Database tests do not use either; Testcontainers starts its own PostgreSQL.

## Starting everything at once

`infrastructure/scripts/run-all.sh` starts the seven backend services, the API Gateway and the frontend in one terminal. In local mode it first runs `docker compose up -d --wait`. It writes each part's output to `logs/<name>.log` (ignored by Git), waits until every part answers, and stops them all on `Ctrl+C`:

```bash
infrastructure/scripts/run-all.sh                    # local Docker PostgreSQL
DB_PROFILE=rds infrastructure/scripts/run-all.sh     # AWS RDS (RDS_* values in .env; Docker not started)
infrastructure/scripts/run-all.sh identity-service api-gateway frontend   # only some parts
```

Before starting anything, it refuses if a port is already in use and, with `DB_PROFILE=rds`, checks the `RDS_*` settings for every service. All nine parts need about 2–3 GB of memory.

## Starting only what you need

Spring Boot does not read the root `.env` itself. `infrastructure/scripts/run-service.sh` loads it and starts one service; run each in its own terminal from the repository root:

```bash
infrastructure/scripts/run-service.sh identity-service
infrastructure/scripts/run-service.sh parcel-service
```

Variables already set in your shell take precedence over `.env`. To run a service against AWS RDS instead of Docker, use `DB_PROFILE=rds` (see "Running the services against AWS RDS").

| You are working on | Start |
|---|---|
| Frontend sign-in and profile | `postgres`, `identity-service`, `api-gateway`, frontend |
| A domain service's API (for example Parcel) | `postgres`, `identity-service` (to get tokens), your service; add `api-gateway` and the frontend to use it from the browser |
| A feature that calls another service | the above, plus the service you call |
| Events | the above, plus `docker compose up -d rabbitmq` and every service involved |

Each running Java service uses roughly 200–300 MB of memory, so start only what you need.

Without the script, load the variables yourself:

```bash
set -a; source .env; set +a
cd backend/parcel-service
./mvnw spring-boot:run
```

Frontend, at http://localhost:3000:

```bash
cd frontend
npm install
npm run dev
```

Stop a service with `Ctrl+C`, and the infrastructure with `docker compose stop`. Restart `npm run dev`, or rebuild, after changing `frontend/.env.local`.

Check that a service is up, and call a protected endpoint with a token:

```bash
curl http://localhost:8082/actuator/health      # {"status":"UP",...}

TOKEN="$(curl -s -X POST http://localhost:8080/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"email":"gateway@example.com","password":"SecurePass123!"}' | jq -r '.accessToken')"

curl -i http://localhost:8080/api/users/me -H "Authorization: Bearer $TOKEN"
```

Create that account first with `POST /api/auth/register` (`{"name": "...", "email": "...", "password": "..."}`).

## Running the services against AWS RDS

> **Team database.** The RDS databases are used by the whole team. With the `rds` profile a service **applies its pending Flyway migrations on startup**, for everyone. Start a service against RDS only from a branch whose migrations have been merged under the team's agreed process; develop and test new migrations against Docker or Testcontainers first. Never run `flyway clean`, drop a database or table, or delete other people's data.

By default every service uses the local Docker PostgreSQL. The opt-in Spring profile `rds` (`src/main/resources/application-rds.properties` in each service) connects it instead to the team's AWS RDS PostgreSQL instance (`ap-south-1`).

### One instance, seven databases

The RDS instance holds **seven independent PostgreSQL databases, one per microservice**, each owned by its own login user with its own password. All services connect to the same endpoint and port, but each one uses a different database name and user:

| Service | Database | User | Port | Migrations | Tables after the first start (`public` schema) |
|---|---|---|---|---|---|
| identity-service | `identity_db` | `identity_user` | 8081 | V1, V2 | `users`, `user_identities`, `oauth_login_codes` |
| parcel-service | `parcel_db` | `parcel_user` | 8082 | V1 | `parcels`, `parcel_status_history` |
| merchant-service | `merchant_db` | `merchant_user` | 8083 | none yet | none yet |
| courier-service | `courier_db` | `courier_user` | 8084 | none yet | none yet |
| dispatch-service | `dispatch_db` | `dispatch_user` | 8085 | none yet | none yet |
| pricing-service | `pricing_db` | `pricing_user` | 8086 | none yet | none yet |
| notification-service | `notification_db` | `notification_user` | 8087 | none yet | none yet |

Every database also holds its own `public.flyway_schema_history`. The API Gateway has no database.

Why this layout:

- **Database per service.** A microservice owns its data. With its own database and credentials, a service cannot read or change another service's tables, even by mistake, and a bad migration only affects one database. Services share data only through their APIs (and later events), exactly as with the local Docker setup, which already uses one database per service.
- **One instance.** A single small instance (`db.t4g.micro`) keeps the cost of a university project low; separate instances per service would add cost without changing how the code works.
- **`public` schema.** Because each database belongs to one service, there is no need for per-service schemas: tables live in the standard `public` schema, as they do locally. (Earlier, all services shared one database, `swiftdrop_dev`, with one schema each. That database is left untouched as a fallback, but no service uses it any more.)

What the profile does, identically in every service:

- Connects to `jdbc:postgresql://${DB_HOST}:${DB_PORT}/${DB_NAME}?sslmode=require` as `DB_USERNAME`. Every connection, including Flyway's, is encrypted with TLS, and the driver refuses to connect without it. **The server certificate is not verified**: traffic cannot be read in transit, but a client would not detect an attacker impersonating the server. No CA certificate is needed.
- Flyway keeps its history in `public.flyway_schema_history` and runs the service's migrations in `public`; Hibernate validates (`ddl-auto=validate`) and queries `public` and never creates or alters tables.
- Baselining is off: if a database already contains tables but no Flyway history, startup fails instead of skipping the first migration.
- A pool of at most 2 connections per service, closed after 2 minutes idle: one developer running all seven services uses at most 14 of the instance's connections, so start only the services you need.

### 1. Set the RDS values in `.env`

All settings live in the one root **`.env`**. Its last section, *AWS RDS* (copied from `.env.example`), holds the RDS endpoint, port, database names and usernames under `RDS_*` names. Fill in the seven `RDS_*_DB_PASSWORD` values (ask the team; every service has a different password), for example:

```env
RDS_IDENTITY_DB_NAME=identity_db
RDS_IDENTITY_DB_USERNAME=identity_user
RDS_IDENTITY_DB_PASSWORD=<identity_user's password>
```

You only need the passwords of the services you will run. The `RDS_` prefix keeps them apart from the local Docker passwords in the same file (`PARCEL_DB_PASSWORD` and so on), which have the same service names but different values. `.env` is ignored by Git: **never commit it, never put a real password in `.env.example`, and never paste passwords into issues, chat or screenshots.**

*Upgrading from a separate `.env.rds`:* move its lines into `.env` with `RDS_` added to every name (`DB_HOST` becomes `RDS_DB_HOST`, `PARCEL_DB_PASSWORD` becomes `RDS_PARCEL_DB_PASSWORD`), then delete `.env.rds`. Until you do, the scripts still read `.env.rds` whenever `.env` has no `RDS_DB_HOST`, and print a note saying so.

### 2. Run a service against RDS

Set `DB_PROFILE=rds` for the run. Use one terminal per service, from the repository root:

```bash
DB_PROFILE=rds infrastructure/scripts/run-service.sh identity-service       # :8081
DB_PROFILE=rds infrastructure/scripts/run-service.sh parcel-service         # :8082
DB_PROFILE=rds infrastructure/scripts/run-service.sh merchant-service       # :8083
DB_PROFILE=rds infrastructure/scripts/run-service.sh courier-service        # :8084
DB_PROFILE=rds infrastructure/scripts/run-service.sh dispatch-service       # :8085
DB_PROFILE=rds infrastructure/scripts/run-service.sh pricing-service        # :8086
DB_PROFILE=rds infrastructure/scripts/run-service.sh notification-service   # :8087
```

With `DB_PROFILE=rds`, `run-service.sh`:

1. loads `.env`, then **discards its local Docker database variables** (`PARCEL_DB_PASSWORD` and so on) and uses the `RDS_*` ones instead;
2. copies the selected service's `RDS_<SERVICE>_DB_NAME`, `RDS_<SERVICE>_DB_USERNAME` and `RDS_<SERVICE>_DB_PASSWORD` into the `DB_NAME`, `DB_USERNAME` and `DB_PASSWORD` that `application-rds.properties` reads (and `RDS_DB_HOST` / `RDS_DB_PORT` into `DB_HOST` / `DB_PORT`), and passes no other service's credentials, and no `RDS_*` variable, to the Java process;
3. checks that every value is set and that the database name is the service's own, then activates the Spring profile `rds` and prints the host, database and user it will use (never the password).

Variables exported in your shell still win over `.env`, so you can, for example, enter a password for one run without storing it: `read -rsp 'Parcel DB password: ' RDS_PARCEL_DB_PASSWORD; echo; export RDS_PARCEL_DB_PASSWORD`. To see which database and user a service would use without starting it, add `DRY_RUN=1`:

```bash
DRY_RUN=1 DB_PROFILE=rds infrastructure/scripts/run-service.sh parcel-service
```

Do not start a service with `SPRING_PROFILES_ACTIVE=rds` alone: the script refuses, because the database settings would then be the local Docker ones. From an IDE, add `SPRING_PROFILES_ACTIVE=rds` plus that service's `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USERNAME` and `DB_PASSWORD` (its `RDS_*` values from `.env`) to the run configuration's environment. Outbound port 5432 must be allowed by your network.

### Running locally with Docker instead

Without `DB_PROFILE`, nothing changes: the script uses the local Docker values in `.env` and the Docker PostgreSQL, and ignores every `RDS_*` variable:

```bash
docker compose up -d postgres
infrastructure/scripts/run-service.sh identity-service
```

`docker compose` only uses the local (un-prefixed) passwords, so the `RDS_*` values never affect the local containers. A service running in `rds` mode does not need the Docker `postgres` container.

### 3. Check the active profile and connection in the logs

When the service starts, look for:

- the script's summary, for example `parcel-service against AWS RDS (Spring profile 'rds')` followed by `database: parcel_db` and `user: parcel_user`;
- Spring's `The following 1 profile is active: "rds"` (no such line, or `No active profile set`, means it is using the local database);
- Flyway's connection line naming the service's own database, for example `Database: jdbc:postgresql://swiftdrop-postgres-dev...:5432/parcel_db?sslmode=require (PostgreSQL 1x.x)`, followed by `Successfully validated ... migrations` and `Schema "public" is up to date` (or the migrations it applied).

Then `curl http://localhost:<port>/actuator/health` returns `{"status":"UP"}`. Common failures: `password authentication failed for user "parcel_user"` (wrong `RDS_PARCEL_DB_PASSWORD` in `.env`), `missing or empty for parcel-service: PARCEL_DB_PASSWORD` (the script's own check: set `RDS_PARCEL_DB_PASSWORD`), `Found non-empty schema(s) "public" but no schema history table` (the database holds tables that Flyway did not create; ask the team before changing anything), or a connection timeout (network or security group).

### 4. Connect to one database in pgAdmin

Register one server per database you want to inspect, because each user can only use its own database:

1. *Register → Server*. **General**: a name such as `SwiftDrop RDS – parcel_db`.
2. **Connection**: host `RDS_DB_HOST` from `.env`, port `5432`, maintenance database the service's database (for example `parcel_db`), username its user (for example `parcel_user`); enter that user's password but do not tick *Save password* on a shared machine.
3. **Parameters** tab (pgAdmin 7+; *SSL* tab in older versions): *SSL mode* `require`.
4. Open *parcel_db → Schemas → public → Tables*: you should see the tables listed above. In the Query Tool, the migration history should show the migrations as `SQL` (not `BASELINE`):

   ```sql
   SELECT version, description, type, success FROM public.flyway_schema_history ORDER BY installed_rank;
   ```

Tests never use RDS: they start their own PostgreSQL with Testcontainers. Each service's `RdsProfileStartupTest` runs its real `rds` profile against such a container standing in for its own database, to check that Flyway and Hibernate use only `public`, that the profile resolves to the service's database and user, and that a non-empty database without Flyway history is rejected rather than baselined.

## Google sign-in (optional)

Google sign-in is off unless it is configured. Without it, email/password sign-in works as before and the Google endpoints redirect back with `#error=google_unavailable`.

1. In Google Cloud Console, create an OAuth client of type *Web application* with this authorized redirect URI (the API Gateway, not the Identity Service or the frontend):

   ```text
   http://localhost:8080/login/oauth2/code/google
   ```

2. Set both `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` in the root `.env`, then restart the Identity Service. It refuses to start when only one of the two is set. Keep both values out of the frontend and out of tracked files. Google's downloaded `client_secret_*.json` files are ignored by Git.
3. Set `VITE_GOOGLE_LOGIN_ENABLED=true` in `frontend/.env.local` and restart the frontend. Enable this only when the backend is configured; otherwise users see "Google sign-in is not available right now".

`GOOGLE_REDIRECT_URI` overrides the default redirect URI. It must match the console exactly and keep the path `/login/oauth2/code/google`, which the Gateway routes to the Identity Service.

| Variable | Where | Purpose |
|---|---|---|
| `GOOGLE_CLIENT_ID` | root `.env` | Google OAuth client ID; enables Google sign-in |
| `GOOGLE_CLIENT_SECRET` | root `.env` | Google OAuth client secret; required with the ID |
| `GOOGLE_REDIRECT_URI` | root `.env` | Optional; defaults to the URI above |
| `FRONTEND_ORIGIN` | root `.env` | Where the browser returns after Google, and the Gateway's allowed CORS origin |
| `VITE_GOOGLE_LOGIN_ENABLED` | `frontend/.env.local` | Shows the Google button |

Flow (OpenID Connect authorization code with PKCE; no token ever appears in a URL):

1. The frontend creates a random `verifier`, keeps it in the tab, and sends the browser to `GET /oauth2/authorization/google?client_challenge=<base64url SHA-256 of verifier>`.
2. After Google, the Identity Service redirects to `FRONTEND_ORIGIN/auth/google/callback#code=<one-time code>`, or `#error=<reason>` with `email_unverified`, `account_exists`, `account_inactive`, `google_failed` or `google_unavailable`.
3. The frontend posts `{"code": "...", "verifier": "..."}` to `POST /api/auth/google/exchange` and receives the same response as `POST /api/auth/login`. Codes are single-use, expire after 60 seconds, and are useless without the verifier.

Google sign-in creates an `ACTIVE` `CUSTOMER` without a password and requires a Google-verified email. It never links to an existing SwiftDrop account: if the email is already registered, the user is sent back with `account_exists` and must sign in with their password.

## Delivery photos (AWS S3)

Couriers can attach one optional JPG or PNG photo (up to 5 MB) to any status
update. Dispatchers see it in **Ongoing deliveries** by selecting a tracking number.
Photos live in a private S3 bucket, and the browser talks to S3 directly:

1. The courier's browser asks Courier Service for an upload ticket
   (`POST /api/couriers/me/deliveries/{parcelId}/photo-uploads`). The service
   checks that the parcel is assigned to that courier and returns a `photoKey` and
   a signed PUT URL. The URL is valid for 5 minutes and only accepts the declared
   type and size.
2. The browser PUTs the file to that URL.
3. The status update carries the `photoKey`. Courier Service checks that the key
   belongs to this courier and parcel and hasn't been used, then downloads the file
   once to confirm it is a real image. If it isn't, the file is deleted.

Responses carry `photoUrl`, a signed GET URL valid for 5 minutes. Reloading the
page gets a fresh one. A photo whose update is rejected is deleted. Photos that
were uploaded but never attached to an update are deleted after 24 hours.

Setup:

- Set `AWS_REGION`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` and
  `COURIER_PHOTO_BUCKET` in the root `.env` (see `.env.example`).
  `run-service.sh` loads them for both local and RDS runs. Without
  `COURIER_PHOTO_BUCKET`, the upload endpoint answers 503 and updates without a
  photo still work.
- Bucket: block all public access and use default encryption (SSE-S3).
- CORS: allow `PUT` and `GET` from the frontend origin (`http://localhost:3000`,
  plus the deployed origin), with the `Content-Type` header allowed.
- IAM user policy: `s3:PutObject`, `s3:GetObject` and `s3:DeleteObject` on
  `arn:aws:s3:::<bucket>/proofs/*` only.

## Database migrations

Each service's database schema is managed by Flyway (`src/main/resources/db/migration` in that service), and Hibernate only validates it (`ddl-auto=validate`). Add a new `V<n>__<description>.sql` file for every schema change; never edit a migration that has already been merged.

For the Identity Service, a database created before Flyway is recorded as version 1 on first start and then migrated forward; an empty database runs every migration. With the `rds` profile, each service's migrations run in the `public` schema of its own RDS database and baselining is off (see "Running the services against AWS RDS").

## Naming conventions

| Item | Convention | Example |
|---|---|---|
| Service directory and Maven `artifactId` | `<name>-service` | `parcel-service` |
| Java package | `com.swiftdrop.<name>` | `com.swiftdrop.parcel` |
| Application class | `<Name>ServiceApplication` | `ParcelServiceApplication` |
| Port variable | `<NAME>_SERVICE_PORT` | `PARCEL_SERVICE_PORT=8082` |
| Database and user | `<name>_db`, `<name>_service` | `parcel_db`, `parcel_service` |
| Database password | `<NAME>_DB_PASSWORD` | `PARCEL_DB_PASSWORD` |
| Gateway target | `<NAME>_SERVICE_URL` | `PARCEL_SERVICE_URL` |
| Public path prefix | `/api/<plural>` | `/api/parcels` |

The Identity Service predates these conventions and keeps its package `com.swiftdrop.identity_service`, database user `swiftdrop` and password variable `DB_PASSWORD`.

## Tests

Frontend unit and integration tests (Vitest, jsdom; no backend needed), lint and production build:

```bash
cd frontend
npm test
npm run lint
npm run build
```

All backend services, each built and tested with its own Maven wrapper:

```bash
infrastructure/scripts/test-backend.sh
```

One service:

```bash
cd backend/parcel-service
./mvnw test
```

- Database tests (the Identity Service's integration tests and every domain service's context test) start PostgreSQL 18 with Testcontainers and need Docker. Without Docker they are skipped, not failed, so check the skipped count.
- Security tests (`SecurityConfigTest` in each domain service, `SecurityApiTest` in the Identity Service) need neither Docker nor a database.
- Gateway tests use an in-process mock upstream and need no running service.
- Google sign-in tests use a fake Google inside the test and no real credentials.
- Tests do not read `.env` or `frontend/.env.local`. Run backend tests in a terminal where `.env` has not been sourced, because Spring also reads exported environment variables such as `GOOGLE_CLIENT_ID`.

## Git collaboration workflow

- `main` holds released, stable code. `develop` is the integration branch that all work merges into.
- Start each piece of work on a branch from an up-to-date `develop`, named `feature/<area>-<short-description>` (for example `feature/parcel-tracking`), or `fix/<area>-<short-description>` for bug fixes.
- Keep each branch focused on one service or one feature. Changes to another team's service, to `contracts/`, to the Gateway, to any `SecurityConfig`, or to shared frontend code (`components/`, `context/`, `layouts/`, `services/apiClient.js`) need a review from the owners of that code.
- Before opening a pull request, merge or rebase the latest `develop`, and run the tests, lint and build for everything you changed.
- Open a pull request into `develop` with a short description of what changed and how it was tested. Merge only after at least one approval and with all tests passing.
- `develop` is merged into `main` through a pull request when the team agrees a release is ready.
- Never commit `.env`, `frontend/.env.local`, credentials, `target/`, `node_modules/` or `dist/`. They are ignored by `.gitignore`; check `git status` before every commit.
