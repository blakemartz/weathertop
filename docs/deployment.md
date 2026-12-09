# Deploying Weathertop

Weathertop's defaults assume the open internet: public registries, public certificate authorities, no proxy.
Everything a private network changes is a setting, so one repository serves every site. This page lists those
settings and the ways to run it.

## What gets deployed

One image (`Dockerfile`) with two roles, and a database:

| Part | Runs | Notes |
|---|---|---|
| API | `python -m weathertop serve` | One instance only: its collectors write to the store. Reads the providers' pages hourly. |
| UI | `python -m weathertop ui` | Stateless. Serves the web app and forwards the API's paths to `WEATHERTOP_UI_API_URL`, so the browser sees one origin. |
| Postgres | the stock image | Optional: without `WEATHERTOP_DATABASE_URL` history is kept in memory from the process's start. With it, the history can't be rebuilt if the volume is lost, so back it up (Compose's `backup` service, below). |

Outgoing access the API needs (HTTPS): the providers' documentation sites (`developers.openai.com`,
`platform.claude.com`, `aistudio.google.com`, `cloud.google.com`, `docs.devin.ai`, `docs.x.ai`,
`docs.typesafe.ai`, `docs.tavily.com`), `api.github.com` and
`raw.githubusercontent.com`. `GET /v1/sources` shows each source's URL and last error.

## Docker Compose

```sh
cp .env.example .env               # optional
docker compose up -d --build       # http://localhost:8090
```

`.env` reaches the API (`WEATHERTOP_*`) and Compose itself (`IMAGE`, `POSTGRES_IMAGE`, `POSTGRES_PASSWORD`,
`WEATHERTOP_PORT`, the base images). The port is published on localhost only. To serve it to others, use the
`public` profile (next section) or your own reverse proxy with TLS.

**A published image.** CI publishes `ghcr.io/blakemartz/weathertop` for amd64 and arm64, tagged `X.Y.Z`, `X.Y`
and `latest` for each release (`latest` is the newest), and `main` for the branch's head. To run one instead of
building, set `IMAGE` in `.env` and use `docker compose pull && docker compose up -d --no-build`. Each release's
notes are on the repository's Releases page.

## A public server

One machine with Docker (a virtual server with 2 GB of memory is enough) serves Weathertop on the internet with
the `public` profile:

```sh
cp .env.example .env     # set WEATHERTOP_DOMAIN, POSTGRES_PASSWORD, WEATHERTOP_USER_AGENT (the "public server" section)
docker compose --profile public up -d --build
```

The profile adds two services:

- **`caddy`** (`deploy/caddy/`): the only service on the public network, on ports 80 and 443.
  - HTTPS for `WEATHERTOP_DOMAIN`, with a certificate from Let's Encrypt that it renews itself. The domain's DNS
    record must point at the machine before the first start. Plain HTTP redirects to HTTPS, and responses carry
    HSTS.
  - Rate limits per client address: `WEATHERTOP_REQUESTS_PER_MINUTE` (600) for every request, and
    `WEATHERTOP_ESTIMATES_PER_MINUTE` (20) for `POST /v1/estimates`. Over a limit the answer is 429 with
    `Retry-After`.
  - Request bodies over 4 MB are refused (413).
- **`backup`** (`deploy/backup/backup.sh`): a `pg_dump` of the store at start and then every
  `BACKUP_INTERVAL_SECONDS` (a day), into `BACKUP_DIR` (`./backups`), keeping `BACKUP_KEEP_DAYS` (14).

Set `WEATHERTOP_MAX_ESTIMATE_ITEMS` lower than its default of 5000 (1000 is plenty for a public API): with the
rate limit it bounds the work one address can ask for. Allow only ports 22, 80 and 443 in the machine's
firewall. If the machine has IPv6 and Docker doesn't, Docker relays IPv6 clients from its own address, and
they share one rate limit; enable IPv6 in Docker or leave the domain without an AAAA record.

**Off-site copies.** Backups on the same disk don't survive losing the machine. The `offsite` profile copies
them to S3-compatible storage once a day:

```sh
# in .env: BACKUP_S3_ENDPOINT, BACKUP_S3_REGION, BACKUP_S3_ACCESS_KEY_ID, BACKUP_S3_SECRET_ACCESS_KEY,
# BACKUP_S3_PATH (bucket/prefix; the bucket must exist), BACKUP_S3_PROVIDER (an rclone provider name:
# https://rclone.org/s3/; leave BACKUP_S3_ENDPOINT empty for AWS)
docker compose --profile public --profile offsite up -d
```

It only adds files; expire old ones with the bucket's lifecycle rule. A provider's machine snapshots are another
option, and they include `./backups`.

**Restoring** a dump replaces the store's contents. Stop the API first, so nothing writes meanwhile:

```sh
docker compose stop api
docker compose exec -T postgres pg_restore -U weathertop -d weathertop --clean --if-exists --no-owner \
  < backups/weathertop-<time>.dump
docker compose start api      # rebuilds the history from the restored store
```

**Updating.** Production follows releases. Keep the checkout and the image on the same release: `compose.yaml`
and the Caddy configuration come from the checkout, the application from the image. To move to a release:

```sh
docker compose restart backup                 # a fresh dump first: it dumps at start
git fetch --tags && git checkout v0.2.0       # the release you're moving to
# in .env: IMAGE=ghcr.io/blakemartz/weathertop:0.2.0
docker compose --profile public build caddy   # rebuilt only if its configuration changed
docker compose --profile public pull api ui
docker compose --profile public up -d --no-build
```

Building from source instead: `git pull && docker compose --profile public up -d --build`. Either way the API
runs any new migration step at start.

## Kubernetes

`k8s/` is a Kustomize base: the namespace `weathertop`, the API, the UI, Postgres, a NetworkPolicy and the
settings ConfigMap. It needs one Secret, `weathertop-db` (`POSTGRES_PASSWORD`, `WEATHERTOP_DATABASE_URL`).

**With the scripts.** A *site directory* describes one cluster. Copy the template and edit it:

```sh
cp -r sites/example sites/mysite && mv sites/mysite/site.env.example sites/mysite/site.env
scripts/deploy.sh sites/mysite check      # read-only: the cluster, the namespace, who claims the host
scripts/deploy.sh sites/mysite image      # build this tree's image and push it to IMAGE_REPO (or set IMAGE)
scripts/deploy.sh sites/mysite render     # .run/mysite/manifests.yaml: exactly what apply sends
scripts/deploy.sh sites/mysite apply      # asks you to type "mysite"
```

- `kustomization.yaml` is the overlay: the Ingress and its host, a storage class, extra settings
  (`behavior: merge` on `weathertop-settings`), the branding ConfigMap.
- `site.env` holds what the scripts need: the kubeconfig, an API-server guard, the site's URL, the image,
  mirrors, the CA bundle.
- `apply` generates the database password once and keeps it, makes the CA ConfigMap when one is
  configured, applies server-side, waits for the rollouts, and smoke-tests `DEPLOY_URL`.

Everything under `sites/` except the example is gitignored. Keep your site directory in a private repository
(it can live anywhere: `scripts/deploy.sh /path/to/site apply`).

**Without the scripts.** Point your own overlay or GitOps tool at the base (`resources:` with this
repository's `k8s` directory at a tag), set the image with `images:`, and create `weathertop-db` yourself.

**Local Kubernetes.** `scripts/run.sh start` builds the image, loads it into a Kind cluster and port-forwards
the UI to http://localhost:8090.

## Settings for a private network

| Need | Setting | Where |
|---|---|---|
| Base images from a mirror | `PYTHON_BASE_IMAGE`, `NODE_IMAGE`, `POSTGRES_IMAGE`, `KIND_NODE_IMAGE` (tag or `@sha256:` digest) | `.env` / `site.env` |
| Packages from a mirror | `PIP_INDEX_URL`, `NPM_CONFIG_REGISTRY`. The lockfiles name the public registries; pip and npm fetch the same files, checked against the same hashes, from the mirror. | `.env` / `site.env` |
| Tool downloads from a mirror | `KUBECTL_URL`, `NODE_URL` | `.env` |
| Only approved registries | `ALLOWED_IMAGE_REGISTRIES`: `render` refuses manifests that pull from anywhere else | `.env` / `site.env` |
| A TLS-inspecting proxy | `EGRESS_CA_BUNDLE`: a CA bundle that trusts it. The image build gives it to pip and npm (a build secret, not a layer); `apply` puts it in the ConfigMap `egress-ca`, and `k8s/components/egress-ca` points the API at it. Run by hand: `WEATHERTOP_CA_BUNDLE`. | `.env` / `site.env` |
| Identifying yourself to the providers | `WEATHERTOP_USER_AGENT` | settings |
| Your colours | `WEATHERTOP_UI_BRANDING_DIR` (below) | the UI |
| Your own source code link, or none | `WEATHERTOP_UI_SOURCE_URL` (below) | the UI |

"Settings" means the API's environment: `.env` for `scripts/run.sh dev` and Compose, the `weathertop-settings`
ConfigMap in a cluster. `.env.example` lists all of them.

### Branding

The web app loads `/branding/theme.css` after its own stylesheet. The built default is empty. Give the UI
server a directory with your own (`WEATHERTOP_UI_BRANDING_DIR`; a ConfigMap in `sites/example`) and it is
served instead, with no rebuild:

```css
:root, .dark { --brand: #7a3ff2; }
:root { --chart-1: #7a3ff2; }
```

The variables are in `ui/src/index.css`. The Content-Security-Policy allows only the site's own origin, so a
theme can't load external fonts or images.

### The source code link

The UI links to its source code in five places:
- the header's icon;
- the footer;
- the `npx skills add` command on `/learn/agents`;
- `/llms.txt`;
- the `source` line of `/skill.md`.

The link is `WEATHERTOP_UI_SOURCE_URL`, an http(s) URL; unset, it is the public repository. Set it to your
own fork or mirror (the GitHub mark is shown only for a github.com URL), or set it empty to show none. In
Compose, set it in `.env` (`WEATHERTOP_UI_SOURCE_URL=` for none). In a cluster, set it on the
`weathertop-ui` Deployment, as `sites/example` does.
