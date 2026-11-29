# syntax=docker/dockerfile:1
# One image for the API and the UI server: `serve` (the default) or `ui` (python -m weathertop ...).
#
# Behind a registry mirror or a TLS-inspecting proxy, every outside reference is a build argument
# (scripts/lib.sh image_build passes them from .env; docs/deployment.md):
#   PYTHON_IMAGE, NODE_IMAGE         the base images, from your mirror
#   PIP_INDEX_URL, NPM_CONFIG_REGISTRY   your package mirrors
#   --secret id=egress_ca,src=<bundle>   a CA bundle that pip and npm trust during the build
ARG PYTHON_IMAGE=python:3.13-slim
ARG NODE_IMAGE=node:24-slim

# ---- the web app (ui/dist) ----
FROM ${NODE_IMAGE} AS ui
ARG NPM_CONFIG_REGISTRY
WORKDIR /build/ui
COPY ui/package.json ui/package-lock.json ./
RUN --mount=type=secret,id=egress_ca,required=false \
    if [ -s /run/secrets/egress_ca ]; then export NODE_EXTRA_CA_CERTS=/run/secrets/egress_ca; fi; \
    npm ci --no-audit --no-fund --loglevel=error
COPY ui/ ./
# The agent skill, served at /skill.md (ui/vite.config.ts).
COPY skills/ /build/skills/
RUN npm run -s build

# ---- the locked Python packages (src/runtime/requirements.lock, with hashes) ----
FROM ${PYTHON_IMAGE} AS deps
ARG PIP_INDEX_URL
COPY src/runtime/requirements.lock /requirements.lock
RUN --mount=type=secret,id=egress_ca,required=false \
    if [ -s /run/secrets/egress_ca ]; then export PIP_CERT=/run/secrets/egress_ca; fi; \
    pip install --no-cache-dir --disable-pip-version-check --root-user-action=ignore \
      --require-hashes --no-deps --only-binary=:all: --target /deps -r /requirements.lock

# ---- the service ----
FROM ${PYTHON_IMAGE}
ENV PYTHONPATH=/deps:/app \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    WEATHERTOP_UI_DIR=/app/ui
WORKDIR /app
COPY --from=deps /deps /deps
COPY src/weathertop /app/weathertop
COPY --from=ui /build/ui/dist /app/ui
# The version the API reports: the release (0.2.0) for a tag, else the branch and commit.
ARG VERSION=dev
RUN printf '__version__ = "%s"\n' "$VERSION" > /app/weathertop/_version.py
# Runs as nobody, with a read-only root filesystem if you like: it writes nothing but /tmp.
USER 65534:65534
EXPOSE 8000
ENTRYPOINT ["python", "-m", "weathertop"]
CMD ["serve"]
