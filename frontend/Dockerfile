# ---------------------------------------------------------------------------
# Frontend image — build with Node, serve with nginx.
#
# THE RUNTIME IMAGE CONTAINS NO NODE AT ALL. A Vite build produces static
# files: HTML, JS, CSS. Nothing needs a JavaScript runtime to serve them, and
# shipping one would mean ~350MB of Node plus every dependency in the lockfile
# sitting in production for a job nginx does in 50MB.
#
# THE AWKWARD PART, stated plainly: Vite INLINES VITE_* variables at BUILD
# time. `import.meta.env.VITE_API_BASE_URL` is not read at runtime — it is
# substituted into the bundle by the bundler. So this image is specific to one
# API URL, and pointing it at a different backend means rebuilding, not
# restarting with a new environment variable.
#
# That is a real constraint people trip over. The alternatives are worse: a
# runtime config endpoint adds a round trip before the app can start, and
# writing a config.js at container start means the served files differ from
# the ones that were tested. Rebuilding per environment is the honest option
# for a static bundle.
# ---------------------------------------------------------------------------

FROM node:22-alpine AS builder

WORKDIR /app

# LOCKFILE FIRST, then `npm ci`, then source. Same layer-caching reason as the
# backend: dependencies change rarely, source changes constantly.
#
# `npm ci`, never `npm install`. ci installs EXACTLY the lockfile and fails if
# package.json disagrees with it. install is free to resolve something newer,
# which would mean the image ships a dependency tree nobody has tested — and
# would have re-nested the second Vite that cost a round in Phase 7A.
COPY package.json package-lock.json ./
RUN npm ci

COPY . .

# Baked in at build time. Overridable per environment with
# `--build-arg VITE_API_BASE_URL=...`, which is the only way to change it.
ARG VITE_API_BASE_URL=http://localhost:8000
ENV VITE_API_BASE_URL=$VITE_API_BASE_URL

# `npm run build` is `tsc -b && vite build`, so the type-check runs here too.
# A type error fails the image build rather than shipping — which is exactly
# the gate whose absence let an uncompiled stylesheet through in Phase 7A.1.
RUN npm run build


FROM nginx:1.27-alpine AS runtime

# nginx's own config runs its worker processes as an unprivileged user
# already; this replaces the default site rather than the master process.
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=builder /app/dist /usr/share/nginx/html

EXPOSE 80

HEALTHCHECK --interval=10s --timeout=3s --start-period=5s --retries=3 \
    CMD wget --quiet --tries=1 --spider http://127.0.0.1/ || exit 1

# Exec form, and `daemon off` so nginx stays in the foreground as PID 1 and
# receives SIGTERM. Daemonising would exit immediately and take the container
# with it.
CMD ["nginx", "-g", "daemon off;"]
