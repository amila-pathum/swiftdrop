# syntax=docker/dockerfile:1.7
# SwiftDrop notification-service. Build from this directory:
#   docker build -t swiftdrop-notification .
# Configuration (database, RabbitMQ, secrets) comes from environment variables at
# run time; nothing secret is copied into the image. See .dockerignore.

# ---- Build: compile the Spring Boot jar with the project's Maven wrapper ----
FROM eclipse-temurin:21-jdk-noble AS build
WORKDIR /workspace

# Wrapper and pom first, so dependencies are only downloaded again when pom.xml
# changes. The cache mount keeps ~/.m2 (and the Maven the wrapper downloads)
# between builds without putting it in an image layer.
COPY --chmod=0755 mvnw ./
COPY .mvn/ .mvn/
COPY pom.xml ./
RUN --mount=type=cache,target=/root/.m2 ./mvnw -B -q dependency:go-offline

# Only production sources; tests run outside the image build (test-backend.sh).
COPY src/main/ src/main/
RUN --mount=type=cache,target=/root/.m2 ./mvnw -B -q -Dmaven.test.skip=true package \
 && set -- target/notification-service-*.jar \
 && [ "$#" -eq 1 ] && [ -f "$1" ] || { echo "Expected exactly one target/notification-service-*.jar, found: $*" >&2; exit 1; } \
 && cp "$1" /workspace/app.jar

# ---- Runtime: JRE and the jar only, as a non-root user ----
FROM eclipse-temurin:21-jre-noble
LABEL org.opencontainers.image.title="swiftdrop-notification" \
      org.opencontainers.image.source="https://github.com/amila-pathum/swiftdrop"

RUN groupadd --system --gid 10001 swiftdrop \
 && useradd --system --uid 10001 --gid swiftdrop --no-create-home --shell /usr/sbin/nologin swiftdrop
WORKDIR /app
COPY --from=build --chmod=0444 /workspace/app.jar /app/app.jar
USER 10001:10001

EXPOSE 8087
# Java 21 sizes itself from the container's memory limit; the heap takes 70% of
# it, leaving room for metaspace and threads. Override JAVA_OPTS (or add
# JAVA_TOOL_OPTIONS) at run time, e.g. -XX:MaxRAMPercentage=60.
ENV JAVA_OPTS="-XX:MaxRAMPercentage=70.0 -XX:+ExitOnOutOfMemoryError"
ENTRYPOINT ["sh", "-c", "exec java $JAVA_OPTS -jar /app/app.jar \"$@\"", "--"]
