FROM alpine:3.23
RUN apk add --no-cache python3 py3-pillow py3-argon2-cffi ca-certificates && addgroup -g 10001 studio && adduser -D -u 10001 -G studio studio
WORKDIR /app
COPY trinity_agent/__init__.py trinity_agent/providers.py trinity_agent/design_server.py trinity_agent/osc_identity.py /app/trinity_agent/
COPY design/public /app/design/public
USER 10001:10001
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
CMD ["python3", "-m", "trinity_agent.design_server"]
