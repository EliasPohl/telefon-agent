# Bauen immer fuer linux/amd64 (ROFL-Knoten), z. B.:
#   docker buildx build --platform linux/amd64 -t ghcr.io/<konto>/telefon-agent:0.1.0 --push .
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    HF_HOME=/opt/modelle

# LOKALE_STIMME=1: Pocket TTS laeuft kostenlos im Container (braucht torch, grosses Image).
# LOKALE_STIMME=0: kleines Image, Stimme dann ueber TTS_ANBIETER=deepgram.
ARG LOKALE_STIMME=1

WORKDIR /app
RUN if [ "$LOKALE_STIMME" = "1" ]; then \
      pip install --index-url https://download.pytorch.org/whl/cpu torch; fi
COPY pyproject.toml ./
COPY telefon_agent ./telefon_agent
RUN if [ "$LOKALE_STIMME" = "1" ]; then pip install ".[lokale-stimme]"; else pip install .; fi

# Stimmmodell beim Bauen laden, damit der Container ohne Download startet
RUN if [ "$LOKALE_STIMME" = "1" ]; then \
      python -c "from pocket_tts import TTSModel; TTSModel.load_model(language='german').get_state_for_audio_prompt('eponine')"; fi

RUN useradd --uid 10001 --create-home agent && mkdir -p /daten && chown agent /daten && mkdir -p /opt/modelle && chown -R agent /opt/modelle  # andere Stimmen laedt Nami beim ersten Anruf nach
USER agent
EXPOSE 8080
CMD ["telefon-agent"]
