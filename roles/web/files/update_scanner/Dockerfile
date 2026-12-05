FROM aquasec/trivy:0.77.0 AS trivy

FROM regclient/regctl:v0.12.0 AS regctl

FROM python:3.13.18-slim-trixie
RUN apt-get update \
    && apt-get install -y --no-install-recommends openssh-client ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 10001 --create-home --home-dir /home/scanner scanner
COPY --from=trivy /usr/local/bin/trivy /usr/local/bin/trivy
COPY --from=regctl /regctl /usr/local/bin/regctl
COPY update_scanner /app/update_scanner
WORKDIR /app
USER scanner
ENV PYTHONUNBUFFERED=1
EXPOSE 9108
CMD ["python", "-m", "update_scanner"]
