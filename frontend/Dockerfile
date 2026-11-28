# syntax=docker/dockerfile:1.7
# SwiftDrop frontend (React + Vite), served by nginx. Build from this directory:
#   docker build -t swiftdrop-frontend \
#     --build-arg VITE_API_BASE_URL=https://swiftdrop.example.com \
#     --build-arg VITE_GOOGLE_LOGIN_ENABLED=true .
# Vite writes these values into the JavaScript bundle at build time, so each
# public URL needs its own image. They are public settings, never secrets.

# ---- Build: install exactly the locked dependencies and run the Vite build ----
FROM node:22-alpine AS build
WORKDIR /app

COPY package.json package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --no-audit --no-fund

COPY index.html vite.config.js ./
COPY public/ public/
COPY src/ src/

# The API Gateway's public origin, e.g. https://swiftdrop.example.com (no
# trailing slash). config.js falls back to http://localhost:8080 when empty.
ARG VITE_API_BASE_URL=http://localhost:8080
# "true" shows "Continue with Google" (the Identity Service must have Google set up).
ARG VITE_GOOGLE_LOGIN_ENABLED=false
RUN test -n "$VITE_API_BASE_URL" || { echo "VITE_API_BASE_URL must not be empty" >&2; exit 1; } \
 && VITE_API_BASE_URL="$VITE_API_BASE_URL" VITE_GOOGLE_LOGIN_ENABLED="$VITE_GOOGLE_LOGIN_ENABLED" npm run build

# ---- Runtime: nginx with the static files only (no Node, no sources) ----
FROM nginx:alpine
LABEL org.opencontainers.image.title="swiftdrop-frontend" \
      org.opencontainers.image.source="https://github.com/amila-pathum/swiftdrop"

COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist/ /usr/share/nginx/html/
EXPOSE 80
