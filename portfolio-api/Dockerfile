# Pinned to -bookworm explicitly (2026-07-27), not the floating `python:3.12-slim` tag it used to
# be: a Trivy scan on 2026-07-27 found 202 vulnerabilities (5 CRITICAL, incl. perl-base CVE-2026-
# 13221 and socat CVE-2026-56123) with almost no "Fixed Version" available, and the build log's own
# `Detected OS family="debian" version="13.6"` line showed why -- the floating tag had silently
# resolved to Debian 13 "trixie" (very new stable release, Debian's security team hasn't backported
# most patches yet) instead of Debian 12 "bookworm" (years of active security patching). Pinning to
# `-bookworm` fixes both problems: an actively-patched base AND a base that can't silently shift OS
# releases out from under this Dockerfile again on a future `docker build` with no cache. Jason:
# rebuild + rescan (`docker build -t fiduciary-portfolio-api:scan .` then `trivy image ... fiduciary-
# portfolio-api:scan`) to confirm this actually clears the 2 CRITICAL findings above -- not verified
# against a real Trivy run from this session (no Docker available in the sandbox).
FROM python:3.12-slim-bookworm
WORKDIR /app

# curl: fetches acme.sh below. tar: extracts it. socat: acme.sh's --standalone HTTP-01 challenge
# listener needs it. All three are also needed at RUNTIME (acme.sh shells out to them), not just
# at build time, so they stay installed rather than being removed after the install step.
# 2026-12-02: Trivy HIGH findings with a Debian fix that the base image tag did not yet carry (linux-pam CVE-2025-6020,
# libzstd1 CVE-2026-124851, zlib1g CVE-2026-85091). --only-upgrade changes nothing else: it raises these packages to the
# fixed version when the base is older and does nothing once the base already has it, so this line can stay.
RUN apt-get update && apt-get install -y --no-install-recommends curl tar socat ca-certificates \
    && apt-get install -y --no-install-recommends --only-upgrade libpam-modules libpam-modules-bin libpam-runtime libpam0g libzstd1 zlib1g \
    && rm -rf /var/lib/apt/lists/*

# Vendored acme.sh (2026-07-23f) — the built-in Let's Encrypt / ACME client tls.py shells out to.
# Third fix, 2026-07-23h — a real deploy walked through 2 prior attempts that both failed on the
# convenience `curl get.acme.sh | sh -s <flags>` one-liner: it turns out THAT wrapper script
# doubles a leading "--" on ANY flag forwarded through it this way ("--home" and separately
# "--nocron" both broke with "Unknown parameter: ----X"), and even with zero flags it then hard-
# refuses to install without a `cron` package present ("Please add '--force' and try install
# again... ./acme.sh --install --force" — its own error message, which is quoting acme.sh's REAL
# install script's OWN argument syntax, not the wrapper's). So: skip the flaky get.acme.sh wrapper
# entirely and do what it does internally, ourselves — fetch the same GitHub source tarball
# directly and invoke the real ./acme.sh --install with real flags, matching exactly the command
# acme.sh's own error output confirmed works. --force: no cron package in this slim image, and
# none needed — renewal is driven by tls.py's own background thread (app.py's
# tls.start_renewal_thread()), not a crontab entry.
# Pinned (R-21, 2026-11-09): release 3.1.6 by commit, and the download must match this SHA-256 or the build fails, instead
# of installing whatever the master branch happens to contain that day. To upgrade: pick a release, update both values.
ARG ACME_SH_COMMIT=807da6498377ee5e0cf43a78091f46f12dc59a89
ARG ACME_SH_SHA256=ddbe1bcbd1a44a2623a2af167ebdc678669e6e2eb396742f2d1d28e02dc14220
RUN curl -fsSL "https://github.com/acmesh-official/acme.sh/archive/${ACME_SH_COMMIT}.tar.gz" -o /tmp/acme.tar.gz \
    && echo "${ACME_SH_SHA256}  /tmp/acme.tar.gz" | sha256sum -c - \
    && mkdir -p /tmp/acme-src && tar -xzf /tmp/acme.tar.gz -C /tmp/acme-src --strip-components=1 \
    && (cd /tmp/acme-src && ./acme.sh --install --force --home /opt/acme.sh) \
    && chmod -R a+rX /opt/acme.sh \
    && rm -rf /tmp/acme.tar.gz /tmp/acme-src

# World-readable install location (a non-root uid cannot read /root); tls.py picks this up from ACME_SH_PATH.
ENV ACME_SH_PATH=/opt/acme.sh/acme.sh
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# Nothing at runtime needs a package manager, and pip carries vendored copies of urllib3/msgpack/setuptools
# that scanners flag (Trivy, 2026-10-20: pip 25.0.1's own CVEs, then the vendored copies in a newer pip).
# Removing pip from the FINAL image clears that whole class of findings and shrinks the attack surface.
# (Build-time installs above already used it. To install something inside a running container, use a
# throwaway build stage or `python -m ensurepip`.)
RUN pip uninstall -y pip \
    && rm -rf /usr/local/lib/python3.12/site-packages/pip* /usr/local/bin/pip* /root/.cache
COPY . .

# 8097 = plain HTTP (default, no certificate configured yet). 8443 = HTTPS, once one of the 3
# in-app certificate methods (SETTINGS -> SECURITY -> Certificate) is set up — run_server.py
# picks whichever applies at every (re)start, see tls.py. Once HTTPS is active, 8097 stops
# serving the app itself but stays open as a 307 redirect to the same path on 8443 (2026-07-24),
# so an old bookmark/typed URL on 8097 lands you somewhere instead of going dark.
EXPOSE 8097 8443
# Optional non-root run (2026-10-20, Checkov CKV_DOCKER_3). Default 0 = root, unchanged: on WSL/bind-mounted
# data directories a non-root uid hits file-ownership errors, so the live compose does not use it.
# Containers whose /data is managed by the platform (the AWS demo) can build with --build-arg APP_UID=10001.
ARG APP_UID=0
RUN if [ "$APP_UID" != "0" ]; then useradd --uid "$APP_UID" --no-create-home --shell /usr/sbin/nologin app \
      && mkdir -p /data && chown -R "$APP_UID" /app /data; fi
USER ${APP_UID}

# Liveness: any HTTP answer on the plain port counts (once HTTPS is on, 8097 answers with a 307 redirect);
# only a refused/hung connection fails. Compose or ECS may override this.
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
  CMD curl -s -o /dev/null --max-time 4 http://127.0.0.1:8097/ || exit 1
CMD ["python", "run_server.py"]
