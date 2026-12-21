FROM alpine:3.23
RUN apk add --no-cache python3 py3-pillow py3-argon2-cffi ca-certificates py3-openpyxl py3-reportlab py3-lxml py3-xlsxwriter py3-typing-extensions font-dejavu poppler-utils tesseract-ocr tesseract-ocr-data-fra tesseract-ocr-data-eng && addgroup -g 10001 studio && adduser -D -u 10001 -G studio studio
RUN apk add --no-cache --virtual .installer py3-pip && pip install --no-cache-dir --no-deps --target=/app python-docx==1.2.0 python-pptx==1.0.2 && apk del .installer
WORKDIR /app
COPY design/documents.py /app/
COPY trinity_agent/__init__.py trinity_agent/providers.py trinity_agent/design_server.py trinity_agent/osc_identity.py /app/trinity_agent/
COPY design/public /app/design/public
USER 10001:10001
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
CMD ["python3", "-m", "trinity_agent.design_server"]
