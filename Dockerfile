# Optional portable runtime for the gates: python-pptx + Pillow (requirements.txt), LibreOffice for the render check,
# Poppler for page images, Noto CJK so Korean renders. Nothing here is required to use the skills.
# Pinned to the image the tag named on 2026-11-28; Dependabot (.github/dependabot.yml) raises the pin.
FROM python:3.15-slim@sha256:08a4c22c92b79ec821a7ad49768480039ee5b7accac3955228e75366e30abc8e

RUN apt-get update && apt-get install -y --no-install-recommends \
    fonts-noto-cjk \
    libreoffice-impress \
    poppler-utils \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/proposal-skills
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .

CMD ["python", "runtime_check.py"]
