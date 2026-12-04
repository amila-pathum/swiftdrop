# Running SwiftDrop in Docker against AWS RDS

`docker-compose.app.yml` runs the whole application from the Phase 1 images:
the seven backend services, the API Gateway, the frontend, and a RabbitMQ
broker for this stack only. **There is no PostgreSQL container**: every
service uses its own database on the shared AWS RDS instance.

`docker-compose.yml` (local development PostgreSQL and RabbitMQ) and the
`infrastructure/scripts/run-*.sh` scripts are unchanged and still work as before.

> **One stack against RDS at a time.** Stop `run-all.sh` / `run-service.sh`
> with `DB_PROFILE=rds` (yours and, ideally, your teammates') before starting
> this stack. Two stacks against the same RDS take each other's outbox events
> and publish them to different RabbitMQ brokers, so some notifications and
> status updates never arrive.

## What is in the stack

| Container | Port inside | Published on the host | Database (RDS) | Needs |
|---|---:|---|---|---|
| rabbitmq | 5672, 15672 | `127.0.0.1:15673` (management UI only) | – | – |
| identity-service | 8081 | – | `identity_db` as `identity_user` | notification (emails) |
| parcel-service | 8082 | – | `parcel_db` as `parcel_user` | pricing, RabbitMQ |
| merchant-service | 8083 | – | `merchant_db` as `merchant_user` | identity, parcel, notification |
| courier-service | 8084 | – | `courier_db` as `courier_user` | identity, dispatch, parcel, RabbitMQ |
| dispatch-service | 8085 | – | `dispatch_db` as `dispatch_user` | parcel, courier, RabbitMQ |
| pricing-service | 8086 | – | `pricing_db` as `pricing_user` | – |
| notification-service | 8087 | – | `notification_db` as `notification_user` | identity, merchant, RabbitMQ, Gmail SMTP |
| api-gateway | 8080 | `127.0.0.1:8080` | – | all services |
| frontend (nginx) | 80 | `127.0.0.1:3000` | – | gateway (from the browser) |

Containers reach each other by Compose service name (`http://parcel-service:8082`,
`rabbitmq`), never `localhost`. Only the gateway, the frontend and the RabbitMQ
management UI are published, and only on 127.0.0.1.

## Prerequisites

- Docker Engine with Compose v2, and the Phase 1 images:
  `docker images 'swiftdrop-*'` lists `swiftdrop-{identity,parcel,merchant,courier,dispatch,pricing,notification,api-gateway,frontend}:local`.
  To rebuild one: `docker build -t swiftdrop-parcel:local backend/parcel-service`
  (frontend: `docker build -t swiftdrop-frontend:local --build-arg VITE_API_BASE_URL=http://localhost:8080 --build-arg VITE_GOOGLE_LOGIN_ENABLED=true frontend`).
- The root `.env` with the AWS RDS section filled in (`RDS_DB_HOST`, `RDS_DB_PORT`,
  `RDS_<SERVICE>_DB_NAME/_USERNAME/_PASSWORD`), `JWT_SECRET`, and the usual Google, mail
  and merchant settings. Check it without starting anything:
  `DRY_RUN=1 DB_PROFILE=rds infrastructure/scripts/run-service.sh parcel-service`.
- Network access from your machine to the RDS instance on port 5432.
- Free host ports 8080, 3000 and 15673 (stop `run-all.sh` first).

## Configuration

### AI assistant

Set `GEMINI_API_KEY=your-key` in the repository root `.env` (git-ignored).
Compose passes it only to `ai-service`, together with the shared JWT secret
and the internal Parcel, Pricing and Gateway URLs. Never put it in frontend env files.

Build and start the assistant with the application:

```bash
docker compose -f docker-compose.app.yml --env-file .env --env-file .env.docker-local up -d --build --wait
```

After adding or changing the key, apply it with:

```bash
docker compose -f docker-compose.app.yml --env-file .env --env-file .env.docker-local up -d --force-recreate ai-service
```

Open <http://localhost:3000>, sign in, and use **Ask assistant**.
Without a key, the AI health endpoint still reports UP, but authenticated chat
returns HTTP 503, `Assistant is not configured`.

Two env files are read, **only for substitution into `docker-compose.app.yml`**;
neither is copied into a container. Each container gets only the variables listed
for it in the Compose file, so the AWS access keys in `.env` never reach a container.

1. **`.env`** (existing, git-ignored): secrets and the RDS logins.
2. **`.env.docker-local`** (git-ignored), created from the template:

   ```bash
   cp .env.docker-local.example .env.docker-local
   chmod 600 .env.docker-local
   # set DOCKER_RABBITMQ_PASSWORD, e.g. to the output of: openssl rand -hex 24
   ```

| Setting (`.env.docker-local`) | Default | Meaning |
|---|---|---|
| `DOCKER_RABBITMQ_USER` / `_PASSWORD` | `swiftdrop-local` / – | Credentials of this stack's own broker |
| `DOCKER_FLYWAY_ENABLED` | `false` | `false`: services only validate the schema and never change RDS. `true`: Flyway migrates the **shared** RDS on startup; only after reviewing pending migrations. `clean` is always disabled. |
| `DOCKER_WEBHOOKS_ENABLED` | `false` | Merchant webhook delivery. Off because a receiver on your machine's `localhost` (StyleCart) is unreachable from a container, and failed retries would be recorded in the shared RDS. |
| `DOCKER_GATEWAY_PORT` / `DOCKER_FRONTEND_PORT` | `8080` / `3000` | Keep these: the frontend image calls `http://localhost:8080`, and Google redirects to `http://localhost:8080/login/oauth2/code/google`. |
| `DOCKER_RABBITMQ_MANAGEMENT_PORT` | `15673` | Not 15672, which `docker-compose.yml`'s broker uses |
| `DOCKER_IMAGE_TAG` | `local` | Image tag to run |

### AWS RDS

All seven services use the Spring profile `rds` (`application-rds.properties`):
`jdbc:postgresql://${DB_HOST}:${DB_PORT}/${DB_NAME}?sslmode=require` (TLS required;
the server certificate is not verified), schema `public`, Hibernate
`ddl-auto=validate`, a pool of at most 2 connections per service. The notification
service reads `NOTIFICATION_DB_*` instead of `DB_*`; the Compose file sets both
correctly.

### S3 is off

The courier service gets an empty `COURIER_PHOTO_BUCKET`, so no S3 client is created,
and no AWS credentials. Status updates without a photo work; uploading a photo
answers 503 "Photo uploads are not configured", and existing photos show without an
image. Do not test proof-of-delivery photos with this stack.

The courier service's hourly photo cleanup does nothing while S3 is off: it cannot
delete files from the bucket, so it leaves the delivery-photo database records alone
as well. Cleanup resumes once a bucket is configured.

### RabbitMQ

`rabbitmq:4-management` with the same files as `docker-compose.yml`
(`infrastructure/docker/rabbitmq/`): `rabbitmq.conf` imports `definitions.json`
(exchanges `swiftdrop.events` and `swiftdrop.dlx`; queues
`notification.parcel-status-changed`, `notification.parcel-assigned`,
`webhook.parcel-status-changed`, `dispatch.parcel-status-changed`, `notification.dlq`;
dead-lettering to `swiftdrop.dlx` / `notification.failed`), and `init-rabbitmq.sh`
creates the application user. Courier and parcel declare their own queues
(`courier.delivery-events`, `courier.delivery-events.dlq`,
`parcel.courier-delivery-status-changed`) when they start. Data lives in the volume
`swiftdrop-app_rabbitmq-data`. The health check passes only once the definitions are
loaded and the user exists, and parcel, courier, dispatch and notification wait for it.

## Starting the stack

```bash
C="docker compose -f docker-compose.app.yml --env-file .env --env-file .env.docker-local"
$C config --quiet && echo valid          # never run "config" without --quiet: it prints secrets

$C up -d --wait rabbitmq
$C up -d --wait identity-service pricing-service        # no dependencies
$C up -d --wait parcel-service merchant-service          # parcel needs pricing
$C up -d --wait courier-service dispatch-service notification-service
$C up -d --wait api-gateway frontend
$C ps
```

`$C up -d --wait` alone starts everything in dependency order; the step-by-step form
makes a failure easier to spot. A Java service takes about 30–90 seconds against RDS.

## Health checks

| Container | Check |
|---|---|
| Java services | `GET /actuator/health` (public; reports UP only when the database, and RabbitMQ where used, are reachable) |
| api-gateway | `GET http://localhost:8080/actuator/health` |
| frontend | `GET http://localhost:3000/healthz` |
| rabbitmq | broker running, definitions loaded, application user present |

`$C ps` shows `(healthy)` for each.

## Using it

- Frontend: <http://localhost:3000>
- API Gateway: <http://localhost:8080> (e.g. `curl http://localhost:8080/actuator/health`)
- RabbitMQ management: <http://localhost:15673>, user `DOCKER_RABBITMQ_USER` with the
  password from `.env.docker-local`

## Smoke tests

The data is the shared RDS: use disposable accounts (an email `+alias`, e.g.
`you+sd-docker-1@gmail.com`) and clearly named test parcels, and never delete or
reset anything.

1. `curl -s http://localhost:8080/api/parcels/track/<a known tracking number>` returns the parcel.
2. Sign up a customer at <http://localhost:3000/register>; the welcome email arrives.
3. Sign in; create a parcel with a price quote; it appears in the history, and the
   creation email arrives.
4. RabbitMQ UI → Queues: `notification.parcel-status-changed`, `dispatch.parcel-status-changed`
   and `courier.delivery-events` each show a delivered message and 0 ready.
5. Sign in as a dispatcher: the parcel is in "Waiting parcels"; assign a courier.
6. Sign in as that courier: the delivery is listed; set Picked up, In transit, Out for
   delivery, Delivered (recipient name; **no photo**). The customer's tracking page and
   notification bell update live.
7. `notification.dlq` and `courier.delivery-events.dlq` stay at 0 messages.

Logs: `$C logs -f parcel-service` (no secrets are logged; do not use `docker inspect`
or `$C config`, which show environment values).

## Stopping

```bash
$C stop            # stop, keep containers and RabbitMQ data
$C down            # remove the containers and network; the RabbitMQ volume stays
```

Neither touches RDS. `docker-compose.yml`'s containers (project `swiftdrop`) are a
separate project and are not affected.

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `required variable ... is missing a value` | A setting is missing from `.env` or `.env.docker-local`; the message names it. |
| `port is already allocated` on 8080 or 3000 | `run-all.sh` or another stack is still running; stop it. |
| A service stays `starting`, log shows `Connection attempt failed` / timeouts | RDS unreachable: check your network or VPN and the RDS security group (your IP must be allowed). |
| Service exits with `Schema-validation: missing table/column` | RDS is behind the code: a migration is pending. Review it, then start that service once with `DOCKER_FLYWAY_ENABLED=true`. |
| parcel/courier/notification `unhealthy`, log `ACCESS_REFUSED` | The RabbitMQ password changed after the volume was created; `$C restart rabbitmq` (init-rabbitmq.sh resets it). |
| Photo upload says "not configured" | Expected: S3 is off in this stack. |
| Google sign-in fails with `redirect_uri_mismatch` | The Google client must allow `http://localhost:8080/login/oauth2/code/google` (already used in development). |
| No merchant webhooks | Expected: `DOCKER_WEBHOOKS_ENABLED=false`. |

## Cleanup

```bash
$C down                     # containers and network
$C down --volumes           # also deletes this stack's RabbitMQ volume (swiftdrop-app_rabbitmq-data) only
docker image rm swiftdrop-{identity,parcel,merchant,courier,dispatch,pricing,notification,api-gateway,frontend}:local
```

`--volumes` here affects only the `swiftdrop-app` project. No command in this guide
changes the RDS databases.
