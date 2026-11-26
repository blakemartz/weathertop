# The public edge for compose.yaml's `public` profile: Caddy (automatic HTTPS) with the rate-limit plugin, which
# stock Caddy doesn't include. Every outside reference is an argument, for a mirror.
ARG CADDY_BUILDER_IMAGE=caddy:2.11.8-builder
ARG CADDY_IMAGE=caddy:2.11.8
FROM ${CADDY_BUILDER_IMAGE} AS build
ARG GOPROXY=https://proxy.golang.org
ARG RATELIMIT_MODULE=github.com/mholt/caddy-ratelimit@v0.1.0
RUN GOPROXY=${GOPROXY} xcaddy build --with ${RATELIMIT_MODULE}

FROM ${CADDY_IMAGE}
COPY --from=build /usr/bin/caddy /usr/bin/caddy
COPY Caddyfile /etc/caddy/Caddyfile
